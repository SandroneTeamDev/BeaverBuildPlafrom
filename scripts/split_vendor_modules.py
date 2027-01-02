#!/usr/bin/env python3
# Split built vendor modules into vendor_boot (early) and vendor_dlkm (rest).
#
# Fixes the original dependency-graph bug: Module.symvers stores the exporting
# module as a tree-relative path without '.ko' (e.g. drivers/clk/mediatek/clk-common),
# while the staged module list uses basenames with '.ko'.  All exporter names are
# normalized to basename + '.ko' (tolerating '-' vs '_' differences) before the
# export table is matched against our module set.
import argparse, collections, json, os, re, subprocess, sys

ROOT = '/home/setsuneko/MiMo/7.3-gki2'
VENDOR = ROOT + '/vendor_modules_build'
MODDIR = VENDOR + '/out/gki-modules'
SYMVERS = VENDOR + '/out/build-vendor/Module.symvers'
STOCK_VB = ROOT + '/daumier-5.10start/baseline/modules.load'
STOCK_VD = ROOT + '/daumier-5.10start/logs/vendor_dlkm-stock/vendor_dlkm-modules.load'

# Stock 5.10 module -> 7.3 GKI-split equivalent(s).  Empty list = intentionally not
# built (built-in in the GKI boot, or replaced by another driver).
REPLACE = {
    'ufs-mediatek-mod.ko': ['ufs-mediatek.ko'],
    'ufs-mediatek-dbg.ko': [],
    'mtk-mmc.ko': [], 'mtk-mmc-autok.ko': [], 'mtk-mmc-dbg.ko': [], 'cqhci.ko': [],
    'rpmb.ko': [], 'rpmb-mtk.ko': [],
}

# Boot-critical modules that must live in the vendor_boot ramdisk even if the
# stock list named them differently or omitted them.
VB_ESSENTIALS = [
    'ufs-mediatek.ko', 'ufshcd-core.ko', 'ufshcd-pltfrm.ko', 'ufshcd-dwc.ko',
    'phy-mtk-ufs.ko',
    # Drivers that were built-in in the stock/r80 vendor kernel but are loadable
    # modules in the 7.3 GKI split and are needed before display/GPU/USB/charger
    # probe (display mmsys/mutex/infracfg, DSI PHY, regulators, auxadc, GPU clocks,
    # dma-buf heap helpers, platform glue).
    'mtk-mmsys.ko', 'mtk-mutex.ko', 'mtk-infracfg.ko',
    'mt6316-regulator.ko', 'mt6577_auxadc.ko',
    'phy-mtk-mipi-dsi-drv.ko', 'phy-mtk-tphy.ko',
    'clk-mt6983-mfg_top_config.ko', 'mtk_heap_helpers.ko',
    'mtk_aod_scp.ko', 'devmpu.ko', 'mmsram.ko', 'msg_center.ko',
    'memory-amms.ko', 'gpio-shared-proxy.ko', 'qc_cp_manager.ko',
    'emi-mpu-v2.ko', 'emi-mpu-hook-v1.ko', 'mtk-devapc.ko',
]

# Extra modules to load at boot from vendor_dlkm (not in the stock load list
# because they were built-in in 5.10, but required by the 7.3 module split).
VD_ESSENTIALS = [
    'snd-soc-cs35l41-i2c.ko',
    'ccci_cldma.ko',
    # bluetooth.ko is a hard dependency of bt_drv_6983.ko (on-demand insmod by
    # init.bt_drv.rc); it was built-in in 5.10 and must be loaded at boot here.
    'bluetooth.ko',
    # Xiaomi fast-charge chip and display/GPU QoS wrapper (board drivers).
    'xmusb350.ko',
    'mmqos_wrapper.ko',
    # Mali base platform drivers (runtime DT providers for mali_kbase_mt6983;
    # stock vendor_dlkm order is mali_prot_alloc -> mali_mgm -> mali_kbase).
    'mali_prot_alloc.ko',
    'mali_mgm.ko',
]

