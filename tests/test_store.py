import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from residency.cli import main
from residency.store import Store, ResidencyError, manifest, verified_copy


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "device"
        self.cold = self.base / "vault"
        self.store = Store.init(self.root, self.cold)

    def source(self, name="source", size=10):
        source = self.base / name
        source.mkdir()
        (source / "bundle.bin").write_bytes(b"x" * size)
        (source / "empty").mkdir()
        (source / "runner.py").write_text(
            'import os, pathlib\np=pathlib.Path(os.environ["RESIDENCY_STATE"])/"count"\n'
            'p.write_text(str((int(p.read_text()) if p.exists() else 0)+1))\n'
        )
        return source

    def register(self, name="one", size=10):
        source = self.source("src-" + name, size)
        self.store.register(name, source, [sys.executable, "runner.py"])
        return source

    def test_full_lifecycle_preserves_state_and_source(self):
        with self.store.locked():
            source = self.register()
            m = manifest(source)
            self.store.launch("one", [])
            self.assertEqual(self.store.offload("one"), m["bytes"])
            self.assertFalse((self.root / "hot/one").exists())
            self.assertEqual(manifest(self.cold / "one"), m)
            self.assertEqual((self.root / "state/one/count").read_text(), "1")
            self.assertEqual(self.store.launch("one", []), 0)
            self.assertEqual((self.root / "state/one/count").read_text(), "2")
            self.assertEqual(manifest(source), m)
            self.assertEqual(manifest(self.root / "hot/one"), m)

    def test_offload_is_idempotent(self):
        with self.store.locked():
            self.register()
            self.assertGreater(self.store.offload("one"), 0)
            self.assertEqual(self.store.offload("one"), 0)
            self.assertGreater(self.store.restore("one"), 0)
            self.assertEqual(self.store.restore("one"), 0)

    def test_corrupted_cold_prevents_offload(self):
        with self.store.locked():
            self.register()
            (self.cold / "one/bundle.bin").write_bytes(b"corrupt")
            with self.assertRaises(ResidencyError):
                self.store.offload("one")
            self.assertTrue((self.root / "hot/one/bundle.bin").exists())

    def test_modified_hot_prevents_offload(self):
        with self.store.locked():
            self.register()
            (self.root / "hot/one/bundle.bin").write_bytes(b"user edit")
            with self.assertRaises(ResidencyError):
                self.store.offload("one")
            self.assertEqual((self.root / "hot/one/bundle.bin").read_bytes(), b"user edit")

    def test_corrupted_restore_does_not_promote(self):
        with self.store.locked():
            self.register()
            self.store.offload("one")
            (self.cold / "one/bundle.bin").write_bytes(b"corrupt")
            with self.assertRaises(ResidencyError):
                self.store.restore("one")
            self.assertFalse((self.root / "hot/one").exists())

    def test_pin_protects_app_and_impossible_budget(self):
        with self.store.locked():
            self.register()
            self.store.pin("one", True)
            with self.assertRaises(ResidencyError):
                self.store.offload("one")
            with self.assertRaises(ValueError):
                self.store.plan(0)
            self.assertTrue((self.root / "hot/one").exists())
            self.store.pin("one", False)
            self.store.offload("one")

    def test_pin_restores_app(self):
        with self.store.locked():
            self.register()
            self.store.offload("one")
            self.store.pin("one", True)
            self.assertTrue((self.root / "hot/one").exists())
            self.assertTrue(self.store.meta("one")["pinned"])

    def test_plan_does_not_mutate(self):
        with self.store.locked():
            self.register()
            before = self.store.list()
            self.assertEqual([c.name for c in self.store.plan(0)], ["one"])
            self.assertEqual(self.store.list(), before)

    def test_sweep_preflights_all_victims(self):
        with self.store.locked():
            self.register("one")
            self.register("two")
            (self.cold / "two/bundle.bin").write_bytes(b"broken")
            with self.assertRaises(ResidencyError):
                self.store.sweep(0)
            self.assertTrue((self.root / "hot/one").exists())
            self.assertTrue((self.root / "hot/two").exists())

    def test_budgeted_run_preserves_reserved_app(self):
        with self.store.locked():
            self.register("one")
            self.register("two")
            self.store.offload("two")
            budget = self.store.meta("two")["manifest"]["bytes"]
            self.store.launch("two", [], budget)
            self.assertFalse((self.root / "hot/one").exists())
            self.assertTrue((self.root / "hot/two").exists())

    def test_budget_too_small_does_not_evict(self):
        with self.store.locked():
            self.register("one")
            self.register("two")
            with self.assertRaises(ValueError):
                self.store.launch("two", [], 0)
            self.assertTrue((self.root / "hot/one").exists())

    def test_wrong_vault_identity_fails_closed(self):
        with self.store.locked():
            self.register()
        (self.cold / ".residency-vault.json").write_text('{"id":"other"}')
        with self.assertRaises(ResidencyError):
            with self.store.locked():
                self.store.offload("one")
        self.assertTrue((self.root / "hot/one").exists())

    def test_hot_run_works_without_vault(self):
        with self.store.locked():
            self.register()
        self.cold.rename(self.base / "disconnected")
        with self.store.locked(needs_cold=False):
            self.assertEqual(self.store.launch("one", []), 0)
            self.assertEqual(len(self.store.list()), 1)
            with self.assertRaises(ResidencyError):
                self.store.offload("one")

    def test_cold_run_without_vault_fails_without_state_loss(self):
        with self.store.locked():
            self.register()
            self.store.launch("one", [])
            self.store.offload("one")
        self.cold.rename(self.base / "disconnected")
        with self.store.locked(needs_cold=False):
            with self.assertRaises(ResidencyError):
                self.store.launch("one", [])
        self.assertEqual((self.root / "state/one/count").read_text(), "1")

    def test_symlink_bundle_rejected(self):
        source = self.source()
        (source / "link").symlink_to(source / "bundle.bin")
        with self.store.locked(), self.assertRaises(ResidencyError):
            self.store.register("one", source, ["true"])
        self.assertFalse((self.cold / "one").exists())

    def test_hardlink_bundle_rejected(self):
        source = self.source()
        os.link(source / "bundle.bin", source / "linked.bin")
        with self.store.locked(), self.assertRaises(ResidencyError):
            self.store.register("one", source, ["true"])

    def test_path_traversal_name_rejected(self):
        with self.store.locked(), self.assertRaises(ResidencyError):
            self.store.register("../escape", self.source(), ["true"])

    def test_nested_source_rejected(self):
        with self.store.locked(), self.assertRaises(ResidencyError):
            self.store.register("one", self.root, ["true"])

    def test_duplicate_registration_does_not_overwrite(self):
        with self.store.locked():
            self.register()
            with self.assertRaises(ResidencyError):
                self.store.register("one", self.source(), ["true"])

    def test_failed_copy_does_not_publish_partial_destination(self):
        source = self.source()
        expected = manifest(source)
        dest = self.base / "target"
        with patch("residency.store.shutil.copytree", side_effect=OSError("simulated I/O error")):
            with self.assertRaises(OSError):
                verified_copy(source, dest, expected)
        self.assertFalse(dest.exists())
        self.assertFalse(list(self.base.glob(".stage-*")))

    def test_manifest_tracks_permissions(self):
        source = self.source()
        before = manifest(source)
        os.chmod(source / "runner.py", 0o700)
        self.assertNotEqual(before, manifest(source))

    def test_init_refuses_nested_or_nonempty_roots(self):
        nested = self.base / "other"
        with self.assertRaises(ResidencyError):
            Store.init(nested, nested / "cold")
        with self.assertRaises(ResidencyError):
            Store.init(self.root, self.base / "other-cold")

    def test_cli_dry_run_and_json(self):
        with self.store.locked():
            self.register()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = main(["--root", str(self.root), "sweep", "--budget-mib", "0"])
        self.assertEqual(rc, 0)
        self.assertTrue((self.root / "hot/one").exists())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--root", str(self.root), "status", "--json"]), 0)
        self.assertTrue(json.loads(out.getvalue())["apps"][0]["resident"])

    def test_desktop_snapshot_compatible_shape(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["snapshot", "--path", str(self.base)]), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["source"], "desktop-probe")
        device = data["devices"][0]
        self.assertGreater(device["capacity"], 0)
        self.assertGreaterEqual(device["free"], 0)
        self.assertLessEqual(device["free"], device["capacity"])
        self.assertNotIn(str(self.base), out.getvalue())
