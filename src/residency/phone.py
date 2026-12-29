"""Opt-in, bounded recovery of exported old diagnostic reports from a trusted iPhone."""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import time

from .phone_afc import CrashService, choose_device, report_name
from .store import ResidencyError, atomic_json, sync_dir

GIB = 1024**3
MIB = 1024**2
MIN_AGE = 7 * 86400
MAX_BYTES = 64 * MIB
MAX_FILES = 32


def eligible(info, now):
    try:
        size = int(info["st_size"])
        modified = int(info["st_mtime"]) / 1e9  # AFC nanosecond timestamps
        links = int(info["st_nlink"])
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    if (info.get("st_ifmt") != "S_IFREG" or links != 1 or not 0 < size <= MAX_BYTES
            or not 946684800 <= modified <= now - MIN_AGE):
        return None
    return size


def fingerprint(chunks, size, output=None):
    digest = hashlib.sha256()
    length = 0
    for part in chunks:
        length += len(part)
        if length > size:
            raise ResidencyError("Report grew during read.")
        digest.update(part)
        if output is not None and output.write(part) != len(part):
            raise ResidencyError("Short local write.")
    if length != size:
        raise ResidencyError("Incomplete report.")
    return digest.hexdigest()


@contextlib.contextmanager
def private_archive(root):
    root = root.expanduser()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ResidencyError("Diagnostic archive must be a private, user-owned directory (0700), not a link or share.")
    sync_dir(root.parent)
    fd = os.open(root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ResidencyError("Another phone recovery process holds the archive lock.") from exc
        yield root
    finally:
        os.close(fd)


def archive_and_remove(phone, root, name, expected, size, device_hash):
    # New private directory, never overwrite a prior report or receipt.
    batch = Path(tempfile.mkdtemp(prefix="report-", dir=root))
    sync_dir(root)
    destination = batch / "report"
    if phone.info(name) != expected:
        raise ResidencyError("Report metadata changed before copy; no removal.")
    with destination.open("xb") as fh:
        digest = fingerprint(phone.chunks(name, size), size, fh)
        fh.flush()
        os.fsync(fh.fileno())
    with destination.open("rb") as fh:
        if fingerprint(iter(lambda: fh.read(256 * 1024), b""), size) != digest:
            raise ResidencyError("Local archive verification failed; no removal.")
    if phone.info(name) != expected or fingerprint(phone.chunks(name, size), size) != digest:
        raise ResidencyError("Report changed during verification; no removal.")
    receipt = {"source": "exported-crash-report", "device": device_hash, "name": name,
               "bytes": size, "sha256": digest, "state": "verified-before-removal",
               "at": datetime.now(timezone.utc).isoformat()}
    atomic_json(batch / "receipt.json", receipt)
    sync_dir(batch)
    if phone.info(name) != expected:
        raise ResidencyError("Report changed before removal; no removal.")
    # Service has no atomic compare-and-unlink. Old, regular, stable files only;
    # narrow remaining race is documented. Never delete by wildcard or directory.
    phone.remove_report(name)
    receipt["state"] = "remove-acknowledged"
    atomic_json(batch / "receipt.json", receipt)
    return size


def cycle(phone, root, device_hash, *, minimum=5*GIB, target=10*GIB,
          apply=False, now=None):
    if not 0 < minimum < target:
        raise ValueError("Require 0 < minimum < target.")
    now = time.time() if now is None else now
    free, total = phone.space()
    result = {"source": "crash-service-filesystem", "free_before_bytes": free,
              "free_after_bytes": free, "filesystem_total_bytes": total,
              "target_bytes": target, "pressure": free < minimum,
              "eligible_report_bytes": 0, "eligible_reports": 0,
              "archived_report_bytes": 0, "archived_reports": 0,
              "observed_free_change_bytes": 0, "mode": "apply" if apply else "preview",
              "note": "Filesystem free space is not the iOS Settings System Data category. No guaranteed gain."}
    candidates = []
    for name in sorted(set(phone.names())):
        if not report_name(name):
            continue
        metadata = phone.info(name)
        size = eligible(metadata, now)
        if size:
            candidates.append((name, metadata, size))
    result["eligible_report_bytes"] = sum(x[2] for x in candidates)
    result["eligible_reports"] = len(candidates)
    if not apply or not result["pressure"] or not candidates:
        return result
    with private_archive(root) as archive:
        for name, metadata, size in sorted(candidates, key=lambda x: -x[2]):
            if (result["archived_reports"] >= MAX_FILES or
                    result["archived_report_bytes"] + size > MAX_BYTES):
                continue
            if phone.space()[0] >= target:
                break
            result["archived_report_bytes"] += archive_and_remove(phone, archive, name, metadata, size, device_hash)
            result["archived_reports"] += 1
    after, total_after = phone.space()
    if total_after != total:
        raise ResidencyError("Phone filesystem total changed; cannot compare measurements.")
    result["free_after_bytes"] = after
    result["observed_free_change_bytes"] = after - free
    return result


def watch(udid, root, *, minimum, target, interval_seconds, apply, once):
    if not 0 < minimum < target or interval_seconds < 30:
        raise ValueError("Require 0 < minimum < target and interval >= 30 seconds.")
    selected = choose_device(udid)
    device_hash = hashlib.sha256(selected.encode("ascii")).hexdigest()[:16]
    armed = True
    while True:
        try:
            with CrashService(selected) as phone:
                # At most one bounded sweep per pressure episode (per running process).
                free, _ = phone.space()
                if free >= target:
                    armed = True
                attempt = apply and armed and free < minimum
                if attempt:
                    armed = False  # including interrupted or failed cleanup
                result = cycle(phone, root, device_hash, minimum=minimum, target=target, apply=attempt)
                result["armed"] = armed
                print(json.dumps(result), flush=True)
        except (ResidencyError, OSError, ValueError) as exc:
            if once:
                raise
            print(json.dumps({"status": "unavailable", "message": str(exc), "armed": armed}), flush=True)
        if once:
            return
        time.sleep(interval_seconds)
