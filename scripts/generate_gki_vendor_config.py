#!/usr/bin/env python3
# Generate a vendor-module config fragment for the GKI split from daumier board fragments.
# Rules:
# - read Kconfig symbol types from the kernel tree
# - if --gki-config is given, any symbol that the GKI boot config sets to y/m (or a
#   non-empty value) is KEPT AS IN GKI; board fragments cannot override it.  This keeps
#   the module ABI (struct layouts / genksyms CRCs) identical to the GKI boot image.
# - board-only tristate switches are converted from =y to =m; bool/string/int kept as-is
# - preserves the canonical daumier fragment order (bt last so it is not clobbered by wifi)
# - strips board CONFIG_LOCALVERSION overrides; the caller pins the GKI release
# - optional --overrides fragment is appended after the board fragments
import argparse, os, re, sys

CANON_ORDER = [
    'daumier_builtin.config', 'daumier_audio.config', 'daumier_modem.config',
    'daumier_vib.config', 'daumier_wifi.config', 'daumier_fp.config',
    'daumier_dt2w.config', 'daumier_bt.config',
]

def collect_types(repo):
    types = {}
    for dp, dn, fn in os.walk(repo):
        if '/.git' in dp or '/Documentation' in dp or '/tools' in dp:
            continue
        for f in fn:
            if not (f.startswith('Kconfig') or f.endswith('Kconfig')):
                continue
            try:
                lines = open(os.path.join(dp, f), errors='ignore').read().splitlines()
            except OSError:
                continue
            cur = None
            for l in lines:
                m = re.match(r'^\s*(?:menu)?config\s+([A-Za-z0-9_]+)\s*$', l)
                if m:
                    cur = m.group(1)
                    continue
                if cur:
                    m2 = re.match(r'^\s*(bool|tristate|string|int|hex|def_bool|def_tristate)\b', l)
                    if m2:
                        t = m2.group(1)
                        if t.startswith('def_'):
                            t = t[4:]
                        types.setdefault(cur, t)
                        cur = None
                    elif re.match(r'^\s*(choice|endchoice|menu|endmenu|if|endif|comment|source|help|---help---)\b', l):
                        cur = None
    return types

def parse_config(path):
    cfg = {}
    for line in open(path, errors='ignore'):
        line = line.strip()
        m = re.match(r'^(CONFIG_[A-Za-z0-9_]+)=(.+)$', line)
        if m:
            cfg[m.group(1)] = m.group(2)
            continue
        m = re.match(r'^# (CONFIG_[A-Za-z0-9_]+) is not set$', line)
        if m:
            cfg[m.group(1)] = 'n'
    return cfg

def split_sym(line):
    m = re.match(r'^(CONFIG_[A-Za-z0-9_]+)=(.*)$', line)
    if m:
        return m.group(1), m.group(2), True
    m = re.match(r'^# (CONFIG_[A-Za-z0-9_]+) is not set$', line)
    if m:
        return m.group(1), 'n', False
    return None, None, False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--localversion', default=None,
                    help='exact CONFIG_LOCALVERSION suffix to pin (disables LOCALVERSION_AUTO)')
    ap.add_argument('--gki-config', default=None,
                    help='GKI boot .config; symbols set to y/m there are kept as-is')
    ap.add_argument('--overrides', default=None,
                    help='extra fragment appended after the board fragments')
    args = ap.parse_args()

    repo = os.path.abspath(args.repo)
    types = collect_types(repo)
    gki = parse_config(args.gki_config) if args.gki_config else {}
    frag_dir = os.path.join(repo, 'arch/arm64/configs/vendor')
    out = []
    stats = {}
    kept_gki = []
    for name in CANON_ORDER:
        p = os.path.join(frag_dir, name)
        if not os.path.exists(p):
            continue
        out.append('# from ' + name)
        for line in open(p):
            line = line.rstrip('\n')
            if line.startswith('CONFIG_LOCALVERSION=') or line.startswith('CONFIG_LOCALVERSION_AUTO'):
                continue
            if line.startswith('# CONFIG_LOCALVERSION_AUTO'):
                continue
            sym, val, is_set = split_sym(line)
            if sym and gki.get(sym, 'n') in ('y', 'm'):
                kept_gki.append((sym, gki[sym], val))
                continue
            if is_set and val == 'y':
                t = types.get(sym[7:], 'unknown')
                stats[t] = stats.get(t, 0) + 1
                out.append('CONFIG_' + sym[7:] + ('=m' if t == 'tristate' else '=y'))
            else:
                out.append(line)
    if args.overrides:
        out.append('# --- GKI-split overrides ---')
        for line in open(args.overrides):
            line = line.rstrip('\n')
            if line.strip():
                out.append(line)
    if args.localversion is not None:
        lv = args.localversion
        out.append('# pinned by generator: match the GKI boot kernel release')
        out.append('CONFIG_LOCALVERSION="' + lv + '"')
        out.append('# CONFIG_LOCALVERSION_AUTO is not set')
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    open(args.out, 'w').write('\n'.join(out) + '\n')
    print('wrote', args.out, 'symbols:', stats, 'gki-kept:', len(kept_gki), file=sys.stderr)
    if kept_gki:
        print('GKI-owned symbols kept (sample):', kept_gki[:20], file=sys.stderr)

if __name__ == '__main__':
    main()
