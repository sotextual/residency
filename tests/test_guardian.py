"""Pressure control tests use deterministic disk measurements, not fake hardware claims."""
from collections import namedtuple
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

from residency.guardian import guard_cycle, launchagent, watch
from residency.store import Store, ResidencyError

Usage = namedtuple("Usage", "total used free")


class GuardianTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = Store.init(self.base / "hot", self.base / "cold")

    def add(self, name, size=100, *, pinned=False):
        source = self.base / ("source-" + name)
        source.mkdir()
        (source / "payload").write_bytes(b"a" * size)
        with self.store.locked():
            self.store.register(name, source, ["true"])
            if pinned:
                self.store.pin(name, True)
        return source

    def cycle(self, free, *, apply=True, low=100, target=200, min_idle=0, separate=True):
        readings = [Usage(1000, 1000-n, n) for n in free]
        with patch("residency.guardian.shutil.disk_usage", side_effect=readings), \
             patch("residency.guardian.distinct_filesystems", return_value=separate):
            return guard_cycle(self.store, low, target, apply=apply, min_idle_seconds=min_idle)

    def test_healthy_never_offloads(self):
        self.add("one")
        result = self.cycle([100])
        self.assertEqual(result["status"], "healthy")
        self.assertTrue((self.store.hot / "one").exists())

    def test_preview_never_offloads(self):
        self.add("one", 150)
        result = self.cycle([50], apply=False)
        self.assertEqual(result["status"], "preview")
        self.assertEqual(result["planned"][0]["name"], "one")
        self.assertEqual(result["logical_evicted_bytes"], 0)
        self.assertTrue((self.store.hot / "one").exists())

    def test_automatic_measured_reclaim_preserves_source_and_state(self):
        source = self.add("one", 150)
        state = self.store.states / "one" / "user.txt"
        state.write_text("keep me")
        result = self.cycle([50, 205, 206])
        self.assertEqual(result["status"], "target_met")
        self.assertEqual(result["measured_delta_bytes"], 156)
        self.assertEqual(result["logical_evicted_bytes"], 150)
        self.assertFalse((self.store.hot / "one").exists())
        self.assertTrue((self.store.cold / "one" / "payload").exists())
        self.assertTrue((source / "payload").exists())
        self.assertEqual(state.read_text(), "keep me")

    def test_stops_as_soon_as_target_reached(self):
        self.add("one", 170)
        self.add("two", 100)
        result = self.cycle([50, 220, 220])
        self.assertEqual(len(result["evicted"]), 1)
        self.assertEqual(result["status"], "target_met")

    def test_no_measured_progress_stops_before_more_evictions(self):
        self.add("one", 150)
        self.add("two", 100)
        result = self.cycle([50, 50])
        self.assertEqual(result["status"], "no_measured_progress")
        self.assertEqual(len(result["evicted"]), 1)
        self.assertTrue((self.store.hot / "two").exists() or (self.store.hot / "one").exists())

    def test_same_filesystem_blocks_automatic_eviction(self):
        self.add("one")
        result = self.cycle([50], separate=False)
        self.assertEqual(result["status"], "blocked_same_filesystem")
        self.assertTrue((self.store.hot / "one").exists())

    def test_pinned_and_recent_are_protected(self):
        self.add("one", pinned=True)
        self.add("two")
        result = self.cycle([50, 50], min_idle=600)
        self.assertEqual(result["status"], "target_unmet")
        self.assertEqual(len(result["skipped"]), 2)
        self.assertFalse(result["evicted"])

    def test_missing_vault_blocks(self):
        self.add("one")
        self.store.cold.rename(self.base / "disconnected")
        result = self.cycle([50])
        self.assertEqual(result["status"], "blocked_vault")
        self.assertTrue((self.store.hot / "one").exists())

    def test_corrupt_bundle_skipped(self):
        self.add("one")
        (self.store.cold / "one" / "payload").write_bytes(b"corrupt")
        result = self.cycle([50, 50])
        self.assertEqual(result["status"], "target_unmet")
        self.assertFalse(result["evicted"])
        self.assertTrue((self.store.hot / "one").exists())

    def test_modified_hot_bundle_skipped(self):
        self.add("one")
        (self.store.hot / "one" / "payload").write_bytes(b"modified")
        result = self.cycle([50, 50])
        self.assertEqual(result["status"], "target_unmet")
        self.assertEqual((self.store.hot / "one" / "payload").read_bytes(), b"modified")

    def test_busy_store_skips(self):
        with patch.object(self.store, "locked", side_effect=BlockingIOError()):
            result = guard_cycle(self.store, 100, 200, apply=True)
        self.assertEqual(result["status"], "busy")
        self.assertEqual(result["logical_evicted_bytes"], 0)

    def test_target_larger_than_capacity_refuses(self):
        self.add("one")
        with self.assertRaises(ResidencyError):
            self.cycle([50], target=1001)
        self.assertTrue((self.store.hot / "one").exists())

    def test_bad_thresholds_refuse(self):
        with self.assertRaises(ValueError):
            guard_cycle(self.store, 200, 100)

    def test_launchagent_is_preview_unless_explicit_and_has_bounded_output(self):
        d = plistlib.loads(launchagent(self.store, 100, 200, interval_seconds=60,
                                     min_idle_seconds=10, policy="adaptive", apply=False))
        self.assertNotIn("--apply", d["ProgramArguments"])
        self.assertIn("--record", d["ProgramArguments"])
        self.assertEqual(d["StandardOutPath"], "/dev/null")
        d = plistlib.loads(launchagent(self.store, 100, 200, interval_seconds=60,
                                     min_idle_seconds=10, policy="adaptive", apply=True))
        self.assertIn("--apply", d["ProgramArguments"])
        self.assertEqual(d["StartInterval"], 60)

    def test_watch_record_replaces_latest_status(self):
        result={"status":"healthy","free_before_bytes":300}
        with patch("residency.guardian.guard_cycle", return_value=result):
            watch(self.store, 100, 200, apply=False, once=True, interval_seconds=1,
                  min_idle_seconds=0, policy="lru", record=True)
        self.assertEqual(json.loads((self.store.root/"guardian-status.json").read_text()), result)
