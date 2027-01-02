#!/usr/bin/env python3
# Real GKI ABI health check for the vendor module set.
#  a) every undefined symbol of every packaged .ko must be exported by the GKI
#     boot vmlinux (build-gki/vmlinux.symvers) or by another packaged .ko
#  b) compare overlapping symbol CRCs between build-vendor/Module.symvers and
#     build-gki/vmlinux.symvers
#  c) verify every module's __versions entry against the expected CRC
import argparse, collections, hashlib, json, os, re, struct, subprocess, sys

ROOT = '/home/setsuneko/MiMo/7.3-gki2'
GKI_OUT = ROOT + '/daumier-5.10start/out/build-gki'
VENDOR = ROOT + '/vendor_modules_build'
MODDIR = VENDOR + '/out/gki-modules'
GKI_SYMVERS = GKI_OUT + '/vmlinux.symvers'
VEN_SYMVERS = VENDOR + '/out/build-vendor/Module.symvers'
LLVM_NM = ROOT + '/prebuilt-toolchains/prebuilts/clang/host/linux-x86/clang-r547379/bin/llvm-nm'

def read_list(p):
    return [os.path.basename(l.strip()) for l in open(p) if l.strip() and not l.startswith('#')]

def parse_symvers(path):
    """Return (vmlinux_exports, module_exports, sym2mods); module_exports: mod->sym->crc."""
    vmlinux, mods = {}, collections.defaultdict(dict)
    for line in open(path, errors='ignore'):
        p = line.rstrip('\n').split('\t')
        if len(p) < 3:
            continue
        crc, sym, mod = p[0], p[1], p[2]
        try:
            crc = int(crc, 16)
        except ValueError:
            continue
        if mod == 'vmlinux':
            vmlinux[sym] = crc
        else:
            mods[mod][sym] = crc
    return vmlinux, mods

def norm_exporter(mod, ourset):
    base = os.path.basename(mod)
    if base.endswith('.ko'):
        base = base[:-3]
    for c in (base, base.replace('-', '_'), base.replace('_', '-')):
        if c + '.ko' in ourset:
            return c + '.ko'
    return None

def elf_section(path, want):
    d = open(path, 'rb').read()
    if d[:4] != b'\x7fELF':
        return None
    is64 = d[4] == 2; end = '<' if d[5] == 1 else '>'
    if is64:
        shoff = struct.unpack_from(end + 'Q', d, 0x28)[0]
        shentsize = struct.unpack_from(end + 'H', d, 0x3a)[0]
        shnum = struct.unpack_from(end + 'H', d, 0x3c)[0]
        shstrndx = struct.unpack_from(end + 'H', d, 0x3e)[0]
    else:
        shoff = struct.unpack_from(end + 'I', d, 0x20)[0]
        shentsize = struct.unpack_from(end + 'H', d, 0x2e)[0]
        shnum = struct.unpack_from(end + 'H', d, 0x30)[0]
        shstrndx = struct.unpack_from(end + 'H', d, 0x32)[0]
    def sh(i):
        off = shoff + i * shentsize
        if is64:
            return struct.unpack_from(end + 'IIQQQQIIQQ', d, off)
        return struct.unpack_from(end + 'IIIIIIIIII', d, off)
    stroff = sh(shstrndx)[4]
    for i in range(shnum):
        name, typ, flags, addr, offset, size, link, info, align, entsize = sh(i)
        nm = d[stroff+name:d.index(b'\x00', stroff+name)].decode('utf-8', 'replace')
        if nm == want:
            return offset, size
    return None

