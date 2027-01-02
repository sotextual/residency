# Residency Photos — private USB media vault (v0.5)

A read-only camera media archiver for a personally owned, trusted USB iPhone.
Residency copies the files exposed by the standard AFC **DCIM** directory,
checks their SHA-256 hashes, and keeps unique content on your computer.
It never requests write or removal operations on the phone, never modifies
Photos settings, and uploads nothing.

The archive is experimental. The prior diagnostic service has successfully
reported filesystem space on a physical iPhone, but the media service and
end-to-end transfer still require physical-device validation. Local tests use
simulated camera files.

## How to use on your Mac

From the existing Residency clone (Python 3.10+; Homebrew libimobiledevice):

```sh
git pull --ff-only
# If not already installed: brew install libimobiledevice
# Unlock your iPhone, connect by USB, and approve normal Trust prompt.
PYTHONPATH=src python3 -m residency photos status
```

Status counts files and logical bytes exported by DCIM. It makes no archive
and performs no writes to the phone. If DCIM is missing or access denied,
try reconnecting/unlocking; do not bypass protections.

Trial transfer (one smallest eligible file):

```sh
PYTHONPATH=src python3 -m residency photos archive --limit 1
```

Archive all eligible media:

```sh
PYTHONPATH=src python3 -m residency photos archive
```

Or leave a watcher running in a dedicated Terminal after connecting the phone:

```sh
PYTHONPATH=src python3 -m residency photos archive --watch
```

It binds to the initially selected USB device; no automatic switching to
another phone. Every five minutes, it scans for new or changed files.
Unplugging interrupts a transfer without deleting any originals; reconnecting
the selected phone lets the watcher retry. Ctrl-C stops it. It is a foreground
process, not an installed background service. Large media may take time because
new files are read twice. Progress counts are displayed in Terminal.

## View and verify

In Finder, open the private `~/ResidencyPhotos` directory (or run
`open ~/ResidencyPhotos`). Inside the device-key folder:

- `review.html`: local offline index of archived files, largest first, with
  links to the original-format copies. Open it in a browser.
- `review.json`: machine-readable receipt index.
- `media/SHA256/original-name.ext`: archived content.
- `receipts/`: records with source path, metadata, content hash and time.

Verify all local copies offline, even when the phone is disconnected:

```sh
PYTHONPATH=src python3 -m residency photos verify
```

If more than one device archive exists, use `photos verify --device-key KEY`
with the folder name found in Finder. If you have multiple USB devices
connected for archiving, select the intended UDID using
`photos --udid ID archive` (do not post your UDID in public issues).

To check previously archived source files against their current **remote**
hash, while the phone is connected:

```sh
PYTHONPATH=src python3 -m residency photos archive --recheck
```

Normally unchanged source metadata (path, size, modification/birth timestamps)
allows skipping remote transfers after validating the local copy. This is an
optimization, not proof the remote bytes are unchanged. Recheck reads them
again. If several archived versions share the same source metadata, even a
normal archive run reads the phone file to identify the current version by hash.
If no hash matches, the archiver stores a new verified version without
overwriting old content. New content is copied, flushed, fsynced, re-read
locally and compared with a second read of the phone file; only then does
Residency publish the object and receipt.

To use an external drive instead of taking up your Mac's internal disk:

```sh
PYTHONPATH=src python3 -m residency photos --archive "/Volumes/MyDrive/ResidencyPhotos" archive
```

Use a mounted filesystem that supports private POSIX directory permissions,
atomic renames and fsync. The archive must be dedicated, owner-only (0700),
not a shared/network location, and should be backed up separately. Residency
reserves 1 GiB of free capacity before staging each file; it stops if the
computer runs low. A file that changes, is unreadable, or fails verification
stops the pass, keeping completed receipts. A new pass retries; no originals
are removed. After a hard crash an orphaned verified object or partial private
temporary file may remain; keep phone originals and inspect the archive
before manually clearing any partial files. Do not modify archived objects.

## Reclaim space safely — not a full Photos backup

**No space is freed on the phone by copying.** This is a DCIM file export,
not a Photos database backup, and not a guarantee that your entire library
is present. It skips unsupported file types, unsafe names, links, empty
files and overly deep paths. It copies exposed image/video formats and
AAE edit sidecars individually, but cannot verify that all Live Photo pairs,
edits, albums, hidden assets, metadata, or cloud-only originals exist.
A shortcut to a local preview is not proof of a full-resolution original.

Before removing any phone media:

1. Open and verify the archived full-resolution image or video, including any
   companion files and edits that matter to you.
2. Make a separate verified copy on a second storage medium.
3. Check iCloud Photos settings. **Deleting a photo in a synced library
   deletes it on all synced devices and in iCloud.** If keeping iCloud
   originals is your goal, use Optimize iPhone Storage rather than deleting.
4. Only then select known, backed-up media manually in Photos. Never bulk
   delete based on a file count or an estimated savings number. Keep
   Recently Deleted until you have independently verified everything.
5. Measure actual free space with `residency phone status` or Settings.

For a complete photo library export, use Apple's own Photos/Image Capture
workflow and download unmodified full-resolution originals where applicable:
[Apple's archive/export guide](https://support.apple.com/en-us/108306).
See [iCloud Photos](https://support.apple.com/en-us/108782).
