#!/system/bin/sh
# Raw-write a new (or stock) vendor_dlkm image to vendor_dlkm_a on daumier.
# SAFETY: default mode is --check (read-only). --write performs unmount, dmctl
# rw replace, raw write, readback sha256 verification, blockdev --setro restore
# and remount. Note: dmctl replace does not support -ro (only dmctl create does).
# Refuses to write while /vendor_dlkm is mounted or held by any process.
set -u
DEV=/dev/block/mapper/vendor_dlkm_a
MNT=/vendor_dlkm
DM_NAME=vendor_dlkm_a
EXPECTED_PART_SIZE=19111936
EXPECTED_LEN_SECTORS=37328
EXPECTED_OFFSET=15284224
TMP_IMG=/data/local/tmp/vd_readback_mapper.img
TMP_RAW=/data/local/tmp/vd_readback_slave.img
MODE=check
IMAGE=
EXPECTED_SHA=
ZERO_TAIL=0

say() { echo "[vendor_dlkm_a] $*"; }
fail() { echo "[vendor_dlkm_a] ERROR: $*" >&2; exit 1; }
usage() {
    echo "usage: $0 [--check|--write] --image PATH --expected-sha256 HEX [--zero-tail]"
    echo "  --check  (default) run all read-only checks, no unmount, no write"
    echo "  --write  unmount /vendor_dlkm, replace dm table rw, write, verify, restore ro, remount"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --check) MODE=check ;;
        --write) MODE=write ;;
        --image) [ $# -ge 2 ] || fail "--image needs a path"; IMAGE=$2; shift ;;
        --expected-sha256) [ $# -ge 2 ] || fail "--expected-sha256 needs a value"; EXPECTED_SHA=$2; shift ;;
        --zero-tail) ZERO_TAIL=1 ;;
        -h|--help) usage; exit 0 ;;
        *) fail "unknown argument: $1" ;;
    esac
    shift
done

[ "$(id -u)" = "0" ] || fail "must run as root"
[ -n "$IMAGE" ] || fail "--image is required"
[ -n "$EXPECTED_SHA" ] || fail "--expected-sha256 is required"
[ -f "$IMAGE" ] || fail "image not found: $IMAGE"
EXPECTED_SHA=$(printf '%s' "$EXPECTED_SHA" | tr 'A-F' 'a-f')
[ ${#EXPECTED_SHA} -eq 64 ] || fail "expected sha256 must be 64 hex chars"
case "$EXPECTED_SHA" in *[!0-9a-f]*) fail "expected sha256 has non-hex chars" ;; esac

SLOT=$(getprop ro.boot.slot_suffix)
[ "$SLOT" = "_a" ] || fail "current slot is '$SLOT', expected _a"
[ -b "$DEV" ] || fail "missing block device: $DEV"
PART_SIZE=$(blockdev --getsize64 "$DEV" 2>/dev/null || true)
[ "$PART_SIZE" = "$EXPECTED_PART_SIZE" ] || fail "partition size $PART_SIZE != $EXPECTED_PART_SIZE"

INFO=$(dmctl info "$DM_NAME" 2>&1) || fail "dmctl info failed: $INFO"
echo "$INFO" | grep -q 'active[[:space:]]*:[[:space:]]*true' || fail "dm device not active"
DM_ACCESS=$(echo "$INFO" | sed -n 's/^access[[:space:]]*:[[:space:]]*//p' | tr -d ' ')
case "$DM_ACCESS" in ro|rw) ;; *) fail "cannot parse dm access: '$DM_ACCESS'" ;; esac

TABLE=$(dmctl table "$DM_NAME" 2>&1) || fail "dmctl table failed: $TABLE"
if echo "$TABLE" | grep -qiE 'verity|crypt|snapshot|thin|striped|error'; then
    fail "dm table is not pure linear: $TABLE"