# Non-daumier generic GKI / KUnit / heterogeneous modules that must not be
# shipped in vendor_dlkm.  A module matching this list is still kept if a kept
# board module depends on it (dependency closure), e.g. net/bluetooth/bluetooth.ko
# is required by bt_drv_6983.ko.
JUNK_PATH_RE = re.compile(r'^(?:'
    r'lib/kunit/|lib/crypto/tests/|lib/crc/|'
    r'kernel/kheaders|kernel/irq/refcount_interrupt_test|kernel/time/time_test|'
    r'fs/ext4/ext4-test|fs/fat/fat_test|fs/netfs/|'
    r'sound/soc/soc-topology-test|sound/soc/soc-utils-test|'
    r'net/|'
    r'drivers/net/|drivers/bluetooth/|'
    r'drivers/usb/class/|drivers/usb/serial/|drivers/usb/mon/|drivers/usb/phy/phy-generic|'
    r'drivers/hwtracing/coresight/|drivers/firmware/qcom/|drivers/thunderbolt/|'
    r'drivers/virtio/|drivers/block/virtio_blk|drivers/char/virtio_console|'
    r'drivers/hid/hid-uclogic-test|drivers/gnss/|drivers/tee/tee|'
    r'drivers/pps/|drivers/ptp/|drivers/rtc/test_rtc_lib|drivers/iio/test/|'
    r'drivers/input/tests/|drivers/of/of_kunit_helpers|'
    r'drivers/clk/clk-gate_test|drivers/clk/clk-test|drivers/clk/clk_kunit_helpers|'
    r'drivers/base/regmap/regmap-kunit|drivers/base/regmap/regmap-ram|drivers/base/regmap/regmap-raw-ram|'
    r'drivers/misc/open-dice|drivers/misc/vcpu_stall_detector|drivers/android/wonder|'
    r'drivers/char/hw_random/cctrng|drivers/leds/leds-pwm|drivers/leds/trigger/ledtrig-backlight-drm'
    r')')

# Probe-order dependencies that are NOT visible in Module.symvers but are
# required for the consumer's probe to find a provider.  The stock 5.10 module
# order has these providers before the consumers; keep that ordering.
PROBE_ORDER_DEPS = {
    # mtk_pd_adapter_probe() needs type_c_port0 (tcpc_mt6375); if tcpc is not
    # ready on the first probe, the retry can permanently return -EINVAL.
    'mtk_pd_adapter.ko': {'tcpc_mt6375.ko'},
    # mt6338_get_hw_ver() dereferences priv->hp_efuse; the nvmem provider
    # (pmic-hp-efuse) must be registered before snd-soc-mt6338 probes.
    'snd-soc-mt6338.ko': {'nvmem-mt6338-efuse.ko'},
    # kbase looks up physical-memory-group-manager / protected-memory-allocator
    # through DT phandles (no ELF symbol dependency); both drivers must probe
    # before mali_kbase_mt6983.  stock order: prot_alloc, mgm, kbase.
    'mali_kbase_mt6983.ko': {'mali_prot_alloc.ko', 'mali_mgm.ko'},
}

def module_paths():
    """Map basename .ko -> build-tree relative path."""
    path = {}
    root = VENDOR + '/out/build-vendor'
    for dp, dn, fn in os.walk(root):
        for f in fn:
            if f.endswith('.ko') and f not in path:
                path[f] = os.path.relpath(os.path.join(dp, f), root)
    return path

def read_list(path):
    out = []
    for line in open(path, errors='ignore'):
        line = line.strip()
        if line and not line.startswith('#'):
            out.append(os.path.basename(line))
    return out

def parse_symvers(path, ourset):
    """Return (exports_by_module, sym2mods) with normalized module names."""
    exports = collections.defaultdict(set)
    raw_exports = collections.defaultdict(set)
    unmatched = collections.Counter()
    for line in open(path, errors='ignore'):
        parts = line.rstrip('\n').split('\t')
        if len(parts) < 3:
            continue
        sym, mod = parts[1], parts[2]
        if not mod or mod == 'vmlinux':
            continue
        raw_exports[mod].add(sym)
    def norm(mod):
        base = os.path.basename(mod)
        if base.endswith('.ko'):
            base = base[:-3]
        cands = [base, base.replace('-', '_'), base.replace('_', '-')]
        for c in cands:
            if c + '.ko' in ourset:
                return c + '.ko'
        return None
    for mod, syms in raw_exports.items():
        n = norm(mod)
        if n is None:
            unmatched[mod] += len(syms)
            continue
        exports[n].update(syms)
    sym2mods = collections.defaultdict(set)
    for mod, syms in exports.items():
        for s in syms:
            sym2mods[s].add(mod)
    return exports, sym2mods, unmatched

