# `a7c_Enhance` 项目进度追踪日志

> 实时记录每个阶段的完成状态、核心技术发现、意外点与方案调整。

---

## 总览看板

| 阶段 | 状态 | 完成度 | 关键产物 / 备注 |
| --- | --- | --- | --- |
| **Phase 0：调研与全量只读备份** | ✅ 已完成 | 100% | 7 个参考/上游仓深度审计；α7C FW 2.00 双遍验真 1.86 GiB eMMC 备份 + 11 个 FW 系统库离线提取；纯 RAM `beta` 与 `v0.3` 实拍 A/B 验收 |
| **Step 1：WBI 唤醒链离线摸底** | ✅ 已完成 | 100% | [archive/v1.0/step1_boot_chain_audit.md](archive/v1.0/step1_boot_chain_audit.md) — 实证保留 WBI 时唯一自动 `execve()` 为蓝牙 `startBTCore.sh`，已锁定「保 WBI 1s 瞬启 + 蓝牙触发 + <1s 点火后加载」 |
| **Step 2：`a7c-colorlab` 色彩引擎** | ✅ 已完成 | 100% | `src/colorlab/`（全 MIT）+ [test_colorlab.py](../tests/test_colorlab.py) **9/9 PASS**；实证 α7C `av-cam.bin + 0x926922` 405 节点置换表 |
| **Step 3：开源 `mlv2` + 60fps `PerfFix`** | ✅ 主干完成 | 100% | MIT `mlv2`（Core 39/39 + Guard 19/19 全 PASS）+ 60fps `PerfFix_a7c_fw200.mod`（全 PASS） |
| **V1.0：旗舰 `A7CLook` + 极速 SD-Boot** | ✅ 已交付归档 | 100% | 保 WBI ~1s 瞬启、断电恢复、60fps `PerfFix`；历史规划与复盘归档于 `docs/archive/v1.0/` |
| **v1.1：`libInfraFsys` 多包热切 + 4 插件解耦** | ✅ 实机交付归档 | 100% | 实机热更成功，64GB exFAT SD `/ZVC/` `Scan /ZVC List` 与 `01_daily` ↔ `02_hncs` 热切一次跑通；历史计划归档于 `docs/archive/v1.1/` |
| **v1.2：全 15 帧 IMX410+BIONZ X 标定 v2 + 零试拍工作流** | ✅ 已完成 | 100% | 15 帧+ARW 彻底实锤顺时针 `coef8` / 9 段 Gamma / `row_sum=1024`（`0.23–0.55 ΔE00`）；落地 [convert_lut_pack.py](../src/colorlab/convert_lut_pack.py) 与单张 `.ARW` 离线预演器 [render_pack_preview.py](../src/colorlab/render_pack_preview.py)；终版 `01_daily` + `02_hncs` + `03_arri` 全 `[PASS]` 上卡 |
| **v1.3：多包热切 32 次上限升级 + OFF 状态菜单热重载闭环** | ✅ 当前基线 | 100% | 实机探针根治 `zvc_fl4.ko` 8 次热切 `-28` 上限（[patch_zvc_kmod_cap32.py](../src/mods/a7c_look/patch_zvc_kmod_cap32.py) 1 字节补丁升至 32 次）、`mlv2` OFF 状态跳过重载 `reload_scan`、以及 `A7CLookPack` 错误码遮蔽与 `-28` 自动落盘提示 `Reboot->包名`；Unicorn + 实机冷重启闭环验收通过 |

---

## 里程碑与意外点记录

### 2026-12-08
- **[完成] Phase 0 全量只读备份与环境验真**：
  - 确认目标机身 `ILCE-7C FW 2.00`（`/version.txt == 39119_05.2021111501`，Linux `3.0.27_nl-rt106+`），4 个核心库 SHA-256 100% 匹配 `bionz-x-research`。
  - 实测 SD 卡节点为 `/dev/mmca10` & `/dev/mmca10p1`；WBI 分区 `nflasha5` = 60 MiB；`/proc/cmdline` 启用 `warm.mode=2`。
  - 双遍 eMMC 备份通过并存档于 `backups/ilce7c-fw200-20261208-094715/`。
