import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from residency.photos import PhotoArchive, archive_cycle, scan, verify_archive, RESERVE
from residency.phone_afc import MediaService, CrashService, media_path
from residency.store import ResidencyError

DEVICE = "a"*16
DIR = "DCIM/100APPLE"


class Camera:
    def __init__(self, files=None):
        self.files = {DIR + "/IMG_0001.HEIC": b"photo", DIR + "/IMG_0001.MOV": b"motion"} if files is None else files
        self.directories = {"DCIM", DIR}
        self.time = {}
        self.overrides = {}
        self.reads = 0

    def names(self, folder):
        return [path.rsplit("/", 1)[1] for path in self.directories | self.files.keys()
                if path.rpartition("/")[0] == folder] + [".", ".."]

    def info(self, path):
        if path in self.directories:
            return {"st_ifmt": "S_IFDIR"}
        return {"st_ifmt": "S_IFREG", "st_nlink": "1", "st_size": str(len(self.files[path])),
                "st_mtime": str(self.time.get(path, 1_800_000_000_000_000_000)),
                "st_birthtime": "1700000000000000000", **self.overrides.get(path, {})}

    def chunks(self, path, size):
        self.reads += 1
        yield self.files[path]


class PhotosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "archive"
        self.camera = Camera()
        self.archive = PhotoArchive(self.root, DEVICE)

    def copy(self):
        return archive_cycle(self.camera, self.archive)

    def test_scan_has_no_writes_or_reads(self):
        _, status = scan(self.camera)
        self.assertEqual(status["exported_files"], 2)
        self.assertEqual(status["exported_bytes"], 11)
        self.assertEqual(status["phone_files_deleted"], 0)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.camera.reads, 0)

    def test_double_read_verified_archive(self):
        result = self.copy()
        self.assertEqual(result["copied_files"], 2)
        self.assertEqual(result["fresh_remote_verifications"], 2)
        self.assertEqual(self.camera.reads, 4)
        review = json.loads((self.archive.path / "review.json").read_text())
        self.assertEqual(len(review["archive_files"]), 2)
        for row in review["archive_files"]:
            data = (self.archive.path / row["file"]).read_bytes()
            self.assertEqual(data, self.camera.files[row["source"]])
            self.assertEqual(row["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(verify_archive(self.archive)["verified_receipts"], 2)

    def test_repeat_avoids_transfer(self):
        self.copy()
        result = self.copy()
        self.assertEqual(result["unchanged_files"], 2)
        self.assertEqual(result["new_archive_bytes"], 0)
        self.assertEqual(result["fresh_remote_verifications"], 0)
        self.assertEqual(self.camera.reads, 4)

    def test_duplicate_content_across_paths(self):
        self.camera = Camera({DIR + "/a.jpg": b"same", DIR + "/b.jpg": b"same"})
        result = self.copy()
        self.assertEqual(result["deduplicated_files"], 1)
        self.assertEqual(result["copied_files"], 1)
        self.assertEqual(len(list(self.archive.objects.glob("*/*"))), 1)
        self.assertEqual(verify_archive(self.archive)["verified_receipts"], 2)

    def test_updated_source_keeps_old_version(self):
        self.copy()
        path = DIR + "/IMG_0001.HEIC"
        self.camera.files[path] = b"updated"
        self.camera.time[path] = 1_800_000_001_000_000_000
        result = self.copy()
        self.assertEqual(result["copied_files"], 1)
        self.assertEqual(verify_archive(self.archive)["verified_receipts"], 3)

    def test_removed_phone_source_does_not_delete_archive(self):
        self.copy()
        self.camera.files.clear()
        self.copy()
        self.assertEqual(verify_archive(self.archive)["verified_receipts"], 2)

    def test_second_remote_read_changed(self):
        self.camera = Camera({DIR + "/a.jpg": b"abc"})
        def chunks(path, size):
            self.camera.reads += 1
            yield b"abc" if self.camera.reads == 1 else b"xyz"
        self.camera.chunks = chunks
        with self.assertRaises(ResidencyError):
            self.copy()
        self.assertFalse(list(self.archive.receipts.glob("*.json")))
        self.assertFalse(list(self.archive.objects.glob("*/*")))

    def test_short_read_disconnect(self):
        self.camera.chunks = lambda *_: iter([b"x"])
        with self.assertRaises(ResidencyError):
            self.copy()
        self.assertFalse(list(self.archive.receipts.glob("*.json")))
        self.assertFalse(list(self.archive.path.glob(".pending-*")))

    def test_disk_full_before_copy(self):
        with patch("residency.photos.shutil.disk_usage", return_value=type("Disk", (), {"free": RESERVE})()):
            with self.assertRaises(ResidencyError):
                self.copy()
        self.assertEqual(self.camera.reads, 0)
        self.assertFalse(list(self.archive.receipts.glob("*.json")))

    def test_archive_corruption_never_overwritten(self):
        self.copy()
        item = next(self.archive.objects.glob("*/*"))
        item.write_bytes(b"corrupt")
        with self.assertRaises(ResidencyError):
            self.copy()
        self.assertEqual(item.read_bytes(), b"corrupt")

    def test_symlink_archive_root_rejected(self):
        target = self.root.parent / "target"
        target.mkdir(mode=0o700)
        self.root.symlink_to(target)
        with self.assertRaises(ResidencyError):
            self.copy()
        self.assertFalse(list(target.iterdir()))

    def test_filters_unknown_and_symlink(self):
        self.camera = Camera({DIR + "/a.jpg": b"photo", DIR + "/b.AAE": b"edit",
                              DIR + "/x.txt": b"other", DIR + "/link.jpg": b"no"})
        self.camera.overrides[DIR + "/link.jpg"] = {"st_ifmt": "S_IFLNK"}
        result = self.copy()
        self.assertEqual(result["exported_files"], 2)
        self.assertEqual(result["skipped_entries"], 2)

    def test_path_boundary_and_no_remove(self):
        for bad in ("/DCIM/a.jpg", "DCIM/../a.jpg", "DCIM/a/b/c/d/e.jpg",
                    "DCIM/.", "DCIM/a\\b.jpg", "Downloads/a.jpg"):
            with self.assertRaises(ResidencyError):
                media_path(bad)
        self.assertEqual(media_path("DCIM/100APPLE/IMG_1.HEIC"), b"/DCIM/100APPLE/IMG_1.HEIC")
        self.assertFalse(hasattr(MediaService, "remove_report"))
        self.assertEqual(MediaService._service, b"com.apple.afc")
        self.assertEqual(CrashService._service, b"com.apple.crashreportcopymobile")

    def test_receipt_write_failure_preserves_object_for_retry(self):
        with patch("residency.photos.atomic_json", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.copy()
        self.assertEqual(len(list(self.archive.objects.glob("*/*"))), 1)
        self.assertFalse(list(self.archive.receipts.glob("*.json")))
        result = self.copy()
        self.assertEqual(result["deduplicated_files"], 1)
        self.assertEqual(result["copied_files"], 1)

    def test_limited_copy_and_browser_review(self):
        result = archive_cycle(self.camera, self.archive, limit=1)
        self.assertEqual(result["exported_files"], 2)
        self.assertEqual(result["selected_for_archive"], 1)
        self.assertEqual(result["copied_files"], 1)
        review = (self.archive.path / "review.html").read_text()
        self.assertIn("Largest archived files", review)
        self.assertIn("not a complete Photos backup", review)

    def test_ambiguous_metadata_rechecks_the_current_version(self):
        path = DIR + "/a.jpg"
        self.camera = Camera({path: b"first"})
        self.copy()
        self.camera.files[path] = b"other"
        archive_cycle(self.camera, self.archive, recheck=True)

        # Either receipt may be listed first. Both versions must be recognized.
        for contents in (b"first", b"other"):
            with self.subTest(contents=contents):
                self.camera.files[path] = contents
                reads = self.camera.reads
                result = self.copy()
                review = json.loads((self.archive.path / "review.json").read_text())
                seen = [r["sha256"] for r in review["archive_files"] if r["seen_in_latest_scan"]]
                self.assertEqual(seen, [hashlib.sha256(contents).hexdigest()])
                self.assertEqual(result["rechecked_files"], 1)
                self.assertEqual(self.camera.reads - reads, 1)

        self.camera.chunks = lambda *_: iter([b"x"])
        with self.assertRaises(ResidencyError):
            self.copy()
        self.assertEqual(verify_archive(self.archive)["verified_receipts"], 2)

    def test_full_recheck_finds_same_size_and_timestamp_change(self):
        self.copy()
        result = archive_cycle(self.camera, self.archive, recheck=True)
        self.assertEqual(result["rechecked_files"], 2)
        self.camera.files[DIR + "/IMG_0001.HEIC"] = b"other"
        result = archive_cycle(self.camera, self.archive, recheck=True)
        self.assertEqual(result["copied_files"], 1)
        self.assertEqual(verify_archive(self.archive)["verified_receipts"], 3)