fi
LINE=$(echo "$TABLE" | grep -E '^0-37328: linear, [0-9]+:[0-9]+ 15284224$' || true)
[ -n "$LINE" ] || fail "dm table does not match 0-37328 linear 259:x 15284224: $TABLE"
COUNT=$(echo "$TABLE" | grep -cE '^[0-9]+-[0-9]+:' || true)
[ "$COUNT" -eq 1 ] || fail "dm table has $COUNT targets, expected exactly 1"
set -- $LINE
[ "$1" = "0-37328:" ] && [ "$2" = "linear," ] && [ "$4" = "15284224" ] || fail "unexpected dm target line: $LINE"
SLAVE=$3
echo "$SLAVE" | grep -qE '^[0-9]+:[0-9]+$' || fail "bad slave id: $SLAVE"
SLAVE_SYS=$(readlink -f "/sys/dev/block/$SLAVE" 2>/dev/null || true)
case "$SLAVE_SYS" in *'/block/'*) SLAVE_NAME=${SLAVE_SYS##*/} ;; *) SLAVE_NAME= ;; esac
[ -n "$SLAVE_NAME" ] || fail "cannot resolve slave $SLAVE"
case "$SLAVE_NAME" in dm-*) fail "slave is another dm device (stacked mapping?): $SLAVE_NAME" ;; esac
SLAVE_PATH=/dev/block/$SLAVE_NAME
[ -b "$SLAVE_PATH" ] || fail "slave block device missing: $SLAVE_PATH"
SLAVE_SECTORS=$(blockdev --getsz "$SLAVE_PATH" 2>/dev/null || true)
[ "$SLAVE_SECTORS" -ge $((EXPECTED_OFFSET + EXPECTED_LEN_SECTORS)) ] || fail "slave too small for linear offset: $SLAVE_SECTORS sectors"

IMG_SIZE=$(stat -c %s "$IMAGE" 2>/dev/null || true)
[ -n "$IMG_SIZE" ] || fail "cannot stat image"
[ "$IMG_SIZE" -gt 0 ] || fail "image is empty"
[ $((IMG_SIZE % 4096)) -eq 0 ] || fail "image size $IMG_SIZE is not 4K aligned"
[ "$IMG_SIZE" -le "$EXPECTED_PART_SIZE" ] || fail "image $IMG_SIZE exceeds partition $EXPECTED_PART_SIZE"
IMG_SHA=$(sha256sum "$IMAGE" | cut -d' ' -f1)
[ "$IMG_SHA" = "$EXPECTED_SHA" ] || fail "image sha256 $IMG_SHA != expected $EXPECTED_SHA"
BLOCKS=$((IMG_SIZE / 4096))

say "precheck: slot=$SLOT dev=$DEV size=$PART_SIZE dm=$DM_ACCESS table='$LINE' slave=$SLAVE_PATH($SLAVE) image=$IMG_SIZE sha=$IMG_SHA"

MOUNTED=0
if grep -q " $MNT " /proc/mounts 2>/dev/null; then MOUNTED=1; fi
HOLDERS=
if [ "$MOUNTED" -eq 1 ]; then
    if [ -x /system/bin/lsof ]; then
        HOLDERS=$(/system/bin/lsof "$MNT" 2>/dev/null || true)
    fi
    if [ -x /data/adb/ksu/bin/busybox ]; then
        FUSER_OUT=$(/data/adb/ksu/bin/busybox fuser -m "$MNT" 2>/dev/null || true)
        [ -n "$FUSER_OUT" ] && HOLDERS="${HOLDERS}${HOLDERS:+; }fuser: $FUSER_OUT"
    fi
    MAPS=$(grep -l "$MNT" /proc/[0-9]*/maps 2>/dev/null || true)
    [ -n "$MAPS" ] && HOLDERS="${HOLDERS}${HOLDERS:+; }maps: $MAPS"
    if [ -n "$HOLDERS" ]; then
        echo "$HOLDERS"
        fail "/vendor_dlkm is held; refusing to unmount/write"
    fi
fi

if [ "$MODE" = "check" ]; then
    say "CHECK_OK mounted=$MOUNTED holders=none image=$IMG_SIZE sha=$IMG_SHA dm_access=$DM_ACCESS slave=$SLAVE_NAME"
    exit 0
fi

# ---------- WRITE MODE ----------
if [ "$MOUNTED" -eq 1 ]; then
    say "unmounting $MNT"
    umount "$MNT" || fail "umount $MNT failed (holders: ${HOLDERS:-none}); refusing to write"
    if grep -q " $MNT " /proc/mounts 2>/dev/null; then fail "$MNT still mounted after umount"; fi
fi

ORIG_ACCESS=$DM_ACCESS
restore_ro_table() {
    if [ "$ORIG_ACCESS" = "ro" ]; then
        if ! OUT=$(blockdev --setro "$DEV" 2>&1); then
            echo "$OUT"
            say "WARN: blockdev --setro failed"
            return 1
        fi
        RO=$(blockdev --getro "$DEV" 2>/dev/null || echo 1)
        if [ "$RO" != "1" ]; then
            say "WARN: blockdev --setro but blockdev --getro=$RO"
            return 1
        fi
        say "restored ro via blockdev --setro (getro=1)"
    fi
    return 0
}
remount_if_was_mounted() {
    if [ "$MOUNTED" -eq 1 ]; then
        if OUT=$(mount -t erofs -o ro "$DEV" "$MNT" 2>&1); then
            say "remounted $MNT ro"
        else
            echo "$OUT"
            say "WARN: remount $MNT failed; vendor_dlkm is unmounted"
            return 1
        fi
    fi
    return 0
}

