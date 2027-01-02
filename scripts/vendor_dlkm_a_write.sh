#!/usr/bin/env bash
# Host-side raw write of vendor_dlkm.img -> vendor_dlkm_a (no fastbootd).
# Default is READ-ONLY check; pass --execute to actually unmount/write/verify/remount.
# Requires: host stock backup sha256 45afade3...; device dm-linear pure 19,111,936 B.
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
VENDOR=$(cd "$SCRIPT_DIR/.." && pwd)
REPO=$(cd "$VENDOR/.." && pwd)

IMAGE="$VENDOR/out/vendor_dlkm.img"
EXPECTED_SHA=""
STOCK_BACKUP="$REPO/daumier-5.10start/stock-images/vendor_dlkm.img"
STOCK_SHA="45afade3ddc2148935b569e0c5c7cf3631aa0430858cf768e4402d3bf6504362"
PART_SIZE=19111936
DEVICE_HELPER="$SCRIPT_DIR/vendor_dlkm_a_write_device.sh"
REMOTE_HELPER=/data/local/tmp/vendor_dlkm_a_write_device.sh
REMOTE_IMAGE=/data/local/tmp/vendor_dlkm_a_write.img
LOG="$VENDOR/out/vendor_dlkm_a_write.log"
SERIAL=""
EXECUTE=0
ZERO_TAIL=0

usage() {
  cat <<'EOF'
usage: vendor_dlkm_a_write.sh [options]
  --image PATH             image to write (default: out/vendor_dlkm.img)
  --expected-sha256 HEX    expected image sha256 (default: read out/vendor_dlkm.img.sha256)
  --stock-backup PATH      stock vendor_dlkm backup (default: daumier-5.10start/stock-images/vendor_dlkm.img)
  --serial SERIAL          adb serial (default: only attached device)
  --zero-tail              zero-fill remaining partition bytes after image
  --execute                actually unmount/replace dm table/write/verify/remount
  --log PATH               host log file (default: out/vendor_dlkm_a_write.log)
  -h, --help               show help
Without --execute this script only performs read-only host/device checks and prints the plan.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --image) [ $# -ge 2 ] || { echo "--image needs a path" >&2; exit 2; }; IMAGE=$2; shift ;;
    --expected-sha256) [ $# -ge 2 ] || { echo "--expected-sha256 needs a value" >&2; exit 2; }; EXPECTED_SHA=$2; shift ;;
    --stock-backup) [ $# -ge 2 ] || { echo "--stock-backup needs a path" >&2; exit 2; }; STOCK_BACKUP=$2; shift ;;
    --serial) [ $# -ge 2 ] || { echo "--serial needs a value" >&2; exit 2; }; SERIAL=$2; shift ;;
    --log) [ $# -ge 2 ] || { echo "--log needs a path" >&2; exit 2; }; LOG=$2; shift ;;
    --zero-tail) ZERO_TAIL=1 ;;
    --execute) EXECUTE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

mkdir -p "$(dirname "$LOG")"
exec > >(tee -a "$LOG") 2>&1
echo "=== vendor_dlkm_a write $(date '+%F %T') mode=$([ "$EXECUTE" = 1 ] && echo EXECUTE || echo CHECK) ==="

die() { echo "ERROR: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "missing host command: $1"; }
need adb; need sha256sum; need stat; need awk; need tr
[ -f "$DEVICE_HELPER" ] || die "missing device helper: $DEVICE_HELPER"
bash -n "$DEVICE_HELPER" || die "device helper syntax error"

# --- host prechecks ---
[ -f "$STOCK_BACKUP" ] || die "missing stock backup: $STOCK_BACKUP"
STOCK_SIZE=$(stat -c %s "$STOCK_BACKUP")
[ "$STOCK_SIZE" = "$PART_SIZE" ] || die "stock backup size $STOCK_SIZE != $PART_SIZE"
STOCK_GOT=$(sha256sum "$STOCK_BACKUP" | awk '{print $1}')
[ "$STOCK_GOT" = "$STOCK_SHA" ] || die "stock backup sha256 $STOCK_GOT != $STOCK_SHA"
echo "[host] stock backup OK: $STOCK_BACKUP size=$STOCK_SIZE sha=$STOCK_GOT"

[ -f "$IMAGE" ] || die "missing image: $IMAGE"
IMG_SIZE=$(stat -c %s "$IMAGE")
[ $((IMG_SIZE % 4096)) -eq 0 ] || die "image size $IMG_SIZE not 4K aligned"
[ "$IMG_SIZE" -le "$PART_SIZE" ] || die "image size $IMG_SIZE > partition $PART_SIZE"
if [ -z "$EXPECTED_SHA" ]; then
  SIDE="$IMAGE.sha256"
  [ -f "$SIDE" ] || SIDE="$VENDOR/out/vendor_dlkm.img.sha256"
  [ -f "$SIDE" ] || die "no --expected-sha256 and no sidecar sha256 file for $IMAGE"
  EXPECTED_SHA=$(awk '{print $1; exit}' "$SIDE")
  echo "[host] expected sha256 from $SIDE"
fi
EXPECTED_SHA=$(printf '%s' "$EXPECTED_SHA" | tr 'A-F' 'a-f')
[ ${#EXPECTED_SHA} -eq 64 ] || die "expected sha256 must be 64 hex chars"
case "$EXPECTED_SHA" in *[!0-9a-f]*) die "expected sha256 has non-hex chars" ;; esac
IMG_SHA=$(sha256sum "$IMAGE" | awk '{print $1}')
[ "$IMG_SHA" = "$EXPECTED_SHA" ] || die "image sha256 $IMG_SHA != expected $EXPECTED_SHA"
echo "[host] image OK: $IMAGE size=$IMG_SIZE sha=$IMG_SHA"

# --- adb prechecks ---
if [ -z "$SERIAL" ]; then
  mapfile -t DEVS < <(adb devices | awk 'NR>1 && $2=="device" {print $1}')
  [ "${#DEVS[@]}" -eq 1 ] || die "expected exactly one adb device, found ${#DEVS[@]}; use --serial"
  SERIAL=${DEVS[0]}
fi
ADB=(adb -s "$SERIAL")
"${ADB[@]}" get-state >/dev/null 2>&1 || die "adb device $SERIAL not online"
SLOT=$("${ADB[@]}" shell getprop ro.boot.slot_suffix 2>/dev/null | tr -d '\r')
[ "$SLOT" = "_a" ] || die "device slot is '$SLOT', expected _a"
ROOT_ID=$("${ADB[@]}" shell 'su -c id' 2>/dev/null | tr -d '\r' || true)
case "$ROOT_ID" in uid=0\(root\)*) ;; *) die "su root unavailable: $ROOT_ID" ;; esac
echo "[host] adb device OK: serial=$SERIAL slot=$SLOT root=yes"

