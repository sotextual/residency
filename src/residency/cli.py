"""Command line interface."""
import argparse
import json
import os
from pathlib import Path
import sys
import shutil
from datetime import datetime, timezone

from . import __version__
from .benchmark import benchmark
from .guardian import watch, launchagent
from .bridge import Bridge, watch as bridge_watch
from .phone import watch as phone_watch, GIB
from .photos import run as photos_run
from .policy import score
from .store import Store, ResidencyError
import time

MIB = 1024 * 1024


def mib(value):
    return f"{value / MIB:,.2f} MiB"


def nonnegative(text):
    n = int(text)
    if n < 0:
        raise argparse.ArgumentTypeError("must be non-negative")
    return n


def parser():
    p = argparse.ArgumentParser(prog="residency", description="Keep portable apps resident only when useful.")
    p.add_argument("--root", type=Path, default=Path(os.environ.get("RESIDENCY_ROOT", "~/.residency")))
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init", help="initialize managed hot and cold directories")
    init.add_argument("--cold", type=Path, required=True, help="dedicated directory on your separate storage tier")
    reg = sub.add_parser("register", help="copy a portable executable bundle, keeping source unchanged")
    reg.add_argument("name")
    reg.add_argument("source", type=Path)
    reg.add_argument("command", nargs=argparse.REMAINDER, help="command and arguments, after --")
    status = sub.add_parser("status", help="show app residency")
    status.add_argument("--json", action="store_true")
    for action in ("plan", "sweep"):
        s = sub.add_parser(action, help="calculate or apply a storage-budget plan")
        s.add_argument("--budget-mib", required=True, type=nonnegative)
        s.add_argument("--policy", choices=("adaptive", "cost-aware", "lru"), default="adaptive")
        if action == "sweep":
            s.add_argument("--apply", action="store_true", help="explicitly allow offloading managed copies")
    for action in ("offload", "restore", "pin", "unpin", "verify"):
        s = sub.add_parser(action)
        s.add_argument("name")
        if action == "offload":
            s.add_argument("--apply", action="store_true")
    r = sub.add_parser("run", help="restore and execute a managed app")
    r.add_argument("--budget-mib", type=nonnegative, help="opt in to evicting other managed apps")
    r.add_argument("name")
    r.add_argument("args", nargs=argparse.REMAINDER)
    for action in ("guard", "guard-config"):
        g = sub.add_parser(action, help="monitor free disk space" if action == "guard" else "generate an opt-in macOS LaunchAgent plist")
        g.add_argument("--min-free-mib", type=nonnegative, required=True, help="trigger below this free-space threshold")
        g.add_argument("--target-free-mib", type=nonnegative, required=True, help="reclaim until this free-space target")
        g.add_argument("--interval-seconds", type=nonnegative, default=60)
        g.add_argument("--min-idle-seconds", type=nonnegative, default=600)
        g.add_argument("--policy", choices=("adaptive", "cost-aware", "lru"), default="adaptive")
        g.add_argument("--apply", action="store_true", help="explicitly authorize eviction of verified managed copies")
        if action == "guard":
            g.add_argument("--once", action="store_true", help="run one pressure check and exit")
            g.add_argument("--record", action="store_true", help="replace one latest-status JSON file in the managed root")
    bridge = sub.add_parser("bridge", help="verified iPhone-to-desktop file archive")
    bridge.add_argument("--directory", type=Path, default=Path.home() / "ResidencyBridge",
                        help="dedicated bridge root, not the desktop application store")
    actions = bridge.add_subparsers(dest="bridge_action", required=True)
    actions.add_parser("init", help="create a dedicated Share folder (does not enable network sharing)")
    actions.add_parser("status", help="list ready/archived batches and actual laptop capacity")
    b_watch = actions.add_parser("watch", help="watch completed .ready transfers")
    b_watch.add_argument("--apply", action="store_true", help="move explicitly completed batches into Archive")
    b_watch.add_argument("--once", action="store_true")
    b_watch.add_argument("--interval-seconds", type=nonnegative, default=5)
    b_verify = actions.add_parser("verify", help="re-check hashes of an archived batch")
    b_verify.add_argument("name")
    b_verify.add_argument("--repair-receipt", action="store_true", help="recreate a missing receipt, never overwrite a conflicting one")
    phone = sub.add_parser("phone", help="USB iPhone diagnostic-report recovery (experimental)")
    phone.add_argument("--udid", help="select one connected trusted USB device")
    phone.add_argument("--archive", type=Path, default=Path.home() / ".residency-phone-archive",
                       help="private local diagnostic archive, never a shared folder")
    pa = phone.add_subparsers(dest="phone_action", required=True)
    for action in ("status", "watch"):
        item = pa.add_parser(action, help="measure and preview" if action == "status" else "monitor phone filesystem pressure")
        item.add_argument("--min-free-gib", type=nonnegative, default=5)
        item.add_argument("--target-free-gib", type=nonnegative, default=10)
        if action == "watch":
            item.add_argument("--apply", action="store_true", help="authorize verified removal of old exported crash reports only")
            item.add_argument("--once", action="store_true")
            item.add_argument("--interval-seconds", type=nonnegative, default=60)
    photos = sub.add_parser("photos", help="read-only USB camera-media archive")
    photos.add_argument("--udid", help="select one trusted USB device")
    photos.add_argument("--archive", type=Path, default=Path.home() / "ResidencyPhotos",
                        help="dedicated private photo archive (can be on external storage)")
    photo_actions = photos.add_subparsers(dest="photo_action", required=True)
    photo_actions.add_parser("status", help="count exposed camera files without copying")
    copy_photos = photo_actions.add_parser("archive", help="copy and verify exposed media; never delete originals")
    copy_photos.add_argument("--watch", action="store_true", help="repeat while the laptop is running")
    copy_photos.add_argument("--interval-seconds", type=nonnegative, default=300)
    copy_photos.add_argument("--recheck", action="store_true", help="re-read previously archived phone media to confirm SHA-256 match")
    copy_photos.add_argument("--limit", type=nonnegative, help="test a limited number of smallest exported files; one-time mode only")
    photo_verify = photo_actions.add_parser("verify", help="verify all local receipts without the phone")
    photo_verify.add_argument("--device-key", help="select a private archive folder if several exist")
    snap = sub.add_parser("snapshot", help="export a measured desktop capacity and free-space snapshot for the companion")
    snap.add_argument("--path", type=Path, default=Path.home(), help="filesystem path to measure")
    snap.add_argument("--name", default="Desktop")
    snap.add_argument("--device-id", default="desktop")
    b = sub.add_parser("benchmark", help="replay a deterministic synthetic workload")
    b.add_argument("--seed", type=int, default=42)
    b.add_argument("--requests", type=int, default=2000)
    b.add_argument("--budgets", nargs="+", type=nonnegative, default=[1024, 1536, 2048])
    return p


