#!/system/bin/sh
# KernelSU service.sh hook for daumier GKI 7.3 (async late_start service).
# Directly insmods the five 7.3 connectivity modules - NO bind mount, NO
# modification to /vendor_dlkm/lib/modules or the stock 5.10 vendor_dlkm.
# Waits for /vendor/firmware, is idempotent via /proc/modules, logs every step
# to /data/local/tmp/daumier_gki_conn.log and syncs after each log line.

MODDIR=${0%/*}
if [ -z "$MODDIR" ] || [ "$MODDIR" = "$0" ]; then
    MODDIR=/data/adb/modules/daumier_gki_conn
fi
SRC="$MODDIR/modules"
LOG=/data/local/tmp/daumier_gki_conn.log
FW=/vendor/firmware
FILES="connfem.ko conninfra.ko bt_drv_6983.ko wmt_chrdev_wifi_connac2.ko wlan_drv_gen4m_6983.ko"

mkdir -p /data/local/tmp 2>/dev/null
if ! : > "$LOG" 2>/dev/null; then
    LOG=/data/adb/ksu/log/daumier_gki_conn.log
    : > "$LOG" 2>/dev/null
fi

log() {
    printf '[%s] [daumier_gki_conn] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG" 2>/dev/null
    sync
}

log "start: moddir=$MODDIR src=$SRC log=$LOG"
log "env: kernel=$(uname -r 2>/dev/null) ksu_module=${KSU_MODULE:-unset}"

if [ ! -d "$SRC" ]; then
    log "ERROR: payload directory missing: $SRC"
    log "RESULT: FAIL - payload missing"
    exit 1
fi

# 1. Wait up to 15s for /vendor/firmware to become visible.
waited=0
log "waiting for $FW (max 15s)"
while [ ! -d "$FW" ] && [ "$waited" -lt 15 ]; do
    sleep 1
    waited=$((waited + 1))
done
if [ -d "$FW" ]; then
    log "firmware directory visible after ${waited}s: $FW"
else
    log "WARN: $FW not visible after 15s; continuing anyway"
fi

# 2. Idempotent direct insmod in the required order.
total=0
loaded=0
failed=0
for f in $FILES; do
    total=$((total + 1))
    name=${f%.ko}
    if [ ! -f "$SRC/$f" ]; then
        log "ERROR: missing payload $SRC/$f"
        failed=$((failed + 1))
        continue
    fi
    if grep -q "^${name} " /proc/modules 2>/dev/null; then
        log "already loaded: $name (skip insmod)"
        loaded=$((loaded + 1))
        continue
    fi
    log "insmod $f ..."
    insmod "$SRC/$f"
    rc=$?
    if [ "$rc" -eq 0 ]; then
        loaded=$((loaded + 1))
        log "insmod $f rc=$rc OK"
    else
        failed=$((failed + 1))
        log "insmod $f rc=$rc FAIL"
    fi
done

# 3. Record post-load connectivity property and module count for review.
ready=$(getprop vendor.connsys.driver.ready 2>/dev/null)
log "vendor.connsys.driver.ready=[$ready]"
count=$(grep -c . /proc/modules 2>/dev/null)
log "summary: total=$total loaded=$loaded failed=$failed modules=$count"
if [ "$failed" -eq 0 ] && [ "$loaded" -eq "$total" ]; then
    log "RESULT: PASS - 5/5 connectivity modules loaded"
    exit 0
fi
log "RESULT: FAIL - loaded=$loaded failed=$failed"
exit 1
