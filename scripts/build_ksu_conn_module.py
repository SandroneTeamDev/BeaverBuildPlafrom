#!/usr/bin/env python3
# Build the clean KernelSU module that directly insmods the 5 on-demand 7.3
# connectivity modules from an async service.sh (no bind mount, no vendor_dlkm
# modification). The zip is staged for direct installation into
# /data/adb/modules/daumier_gki_conn, bypassing modules_update hot-install.
import hashlib, os, shutil, subprocess, sys, tempfile, zipfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.dirname(SCRIPT_DIR)
SRC = os.path.join(VENDOR, 'ksu-module', 'daumier_gki_conn')
OUTROOT = os.path.join(VENDOR, 'out', 'ksu-module')
OUT = os.path.join(OUTROOT, 'daumier_gki_conn')
ZIP = os.path.join(OUTROOT, 'daumier_gki_conn.zip')
VD_IMG = os.path.join(VENDOR, 'out', 'vendor_dlkm.img')
GKI_MODS = os.path.join(VENDOR, 'out', 'gki-modules')
FSCK = os.path.join(VENDOR, 'tools', 'erofs', 'fsck.erofs')
# service.sh insmod order: connfem -> conninfra -> bt -> wmt -> wlan.
CONN = ['connfem.ko', 'conninfra.ko', 'bt_drv_6983.ko',
        'wmt_chrdev_wifi_connac2.ko', 'wlan_drv_gen4m_6983.ko']
META = ['modules.dep', 'modules.alias', 'modules.softdep']

def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

def main():
    if not os.path.exists(FSCK):
        raise SystemExit('missing fsck.erofs: %s' % FSCK)
    if not os.path.exists(VD_IMG):
        raise SystemExit('missing vendor_dlkm image: %s' % VD_IMG)
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(os.path.join(OUT, 'modules'))
    tmp = tempfile.mkdtemp(prefix='vd_extract_')
    try:
        subprocess.run([FSCK, '--extract=' + tmp, VD_IMG], check=True, capture_output=True)
        for name in CONN + META:
            src = os.path.join(tmp, 'lib', 'modules', name)
            if not os.path.exists(src):
                raise SystemExit('missing in vendor_dlkm: %s' % name)
            shutil.copy2(src, os.path.join(OUT, 'modules', name))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    with open(os.path.join(OUT, 'modules', 'modules.load'), 'w') as f:
        f.write('\n'.join(CONN) + '\n')
    shutil.copy2(os.path.join(SRC, 'module.prop'), os.path.join(OUT, 'module.prop'))
    shutil.copy2(os.path.join(SRC, 'service.sh'), os.path.join(OUT, 'service.sh'))
    os.chmod(os.path.join(OUT, 'service.sh'), 0o755)
    # This module must be service.sh-only: no post-fs-data hook, no bind mount.
    if os.path.exists(os.path.join(OUT, 'post-fs-data.sh')):
        raise SystemExit('post-fs-data.sh must not be present in the module')
    with open(os.path.join(OUT, 'service.sh'), 'r', encoding='utf-8') as f:
        svc = f.read()
    if 'mount -o bind' in svc:
        raise SystemExit('service.sh must not use mount -o bind')
    if not os.access(os.path.join(OUT, 'service.sh'), os.X_OK):
        raise SystemExit('service.sh is not executable')
    # Payload integrity: the five .ko must match the built GKI vendor modules.
    for name in CONN:
        a = sha256(os.path.join(OUT, 'modules', name))
        b = sha256(os.path.join(GKI_MODS, name))
        if a != b:
            raise SystemExit('sha256 mismatch for %s (%s != %s)' % (name, a, b))
    # Build the install zip (files at zip root, executable bit preserved).
    if os.path.exists(ZIP): os.unlink(ZIP)
    files = []
    for root, dirs, names in os.walk(OUT):
        dirs.sort(); names.sort()
        for n in names:
            files.append(os.path.join(root, n))
    with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in files:
            arc = os.path.relpath(path, OUT)
            st = os.stat(path)
            zi = zipfile.ZipInfo(arc, date_time=(2027, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (st.st_mode & 0xFFFF) << 16
            with open(path, 'rb') as f:
                z.writestr(zi, f.read())
    with zipfile.ZipFile(ZIP) as z:
        bad = z.testzip()
        if bad: raise SystemExit('zip integrity failed: %s' % bad)
        names = sorted(z.namelist())
    print('module dir:', OUT)
    print('zip:', ZIP, 'size=%d sha256=%s' % (os.path.getsize(ZIP), sha256(ZIP)))
    print('zip entries:', len(names))
    for n in names: print(' ', n)
    print('payload sizes:')
    total = 0
    for n in CONN + META + ['modules.load']:
        p = os.path.join(OUT, 'modules', n); sz = os.path.getsize(p); total += sz
        print('  %-28s %9d  sha256=%s' % (n, sz, sha256(p)[:16]))
    print('payload total: %d B' % total)
    if 'post-fs-data.sh' in names or not any(n == 'service.sh' for n in names):
        raise SystemExit('zip entries must contain service.sh and no post-fs-data.sh')
    if any(n.endswith('/disable') or n.endswith('/update') or n in ('disable', 'update') for n in names):
        raise SystemExit('zip must not contain disable/update markers')
    print('RESULT: PASS')
    return 0

if __name__ == '__main__':
    sys.exit(main())
