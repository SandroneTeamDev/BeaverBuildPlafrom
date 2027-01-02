#!/usr/bin/env python3
# Verify the all-in-vendor_boot image (265 boot modules).
import argparse, hashlib, os, struct, subprocess, sys, tempfile
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from pack_gki_vendor_boot import split_vendor_boot, unwrap_dt_table, R80_DTB_SHA256
def parse_cpio_data(cpio):
    pos = 0; out = {}
    while pos + 110 <= len(cpio):
        h = cpio[pos:pos+110]
        if h[:6] != b'070701': break
        fsz = int(h[54:62], 16); nsz = int(h[94:102], 16)
        name = cpio[pos+110:pos+110+nsz-1].decode('utf-8', 'replace')
        ds = ((pos + 110 + nsz + 3) // 4) * 4
        out[name.lstrip('./')] = cpio[ds:ds+fsz]
        pos = ((ds + fsz + 3) // 4) * 4
        if name == 'TRAILER!!!': break
    return out
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--image', required=True)
    ap.add_argument('--order-list', required=True)
    ap.add_argument('--excluded', default=None)
    ap.add_argument('--cap', type=int, default=67108864)
    ap.add_argument('--expected-dtb-sha256', default=R80_DTB_SHA256)
    ap.add_argument('--expect-dtb-bootarg', default='firmware_class.path=/vendor/firmware')
    args = ap.parse_args()
    order = [os.path.basename(l.strip()) for l in open(args.order_list) if l.strip()]
    excluded = set(os.path.basename(l.strip()) for l in open(args.excluded)) if args.excluded else set()
    vb = open(args.image, 'rb').read()
    parts = split_vendor_boot(vb)
    cpio = subprocess.run(['lz4', '-d', '-c'], input=parts['vr'], capture_output=True, check=True).stdout
    files = parse_cpio_data(cpio)
    mods = sorted(os.path.basename(n) for n in files if n.startswith('lib/modules/') and n.endswith('.ko'))
    load = [l.strip() for l in files.get('lib/modules/modules.load', b'').decode().splitlines() if l.strip()]
    dep_lines = [l.strip() for l in files.get('lib/modules/modules.dep', b'').decode().splitlines() if l.strip()]
    alias_lines = [l for l in files.get('lib/modules/modules.alias', b'').decode().splitlines() if l.startswith('alias ')]
    errors = []
    if len(vb) > args.cap: errors.append('size %d > cap %d' % (len(vb), args.cap))
    if len(order) != len(set(order)): errors.append('duplicate entries in order list')
    if set(mods) != set(order): errors.append('image modules != order list')
    if load != order: errors.append('modules.load != order list')
    if set(order) & excluded: errors.append('excluded modules present: %s' % sorted(set(order) & excluded))
    # dep closure and ordering
    dep_map = {}; dep_files = set()
    for line in dep_lines:
        if ':' not in line: errors.append('bad dep line: %r' % line); continue
        left, right = line.split(':', 1)
        m = os.path.basename(left.strip()); dep_files.add(m)
        deps = [os.path.basename(x.strip()) for x in right.split() if x.strip()]
        dep_map[m] = deps
    if dep_files != set(order): errors.append('modules.dep entries != image modules (%d vs %d)' % (len(dep_files), len(order)))
    pos = {m: i for i, m in enumerate(load)}
    deps_outside = sorted({d for m in dep_map for d in dep_map[m] if d not in set(order)})
    if deps_outside: errors.append('dependencies outside image: %s' % deps_outside)
    inv = [(m, d) for m in dep_map for d in dep_map[m] if pos.get(d, 10**9) >= pos.get(m, -1)]
    if inv: errors.append('topo inversions: %s' % inv[:10])
    # Mali base DT providers must be present and loaded before kbase.
    gpu_order = [m for m in ('mali_prot_alloc.ko', 'mali_mgm.ko', 'mali_kbase_mt6983.ko')]
    gpu_missing = [m for m in gpu_order if m not in set(order)]
    if gpu_missing: errors.append('missing Mali base/kbase modules: %s' % gpu_missing)
    elif pos['mali_prot_alloc.ko'] >= pos['mali_kbase_mt6983.ko'] or pos['mali_mgm.ko'] >= pos['mali_kbase_mt6983.ko']:
        errors.append('Mali base modules are not loaded before mali_kbase_mt6983.ko')
    # DTB
    raw_dtb = unwrap_dt_table(parts['dtb'])
    dtb_sha = hashlib.sha256(raw_dtb).hexdigest()
    if dtb_sha != args.expected_dtb_sha256: errors.append('DTB sha mismatch: %s' % dtb_sha)
    bootarg_ok = False
    with tempfile.NamedTemporaryFile(suffix='.dtb', delete=False) as t: t.write(raw_dtb); p = t.name
    try:
        r = subprocess.run(['fdtget', '-t', 's', p, '/chosen', 'bootargs'], capture_output=True, text=True)
        bootarg_ok = (r.returncode == 0 and args.expect_dtb_bootarg in r.stdout)
    finally:
        os.unlink(p)
    if not bootarg_ok: errors.append('DTB /chosen/bootargs missing %s' % args.expect_dtb_bootarg)
    print('=== vendor_boot-all verify ===')
    print('image: %s' % args.image)
    print('size: %d B (cap %d) %s' % (len(vb), args.cap, 'OK' if len(vb) <= args.cap else 'FAIL'))
    print('sha256: %s' % hashlib.sha256(vb).hexdigest())
    print('modules: %d  modules.load: %d  modules.dep entries: %d  aliases: %d' % (len(mods), len(load), len(dep_map), len(alias_lines)))
    print('excluded set: %d  present in image: %s' % (len(excluded), sorted(set(order) & excluded)))
    print('dependency closure: outside=%s  topo inversions=%d' % (deps_outside, len(inv)))
    if not gpu_missing:
        print('Mali order:', ' -> '.join(gpu_order), 'positions', [pos[m] + 1 for m in gpu_order])
    print('DTB sha256: %s (expected %s) %s' % (dtb_sha[:16], args.expected_dtb_sha256[:16], 'OK' if dtb_sha == args.expected_dtb_sha256 else 'FAIL'))
    print('DTB /chosen/bootargs has firmware_class.path: %s' % bootarg_ok)
    print('RESULT: %s' % ('PASS' if not errors else 'FAIL'))
    for e in errors: print('FAIL:', e)
    return 0 if not errors else 1
if __name__ == '__main__':
    sys.exit(main())
