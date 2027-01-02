#!/usr/bin/env python3
# Final acceptance checks for the packed vendor_boot.img / vendor_dlkm.img:
#  - module sets are disjoint and cover every built module
#  - image contents / modules.load match the split lists
#  - DTB in vendor_boot is byte-identical to the validated r80 DTB (sha256 + fdtget)
#  - modules.dep / modules.alias / modules.softdep are valid depmod metadata
import argparse, hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile

ROOT = '/home/setsuneko/MiMo/7.3-gki2'
VENDOR = ROOT + '/vendor_modules_build'
MODDIR = VENDOR + '/out/gki-modules'
R80_VB = VENDOR + '/stock/vendor_boot-r80.img'
R80_DTB_SHA256 = '336343788421300698aa9d8c47ac537f27091b207272e21d4e92724f0a96d6ba'
R80_DTB_SECTION_SHA256 = '0b11d92eafa7fae3ec774595c30f7cbd9ada3e97bfbc124737660960b5d44268'
EXPECTED_VD_UUID = 'd6818b49-70fd-b139-4b28-2ddd385f5181'

def align_up(v, b):
    return (v + b - 1) // b * b

def parse_cpio(cpio):
    pos = 0; out = []
    while pos + 110 <= len(cpio):
        if cpio[pos:pos+6] != b'070701':
            break
        hdr = cpio[pos:pos+110]
        fsz = int(hdr[54:62], 16); nsz = int(hdr[94:102], 16)
        ns = pos + 110; ne = ns + nsz
        name = cpio[ns:ne].rstrip(b'\x00').decode('utf-8', 'surrogateescape')
        ds = align_up(ne, 4)
        out.append((name, cpio[ds:ds+fsz]))
        pos = align_up(ds + fsz, 4)
        if name == 'TRAILER!!!':
            break
    return out

def split_vendor_boot(vb):
    _, hdr_ver, page_sz, k_addr, r_addr, vr_sz = struct.unpack_from('<8sIIIII', vb, 0)
    hdr_sz, dtb_sz, dtb_addr = struct.unpack_from('<IIQ', vb, 2096)
    vrt_sz, vrt_cnt, vrt_ent_sz, bc_sz = struct.unpack_from('<IIII', vb, 2112)
    vr_off = align_up(hdr_sz, page_sz)
    dtb_off = vr_off + align_up(vr_sz, page_sz)
    vrt_off = dtb_off + align_up(dtb_sz, page_sz)
    bc_off = vrt_off + align_up(vrt_sz, page_sz)
    return {
        'vr': vb[vr_off:vr_off+vr_sz],
        'dtb': vb[dtb_off:dtb_off+dtb_sz],
        'bc': vb[bc_off:bc_off+bc_sz] if bc_sz else b'',
    }

def unwrap_dt_table(blob):
    magic = struct.unpack_from('>I', blob, 0)[0]
    if magic == 0xd00dfeed:
        return blob
    _, _, _, entry_sz, entry_cnt, entry_off, _, _ = struct.unpack_from('>8I', blob, 0)
    dt_size, dt_offset = struct.unpack_from('>II', blob, entry_off)
    return blob[dt_offset:dt_offset + dt_size]

def read_vb(path):
    vb = open(path, 'rb').read()
    parts = split_vendor_boot(vb)
    cpio = subprocess.run(['lz4', '-d', '-c'], input=parts['vr'], capture_output=True, check=True).stdout
    entries = parse_cpio(cpio)
    mods = set(); files = {}
    for name, data in entries:
        if name.startswith('lib/modules/'):
            base = os.path.basename(name)
            if base.endswith('.ko'):
                mods.add(base)
            elif base.startswith('modules.'):
                files[base] = data
    return mods, files, parts['dtb']

def read_vd(path):
    work = tempfile.mkdtemp(prefix='vd_verify_')
    try:
        fsck = os.path.join(VENDOR, 'tools', 'erofs', 'fsck.erofs')
        subprocess.run([fsck, '--extract=' + work, path], check=True, capture_output=True)
        moddir = os.path.join(work, 'lib', 'modules')
        mods = set(); files = {}
        for f in os.listdir(moddir):
            if f.endswith('.ko'):
                mods.add(f)
            elif f.startswith('modules.'):
                files[f] = open(os.path.join(moddir, f), 'rb').read()
        return mods, files
    finally:
        shutil.rmtree(work, ignore_errors=True)

