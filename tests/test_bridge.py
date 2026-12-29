import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from residency.bridge import Bridge, manifest_digest
from residency.cli import main
from residency.store import ResidencyError, atomic_json, manifest


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "bridge"
        self.bridge = Bridge.init(self.root)

    def upload(self, name="trip", ready=True):
        path = self.bridge.inbox / (name + (".ready" if ready else ".upload"))
        path.mkdir()
        (path / "one.jpg").write_bytes(b"original bytes")
        (path / "Documents").mkdir()
        (path / "Documents" / "notes.txt").write_bytes(b"hello")
        return path

    def test_init_structure_and_existing_rejected(self):
        self.assertTrue(self.bridge.inbox.is_dir())
        self.assertTrue(self.bridge.archive.is_dir())
        self.assertTrue(self.bridge.receipts.is_dir())
        self.assertNotEqual(self.bridge.private.parent, self.bridge.share)
        with self.assertRaises(ResidencyError):
            Bridge.init(self.root)

    def test_unfinished_upload_ignored(self):
        source = self.upload(ready=False)
        self.assertEqual(self.bridge.scan(apply=True), [])
        self.assertTrue(source.exists())
        self.assertFalse((self.bridge.archive / "trip").exists())

    def test_preview_never_moves_or_writes_journal(self):
        source = self.upload()
        result = self.bridge.scan()
        self.assertEqual(result[0]["status"], "preview")
        self.assertTrue(source.exists())
        self.assertFalse((self.bridge.archive / "trip").exists())
        self.assertFalse(self.bridge.record_path("trip").exists())

    def test_end_to_end_verified_archive_and_receipt(self):
        source = self.upload()
        expected = manifest(source)
        result = self.bridge.scan(apply=True)[0]
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["files"], 2)
        self.assertEqual(result["manifest_sha256"], manifest_digest(expected))
        self.assertFalse(source.exists())
        self.assertEqual(manifest(self.bridge.archive / "trip"), expected)
        self.assertEqual(self.bridge.verify_batch("trip")["status"], "verified")
        receipt = (self.bridge.receipts / "trip.txt").read_text()
        self.assertIn("Mac-SIDE ARCHIVE RECEIPT".upper(), receipt.upper())
        self.assertIn("not a checksum of your iPhone originals", receipt)
        self.assertEqual(self.bridge.scan(apply=True), [])

    def test_duplicate_id_preserves_new_upload_and_old_archive(self):
        self.upload()
        self.bridge.scan(apply=True)
        new = self.upload()
        (new / "one.jpg").write_bytes(b"new data")
        result = self.bridge.scan(apply=True)[0]
        self.assertEqual(result["status"], "blocked")
        self.assertEqual((new / "one.jpg").read_bytes(), b"new data")
        self.assertEqual((self.bridge.archive / "trip" / "one.jpg").read_bytes(), b"original bytes")

    def test_existing_destination_not_overwritten(self):
        source = self.upload()
        dest = self.bridge.archive / "trip"
        dest.mkdir()
        (dest / "existing").write_bytes(b"keep")
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "blocked")
        self.assertTrue(source.exists())
        self.assertEqual((dest / "existing").read_bytes(), b"keep")

    def test_symlink_batch_content_rejected(self):
        source = self.upload()
        (source / "escape").symlink_to(self.root / ".bridge.json")
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "blocked")
        self.assertTrue(source.exists())

    def test_symlink_batch_directory_rejected(self):
        (self.bridge.inbox / "evil.ready").symlink_to(self.bridge.archive, target_is_directory=True)
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "blocked")

    def test_hardlink_rejected(self):
        source = self.upload()
        os.link(source / "one.jpg", source / "second.jpg")
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "blocked")
        self.assertTrue(source.exists())

    def test_empty_batch_rejected(self):
        (self.bridge.inbox / "empty.ready").mkdir()
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "blocked")

    def test_path_traversal_invalid_name(self):
        with self.assertRaises(ResidencyError):
            self.bridge.verify_batch("../evil")

    def test_recover_prepared_journal_before_rename(self):
        source = self.upload()
        atomic_json(self.bridge.record_path("trip"), {"name":"trip","status":"prepared",
                    "prepared_at":"test","manifest":manifest(source)})
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "verified")
        self.assertFalse(source.exists())

    def test_recover_after_rename_before_receipt(self):
        source = self.upload()
        expected = manifest(source)
        atomic_json(self.bridge.record_path("trip"), {"name":"trip","status":"prepared",
                    "prepared_at":"test","manifest":expected})
        source.rename(self.bridge.archive / "trip")
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "verified")
        self.assertEqual(manifest(self.bridge.archive / "trip"), expected)
        self.assertTrue((self.bridge.receipts / "trip.txt").exists())

    def test_recover_missing_receipt_from_verified_journal(self):
        self.upload()
        self.bridge.scan(apply=True)
        receipt = self.bridge.receipts / "trip.txt"
        receipt.unlink()
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "already_verified")
        self.assertTrue(receipt.exists())

    def test_changed_prepared_source_fails_closed(self):
        source = self.upload()
        atomic_json(self.bridge.record_path("trip"), {"name":"trip","status":"prepared",
                    "prepared_at":"test","manifest":manifest(source)})
        (source / "one.jpg").write_bytes(b"changed")
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "blocked")
        self.assertTrue(source.exists())

    def test_tampered_archive_does_not_verify(self):
        self.upload()
        self.bridge.scan(apply=True)
        (self.bridge.archive / "trip" / "one.jpg").write_bytes(b"changed")
        with self.assertRaises(ResidencyError):
            self.bridge.verify_batch("trip")

    def test_does_not_overwrite_receipt(self):
        source = self.upload()
        receipt = self.bridge.receipts / "trip.txt"
        receipt.write_text("unrelated")
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"], "blocked")
        self.assertTrue(source.exists())
        self.assertEqual(receipt.read_text(), "unrelated")

    def test_status_and_cli(self):
        self.upload()
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(["bridge","--directory",str(self.root),"watch","--once","--apply"]),0)
        report=json.loads(stdout.getvalue())
        self.assertEqual(report["batches"][0]["status"],"verified")
        status=self.bridge.status()
        self.assertEqual(status["batches"][0]["status"],"verified")
        self.assertGreater(status["capacity_bytes"],0)
        self.assertTrue(status["batches"][0]["receipt_present"])

    def test_atomic_rename_failure_leaves_prepared_source_recoverable(self):
        source = self.upload()
        with patch.object(Path,"rename",side_effect=OSError("simulated failure")):
            result=self.bridge.scan(apply=True)[0]
        self.assertEqual(result["status"],"blocked")
        self.assertTrue(source.exists())
        self.assertEqual(self.bridge.record("trip")["status"],"prepared")
        self.assertEqual(self.bridge.scan(apply=True)[0]["status"],"verified")
