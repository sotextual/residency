"""Fixed-service USB adapters for exported diagnostics and read-only camera media."""
from __future__ import annotations

import ctypes as C
import ctypes.util
from pathlib import Path
import re
import shutil
import subprocess

from .store import ResidencyError

SERVICE = b"com.apple.crashreportcopymobile"
ID = re.compile(r"[A-Fa-f0-9-]{8,64}\Z")
NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,239}\.(?:ips|crash)\Z", re.I)


def report_name(name):
    # Single basename only, no links, directories, globbing, or path traversal.
    return isinstance(name, str) and bool(NAME.fullmatch(name))


def choose_device(udid=None):
    exe = shutil.which("idevice_id")
    if not exe:
        raise ResidencyError("Install libimobiledevice (brew install libimobiledevice) and connect a trusted iPhone by USB.")
    try:
        p = subprocess.run([exe, "-l"], capture_output=True, text=True, timeout=15, check=True)
    except (subprocess.SubprocessError, OSError) as exc:
        raise ResidencyError("Could not list USB devices; check cable and unlock/trust the phone.") from exc
    ids = list(dict.fromkeys(line.strip() for line in p.stdout.splitlines() if ID.fullmatch(line.strip())))
    if udid is not None:
        if udid not in ids:
            raise ResidencyError("Selected USB device is not connected.")
        return udid
    if len(ids) != 1:
        raise ResidencyError("Connect exactly one iPhone by USB, or select a device with --udid (idevice_id -l).")
    return ids[0]


def load_library():
    candidates = [ctypes.util.find_library("imobiledevice-1.0")]
    brew = shutil.which("brew")
    if brew:
        try:
            p = subprocess.run([brew, "--prefix", "libimobiledevice"], capture_output=True, text=True, timeout=15, check=True)
            candidates.append(str(Path(p.stdout.strip()) / "lib/libimobiledevice-1.0.dylib"))
        except (subprocess.SubprocessError, OSError):
            pass
    candidates.extend(["libimobiledevice-1.0.dylib", "libimobiledevice-1.0.so.6", "libimobiledevice-1.0.so"])
    for path in candidates:
        if path:
            try:
                return C.CDLL(path)
            except OSError:
                continue
    raise ResidencyError("libimobiledevice shared library not found; install with Homebrew.")


