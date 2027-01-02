# vendor_modules_build — daumier vendor_boot / vendor_dlkm / GKI boot 构建目录

当前产物（按总监 2027-01-02 决策，all-vb 由 263 更新为 **265** 模块）：
- `out/boot-gki.img`：干净 GKI boot（stock boot v4 模板 + build-gki Image.gz）
- `out/boot-gki-ksu.img`：带 KernelSU LKM 的调试 boot（ksud boot-patch 注入 ramdisk）
- `out/vendor_boot.img`：r80 DTB + 162 个早期/闭包模块 + depmod 元数据
- `out/vendor_dlkm.img`：114 个其余板层模块（启动加载 103，含 Mali 基础驱动）+ depmod 元数据 + 原厂一致 SELinux xattrs，10,027,008 B（≤19,111,936 B）
- `out/vendor_boot-all.img`：**265 个常规开机模块**（vb_load 162 + vd_load 103）的 all-vb 镜像；排除 5 个连网按需 + 6 个 debug；39,002,112 B（≤64M）
- `out/ksu-module/daumier_gki_conn/` + `daumier_gki_conn.zip`：极简 KSU 模块；`service.sh` 异步直载 5 个连网 .ko（**不 bind mount、不动 `/vendor_dlkm/lib/modules`**）
- 排查/审计：`out/crash_triage_20270102.md`、`out/firmware_scan_101.md`、`out/bool_audit.log`、`out/vendor_builtins.log`

GKI 源码树 `../android_kernel_xiaomi_mt6983-android18-7.3` 版本保持 7.3.2（分支 `gki-18-7.3-vendor`，tag `gki-dual-271-pass` / `20593cb73`，已同步 `gki_defconfig` LOCALVERSION 与 21 处板层模块化修复；`kernel/ mm/ fs/ init/` 零改动）。

## 当前状态（2027-01-02 13:40）

