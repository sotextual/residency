"""Opt-in free-space pressure controller for explicitly registered bundles."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import plistlib
import shutil
import sys
import time

from .policy import score
from .store import ResidencyError, Store, atomic_json


def distinct_filesystems(store: Store) -> bool:
    return store.hot.stat().st_dev != store.cold.stat().st_dev


def guard_cycle(store: Store, low: int, target: int, *, apply: bool = False,
                min_idle_seconds: int = 600, policy: str = "adaptive") -> dict:
    """Observe actual available bytes; relieve pressure only within the managed hot tier.

    The caller opts in to applying changes. Re-measure after each offload rather
    than assuming logical bundle bytes become filesystem-free bytes. The lock
    is nonblocking so actively launched apps are never interrupted by the guard.
    """
    if low < 0 or target < low or min_idle_seconds < 0:
        raise ValueError("require 0 <= low <= target and non-negative minimum idle time")
    if policy not in {"adaptive", "cost-aware", "lru"}:
        raise ValueError("unknown policy")
    report = {
        "time": datetime.now(timezone.utc).isoformat(), "mode": "apply" if apply else "preview",
        "low_bytes": low, "target_bytes": target, "free_before_bytes": None,
        "free_after_bytes": None, "measured_delta_bytes": None,
        "logical_evicted_bytes": 0, "planned": [], "evicted": [], "skipped": [],
        "status": "busy",
    }

    def measure():
        disk = shutil.disk_usage(store.hot)
        if disk.total <= 0:
            raise ResidencyError("hot filesystem reports invalid capacity")
        if target > disk.total:
            raise ResidencyError("target exceeds total hot filesystem capacity")
        return disk.free

    def finish(status):
        report["status"] = status
        before, after = report["free_before_bytes"], report["free_after_bytes"]
        if before is not None and after is not None:
            report["measured_delta_bytes"] = after - before
        return report

    try:
        with store.locked(needs_cold=False, blocking=False):
            initial = measure()
            report["free_before_bytes"] = report["free_after_bytes"] = initial
            if initial >= low:
                return finish("healthy")
            # A distinct filesystem is required; distinct filesystems can still
            # share physical capacity, which is why observed free bytes matter.
            try:
                store.require_cold()
                if not distinct_filesystems(store):
                    return finish("blocked_same_filesystem")
            except (ResidencyError, OSError, ValueError, KeyError) as exc:
                report["skipped"].append({"name": "vault", "reason": str(exc)})
                return finish("blocked_vault")

            now = time.time()
            candidates = []
            for meta in store.list():
                if not meta["resident"]:
                    continue
                app = store.to_candidate(meta)
                if app.pinned:
                    report["skipped"].append({"name": app.name, "reason": "pinned"})
                elif now - app.last_used < min_idle_seconds:
                    report["skipped"].append({"name": app.name, "reason": "recently launched"})
                elif app.size <= 0:
                    report["skipped"].append({"name": app.name, "reason": "empty bundle"})
                else:
                    candidates.append(app)
            if policy == "lru":
                candidates.sort(key=lambda a: (a.last_used, a.name))
            else:
                candidates.sort(key=lambda a: (score(a, now, cost_aware=policy == "cost-aware"), a.last_used, a.name))

            estimated = 0
            for app in candidates:
                if not apply and initial + estimated >= target:
                    break
                if apply and report["free_after_bytes"] >= target:
                    break
                report["planned"].append({"name": app.name, "logical_bytes": app.size})
                estimated += app.size
                if not apply:
                    continue
                try:
                    # Revalidate vault on each action. Store.offload also verifies
                    # both manifests just before deleting the resident copy.
                    store.require_cold()
                    if not distinct_filesystems(store):
                        return finish("blocked_same_filesystem")
                    released = store.offload(app.name)
                except (ResidencyError, OSError, ValueError, KeyError) as exc:
                    report["skipped"].append({"name": app.name, "reason": str(exc)})
                    # If the vault vanished, stop; a corrupted individual bundle
                    # can be skipped but no other files are ever touched.
                    try:
                        store.require_cold()
                    except (ResidencyError, OSError, ValueError, KeyError):
                        return finish("blocked_vault")
                    continue
                report["evicted"].append({"name": app.name, "logical_bytes": released})
                report["logical_evicted_bytes"] += released
                previous = report["free_after_bytes"]
                report["free_after_bytes"] = measure()
                if report["free_after_bytes"] <= previous:
                    # Do not evict everything when snapshots, clones, pooled storage
                    # or concurrent writes prevent a measurable improvement.
                    return finish("no_measured_progress")

            if not apply:
                return finish("preview")
            # Report actual, not assumed savings; unrelated concurrent filesystem
            # activity can affect this net measurement.
            report["free_after_bytes"] = measure()
            return finish("target_met" if report["free_after_bytes"] >= target else "target_unmet")
    except BlockingIOError:
        return finish("busy")


def watch(store: Store, low: int, target: int, *, apply: bool, once: bool,
          interval_seconds: int, min_idle_seconds: int, policy: str, record: bool = False):
    if interval_seconds < 1:
        raise ValueError("interval must be at least one second")
    while True:
        report = guard_cycle(store, low, target, apply=apply,
                             min_idle_seconds=min_idle_seconds, policy=policy)
        if record:
            # Replace one small status record; never accumulate an unbounded log
            # on the very filesystem whose space we monitor.
            atomic_json(store.root / "guardian-status.json", report)
        print(json.dumps(report, sort_keys=True), flush=True)
        if once:
            return
        time.sleep(interval_seconds)


def launchagent(store: Store, low_mib: int, target_mib: int, *, interval_seconds: int,
                min_idle_seconds: int, policy: str, apply: bool) -> bytes:
    """Generate (never install) a user-level macOS LaunchAgent configuration."""
    if low_mib < 0 or target_mib < low_mib or interval_seconds < 1 or min_idle_seconds < 0:
        raise ValueError("invalid guardian configuration")
    cmd = [sys.executable, "-m", "residency", "--root", str(store.root), "guard",
           "--min-free-mib", str(low_mib), "--target-free-mib", str(target_mib),
           "--min-idle-seconds", str(min_idle_seconds), "--policy", policy, "--once", "--record"]
    if apply:
        cmd.append("--apply")
    return plistlib.dumps({
        "Label": "org.residency.guardian", "ProgramArguments": cmd,
        "RunAtLoad": True, "StartInterval": interval_seconds,
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
        "ProcessType": "Background",
    })
