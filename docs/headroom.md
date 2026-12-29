# Headroom workflow

The companion targets storage pressure caused by application bundles, updates,
downloaded media, and system-managed models. It is a planning and lightweight
launching interface; it does not have OS privileges.

## First use on iPhone

Open the HTTPS deployment in Safari. You can add it to your Home Screen via
Safari's Share menu. It caches its own assets, not other websites. A browser
or PWA cannot query an iPhone's device-wide storage breakdown, delete Apple
Intelligence, manage iOS updates, or offload arbitrary applications for you.

1. Open Settings → General → iPhone Storage, wait for the breakdown, and
   enter total storage and available space.
2. If visible, record the measured Apple Intelligence storage as information.
3. Choose an everyday reserve and input any **additional** space needed for
   upcoming updates or model downloads. Already-used bytes are reflected in
   the free-space measurement and must not be added again.
4. Record distinct estimated reclaim candidates. Only mark content eligible
   when it can safely be recovered, redownloaded, or was verified on a
   separate storage tier. Avoid double-counting an app and its media.
5. Follow the estimated plan in the relevant app or supported OS settings.
   Use web alternatives only after checking that the service meets your needs.
6. Mark completed steps, then measure the device again. Completed estimates
   never automatically increment free space.
7. Export the JSON plan from either device and import it on the other if
   you want to keep them aligned. These are local files, not cloud sync.

## Example (illustrative)

- Device capacity: 128 GB
- Measured free: 4 GB
- Observed Apple Intelligence: 8 GB (informational)
- Own everyday reserve: 5 GB
- Additional update working space: 7 GB
- Additional model growth: 2 GB

Target = 5 + 7 + 2 = 14 GB available; gap = 14 - 4 = 10 GB.

The user verifies 7 GB of re-downloadable downloads and 3 GB of native app
bundle storage that can be avoided by using a suitable official web version.
The planner estimates a 10 GB opportunity but does not claim it happened.
Actual results must be re-measured in Settings. This example is not a
universal iOS update requirement.

For official supported guidance, consult:
- [Apple Intelligence requirements](https://support.apple.com/en-us/121115)
- [Apple's iPhone storage settings](https://support.apple.com/en-us/108429)
- [Apple's update instructions](https://support.apple.com/en-us/118575)
- [Apple's troubleshooting for updates](https://support.apple.com/en-us/108905)

Apple says model storage can temporarily increase as software updates replace
models. It also supports system-managed temporary app removal when updating
wirelessly and updates through a computer. The tool does not recommend
disabling security updates, circumventing OS protections, deleting system
directories, or treating Apple Intelligence's reported size as reclaimable.

## Desktop integration

Use the CLI snapshot command on the filesystem that matters to you. Physical
free space and Finder's estimate can differ. If you use the desktop
residency engine, plan and apply evictions only against its registered,
immutable bundles and separate state directories; repeat the desktop probe
after eviction and import the updated snapshot to confirm what changed.

## Privacy

The companion uses localStorage and an offline service worker. It has no
analytics, server, automatic sync, camera access, storage scanning or
account. Exported plans may contain device names, storage figures, candidate
names and user-entered URLs; share them only with intended recipients. Imported
plans are validated and candidate URLs must use HTTPS. Full imports replace
matching device records; probe imports update measurements only.
