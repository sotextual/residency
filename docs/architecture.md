# Architecture and threat model

## Storage layout

```text
device/
  config.json       vault location and random matching identity
  .lock             process-level advisory lock
  apps/<id>.json    command, content manifest, pin and usage metadata
  hot/<id>/         managed immutable resident copy (optional)
  state/<id>/       mutable state, never evicted

vault/              ideally on a different physical drive
  .residency-vault.json
  <id>/             complete authoritative immutable bundle
```

Registration copies a trusted source to the vault and then to the managed
hot directory. It never modifies the original. A complete verified vault
copy remains present during the entire lifecycle. State is initialized
separately, and a launch exposes it through the RESIDENCY_STATE environment
variable. Participating applications must voluntarily respect this boundary.

## Integrity and operations

The manifest includes relative paths, file types, byte counts, SHA-256
digests and permission bits (including root and directory mode). Symlinks,
special files and hardlinks are rejected. Platform-specific metadata such as
ACLs, capabilities, extended attributes and signing identities is outside the
portable-bundle contract.

**Restore:** validate vault identity and bundle, copy to a staging directory
on the receiving filesystem, verify the exact manifest, sync files and
directories, and atomically rename to the destination. It does not overwrite
a preexisting hot copy. Already hot bundles are verified before launch.

**Offload:** verify the vault identity, cold bundle and resident bundle before
removing anything. Reject pins, changes and corrupt data. Atomically rename
the managed hot bundle to a unique retirement directory, and then remove
only that directory. The cold bundle and state remain intact.

**Sweep:** calculate victims, validate every victim before starting, and
revalidate at eviction. Sweeps aren't all-or-nothing transactions: an I/O
failure during eviction can leave a partial application of a valid plan.

**Concurrency:** one advisory lock covers management operations and foreground
launches. A detached/background process, another process editing the hot
tree, or a malicious process with filesystem access can violate assumptions.
This is not an OS-level resource monitor or sandbox.

## Invariants

- Only managed resident bundles can be removed; registration never removes the source.
- Eviction is permitted only with an exact, accessible verified vault copy
  and an unchanged resident bundle.
- State paths are never passed to eviction.
- Pinning restores an absent bundle and protects it from future eviction.
- Dry-run planning makes no changes to bundles or app metadata.
- A logical byte budget cannot evict reserved or pinned applications to
  make an impossible budget appear feasible.
- Hot-only launch is possible without the vault, unless another requested
  operation needs the vault.

## Failure handling

The project fails closed on missing or incorrect vaults, unexpected paths,
modified bundles and integrity failures. Metadata writes are atomically
replaced and synced. The dedicated storage roots must be owned and controlled
by the same trusted user.

A crash during registration may leave an unregistered vault, hot or state
directory. A crash during copy/eviction may leave a .stage-* or .retired-*
directory. These are not recognized as resident apps. This version refuses
to overwrite leftovers; inspect them manually and verify independent backups
before cleaning up. A journaled reconcile command is future work.

Power-loss durability depends on filesystem and mount behavior. The prototype
has not been validated on every network filesystem, across OS power failures,
or against adversarial concurrent filesystem changes. It does not encrypt
the vault; use trusted encrypted storage where appropriate.

## Policy model

For app i, let a be time since last launch, H cumulative launch count, and
B logical immutable bundle bytes. A retention heuristic is

    value = 0.1 + 2^(-a / half_life) * (1 + ln(1 + H))

The adaptive planner keeps high value / max(B, 1) apps; cost-aware uses value
alone (linear per-byte restore cost cancels the space term). LRU uses the
latest launch timestamp. Lowest-priority unpinned apps are selected until the
budget is satisfied. Ties use app name (and timestamp where applicable).
The runtime uses seconds and a one-day half-life; the benchmark uses request
steps and a 100-step half-life to match its synthetic timescale.
