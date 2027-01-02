#!/usr/bin/env python3
# Pack vendor_dlkm.img (erofs) from stock vendor_dlkm template + staged vendor modules.
# - strict order: only modules listed in --order are packed
# - --load-list controls modules.load (default: all --order modules)
# - depmod-generated modules.dep / modules.alias / modules.softdep with
#   /vendor_dlkm/lib/modules paths
# - SELinux xattrs via mkfs.erofs --file-contexts (stock /vendor_dlkm labels)
# - fixed UUID, 4K alignment, size cap, fsck.erofs + dump.erofs self-checks
import argparse, hashlib, os, re, shutil, subprocess, sys, tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from gen_module_metadata import generate as gen_metadata, DEFAULT_SYSMAP, DEFAULT_SYMVERS

VENDOR = os.path.dirname(SCRIPT_DIR)
DEFAULT_FILE_CONTEXTS = os.path.join(VENDOR, 'configs', 'vendor_dlkm_file_contexts')
DEFAULT_UUID = 'D6818B49-70FD-B139-4B28-2DDD385F5181'

def find_tool(name, tool_dir):
    cands = []
    if tool_dir:
        cands.append(os.path.join(tool_dir, name))
    w = shutil.which(name)
    if w:
        cands.append(w)
    for c in cands:
        if c and os.path.exists(c):
            return c
    raise SystemExit('tool not found: %s (set --erofs-tools)' % name)