- 模块编译：**403** 个（新增 `mali_mgm.ko`、`mali_prot_alloc.ko`），shipped **276**（vendor_boot 162 + vendor_dlkm 114；vd 启动加载 103），junk 127（14.73MB raw）。
- all-vb 265：`mali_prot_alloc` / `mali_mgm` / `mali_kbase_mt6983` 位于 #194/#195/#196；0 依赖缺失、0 逆序、排除 11 个、r80 DTB + `firmware_class.path` 保留。
- ABI：276（shipped）/ 265（all-vb）/ 270（265+5 连网）全部 PASS（missing 0、CRC 0、`__versions` CRC 0、vermagic 0）。
- 镜像：vendor_boot 34,729,984 B、vendor_dlkm 10,027,008 B（xattrs 版）、vendor_boot-all 39,002,112 B 均 PASS。
- bool 审计：剩余 49 个 board `=y`；unclassified/bogus 为空；8 个 obj-ref 均在白名单；legacy vendor-only builtins 仍为 5 个；RESULT PASS。
- **265 已上机成功**：`vendor_boot_a` 刷入 `vendor_boot-all.img`（sha `dde20f98…`），`boot_a` 保持 clean `boot-gki.img`；`sys.boot_completed=1`，`/dev/mali0` 存在，Mali MGM/PMA + CSF 固件加载成功，SurfaceFlinger/zygote/system_server 运行，launcher `com.miui.home/.launcher.Launcher` 已获得焦点；dmesg 无 Oops/panic（当次 clean boot）。
- 截图：`out/daumier_265_boot.png`、`out/daumier_265_desktop.png`。
- **KSU 连网模块已重构并直接部署**：旧 `post-fs-data.sh` + bind mount 已废弃；新版 `service.sh`（`module.prop` v1.1/2）直接装入 `/data/adb/modules/daumier_gki_conn/`，`ksud module list` 显示 `enabled=true`、`update=false`；旧 `modules_update` 已清理。
- **正常重启验收 PASS**：12:49:59 `adb reboot`（未按 Safe Mode）；12:50:51 `boot_completed=1`，不卡一屏进桌面；`service.sh` 自动执行，5 颗连网模块 5/5 `rc=0`，`/proc/modules=271`；Wi-Fi 自动连接 `ZTEaxSetsuNekoの`（192.168.5.5，11ax 5240MHz，网关 ping 通）、蓝牙 `State: ON`；`vendor.connsys.driver.ready=yes`；dmesg 无 Oops/panic，GPU `/dev/mali0` 正常；pstore 新增的是上一轮 Safe Mode boot 的正常关机 console（结尾为 reboot: Restarting system with command 'shell'），无 panic/Oops。
- 验收记录：`out/ksu_reboot_acceptance_20270102.md`、`out/postboot_daumier_gki_conn.log`、`out/ksu_reboot_acceptance.log`、`out/daumier_271_desktop.png`、`out/pstore_after_reboot/`。
- 旧 bind-mount 模块已备份到 `out/ksu-module-old-bindmount-20270102/`；r80 回退镜像仍完好。
- **标准双分区准备与切换完成**：`vendor_dlkm.img` 补齐全 inode SELinux xattrs（127/127、UUID 固定、10,027,008 B、sha `53a4165f…`）；162+114 加载链审计 PASS；`modprobe -D` 兼容性 103/103 + 114/114 PASS；写入/回滚脚本 dry-run PASS；`source/` 21 文件干净 patch 可 `git apply --check`。
- **标准双分区切换成功（13:35）**：首次尝试因 `dmctl replace` 后 `dmctl info access=ro` 在 `blockdev --setrw` 之前检查而 fail-closed（未写入）；修复顺序后重试成功（`dmctl replace` → `blockdev --setrw` → 写入+清零尾部 → mapper/slave 双路回读 sha `53a4165f…` → `blockdev --setro` 恢复 `getro=1` → remount）。随后 fastboot 单刷 `vendor_boot_a=out/vendor_boot.img`（162，sha `d6d3335a…`），保留 `boot-gki-ksu.img`；`boot_completed=1`，271 模块精确集合（162+103+5+1，missing=0/extra=0），`vendor.all.modules.ready=1`、`init.svc.insmod_sh=stopped`、5 conn 由原生 init 加载、`daumier_gki_conn.log` 不存在；`vendor_dlkm` 114 `.ko`/load 103、标签与镜像 sha 正确；Wi-Fi 6（ping 通）/BT ON/LTE（LTE HOME/IMS，mobile_data 用户开关保持 0）/音频/触控/指纹/GPU/充电（接 PC USB，未触发快充档）正常；无 Oops/panic；未使用 fastbootd/recovery/dtbo。详见 `out/dual_switch_acceptance_20270102.md`。

## 本轮：首测崩溃定位 + 模块顺序修复 + Mali 基础模块 + 265

### 1. 首轮崩溃与 pstore 证据

完整记录见 `out/crash_triage_20270102.md`，原始 pstore 在 `out/pstore_7.3_crash/`。
- Oops#1（1.555s）：`nvmem_device_read` ← `mt6338_get_hw_ver` ← `snd_soc_mt6338`；旧 263 顺序中 `snd-soc-mt6338`(#216) 早于 `nvmem-mt6338-efuse`(#243)，`hp_efuse` 得到 ERR_PTR 后被解引用。
- Oops#2/Panic#3（15.070s）：`charge_monitor_func+0x1564` → `step_jeita_charge.c:885` 解引用 `info->pd_adapter->verifed`；旧顺序中 `mtk_pd_adapter`(#125) 早于 `tcpc_mt6375`(#156)，deferred-probe 竞态后 `pd_adapter=NULL`。
- 修复：`split_vendor_modules.py` topo 改为 **stock 顺序优先**，并加入 `PROBE_ORDER_DEPS`：`mtk_pd_adapter`→`tcpc_mt6375`、`snd-soc-mt6338`→`nvmem-mt6338-efuse`（Mali 见下）。
- 第二次启动（263 旧顺序修复版）验证：kernel 稳定运行 1500s+、263 模块、FTS/触摸/充电正常、无新 Oops；但 SurfaceFlinger 因缺 GPU 基础驱动崩溃（见下）。

