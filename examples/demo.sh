#!/usr/bin/env bash
set -euo pipefail
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$HERE/src"
res() { python3 -m residency --root "$ROOT/hot-store" "$@"; }
mkdir "$ROOT/counter-source"
cp "$HERE/examples/counter.py" "$ROOT/counter-source/"
# A representative, uncompressed 8 MiB application payload.
dd if=/dev/urandom of="$ROOT/counter-source/assets.bin" bs=1048576 count=8 2>/dev/null
res init --cold "$ROOT/cold-vault"
res register counter "$ROOT/counter-source" -- python3 counter.py
res run counter
res status
res plan --budget-mib 0
res sweep --budget-mib 0 --apply
res status
res run counter
res status
res verify counter