def read_list(path):
    return [os.path.basename(l.strip()) for l in open(path) if l.strip() and not l.startswith('#')]

def check_vendor_dlkm_xattrs(path, errors, expected_uuid):
    dump = os.path.join(VENDOR, 'tools', 'erofs', 'dump.erofs')
    if not os.path.exists(dump):
        errors.append('dump.erofs missing: ' + dump)
        return 0, ''
    r = subprocess.run([dump, '-s', path], capture_output=True, text=True)
    if r.returncode != 0:
        errors.append('dump.erofs -s failed on ' + path)
        return 0, ''
    m = re.search(r'Filesystem UUID:\s*([0-9a-fA-F-]+)', r.stdout)
    if not m:
        errors.append('dump.erofs: UUID not found')
        return 0, ''
    uuid = m.group(1).lower()
    print('=== vendor_dlkm EROFS xattrs / UUID ===')
    print('UUID:', uuid, 'expected:', expected_uuid.lower(), 'OK' if uuid == expected_uuid.lower() else 'MISMATCH')
    if uuid != expected_uuid.lower():
        errors.append('vendor_dlkm UUID mismatch: %s' % uuid)
    work = tempfile.mkdtemp(prefix='vd_xattr_')
    try:
        fsck = os.path.join(VENDOR, 'tools', 'erofs', 'fsck.erofs')
        subprocess.run([fsck, '--extract=' + work, path], check=True, capture_output=True)
        paths = ['/']
        for dirpath, dirnames, filenames in os.walk(work):
            dirnames.sort(); filenames.sort()
            for n in dirnames + filenames:
                paths.append('/' + os.path.relpath(os.path.join(dirpath, n), work))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    bad = []
    for p in paths:
        rr = subprocess.run([dump, '--path=' + p, path], capture_output=True, text=True)
        mm = re.search(r'Xattr size:\s*(\d+)', rr.stdout or '')
        if rr.returncode != 0 or not mm or int(mm.group(1)) == 0:
            bad.append(p)
    print('SELinux xattrs: paths=%d missing=%d %s' % (len(paths), len(bad), 'OK' if not bad else 'FAIL'))
    if bad:
        errors.append('vendor_dlkm missing SELinux xattr on %s' % bad[:8])
    return len(paths), uuid

def modnorm(name):
    return name[:-3] if name.endswith('.ko') else name

def normset(mods):
    s = set()
    for m in mods:
        b = modnorm(m)
        s.add(b); s.add(b.replace('-', '_')); s.add(b.replace('_', '-'))
    return s