### 2. GPU/EGL 缺失 → Mali 基础驱动改标准模块（总监方案 ①）

- 第二次启动 dmesg：`mali ... Memory group manager is not ready` / `Memory subsystem initialization failed error = -517` / `Device initialization Deferred`；`/dev/mali0` 不存在；SurfaceFlinger `no suitable EGLConfig found`。
- 根因：`mali-valhall/base/arm` 的 `mali_mgm` 与 `mali_prot_alloc` 在 r80 是 **built-in**；`base/arm/Kconfig` 原先为 bool，`obj-y` 在模块化构建中未产出 `.ko`，且旧 bool 审计误把它们标为 inert。
- 修改：
  - `source/drivers/gpu/mediatek/mali-valhall/base/arm/Kconfig`：`MALI_MEMORY_GROUP_MANAGER`、`MALI_PROTECTED_MEMORY_ALLOCATOR` 由 bool 改 **tristate**；配置生成器自动把 board `=y` 转 `=m`。
  - 两目录 Makefile：`ifeq ($(CONFIG_...), y)` → `ifneq ($(filter y m,$(CONFIG_...)),)`；`base/arm/Kbuild` 的 `obj-$(CONFIG_...)` 正常递归产出 `mali_mgm.ko`、`mali_prot_alloc.ko`。
  - `split_vendor_modules.py`：两者加入 `VD_ESSENTIALS`；`PROBE_ORDER_DEPS` 增加 `mali_kbase_mt6983.ko` → `mali_mgm.ko`、`mali_prot_alloc.ko`；stock 顺序保持 `mali_prot_alloc → mali_mgm → mali_kbase_mt6983`。
- 结果：vendor_dlkm `modules.load` #32/#33/#34；all-vb #194/#195/#196；shipped 276 / all-vb 265。
- 说明：`gpu_plaid` 7.3 无源码、r80 不依赖，未处理；未改 r80 DTB、未并入 kbase。

### 3. bool 审计盲区修复

- `audit_bool_flags.py` 更新：移除 MALI “inert” 误分类；`CONFIG_MALI_BASE_MODULES` 归为 module-enabler；新增 MGM/PMA 必须 `final=m` 且 `.ko` present/listed 校验；校验 `vendor_dlkm` 中 Mali 顺序。
- 新增剩余 =y 的 `obj-$(CONFIG_X)` 扫描 + 白名单（ARCH_MEDIATEK legacy irq、HAVE_MTK_MC、INTERCONNECT_MTK、SSPM_V3、POWER_THROTTLING_COMMON、SDA、CCCI_DEVICES、COMBO_CHIP_CONSYS_6983），发现未分类 obj-ref 即失败。
- 当前审计：49 个 board =y、0 unclassified/bogus、8 个 obj-ref 全部允许、Mali final=m 且 present/listed、vendor_dlkm 顺序正确 → PASS。
- `audit_vendor_builtins.py` 仍显示 vendor-only builtins 5 个（irq-mtk-sysirq/cirq、irq-mst-intc、timer-mediatek-cpux、mtk-rng），均为 legacy/unused，不参与模块集。

### 4. FTS 触摸风险结论修正

- 第二次启动实测：`Direct firmware load for st_fts_L2m.ftb failed with error -2` → `Fw Auto Update Failed!` 后，`fts_probe` 仍继续完成并返回 0，触摸事件正常；无 60s 阻塞。
- 结论：FTS 安全，无需改驱动/嵌固件；详见 `out/firmware_scan_101.md`。

### 5. KSU 连网模块（挂载方案已废弃 → service.sh 直载）

