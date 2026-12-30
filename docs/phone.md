# Experimental iPhone diagnostic pressure guardian (v0.4)

Residency can **try** to reclaim space occupied by a narrow class of exported
crash reports on a personally owned, unlocked, USB-connected and trusted iPhone.
It uses libimobiledevice's AFC client connected only to
`com.apple.crashreportcopymobile`, the crash-report export service. This is a
third-party interoperability interface, not an Apple-supported System Data
purge API. Availability, filesystem accounting and permission may differ across
iOS releases. The service may expose no reports at all. It does not request the
crash-report mover service or start a general AFC session.

**Experimental: the read-only capacity probe has been tested on a physical
iPhone and returned no eligible reports.** Active recovery remains covered by
simulated-device tests only, not device certification. Start with read-only status. Do not use the active mode on a
device whose logs you need for troubleshooting, litigation, or security
investigation. Diagnostic logs can contain sensitive personal information.
Keep the archive private and back it up if you need it long-term.

## Install and preview on the Mac

Run from the Residency clone using Python 3.10 or later:

```sh
git pull --ff-only
brew install libimobiledevice
```

Connect the iPhone with a USB data cable, unlock it, and approve the device's
normal Trust This Computer prompt. If already paired, no new trust prompt may
appear. On the Mac:

```sh
PYTHONPATH=src python3 -m residency phone status
```

The output contains actual **filesystem** free bytes and total bytes reported
by the crash-report service, number of eligible old reports, and their logical
sizes. These are NOT the iPhone Settings System Data category, may differ from
the UI, and are not marketing device capacity. An unavailable service or
unknown capacity fails closed. If more than one USB device is connected, select
one explicitly using `idevice_id -l` and
`residency phone --udid ID status`. Residency does not enable wireless pairing
or silently switch devices.

## Automatic opt-in recovery

Only if the preview is successful and the owner wants old exported diagnostic
reports archived and removed:

```sh
PYTHONPATH=src python3 -m residency phone watch --apply
```

The default trigger is below 5 GiB and target is 10 GiB. The foreground watcher
checks once per minute. It performs at most one bounded recovery batch per
pressure episode in the running process, rearming only after the filesystem
reaches the target. Disconnects and failures do not trigger alternative
purges. Ctrl-C stops the watcher. It is not installed as a background service.
Restarting the process resets the episode latch.

Use `--once` for one check and exit, and omit `--apply` for a read-only watch.
Thresholds are configurable with `--min-free-gib` and `--target-free-gib`.

The archive defaults to `~/.residency-phone-archive`. It must be a private
user-owned directory (0700), never the Bridge SMB share. Specify a dedicated
private directory using `phone --archive PATH watch ...` before the subcommand.
Each batch has a unique local directory, a binary `report` with exact copied
contents, and a JSON receipt with its original filename and SHA-256. Nothing
is uploaded. Do not send these logs to public GitHub issues.

### Safety boundary

- Fixed service; never traverses the phone's root filesystem or app containers.
- Only export-root basenames with `.ips` or `.crash` extensions, single-linked
  regular files, valid timestamps, and at least seven days old.
- At most 32 reports or 64 MiB of logical report bytes per pressure episode per
  running process. Large reports and nested directories are intentionally skipped.
- Copy, flush and fsync; re-read the local file; re-read the remote file and
  compare SHA-256; persist a receipt before requesting a single-file removal.
  Metadata is compared again immediately before removal. No wildcards or bulk
  delete commands are available. The service lacks atomic compare-and-delete,
  so a narrow source-change race cannot be eliminated.
- Failure leaves the source untouched unless the device already acknowledged
  the removal (or its response was lost after executing it). Local prepared
  copies are kept, including incomplete copies when an error interrupts a
  transfer. Only receipts marked `remove-acknowledged` mean the removal call
  returned success. The phone does not support restoring a report in place.
- No automatic restarts, backup/erase/restore, arbitrary file deletion,
  app deletion, disk-filling tricks, jailbreak, or security bypass.
- Stop trying when the target is met, or after the bounded batch. Report
  logical bytes archived and *observed* filesystem free-space delta separately.
  iOS may reclaim or allocate space independently, so the delta is not a
  causal measurement of System Data removal. It can be zero or negative.

## What this cannot reclaim

The rest of System Data, Apple Intelligence model weights, cached update
payloads, third-party app caches, and other protected data remain controlled by
iOS. Residency cannot automatically purge those. Use Settings to decide to
turn off Apple Intelligence, review a stalled downloaded update, or update
using Finder if needed. Do not disable security updates. Apple documents
automatic removal of some temporary files when space is required. See:

- [Apple: storage categories](https://support.apple.com/en-us/108429)
- [Apple: update troubleshooting](https://support.apple.com/en-us/108905)
- [Apple: Apple Intelligence requirements](https://support.apple.com/en-us/121115)
- [libimobiledevice crash report utility](https://github.com/libimobiledevice/libimobiledevice/blob/master/docs/idevicecrashreport.1)
- [libimobiledevice AFC C API](https://github.com/libimobiledevice/libimobiledevice/blob/master/include/libimobiledevice/afc.h)

This narrow recovery engine is separate from the Bridge file archive and the
desktop guardian. It cannot guarantee even one gigabyte of free space; on a
phone whose System Data is mostly inaccessible caches, it may reclaim nothing.
