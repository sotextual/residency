# Automatic storage guardian

Use the desktop guardian to automatically reclaim **available disk space**
from explicitly registered application bundles. It does not increase physical
capacity, clean arbitrary caches, or remove any original source directory.

## Prerequisites

- macOS or Linux, Python 3.10+, Residency installed.
- A dedicated hot store on the constrained filesystem.
- A dedicated vault on **separate storage**, ideally a separate physical
  device. A separate filesystem may still share physical capacity.
- Trusted portable apps registered through Residency. Registration preserves
  the original source and creates a verified vault copy. State lives separately
  in the managed state directory. Only the managed resident copy may be evicted.

If the cold vault is on a removable drive, connect and mount it before
initializing or restoring. A cloud-synced folder is not necessarily a separate
filesystem or reliable cold vault. Never use the guard to remove the only
copy of private data. Keep independent backups.

## Preview, then opt in

Choose a trigger and a target in MiB. These commands assume Residency was
installed in the active Python environment and the store is initialized.
Use `--root PATH` before the subcommand if you set a custom store path.

```sh
residency guard --min-free-mib 8192 --target-free-mib 12288 --once
residency guard --min-free-mib 8192 --target-free-mib 12288 --once --apply
```

The first command only previews candidate bundles. The second explicitly
authorizes removal of verified managed resident copies if the measurement
is below 8,192 MiB. Neither command removes the original source, user state,
other applications, system files, or the authoritative cold vault.

To watch continuously while a terminal process is running:

```sh
residency guard --min-free-mib 8192 --target-free-mib 12288 \
  --interval-seconds 60 --apply --record
```

Press Ctrl-C to stop. Each JSON line records observed before/after free space,
net measured difference, distinct logical eviction bytes, selected/skipped
apps and status. `--record` replaces a small latest-status file in your
managed root rather than appending an unbounded log.

## Install as a user-level macOS LaunchAgent (optional)

Make sure the commands above work first. The Python interpreter used to
generate the configuration must have Residency installed (for example, in
a persistent virtual environment, not a temporary shell environment).

Generate a preview-only service file to inspect:

```sh
mkdir -p "$HOME/Library/LaunchAgents"
residency guard-config --min-free-mib 8192 --target-free-mib 12288 \
  --interval-seconds 60 > "$HOME/Library/LaunchAgents/org.residency.guardian.plist"
plutil -lint "$HOME/Library/LaunchAgents/org.residency.guardian.plist"
```

If you want automatic offloading, explicitly regenerate with `--apply`.
Do not overwrite a pre-existing unrelated file. If the previous service
is already loaded, boot it out before changing the configuration.

```sh
residency guard-config --min-free-mib 8192 --target-free-mib 12288 \
  --interval-seconds 60 --apply > "$HOME/Library/LaunchAgents/org.residency.guardian.plist"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/org.residency.guardian.plist"
```

This is a user job, not a privileged system daemon. It runs on load and at
the specified interval while the user session is available. The installed
service invokes one pressure check at a time. It suppresses unbounded logs
and replaces `guardian-status.json` inside the managed root. Read the
latest status, for the default root, with:

```sh
cat "$HOME/.residency/guardian-status.json"
```

To stop it:

```sh
launchctl bootout "gui/$(id -u)/org.residency.guardian"
```

After stopping, remove the dedicated plist yourself if you no longer want
the job to run at future logins. The guard-config command only emits a plist;
it does not itself install, start, or change any system settings.

On Linux, you can run the same one-shot command in a user-owned service or
timer. No system-level service installation is included.

## When a check makes no changes

- Healthy: enough measured free space already exists.
- Busy: a managed foreground run or management operation holds the store lock.
- Blocked vault: disconnected, corrupt or incorrect vault.
- Blocked same filesystem: the hot and cold directories are on the same filesystem.
- Target unmet: not enough eligible, safe, idle bundles remain.
- No measured progress: an eviction did not increase available bytes; stop
  rather than repeatedly evicting more resources without benefit.

The guard avoids recently launched apps for 600 seconds by default. Pinned
apps cannot be evicted. Launching a cold application with `residency run NAME`
restores it from the verified vault and preserves its state. Cold restoration
needs adequate local space and a connected vault; it does not automatically
claim that space can be recovered if no eligible bundles remain.

The observed net free-space delta can include unrelated filesystem activity.
Filesystem snapshots, deduplication, sparse files, APFS shared storage and
background writes can prevent logical bytes from translating into free bytes.
This is why the guardian remeasures after every eviction and stops if actual
free space does not improve.

## Test evidence

Unit tests simulate deterministic measurements to cover healthy/pressure
conditions, pins, recent launches, a busy store, corrupt or missing vaults,
same-filesystem refusal, insufficient targets and no-progress behavior.
A local separate-filesystem integration experiment used an 8 MiB random
payload, observed an 8,388,608-byte increase in free space, restored the
bundle and verified that source and state remained intact. This was a
controlled Linux experiment, not a measured iPhone or Mac storage claim.

## iPhone boundary

A third-party iPhone app or browser companion cannot automatically remove
other apps' data, OS updates, Apple Intelligence models, or protected system
files. Use iOS's supported automatic offload and iCloud photo optimization if
appropriate for your device and plan:

- [Manage storage on iPhone](https://support.apple.com/guide/iphone/manage-storage-on-iphone-iph47c931112/ios)
- [Set up and use iCloud Photos](https://support.apple.com/en-us/108782)
- [Apple platform sandboxing](https://support.apple.com/guide/security/security-of-runtime-process-sec15bfe098e/web)

The companion records manual iPhone measurements; it does not automate
other apps or system settings. The Python guardian requires an authorized
desktop environment and a separate connected storage tier.