- 背景：`boot-gki-ksu.img` 装旧 bind-mount 模块后重启卡一屏；活体逐个 insmod 5/5 成功且 Wi-Fi/BT 正常，pstore 为空，详见 `out/ksu_hang_analysis_20270102.md`。总监复审决定直接改用最稳的异步 `service.sh` 直载架构，不再做 3 次重启二分。
- 源码：`ksu-module/daumier_gki_conn/{module.prop,service.sh}`；产物：`out/ksu-module/daumier_gki_conn.zip`（2,032,535 B，sha256 `4e6860db2c4ad6943b5b115306a709662998beeab6542fd689286788872d3d7c`）。
- `service.sh`（0755）：全程写 `/data/local/tmp/daumier_gki_conn.log` 且每步 `sync`；不执行任何 `mount -o bind`；等待 `/vendor/firmware` 最多 15s；用 `/proc/modules` 幂等检查后按 `connfem.ko → conninfra.ko → bt_drv_6983.ko → wmt_chrdev_wifi_connac2.ko → wlan_drv_gen4m_6983.ko` 直接 `insmod`，逐颗记录 RC；加载后记录 `getprop vendor.connsys.driver.ready` 与模块数。KSU v3.3.2 中 `service.sh` 在 `on_services` 以 `ScriptWait::NoWait` 异步执行，无 post-fs-data 的 35s 脚本超时约束。
- payload：5 个连网 `.ko`（sha 与 `out/gki-modules` 一致）+ `modules.dep`/`alias`/`softdep` + 5 行 `modules.load`（顺序与 service.sh 一致）；`module.prop` 更新为 v1.1/versionCode 2。
- 校验：`sh -n`/`bash -n` PASS；解包校验：11 entries、`service.sh` 0755、无 `post-fs-data.sh`/`disable`/`update`、无 `mount -o bind`、5 颗 `.ko` sha256 与 `out/gki-modules` 一致；重建 zip sha 可复现。
- 设备部署：已清理旧 `/data/adb/modules_update/daumier_gki_conn/`，新版直接安装到 `/data/adb/modules/daumier_gki_conn/`（root:root，`service.sh` 0755，其余 0644，SELinux `u:object_r:system_file:s0`）；`ksud module list` 为 `enabled=true`、`update=false`；5 颗 `.ko` 与主机 sha256 全部一致；预重启干跑 `service.sh` 返回 0、日志 `RESULT: PASS`（因模块已手工加载，显示 `already loaded`）；正常重启后实际 5/5 `rc=0` 验收已通过。
- 旧模块（bind-mount 版）整包备份在 `out/ksu-module-old-bindmount-20270102/`；部署记录 `out/ksu_service_deploy.log`、`out/ksu_module_state_service.txt`、`out/ksu_service_preboot_run.log`。
- **正常重启验收（12:50:51）PASS**：KSU 自动执行 `service.sh`（日志 `ksu_module=daumier_gki_conn`，5/5 `rc=0`，`modules=271`，`RESULT: PASS`）；Wi-Fi 自动连接、蓝牙 ON、桌面正常、无 Oops/panic；详见 `out/ksu_reboot_acceptance_20270102.md`。
- 前提：需要 KSU（`boot-gki-ksu.img`）且安装该模块；干净 `boot-gki.img` 不会运行它。GPU 基础模块已进 vendor 镜像，不在 KSU payload 中。

### 6. 标准双分区 vendor_boot(162) + vendor_dlkm(114)（准备 + 切换完成，2027-01-02 13:35）

