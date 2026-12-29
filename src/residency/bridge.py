"""Phone-to-desktop archive bridge using a user-configured native file share.

Files are handed off by renaming a finished Inbox/<name>.upload directory to
Inbox/<name>.ready. Bridge never opens a network service or deletes phone data.
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from .store import (ResidencyError, atomic_json, directory, exists, manifest,
                    read_json, sync_dir, valid_name, verify)


def now():
    return datetime.now(timezone.utc).isoformat()


def manifest_digest(expected: dict) -> str:
    return hashlib.sha256(json.dumps(expected, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode("utf-8")).hexdigest()


def write_receipt(path: Path, content: str) -> None:
    """Create a user-visible receipt without replacing an unrelated file."""
    if exists(path):
        if path.is_symlink() or not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise ResidencyError(f"receipt path already occupied: {path.name}")
        return
    fd, temporary = tempfile.mkstemp(prefix=".receipt-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        # A hardlink publishes atomically without overwriting an existing path.
        # The temporary file is removed below. User batches themselves reject links.
        os.link(temporary, path)
        sync_dir(path.parent)
    finally:
        os.unlink(temporary)


class Bridge:
    def __init__(self, root: Path):
        self.root = root.expanduser().resolve()
        self.share = self.root / "Share"
        self.inbox = self.share / "Inbox"
        self.archive = self.share / "Archive"
        self.receipts = self.share / "Receipts"
        self.private = self.root / ".bridge-state"
        self.config = self.root / ".bridge.json"

    @classmethod
    def init(cls, root: Path) -> "Bridge":
        bridge = cls(root)
        if exists(bridge.root):
            directory(bridge.root)
            if any(bridge.root.iterdir()):
                raise ResidencyError("bridge initialization requires a new or empty dedicated directory")
        bridge.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        bridge.share.mkdir(mode=0o700)
        for p in (bridge.inbox, bridge.archive, bridge.receipts, bridge.private):
            p.mkdir(mode=0o700)
        atomic_json(bridge.config, {"version": 1, "id": os.urandom(16).hex()})
        return bridge

    @contextlib.contextmanager
    def locked(self):
        directory(self.root)
        fd = os.open(self.root / ".bridge-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            cfg = read_json(self.config)
            if cfg.get("version") != 1 or not isinstance(cfg.get("id"), str):
                raise ResidencyError("invalid bridge metadata")
            for p in (self.share, self.inbox, self.archive, self.receipts, self.private):
                directory(p)
            if self.inbox.stat().st_dev != self.archive.stat().st_dev:
                raise ResidencyError("Inbox and Archive must be on the same filesystem for atomic handoff")
            yield self
        finally:
            os.close(fd)

    def record_path(self, name):
        return self.private / (valid_name(name) + ".json")

    def record(self, name):
        return read_json(self.record_path(name))

    def names_ready(self):
        names = set()
        for p in self.inbox.iterdir():
            if p.name.endswith(".ready"):
                names.add(p.name[:-6])
        # Recover a prepared journal even if the source was already promoted.
        for p in self.private.glob("*.json"):
            data = read_json(p)
            if data.get("status") == "prepared" or (data.get("status") == "verified" and not exists(self.receipts / (p.stem + ".txt"))):
                names.add(p.stem)
        return sorted(names)

    def receipt_for(self, record):
        expected = record["manifest"]
        count = sum(e["type"] == "file" for e in expected["entries"])
        content = (
            "RESIDENCY BRIDGE — MAC-SIDE ARCHIVE RECEIPT\n"
            f"Batch: {record['name']}\n"
            f"Verified: {record['verified_at']}\n"
            f"Files: {count}\n"
            f"Logical bytes: {expected['bytes']}\n"
            f"Manifest SHA-256: {manifest_digest(expected)}\n"
            f"Location: Archive/{record['name']}\n\n"
            "The received folder was hashed and its archived bytes were verified.\n"
            "This is not a checksum of your iPhone originals or an independent backup.\n"
            "Before deleting anything on your iPhone, compare original counts and sizes,\n"
            "open important files and keep an independent verified backup.\n"
            "No phone files were deleted by Residency Bridge.\n"
        )
        return content

    def process(self, name, *, apply=False):
        name = valid_name(name)
        source = self.inbox / (name + ".ready")
        destination = self.archive / name
        record_file = self.record_path(name)
        receipt_path = self.receipts / (name + ".txt")
        if exists(record_file):
            record = self.record(name)
            if record["name"] != name:
                raise ResidencyError("record name mismatch")
            if record["status"] == "verified":
                if exists(source):
                    raise ResidencyError("batch ID already archived; choose a new batch name")
                verify(destination, record["manifest"])
                if apply:
                    write_receipt(receipt_path, self.receipt_for(record))
                return {"name": name, "status": "already_verified", "bytes": record["manifest"]["bytes"]}
            if record["status"] != "prepared":
                raise ResidencyError("unknown journal state")
            if exists(receipt_path):
                raise ResidencyError("receipt exists for an unverified batch; inspect manually")
            expected = record["manifest"]
        else:
            if exists(destination) or exists(receipt_path):
                raise ResidencyError("archive or receipt already exists; choose a new batch name")
            if not exists(source):
                raise ResidencyError("no ready folder")
            expected = manifest(source)
            if not any(entry["type"] == "file" for entry in expected["entries"]):
                raise ResidencyError("empty batch; no files to archive")
            record = {"name": name, "status": "prepared", "prepared_at": now(),
                      "manifest": expected}
        if exists(source) and exists(destination):
            raise ResidencyError("both Inbox and Archive exist; inspect manually")
        if not exists(source) and not exists(destination):
            raise ResidencyError("prepared batch missing; inspect manually")
        if exists(source):
            verify(source, expected)
        else:
            verify(destination, expected)
        if not apply:
            return {"name": name, "status": "preview", "bytes": expected["bytes"]}
        if not exists(record_file):
            atomic_json(record_file, record)
        if exists(source):
            if exists(destination):
                raise ResidencyError("destination appeared; not moving")
            # A same-filesystem directory rename hands off the batch atomically.
            # Trusted single-user share: do not edit a .ready folder or Archive
            # concurrently; the post-rename verification detects changed content.
            source.rename(destination)
            sync_dir(self.inbox)
            sync_dir(self.archive)
        verify(destination, expected)
        record = {**record, "status": "verified", "verified_at": now()}
        atomic_json(record_file, record)
        write_receipt(receipt_path, self.receipt_for(record))
        return {"name": name, "status": "verified", "bytes": expected["bytes"],
                "files": sum(e["type"] == "file" for e in expected["entries"]),
                "manifest_sha256": manifest_digest(expected),
                "receipt": str(receipt_path)}

    def scan(self, *, apply=False):
        with self.locked():
            results = []
            for name in self.names_ready():
                try:
                    results.append(self.process(name, apply=apply))
                except (ResidencyError, OSError, ValueError, KeyError) as exc:
                    results.append({"name": name, "status": "blocked", "reason": str(exc)})
            return results

    def verify_batch(self, name, *, repair_receipt=False):
        with self.locked():
            record = self.record(name)
            if record["status"] != "verified":
                raise ResidencyError("batch has not been verified; run watch --apply")
            verify(self.archive / valid_name(name), record["manifest"])
            if repair_receipt:
                write_receipt(self.receipts / (name + ".txt"), self.receipt_for(record))
            return {"name": name, "status": "verified", "bytes": record["manifest"]["bytes"],
                    "manifest_sha256": manifest_digest(record["manifest"]),
                    "receipt_present": (self.receipts / (name + ".txt")).is_file()}

    def status(self):
        with self.locked():
            disk = shutil.disk_usage(self.share)
            records = []
            for path in sorted(self.private.glob("*.json")):
                r = read_json(path)
                records.append({"name": r["name"], "status": r["status"], "bytes": r["manifest"]["bytes"],
                                "receipt_present": (self.receipts / (r["name"] + ".txt")).is_file()})
            return {"share": str(self.share), "available_bytes": disk.free,
                    "capacity_bytes": disk.total, "ready": self.names_ready(), "batches": records,
                    "note": "Verified records reflect the last Mac-side check. Run bridge verify to re-check bytes."}


def watch(bridge: Bridge, *, apply: bool, once: bool, interval_seconds: int):
    if interval_seconds < 1:
        raise ValueError("interval must be positive")
    while True:
        results = bridge.scan(apply=apply)
        if once or results:
            print(json.dumps({"time": now(), "mode": "apply" if apply else "preview", "batches": results}),
                  flush=True)
        if once:
            return
        time.sleep(interval_seconds)
