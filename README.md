# residency

[Open the live headroom companion](https://sotextual.github.io/residency/)

**What if your storage worked like a cache, rather than a closet?**

Residency is a cross-device storage headroom project with two components:
a local-first iPhone/desktop web companion and an experimental application
residency layer for portable apps on Linux and macOS. The desktop layer keeps a verified copy of an application's immutable
bundle in a cold vault, makes its executable payload resident only as
needed, and preserves its mutable state separately. No compression. No
manual reinstall from a package manager. No access to system apps.

> Inspired by the experience of repeatedly offloading apps on a nearly full
> phone. Built as a systems prototype, not an iOS app manager.

## Why?

On a constrained device, deleting an app sacrifices availability; compressing
it trades CPU and latency for a limited amount of space. Instead, treat
application binaries as disposable **resident copies** and application data
as persistent state.

```text
                         launch / restore
  cold vault          ─────────────────────►   device (hot tier)
  ┌─────────────┐                              ┌──────────────────┐
  │ verified    │                              │ resident bundles │
  │ app bundles │   ◄── validate + evict ──────│ under a budget   │
  └─────────────┘                              └────────┬─────────┘
                                                        │ run
                                               ┌────────▼─────────┐
                                               │ persistent state │
                                               │ never evicted    │
                                               └──────────────────┘
```

The cold vault remains authoritative even while an app is resident. Place it
on a separate storage device, such as a mounted external drive, to reduce
**local-device** storage usage. A same-filesystem demo does not save overall
disk space.

## Residency Bridge: your Mac as an iPhone file vault

Transfer user-selected files over the Mac's built-in, authenticated SMB
sharing service. Residency does not run a web server or open a network port.
The Mac watches completed transfers, atomically archives them, and issues a
SHA-256 verification receipt. Your iPhone can browse and retrieve archived
files inside its native Files app over the same trusted local network.

```sh
# Run from a Python 3.10+ environment with Residency installed:
residency bridge init
residency bridge watch --once       # preview completed batches
residency bridge watch --apply      # archive only folders explicitly marked .ready
residency bridge status
residency bridge verify my-batch
```

The full walkthrough is in [Residency Bridge setup](docs/bridge.md).
The tool never deletes files from the phone, never accesses protected iOS data,
and does not itself configure OS file sharing. A Mac-side receipt verifies
the received archive, not the iPhone originals. Verify independent backups
before removing local copies from the phone.

## Experimental iPhone System Data recovery

The USB phone guardian (v0.4) measures filesystem pressure and, **only with
explicit opt-in**, archives and verifies old root-level exported diagnostic
reports before requesting their removal. It is limited to a narrow
crash-report service; the protected System Data category, Apple Intelligence
models, updates and app caches remain controlled by iOS.

```sh
brew install libimobiledevice
# Connect, unlock and trust a single iPhone by USB.
residency phone status         # read-only preview
residency phone watch --apply  # opt-in bounded diagnostic cleanup
```

[Phone setup, safety boundary and limitations](docs/phone.md).
Read-only USB capacity probing has been tested on a physical iPhone; active
diagnostic removal has not. Filesystem measurements are not the
Settings category, and actual gains may be zero. No arbitrary system purge.

## Residency Photos: USB camera-media archive

Use your laptop or external drive as a verified media vault. Copy the
original-format image, video and edit-sidecar files exposed by an unlocked,
trusted iPhone's DCIM export, preserve changed versions, and deduplicate by
SHA-256. A local HTML review index links to archive files, largest first.

```sh
residency photos status             # preview the exported camera media
residency photos archive --limit 1  # trial copy
residency photos archive            # archive all exposed eligible files
residency photos archive --watch    # repeat automatically while connected
residency photos verify             # offline local integrity check
```

[Photos setup and safety](docs/photos.md). This is not a complete Photos
library backup (cloud-only originals, albums, edits and Live Photo pairs can
be missing). This mode NEVER deletes phone originals; artwork or media must
be independently backed up and checked before manual removal. USB media
transfer has passed simulated tests but has not yet been tested on hardware.

## iPhone and desktop companion

The **headroom planner** gives you a shared model for each device's measured free
space, everyday buffer, extra update working space, and expected model growth.
It accounts for Apple Intelligence's existing size without counting it twice.
It ranks user-verified, non-overlapping reclaim candidates by disruption, never
treats system-managed files as automatically reclaimable, and keeps a web
launcher for services with suitable web alternatives.

The browser app is local-first, has no backend, and supports JSON export/import
between devices. It is a PWA that caches its own files for offline use after the
first successful visit on an HTTPS origin or localhost. It does not scan your
iPhone, move other apps, delete system data, or promise that specific actions
will free a measured amount. Use Settings for a current iPhone storage snapshot.

To preview locally:

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory web
# Open http://127.0.0.1:8000 in a browser.
```

For iPhone access, deploy the static web/ directory to a trusted HTTPS host,
such as GitHub Pages, open it in Safari, then use Share → Add to Home Screen.
The included Pages workflow deploys the companion after Pages is configured to
use GitHub Actions.

For an actual desktop filesystem reading, export a snapshot from the CLI:

```sh
python -m residency snapshot --path ~ --name Desktop > desktop-snapshot.json
```

Import that JSON from the companion; it updates measured capacities for the
matching desktop ID without replacing your candidates or targets. The probe
uses filesystem-reported free bytes, which can differ from Finder's reported
available storage due to how it represents purgeable space. It does not
include the measured path or enumerate personal files.

See [headroom workflow](docs/headroom.md) for a practical iPhone update example.

## Automatic desktop storage guardian

The v0.2 guardian monitors **measured available filesystem bytes** instead of
waiting for you to manually sweep a logical bundle budget. When free space
drops below your low-water mark, it tries to reclaim space up to a higher
target. It only evicts explicitly registered, unpinned, idle, immutable hot
bundles whose authoritative cold copies pass integrity checks.

```sh
# After initializing a store with a vault on a separate filesystem and
# registering the portable applications you want Residency to manage:

# Preview one check. No bundle is removed.
residency guard --min-free-mib 8192 --target-free-mib 12288 --once

# Explicit opt-in: monitor once per minute and automatically reclaim if needed.
residency guard --min-free-mib 8192 --target-free-mib 12288 --apply

# Or generate a user-level macOS LaunchAgent configuration (does not install it).
residency guard-config --min-free-mib 8192 --target-free-mib 12288 --apply
```

The values above are examples, not OS requirements. The guardian has a
10-minute minimum idle window by default, skips pinned apps and busy stores,
stops if free space fails to increase, and checks vault identity and content
integrity. It cannot reclaim more than the managed copies available. A
distinct filesystem does not necessarily guarantee distinct physical
capacity (for example, APFS shared containers), so actual available-byte
measurements are reported separately from logical eviction totals.

See [install and stop the guardian](docs/guardian.md) for a persistent,
explicitly opt-in desktop service and safety boundaries.

On iPhone, the browser companion still plans headroom and opens web
alternatives: it cannot control Apple's app offloading, Apple Intelligence,
system updates or other apps. Apple's supported automatic offloading and
photo optimization remain OS-level options.

## Desktop engine: what works today

- **Two-tier storage:** use a dedicated cold filesystem directory and a
  separate managed hot directory; restore a missing bundle on launch.
- **Persistent state:** participating apps write mutable data to
  `RESIDENCY_STATE`; offloading only removes the managed hot bundle.
- **Budget planning:** see what would be evicted before making changes.
  Three policies expose the trade-offs between launch hits and transfer volume.
- **Pinned apps:** keep critical bundles resident; reject impossible budgets.
- **Integrity checks:** SHA-256 manifests, permission verification, atomic
  promotion of copied directories, and validation before any eviction.
- **Offline readiness:** hot apps can launch when the vault is disconnected;
  cold apps fail closed rather than silently losing state.
- **Reproducibility:** seeded benchmark against LRU, end-to-end demo, and tests.

## Try it

Requires Python 3.10+ and a POSIX filesystem. Tested locally on Linux;
CI is configured for Linux and macOS.

```sh
git clone https://github.com/sotextual/residency.git
cd residency
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
bash examples/demo.sh
```

The demo uses disposable folders, generates an 8 MiB payload, launches a
counter app, evicts its executable bundle, and restores it. The second launch
prints `Opened 2 time(s).` because the state was never evicted.

### Use a dedicated vault

Use **new, empty, disjoint directories** for both tiers. The cold vault
should be on another mounted storage device if the goal is device-space
savings. The app source is copied, never removed or modified. Inspect all
files before removing a separately backed-up original yourself.

```sh
# Use paths appropriate for your mounted storage.
residency --root ~/residency-device init --cold /path/to/external/residency-vault

# Create a small portable app for the example.
mkdir -p ~/residency-example
cp examples/counter.py ~/residency-example/
residency --root ~/residency-device register counter ~/residency-example -- python3 counter.py
residency --root ~/residency-device run counter
residency --root ~/residency-device status

# Preview first; only --apply removes verified managed copies.
residency --root ~/residency-device plan --budget-mib 0
residency --root ~/residency-device sweep --budget-mib 0 --apply

# Restores on demand; state persists.
residency --root ~/residency-device run counter
residency --root ~/residency-device verify counter
```

Set `RESIDENCY_ROOT` to avoid typing `--root` each time. Use `status --json`
for scripts. Use `run --budget-mib 512 counter` to explicitly permit
budget-driven evictions before restoring/launching the counter. Use
`pin counter` to restore/protect an app, and `unpin counter` to make it
eligible for eviction. `offload counter --apply` evicts one app only.

## How it decides what to keep

Every registered bundle has a size, access history, manifest and pin status.
When a budget is exceeded, a pure planner ranks unpinned resident bundles
by retention value, then proposes evictions until the logical budget fits.

| Policy | Retains | Trade-off |
| --- | --- | --- |
| `lru` | Most recently launched apps | Ignores sizes and repeated launches |
| `adaptive` (default) | Recent, repeated, small bundles | Higher hit rates may cost more transfer bytes |
| `cost-aware` | Recent and repeated bundles, regardless of size | A proxy for restoring expensive large apps |

All policies respect pins and logical byte budgets. The adaptive score
combines recency decay and cumulative launch count, divided by bundle bytes.
The cost-aware score cancels the byte term under a simple linear transfer-cost
assumption. Neither heuristic is a trained predictor.

## Benchmark

```sh
python -m residency benchmark --seed 42 --requests 2000 --budgets 1024 1536 2048
python -m unittest discover -s tests -v
```

At a 1,024 MiB residency budget over a synthetic, phase-shifting workload
of 2,000 requests for twelve bundles totaling 3,455 MiB:

| Policy | Hot hit rate | Logical restore volume | Peak resident |
| --- | ---: | ---: | ---: |
| LRU | 50.9% | 365,865 MiB | 1,020 MiB |
| Adaptive | **58.0%** | 390,945 MiB | 1,010 MiB |
| Cost-aware | 53.9% | **357,710 MiB** | 1,020 MiB |

Adaptive retains more frequently requested bundles but moves more bytes in
this trace. Cost-aware improves both metrics relative to LRU at this budget,
but does **not** always outperform LRU at other budgets. Results are model
outputs, not measured phone or hardware performance. See
[benchmark methodology](docs/benchmark.md) and [raw results](docs/benchmark.json).

## Boundaries

- This is a prototype for **storage space**, not RAM, swap or process memory.
- It does not directly offload arbitrary iPhone, Android, or desktop
  system-installed apps. Apple already supports native app offloading; see
  [Apple's storage guide](https://support.apple.com/guide/iphone/manage-storage-on-iphone-iph47c931112/ios).
- The desktop engine manages explicitly registered, trusted, immutable directory
  bundles. It does not manage signed application bundles, installers, app
  stores, dependencies, background daemons, symlinks or hardlinks.
- Mutable state is never relocated. Apps must use the state directory rather
  than writing into their executable bundle.
- The budget counts logical bundle bytes only. It excludes state, metadata,
  staging, physical allocation and other device files. No cross-device I/O
  or real capacity measurements are claimed.
- A cold vault is not a backup system. Keep independent backups. A cold
  bundle cannot be restored if its vault is unavailable or damaged.
- The runtime does not sandbox programs and assumes a trusted single-user
  environment without concurrent modification outside the tool.

## Roadmap

1. Collect consented, anonymized request traces; evaluate policies across
   heterogeneous devices and transfer costs.
2. Extend the measured free-space controller with transfer estimates, interrupted-copy
   recovery and optional encrypted remote storage.
3. Prototype chunk-level demand loading for portable app formats and a
   developer SDK for apps designed around hot/cold assets.
4. Evaluate supported platform-native archival APIs and signed-package
   behavior before proposing a phone-native integration.

Read [architecture](docs/architecture.md) for invariants and limitations,
[CONTRIBUTING.md](CONTRIBUTING.md) for contribution instructions, and [SECURITY.md](SECURITY.md)
for the trust model.

MIT-licensed. Contributions and reproducible counterexamples are welcome.