def build_deps(ours, sym2mods):
    deps = {m: set() for m in ours}
    for m in ours:
        out = subprocess.run(['nm', '-u', os.path.join(MODDIR, m)],
                             capture_output=True, text=True).stdout
        for line in out.splitlines():
            parts = line.split()
            # Include weak undefined refs ('w') as well: depmod records weak
            # symbol providers as dependencies in modules.dep, so the load
            # order must satisfy them too (e.g. leds-mtk-disp -> gateic).
            if len(parts) >= 2 and parts[0] in ('U', 'w'):
                for e in sym2mods.get(parts[1], ()):
                    if e != m and e in deps:
                        deps[m].add(e)
    return deps

def topo_order(nodes, deps, priority=None):
    order, state, cycles = [], {}, []
    def visit(m):
        st = state.get(m, 0)
        if st == 2:
            return
        if st == 1:
            cycles.append(m)
            return
        state[m] = 1
        for d in sorted(deps.get(m, ())):
            if d in nodes:
                visit(d)
        state[m] = 2
        order.append(m)
    key = (lambda m: (priority.get(m, 10**9), m)) if priority else (lambda m: m)
    for m in sorted(nodes, key=key):
        visit(m)
    return order, cycles

def max_chain_depth(nodes, deps):
    memo, best = {}, (0, [])
    def depth(m, stack):
        if m in memo:
            return memo[m]
        if m in stack:
            return 0
        stack.add(m)
        d = 0
        for dep in deps.get(m, ()):
            if dep in nodes:
                d = max(d, depth(dep, stack) + 1)
        stack.discard(m)
        memo[m] = d
        return d
    for m in nodes:
        d = depth(m, set())
        if d > best[0]:
            # reconstruct one longest chain
            chain, cur = [m], m
            while True:
                nxt = None
                for dep in sorted(deps.get(cur, ())):
                    if dep in nodes and memo.get(dep, 0) == depth(cur, set()) - 1:
                        nxt = dep; break
                if nxt is None: break
                chain.append(nxt); cur = nxt
            best = (d, chain)
    return best

def count_inversions(order, deps):
    pos = {m: i for i, m in enumerate(order)}
    inv = []
    for m in order:
        for d in deps.get(m, ()):
            if d in pos and pos[d] > pos[m]:
                inv.append((m, d))
    return inv

def closure(seed, deps, universe):
    got = set(m for m in seed if m in universe)
    changed = True
    while changed:
        changed = False
        for m in list(got):
            for d in deps.get(m, ()):
                if d in universe and d not in got:
                    got.add(d); changed = True
    return got