if [ "$ORIG_ACCESS" = "ro" ]; then
    say "dm access is ro; replacing with rw linear table (same target)"
    if ! OUT=$(dmctl replace "$DM_NAME" linear 0 "$EXPECTED_LEN_SECTORS" "$SLAVE" "$EXPECTED_OFFSET" 2>&1); then
        echo "$OUT"
        restore_ro_table
        remount_if_was_mounted || true
        fail "dmctl replace to rw failed; no data written"
    fi
    if [ "$(blockdev --getro "$DEV" 2>/dev/null || echo 1)" != "0" ]; then
        say "blockdev --getro is 1 after dmctl replace rw; applying blockdev --setrw"
        if ! OUT=$(blockdev --setrw "$DEV" 2>&1); then
            echo "$OUT"
            restore_ro_table; remount_if_was_mounted || true
            fail "blockdev --setrw failed; no data written"
        fi
    fi
    [ "$(blockdev --getro "$DEV" 2>/dev/null || echo 1)" = "0" ] || { restore_ro_table; remount_if_was_mounted || true; fail "blockdev is still read-only; no data written"; }
    NEW_ACCESS=$(dmctl info "$DM_NAME" 2>/dev/null | sed -n 's/^access[[:space:]]*:[[:space:]]*//p' | tr -d ' ')
    [ "$NEW_ACCESS" = "rw" ] || { restore_ro_table; remount_if_was_mounted || true; fail "dm access is '$NEW_ACCESS' after blockdev --setrw, expected rw; no data written"; }
fi

say "writing $IMG_SIZE bytes ($BLOCKS x 4096) to $DEV"
if ! dd if="$IMAGE" of="$DEV" bs=4096 count="$BLOCKS" status=none; then
    restore_ro_table
    fail "dd write failed; partition may be partially written; DO NOT remount; run restore script"
fi
if [ "$ZERO_TAIL" -eq 1 ]; then
    TAIL_BLOCKS=$(( (EXPECTED_PART_SIZE - IMG_SIZE) / 4096 ))
    if [ "$TAIL_BLOCKS" -gt 0 ]; then
        say "zeroing tail: $TAIL_BLOCKS x 4096 bytes"
        dd if=/dev/zero of="$DEV" bs=4096 seek="$BLOCKS" count="$TAIL_BLOCKS" status=none || { restore_ro_table; fail "tail zero fill failed; DO NOT remount; run restore script"; }
    fi
fi

sync
blockdev --flushbufs "$DEV" 2>/dev/null || say "WARN: blockdev --flushbufs $DEV failed"
blockdev --flushbufs "$SLAVE_PATH" 2>/dev/null || say "WARN: blockdev --flushbufs $SLAVE_PATH failed"
echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || say "WARN: drop_caches failed"
sync

rm -f "$TMP_IMG" "$TMP_RAW"
dd if="$DEV" of="$TMP_IMG" bs=4096 count="$BLOCKS" status=none || { restore_ro_table; fail "readback from mapper failed; DO NOT remount"; }
RB_SIZE=$(stat -c %s "$TMP_IMG" 2>/dev/null || echo 0)
RB_SHA=$(sha256sum "$TMP_IMG" | cut -d' ' -f1)
SKIP=$((EXPECTED_OFFSET / 8))
dd if="$SLAVE_PATH" of="$TMP_RAW" bs=4096 skip="$SKIP" count="$BLOCKS" status=none || { restore_ro_table; fail "readback from slave failed; DO NOT remount"; }
RAW_SHA=$(sha256sum "$TMP_RAW" | cut -d' ' -f1)
say "readback: mapper bytes=$RB_SIZE sha=$RB_SHA slave_sha=$RAW_SHA expected=$EXPECTED_SHA"
if [ "$RB_SIZE" != "$IMG_SIZE" ] || [ "$RB_SHA" != "$EXPECTED_SHA" ] || [ "$RAW_SHA" != "$EXPECTED_SHA" ]; then
    rm -f "$TMP_IMG" "$TMP_RAW"
    restore_ro_table
    fail "readback sha256 mismatch; partition may be corrupt; DO NOT remount; run restore script"
fi
rm -f "$TMP_IMG" "$TMP_RAW"

if ! restore_ro_table; then
    remount_if_was_mounted || true
    fail "write verified but failed to restore read-only (blockdev --getro != 1); DO NOT reboot normally; run restore script or report"
fi
if ! remount_if_was_mounted; then
    fail "write verified but remount failed; system running with $MNT unmounted; reboot to bootloader and flash vendor_boot_a"
fi
say "WRITE_OK image=$IMG_SIZE sha=$IMG_SHA"
exit 0