- 准备与切换均已执行完成；详见 `out/dual_switch_acceptance_20270102.md` 与 `out/dual_partition_prep_20270102.md`；全程未使用 fastbootd/recovery/dtbo。
- **SELinux xattrs**：真机原厂 `/vendor_dlkm` 采样 → `configs/vendor_dlkm_file_contexts`（镜像根路径，非 `/vendor_dlkm` 前缀）→ `mkfs.erofs --file-contexts`；`dump.erofs` 127/127 inode 有 xattr；loop 挂载实测根 `vendor_file`、`etc/*` `vendor_configs_file`、`lib/modules/*` `vendor_file`，模式 0755/0644、root:root；UUID 固定 `d6818b49-…`；`fsck.erofs` PASS。
- **加载链审计**：`scripts/audit_dual_partition_chain.py` PASS（`out/dual_partition_audit.log`）：vb→vd 符号 0、vb 硬依赖 0、topo 逆序 0；`tcpc_mt6375`#108 < `mtk_pd_adapter`#110；`mcDrvModule`#61 < `mediatek-drm`#62（硬依赖）；`nvmem-mt6338-efuse`#45 < `snd-soc-mt6338`#59 < `mt6983-mt6338`#61；Mali #32/#33/#34；核心 clk/pinctrl/spmi/scpsys/ufs/display 全在 vb 闭合。原生链：`init.mtkgki.rc` early-init → `init.insmod.sh` 加载 103 → `vendor.all.modules.ready=1`；`init.mt6983.rc` post-fs-data `wait_for_prop` 后再 on boot 加载 conn 5（connfem/conninfra on boot；bt_drv 与 wmt/wlan 由 `vendor.connsys.driver.ready` 触发）。
- **modprobe 兼容**：loop 挂载新镜像后 `-D` 干跑：modules.load 103/103、全部 114 .ko、模拟 init `modprobe -a -D` RC=0；模块数保持 271；2 条 alias/softdep 告警与 stock 相同（toybox 解析器，RC=0）。
- **写入/回滚脚本**：`scripts/vendor_dlkm_a_write.sh`（host，默认 CHECK，`--execute` 才写）、`scripts/vendor_dlkm_a_write_device.sh`（设备侧）、`scripts/vendor_dlkm_a_restore.sh`（stock 一键还原）。关键事实：当前 `dmctl info vendor_dlkm_a` 为 `access=ro`，脚本在 unmount 后用 `dmctl replace` 同 target 切 rw（若 `getro` 仍为 1 补 `blockdev --setrw`）、写入/双路回读校验、再 `blockdev --setro` 恢复只读（`getro==1`）并 remount；lsof/fuser 有占用或 umount 失败即 fail-closed 不写。dry-run PASS（`out/vendor_dlkm_a_write.log`、`out/vendor_dlkm_a_restore.log`）。
- **切换执行（已完成 13:35）**：禁用 KSU 模块 → 写 `vendor_dlkm_a`（首次因 access=ro 检查顺序 fail-closed，修复后重试成功：双路回读 `53a4165f…`、清零尾部、`getro=1`、remount）→ fastboot 单刷 `vendor_boot_a=out/vendor_boot.img`（162，保留 `boot-gki-ksu.img`）→ 重启验收：271 模块精确集合、原生 init 加载 5 conn、`daumier_gki_conn.log` 不存在、`vendor_dlkm` 114 `.ko`/load 103、标签正确、Wi-Fi 6/BT/LTE/音频/触控/指纹/GPU/充电正常、无 Oops/panic。回滚先 flash `vendor_boot-all.img`，恢复 stock vendor_dlkm 后再考虑 r80。
- **source diff**：`out/source_modularization.patch`（21 文件，343 行，sha `a1504320…`，`git apply --check` PASS）；`out/source_diff_manifest.md`。

## 刷机/回退（265 已上机成功；保留重刷/回退命令）

12:12 已按指示只刷 `vendor_boot_a` 为 265 `vendor_boot-all.img` 并重启成功（`boot_a` 保持 clean `boot-gki.img`）。以下命令保留用于复现/重刷：
```bash
cd /home/setsuneko/MiMo/7.3-gki2
fastboot getvar current-slot      # 必须 a
fastboot reboot bootloader        # 若仍在 Android；若已手动进 bootloader 可跳过
fastboot flash vendor_boot_a vendor_modules_build/out/vendor_boot-all.img
fastboot reboot
```
全新首轮/干净刷法（boot + vendor_boot；严禁 fastbootd/recovery，不刷 vendor_dlkm、不动 super）：
```bash
cd /home/setsuneko/MiMo/7.3-gki2
fastboot getvar current-slot      # 必须为 a
fastboot getvar unlocked
fastboot flash boot_a vendor_modules_build/out/boot-gki.img
fastboot flash vendor_boot_a vendor_modules_build/out/vendor_boot-all.img
fastboot reboot
```
一键回退 r80（先确认 current-slot=a；原厂 super/vendor_dlkm 未动）：
```bash
fastboot getvar current-slot      # 必须为 a
fastboot flash boot_a daumier-5.10start/out/images/boot-daumier-7.3-ag-r80-audio-ksu.img
fastboot flash vendor_boot_a daumier-5.10start/out/vendor_boot/vendor_boot-daumier-7.3-ag-r80-audio.img
fastboot reboot
```