- **[完成] Step 1 离线启动链审计（发现并消化意外点 #1）**：
  - 全量扫描 `nflasha.raw` 后实证 WBI 唤醒路径下唯一自动 `execve()` 的外部进程是 `libBTUtils.so` → `startBTCore.sh` → `bsa_server`。
  - **已确认调整**：死守原厂 WBI（保 ~1 秒瞬启），保留蓝牙作为唯一零侵入触发点，并将点火后的滤镜恢复与 `mlv2` 注入压到 `<1 秒`。
- **[完成] Step 2：`a7c-colorlab` 高精度色彩引擎（MIT）**：
  - 在真实 α7C FW 2.00 `av-cam.bin` 精确偏移 **`0x926922`** 字节级验证命中 405 节点硬件逻辑→物理置换表。
  - 完成 `color_math.py`（CIEDE2000 + 17 种色彩空间）、`bionz_x_model.py`（4 级硬件模型）、`lut_io.py`（`.cube`/离线 `.dcp`/`ZVLOOK01` v1&v2/配套 Lightroom `.dcp` 导出）、`fitter.py`（CIEDE2000 + MIT FISTA 3D Laplacian 网格 + 黑白零彩噪锁定）、`probe_pack.py`、`cli.py`。
  - 定量基准对比（硬件前向模型验证集 ΔE00）：
    - `ClassicChromeLike`：旧打包器 `20.02` → **`0.60`**（↓ **33×**）
    - `WarmVintageFilm`：旧打包器 `15.71` → **`0.44`**（↓ **36×**）
    - `HighContrastMono`：旧打包器 `21.15` → **`1.02`**（↓ **21×**，纯零彩噪单色）
