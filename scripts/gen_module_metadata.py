#!/usr/bin/env python3
# Generate modules.dep / modules.alias / modules.softdep for a flat Android module dir
# (e.g. /lib/modules in vendor_boot, /vendor_dlkm/lib/modules in vendor_dlkm) using depmod.
import argparse, os, re, shutil, subprocess, sys, tempfile

ROOT = '/home/setsuneko/MiMo/7.3-gki2'
DEFAULT_SYSMAP = ROOT + '/daumier-5.10start/out/build-gki/System.map'
DEFAULT_SYMVERS = ROOT + '/daumier-5.10start/out/build-gki/vmlinux.symvers'

def generate(modules, modules_dir, prefix, release, system_map=DEFAULT_SYSMAP,
             symvers=DEFAULT_SYMVERS, keep_work=False):
    """Return dict with modules.dep/modules.alias/modules.softdep text (paths prefixed)."""
    work = tempfile.mkdtemp(prefix='depmod_')
    rel_dir = os.path.join(work, 'lib', 'modules', release)
    os.makedirs(rel_dir)
    for m in modules:
        src = os.path.join(modules_dir, m)
        if not os.path.exists(src):
            raise SystemExit('missing module for depmod: ' + m)
        shutil.copy2(src, os.path.join(rel_dir, m))
    # Silence depmod warnings about absent kernel build metadata files.
    for f in ('modules.order', 'modules.builtin', 'modules.builtin.modinfo'):
        open(os.path.join(rel_dir, f), 'w').close()
    cmd = ['depmod', '-b', work, '-F', system_map, '-E', symvers, '-a', release]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        sys.stderr.write(p.stdout + p.stderr)
        raise SystemExit('depmod failed with %d' % p.returncode)
    out = {}
    for f in ('modules.dep', 'modules.alias', 'modules.softdep'):
        fp = os.path.join(rel_dir, f)
        out[f] = open(fp).read() if os.path.exists(fp) else ''
    # Rewrite modules.dep module paths to the on-device mount path.
    lines = []
    for line in out['modules.dep'].splitlines():
        if ':' not in line:
            lines.append(line)
            continue
        mod, deps = line.split(':', 1)
        mod = prefix + '/' + os.path.basename(mod.strip())
        dl = [prefix + '/' + os.path.basename(d.strip()) for d in deps.split()]
        lines.append(mod + ':' + ((' ' + ' '.join(dl)) if dl else ''))
    out['modules.dep'] = '\n'.join(lines) + ('\n' if lines else '')
    if not out['modules.alias'].strip():
        out['modules.alias'] = '# Aliases extracted from modules themselves.\n'
    if not out['modules.softdep'].strip():
        out['modules.softdep'] = '# Soft dependencies extracted from modules themselves.\n'
    if keep_work:
        print('depmod workdir:', work, file=sys.stderr)
    else:
        shutil.rmtree(work, ignore_errors=True)
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--modules-dir', required=True)
    ap.add_argument('--modules-list', required=True)
    ap.add_argument('--prefix', required=True, help='e.g. /lib/modules or /vendor_dlkm/lib/modules')
    ap.add_argument('--release', required=True)
    ap.add_argument('--system-map', default=DEFAULT_SYSMAP)
    ap.add_argument('--symvers', default=DEFAULT_SYMVERS)
    ap.add_argument('--out-dir', required=True)
    args = ap.parse_args()
    mods = [l.strip() for l in open(args.modules_list) if l.strip() and not l.startswith('#')]
    out = generate(mods, args.modules_dir, args.prefix, args.release, args.system_map, args.symvers)
    os.makedirs(args.out_dir, exist_ok=True)
    for name, data in out.items():
        open(os.path.join(args.out_dir, name), 'w').write(data)
        print('%-16s %7d bytes' % (name, len(data)))

if __name__ == '__main__':
    main()