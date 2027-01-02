#!/usr/bin/env python3
# Audit the standard dual-partition load chain: vendor_boot (162) + vendor_dlkm (114, load 103).
# Checks: partition closure, symbol dependencies, hard-dep order, conn init order,
# known probe-order pairs, core clock/pinctrl/spmi/scpsys/ufs/display closure.
import argparse, collections, json, os, re, sys

ROOT = '/home/setsuneko/MiMo/7.3-gki2'
VENDOR = ROOT + '/vendor_modules_build'
sys.path.insert(0, VENDOR + '/scripts')
from verify_images import read_vb, read_vd, read_list
from verify_gki_abi import parse_symvers, norm_exporter, ko_undef, GKI_SYMVERS, VEN_SYMVERS
import split_vendor_modules as split

VB_IMG = VENDOR + '/out/vendor_boot.img'
VD_IMG = VENDOR + '/out/vendor_dlkm.img'
MODDIR = VENDOR + '/out/gki-modules'
VB_LIST = VENDOR + '/configs/vendor_boot_modules.load'
VD_ORDER = VENDOR + '/configs/vendor_dlkm_modules.order'
VD_LOAD = VENDOR + '/configs/vendor_dlkm_modules.load'
CONN = ['connfem.ko', 'conninfra.ko', 'bt_drv_6983.ko',
        'wmt_chrdev_wifi_connac2.ko', 'wlan_drv_gen4m_6983.ko']

def dep_map(files):
    out = {}
    for line in files['modules.dep'].decode('utf-8', 'replace').splitlines():
        if ':' not in line:
            continue
        l, r = line.split(':', 1)
        out[os.path.basename(l.strip())] = [os.path.basename(x) for x in r.split()]
    return out

