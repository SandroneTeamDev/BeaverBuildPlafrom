#!/usr/bin/env python3
# Classify the board-only bool =y options in daumier_modules.config that are not
# enabled in build-gki/.config, and list the real vendor-only built-in objects.
# Also guard the Mali base tristate providers and scan remaining =y options for
# obj-$(CONFIG_X) object references outside the known allow-list.
import collections, json, os, re, subprocess, sys
ROOT = '/home/setsuneko/MiMo/7.3-gki2'
VENDOR = ROOT + '/vendor_modules_build'
MODDIR = VENDOR + '/out/gki-modules'

CATS = {
    'real-vmlinux-obj': ['CONFIG_ARCH_MEDIATEK'],
    'dts-only': ['CONFIG_TARGET_PRODUCT_DAUMIER'],
    'overridden-off': ['CONFIG_WLAN_DRV_BUILD_IN'],
    'module-enabler': ['CONFIG_MALI_BASE_MODULES'],
    'feature-macro-only': [
        'CONFIG_SECTION_MISMATCH_WARN_ONLY', 'CONFIG_MTK_TINYSYS_SCP_LOGGER_SUPPORT',
        'CONFIG_MI_DISP_SILKY_BRIGHTNESS_CRC', 'CONFIG_MI_DISP_CABC_REG_OFF',
        'CONFIG_MI_DISP_DOZE_SUSPEND', 'CONFIG_MTK_ROUND_CORNER_SUPPORT',
        'CONFIG_LEDS_MT_BRIGHTNESS_HW_CHANGED', 'CONFIG_MICROTRUST_TZ_LOG',
        'CONFIG_HAVE_MTK_ENABLE_GENIEZONE', 'CONFIG_MI_THERMAL_MULTI_CHARGE',
        'CONFIG_MI_THERMAL_ATC_ENABLE', 'CONFIG_HAVE_MTK_GZ_LOG',
        'CONFIG_MTK_DHCPV6C_WIFI',
    ],
    'module-internal-selector': [
        'CONFIG_COMMON_CLK_MTK_FREQ_HOPPING_MCUPM', 'CONFIG_COMMON_CLK_MTK_FREQ_HOPPING_GPUEB',
        'CONFIG_HAVE_MTK_MC', 'CONFIG_INTERCONNECT_MTK', 'CONFIG_MTK_TINYSYS_SSPM_V3',
        'CONFIG_MTK_CLKBUF_V1', 'CONFIG_MTK_SRCLKEN_RC_V1', 'CONFIG_MTK_POWER_THROTTLING_COMMON',
        'CONFIG_MTK_SDA', 'CONFIG_DRM_MEDIATEK_V2', 'CONFIG_MI_DISP', 'CONFIG_MI_DISP_DEBUGFS',
        'CONFIG_MI_DISP_SYSFS', 'CONFIG_MI_DISP_PROCFS', 'CONFIG_MI_DISP_BRIGTHNESS_CLONE_COOLER',
        'CONFIG_MI_DISP_NOTIFIER', 'CONFIG_MI_DISP_LOG', 'CONFIG_MI_DISP_ESD_CHECK',
        'CONFIG_MI_DISP_INPUT_HANDLER', 'CONFIG_MI_DISP_BOOST', 'CONFIG_MI_DISP_FOD_SYNC',
        'CONFIG_MI_DISP_LHBM', 'CONFIG_MTK_GPUFREQ_V2', 'CONFIG_MTK_GPU_COMMON_DVFS_SUPPORT',
        'CONFIG_MTK_GPU_SWPM_SUPPORT', 'CONFIG_MTK_TEE_GP_SUPPORT', 'CONFIG_USB_MTU3_DUAL_ROLE',
        'CONFIG_MTK_CCCI_DEVICES', 'CONFIG_MTK_ECCCI_C2K', 'CONFIG_MTK_COMBO_CHIP_CONSYS_6983',
        'CONFIG_MTK_WIFI_MCC_SUPPORT', 'CONFIG_MTK_CONNSYS_DEDICATED_LOG_PATH',
    ],
}
NOTES = {
    'CONFIG_ARCH_MEDIATEK': 'platform bool; gates legacy irq-mtk-sysirq.o + irq-mtk-cirq.o (obj-y) and DTS targets',
    'CONFIG_TARGET_PRODUCT_DAUMIER': 'only dtb-$(CONFIG_TARGET_PRODUCT_DAUMIER) += daumier.dtbo; no vmlinux code',
    'CONFIG_WLAN_DRV_BUILD_IN': 'overridden to n in gki_vendor_overrides.config so WLAN builds as modules',
    'CONFIG_MALI_BASE_MODULES': 'menuconfig bool; enables tristate MALI_MEMORY_GROUP_MANAGER / MALI_PROTECTED_MEMORY_ALLOCATOR (=m modules)',
    'CONFIG_MTK_GPUFREQ_V2': 'selects gpufreq/v2 -> mtk_gpufreq_mt6983.ko + mtk_gpufreq_wrapper.ko',
    'CONFIG_MTK_TEE_GP_SUPPORT': 'mediatek_v2 obj-y branch requires TRUSTONIC_TEE_SUPPORT=y; it is m, branch inactive',
    'CONFIG_MTK_POWER_THROTTLING_COMMON': 'directory enable; PMIC_LBAT_SERVICE=m, other sub-options off',
    'CONFIG_MTK_SDA': 'directory enable; MTK_DBGTOP=m, other sub-options off',
    'CONFIG_INTERCONNECT_MTK': 'directory enable; mtk-emi/mmqos modules (m)',
    'CONFIG_HAVE_MTK_MC': 'directory enable; emi*/mtk_dramc modules (m)',
    'CONFIG_MTK_TINYSYS_SSPM_V3': 'version selector; sspm_v3.ko module',
    'CONFIG_MTK_CCCI_DEVICES': 'directory enable; ccci_util_lib.ko module',
    'CONFIG_MTK_COMBO_CHIP_CONSYS_6983': 'version selector; wlan gen4m module',
}