- **[里程碑] Step 3（60%）：首个 MIT 开源 α7C FW 2.00 插件 `PerfFix_a7c_fw200.mod` 编通并过 Unicorn 仿真**：
  - 解析真机 `fw_extract/ilce7c-fw200/`，完整定位 `PerfFix` 全部 7/7 处 Hook（12 字节序言 100% 匹配）、`ModsUI` 唯一精确地址 `0x008b8c2c`、`libInfraFsys.so` 全部 7 个 SD 读取接口（见 [a7c_fw200_symbols.json](a7c_fw200_symbols.json)）。
  - **[捕获并修复意外点 #2]**：首次打包时 `/proc/162/maps` 里的 `/dev/mem` 宽区间映射导致 `pack_mod_v2.py` 把 `RLC1` 重定位库误判为 `mem`。已过滤 `reference_layout_ilce7c_fw200.txt` 仅保留 337 条 `.so` 映射并在 Unicorn 单测中加入 `libObj.so` + `0x06015000` 硬门禁断言。
  - 产物 `out/PerfFix_a7c_fw200.mod`（1,128 B，SHA-256 `60d4f155...`）通过 [test_perffix_a7c_unicorn.py](../tests/test_perffix_a7c_unicorn.py) 全部校验（动态重定位、60fps 帧步开关、7 个动画/连发/滚动 Hook 与 `perf_off()` 原值还原）。
- **[里程碑] Step 3（85%）：全套 MIT 开源 `mlv2` 加载框架在 Windows 本机编通并通过双套 Unicorn 真机固件仿真**：
  - [build_mlv2_a7c.py](../src/mods/mlv2_a7c/build_mlv2_a7c.py) 使用 `ziglang 0.17.1`（Cortex-A5、禁 NEON、`+no-movt`、`MLV2_FLUSH_CPU_MASK=0x3`）在 Windows 原生编通 `out/mlv2_a7c_fw200/`：`core.bin`（20,208 B）、`mlv2.req`（1,512 B）、静态 ARMv7 musl `mlv2_guard_arm`（59,832 B）及 3 个回归测试 `.mod`。
  - **Core 仿真 100% PASS**（`test_mlv2_a7c_unicorn.py`，`RESULT PASS 0`）：覆盖真实 α7C FW 2.00 `viewUnified2.so` + `libObj.so` 的 `set_root`/7 标签页、行绘制、`TestMod`/`ActionTest`/`SubmenuTest` 启停、事件推送、`sd-disabled` 安全回退与坏哈希拒载。
  - **[捕获并处理小意外 #3]**：`zig/musl` 静态编译的 `mlv2_guard_arm` 在 `fread()` 里调用 `SYS_readv`（145）而非 glibc 的 `SYS_read`（3），导致上游 Unicorn 守卫测试脚本漏拦 145 号系统调用。新增轻量 MIT 适配测试 [test_mlv2_a7c_guard_unicorn.py](../tests/test_mlv2_a7c_guard_unicorn.py)（不修改 `refs/`，将 `readv` 逐段转发到上游 `read` 桩）后，**Guard 仿真 100% PASS**（`RESULT PASS 0`，验证全部 23 处 shim 重定位、双写保护、单字节篡改拒写、ZV-E10 跨机身拒写、槽位占用拒写与损坏包拒写）。
- **[里程碑] Step 4（100% 离线验收）：全套 MIT 开源 `A7CLook` 双插件 + 极速 SD-Boot 守卫编通并通过全量 Unicorn 仿真**：
  - **共享基础设施**：[a7c_zvc_abi.h](../src/mods/a7c_look/a7c_zvc_abi.h)（零 libc 原始 ARM EABI 系统调用、`zvc_fl4.ko` `0x7E57–0x7E5E` 协议、`ZVLOOK01` v1/v2 校验与 CRC32、32 B 原子持久化 `state.bin`）+ [a7c_sd_ro.h](../src/mods/a7c_look/a7c_sd_ro.h)（零 `mount()` 纯只读 FAT32/exFAT 块设备解析器，彻底规避与索尼 RTOS 写卡冲突）。
  - **原生 EVF/实体拨轮双插件**（[build_a7c_look.py](../src/mods/a7c_look/build_a7c_look.py)）：
    - `out/A7CLookPick.mod`（1,692 B，SMOD v2 `RADIO | AUTO_CLOSE`）：支持原生方向键/前后拨轮/EVF 盲操，一键切滤镜并自动关闭菜单直返取景，同步落盘 `state.bin`。
    - `out/A7CLookTune.mod`（6,624 B，SMOD v2 8 行子菜单）：支持强度/对比度/饱和度/高光/阴影/褪色实时 6 轴微调、零挂载 FAT32/exFAT `/ZVC/*.bin` 热导入与一键复位。
    - **[捕获并修复意外点 #4]**：Clang/LLVM `-fpie` 对 `extern uint8_t __smod_bss[]` 生成了 `.got` 重定位导致 Unicorn 报 `UC_ERR_READ_UNMAPPED`；通过显式 `__attribute__((visibility("hidden")))` + `-fdirect-access-external-data` 彻底消除 `.got`，[test_a7clook_mods_unicorn.py](../tests/test_a7clook_mods_unicorn.py) **7/7 PASS**。
  - **保 WBI 1 秒瞬启的极速 SD-Boot 套件**（[build_a7c_boot.py](../src/boot/build_a7c_boot.py)）：
    - `out/boot/a7c_preload.so`（2,036 B，零 `libc.so` 依赖）：仅在 `/usr/bin/bsa_server` 时双 `fork` 异步拉起，不阻塞 WBI 瞬启。
    - `out/boot/a7c_bootd_arm`（12,016 B，静态 ARMv7 Cortex-A5 musl，禁 NEON）：通过 [test_a7c_bootd_unicorn.py](../tests/test_a7c_bootd_unicorn.py) **6/6 真实开机与容错场景全 PASS**（正常开机自动 `init_module` + 9 槽包加载 + 自动恢复上次滤镜/6 轴 + 暂存 `mlv2` 与 3 插件 + 清零 `boot.guard`；SD `/A7C_OFF` 急停；2 次失败 `boot.guard` 自动熔断；Flash `disable` 开关；单次开机防重入锁；损坏 `looks.bin` CRC32 拒载）。
- **[完成] 最终验收前离线打磨 & 6 套全量回归 100% PASS**：
  - [pack_daily_bundle.py](../src/colorlab/pack_daily_bundle.py) 从 MIT `ZV-E10-Custom-LUT` 打包出 14 款主力日常滤镜包 `out/a7c_daily_14.bin`（30,208 B，`ZVLOOK01` v1，完整校验）：索尼 FL / FL2 / FL3 / IN / PT、富士 Classic Chrome / Classic Neg / Provia / Reala Ace / Acros、理光 GR 正片 / 负片、徕卡 M9、柯达 Portra 400。
  - [a7c_zvc_abi.h](../src/mods/a7c_look/a7c_zvc_abi.h) 增强两项关键特性：
    1. **纯 RAM 零 Flash 自动回退**：未检测到 `/setting/a7c_enhance` 时自动将状态写入 `/tmp_bt/a7c_state.bin`，保证纯 RAM 验收 **0 字节写 Flash**；
    2. **v2→v1 `coef24` 即时转换**：SD 卡 `/ZVC/*.bin` 即使直接放入 `ZV-E10-Custom-LUT` 官方 MIT v2 滤镜包，机内也能自动将居中 `coef24[4..7]` 加 `+128` 正确映射到 α7C v1 驱动。
  - [deploy_a7c_enhance.py](../src/deploy_a7c_enhance.py) 落地 4 模式统一工具（`check` / `ram` / `install-sdboot --confirm-flash` / `uninstall-sdboot`），全文件 `FileControl` 逐字节回读校验，严守不动 WBI (`nflasha5`) 红线。
  - **全部 6 套离线测试套件统一回归 100% PASS**（`test_colorlab` 6/6 + `PerfFix` + `mlv2 Core` 39/39 + `mlv2 Guard` 19/19 + `A7CLook Mods` 9/9 + `a7c_bootd` 7/7）。
- **[里程碑] 实机 10 帧三脚架闭环差分硬件标定完成（ILCE-7C FW 2.00 专属色彩模型）**：
  - 采集 140 色块标定图 10 帧（`DSC07772`–`DSC07781`，零抖动、零过曝、零摩尔纹），经 [calibrate_a7c.py](../src/colorlab/calibrate_a7c.py) 实测验证 α7C 全部 4 级 BIONZ X 硬件管线精度达到**亚 JPEG 量化噪声级别**：
    - `P5 Grid Ramp3D`（405 节点置换 + 3D 网格）：`ΔE00 mean = 0.558`（`p95 = 1.289`），`dY_per_16 = 0.06275`（严格 `16/255`）
    - `P6 Coef Gain+`（96 vs 64 线性增益）：实测 `1.490×`（理论 `1.500×`），模型误差 `ΔE00 = 0.576`
    - `P7 Coef Shear`（色度剪切）：模型误差 `ΔE00 = 0.564`
    - `P8 Pure Mono`（纯硬件黑白）：实测残余色度 **`0.00000`**（全图 3,320 点最大色度 `0.00000`）
    - `P9 Gamma EV-0.35`（96 点曲线轴）：模型误差 `ΔE00 = 0.529`
    - 实测解出 α7C 原厂 `ST` 完整模型并落盘至 [a7c_fw200_calibration.json](a7c_fw200_calibration.json)（`ΔE00 mean = 1.437`，`ST` 逆向回环 `0.070 ΔE00`）。
  - [refit_daily_a7c.py](../src/colorlab/refit_daily_a7c.py) 基于真实 α7C 硬件模型重拟合 9 款富士/理光/徕卡/柯达滤镜（`ΔE00 = 0.66–1.99`）并保留 5 款索尼原生硬件表，生成 100% MIT、100% α7C 原生标定的 `out/a7c_daily_14.bin`（30,208 B，SHA-256 `573ae839...`），全部 Unicorn 套件 100% PASS。
- **[完成] 阶段 B 实机最终验收全部通过（V1.0 正式落盘交付）**：
  - 140 色卡复拍闭环验收（`DSC07782`–`DSC07787`）：`FL3` 饱和度恢复通透、`Fuji ClassicChr`（`ΔE00=4.19`，`GrayChroma=0.0089`）、`Ricoh GR Pos`（`ΔE00=4.78`，`GrayChroma=0.0046`）、`Leica M9 Std`（`ΔE00=4.79`，`GrayChroma=0.0086`），全部明度误差 `< 0.04 EV`。
  - 保 WBI（`nflasha5` 零触碰）SD-Boot 固化安装（`/setting/a7c_enhance/` 共 148 KiB + `/etc/ld.so.preload` 36 B）一次校验通过。
  - 真机实测开机日志 `A7C_LOOK=RESTORED` / `A7C_BOOT=OK` / `MLV2_RESULT=0 changed=1`；实测保留原厂 ~1 秒 WBI 瞬启，**拔电池彻底断电重启后全自动恢复关机前滤镜（如 `Fuji Acros B&W`）**，第 7 页 `Mods` 自动挂载。
  - 已知可优化小细节（纯 UI 显示，不影响成像）：开机自动恢复上次滤镜后，首次打开 `Mods → A7C Look` 列表显示默认高亮在 `Original (OFF)`（因 `.mod` 静态头 `default_val=0`），后续可在 `a7c_bootd_arm` 暂存 `/tmp_bt/mods/A7CLookPick.mod` 时顺手在内存中同步 `default_val` + `AUTO_ON` 实现菜单标签与当前滤镜 100% 对齐。
- **[完成 → 转入 v1.1] 外部哈苏 HNCS 适配、动态菜单名同步与真机 SD `dmesg` 根因定性**：
  - 调研并验通两套高精度开源哈苏 Phocus / HNCS 源（MIT `ThomasHMD/hncs-lightroom-profile` v2.2 实测 Phocus 4.2.3 DCP + Apache-2.0 `shenmintao/V-Log-Alchemy` v1.4 逆向 Phocus 4.0.1 65³ LUT，存档于忽略目录 `refs/hncs/`）。
  - 新增 [calibrated_fitter.py](../src/colorlab/calibrated_fitter.py) 与 [build_hncs_test_pack.py](../src/colorlab/build_hncs_test_pack.py)，将 `docs/a7c_fw200_calibration.json` 接入 [cli.py](../src/colorlab/cli.py)（支持 `--calib` / `--domain {display,pre-gamma}` / `--auto-ev`）；实证两套独立哈苏源在 α7C `pre-gamma` 线性域下灰阶曲线完全收敛（`0.10→0.114`、`0.50→0.496–0.499`、`0.85→0.874`），生成 4 槽测试包 `out/hncs_test.bin`（验证 ΔE00 = `0.56–2.04`），`test_colorlab.py` 扩展至 **7/7 PASS**。
  - 在 [a7c_bootd.c](../src/boot/a7c_bootd.c) 完成**动态滤镜真名同步**（`stage_look_pick_mod()` 自动读取当前 `ZVLOOK01` 包真实名称与槽位数重写内存 `A7CLookPick.mod` 并重算 FNV-1a），Unicorn 仿真 **8/8 PASS**，并已热更至真机（`a7c_bootd_arm` 15,136 B + `A7CLookTune.mod` 7,580 B）。
  - **[捕获并定性真机意外点 #5 — 确立 v1.1 方向]**：使用 64 GB exFAT SD 卡实测 `/ZVC/hncs_test.bin` 时，只读拉取真机 `dmesg` 与 `/dev/` 实锤 3 个事实：① `/dev/mmca10p1` 在 `/dev/` 中不存在（真实静态节点为 `/dev/mmca1` 250:11）；② 32 位 Linux 3.0.27 需 `O_LARGEFILE (0x20000)`；③ **最关键**：取景态 SD 控制器由索尼 RTOS 独占管理电源并空闲断电，Linux 裸读 `/dev/mmca1` 会触发 `mmc_hwip_system_off` → `Buffer I/O error`，而开机冷启需 `2.1 s` 才完成 `mmca10: p1` 探测。
  - **已整理归档 `docs/` 目录**（旧规划移入 `docs/archive/`，新增 [docs/README.md](README.md) 与 [docs/archive/v1.1/v1_1_plan.md](archive/v1.1/v1_1_plan.md)），当前机内 V1.0 日常 14 款滤镜稳定可用，后续直接按 [archive/v1.1/v1_1_plan.md](archive/v1.1/v1_1_plan.md) 推进 `libInfraFsys.so` 多包热导入与哈苏实拍定版。
- **[里程碑] v1.1 离线开发与真机 ELF 联合仿真 100% 验收通过（Steps 1.1-A / 1.1-B / 1.1-D 完成，待真机刷入）**：
  - **Step 1.1-A（`libInfraFsys.so` 只读 ABI 实证）**：在 Unicorn 中直接加载并运行提取的真机 `fw_extract/ilce7c-fw200/usr/lib/libInfraFsys.so`（`427,984 B`，SHA-256 `cd5da9bd...`），验证 6 个导出函数精确签名与 `find_buf[2112]` 布局（落盘至 [v1_1_infra_fsys_abi.md](v1_1_infra_fsys_abi.md)）；**提前捕获关键 8.3 坑点**：`Fsys_Open` 内部 `fsys_CreatePathInfo()` 严格要求 8.3 文件名（否则返回 `0x80000041`），FAT32 可经 `fb+0x4a2` 短名别名透明打开长名文件，exFAT 大卡须用 8.3 命名（如 `01_daily.bin`、`02_hncs.bin`）。
  - **Step 1.1-B（最终定版：4 插件职责解耦 — 独立 `A7CLookPack.mod` + 纯净 6 轴 `A7CLookTune.mod`）**：
    - 新增 [a7c_look_pack.c](../src/mods/a7c_look/a7c_look_pack.c)（`out/A7CLookPack.mod`，`7,692 B`，`RLC1` 严格仅含 `libInfraFsys.so` 5 个槽位，`--bss 49152`）：独立承担 SD `/ZVC/` 多包热切换（`Keep Current` + `Scan /ZVC List` + 最多 **13 包 = 182 款滤镜**）；`Scan /ZVC List` 零 Flash 写入实时将包列表刷新为 SD 卡真实包名，通过 `SMNU` FNV-1a 差分守卫杜绝热重载死循环；选包即热切 `zvc_fl4.ko`、原子缓存 `looks.bin`、钳位槽位并实时同步 `A7CLookPick.mod` 滤镜真名；
    - 精简 [a7c_look_tune.c](../src/mods/a7c_look/a7c_look_tune.c)（`out/A7CLookTune.mod`，`2,348 B`，`--bss 32`，0 `RLC1`）：删除 `SD /ZVC Pack` 与 UI 不同步的 `Reset Tune`，回归纯粹 6 轴实时微调（`Mod Status → OFF` 即干净复位中性）；
    - 更新 [a7c_pick_sync.h](../src/mods/a7c_look/a7c_pick_sync.h)（支持跳过可选 `RLC1` 段与幂等 FNV-1a 差分）、[a7c_fsys_ro.h](../src/mods/a7c_look/a7c_fsys_ro.h)（拆分 `list` 与 `read`）、[build_a7c_look.py](../src/mods/a7c_look/build_a7c_look.py) 与 [deploy_a7c_enhance.py](../src/deploy_a7c_enhance.py)（全模式纳入 `A7CLookPack.mod`）。
  - **Step 1.1-D（`a7c_bootd_arm` 开机提速 + 4 插件暂存）**：复用 `a7c_pick_sync.h`、移除 5×100 ms `/dev/mmca1` 轮询并同步暂存全部 4 个插件，产物 **13,168 B**。
  - **6 套全量离线/Unicorn 回归 100% PASS（2026-12-09 4 插件终版复测）**：含 [test_a7clook_mods_unicorn.py](../tests/test_a7clook_mods_unicorn.py) 中**真实 `libInfraFsys.so` ELF + 编译产物 `A7CLookPack.mod`（`+0x1cb5b000` 偏移重定位）联合仿真**（`Scan /ZVC List` 刷真实包名 + 二次幂等 0 循环 + `Pack 2` 4 槽 HNCS ↔ `Pack 1` 14 槽日常往返热切，`mutex=0`，`writes=0`）、`test_a7c_bootd_unicorn.py`（8/8）、`test_colorlab.py`（7/7）、`test_perffix_a7c_unicorn.py`、`test_mlv2_a7c_guard_unicorn.py`、`test_mlv2_a7c_unicorn.py`（39/39）。

### 2026-12-09（v1.1 实机交付 → v1.2 全 15 帧硬件标定 v2 与零试拍工作流完工）
- **[完成] v1.1 实机热更与 exFAT 64GB SD 多包热切验收**：
  - 通过 `deploy_a7c_enhance.py --mode update-bootd --confirm-flash`（审计日志 `backups/deploy_update-bootd_20261209_143957.json`）一次刷入 `a7c_bootd_arm`、`A7CLookPack.mod`、`A7CLookTune.mod`，全部逐字节回读一致。
  - 在 64GB exFAT SD 卡 `/ZVC/` 部署 `01_daily.bin` 与 `02_hncs.bin`，实机验证 `A7C Look Pack` 经 `libInfraFsys.so` 零冲突热切并正常出图。
- **[捕获并彻底根治核心色彩模型缺陷 — 升级至 v1.2 硬件标定 v2]**：
  - 实拍 `DSC07799`–`DSC07808` 时捕获早期拟合包中 `Phocus X2D Std/Nat` 偏色、白位略偏蓝粉及 `HNCS Clean` 略发淡问题，连续定位并设计 **14 槽单变量硬件探针包**（[probe_pack_full14.py](../src/colorlab/probe_pack_full14.py) → `09_cal14.bin`）。
  - 采集 15 帧三脚架 `RAW+JPEG`（`DSC07809`–`DSC07823`，对齐度 `0.994–1.000`），由 [solve_full_a7c_calib.py](../src/colorlab/solve_full_a7c_calib.py) 一次性彻底实锤 ILCE-7C FW 2.00 + IMX410 全部硬件方程（写入 [a7c_fw200_calibration.json](a7c_fw200_calibration.json) v2）：
    - **重大硬件发现**：ILCE-7C `coef[0..7]` 为 **顺时针 90° 布局**（`coef[0..3]` 剪切 `(rg≥0→Cb, bg<0→Cr, rg<0→Cb, bg≥0→Cr)`，中性 **`[-86, -42, -86, -42]`**；`coef[4..7]` 增益 **`(Cr+红, Cb-黄, Cr-青, Cb+蓝)`**），8 项单变量探针闭环误差 **`0.234–0.348 ΔE00`**；
    - `P02 MatRG = 0.504`（行主序实锤）、`P03 MatNeg = 0.775`（奇对称 Gamma）、`P04 GamAxis = 0.411`（9 段 `(2,2,3,4,4,4,4,3,3)` 横轴）、`P13 GridRmp = 0.553`；
    - 14-bit 无压缩 IMX410 RAW（`6048×4024`，黑电平 `512`）实测前级为纯对角白平衡缩放，`RAW → P01 Base = 0.450 ΔE00`，`RAW → 原厂 ST = 1.018 ΔE00`。
- **[完成] 标准化 LUT 转换与单张 `.ARW` 离线预演工作流（v1.2）**：
  - 升级 [bionz_x_model.py](../src/colorlab/bionz_x_model.py)、[calibrated_fitter.py](../src/colorlab/calibrated_fitter.py)、[refit_daily_a7c.py](../src/colorlab/refit_daily_a7c.py)（中性灰矩阵严格锁死 `row_sum = 1024` + 广色域 Log 奇异点屏蔽 + 自动硬件安全门禁 `audit_look_slot()`），重算终版 `01_daily.bin`（14/14 `[PASS]`）与 `02_hncs.bin`（4/4 `[PASS]`，`0.51–1.35 ΔE00`，`grayChroma = 0.0000`）并校验部署至 `E:\ZVC\`。
  - 新增 [convert_lut_pack.py](../src/colorlab/convert_lut_pack.py)（6 道防翻车护栏 + 8.3 校验 + `--deploy-sd`）与 [render_pack_preview.py](../src/colorlab/render_pack_preview.py)（仅需单张标准 ST `.ARW` 即可离线预演全套 18 款滤镜实景效果，已在 `DSC05512.ARW` 验证通过）。
  - [test_colorlab.py](../tests/test_colorlab.py) 扩展至 **9/9 PASS**；文档按 `v1.0` / `v1.1` 版本归档至 `docs/archive/`，确立 [current_baseline.md](current_baseline.md) 为唯一当前基线入口。

### 2026-12-10（v1.3 机身多包热切闭环修复与上限升级）
- **[捕获并根治多包热切失效三连 Bug — 升级至 v1.3]**：
  - **现象**：实机在 `A7C Look Pack` 选中 `03_arri` / `02_hncs` 后，`A7C Look` 列表仍停留在 `01_daily`，`/tmp_bt/a7c_fsys.log` 记录 `u=fffffff0`（`-16` = `-EBUSY`）。
  - **实机非破坏探针 + 真实 `zvc_fl4.ko` 反汇编与 Unicorn 联合复现锁定 3 处叠加根因**：
    1. **主因（`zvc_fl4.ko` 硬编码 8 次热切上限）**：原版 A7C `zvc_fl4.ko` 为避免 RTOS/DSP 悬空指针不 `vfree` 旧 3D Grid bank，在 `.text+0x0bd4` 硬编码 `cmp r3, #7`（单次开机最多 8 次带 Grid 热替换），第 9 次直接返回 `-28`（`-ENOSPC`）。实测机身可用 `VmallocChunk = 1024 MB`、可回收缓存 `55 MB`，并不缺内存。
    2. **次因 1（错误码遮蔽 + 静默失败）**：[a7c_look_pack.c](../src/mods/a7c_look/a7c_look_pack.c) 在 `hot_swap` 返回 `-28` 后盲目回退 `cold load`，被内核返回 `-16`（`-EBUSY`）覆盖真实错误码，且无落盘或菜单提示。
    3. **次因 2（OFF 状态不刷新菜单）**：实机 `/tmp_bt/mods/mod_loader.log` 捕获 `reload_scan 00000001`——当 `A7C Look` 处于 `Original (OFF)` 时，`mlv2` `core.c` 的 `reload_mod()` 看到 `!m->enabled` 直接跳过重载，不退出整个 MENU 重进就看不到新包列表。
  - **三项彻底修复**：
    1. 新增 [patch_zvc_kmod_cap32.py](../src/mods/a7c_look/patch_zvc_kmod_cap32.py)：强校验上游 `zvc_fl4.ko` SHA-256 与 `.text+0x0bd0..0x0bd8` 指令序列，仅修 1 字节常量 `0x07 → 0x1F` 生成 `out/zvc_fl4_cap32.ko`（SHA-256 `deea00b5d04a...`），将单次开机热替换上限安全放宽至 **32 次**（最坏仅占 ~4–7 MB，零指针风险）。
    2. 修复 `mlv2` `core.c`（重编 `core.bin`，`20,360 B`）：`reload_mod()` 在目标 mod 为 `OFF` 时原地重新 `parse_mod()` 刷新 SMNU 菜单项，保留 disabled 状态与合法 `sub_vals`。
    3. 修复 [a7c_look_pack.c](../src/mods/a7c_look/a7c_look_pack.c)（重编 `A7CLookPack.mod`，`8,172 B`）：保留 `hot_swap` 真实错误码不被 `-16` 覆盖；若触发 `-28` 上限，自动将所选包缓存至 `/setting/a7c_enhance/looks.bin`（下次开机自动生效，且不破坏运行中 `state.bin`），并在 `A7C Look Pack` 菜单中将该项刷新为 `Reboot->包名`。
    4. 更新 [deploy_a7c_enhance.py](../src/deploy_a7c_enhance.py)：`--mode update-bootd` 同步支持热更 `core.bin` + `zvc_fl4.ko`（锁定 `cap32` SHA-256）+ `a7c_bootd_arm` + `A7CLookPack/Tune.mod`。
- **[验证与实机闭环验收]**：
  - 全套 Unicorn 离线回归全部 `PASS`（`test_a7clook_mods_unicorn.py`、`test_mlv2_a7c_guard_unicorn.py`、官方 `test_mlv2_a7c_unicorn.py`、`test_a7c_bootd_unicorn.py`，以及新增的 32 次连续热切 + 第 33 次 `-28` 兜底 + OFF 状态原地刷新回归测试）。
  - 通过 `deploy_a7c_enhance.py --mode update-bootd --confirm-flash` 完成实机逐字节校验部署（审计日志 `backups/deploy_update-bootd_20261210_224916.json`），冷重启后实机闭环验收通过，代码已推送 `origin/main`（commit `c2a8209`）。
  - **实践规范落盘**：主力日常包推荐尽量塞满 14 款（包内切换 0 配额消耗、毫秒级瞬切）；专题/实验包按需分包，单次开机 32 次配额充足；日常高频调试优先使用 `--mode ram`（零 Flash 写入）。