def main():
    ap = argparse.ArgumentParser()
    default_stock = os.path.join(SCRIPT_DIR, '..', 'stock', 'vendor_dlkm.img')
    ap.add_argument('--stock-vendor-dlkm', default=default_stock)
    ap.add_argument('--modules-dir', required=True)
    ap.add_argument('--order', required=True, help='module list file: all modules to place in vendor_dlkm')
    ap.add_argument('--load-list', default=None, help='modules.load list (default: same as --order)')
    ap.add_argument('--exclude-list', default=None, help='module list that must NOT appear in vendor_dlkm')
    ap.add_argument('--out', required=True)
    ap.add_argument('--erofs-tools', default=os.path.join(SCRIPT_DIR, '..', 'tools', 'erofs'))
    ap.add_argument('--cap', type=int, default=19111936)
    ap.add_argument('--file-contexts', default=DEFAULT_FILE_CONTEXTS,
                    help='SELinux file_contexts (paths relative to image root)')
    ap.add_argument('--uuid', default=DEFAULT_UUID, help='fixed erofs filesystem UUID')
    ap.add_argument('--skip-xattr-verify', action='store_true',
                    help='skip dump.erofs SELinux xattr self-check')
    ap.add_argument('--work-dir', default=None)
    ap.add_argument('--release', default='7.3.2')
    ap.add_argument('--system-map', default=DEFAULT_SYSMAP)
    ap.add_argument('--symvers', default=DEFAULT_SYMVERS)
    ap.add_argument('--strict-order', dest='strict_order', action='store_true', default=True)
    ap.add_argument('--allow-extra-modules', dest='strict_order', action='store_false')
    args = ap.parse_args()

    def read(path):
        return [os.path.basename(l.strip()) for l in open(path) if l.strip() and not l.startswith('#')]
    modules = []
    for n in read(args.order):
        if n not in modules:
            modules.append(n)
    exclude = set(read(args.exclude_list)) if args.exclude_list else set()
    for m in modules:
        if m in exclude:
            raise SystemExit('module %s is in --exclude-list (vendor_boot overlap)' % m)
        if not os.path.exists(os.path.join(args.modules_dir, m)):
            raise SystemExit('missing module: ' + m)
    load = read(args.load_list) if args.load_list else list(modules)
    for m in load:
        if m not in modules:
            raise SystemExit('modules.load entry not in image list: ' + m)
    if not modules:
        raise SystemExit('empty vendor_dlkm module list')
    fc = os.path.abspath(args.file_contexts)
    if not os.path.isfile(fc):
        raise SystemExit('missing SELinux file contexts: ' + fc)

    stock = os.path.abspath(args.stock_vendor_dlkm)
    work = args.work_dir or tempfile.mkdtemp(prefix='vendor_dlkm_')
    root = os.path.join(work, 'root')
    if os.path.exists(root):
        shutil.rmtree(root)
    os.makedirs(root)
    fsck = find_tool('fsck.erofs', args.erofs_tools)
    subprocess.run([fsck, '--extract=' + root, stock], check=True)

    moddir = os.path.join(root, 'lib', 'modules')
    os.makedirs(moddir, exist_ok=True)
    for f in os.listdir(moddir):
        if f.endswith('.ko') or f.startswith('modules.'):
            os.remove(os.path.join(moddir, f))
    for m in modules:
        shutil.copy2(os.path.join(args.modules_dir, m), os.path.join(moddir, m))
    meta = gen_metadata(modules, args.modules_dir, '/vendor_dlkm/lib/modules', args.release,
                        args.system_map, args.symvers)
    open(os.path.join(moddir, 'modules.load'), 'w').write('\n'.join(load) + '\n')
    for name in ('modules.dep', 'modules.alias', 'modules.softdep'):
        open(os.path.join(moddir, name), 'w').write(meta[name])
    # Match stock vendor_dlkm modes (dirs 0755, files 0644) for future Enforcing.
    for dirpath, dirnames, filenames in os.walk(root):
        os.chmod(dirpath, 0o755)
        for fn in filenames:
            fp = os.path.join(dirpath, fn)
            if not os.path.islink(fp):
                os.chmod(fp, 0o644)

    mkfs = find_tool('mkfs.erofs', args.erofs_tools)
    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    # Fixed filesystem UUID keeps rebuilds deterministic (mkfs byte-swaps the first fields).
    subprocess.run([mkfs, '-zlz4', '-b', '4096', '--all-root', '-T', '0',
                    '-U', args.uuid, '--file-contexts=' + fc, out, root], check=True)
    size = os.path.getsize(out)
    if args.cap and size > args.cap:
        raise SystemExit('vendor_dlkm %d > cap %d' % (size, args.cap))
    if size % 4096 != 0:
        raise SystemExit('vendor_dlkm %d is not 4K aligned' % size)
    # Full image integrity check.
    subprocess.run([fsck, out], check=True, capture_output=True)

    # SELinux xattr self-check: every inode in the image must carry a
    # security.selinux xattr. dump.erofs 1.7.1 reports Xattr size, not the
    # label string; exact labels are verified by loop-mount ls -Z on device.
    xattr_paths = 0
    if not args.skip_xattr_verify:
        dump = find_tool('dump.erofs', args.erofs_tools)
        sb = subprocess.run([dump, '-s', out], check=True, capture_output=True, text=True).stdout
        mu = re.search(r'Filesystem UUID:\s*([0-9a-fA-F-]+)', sb)
        if not mu:
            raise SystemExit('dump.erofs: UUID not found in superblock output')
        if mu.group(1).lower() != args.uuid.lower():
            raise SystemExit('UUID mismatch: image=%s expected=%s' % (mu.group(1), args.uuid))
        paths = ['/']
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort(); filenames.sort()
            for name in dirnames + filenames:
                paths.append('/' + os.path.relpath(os.path.join(dirpath, name), root))
        bad = []
        for p in paths:
            r = subprocess.run([dump, '--path=' + p, out], capture_output=True, text=True)
            m = re.search(r'Xattr size:\s*(\d+)', r.stdout or '')
            if r.returncode != 0 or not m or int(m.group(1)) == 0:
                bad.append(p)
        if bad:
            raise SystemExit('missing SELinux xattr on %d/%d paths (e.g. %s)' % (len(bad), len(paths), bad[:8]))
        xattr_paths = len(paths)
    print('[OK] %s: %d B, modules=%d, load=%d, sha256=%s'
          % (out, size, len(modules), len(load), hashlib.sha256(open(out, 'rb').read()).hexdigest()[:16]))
    print('[META] modules.dep=%d B alias=%d B softdep=%d B'
          % (len(meta['modules.dep']), len(meta['modules.alias']), len(meta['modules.softdep'])))
    print('[XATTR] file-contexts=%s uuid=%s xattr_paths=%d%s'
          % (fc, args.uuid, xattr_paths, ' (skipped)' if args.skip_xattr_verify else ''))

if __name__ == '__main__':
    main()
