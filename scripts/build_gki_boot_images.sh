#!/usr/bin/env bash
# Build GKI boot images: clean boot-gki.img and KernelSU-patched boot-gki-ksu.img.
set -euo pipefail
ROOT=/home/setsuneko/MiMo/7.3-gki2
REPO="$ROOT/android_kernel_xiaomi_mt6983-android18-7.3"
VENDOR="$ROOT/vendor_modules_build"
OUT="$VENDOR/out"
GKI_OUT="$ROOT/daumier-5.10start/out/build-gki"
IMG="$GKI_OUT/arch/arm64/boot/Image.gz"
STOCK_BOOT="$REPO/stock_img/boot.img"
KSIDIR="$ROOT/ksu-host"
KSU_KO="$REPO/ksu-7.3/out/android18-7.3_kernelsu.ko"
mkdir -p "$OUT"
[[ -f "$IMG" ]] || { echo "missing $IMG"; exit 1; }
[[ -f "$STOCK_BOOT" ]] || { echo "missing $STOCK_BOOT"; exit 1; }
echo "==> Pack clean GKI boot.img"
python3 - <<PY
import sys
sys.path.insert(0, "$REPO/scripts")
import repack_os2_images as r
r.repack_boot_v4("$STOCK_BOOT", "$IMG", "$OUT/boot-gki.img")
PY
python3 "$VENDOR/scripts/verify_boot_image.py" --boot "$OUT/boot-gki.img" --kernel "$IMG" | tee "$OUT/boot-gki.verify.log"
echo "==> Build KernelSU LKM against build-gki"
export PATH="$ROOT/prebuilt-toolchains/prebuilts/clang/host/linux-x86/clang-r547379/bin:$PATH"
export HOSTCFLAGS="-I$ROOT/daumier-5.10start/out/host-inc"
export HOSTLDFLAGS="-L$ROOT/daumier-5.10start/out/host-lib"
OUT_DIR="$GKI_OUT" bash "$REPO/ksu-7.3/build_ksu.sh" 2>&1 | tee "$OUT/ksu_build.log" | tail -20
[[ -f "$KSU_KO" ]] || { echo "missing $KSU_KO"; exit 1; }
echo "==> Patch boot-gki.img with ksud"
rm -rf "$KSIDIR/out-gki"; mkdir -p "$KSIDIR/out-gki"
"$KSIDIR/ksud" boot-patch -b "$OUT/boot-gki.img" -m "$KSU_KO" -o "$KSIDIR/out-gki" 2>&1 | tee "$OUT/ksu_patch.log" | tail -12
PATCHED="$(ls -1 "$KSIDIR/out-gki"/kernelsu_patched_*.img 2>/dev/null | head -1)"
[[ -n "$PATCHED" ]] || { echo "ksud did not produce patched boot"; exit 1; }
cp "$PATCHED" "$OUT/boot-gki-ksu.img"
echo "==> Verify KSU boot image"
python3 "$VENDOR/scripts/verify_boot_image.py" --boot "$OUT/boot-gki-ksu.img" --kernel "$IMG" | tee "$OUT/boot-gki-ksu.verify.log"
echo "==> KSU LKM info"
modinfo "$KSU_KO" | grep -E '^(filename|vermagic|version|description|license):' | tee "$OUT/ksu_modinfo.log"
echo "==> Done"
ls -lh "$OUT/boot-gki.img" "$OUT/boot-gki-ksu.img" "$KSU_KO"
sha256sum "$OUT/boot-gki.img" "$OUT/boot-gki-ksu.img" "$KSU_KO"
