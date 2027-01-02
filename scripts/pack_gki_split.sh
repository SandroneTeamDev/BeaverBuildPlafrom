#!/usr/bin/env bash
# One-shot GKI-split pack + acceptance pipeline.
# Requires: out/gki-modules/*.ko (build_gki_vendor_modules.sh), build-gki artifacts.
set -euo pipefail
VENDOR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$VENDOR"
mkdir -p out
echo "==> [1/6] split modules"
python3 scripts/split_vendor_modules.py | tee out/split.log
echo "==> [2/6] GKI ABI health check"
python3 scripts/verify_gki_abi.py --modules-list out/shipped_modules.list | tee out/abi_check.log
echo "==> [3/6] pack vendor_boot (strict order + r80 DTB + depmod metadata)"
python3 scripts/pack_gki_vendor_boot.py \
  --base-vendor-boot stock/vendor_boot-r80.img \
  --modules-dir out/gki-modules \
  --order configs/vendor_boot_modules.order \
  --load-list configs/vendor_boot_modules.load \
  --exclude-list configs/vendor_dlkm_modules.order \
  --out out/vendor_boot.img | tee out/pack_vb.log
echo "==> [4/6] pack vendor_dlkm (strict order + depmod metadata)"
python3 scripts/pack_gki_vendor_dlkm.py \
  --stock-vendor-dlkm stock/vendor_dlkm.img \
  --modules-dir out/gki-modules \
  --order configs/vendor_dlkm_modules.order \
  --load-list configs/vendor_dlkm_modules.load \
  --exclude-list configs/vendor_boot_modules.order \
  --file-contexts configs/vendor_dlkm_file_contexts \
  --out out/vendor_dlkm.img > out/pack_vd.log 2>&1
tail -4 out/pack_vd.log
echo "==> [5/6] verify packed images"
python3 scripts/verify_images.py | tee out/image_verify.log
echo "==> [6/6] audit bool flags / vendor-only built-ins"
python3 scripts/audit_vendor_builtins.py | tee out/vendor_builtins.log
python3 scripts/audit_bool_flags.py | tee out/bool_audit.log
echo "ALL DONE"