def map_stock(stock, ourset, tag):
    mapped, unmapped = [], []
    for n in stock:
        if n in ourset:
            mapped.append(n)
        elif n in REPLACE:
            mapped.extend(x for x in REPLACE[n] if x in ourset)
        else:
            unmapped.append(n)
    return list(dict.fromkeys(mapped)), unmapped

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', default='split', choices=['split', 'all-vb'])
    ap.add_argument('--outdir', default=VENDOR + '/configs')
    args = ap.parse_args()
    ours = read_list(MODDIR + '/modules.list')
    ourset = set(ours)
    exports, sym2mods, unmatched = parse_symvers(SYMVERS, ourset)
    deps = build_deps(ours, sym2mods)
    for consumer, providers in PROBE_ORDER_DEPS.items():
        if consumer in deps:
            deps[consumer].update(p for p in providers if p in deps)
    dep_mods = [m for m in ours if deps[m]]
    edges = sum(len(deps[m]) for m in ours)
    depth, chain = max_chain_depth(set(ours), deps)
    stock_vb, stock_vd = read_list(STOCK_VB), read_list(STOCK_VD)
    mapped_vb, unmapped_vb = map_stock(stock_vb, ourset, 'vb')
    mapped_vd, unmapped_vd = map_stock(stock_vd, ourset, 'vd')
    # Tie-break independent modules by the stock load order instead of
    # alphabetically: stock order encodes probe-order relationships that the
    # symbol graph cannot see (e.g. tcpc before pd_adapter).
    vb_priority = {m: i for i, m in enumerate(mapped_vb)}
    vd_priority = {m: i for i, m in enumerate(mapped_vd)}
    paths = module_paths()
    non_junk = {m for m in ourset if not JUNK_PATH_RE.match(paths.get(m, ''))}
    board_seed = (non_junk
                  | {e for e in VB_ESSENTIALS if e in ourset}
                  | {e for e in VD_ESSENTIALS if e in ourset}
                  | set(mapped_vb) | set(mapped_vd))
    keep = closure(board_seed, deps, ourset)
    vb_initial = list(dict.fromkeys(mapped_vb + [e for e in VB_ESSENTIALS if e in ourset]))
    if args.mode == 'all-vb':
        vb_set = set(keep)
    else:
        vb_set = closure(vb_initial, deps, ourset)
    keep |= vb_set
    junk_removed = sorted(ourset - keep)
    vd_set = keep - vb_set
    vb_order, vb_cycles = topo_order(vb_set, deps, vb_priority)
    vd_order, vd_cycles = topo_order(vd_set, deps, vd_priority)
    vb_load = list(vb_order)
    vd_initial = [m for m in mapped_vd if m in vd_set]
    vd_initial += [m for m in VD_ESSENTIALS if m in vd_set and m not in vd_initial]
    vd_load_set = closure(vd_initial, deps, vd_set)
    vd_load = [m for m in vd_order if m in vd_load_set]
    vd_unloaded = [m for m in vd_order if m not in set(vd_load)]
    inv_vb = count_inversions(vb_order, deps)
    inv_vd = count_inversions(vd_order, deps)
    vb_to_vd = [(m, d) for m in vb_order for d in deps[m] if d in vd_set]
    vd_to_vb = [(m, d) for m in vd_order for d in deps[m] if d in vb_set]
    # sanity: dependencies of vd_load modules must be in vb or earlier in vd_load
    vd_load_missing = []
    vd_load_pos = {m: i for i, m in enumerate(vd_load)}
    for m in vd_load:
        for d in deps[m]:
            if d in vd_set and d not in vd_load_pos:
                vd_load_missing.append((m, d))
            elif d in vd_load_pos and vd_load_pos[d] > vd_load_pos[m]:
                vd_load_missing.append((m, d))
    os.makedirs(args.outdir, exist_ok=True)
    def w(name, lst):
        open(os.path.join(args.outdir, name), 'w').write('\n'.join(lst) + ('\n' if lst else ''))
    def wout(name, lst):
        os.makedirs(VENDOR + '/out', exist_ok=True)
        open(os.path.join(VENDOR, 'out', name), 'w').write('\n'.join(lst) + ('\n' if lst else ''))
    w('vendor_boot_modules.order', vb_order)
    w('vendor_boot_modules.load', vb_load)
    w('vendor_dlkm_modules.order', vd_order)
    w('vendor_dlkm_modules.load', vd_load)
    wout('shipped_modules.list', vb_order + vd_order)
    wout('junk_removed.list', junk_removed)
    stats = {
        'modules_total': len(ours), 'exporting_modules_matched': len(exports),
        'symvers_unmatched_exporters': len(unmatched),
        'modules_with_deps': len(dep_mods), 'dep_edges': edges,
        'max_dep_chain_depth': depth, 'max_dep_chain': chain,
        'vb_initial': len(vb_initial), 'vb_closure_added': len(vb_set) - len(set(vb_initial)),
        'vb_closure_added_list': sorted(vb_set - set(vb_initial)),
        'vb_total': len(vb_order), 'vd_total': len(vd_order),
        'shipped_total': len(keep), 'junk_removed': junk_removed,
        'junk_removed_count': len(junk_removed),
        'junk_removed_raw_mb': round(sum(os.path.getsize(os.path.join(MODDIR, m)) for m in junk_removed) / 1048576.0, 2),
        'vd_unloaded': vd_unloaded,
        'overlap': len(vb_set & vd_set), 'union': len(vb_set | vd_set),
        'vb_topo_inversions': len(inv_vb), 'vd_topo_inversions': len(inv_vd),
        'vb_cycles': vb_cycles, 'vd_cycles': vd_cycles,
        'vb_depends_on_vd': len(vb_to_vd), 'vd_depends_on_vb': len(vd_to_vb),
        'vd_load_total': len(vd_load), 'vd_load_missing_deps': vd_load_missing,
        'stock_vb_mapped': len(mapped_vb), 'stock_vb_unmapped': unmapped_vb,
        'stock_vd_mapped': len(mapped_vd), 'stock_vd_unmapped': unmapped_vd,
    }
    json.dump(stats, open(VENDOR + '/out/module_split.json', 'w'), indent=1)
    print('=== dependency graph (normalized Module.symvers exporters) ===')
    print('modules total:', len(ours), ' matched exporting modules:', len(exports),
          ' unmatched symvers exporters:', len(unmatched))
    print('modules with deps:', len(dep_mods), ' dep edges:', edges)
    print('max dependency chain depth:', depth)
    print('  chain:', ' -> '.join(chain))
    print('=== vendor_boot / vendor_dlkm split ===')
    print('vendor_boot initial:', len(vb_initial), ' closure added:', len(vb_set) - len(set(vb_initial)),
          ' final:', len(vb_order))
    print('closure added:', sorted(vb_set - set(vb_initial))[:30], '...' if len(vb_set - set(vb_initial)) > 30 else '')
    print('vendor_dlkm total:', len(vd_order), ' boot-load subset:', len(vd_load))
    print('shipped total:', len(keep), '/', len(ours), ' junk removed:', len(junk_removed),
          ' (%.2f MB raw)' % (sum(os.path.getsize(os.path.join(MODDIR, m)) for m in junk_removed) / 1048576.0))
    print('junk removed:', junk_removed)
    print('overlap:', len(vb_set & vd_set), ' union:', len(vb_set | vd_set), '/ shipped', len(keep))
    print('topo inversions: vb=%d vd=%d' % (len(inv_vb), len(inv_vd)))
    print('probe-order soft deps:', {k: sorted(v & set(ours)) for k, v in PROBE_ORDER_DEPS.items() if k in deps})
    if inv_vb:
        print('vb topo inversions detail:', inv_vb[:20])
    if inv_vd:
        print('vd topo inversions detail:', inv_vd[:20])
    print('vb cycles:', vb_cycles, ' vd cycles:', vd_cycles)
    print('vb modules depending on vd (must be 0):', len(vb_to_vd), vb_to_vd[:10])
    print('vd modules depending on vb (loaded from ramdisk):', len(vd_to_vb))
    print('vd boot-load missing/out-of-order deps:', len(vd_load_missing), vd_load_missing[:10])
    print('vd modules not in modules.load (must have userspace insmod/rc or be optional debug):')
    for m in vd_unloaded:
        print('  ', m, paths.get(m, '?'))
    print('=== stock mapping ===')
    print('stock vendor_boot: mapped', len(mapped_vb), 'unmapped', len(unmapped_vb))
    print('  unmapped:', unmapped_vb)
    print('stock vendor_dlkm: mapped', len(mapped_vd), 'unmapped', len(unmapped_vd))
    print('  unmapped:', unmapped_vd)
    print('wrote', args.outdir + '/vendor_boot_modules.{order,load}', args.outdir + '/vendor_dlkm_modules.{order,load}')
    if depth == 0 or len(dep_mods) == 0:
        print('ERROR: dependency graph is empty', file=sys.stderr)
        return 1
    if (inv_vb or inv_vd or vb_to_vd or vd_load_missing or vb_cycles or vd_cycles
            or (vb_set & vd_set) or (vb_set | vd_set) != keep):
        print('ERROR: split invariants violated', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