def parse_versions(ko):
    r = elf_section(ko, '__versions')
    if not r:
        return []
    off, size = r
    d = open(ko, 'rb').read()
    out = []
    for i in range(size // 64):
        crc = struct.unpack_from('<Q', d, off + i * 64)[0]
        name = d[off + i * 64 + 8: off + i * 64 + 64].split(b'\x00')[0].decode('utf-8', 'replace')
        out.append((crc, name))
    return out

def ko_exports(ko):
    out = subprocess.run([LLVM_NM, '--defined-only', ko], capture_output=True, text=True).stdout
    syms = set()
    for line in out.splitlines():
        parts = line.split()
        if not parts:
            continue
        name = parts[-1]
        m = re.match(r'^__ksymtab(?:_gpl)?_(.+)$', name)
        if m:
            syms.add(m.group(1))
    return syms

def ko_undef(ko):
    out = subprocess.run(['nm', '-u', ko], capture_output=True, text=True).stdout
    syms = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == 'U':
            syms.add(parts[1])
    return syms

def ko_vermagic(ko):
    p = subprocess.run(['modinfo', '-F', 'vermagic', ko], capture_output=True, text=True)
    return p.stdout.strip()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--modules-dir', default=MODDIR)
    ap.add_argument('--modules-list', default=MODDIR + '/modules.list')
    ap.add_argument('--out-json', default=VENDOR + '/out/abi_check.json')
    args = ap.parse_args()
    ours = read_list(args.modules_list)
    ourset = set(ours)
    gki_vmlinux, _ = parse_symvers(GKI_SYMVERS)
    ven_vmlinux, ven_mods_raw = parse_symvers(VEN_SYMVERS)
    # normalize vendor module exports
    ven_mods = collections.defaultdict(dict)  # normalized module -> sym -> crc
    sym2mods = collections.defaultdict(set)
    unmatched_exp = collections.Counter()
    for mod, syms in ven_mods_raw.items():
        n = norm_exporter(mod, ourset)
        if n is None:
            unmatched_exp[mod] += len(syms)
            continue
        for s, crc in syms.items():
            ven_mods[n][s] = crc
            sym2mods[s].add(n)
    # also build export table directly from each packaged .ko
    ko_exp = {m: ko_exports(os.path.join(args.modules_dir, m)) for m in ours}
    ko_exp_all = set().union(*ko_exp.values()) if ko_exp else set()
    for s in ko_exp_all:
        sym2mods.setdefault(s, set())
    # cross-check Module.symvers module exports vs __ksymtab in .ko
    exp_cross = []
    for m in ours:
        sym_sv = set(ven_mods.get(m, {}))
        if sym_sv != ko_exp.get(m, set()):
            exp_cross.append((m, sorted(sym_sv - ko_exp.get(m, set()))[:5], sorted(ko_exp.get(m, set()) - sym_sv)[:5]))
    # ---- (a) undefined symbol check ----
    missing = []
    total_undef = 0
    for m in ours:
        ko = os.path.join(args.modules_dir, m)
        for s in sorted(ko_undef(ko)):
            total_undef += 1
            if s in gki_vmlinux:
                continue
            if s in ko_exp_all or s in sym2mods:
                continue
            missing.append((m, s))
    # ---- (b) GKI vs vendor vmlinux CRC comparison ----
    crc_mismatch = []
    overlap = 0
    for s, gcrc in gki_vmlinux.items():
        if s in ven_vmlinux:
            overlap += 1
            if ven_vmlinux[s] != gcrc:
                crc_mismatch.append((s, hex(gcrc), hex(ven_vmlinux[s])))
    # ---- (c) __versions check ----
    ver_mismatch = []
    ver_unknown = []
    ver_missing = []
    ver_total = 0
    for m in ours:
        ko = os.path.join(args.modules_dir, m)
        versions = parse_versions(ko)
        vmap = {name: crc for crc, name in versions}
        ver_total += len(versions)
        undef = ko_undef(ko)
        for crc, name in versions:
            if name in gki_vmlinux:
                if crc != gki_vmlinux[name]:
                    ver_mismatch.append((m, name, hex(crc), hex(gki_vmlinux[name])))
            elif name in sym2mods:
                # exported by another module: expected CRC from that module's __versions/ksymtab
                exp = None
                for em in sym2mods[name]:
                    if name in ven_mods.get(em, {}):
                        exp = ven_mods[em][name]; break
                if exp is None:
                    ver_unknown.append((m, name, 'no module CRC'))
                elif crc != exp:
                    ver_mismatch.append((m, name, hex(crc), hex(exp)))
            else:
                ver_unknown.append((m, name, 'not in GKI or module exports'))
        for s in undef:
            if s in gki_vmlinux:
                # CRC 0 means the symbol is intentionally unversioned (genksyms
                # could not produce a CRC); no __versions entry is expected.
                if gki_vmlinux[s] != 0 and s not in vmap:
                    ver_missing.append((m, s))
            elif s in sym2mods:
                exp = None
                for em in sym2mods[s]:
                    if s in ven_mods.get(em, {}):
                        exp = ven_mods[em][s]; break
                if exp not in (None, 0) and s not in vmap:
                    ver_missing.append((m, s))
    # ---- vermagic ----
    rel = subprocess.run(['strings', GKI_OUT + '/vmlinux'], capture_output=True, text=True).stdout
    release = None
    for line in rel.splitlines():
        if line.startswith('Linux version '):
            release = line.split()[2]; break
    vermagics = collections.Counter()
    vermagic_bad = []
    for m in ours:
        vm = ko_vermagic(os.path.join(args.modules_dir, m))
        vermagics[vm] += 1
        if release and not vm.startswith(release + ' '):
            vermagic_bad.append((m, vm))
        if 'modversions' not in vm:
            vermagic_bad.append((m, vm + ' (no modversions)'))
    res = {
        'modules': len(ours), 'gki_exports': len(gki_vmlinux), 'vendor_vmlinux_exports': len(ven_vmlinux),
        'vendor_module_exporting_modules': len(ven_mods), 'vendor_module_exports': sum(len(v) for v in ven_mods.values()),
        'ko_ksymtab_exports': len(ko_exp_all), 'symvers_export_crosscheck_mismatches': exp_cross,
        'total_undefined_refs': total_undef, 'missing_symbols': missing,
        'overlap_symbols': overlap, 'crc_mismatches': crc_mismatch,
        'versions_entries': ver_total, 'versions_crc_mismatches': ver_mismatch,
        'versions_unknown': ver_unknown, 'versions_missing': ver_missing,
        'gki_release': release, 'vermagics': dict(vermagics), 'vermagic_bad': vermagic_bad,
    }
    json.dump(res, open(args.out_json, 'w'), indent=1)
    print('=== GKI ABI health check ===')
    print('modules:', len(ours), ' GKI exported symbols:', len(gki_vmlinux),
          ' vendor vmlinux exports:', len(ven_vmlinux), ' vendor module exports:', sum(len(v) for v in ven_mods.values()))
    print('module export cross-check (Module.symvers vs __ksymtab): mismatches =', len(exp_cross))
    for x in exp_cross[:10]: print('  CROSS', x)
    print('--- (a) undefined symbols ---')
    print('total undefined refs:', total_undef, ' missing symbols:', len(missing))
    for x in missing[:30]: print('  MISSING', x)
    print('--- (b) GKI vs vendor vmlinux CRC ---')
    print('overlapping symbols:', overlap, ' CRC mismatches:', len(crc_mismatch))
    for x in crc_mismatch[:30]: print('  CRC', x)
    print('--- (c) module __versions ---')
    print('__versions entries:', ver_total, ' CRC mismatches:', len(ver_mismatch),
          ' unknown:', len(ver_unknown), ' missing entries:', len(ver_missing))
    for x in ver_mismatch[:20]: print('  VER_CRC', x)
    for x in ver_unknown[:20]: print('  VER_UNKNOWN', x)
    for x in ver_missing[:20]: print('  VER_MISSING', x)
    print('--- vermagic ---')
    print('GKI release:', release)
    for k, v in vermagics.items(): print('  %4d  %s' % (v, k))
    print('bad vermagic:', len(vermagic_bad))
    bad = bool(missing or crc_mismatch or ver_mismatch or ver_unknown or ver_missing or vermagic_bad or exp_cross)
    print('RESULT:', 'FAIL' if bad else 'PASS')
    return 1 if bad else 0

if __name__ == '__main__':
    sys.exit(main())