def main():
    errors = []
    vb = read_list(VB_LIST); vd_order = read_list(VD_ORDER); vd_load = read_list(VD_LOAD)
    vb_set, vd_set, vd_load_set = set(vb), set(vd_order), set(vd_load)
    conn = [m for m in CONN if m in vd_set]
    conn_set = set(conn)
    debug = sorted(vd_set - vd_load_set - conn_set)
    vb_mods, vb_files, _ = read_vb(VB_IMG)
    vd_mods, vd_files = read_vd(VD_IMG)
    print('=== sets ===')
    print('vendor_boot: %d (image %d)  vendor_dlkm: %d (image %d)  vd_load: %d  conn: %d  debug: %d'
          % (len(vb), len(vb_mods), len(vd_order), len(vd_mods), len(vd_load), len(conn), len(debug)))
    print('debug (not in modules.load, not conn):', debug)
    if vb_set != vb_mods: errors.append('vb list != image modules')
    if vd_set != vd_mods: errors.append('vd list != image modules')
    if len(vb) != 162 or len(vd_order) != 114 or len(vd_load) != 103 or len(conn) != 5:
        errors.append('unexpected counts')
    if conn_set & vd_load_set: errors.append('conn module also in modules.load: %s' % sorted(conn_set & vd_load_set))

    # ---- symbol dependency partition audit ----
    gki_vmlinux, _ = parse_symvers(GKI_SYMVERS)
    _, ven_mods_raw = parse_symvers(VEN_SYMVERS)
    ourset = vb_set | vd_set
    sym2mods = collections.defaultdict(set)
    for mod, syms in ven_mods_raw.items():
        n = norm_exporter(mod, ourset)
        if n is None:
            continue
        for s in syms:
            sym2mods[s].add(n)
    # load groups: 0 vb, 1 vd_load, 2 conn boot (connfem/conninfra), 3 conn late (bt/wmt/wlan), 9 debug
    group = {}
    for m in vb: group[m] = 0
    for m in vd_load: group[m] = 1
    for m in ('connfem.ko', 'conninfra.ko'): group[m] = 2
    for m in ('bt_drv_6983.ko', 'wmt_chrdev_wifi_connac2.ko', 'wlan_drv_gen4m_6983.ko'): group[m] = 3
    for m in debug: group[m] = 9
    vb_to_vd_sym = []; vd_to_vb_sym = []; vd_load_bad_sym = []; unknown_sym = []; late_sym = []
    for m in vb + vd_order:
        if group.get(m) == 9:
            continue
        ko = os.path.join(MODDIR, m)
        for s in sorted(ko_undef(ko)):
            if s in gki_vmlinux:
                continue
            provs = sym2mods.get(s, set())
            if not provs:
                unknown_sym.append((m, s)); continue
            if m in vb_set:
                if not (provs & vb_set):
                    vb_to_vd_sym.append((m, s, sorted(provs)))
                continue
            # vd consumer
            if provs & vb_set:
                vd_to_vb_sym.append((m, s, sorted(provs & vb_set)))
            allowed = [p for p in provs if p in group and group[p] <= group[m]]
            if not allowed:
                vd_load_bad_sym.append((m, s, sorted(provs)))
            if any(group[p] > group[m] for p in provs if p in group):
                late_sym.append((m, s, sorted(provs)))
    print('=== symbol dependencies ===')
    print('vb modules using vd-only symbols (must be 0):', len(vb_to_vd_sym), vb_to_vd_sym[:10])
    print('vd modules using vb symbols (allowed, vb first):', len(vd_to_vb_sym))
    print('vd modules using only later/not-loaded symbols (must be 0):', len(vd_load_bad_sym), vd_load_bad_sym[:10])
    print('unknown undefined symbols (must be 0):', len(unknown_sym), unknown_sym[:10])
    print('vd modules using provider loaded in a later group (must be 0):', len(late_sym), late_sym[:10])
    for label, lst in [('vb->vd symbols', vb_to_vd_sym), ('unknown symbols', unknown_sym),
                       ('vd later-only symbols', vd_load_bad_sym), ('vd later-group symbols', late_sym)]:
        if lst: errors.append('%s: %s' % (label, lst[:5]))

    # ---- hard deps from image modules.dep + order ----
    vb_dep = dep_map(vb_files); vd_dep = dep_map(vd_files)
    vb_pos = {m: i for i, m in enumerate(vb)}
    vd_pos = {m: i for i, m in enumerate(vd_load)}
    hard_bad = []
    for m in vb:
        for d in vb_dep.get(m, []):
            if d not in vb_set:
                hard_bad.append((m, d, 'dep not in vb'))
            elif vb_pos[d] >= vb_pos[m]:
                hard_bad.append((m, d, 'order %d >= %d' % (vb_pos[d], vb_pos[m])))
    for m in vd_load:
        for d in vd_dep.get(m, []):
            if d in vb_set:
                continue
            if d not in vd_load_set:
                hard_bad.append((m, d, 'dep not in vd_load/vb'))
            elif vd_pos[d] >= vd_pos[m]:
                hard_bad.append((m, d, 'order %d >= %d' % (vd_pos[d], vd_pos[m])))
    # conn modules: hard deps must be in vb, vd_load, or earlier conn group
    conn_order = ['connfem.ko', 'conninfra.ko', 'bt_drv_6983.ko', 'wmt_chrdev_wifi_connac2.ko', 'wlan_drv_gen4m_6983.ko']
    conn_pos = {m: i for i, m in enumerate(conn_order)}
    for m in conn:
        for d in vd_dep.get(m, []):
            if d in vb_set or d in vd_load_set:
                continue
            if d in conn_set and conn_pos.get(d, 99) < conn_pos[m]:
                continue
            hard_bad.append((m, d, 'conn dep not loaded earlier'))
    print('=== hard dependency order ===')
    print('vb hard deps closed & provider-before-consumer; vd_load deps in vb/vd_load earlier; conn deps earlier')
    print('hard dep order violations (must be 0):', len(hard_bad), hard_bad[:10])
    if hard_bad: errors.append('hard dep violations: %s' % hard_bad[:5])
    print('vd_load -> vb hard dep edges:', sum(1 for m in vd_load for d in vd_dep.get(m, []) if d in vb_set))

    # ---- known probe-order pairs ----
    pairs = [
        ('mtk_pd_adapter.ko', 'tcpc_mt6375.ko', 'vb', 'soft: pd_adapter needs tcpc type_c_port0'),
        ('mediatek-drm.ko', 'mcDrvModule.ko', 'vb', 'hard dep: mediatek-drm -> mcDrvModule'),
        ('snd-soc-mt6338.ko', 'nvmem-mt6338-efuse.ko', 'vd', 'soft: mt6338_get_hw_ver -> hp_efuse'),
        ('mt6983-mt6338.ko', 'nvmem-mt6338-efuse.ko', 'vd', 'soft: hp_efuse nvmem'),
        ('mt6983-mt6338.ko', 'snd-soc-mt6338.ko', 'vd', 'hard dep: machine -> codec'),
        ('mali_kbase_mt6983.ko', 'mali_prot_alloc.ko', 'vd', 'soft: DT protected-memory-allocator'),
        ('mali_kbase_mt6983.ko', 'mali_mgm.ko', 'vd', 'soft: DT physical-memory-group-manager'),
    ]
    print('=== known probe-order / hard provider-consumer pairs ===')
    probe_bad = []
    for cons, prov, part, note in pairs:
        lst = vb if part == 'vb' else vd_load
        if cons not in lst or prov not in lst:
            probe_bad.append((cons, prov, 'missing')); print('  FAIL %-28s <- %-28s (%s)' % (cons, prov, 'missing')); continue
        ok = lst.index(prov) < lst.index(cons)
        print('  %-4s %-28s pos=%-3d <- %-28s pos=%-3d  %s' % (part, cons, lst.index(cons)+1, prov, lst.index(prov)+1, 'OK' if ok else 'BAD'))
        if not ok: probe_bad.append((cons, prov, 'order'))
    print('probe-order pair violations (must be 0):', len(probe_bad), probe_bad)
    if probe_bad: errors.append('probe-order pairs: %s' % probe_bad)
    # split-script soft-dep map coverage
    print('split PROBE_ORDER_DEPS:', {k: sorted(v) for k, v in split.PROBE_ORDER_DEPS.items()})

    # ---- core subsystem closure ----
    print('=== core subsystem modules in vendor_boot ===')
    groups = {
        'clk-core': [m for m in vb if re.search(r'(^clk-|clk_)', m) and not re.search(r'clk-(dbg|fmeter)', m)],
        'pinctrl': [m for m in vb if 'pinctrl' in m],
        'spmi-core': [m for m in vb if 'spmi' in m],
        'scpsys-core': [m for m in vb if re.search(r'scpsys|pm-domain', m)],
        'ufs-core': [m for m in vb if re.search(r'ufs', m)],
        'display-core': [m for m in vb if re.search(r'display|drm|mmsys|mutex|disp|panel|mipi|dsi', m)],
    }
    for label, mods in groups.items():
        missing_deps = [(m, d) for m in mods for d in vb_dep.get(m, []) if d not in vb_set or vb_pos[d] >= vb_pos[m]]
        print('  %-13s count=%-2d positions=%s' % (label, len(mods), [vb_pos[m]+1 for m in mods]))
        if missing_deps: errors.append('%s bad deps %s' % (label, missing_deps[:5]))
    print('  core in vd (post-load/optional):', {
        'clk-dbg/fmeter': [m for m in vd_load if re.search(r'clk-(dbg|fmeter)', m)],
        'spmi-mtk-mpu': [m for m in vd_load if 'spmi' in m],
        'pm-domain-disable-unused': [m for m in vd_load if 'pm-domain' in m],
        'mtk_disp_sec': [m for m in vd_load if 'disp_sec' in m],
    })
    # UFS: ufshcd core is built-in in GKI; verify all undefined symbols of ufs-mediatek/phy are GKI/builtin.
    ufs_missing = []
    for m in groups['ufs-core']:
        for s in ko_undef(os.path.join(MODDIR, m)):
            if s not in gki_vmlinux and not (sym2mods.get(s, set()) & ourset):
                ufs_missing.append((m, s))
    print('  ufs-core undefined symbols not in GKI/modules (must be 0):', len(ufs_missing), ufs_missing[:5])
    if ufs_missing: errors.append('ufs core unresolved: %s' % ufs_missing[:5])

    # ---- summary ----
    print('=== RESULT ===')
    print('errors:', len(errors))
    for e in errors: print('  -', e)
    print('RESULT:', 'PASS' if not errors else 'FAIL')
    out = {'errors': errors, 'vb': len(vb), 'vd': len(vd_order), 'vd_load': len(vd_load), 'conn': conn, 'debug': debug,
           'vb_to_vd_symbols': len(vb_to_vd_sym), 'vd_to_vb_symbols': len(vd_to_vb_sym),
           'unknown_symbols': len(unknown_sym), 'hard_dep_violations': len(hard_bad),
           'probe_order_violations': len(probe_bad)}
    json.dump(out, open(VENDOR + '/out/dual_partition_audit.json', 'w'), indent=1)
    return 0 if not errors else 1

if __name__ == '__main__':
    sys.exit(main())