# These two Mali base drivers are tristate now: board =y is converted to =m by
# generate_gki_vendor_config.py and they must appear as .ko modules.
TRISTATE_PROVIDERS = {
    'CONFIG_MALI_MEMORY_GROUP_MANAGER': 'mali_mgm.ko',
    'CONFIG_MALI_PROTECTED_MEMORY_ALLOCATOR': 'mali_prot_alloc.ko',
}

# Remaining =y options that legitimately gate obj-$(CONFIG_X) trees/objects;
# their actual drivers are built as modules elsewhere or are legacy unused.
KNOWN_BOOL_OBJ_REFS = {
    'CONFIG_ARCH_MEDIATEK': 'legacy irq-mtk-sysirq.o/irq-mtk-cirq.o (unused on daumier)',
    'CONFIG_HAVE_MTK_MC': 'directory enable -> emi*/mtk-dramc modules',
    'CONFIG_INTERCONNECT_MTK': 'directory enable -> mtk-emi/mmqos modules',
    'CONFIG_MTK_TINYSYS_SSPM_V3': 'version selector -> sspm_v3.ko',
    'CONFIG_MTK_POWER_THROTTLING_COMMON': 'directory enable -> pmic_lbat_service.ko',
    'CONFIG_MTK_SDA': 'directory enable -> dbgtop modules',
    'CONFIG_MTK_CCCI_DEVICES': 'directory enable -> ccci_util modules',
    'CONFIG_MTK_COMBO_CHIP_CONSYS_6983': 'version selector -> wlan gen4m module',
}

def read_list(p):
    return [l.strip() for l in open(p) if l.strip() and not l.startswith('#')]

