#!/usr/bin/env python3
# Pack stripped vendor modules into the daumier vendor_boot.
#
# - default base is stock/vendor_boot-r80.img, which carries the 7.3 modified
#   mt6983 DTB (MTK_DRM_OPT_IDLE_MGR=0, USB dr_mode=otg, role-switch-default-mode=peripheral)
# - strict order: only modules listed in --order are packed (no implicit append)
# - --load-list controls modules.load (default: all --order modules)
# - depmod-generated modules.dep / modules.alias / modules.softdep with /lib/modules paths
# - DTB sha256 + fdtget verification against the r80 DTB
import argparse, hashlib, os, struct, subprocess, sys, tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from gen_module_metadata import generate as gen_metadata, DEFAULT_SYSMAP, DEFAULT_SYMVERS

CPIO_MAGIC = b'070701'
LZ4_MAGIC = b'\x02\x21\x4c\x18'
VNDRBOOT_MAGIC = b'VNDRBOOT'
DT_TABLE_MAGIC = 0xd7b7ab1e
FDT_MAGIC = 0xd00dfeed
PAGE = 4096

# sha256 of the raw (unwrapped) mt6983 DTB inside the validated r80 vendor_boot.
R80_DTB_SHA256 = '336343788421300698aa9d8c47ac537f27091b207272e21d4e92724f0a96d6ba'

def align_up(v, b):
    return (v + b - 1) // b * b

def pad_to(data, b):
    r = len(data) % b
    return data if r == 0 else data + b'\x00' * (b - r)

def parse_cpio(cpio):
    pos = 0; out = []
    while pos + 110 <= len(cpio):
        if cpio[pos:pos+6] != CPIO_MAGIC:
            if all(x == 0 for x in cpio[pos:]): break
            raise ValueError('bad cpio magic at %#x' % pos)
        hdr = cpio[pos:pos+110]
        fsz = int(hdr[54:62], 16); nsz = int(hdr[94:102], 16)
        ns = pos + 110; ne = ns + nsz
        name = cpio[ns:ne].rstrip(b'\x00').decode('utf-8', 'surrogateescape')
        ds = align_up(ne, 4); de = ds + fsz; nxt = align_up(de, 4)
        out.append((name, cpio[pos:nxt]))
        pos = nxt
        if name == 'TRAILER!!!': break
    return out

def newc_entry(name, data, ino, mode=0o100644, uid=0, gid=0):
    nb = name.encode('utf-8') + b'\x00'
    fields = [ino, mode, uid, gid, 1, 0, len(data), 0, 0, 0, 0, len(nb), 0]
    hdr = CPIO_MAGIC + b''.join(b'%08x' % f for f in fields)
    out = hdr + nb
    out += b'\x00' * ((4 - len(out) % 4) % 4)
    out += data
    out += b'\x00' * ((4 - len(out) % 4) % 4)
    return out

def make_trailer(ino):
    nb = b'TRAILER!!!\x00'
    fields = [ino, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(nb), 0]
    hdr = CPIO_MAGIC + b''.join(b'%08x' % f for f in fields)
    out = hdr + nb
    out += b'\x00' * ((4 - len(out) % 4) % 4)
    return out

def unwrap_dt_table(blob):
    magic = struct.unpack_from('>I', blob, 0)[0]
    if magic == FDT_MAGIC:
        return blob
    if magic != DT_TABLE_MAGIC:
        raise ValueError('Unknown DTB magic 0x%08x' % magic)
    _, _, _, entry_sz, entry_cnt, entry_off, _, _ = struct.unpack_from('>8I', blob, 0)
    if entry_cnt < 1:
        raise ValueError('dt_table has 0 entries')
    dt_size, dt_offset = struct.unpack_from('>II', blob, entry_off)
    return blob[dt_offset:dt_offset + dt_size]

def split_vendor_boot(vb):
    if vb[:8] != VNDRBOOT_MAGIC:
        raise ValueError('not vendor_boot')
    _, hdr_ver, page_sz, k_addr, r_addr, old_vr_sz = struct.unpack_from('<8sIIIII', vb, 0)
    if hdr_ver != 4:
        raise ValueError('need vendor_boot v4')
    hdr_sz, old_dtb_sz, dtb_addr = struct.unpack_from('<IIQ', vb, 2096)
    vrt_sz, vrt_cnt, vrt_ent_sz, bc_sz = struct.unpack_from('<IIII', vb, 2112)
    vr_off = align_up(hdr_sz, page_sz)
    dtb_off = vr_off + align_up(old_vr_sz, page_sz)
    vrt_off = dtb_off + align_up(old_dtb_sz, page_sz)
    bc_off = vrt_off + align_up(vrt_sz, page_sz)
    return {
        'hdr_ver': hdr_ver, 'page_sz': page_sz, 'k_addr': k_addr, 'r_addr': r_addr,
        'hdr_sz': hdr_sz, 'dtb_addr': dtb_addr, 'vrt_cnt': vrt_cnt, 'vrt_ent_sz': vrt_ent_sz,
        'vr': vb[vr_off:vr_off+old_vr_sz],
        'dtb': vb[dtb_off:dtb_off+old_dtb_sz],
        'vrt': bytearray(vb[vrt_off:vrt_off+vrt_sz]),
        'bc': vb[bc_off:bc_off+bc_sz] if bc_sz else b'',
    }

