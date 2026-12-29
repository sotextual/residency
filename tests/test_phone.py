import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from residency.phone import cycle, eligible, GIB, MAX_BYTES, MIN_AGE
from residency.phone_afc import CrashService, report_name
from residency.store import ResidencyError

NOW = 1_800_000_000


class FakePhone:
    def __init__(self, files=None, free=GIB):
        self.files = {"old.ips": b"diagnostic bytes"} if files is None else files
        self.free = free
        self.removed = []
        self.overrides = {}
        self.reads = 0

    def space(self):
        return self.free, 128*GIB

    def names(self):
        return list(self.files)

    def info(self, name):
        return {"st_ifmt": "S_IFREG", "st_nlink": "1",
                "st_mtime": str((NOW - MIN_AGE - 3600)*10**9),
                "st_size": str(len(self.files[name])), **self.overrides.get(name, {})}

    def chunks(self, name, size):
        self.reads += 1
        yield self.files[name]

    def remove_report(self, name):
        self.removed.append(name)
        self.free += len(self.files.pop(name))


class PhoneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "private"
        self.phone = FakePhone()

    def run_cycle(self, apply=False):
        return cycle(self.phone, self.root, "device-test", apply=apply, now=NOW)

    def test_preview_is_nonmutating(self):
        r = self.run_cycle()
        self.assertTrue(r["pressure"])
        self.assertEqual(r["eligible_reports"], 1)
        self.assertEqual(self.phone.removed, [])
        self.assertEqual(self.phone.reads, 0)
        self.assertFalse(self.root.exists())

    def test_verified_removal_measures_delta(self):
        data = self.phone.files["old.ips"]
        r = self.run_cycle(True)
        self.assertEqual(self.phone.removed, ["old.ips"])
        self.assertEqual(r["observed_free_change_bytes"], len(data))
        receipt = next(self.root.glob("report-*/receipt.json"))
        meta = json.loads(receipt.read_text())
        self.assertEqual(meta["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(meta["state"], "remove-acknowledged")
        self.assertEqual((receipt.parent / "report").read_bytes(), data)

    def test_healthy_never_removes(self):
        self.phone.free = 11*GIB
        self.run_cycle(True)
        self.assertFalse(self.phone.removed)
        self.assertFalse(self.root.exists())

    def test_paths_and_nonregular_files_never_removed(self):
        self.phone = FakePhone({n: b"x" for n in ("../bad.ips", "folder/a.ips", "a.pdf", "link.ips", "hard.ips", "fresh.ips", "old.crash")})
        self.phone.overrides = {"link.ips": {"st_ifmt": "S_IFLNK"},
                               "hard.ips": {"st_nlink": "2"},
                               "fresh.ips": {"st_mtime": str(NOW*10**9)}}
        self.run_cycle(True)
        self.assertEqual(self.phone.removed, ["old.crash"])

    def test_reject_unknown_metadata(self):
        self.phone.overrides = {"old.ips": {"st_mtime": "0"}}
        self.run_cycle(True)
        self.assertFalse(self.phone.removed)
        self.assertIsNone(eligible({"st_size": "1"}, NOW))

    def test_second_read_changes(self):
        def chunks(name, size):
            self.phone.reads += 1
            yield b"x"*size if self.phone.reads == 2 else self.phone.files[name]
        self.phone.chunks = chunks
        with self.assertRaises(ResidencyError):
            self.run_cycle(True)
        self.assertFalse(self.phone.removed)

    def test_partial_copy_never_removes(self):
        self.phone.chunks = lambda name, size: iter([b"x"])
        with self.assertRaises(ResidencyError):
            self.run_cycle(True)
        self.assertFalse(self.phone.removed)

    def test_receipt_must_be_durable_before_remove(self):
        with patch("residency.phone.atomic_json", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.run_cycle(True)
        self.assertFalse(self.phone.removed)

    def test_prepared_receipt_exists_if_removal_fails(self):
        def fail(name):
            raise ResidencyError("disconnected")
        self.phone.remove_report = fail
        with self.assertRaises(ResidencyError):
            self.run_cycle(True)
        meta = json.loads(next(self.root.glob("report-*/receipt.json")).read_text())
        self.assertEqual(meta["state"], "verified-before-removal")

    def test_archive_permissions(self):
        self.root.mkdir(mode=0o755)
        with self.assertRaises(ResidencyError):
            self.run_cycle(True)
        self.assertFalse(self.phone.removed)

    def test_archive_symlink_rejected(self):
        target = self.root.parent / "other"
        target.mkdir(mode=0o700)
        self.root.symlink_to(target)
        with self.assertRaises(ResidencyError):
            self.run_cycle(True)
        self.assertFalse(self.phone.removed)

    def test_cap_and_target(self):
        self.phone = FakePhone({f"log-{i}.ips": b"x" for i in range(40)})
        r = self.run_cycle(True)
        self.assertEqual(r["archived_reports"], 32)

    def test_large_report_skipped(self):
        self.phone.overrides = {"old.ips": {"st_size": str(MAX_BYTES + 1)}}
        self.run_cycle(True)
        self.assertFalse(self.phone.removed)

    def test_no_gain_not_claimed(self):
        def remove(name):
            self.phone.removed.append(name)
            self.phone.files.pop(name)
        self.phone.remove_report = remove
        r = self.run_cycle(True)
        self.assertEqual(r["observed_free_change_bytes"], 0)
        self.assertGreater(r["archived_report_bytes"], 0)

    def test_service_path_validator(self):
        for n in ("../bad.ips", "a/b.ips", "/x.ips", ".", "x.ips\x00", "x.jpg"):
            self.assertFalse(report_name(n))
            with self.assertRaises(ResidencyError):
                CrashService._path(n)
        self.assertEqual(CrashService._path("system-2025.ips"), b"/system-2025.ips")

    def test_metadata_recheck(self):
        original = self.phone.info
        calls = 0
        def info(name):
            nonlocal calls
            calls += 1
            data = original(name)
            if calls >= 4:
                data["st_mtime"] = str(NOW*10**9)
            return data
        self.phone.info = info
        with self.assertRaises(ResidencyError):
            self.run_cycle(True)
        self.assertFalse(self.phone.removed)
