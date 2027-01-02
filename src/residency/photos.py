"""Private, content-addressed USB DCIM archiver. Never writes to the phone."""
from __future__ import annotations

import contextlib
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from urllib.parse import quote

from .phone_afc import MediaService, choose_device, media_path, safe_component
from .store import ResidencyError, atomic_json, sync_dir

SUFFIXES = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".tiff", ".tif", ".dng",
            ".raw", ".bmp", ".webp", ".avif", ".mov", ".mp4", ".m4v", ".avi", ".3gp", ".aae"}
HASH = re.compile(r"[0-9a-f]{64}\Z")
RESERVE = 1024**3
MAX_ENTRIES = 100_000


def h(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def identity(meta):
    try:
        size = int(meta["st_size"])
        mtime = int(meta["st_mtime"])
        birth = int(meta.get("st_birthtime", "0"))
        nlink = int(meta["st_nlink"])
    except (KeyError, ValueError, TypeError) as exc:
        raise ResidencyError("Missing or invalid media metadata.") from exc
    if meta.get("st_ifmt") != "S_IFREG" or nlink != 1 or size <= 0 or mtime <= 0 or birth < 0:
        raise ResidencyError("Media is not a stable nonempty single-link regular file.")
    return {"size": size, "mtime_ns": mtime, "birth_ns": birth}


def inventory(phone):
    files = []
    skipped = 0
    seen = 0
    if phone.info("DCIM").get("st_ifmt") != "S_IFDIR":
        raise ResidencyError("DCIM is not an exported directory.")
    pending = ["DCIM"]
    while pending:
        parent = pending.pop()
        for name in sorted(set(phone.names(parent))):
            if name in {".", ".."}:
                continue
            seen += 1
            if seen > MAX_ENTRIES:
                raise ResidencyError("Camera inventory exceeds safety limit.")
            if not safe_component(name) or parent.count("/") >= 4:
                skipped += 1
                continue
            path = parent + "/" + name
            media_path(path)
            meta = phone.info(path)
            if meta.get("st_ifmt") == "S_IFDIR":
                pending.append(path)
            elif Path(name).suffix.lower() in SUFFIXES:
                try:
                    files.append((path, identity(meta)))
                except ResidencyError:
                    skipped += 1
            else:
                skipped += 1
    return sorted(files), skipped


def ensure_private(path):
    path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ResidencyError("Archive directories must be private, user-owned, non-symlink directories (0700).")


def local_identity(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 or st.st_mode & 0o077:
        raise ResidencyError("Archive object must be a private single-link regular file.")
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def digest_chunks(chunks, size, output=None):
    digest = hashlib.sha256()
    count = 0
    for chunk in chunks:
        count += len(chunk)
        if count > size:
            raise ResidencyError("Media grew during read.")
        digest.update(chunk)
        if output is not None and output.write(chunk) != len(chunk):
            raise ResidencyError("Short archive write.")
    if count != size:
        raise ResidencyError("Incomplete media read.")
    return digest.hexdigest()


def digest_file(path, size, cache=None):
    original = local_identity(path)
    if original[2] != size:
        raise ResidencyError("Archive file has an unexpected length.")
    if cache is not None and original in cache:
        return cache[original]
    with path.open("rb") as stream:
        digest = digest_chunks(iter(lambda: stream.read(1024*1024), b""), size)
    if original != local_identity(path):
        raise ResidencyError("Archive file changed while verifying.")
    if cache is not None:
        cache[original] = digest
    return digest


class PhotoArchive:
    """Per-device private archive. One object per full content hash; persistent version receipts."""
    def __init__(self, root, device):
        if not re.fullmatch(r"[0-9a-f]{16}", device):
            raise ResidencyError("Invalid archive device key.")
        self.root = root.expanduser()
        self.device = device
        self.path = self.root / device
        self.objects = self.path / "media"
        self.receipts = self.path / "receipts"
        self.cache = {}

    @contextlib.contextmanager
    def locked(self):
        if not self.root.parent.is_dir():
            raise ResidencyError("Archive parent is missing; mount the intended drive first.")
        ensure_private(self.root)
        ensure_private(self.path)
        ensure_private(self.objects)
        ensure_private(self.receipts)
        for p in (self.root.parent, self.root, self.path):
            sync_dir(p)
        import fcntl
        fd = os.open(self.path / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ResidencyError("Another photo archive process is using this device archive.") from exc
            yield self
        finally:
            os.close(fd)

    def receipt_path(self, path, digest):
        return self.receipts / (h(path) + "-" + digest + ".json")

    def load_receipts(self):
        records = {}
        for file in self.receipts.glob("*.json"):
            local_identity(file)
            with file.open("r", encoding="utf-8") as stream:
                row = json.load(stream)
            try:
                path, digest = row["source_path"], row["sha256"]
                meta, name = row["metadata"], row["filename"]
                media_path(path)
                if not HASH.fullmatch(digest) or not safe_component(name):
                    raise ValueError("invalid object")
                if file != self.receipt_path(path, digest) or row["device"] != self.device or row["schema"] != 1:
                    raise ValueError("invalid receipt identity")
                if set(meta) != {"size", "mtime_ns", "birth_ns"} or any(type(x) is not int for x in meta.values()) or meta["size"] <= 0:
                    raise ValueError("invalid media metadata")
            except (KeyError, TypeError, ValueError) as exc:
                raise ResidencyError("Invalid photo receipt. No files will be overwritten.") from exc
            records.setdefault(path, []).append(row)
        return records

    def object_path(self, digest, name):
        if not HASH.fullmatch(digest) or not safe_component(name):
            raise ResidencyError("Invalid photo object path.")
        folder = self.objects / digest
        ensure_private(folder)
        return folder / name

    def existing_object(self, digest):
        folder = self.objects / digest
        if not folder.exists() and not folder.is_symlink():
            return None
        ensure_private(folder)
        entries = list(folder.iterdir())
        if not entries:
            return None
        if len(entries) != 1 or not safe_component(entries[0].name):
            raise ResidencyError("Ambiguous photo object; no overwrite.")
        return entries[0]

    def verify_row(self, row):
        path = self.object_path(row["sha256"], row["filename"])
        if digest_file(path, row["metadata"]["size"], self.cache) != row["sha256"]:
            raise ResidencyError("Archive hash mismatch. Keep your phone originals.")
        return path

    def copy(self, phone, source, meta, known, recheck=False):
        size = meta["size"]
        matches = [row for row in known if row["metadata"] == meta]
        if matches:
            for row in matches:
                self.verify_row(row)
            if identity(phone.info(source)) != meta:
                raise ResidencyError("Phone media changed during scan.")
            if len(matches) == 1 and not recheck:
                return matches[0], "unchanged"
            # Identical metadata can describe different versions. Receipt order
            # cannot tell us which one is on the phone, so hash the source once.
            digest = digest_chunks(phone.chunks(source, size), size)
            if identity(phone.info(source)) != meta:
                raise ResidencyError("Phone media changed during recheck.")
            for row in matches:
                if digest == row["sha256"]:
                    return row, "rechecked"
        # Reserve free laptop space; no intentional filling of either device.
        if shutil.disk_usage(self.objects).free < size + RESERVE:
            raise ResidencyError("Mac needs more free space or an external archive drive. Phone unchanged.")
        if identity(phone.info(source)) != meta:
            raise ResidencyError("Phone media changed before copy.")
        fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=self.path)
        temp = Path(temporary)
        try:
            with os.fdopen(fd, "wb") as stream:
                digest = digest_chunks(phone.chunks(source, size), size, stream)
                stream.flush()
                os.fsync(stream.fileno())
            if digest_file(temp, size) != digest:
                raise ResidencyError("Local media verification failed.")
            if identity(phone.info(source)) != meta or digest_chunks(phone.chunks(source, size), size) != digest or identity(phone.info(source)) != meta:
                raise ResidencyError("Phone media changed during verification.")
            object_file = self.existing_object(digest)
            if object_file is None:
                object_file = self.object_path(digest, Path(source).name)
                # Same-filesystem atomic rename inside the private, locked archive.
                # The dedicated digest directory is empty; no existing object is replaced.
                if object_file.exists() or object_file.is_symlink():
                    raise ResidencyError("Archive object unexpectedly exists.")
                temp.rename(object_file)
                sync_dir(object_file.parent)
                sync_dir(self.objects)
                result = "copied"
            else:
                if digest_file(object_file, size, self.cache) != digest:
                    raise ResidencyError("Existing object hash mismatch; no overwrite.")
                result = "deduplicated"
            row = {"schema": 1, "device": self.device, "source_path": source,
                   "metadata": meta, "filename": object_file.name, "sha256": digest,
                   "verified_at": datetime.now(timezone.utc).isoformat()}
            atomic_json(self.receipt_path(source, digest), row)
            return row, result
        finally:
            if temp.exists():
                temp.unlink()

    def review(self, records, active=None):
        # Do not expose paths or filenames to stdout; local receipt catalog only.
        rows = [row for versions in records.values() for row in versions]
        # Verification is about exported files, not the phone's complete Photos library.
        export = {"schema": 1, "device": self.device, "archive_files": [
            {"source": row["source_path"], "file": "media/" + row["sha256"] + "/" + row["filename"],
             "bytes": row["metadata"]["size"], "sha256": row["sha256"],
             "seen_in_latest_scan": None if active is None else (row["source_path"], row["sha256"]) in active}
            for row in sorted(rows, key=lambda x: (x["source_path"], x["verified_at"]))],
            "warning": "DCIM export only. Verify full-resolution media, Live Photo pairs, iCloud sync, and an independent backup before removing originals."}
        atomic_json(self.path / "review.json", export)
        # Local HTML only, escaped source values; no scripts, telemetry, or assets.
        fd, temporary = tempfile.mkstemp(prefix=".review-", dir=self.path)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write("""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Residency media archive</title><style>
body{font:16px system-ui,sans-serif;max-width:1000px;margin:32px auto;padding:0 20px;color:#202322;background:#faf9f6}
h1{letter-spacing:-.04em}p{line-height:1.5}table{width:100%;border-collapse:collapse}
td,th{text-align:left;padding:12px 8px;border-bottom:1px solid #ddd;overflow-wrap:anywhere}
th{font-size:.8rem;color:#555}a{color:#126449}.warn{padding:16px;background:#fff2cf;border-radius:8px}
small{color:#555}td:nth-child(2){white-space:nowrap}</style>
<h1>Residency media archive</h1><p class="warn">Archived DCIM exports — not a complete Photos backup.
Before deleting anything, open your full-resolution files, check Live Photo pairs and edits,
and make a separate verified backup. iCloud Photos deletion syncs across devices.
Residency never deletes phone originals.</p><h2>Largest archived files</h2>
<table><thead><tr><th>Source file</th><th>Size</th><th>Local copy</th></tr></thead><tbody>""")
                for item in sorted(export["archive_files"], key=lambda x: -x["bytes"]):
                    stream.write(f'<tr><td>{html.escape(item["source"])}</td><td>{item["bytes"]/1e6:,.2f} MB</td>'
                                 f'<td><a href="{html.escape(quote(item["file"], safe="/"), quote=True)}">Open file</a></td></tr>')
                stream.write("</tbody></table></html>")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path / "review.html")
            sync_dir(self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def scan(phone):
    files, skipped = inventory(phone)
    return files, {"exported_files": len(files), "exported_bytes": sum(m["size"] for _, m in files),
                   "skipped_entries": skipped,
                   "phone_files_deleted": 0,
                   "note": "Exported DCIM files only, not complete Photos library or guaranteed reclaimable bytes."}


def archive_cycle(phone, archive, progress=None, limit=None, recheck=False):
    files, result = scan(phone)
    if limit is not None:
        if limit < 1:
            raise ValueError("Limit must be positive.")
        files = sorted(files, key=lambda item: (item[1]["size"], item[0]))[:limit]
    result["selected_for_archive"] = len(files)
    result.update({"copied_files": 0, "deduplicated_files": 0, "unchanged_files": 0, "rechecked_files": 0,
                   "new_archive_bytes": 0, "archived_current_metadata_matches": 0, "archived_logical_bytes": 0, "fresh_remote_verifications": 0})
    with archive.locked():
        records = archive.load_receipts()
        active = set()
        for path, meta in files:
            row, action = archive.copy(phone, path, meta, records.get(path, []), recheck=recheck)
            result[action + "_files"] += 1
            if action == "copied":
                result["new_archive_bytes"] += meta["size"]
            result["archived_current_metadata_matches"] += 1
            result["archived_logical_bytes"] += meta["size"]
            if action != "unchanged":
                result["fresh_remote_verifications"] += 1
            if progress:
                progress(result["archived_current_metadata_matches"], len(files))
            active.add((path, row["sha256"]))
            records[path] = [x for x in records.get(path, []) if x["sha256"] != row["sha256"]] + [row]
        archive.review(records, active if len(files) == result["exported_files"] else None)
    result["archive"] = str(archive.path)
    result["review"] = str(archive.path / "review.html")
    return result


def verify_archive(archive):
    if not archive.path.is_dir() or archive.path.is_symlink():
        raise ResidencyError("No existing private device archive to verify.")
    with archive.locked():
        records = archive.load_receipts()
        count = 0
        for versions in records.values():
            for row in versions:
                archive.verify_row(row)
                count += 1
        archive.review(records)
    return {"verified_receipts": count, "phone_files_deleted": 0, "archive": str(archive.path),
            "note": "Matches local archive receipts; not an independent backup or proof of complete library."}


def run(udid, root, action, *, watch=False, interval=300, limit=None, device_key=None, recheck=False):
    if interval < 30 or (watch and (limit is not None or recheck)):
        raise ValueError("Interval must be at least 30 seconds; limit and recheck are one-time options.")
    if action == "verify":
        if device_key and udid:
            raise ValueError("Choose either device key or connected UDID, not both.")
        if udid:
            device_key = h(choose_device(udid))[:16]
        elif not device_key:
            archive_root = root.expanduser()
            if not archive_root.is_dir() or archive_root.is_symlink():
                raise ResidencyError("No existing archive to verify.")
            choices = [p.name for p in archive_root.iterdir() if re.fullmatch(r"[0-9a-f]{16}", p.name) and p.is_dir() and not p.is_symlink()]
            if len(choices) != 1:
                raise ResidencyError("Select one existing device archive with --device-key.")
            device_key = choices[0]
        print(json.dumps(verify_archive(PhotoArchive(root, device_key)), indent=2), flush=True)
        return
    selected = choose_device(udid)
    archive = PhotoArchive(root, h(selected)[:16])
    while True:
        try:
            with MediaService(selected) as phone:
                if action == "status":
                    _, result = scan(phone)
                else:
                    def progress(done, total):
                        if done == 1 or done % 25 == 0 or done == total:
                            print(f"Archived/checking: {done}/{total} exported files", file=sys.stderr, flush=True)
                    result = archive_cycle(phone, archive, progress=progress, limit=limit, recheck=recheck)
                print(json.dumps(result, indent=2), flush=True)
        except (ResidencyError, OSError, ValueError, KeyError) as exc:
            if not watch:
                raise
            print(json.dumps({"status": "unavailable", "message": str(exc), "phone_files_deleted": 0}), flush=True)
        if not watch:
            return
        time.sleep(interval)