def main():
    def cfg(p):
        d = {}
        for l in open(p, errors='ignore'):
            m = re.match(r'^(CONFIG_[A-Za-z0-9_]+)=(.+)$', l.strip())
            if m: d[m.group(1)] = m.group(2)
            m = re.match(r'^# (CONFIG_[A-Za-z0-9_]+) is not set$', l.strip())
            if m: d[m.group(1)] = 'n'
        return d
    gki = cfg(ROOT + '/daumier-5.10start/out/build-gki/.config')
    final = cfg(VENDOR + '/out/build-vendor/.config')
    frag = [re.match(r'^(CONFIG_[A-Za-z0-9_]+)=y$', l.strip()).group(1)
            for l in open(VENDOR + '/configs/daumier_modules.config')
            if re.match(r'^(CONFIG_[A-Za-z0-9_]+)=y$', l.strip())]
    notg = [s for s in frag if gki.get(s) not in ('y', 'm')]
    print('=== Item 3c: bool =y options in daumier_modules.config not enabled in GKI ===')
    print('total bool =y in fragment:', len(notg))
    print('final build-vendor values: =y', sum(1 for s in notg if final.get(s) == 'y'),
          ' =n', sum(1 for s in notg if final.get(s) == 'n'))
    print('GKI state: absent', sum(1 for s in notg if s not in gki),
          ' explicitly n', sum(1 for s in notg if gki.get(s) == 'n'))
    print()
    seen = set()
    for cat, syms in CATS.items():
        print('--- %s (%d) ---' % (cat, len(syms)))
        for s in syms:
            seen.add(s)
            note = NOTES.get(s, '')
            print('  %-46s gki=%-8s final=%-3s %s' % (s, gki.get(s, 'ABSENT'), final.get(s, '?'), note))
        print()
    missing = [s for s in notg if s not in seen]
    extra = [s for s in seen if s not in notg]
    print('unclassified:', missing, ' bogus:', extra)
    print()
    errors = []
    if missing or extra:
        errors.append('bool audit classification mismatch: missing=%s bogus=%s' % (missing, extra))

    print('=== Mali base tristate providers (previously misclassified as inert) ===')
    for s, ko in TRISTATE_PROVIDERS.items():
        present = os.path.exists(os.path.join(MODDIR, ko))
        listed = ko in read_list(MODDIR + '/modules.list')
        ok = final.get(s) == 'm' and present and listed
        print('  %-46s final=%-3s ko=%-22s present=%s listed=%s' % (s, final.get(s, '?'), ko, present, listed))
        if not ok:
            errors.append('%s: expected final=m and %s present/listed' % (s, ko))
    vd_load = read_list(VENDOR + '/configs/vendor_dlkm_modules.load')
    if all(m in vd_load for m in ('mali_prot_alloc.ko', 'mali_mgm.ko', 'mali_kbase_mt6983.ko')):
        gp = {m: vd_load.index(m) for m in ('mali_prot_alloc.ko', 'mali_mgm.ko', 'mali_kbase_mt6983.ko')}
        order_ok = gp['mali_prot_alloc.ko'] < gp['mali_kbase_mt6983.ko'] and gp['mali_mgm.ko'] < gp['mali_kbase_mt6983.ko']
        stock_ok = gp['mali_prot_alloc.ko'] < gp['mali_mgm.ko']
        print('  vendor_dlkm modules.load order: %s (positions %s) base_before_kbase=%s stock_order=%s'
              % (' -> '.join(sorted(gp, key=gp.get)), [gp[m] + 1 for m in sorted(gp, key=gp.get)], order_ok, stock_ok))
        if not order_ok: errors.append('Mali base modules are not before mali_kbase_mt6983.ko in vendor_dlkm modules.load')
        if not stock_ok: errors.append('Mali order is not stock order (mali_prot_alloc -> mali_mgm)')
    else:
        print('  ERROR: mali_prot_alloc/mali_mgm/mali_kbase_mt6983 missing from vendor_dlkm modules.load')
        errors.append('Mali base/kbase modules missing from vendor_dlkm modules.load')
    print()

    print('=== Makefile obj-$(CONFIG_X) scan for remaining =y options ===')
    obj_refs = {}
    src = VENDOR + '/out/build-src'
    for dp, dn, fn in os.walk(src):
        if '/.git' in dp or '/tools' in dp or '/Documentation' in dp: continue
        for f in fn:
            if f not in ('Makefile', 'Kbuild'): continue
            p = os.path.join(dp, f)
            try: txt = open(p, errors='ignore').read()
            except OSError: continue
            for i, l in enumerate(txt.splitlines(), 1):
                if not re.match(r'^\s*obj-', l): continue
                for opt in re.findall(r'CONFIG_[A-Za-z0-9_]+', l):
                    if opt in notg:
                        obj_refs.setdefault(opt, []).append('%s:%d:%s' % (os.path.relpath(p, src), i, l.strip()[:120]))
    unexpected = []
    for opt in sorted(obj_refs):
        note = KNOWN_BOOL_OBJ_REFS.get(opt)
        if note:
            print('  OK   %-42s %s' % (opt, note))
        else:
            unexpected.append(opt)
            print('  FAIL %-42s %s' % (opt, obj_refs[opt][:3]))
    if unexpected:
        errors.append('unexpected bool obj- refs (would be built-in/lost?): %s' % unexpected)
    print()

    print('=== Real vendor-only built-in objects (empirical built-in.a diff) ===')
    print('(from scripts/audit_vendor_builtins.py)')
    for obj, cfg_sym in [
        ('drivers/irqchip/irq-mtk-sysirq.o', 'CONFIG_ARCH_MEDIATEK (bool)'),
        ('drivers/irqchip/irq-mtk-cirq.o', 'CONFIG_ARCH_MEDIATEK (bool)'),
        ('drivers/irqchip/irq-mst-intc.o', 'CONFIG_MST_IRQ (bool, default ARCH_MEDIATEK)'),
        ('drivers/clocksource/timer-mediatek-cpux.o', 'CONFIG_MTK_CPUX_TIMER (bool, default ARCH_MEDIATEK)'),
        ('drivers/char/hw_random/mtk-rng.o', 'CONFIG_HW_RANDOM_MTK (tristate, default HW_RANDOM if ARCH_MEDIATEK)'),
    ]:
        print('  %-50s <- %s' % (obj, cfg_sym))
    print()
    print('Notes:')
    print('  * MTK_CPUX_TIMER / MST_IRQ / HW_RANDOM_MTK are not in daumier_modules.config: they are')
    print('    Kconfig defaults pulled in by ARCH_MEDIATEK, hence outside the board =y list.')
    print('  * All 5 objects are legacy/unused on daumier: MT6983 DTB has no compatible nodes for')
    print('    mt6577-sysirq / mtk-cirq / mst-intc / mtk-cpux-timer; no module imports their symbols')
    print('    (verify_gki_abi.py: missing symbols = 0). They only land in the discarded vendor vmlinux.')
    print('  * Optional follow-up (needs one rebuild): # CONFIG_MTK_CPUX_TIMER is not set,')
    print('    # CONFIG_MST_IRQ is not set, CONFIG_HW_RANDOM_MTK=m (becomes mtk-rng.ko).')
    print('    ARCH_MEDIATEK must remain y; its two legacy irqchip objects are harmless and unused.')
    if errors:
        print('RESULT: FAIL')
        for e in errors: print('  FAIL:', e)
        return 1
    print('RESULT: PASS')
    return 0

if __name__ == '__main__':
    sys.exit(main())