def after_separator(items):
    return items[1:] if items and items[0] == "--" else items


def print_plan(victims, policy):
    now = time.time()
    if not victims:
        print("No offloads needed.")
    for app in victims:
        priority = (f"last_used={app.last_used:.0f}" if policy == "lru" else
                    f"retention={score(app, now, cost_aware=True):.5f}" if policy == "cost-aware" else
                    f"priority={score(app, now) * MIB:.5f}/MiB")
        print(f"  offload {app.name:<20} {mib(app.size):>13}   {priority}")
    print(f"Logical resident bytes to release: {mib(sum(a.size for a in victims))}")


def warn_device(store):
    if store.same_device():
        print("Note: hot and cold directories are on the same filesystem. This demonstrates logical tiering, not total-device savings.", file=sys.stderr)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action == "photos":
            try:
                photos_run(args.udid, args.archive, args.photo_action,
                           watch=getattr(args, "watch", False), interval=getattr(args, "interval_seconds", 300),
                           limit=getattr(args, "limit", None), device_key=getattr(args, "device_key", None), recheck=getattr(args, "recheck", False))
            except KeyboardInterrupt:
                pass
            return 0
        if args.action == "phone":
            try:
                phone_watch(args.udid, args.archive, minimum=args.min_free_gib * GIB,
                            target=args.target_free_gib * GIB, interval_seconds=getattr(args, "interval_seconds", 60),
                            apply=getattr(args, "apply", False),
                            once=args.phone_action == "status" or getattr(args, "once", False))
            except KeyboardInterrupt:
                pass
            return 0
        if args.action == "bridge":
            bridge = Bridge(args.directory)
            if args.bridge_action == "init":
                bridge = Bridge.init(args.directory)
                print(f"Bridge initialized. Share only this folder using native Mac File Sharing: {bridge.share}")
            elif args.bridge_action == "watch":
                try:
                    bridge_watch(bridge, apply=args.apply, once=args.once, interval_seconds=args.interval_seconds)
                except KeyboardInterrupt:
                    pass
            elif args.bridge_action == "verify":
                print(json.dumps(bridge.verify_batch(args.name, repair_receipt=args.repair_receipt), indent=2))
            else:
                print(json.dumps(bridge.status(), indent=2))
            return 0
        if args.action == "snapshot":
            if not (1 <= len(args.device_id) <= 100 and 1 <= len(args.name.strip()) <= 100):
                raise ValueError("invalid device name or identifier")
            disk = shutil.disk_usage(args.path.expanduser())
            if disk.total <= 0:
                raise ValueError("filesystem reports no capacity")
            print(json.dumps({"schema": 1, "source": "desktop-probe", "active": args.device_id,
                              "devices": [{"id": args.device_id, "name": args.name.strip(), "type": "desktop",
                                           "capacity": disk.total / 1e9, "free": disk.free / 1e9,
                                           "reserve": 5, "update": 0, "growth": 0, "ai": None,
                                           "measuredAt": datetime.now(timezone.utc).isoformat(), "items": []}]}, indent=2))
            return 0
        if args.action == "benchmark":
            print(json.dumps(benchmark(args.seed, args.requests, args.budgets), indent=2))
            return 0
        if args.action == "init":
            store = Store.init(args.root, args.cold)
            with store.locked():
                warn_device(store)
            print("Initialized. The vault is authoritative; use a separate physical storage tier for actual device savings.")
            return 0
        store = Store(args.root)
        if args.action == "guard":
            try:
                watch(store, args.min_free_mib * MIB, args.target_free_mib * MIB,
                      apply=args.apply, once=args.once, interval_seconds=args.interval_seconds,
                      min_idle_seconds=args.min_idle_seconds, policy=args.policy, record=args.record)
            except KeyboardInterrupt:
                pass
            return 0
        if args.action == "guard-config":
            # No system settings changed; generate a file the user can inspect.
            with store.locked(needs_cold=False):
                data = launchagent(store, args.min_free_mib, args.target_free_mib,
                                   interval_seconds=args.interval_seconds,
                                   min_idle_seconds=args.min_idle_seconds,
                                   policy=args.policy, apply=args.apply)
            print(data.decode("utf-8"), end="")
            return 0
        offline_ok = args.action in {"status", "plan", "run"} or (args.action == "sweep" and not args.apply)
        with store.locked(needs_cold=not offline_ok):
            if args.action == "register":
                print(f"Registered {args.name}: {mib(store.register(args.name, args.source, after_separator(args.command)))}")
                warn_device(store)
            elif args.action == "status":
                rows = []
                for a in store.list():
                    rows.append({"name": a["name"], "bundle_bytes": a["manifest"]["bytes"],
                                 "resident": a["resident"], "pinned": a["pinned"], "hits": a["hits"],
                                 "last_used": a["last_used"]})
                data = {"resident_bundle_bytes": sum(a["bundle_bytes"] for a in rows if a["resident"]),
                        "vault_bundle_bytes": sum(a["bundle_bytes"] for a in rows),
                        "same_filesystem": store.same_device(), "apps": rows,
                        "note": "logical bundle sizes only; state/cache/metadata and filesystem allocation excluded"}
                if args.json:
                    print(json.dumps(data, indent=2))
                else:
                    print(f"{'APP':<24}{'TIER':<12}{'BUNDLE':>14}{'LAUNCHES':>12}  PIN")
                    for a in rows:
                        print(f"{a['name']:<24}{'HOT' if a['resident'] else 'COLD':<12}{mib(a['bundle_bytes']):>14}{a['hits']:>12}  {'yes' if a['pinned'] else '-'}")
                    print(f"Resident: {mib(data['resident_bundle_bytes'])}; vault: {mib(data['vault_bundle_bytes'])} (logical bundle bytes)")
                    warn_device(store)
            elif args.action in {"plan", "sweep"}:
                budget = args.budget_mib * MIB
                print_plan(store.plan(budget, policy=args.policy), args.policy)
                if args.action == "sweep" and args.apply:
                    print(f"Released: {mib(store.sweep(budget, policy=args.policy))}")
                    warn_device(store)
                else:
                    print("Preview only; nothing changed.")
            elif args.action == "offload":
                if not args.apply:
                    meta = store.meta(args.name)
                    print(f"Preview: {mib(meta['manifest']['bytes']) if (store.hot / args.name).exists() else '0 MiB'}; add --apply to offload.")
                else:
                    print(f"Released: {mib(store.offload(args.name))}")
                    warn_device(store)
            elif args.action == "restore":
                print(f"Restored: {mib(store.restore(args.name))}")
            elif args.action in {"pin", "unpin"}:
                store.pin(args.name, args.action == "pin")
                print(f"{args.action}: {args.name}")
            elif args.action == "verify":
                from .store import verify
                meta = store.meta(args.name)
                verify(store.cold / args.name, meta["manifest"])
                if (store.hot / args.name).exists():
                    verify(store.hot / args.name, meta["manifest"])
                print(f"Verified: {args.name}")
            elif args.action == "run":
                warn_device(store)
                return store.launch(args.name, after_separator(args.args),
                                    args.budget_mib * MIB if args.budget_mib is not None else None)
        return 0
    except (ResidencyError, ValueError, OSError, KeyError) as exc:
        print(f"residency: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
