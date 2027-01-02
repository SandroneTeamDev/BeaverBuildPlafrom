#!/usr/bin/env bash
# Build daumier vendor modules against the GKI release (module-only product).
# Outputs: out/build-vendor (build tree) and out/gki-modules/*.ko (stripped staging).
set -euo pipefail
ROOT=/home/setsuneko/MiMo/7.3-gki2
VENDOR="$ROOT/vendor_modules_build"
GKI_SRC="$ROOT/android_kernel_xiaomi_mt6983-android18-7.3"
BUILD_SRC="$VENDOR/out/build-src"
REPO="$BUILD_SRC"
GKI_OUT="$ROOT/daumier-5.10start/out/build-gki"
OUT="$VENDOR/out/build-vendor"
STAGE="$VENDOR/out/gki-modules"
LOG="$VENDOR/out/logs/build-gki-vendor.log"
FRAG="$VENDOR/configs/daumier_modules.config"
OVERLAY="$VENDOR/configs/gki_android_base.config"
OVERRIDES="$VENDOR/configs/gki_vendor_overrides.config"
export PATH="$ROOT/prebuilt-toolchains/prebuilts/clang/host/linux-x86/clang-r547379/bin:$PATH"
HOSTINC="$ROOT/daumier-5.10start/out/host-inc"
HOSTLIB="$ROOT/daumier-5.10start/out/host-lib"
mkdir -p "$OUT" "$STAGE" "$(dirname "$LOG")" "$HOSTINC" "$HOSTLIB"
ln -sf /usr/lib/x86_64-linux-gnu/libdw.so.1 "$HOSTLIB/libdw.so"
KBT_INC="$ROOT/prebuilt-toolchains/prebuilts/kernel-build-tools/linux_musl-x86/include"
ln -sf "$KBT_INC/dwarf.h" "$HOSTINC/dwarf.h"
ln -sfn "$KBT_INC/elfutils" "$HOSTINC/elfutils"
export ARCH=arm64
MAKE_ARGS=(-C "$REPO" O="$OUT" ARCH=arm64 LLVM=1 LLVM_IAS=1 CC="ccache clang" HOSTCFLAGS="-I$HOSTINC" HOSTLDFLAGS="-L$HOSTLIB")

if [ ! -d "$BUILD_SRC" ]; then
    echo "==> assembling $BUILD_SRC from GKI source + vendor source overlay"
    mkdir -p "$VENDOR/out"
    cp -a --reflink=auto "$GKI_SRC" "$BUILD_SRC"
    rm -rf "$BUILD_SRC/.git" "$BUILD_SRC/ksu-7.3"
    cp -a --reflink=auto "$VENDOR/source/." "$BUILD_SRC/"
fi

[[ -f "$GKI_OUT/vmlinux" ]] || { echo "missing $GKI_OUT/vmlinux (build GKI boot first)" >&2; exit 1; }
REL=$(strings "$GKI_OUT/vmlinux" | sed -n 's/^Linux version \([^ ]*\).*/\1/p' | head -1)
BASE=$(awk '/^VERSION =/{v=$3} /^PATCHLEVEL =/{p=$3} /^SUBLEVEL =/{s=$3} END{print v"."p"."s}' "$REPO/Makefile")
SUFFIX=${REL#"$BASE"}
echo "GKI release=$REL base=$BASE suffix=$SUFFIX" | tee -a "$LOG"

python3 "$VENDOR/scripts/generate_gki_vendor_config.py" --repo "$REPO" --out "$FRAG" \
    --gki-config "$GKI_OUT/.config" --overrides "$OVERRIDES" \
    --localversion="$SUFFIX" 2>&1 | tee -a "$LOG"
rm -f "$OUT/.config" "$OUT/.config.frags"
bash "$REPO/scripts/kconfig/merge_config.sh" -m -O "$OUT" "$REPO/arch/arm64/configs/gki_defconfig" "$OVERLAY" "$FRAG" >> "$LOG" 2>&1
make "${MAKE_ARGS[@]}" olddefconfig >> "$LOG" 2>&1
grep -E '^(CONFIG_LOCALVERSION|CONFIG_LOCALVERSION_AUTO|CONFIG_DRM_MEDIATEK|CONFIG_MTK_BTIF|CONFIG_MTK_COMBO_BT|CONFIG_MTK_GPU_SUPPORT)=' "$OUT/.config" | tee -a "$LOG"

echo "START modules $(date '+%T')" | tee -a "$LOG"
# Drop stale module link artifacts from previous configs.  A config change can
# turn a former =m driver into =y (built-in); Kbuild would otherwise leave the
# old .ko/.mod.o behind and the staging step would ship a module whose
# __versions CRCs were generated against the old Module.symvers.
find "$OUT" \( -name '*.ko' -o -name '*.mod' -o -name '*.mod.o' -o -name '*.mod.c' \) -delete
make "${MAKE_ARGS[@]}" -j"$(nproc)" modules >> "$LOG" 2>&1
RC=$?
echo "MODULES_RC=$RC $(date '+%T')" | tee -a "$LOG"
[[ $RC -eq 0 ]] || { tail -30 "$LOG"; exit $RC; }

rm -rf "$STAGE"; mkdir -p "$STAGE"
python3 - <<'PY'
import os, shutil, hashlib, glob
root='/home/setsuneko/MiMo/7.3-gki2/vendor_modules_build/out/build-vendor'
stage='/home/setsuneko/MiMo/7.3-gki2/vendor_modules_build/out/gki-modules'
seen={}
for dp,dn,fn in os.walk(root):
    for f in fn:
        if f.endswith('.ko'):
            src=os.path.join(dp,f)
            if f in seen: print('DUP', f, seen[f], src)
            else: seen[f]=src
for f,src in sorted(seen.items()):
    shutil.copy2(src, os.path.join(stage,f))
print('collected', len(seen), 'modules')
PY
for k in "$STAGE"/*.ko; do llvm-strip -d "$k" -o "$k.stripped" 2>/dev/null && mv "$k.stripped" "$k" || true; done
ls -1 "$STAGE"/*.ko | sed 's#.*/##' > "$STAGE/modules.list"
echo "=== staging summary ==="
echo "count=$(wc -l < "$STAGE/modules.list") total_size=$(du -sh "$STAGE" | cut -f1)"
echo "sample vermagic: $(modinfo -F vermagic "$STAGE"/$(head -1 "$STAGE/modules.list") 2>/dev/null || true)"
echo DONE \(date '+%T'\)
