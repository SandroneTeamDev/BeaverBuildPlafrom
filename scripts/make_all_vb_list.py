#!/usr/bin/env python3
# Generate the 265-module all-vendor_boot list: vb_load (162) + vd_load (103).
# Excluded: 5 on-demand connectivity modules + 6 optional debug modules.
import os, sys
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.dirname(SCRIPT_DIR)
def read(path):
    return [l.strip() for l in open(path) if l.strip() and not l.startswith('#')]
vb = read(os.path.join(VENDOR, 'configs', 'vendor_boot_modules.load'))
vd = read(os.path.join(VENDOR, 'configs', 'vendor_dlkm_modules.load'))
assert len(vb) == 162, len(vb)
assert len(vd) == 103, len(vd)
allm = vb + vd
assert len(allm) == 265 and len(set(allm)) == 265, (len(allm), len(set(allm)))
excluded = ['conninfra.ko', 'connfem.ko', 'bt_drv_6983.ko', 'wmt_chrdev_wifi_connac2.ko',
            'wlan_drv_gen4m_6983.ko', 'emi-fake-eng.ko', 'mt6375-dbg.ko',
            'mtk-extbuck-debug.ko', 'mtk-pmic-oc-debug.ko', 'mtk-spmi-pmic-debug.ko',
            'mtk-ssc-dbg-v2.ko']
assert not (set(allm) & set(excluded)), sorted(set(allm) & set(excluded))
open(os.path.join(VENDOR, 'out', 'vendor_boot_all_modules.load'), 'w').write('\n'.join(allm) + '\n')
open(os.path.join(VENDOR, 'out', 'all_vb_excluded.list'), 'w').write('\n'.join(excluded) + '\n')
print('wrote 265 list (vb=162 vd=103); excluded=%d; overlap=0' % len(excluded))
