# Residency Bridge — Mac ↔ iPhone

The Mac becomes a local, user-controlled archive for selected files. Bridge
uses native SMB File Sharing for the network transport. It opens no network
port itself and stores no account credentials. There is no server subscription.

## 1. Get Residency onto the Mac

Open Terminal. If you have not cloned the project:

```sh
git clone https://github.com/sotextual/residency.git "$HOME/residency"
cd "$HOME/residency"
python3 --version
```

If you already cloned this repository there, instead use
`git -C "$HOME/residency" pull --ff-only` and then change into it.
Check that Python is 3.10 or newer. There are no third-party runtime
dependencies; you can run from the clone:

```sh
PYTHONPATH=src python3 -m residency bridge init
```

Alternatively install in a persistent virtual environment, then use the
`residency` command:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/residency bridge init
```

Only initialize once; initialization refuses to overwrite a nonempty
directory. The default bridge is separate from the desktop bundle store:

```text
~/ResidencyBridge/
  Share/             (share this folder ONLY)
    Inbox/
    Archive/
    Receipts/
  .bridge-state/    (private journal — NOT shared)
  .bridge.json
```

For a custom location, place `--directory /path/to/bridge` before the Bridge
subcommand, for example `residency bridge --directory /Volumes/Vault/ResidencyBridge init`.
All commands then need that same directory. Inbox and Archive must be on
the same filesystem. An external drive can hold the entire bridge if desired.

## 2. Enable a private Mac share

On the Mac, open **System Settings → General → Sharing → File Sharing**.
Turn File Sharing on and enable SMB if necessary. Add only
`~/ResidencyBridge/Share` to Shared Folders using the plus button.
Permit Read & Write to your own authorized Mac account only. Do not grant
guest access, Everyone access, or full-disk sharing. Review the actual
shared folders and permissions because the Mac may already have other shares.
Use a strong account password, a trusted private network, and do not
forward SMB ports to the public internet. If you have concerns about exposing
your usual login, use a separate appropriately authorized sharing account
and restrict permissions to the dedicated folder. Bridge never changes
these settings on your behalf.

Your Mac's local hostname can be shown in Terminal:

```sh
echo "smb://$(scutil --get LocalHostName).local"
```

Alternatively use the network address shown in File Sharing settings.
Your phone and Mac must be reachable on the same trusted network. The
Mac needs to be awake and connected. Do not assume a public Wi-Fi network
permits or secures peer-to-peer access.

Apple documentation:
- [Set up File Sharing on Mac](https://support.apple.com/guide/mac-help/set-up-file-sharing-on-mac-mh17131/mac)
- [Set up SMB File Sharing on Mac](https://support.apple.com/en-euro/guide/mac-help/mh14107/27/mac/27)
- [Connect iPhone Files to a server](https://support.apple.com/en-ie/guide/iphone/iphe9aff429a/27/ios/27)

## 3. Pair your iPhone

Open **Files → Browse → More (…) → Connect to Server**. Enter the Mac's
SMB address from above and authenticate as a **Registered User** using the
Mac account authorized for that share. Never enter your password into
Residency or its public web companion. Then open the shared folder and Inbox.

Do not enable guest access. If you encounter a connection error, verify the
Mac is awake, the network permits local connections, and the appropriate
user is allowed access to the folder. Do not weaken your firewall or expose
the share to the internet.

## 4. Start the Mac-side watcher

In Terminal from the clone:

```sh
# Preview one scan. Nothing moves.
PYTHONPATH=src python3 -m residency bridge watch --once

# Opt in to processing explicitly completed batches.
PYTHONPATH=src python3 -m residency bridge watch --apply
```

Or substitute `.venv/bin/residency` if you installed the package. Leave this
Terminal process running while you transfer. Stop it with Ctrl-C.
A preview never moves files or makes a journal entry.

## 5. Transfer and reclaim phone space

From iPhone Files:

1. In the Mac share's Inbox folder, create a uniquely named folder, e.g.
   `dec-photos.upload`. Batch names use letters, digits, dashes or underscores.
2. **Copy** files from the iPhone into it; do not move or delete the phone
   originals during transfer. For Photos, export/save selected media into
   Files as appropriate; note that export format and metadata can vary.
3. When all transfers finish, change the folder name to
   `dec-photos.ready`. This is your explicit handoff. Do not edit that batch
   while the watcher is processing it.
4. The watcher hashes the completed batch, creates a private journal,
   atomically moves it to Archive/dec-photos, and re-verifies its content
   manifest. It then creates Receipts/dec-photos.txt.
5. Open the receipt via Files and check the archived files, counts, sizes,
   and important originals. Keep a **second independent verified backup**
   before removing files from your phone. A Mac-side receipt does not
   independently checksum the original phone media or prove every intended
   file was selected or completely exported. Exact file metadata beyond the
   content manifest may differ.
6. Only after you have verified your intended copies and backup, manually
   remove the selected phone originals using the appropriate app, if you
   choose. Bridge never initiates this action or modifies iCloud. Deleting
   iCloud Photos media may delete it across synchronized devices.
7. From the iPhone Files app, browse Archive and open or copy back individual
   items whenever the Mac is online. Files copied back locally consume phone
   storage again.

A Finder backup is useful for recovery, but making one alone does not free
phone storage. Bridge cannot remove Apple Intelligence models, iOS updates,
arbitrary native apps, or other apps' protected files.

## 6. Verify or resume

```sh
PYTHONPATH=src python3 -m residency bridge status
PYTHONPATH=src python3 -m residency bridge verify dec-photos
PYTHONPATH=src python3 -m residency bridge verify dec-photos --repair-receipt
```

Status shows actual free bytes on the laptop, batch status and the last
verified logical bytes; this is **not** a measurement of reclaimed iPhone
storage. A receipt is issued only after a successful Mac-side verification.
A crash before or after the rename is recoverable on the next watcher scan
using the private prepared journal. A missing receipt can be recreated after
hash verification; an unrelated receipt is never overwritten.

## Design and boundaries

- An explicitly completed `.ready` folder is treated as a trusted-user
  handoff; a stalled or incomplete upload cannot be detected by Mac-side
  hashes alone. `.upload` directories are ignored.
- The archive move does not duplicate the incoming batch on the laptop.
  The watcher never deletes a file from a batch or changes phone storage.
- Private manifests include relative paths, sizes, file types, permission
  bits, and SHA-256 file hashes. Symlinks, hardlinks, special files and unsafe
  batch IDs are rejected. ACLs, xattrs, extended photo metadata, and platform
  signatures are not verified by the portable manifest.
- This release assumes a trusted single-user share and ordinary POSIX
  filesystems that support directory renames, hardlinks for atomic receipt
  publication, and fsync. Archive content may be writable through the Mac
  share by the authorized user; don't change archived content concurrently.
  Use `bridge verify` to detect later modifications.
- Disk space on your Mac is finite; the phone-to-Mac workflow trades phone
  capacity for laptop or external-drive capacity. You need an independent
  backup before deleting your originals. It is not a backup service.
- Hardware iPhone-to-Mac SMB pairing must be tested on your actual devices.
  Automated tests exercise the Mac-side archive stage and failure recovery.