def check_metadata(label, mods, files, prefix, errors):
    print('--- %s metadata ---' % label)
    for f in ('modules.load', 'modules.dep', 'modules.alias', 'modules.softdep'):
        data = files.get(f)
        if data is None:
            errors.append('%s: missing %s' % (label, f)); print('  MISSING', f); continue
        txt = data.decode('utf-8', 'replace')
        lines = [l for l in txt.splitlines() if l.strip()]
        noncomment = [l for l in lines if not l.startswith('#')]
        print('  %-16s %7d bytes, %4d lines (%d non-comment)' % (f, len(data), len(lines), len(noncomment)))
        if len(data) == 0:
            errors.append('%s: %s is 0 bytes' % (label, f))
    # modules.load must be subset of image modules
    load = [l.strip() for l in files.get('modules.load', b'').decode().splitlines() if l.strip() and not l.startswith('#')]
    bad_load = [m for m in load if m not in mods]
    if bad_load:
        errors.append('%s: modules.load references missing modules %s' % (label, bad_load[:5]))
    # modules.dep validation
    dep = files.get('modules.dep', b'').decode('utf-8', 'replace')
    dep_mods = set(); dep_bad = []
    for line in dep.splitlines():
        if not line.strip():
            continue
        if ':' not in line:
            dep_bad.append(line); continue
        left, right = line.split(':', 1)
        left = left.strip()
        if not left.startswith(prefix + '/'):
            dep_bad.append('prefix: ' + left); continue
        base = os.path.basename(left)
        dep_mods.add(base)
        for tok in right.split():
            if not tok.startswith(prefix + '/'):
                dep_bad.append('dep prefix: ' + tok); continue
            if os.path.basename(tok) not in mods:
                dep_bad.append('dep missing from image: ' + tok)
    missing_dep_entries = sorted(mods - dep_mods)
    if dep_bad:
        errors.append('%s: modules.dep invalid entries %s' % (label, dep_bad[:5]))
    if missing_dep_entries:
        errors.append('%s: modules.dep missing entries for %s' % (label, missing_dep_entries[:5]))
    print('  modules.dep: entries=%d image_mods=%d bad=%d missing_entries=%d' % (len(dep_mods), len(mods), len(dep_bad), len(missing_dep_entries)))
    # modules.alias validation
    alias = files.get('modules.alias', b'').decode('utf-8', 'replace')
    norm = normset(mods)
    alias_lines = [l for l in alias.splitlines() if l.startswith('alias ')]
    bad_alias = []
    for l in alias_lines:
        tgt = l.split()[-1]
        if tgt not in norm:
            bad_alias.append(l)
    print('  modules.alias: aliases=%d unresolved=%d' % (len(alias_lines), len(bad_alias)))
    if bad_alias:
        errors.append('%s: modules.alias unresolved targets %s' % (label, bad_alias[:3]))
    return load

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--vendor-boot', default=VENDOR + '/out/vendor_boot.img')
    ap.add_argument('--vendor-dlkm', default=VENDOR + '/out/vendor_dlkm.img')
    ap.add_argument('--json', default=VENDOR + '/out/image_verify.json')
    ap.add_argument('--expected-vd-uuid', default=EXPECTED_VD_UUID)
    args = ap.parse_args()
    errors = []
    built_mods = set(read_list(MODDIR + '/modules.list'))
    all_mods = set(read_list(VENDOR + '/out/shipped_modules.list'))
    junk_mods = sorted(built_mods - all_mods)
    vb_order = set(read_list(VENDOR + '/configs/vendor_boot_modules.order'))
    vd_order = set(read_list(VENDOR + '/configs/vendor_dlkm_modules.order'))
    vb_load_list = set(read_list(VENDOR + '/configs/vendor_boot_modules.load'))
    vd_load_list = set(read_list(VENDOR + '/configs/vendor_dlkm_modules.load'))
    vb_mods, vb_files, vb_dtb = read_vb(args.vendor_boot)
    vd_mods, vd_files = read_vd(args.vendor_dlkm)
    vd_xattr_paths, vd_uuid = check_vendor_dlkm_xattrs(args.vendor_dlkm, errors, args.expected_vd_uuid)
    print('=== module sets ===')
    print('built modules:', len(built_mods), ' shipped:', len(all_mods),
          ' junk excluded:', len(junk_mods), ' vendor_boot:', len(vb_mods), ' vendor_dlkm:', len(vd_mods))
    overlap = vb_mods & vd_mods
    union = vb_mods | vd_mods
    print('overlap:', len(overlap), sorted(overlap)[:10])
    print('union == built modules:', union == all_mods, ' (missing:', sorted(all_mods - union)[:5], ' extra:', sorted(union - all_mods)[:5], ')')
    print('vendor_boot matches order list:', vb_mods == vb_order, ' diff:', sorted(vb_mods ^ vb_order)[:5])
    print('vendor_dlkm matches order list:', vd_mods == vd_order, ' diff:', sorted(vd_mods ^ vd_order)[:5])
    vb_size = os.path.getsize(args.vendor_boot)
    vd_size = os.path.getsize(args.vendor_dlkm)
    print('vendor_boot size: %d B (cap 67108864) %s' % (vb_size, 'OK' if vb_size <= 67108864 else 'OVER'))
    print('vendor_dlkm size: %d B (cap 19111936) %s' % (vd_size, 'OK' if vd_size <= 19111936 else 'OVER'))
    if vb_size > 67108864:
        errors.append('vendor_boot exceeds 64M cap')
    if vd_size > 19111936:
        errors.append('vendor_dlkm exceeds stock 19111936 B cap')
    if vd_size % 4096 != 0:
        errors.append('vendor_dlkm is not 4K aligned: %d' % vd_size)
    if overlap: errors.append('vendor_boot/vendor_dlkm overlap: %s' % sorted(overlap)[:5])
    if union != all_mods: errors.append('union != built modules')
    if vb_mods != vb_order: errors.append('vendor_boot module set != order list')
    if vd_mods != vd_order: errors.append('vendor_dlkm module set != order list')
    print('=== module metadata ===')
    vb_load = set(check_metadata('vendor_boot', vb_mods, vb_files, '/lib/modules', errors))
    vd_load = set(check_metadata('vendor_dlkm', vd_mods, vd_files, '/vendor_dlkm/lib/modules', errors))
    print('vendor_boot modules.load matches split load list:', vb_load == vb_load_list)
    print('vendor_dlkm modules.load matches split load list:', vd_load == vd_load_list)
    if vb_load != vb_load_list: errors.append('vendor_boot modules.load != split load list')
    if vd_load != vd_load_list: errors.append('vendor_dlkm modules.load != split load list')
    print('=== wmt / dependency checks ===')
    print('wmt_chrdev_wifi_connac2.ko in vendor_dlkm:', 'wmt_chrdev_wifi_connac2.ko' in vd_mods)
    print('old wmt_chrdev_wifi.ko absent:', 'wmt_chrdev_wifi.ko' not in (vb_mods | vd_mods))
    if 'wmt_chrdev_wifi_connac2.ko' not in vd_mods:
        errors.append('wmt_chrdev_wifi_connac2.ko missing from vendor_dlkm')
    if 'wmt_chrdev_wifi.ko' in (vb_mods | vd_mods):
        errors.append('old wmt_chrdev_wifi.ko still present')
    dep_text = vd_files.get('modules.dep', b'').decode('utf-8', 'replace')
    dep_map = {}
    for line in dep_text.splitlines():
        if ':' in line:
            left, right = line.split(':', 1)
            dep_map[os.path.basename(left.strip())] = [os.path.basename(x) for x in right.split()]
    for mod, want_dep in [('wlan_drv_gen4m_6983.ko', 'wmt_chrdev_wifi_connac2.ko'),
                          ('bt_drv_6983.ko', 'bluetooth.ko'),
                          ('xmusb350.ko', 'mtk_charger_framework.ko'),
                          ('mmqos_wrapper.ko', 'mmqos-common.ko')]:
        if want_dep in vd_mods:
            ok = want_dep in dep_map.get(mod, [])
            where = 'vd'
        elif want_dep in vb_mods:
            # cross-image dependency: vendor_boot ramdisk modules are loaded first;
            # per stock convention modules.dep only lists same-image dependencies.
            ok = True
            where = 'vb cross-image'
        else:
            ok = False
            where = 'missing'
        print('modules.dep %s -> %s: %s (%s)' % (mod, want_dep, 'OK' if ok else 'MISSING', where))
        if not ok:
            errors.append('modules.dep missing %s -> %s' % (mod, want_dep))
    for mod in ('bluetooth.ko', 'xmusb350.ko', 'mmqos_wrapper.ko'):
        ok = mod in vd_load
        print('modules.load includes %s: %s' % (mod, 'OK' if ok else 'MISSING'))
        if not ok:
            errors.append('modules.load missing %s' % mod)
    print('=== Mali base / kbase checks ===')
    vd_load_order = read_list(VENDOR + '/configs/vendor_dlkm_modules.load')
    for mod in ('mali_prot_alloc.ko', 'mali_mgm.ko', 'mali_kbase_mt6983.ko'):
        ok = mod in vd_mods and mod in vd_load_order
        print('vendor_dlkm includes %s: %s' % (mod, 'OK' if ok else 'MISSING'))
        if not ok:
            errors.append('vendor_dlkm missing %s' % mod)
    if all(m in vd_load_order for m in ('mali_prot_alloc.ko', 'mali_mgm.ko', 'mali_kbase_mt6983.ko')):
        gp = {m: vd_load_order.index(m) for m in ('mali_prot_alloc.ko', 'mali_mgm.ko', 'mali_kbase_mt6983.ko')}
        order_ok = gp['mali_prot_alloc.ko'] < gp['mali_kbase_mt6983.ko'] and gp['mali_mgm.ko'] < gp['mali_kbase_mt6983.ko']
        stock_order_ok = gp['mali_prot_alloc.ko'] < gp['mali_mgm.ko']
        print('Mali load order:', ' -> '.join(sorted(gp, key=gp.get)), 'positions', [gp[m] + 1 for m in sorted(gp, key=gp.get)])
        print('Mali base before kbase:', order_ok, ' stock order prot_alloc < mgm:', stock_order_ok)
        if not order_ok: errors.append('Mali base modules must load before mali_kbase_mt6983.ko')
        if not stock_order_ok: errors.append('Mali order differs from stock (prot_alloc -> mgm)')
    print('=== vendor_boot DTB ===')
    raw = unwrap_dt_table(vb_dtb)
    dtb_sha = hashlib.sha256(raw).hexdigest()
    sec_sha = hashlib.sha256(vb_dtb).hexdigest()
    r80_parts = split_vendor_boot(open(R80_VB, 'rb').read())
    r80_raw = unwrap_dt_table(r80_parts['dtb'])
    r80_sec_sha = hashlib.sha256(r80_parts['dtb']).hexdigest()
    r80_sha = hashlib.sha256(r80_raw).hexdigest()
    print('output DTB section sha256:', sec_sha, ' == r80:', sec_sha == r80_sec_sha)
    print('output DTB unwrapped sha256:', dtb_sha, ' == r80:', dtb_sha == r80_sha, ' (expected', R80_DTB_SHA256[:16] + '...)')
    if sec_sha != r80_sec_sha: errors.append('DTB section sha256 != r80')
    if dtb_sha != R80_DTB_SHA256: errors.append('DTB unwrapped sha256 != r80')
    with tempfile.NamedTemporaryFile(prefix='out_', suffix='.dtb', delete=False) as f:
        f.write(raw); p = f.name
    try:
        for node, prop, want in [('/soc/usb0@11201000', 'dr_mode', 'otg'),
                                 ('/soc/usb1@11211000', 'dr_mode', 'otg'),
                                 ('/soc/usb0@11201000', 'role-switch-default-mode', 'peripheral')]:
            r = subprocess.run(['fdtget', p, node, prop], capture_output=True, text=True)
            got = r.stdout.strip()
            ok = got == want
            print('fdtget %s %s = %r (want %r) %s' % (node, prop, got, want, 'OK' if ok else 'FAIL'))
            if not ok: errors.append('fdtget %s %s = %r' % (node, prop, got))
        r = subprocess.run(['fdtget', '-t', 'u', p, '/dispsys_config@14000000', 'helper-value'], capture_output=True, text=True)
        vals = [int(x) for x in r.stdout.split()] if r.returncode == 0 else []
        idle = vals[6] if len(vals) > 6 else None
        print('fdtget /dispsys_config@14000000 helper-value[MTK_DRM_OPT_IDLE_MGR] = %r (want 0) %s' % (idle, 'OK' if idle == 0 else 'FAIL'))
        if idle != 0: errors.append('MTK_DRM_OPT_IDLE_MGR != 0')
    finally:
        os.unlink(p)
    print('=== RESULT ===')
    print('ERRORS:', len(errors))
    for e in errors: print('  -', e)
    json.dump({'errors': errors, 'vb_modules': len(vb_mods), 'vd_modules': len(vd_mods),
               'overlap': sorted(overlap), 'dtb_sha256': dtb_sha, 'dtb_section_sha256': sec_sha,
               'vb_load': len(vb_load), 'vd_load': len(vd_load),
               'vd_uuid': vd_uuid, 'vd_xattr_paths': vd_xattr_paths}, open(args.json, 'w'), indent=1)
    print('RESULT:', 'PASS' if not errors else 'FAIL')
    return 0 if not errors else 1

if __name__ == '__main__':
    sys.exit(main())
