#!/usr/bin/env bash
# One-shot restore of the original stock vendor_dlkm_a (no fastbootd).
# Default is READ-ONLY check; pass --execute to actually write stock image and verify.
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
VENDOR=$(cd "$SCRIPT_DIR/.." && pwd)
REPO=$(cd "$VENDOR/.." && pwd)
STOCK="$REPO/daumier-5.10start/stock-images/vendor_dlkm.img"
STOCK_SHA="45afade3ddc2148935b569e0c5c7cf3631aa0430858cf768e4402d3bf6504362"
WRITE="$SCRIPT_DIR/vendor_dlkm_a_write.sh"
LOG="$VENDOR/out/vendor_dlkm_a_restore.log"
PASSTHRU=()
while [ $# -gt 0 ]; do
  case "$1" in
    --execute|--zero-tail) PASSTHRU+=("$1") ;;
    --serial|--log) [ $# -ge 2 ] || { echo "$1 needs a value" >&2; exit 2; }; PASSTHRU+=("$1" "$2"); shift ;;
    -h|--help) echo "usage: vendor_dlkm_a_restore.sh [--execute] [--zero-tail] [--serial SERIAL]"; echo "Restores $STOCK (sha256 $STOCK_SHA) to vendor_dlkm_a via the raw write helper."; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
if [ -f "$STOCK" ]; then
  GOT=$(sha256sum "$STOCK" | awk '{print $1}')
  [ "$GOT" = "$STOCK_SHA" ] || { echo "ERROR: stock backup sha256 $GOT != $STOCK_SHA" >&2; exit 1; }
fi
# Delegate to the common write engine with stock image + stock sha; it re-validates
# the backup, image, device dm table, unmount, write, readback and ro remount.
exec "$WRITE" --image "$STOCK" --expected-sha256 "$STOCK_SHA" --log "$LOG" "${PASSTHRU[@]}"