class _ReadAFC:
    """Shared read-only libimobiledevice transport; service chosen by a narrow subclass."""
    _service = None
    def __init__(self, udid):
        if not ID.fullmatch(udid):
            raise ResidencyError("Invalid USB device identifier.")
        self.udid = udid
        self.lib = load_library()
        self.device, self.lockdown, self.service, self.client = (C.c_void_p() for _ in range(4))
        P, S, D = C.c_void_p, C.c_char_p, C.POINTER(C.c_char_p)
        # Public libimobiledevice C ABI. Service name is fixed at construction.
        signatures = {
            "idevice_new": ([C.POINTER(P), S], C.c_int),
            "idevice_free": ([P], C.c_int),
            "lockdownd_client_new_with_handshake": ([P, C.POINTER(P), S], C.c_int),
            "lockdownd_client_free": ([P], C.c_int),
            "lockdownd_start_service": ([P, S, C.POINTER(P)], C.c_int),
            "lockdownd_service_descriptor_free": ([P], C.c_int),
            "afc_client_new": ([P, P, C.POINTER(P)], C.c_int),
            "afc_client_free": ([P], C.c_int),
            "afc_get_device_info": ([P, C.POINTER(D)], C.c_int),
            "afc_read_directory": ([P, S, C.POINTER(D)], C.c_int),
            "afc_get_file_info": ([P, S, C.POINTER(D)], C.c_int),
            "afc_dictionary_free": ([D], C.c_int),
            "afc_file_open": ([P, S, C.c_int, C.POINTER(C.c_uint64)], C.c_int),
            "afc_file_read": ([P, C.c_uint64, P, C.c_uint32, C.POINTER(C.c_uint32)], C.c_int),
            "afc_file_close": ([P, C.c_uint64], C.c_int),
        }
        try:
            for name, (args, result) in signatures.items():
                fn = getattr(self.lib, name)
                fn.argtypes, fn.restype = args, result
        except AttributeError as exc:
            raise ResidencyError("Installed libimobiledevice lacks a required API.") from exc

    def _call(self, name, *args):
        if getattr(self.lib, name)(*args) != 0:
            raise ResidencyError(f"Phone service unavailable or failed ({name}); unlock/trust and reconnect. No fallback access.")

    def __enter__(self):
        try:
            self._call("idevice_new", C.byref(self.device), self.udid.encode("ascii"))
            self._call("lockdownd_client_new_with_handshake", self.device, C.byref(self.lockdown), b"Residency")
            self._call("lockdownd_start_service", self.lockdown, self._service, C.byref(self.service))
            self._call("afc_client_new", self.device, self.service, C.byref(self.client))
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        for name, ptr in (("afc_client_free", self.client), ("lockdownd_service_descriptor_free", self.service),
                          ("lockdownd_client_free", self.lockdown), ("idevice_free", self.device)):
            if ptr:
                getattr(self.lib, name)(ptr)

    def _strings(self, call, *args):
        data = C.POINTER(C.c_char_p)()
        try:
            self._call(call, self.client, *args, C.byref(data))
            if not data:
                raise ResidencyError("Phone service returned no data.")
            rows = []
            for i in range(100_000):
                item = data[i]
                if item is None or item == b"":
                    return rows
                rows.append(item.decode("utf-8", errors="strict"))
            raise ResidencyError("Phone service returned too many entries.")
        finally:
            if data:
                self.lib.afc_dictionary_free(data)

    @staticmethod
    def _dict(rows):
        if len(rows) % 2 or len(set(rows[::2])) != len(rows) // 2:
            raise ResidencyError("Malformed phone service metadata.")
        return dict(zip(rows[::2], rows[1::2]))

    def space(self):
        values = self._dict(self._strings("afc_get_device_info"))
        try:
            free, total = int(values["FSFreeBytes"]), int(values["FSTotalBytes"])
        except (ValueError, KeyError) as exc:
            raise ResidencyError("Phone did not expose usable filesystem capacity.") from exc
        if not 0 <= free <= total or total <= 0:
            raise ResidencyError("Invalid phone filesystem capacity.")
        return free, total

    def info(self, name):
        return self._dict(self._strings("afc_get_file_info", self._path(name)))

    def chunks(self, name, size):
        handle = C.c_uint64()
        self._call("afc_file_open", self.client, self._path(name), 1, C.byref(handle))
        try:
            remaining = size
            # Read exactly the known size, and re-stat before removal at the caller.
            while remaining:
                wanted = min(remaining, 256 * 1024)
                buffer = C.create_string_buffer(wanted)
                count = C.c_uint32()
                self._call("afc_file_read", self.client, handle, buffer, wanted, C.byref(count))
                if not 0 < count.value <= wanted:
                    raise ResidencyError("Incomplete phone file read.")
                remaining -= count.value
                yield buffer.raw[:count.value]
        finally:
            self._call("afc_file_close", self.client, handle)

class CrashService(_ReadAFC):
    """Fixed crash-report export service; no arbitrary remove method."""
    _service = SERVICE

    def __init__(self, udid):
        super().__init__(udid)
        try:
            fn = self.lib.afc_remove_path
            fn.argtypes, fn.restype = [C.c_void_p, C.c_char_p], C.c_int
        except AttributeError as exc:
            raise ResidencyError("Installed libimobiledevice lacks the crash-report removal API.") from exc

    def names(self):
        return [n for n in self._strings("afc_read_directory", b"/") if report_name(n)]

    @staticmethod
    def _path(name):
        if not report_name(name):
            raise ResidencyError("Only root-level .ips/.crash report basenames are permitted.")
        return ("/" + name).encode("ascii")

    def remove_report(self, name):
        self._call("afc_remove_path", self.client, self._path(name))


def safe_component(name):
    # ASCII conservative names prevent platform normalization and traversal issues.
    return isinstance(name, str) and bool(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_. -]{0,239}", name)) and not name.endswith((" ", "."))


def media_path(path):
    if not isinstance(path, str):
        raise ResidencyError("Invalid camera path.")
    parts = path.split("/")
    if not 1 <= len(parts) <= 5 or parts[0] != "DCIM" or not all(safe_component(x) for x in parts):
        raise ResidencyError("Only validated paths below the exported DCIM directory are allowed.")
    return ("/" + path).encode("ascii")


class MediaService(_ReadAFC):
    """Standard AFC read-only adapter restricted to DCIM. No removal or write API."""
    _service = b"com.apple.afc"

    @staticmethod
    def _path(path):
        return media_path(path)

    def names(self, path):
        return self._strings("afc_read_directory", self._path(path))

    def chunks(self, path, size):
        if path == "DCIM":
            raise ResidencyError("Cannot read a directory as media.")
        yield from super().chunks(path, size)