# --- push helper + image and run device-side read-only check ---
echo "[host] pushing device helper and image to /data/local/tmp"
"${ADB[@]}" push "$DEVICE_HELPER" "$REMOTE_HELPER" >/dev/null
"${ADB[@]}" push "$IMAGE" "$REMOTE_IMAGE" >/dev/null
DEV_SHA=$("${ADB[@]}" shell "su -c 'sha256sum $REMOTE_IMAGE'" 2>/dev/null | awk '{print $1}')
[ "$DEV_SHA" = "$IMG_SHA" ] || die "pushed image sha $DEV_SHA != host $IMG_SHA"
echo "[host] pushed image verified on device: sha=$DEV_SHA"

CHECK_ARGS="--check --image $REMOTE_IMAGE --expected-sha256 $EXPECTED_SHA"
set +e
"${ADB[@]}" shell "su -c 'sh $REMOTE_HELPER $CHECK_ARGS'"
CHECK_RC=$?
set -e
[ "$CHECK_RC" -eq 0 ] || die "device read-only precheck failed (rc=$CHECK_RC)"

if [ "$EXECUTE" -ne 1 ]; then
  echo "[host] CHECK PASSED. No unmount and no partition write performed."
  echo "[host] To write, rerun with --execute. Next steps after write:"
  echo "  1) adb reboot bootloader"
  echo "  2) fastboot getvar current-slot   # must be a"
  echo "  3) fastboot flash vendor_boot_a $VENDOR/out/vendor_boot.img   # standard 162-module image"
  echo "  4) fastboot reboot"
  "${ADB[@]}" shell "su -c 'rm -f $REMOTE_HELPER $REMOTE_IMAGE'" >/dev/null 2>&1 || true
  exit 0
fi

# --- execute write via device helper ---
WRITE_ARGS="--write --image $REMOTE_IMAGE --expected-sha256 $EXPECTED_SHA"
if [ "$ZERO_TAIL" -eq 1 ]; then WRITE_ARGS="$WRITE_ARGS --zero-tail"; fi
echo "[host] EXECUTING device write (unmount, dmctl rw replace, write, readback verify, ro restore, remount)"
set +e
"${ADB[@]}" shell "su -c 'sh $REMOTE_HELPER $WRITE_ARGS'"
WRITE_RC=$?
set -e
if [ "$WRITE_RC" -ne 0 ]; then
  echo "[host] WRITE FAILED (rc=$WRITE_RC); remote helper/image left at $REMOTE_HELPER / $REMOTE_IMAGE for diagnosis." >&2
  echo "[host] If readback failed, do NOT remount/reboot normally; run vendor_dlkm_a_restore.sh --execute from a working adb shell or use minimal boot." >&2
  exit "$WRITE_RC"
fi
"${ADB[@]}" shell "su -c 'rm -f $REMOTE_HELPER $REMOTE_IMAGE'" >/dev/null 2>&1 || true
echo "[host] WRITE_OK. Next steps (do not reboot until vendor_boot_a is ready):"
echo "  1) adb reboot bootloader"
echo "  2) fastboot getvar current-slot   # must be a"
echo "  3) fastboot flash vendor_boot_a $VENDOR/out/vendor_boot.img   # standard 162-module image"
echo "  4) fastboot reboot"
echo "[host] Rollback stock vendor_dlkm: $SCRIPT_DIR/vendor_dlkm_a_restore.sh --execute"
