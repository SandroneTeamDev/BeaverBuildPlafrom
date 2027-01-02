#!/system/bin/sh
# One-shot clean install of the service.sh KSU connectivity module.
set -e
MOD=/data/adb/modules/daumier_gki_conn
UPD=/data/adb/modules_update/daumier_gki_conn
TMP=/data/local/tmp/daumier_gki_conn_new

echo '=== safety checks ==='
[ -d "$TMP/modules" ] || { echo "ERROR: missing $TMP/modules"; exit 1; }
[ -f "$TMP/service.sh" ] || { echo "ERROR: missing $TMP/service.sh"; exit 1; }
[ -f "$TMP/module.prop" ] || { echo "ERROR: missing $TMP/module.prop"; exit 1; }
for f in connfem.ko conninfra.ko bt_drv_6983.ko wmt_chrdev_wifi_connac2.ko wlan_drv_gen4m_6983.ko; do
    [ -f "$TMP/modules/$f" ] || { echo "ERROR: missing $TMP/modules/$f"; exit 1; }
done
echo '=== before ==='
ls -laZ "$MOD" 2>/dev/null || true
ls -laZ "$UPD" 2>/dev/null || true
echo '=== cleaning old dirs ==='
rm -rf "$UPD"
rm -rf "$MOD"
echo '=== installing clean module ==='
mkdir -p "$MOD"
cp -a "$TMP/." "$MOD/"
chown -R 0:0 "$MOD"
chmod 0755 "$MOD" "$MOD/modules" "$MOD/service.sh"
chmod 0644 "$MOD/module.prop" "$MOD/modules/"*
chcon -R u:object_r:system_file:s0 "$MOD"
for f in post-fs-data.sh disable update; do
    if [ -e "$MOD/$f" ]; then echo "ERROR: unexpected $MOD/$f"; exit 1; fi
done
echo '=== after ==='
ls -laZ "$MOD"
ls -laZ "$MOD/modules"
echo 'INSTALL_DONE'