def fdtget(path, node, prop):
    p = subprocess.run(['fdtget', path, node, prop], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None

def verify_dtb_section(dtb_section, expected_sha, label):
    raw = unwrap_dt_table(dtb_section)
    got = hashlib.sha256(raw).hexdigest()
    ok = (got == expected_sha) if expected_sha else True
    print('[DTB] %s: section=%d B sha256=%s unwrapped=%d B sha256=%s expected=%s %s'
          % (label, len(dtb_section), hashlib.sha256(dtb_section).hexdigest()[:16],
             len(raw), got[:16], expected_sha[:16] if expected_sha else '-',
             'OK' if ok else 'MISMATCH'))
    if not ok:
        raise RuntimeError('DTB sha256 mismatch for %s' % label)
    with tempfile.NamedTemporaryFile(prefix='dtb_', suffix='.dtb', delete=False) as f:
        f.write(raw); path = f.name
    try:
        checks = [
            ('/soc/usb0@11201000', 'dr_mode', 'otg'),
            ('/soc/usb1@11211000', 'dr_mode', 'otg'),
            ('/soc/usb0@11201000', 'role-switch-default-mode', 'peripheral'),
        ]
        for node, prop, want in checks:
            gotv = fdtget(path, node, prop)
            print('[DTB] fdtget %s %s = %r (want %r) %s' % (node, prop, gotv, want, 'OK' if gotv == want else 'FAIL'))
            if gotv != want:
                raise RuntimeError('DTB property mismatch: %s %s' % (node, prop))
        p = subprocess.run(['fdtget', '-t', 'u', path, '/dispsys_config@14000000', 'helper-value'],
                           capture_output=True, text=True)
        vals = [int(x) for x in p.stdout.split()] if p.returncode == 0 else []
        idle = vals[6] if len(vals) > 6 else None
        print('[DTB] fdtget /dispsys_config@14000000 helper-value[MTK_DRM_OPT_IDLE_MGR] = %r (want 0) %s'
              % (idle, 'OK' if idle == 0 else 'FAIL'))
        if idle != 0:
            raise RuntimeError('DTB MTK_DRM_OPT_IDLE_MGR != 0')
    finally:
        os.unlink(path)
    return got

def build_vendor_boot(base_vb, cap, modules_dir, order, load_list, out_path, exclude=(),
                      release='7.3.2', expected_dtb_sha=R80_DTB_SHA256, strict=True,
                      system_map=DEFAULT_SYSMAP, symvers=DEFAULT_SYMVERS):
    vb = open(base_vb, 'rb').read()
    parts = split_vendor_boot(vb)
    print('[DTB] base %s' % base_vb)
    base_dtb_sha = verify_dtb_section(parts['dtb'], expected_dtb_sha, 'base')
    if not parts['vr'].startswith(LZ4_MAGIC):
        raise ValueError('vendor ramdisk not lz4 legacy')
    cpio = subprocess.run(['lz4', '-d', '-c'], input=parts['vr'], capture_output=True, check=True).stdout
    entries = parse_cpio(cpio)
    exclude_set = set(exclude)
    modules = []
    for n in order:
        b = os.path.basename(n)
        if b in exclude_set:
            raise RuntimeError('module %s is in --exclude-list (vendor_dlkm overlap)' % b)
        if not os.path.exists(os.path.join(modules_dir, b)):
            raise RuntimeError('missing module: %s' % b)
        if b not in modules:
            modules.append(b)
    if strict:
        extra = sorted(f for f in os.listdir(modules_dir) if f.endswith('.ko') and f not in set(modules))
        if extra:
            print('[STRICT] excluding %d modules not in --order (e.g. %s)' % (len(extra), extra[:5]))
    else:
        for f in sorted(os.listdir(modules_dir)):
            if f.endswith('.ko') and f not in modules:
                modules.append(f)
    load = list(load_list) if load_list else list(modules)
    for m in load:
        if m not in modules:
            raise RuntimeError('modules.load entry not in image list: %s' % m)
    if not modules:
        raise ValueError('no modules selected')
    meta = gen_metadata(modules, modules_dir, '/lib/modules', release, system_map, symvers)
    out = bytearray(); ino = 1
    for name, raw in entries:
        if name == 'TRAILER!!!':
            continue
        norm = name.lstrip('./')
        if norm.startswith('lib/modules/') and (norm.endswith('.ko') or norm.startswith('lib/modules/modules.')):
            continue
        out += raw
        ino += 1
    for b in modules:
        out += newc_entry('lib/modules/' + b, open(os.path.join(modules_dir, b), 'rb').read(), ino)
        ino += 1
    out += newc_entry('lib/modules/modules.load', ('\n'.join(load) + '\n').encode(), ino); ino += 1
    out += newc_entry('lib/modules/modules.load.recovery', ('\n'.join(load) + '\n').encode(), ino); ino += 1
    for name in ('modules.dep', 'modules.alias', 'modules.softdep'):
        out += newc_entry('lib/modules/' + name, meta[name].encode(), ino); ino += 1
    out += make_trailer(ino)
    cpio_new = bytes(out)
    enc = subprocess.run(['lz4', '-l', '-12', '-c'], input=cpio_new, capture_output=True, check=True).stdout
    struct.pack_into('<II', parts['vrt'], 0, len(enc), 0)
    new_hdr = bytearray(parts['hdr_sz'])
    struct.pack_into('<8sIIIII', new_hdr, 0, VNDRBOOT_MAGIC, parts['hdr_ver'], parts['page_sz'],
                     parts['k_addr'], parts['r_addr'], len(enc))
    new_hdr[28:28+2048] = vb[28:28+2048]
    struct.pack_into('<I', new_hdr, 2076, struct.unpack_from('<I', vb, 2076)[0])
    new_hdr[2080:2080+16] = vb[2080:2080+16]
    struct.pack_into('<IIQ', new_hdr, 2096, parts['hdr_sz'], len(parts['dtb']), parts['dtb_addr'])
    struct.pack_into('<IIII', new_hdr, 2112, len(parts['vrt']), parts['vrt_cnt'], parts['vrt_ent_sz'], len(parts['bc']))
    img = (pad_to(bytes(new_hdr), parts['page_sz']) + pad_to(enc, parts['page_sz'])
           + pad_to(parts['dtb'], parts['page_sz']) + pad_to(bytes(parts['vrt']), parts['page_sz'])
           + (pad_to(parts['bc'], parts['page_sz']) if parts['bc'] else b''))
    if cap and len(img) > cap:
        raise RuntimeError('vendor_boot %d > cap %d' % (len(img), cap))
    open(out_path, 'wb').write(img)
    # Verify the written image's DTB against r80 and fdtget expectations.
    outp = split_vendor_boot(open(out_path, 'rb').read())
    out_dtb_sha = verify_dtb_section(outp['dtb'], expected_dtb_sha, 'output')
    if out_dtb_sha != base_dtb_sha:
        raise RuntimeError('output DTB differs from base r80 DTB')
    print('[OK] %s: %d B, modules=%d, load=%d, cpio=%d, vramdisk=%d, sha256=%s'
          % (out_path, len(img), len(modules), len(load), len(cpio_new), len(enc),
             hashlib.sha256(img).hexdigest()[:16]))
    print('[META] modules.dep=%d B alias=%d B softdep=%d B'
          % (len(meta['modules.dep']), len(meta['modules.alias']), len(meta['modules.softdep'])))

def main():
    ap = argparse.ArgumentParser()
    default_base = os.path.join(SCRIPT_DIR, '..', 'stock', 'vendor_boot-r80.img')
    ap.add_argument('--base-vendor-boot', default=default_base,
                    help='base vendor_boot; default carries the 7.3 modified r80 DTB')
    ap.add_argument('--modules-dir', required=True)
    ap.add_argument('--order', required=True, nargs='+', help='module list files (image contents, load order)')
    ap.add_argument('--load-list', default=None, help='modules.load list (default: same as --order)')
    ap.add_argument('--exclude-list', default=None, help='module list that must NOT appear in vendor_boot')
    ap.add_argument('--out', required=True)
    ap.add_argument('--cap', type=int, default=67108864)
    ap.add_argument('--release', default='7.3.2')
    ap.add_argument('--expected-dtb-sha256', default=R80_DTB_SHA256)
    ap.add_argument('--system-map', default=DEFAULT_SYSMAP)
    ap.add_argument('--symvers', default=DEFAULT_SYMVERS)
    ap.add_argument('--strict-order', dest='strict_order', action='store_true', default=True)
    ap.add_argument('--allow-extra-modules', dest='strict_order', action='store_false',
                    help='legacy behaviour: append modules not listed in --order')
    args = ap.parse_args()
    def read(path):
        return [os.path.basename(l.strip()) for l in open(path) if l.strip() and not l.startswith('#')]
    order = []
    for p in args.order:
        order.extend(read(p))
    load = read(args.load_list) if args.load_list else None
    exclude = read(args.exclude_list) if args.exclude_list else []
    build_vendor_boot(args.base_vendor_boot, args.cap, args.modules_dir, order, load, args.out,
                      exclude=exclude, release=args.release, expected_dtb_sha=args.expected_dtb_sha256,
                      strict=args.strict_order, system_map=args.system_map, symvers=args.symvers)

if __name__ == '__main__':
    main()