## 上一轮及更早修复摘要（保留备查）

- `split_vendor_modules.py` 弱未定义 `w` 依赖纳入图（`leds-mtk-disp`→`mediatek-drm-gateic` 顺序）。
- wmt 命名、垃圾 127 过滤、`bluetooth`/`xmusb350`/`mmqos_wrapper` 补加载、vendor_dlkm cap 19111936。
- `=y → =m` 修复：`mtk-afe-fe-dai`、`gateic`、`gf_spi_tee`、`mt6338` typo、`ccci`/`gen4m`/`gpu_bm` Makefile、HDCP/CA 模块化、`audio_ipi` ADSP ready 晚初始化、断链 `linux-event-codes.h`。
- 有意保留/惰性项：`connectivity/common/Kbuild`（WMT/STP core 未被 include）、`CFG_CONNADP_BUILD_IN`、`bluetooth_drv_init.c` built-in 分支、`cmdq-sec-gp.c`、`cmdq-util.c` DEVAPC（启用会成环）、`mali` `&&0` 死代码、`clkchk get_sw_req_vcore_opp` 仅声明。
- boot 镜像：`boot-gki.img` / `boot-gki-ksu.img` header v4、kernel sha 匹配 Image.gz、cmdline 空（内建 cmdline）、sig=0；KSU LKM `check_symbol` PASS。

## 构建与验收命令

```bash
# 1. vendor 模块（含 Mali base，增量约数分钟）
bash scripts/build_gki_vendor_modules.sh
# 2. split + ABI(276) + 打包 vb/vd + 镜像验收 + bool/legacy 审计
bash scripts/pack_gki_split.sh
# 3. all-vb 265：列表、ABI 265/270、打包、验收
python3 scripts/make_all_vb_list.py
python3 scripts/verify_gki_abi.py --modules-list out/vendor_boot_all_modules.load
python3 scripts/pack_gki_vendor_boot.py --base-vendor-boot stock/vendor_boot-r80.img --modules-dir out/gki-modules --order out/vendor_boot_all_modules.load --load-list out/vendor_boot_all_modules.load --out out/vendor_boot-all.img
python3 scripts/verify_vendor_boot_all.py --image out/vendor_boot-all.img --order-list out/vendor_boot_all_modules.load --excluded out/all_vb_excluded.list
cat out/vendor_boot_all_modules.load > out/all_vb_plus_conn_modules.load; printf '%s\n' conninfra.ko connfem.ko bt_drv_6983.ko wmt_chrdev_wifi_connac2.ko wlan_drv_gen4m_6983.ko >> out/all_vb_plus_conn_modules.load
python3 scripts/verify_gki_abi.py --modules-list out/all_vb_plus_conn_modules.load
# 4. KSU 连网模块
python3 scripts/build_ksu_conn_module.py
# 5. 双分区审计/预检/干跑（不写分区）
python3 scripts/audit_dual_partition_chain.py
bash scripts/vendor_dlkm_a_write.sh            # CHECK only
bash scripts/vendor_dlkm_a_restore.sh          # CHECK only
```

## 关键产物（sha256 / 大小）

