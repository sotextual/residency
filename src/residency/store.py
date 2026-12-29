"""Local and cold storage tiers.

Only explicitly registered portable bundles are managed. The cold archive is
authoritative; mutable app data belongs in the separate state directory.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from .policy import Candidate, choose_victims

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")


class ResidencyError(RuntimeError):
    pass


def valid_name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise ResidencyError("app name must contain 1–64 ASCII letters, digits, _ or -")
    return name


def exists(path: Path) -> bool:
    return os.path.lexists(path)


def directory(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        raise ResidencyError(f"not a plain directory: {path}")


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path: Path, obj: object) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path: Path):
    if path.is_symlink() or not path.is_file():
        raise ResidencyError(f"missing or unsafe metadata: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(root: Path) -> dict:
    """Hash content, relative paths and POSIX permission bits; reject links."""
    directory(root)
    records = []
    size = 0
    def walk(folder: Path):
        nonlocal size
        for path in sorted(folder.iterdir(), key=lambda p: p.name):
            s = path.lstat()
            rel = path.relative_to(root).as_posix()
            mode = stat.S_IMODE(s.st_mode)
            if stat.S_ISDIR(s.st_mode):
                records.append({"path": rel, "type": "dir", "mode": mode})
                walk(path)
            elif stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
                digest = hash_file(path)
                records.append({"path": rel, "type": "file", "mode": mode,
                                "size": s.st_size, "sha256": digest})
                size += s.st_size
            else:
                raise ResidencyError(f"unsupported symlink, hardlink or special file: {path}")
    walk(root)
    return {"bytes": size, "entries": records, "root_mode": stat.S_IMODE(root.stat().st_mode)}


def verify(root: Path, expected: dict) -> None:
    if manifest(root) != expected:
        raise ResidencyError(f"integrity check failed: {root}; no eviction performed")


def durable_tree(root: Path) -> None:
    for current, _, files in os.walk(root, topdown=False):
        for name in files:
            with (Path(current) / name).open("rb") as f:
                os.fsync(f.fileno())
        sync_dir(Path(current))


def verified_copy(source: Path, dest: Path, expected: dict) -> None:
    """Stage, verify and promote; never overwrite an existing destination."""
    if exists(dest):
        raise ResidencyError(f"destination already exists: {dest}")
    directory(dest.parent)
    verify(source, expected)
    staged = Path(tempfile.mkdtemp(prefix=".stage-", dir=dest.parent))
    try:
        payload = staged / "bundle"
        shutil.copytree(source, payload, symlinks=True)
        verify(payload, expected)
        durable_tree(payload)
        if exists(dest):
            raise ResidencyError(f"destination appeared during copy: {dest}")
        payload.rename(dest)
        sync_dir(dest.parent)
    finally:
        shutil.rmtree(staged)


class Store:
    def __init__(self, root: Path):
        self.root = root.expanduser().resolve()
        self.config = self.root / "config.json"
        self.hot = self.root / "hot"
        self.apps = self.root / "apps"
        self.states = self.root / "state"
        self.cold = None

    @classmethod
    def init(cls, root: Path, cold: Path) -> "Store":
        store = cls(root)
        cold = cold.expanduser().resolve()
        if store.root == cold or store.root in cold.parents or cold in store.root.parents:
            raise ResidencyError("hot and cold roots must be disjoint directories")
        # New, empty, explicitly dedicated directories only.
        for p in (store.root, cold):
            if exists(p):
                directory(p)
                if any(p.iterdir()):
                    raise ResidencyError(f"initialization requires an empty directory: {p}")
        store.root.mkdir(parents=True, exist_ok=True)
        cold.mkdir(parents=True, exist_ok=True)
        for p in (store.hot, store.apps, store.states):
            p.mkdir()
        token = os.urandom(16).hex()
        atomic_json(cold / ".residency-vault.json", {"id": token})
        atomic_json(store.config, {"version": 1, "cold": str(cold), "id": token})
        return store

    @contextlib.contextmanager
    def locked(self, *, needs_cold=True, blocking=True):
        directory(self.root)
        # Serialize operations, including managed foreground executions.
        fd = os.open(self.root / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            cfg = read_json(self.config)
            if cfg.get("version") != 1:
                raise ResidencyError("unsupported store format")
            for p in (self.hot, self.apps, self.states):
                directory(p)
            self.cold = Path(cfg["cold"])
            self.vault_id = cfg["id"]
            if needs_cold:
                self.require_cold()
            yield self
        finally:
            os.close(fd)

    def require_cold(self):
        directory(self.cold)
        if read_json(self.cold / ".residency-vault.json") != {"id": self.vault_id}:
            raise ResidencyError("cold vault identity mismatch; reconnect correct storage")

    def same_device(self) -> bool | None:
        try:
            return self.root.stat().st_dev == self.cold.stat().st_dev
        except OSError:
            return None

    def meta(self, name: str) -> dict:
        return read_json(self.apps / (valid_name(name) + ".json"))

    def save(self, meta: dict):
        atomic_json(self.apps / (valid_name(meta["name"]) + ".json"), meta)

    def list(self) -> list[dict]:
        output = []
        for path in sorted(self.apps.glob("*.json")):
            meta = self.meta(path.stem)
            app_path = self.hot / path.stem
            if exists(app_path):
                directory(app_path)
            output.append({**meta, "resident": exists(app_path)})
        return output

    def register(self, name: str, source: Path, command: list[str]):
        valid_name(name)
        source = source.expanduser().resolve()
        if (source == self.root or self.root in source.parents or source in self.root.parents or
            source == self.cold or self.cold in source.parents or source in self.cold.parents):
            raise ResidencyError("source must be disjoint from managed storage")
        if not command or not command[0]:
            raise ResidencyError("provide a command to launch the portable app")
        paths = [self.apps / (name + ".json"), self.hot / name,
                 self.cold / name, self.states / name]
        if any(exists(p) for p in paths):
            raise ResidencyError("name already used or interrupted registration; inspect before retrying")
        expected = manifest(source)
        meta = {"name": name, "manifest": expected, "command": command,
                "hits": 0, "last_used": time.time(), "pinned": False}
        # The source is never modified. A copy on the cold tier is mandatory.
        verified_copy(source, self.cold / name, expected)
        verified_copy(self.cold / name, self.hot / name, expected)
        (self.states / name).mkdir(mode=0o700)
        self.save(meta)
        return expected["bytes"]

    def to_candidate(self, meta: dict, pin=False) -> Candidate:
        return Candidate(meta["name"], meta["manifest"]["bytes"], meta["hits"],
                         meta["last_used"], meta["pinned"] or pin)

    def plan(self, budget: int, reserve: str | None = None, policy="adaptive") -> list[Candidate]:
        apps = []
        found = False
        for meta in self.list():
            is_reserved = meta["name"] == reserve
            if is_reserved:
                found = True
            if meta["resident"] or is_reserved:
                apps.append(self.to_candidate(meta, pin=is_reserved))
        if reserve and not found:
            raise ResidencyError(f"unknown app: {reserve}")
        return choose_victims(apps, budget, time.time(), policy=policy)

    def offload(self, name: str) -> int:
        self.require_cold()
        meta = self.meta(name)
        if meta["pinned"]:
            raise ResidencyError("pinned app cannot be offloaded")
        hot, cold = self.hot / name, self.cold / name
        if not exists(hot):
            return 0
        # Fail closed: do not discard changes, links or a corrupted cold copy.
        verify(cold, meta["manifest"])
        verify(hot, meta["manifest"])
        # Rename to a managed tombstone first: an interrupted deletion cannot
        # masquerade as a complete resident bundle. Cold remains intact.
        tomb = Path(tempfile.mkdtemp(prefix=".retired-", dir=self.hot))
        hot.rename(tomb / "bundle")
        sync_dir(self.hot)
        shutil.rmtree(tomb)
        sync_dir(self.hot)
        return meta["manifest"]["bytes"]

    def restore(self, name: str) -> int:
        meta = self.meta(name)
        hot = self.hot / name
        if exists(hot):
            verify(hot, meta["manifest"])
            return 0
        self.require_cold()
        verified_copy(self.cold / name, hot, meta["manifest"])
        return meta["manifest"]["bytes"]

    def pin(self, name: str, value: bool):
        meta = self.meta(name)
        if value:
            self.restore(name)
        meta["pinned"] = value
        self.save(meta)

    def sweep(self, budget: int, reserve: str | None = None, policy="adaptive") -> int:
        victims = self.plan(budget, reserve, policy)
        # Preflight every victim before mutating anything.
        if victims:
            self.require_cold()
        for app in victims:
            meta = self.meta(app.name)
            verify(self.cold / app.name, meta["manifest"])
            verify(self.hot / app.name, meta["manifest"])
        return sum(self.offload(app.name) for app in victims)

    def launch(self, name: str, args: list[str], budget: int | None = None) -> int:
        meta = self.meta(name)
        if budget is not None:
            # Validate the launch source before evicting bystanders.
            if not exists(self.hot / name):
                self.require_cold()
            source = self.hot / name if exists(self.hot / name) else self.cold / name
            verify(source, meta["manifest"])
            self.sweep(budget, reserve=name)
        self.restore(name)
        directory(self.states / name)
        env = dict(os.environ, RESIDENCY_STATE=str(self.states / name))
        meta["hits"] += 1
        meta["last_used"] = time.time()
        self.save(meta)
        return subprocess.run(meta["command"] + args, cwd=self.hot / name, env=env,
                              check=False).returncode
