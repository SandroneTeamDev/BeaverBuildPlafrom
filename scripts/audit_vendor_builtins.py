#!/usr/bin/env python3
# Audit vendor-only built-in objects (compiled into build-vendor/vmlinux, absent from GKI boot).
import collections, os, subprocess, sys
ROOT = '/home/setsuneko/MiMo/7.3-gki2'
GKI = ROOT + '/daumier-5.10start/out/build-gki'
VEN = ROOT + '/vendor_modules_build/out/build-vendor'
def builtin_members(outdir):
    res = {}
    for dp, dn, fn in os.walk(outdir):
        if 'built-in.a' in fn:
            p = os.path.join(dp, 'built-in.a')
            try:
                out = subprocess.run(['ar', 't', p], capture_output=True, text=True, check=True).stdout
            except Exception as e:
                continue
            rel = os.path.relpath(dp, outdir)
            for m in out.split():
                # In O= builds Kbuild passes absolute object paths to ar, so
                # archive member names may be absolute; normalize to tree-relative.
                if m.startswith(outdir + '/'):
                    m = m[len(outdir) + 1:]
                else:
                    m = os.path.join(rel, m)
                res[os.path.normpath(m)] = p
    return res
g = builtin_members(GKI)
v = builtin_members(VEN)
diff = sorted(set(v) - set(g))
print('GKI built-in objects:', len(g), ' vendor built-in objects:', len(v), ' vendor-only:', len(diff))
by_dir = collections.defaultdict(list)
for p in diff:
    by_dir[os.path.dirname(p)].append(os.path.basename(p))
for d in sorted(by_dir):
    print('%-65s %s' % (d, ' '.join(sorted(by_dir[d])[:12]) + (' ...' if len(by_dir[d]) > 12 else '')))
# also list vendor-only objects that are module objects (not built-in)
modobj = []
for dp, dn, fn in os.walk(VEN):
    for f in fn:
        if f.endswith('.o'):
            rel = os.path.normpath(os.path.relpath(os.path.join(dp, f), VEN))
            if rel not in v:
                modobj.append(rel)
print('vendor .o files not in any built-in.a (module objects):', len(modobj))