- `out/boot-gki.img` 19,709,952 B `5fd4005068871e7f6b104e9473926f627d3851947a49fefd407d0fd5cb0d57ee`
- `out/boot-gki-ksu.img` 20,234,240 B `8ae80e3646bb41f5b362fb16b50eb5e9383ff1230c7db1f0300986156dc487ce`
- `out/vendor_boot.img` 34,729,984 B `d6d3335a0eadd9e27b2806c42ca9e8192482b888e9ccdfe30afefabf5af04309`
- `out/vendor_dlkm.img` 10,027,008 B `53a4165f4760f13b986e536d5c0157f098bf44b4ea6f6bda54b8b301abb36e2b`
- `out/vendor_boot-all.img` 39,002,112 B `dde20f98df81a1c978f152b15521a6ed826f50c712b5c9ded97d1ad1abbeb449`
- `out/ksu-module/daumier_gki_conn.zip` 2,032,535 B `4e6860db2c4ad6943b5b115306a709662998beeab6542fd689286788872d3d7c`
- `out/source_modularization.patch` 343 行 `a15043205967eb89b7c4e4871126bdd6301b8029404f7287ea55eeb3c02ff0fa`
- `out/gki-modules/mali_mgm.ko` 28,984 B `eb7303859958c743258d368023f6fe00b0c90589a384438786fbaf92e812bf92`
- `out/gki-modules/mali_prot_alloc.ko` 24,176 B `7e62f74590a3b2d3f42082b30900cb40edc0deb1dcf0a8bbf0d189848db37dae`
- `build-gki/arch/arm64/boot/Image.gz` `9e3383ea1007f0666b4cfabc8b8ae0b650adf409a2d022691061bef4241a16f2`
- `ksu-7.3/out/android18-7.3_kernelsu.ko` `c33fd7c965967f370bd3984355a69ec91a1e83292fc26551b84fb37096740a4d`

## 备注

- 模块编译使用 `out/build-src`（GKI 源码 + `source/` overlay，reflink 拼装）；21 处模块化修复已同步回主内核仓库 `gki-18-7.3-vendor`（tag `gki-dual-271-pass` / `20593cb73`）。
- 当前运行**标准双分区**：`vendor_boot_a` 162（sha `d6d3335a…`）+ `vendor_dlkm_a` 114（sha `53a4165f…`）+ `boot-gki-ksu.img`；退役的 `daumier_gki_conn` KSU 模块已从设备移除，5 颗连网模块由原生 init 加载；`/proc/modules=271`；Wi-Fi 6/BT/LTE/GPU/音频/触控/指纹/充电正常。all-vb 265 `vendor_boot-all.img` 与原厂 `stock-images/vendor_dlkm.img`（sha `45afade3…`）备份仍完好，可随时回退；r80 回退前需先恢复 stock `vendor_dlkm_a`。
- `vendor_dlkm_a` 位于 super 动态分区内（dm-linear `0-37328 → 259:61 @15284224`，当前已写入 7.3 镜像 `53a4165f…` 且 `access=ro`），写入/回滚均通过 `scripts/vendor_dlkm_a_{write,restore}.sh`（unmount → `dmctl replace` + `blockdev --setrw` → 写/双路校验 → `blockdev --setro` → remount）完成。
- 测试/日志：`out/crash_triage_20270102.md`、`out/pstore_7.3_crash/`、`out/firmware_scan_101.md`、`out/split.log`、`out/abi_check.log`、`out/abi_check_all_vb.log`、`out/abi_check_all_vb_plus_conn.log`、`out/pipeline.log`、`out/pack_vb.log`、`out/pack_vd.log`、`out/image_verify.log`、`out/bool_audit.log`、`out/vendor_builtins.log`、`out/vendor_boot-all.verify.log`、`out/ksu_conn_*.log`、`out/ksu_hang_analysis_20270102.md`、`out/ksu_service_refactor_20270102.md`、`out/ksu_service_deploy.log`、`out/ksu_module_state_service.txt`、`out/ksu_service_preboot_run.log`、`out/ksu_reboot_acceptance_20270102.md`、`out/ksu_reboot_acceptance.log`、`out/postboot_daumier_gki_conn.log`、`out/dual_partition_prep_20270102.md`、`out/dual_partition_audit.log`、`out/dual_partition_audit.json`、`out/dual_partition_live_state.txt`、`out/vendor_dlkm_contexts_live.txt`、`out/vendor_dlkm_device_verify.log`、`out/vd_modprobe_test.log`、`out/pack_vd_xattr.log`、`out/vendor_dlkm_a_write.log`、`out/vendor_dlkm_a_restore.log`、`out/source_diff_manifest.md`、`out/source_modularization.patch`、`out/abi_check_dual_*.log`、`out/dual_switch_failure_20270102.md`、`out/dual_switch_acceptance_20270102.md`、`out/dual_switch_execution.log`、`out/postboot_dual_modules.txt`。
