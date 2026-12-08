# `a7c_Enhance` 项目进度追踪日志

> 实时记录每个阶段的完成状态、核心技术发现、意外点与方案调整。

---

## 总览看板

| 阶段 | 状态 | 完成度 | 关键产物 / 备注 |
| --- | --- | --- | --- |
| **Phase 0：调研与全量只读备份** | ✅ 已完成 | 100% | 7 个参考/上游仓深度审计；α7C FW 2.00 双遍验真 1.86 GiB eMMC 备份 + 11 个 FW 系统库离线提取；纯 RAM `beta` 与 `v0.3` 实拍 A/B 验收 |
| **Step 1：WBI 唤醒链离线摸底** | ✅ 已完成 | 100% | [step1_boot_chain_audit.md](step1_boot_chain_audit.md) — 实证保留 WBI 时唯一自动 `execve()` 为蓝牙 `startBTCore.sh`，已锁定「保 WBI 1s 瞬启 + 蓝牙触发 + <1s 点火后加载」 |
| **Step 2：`a7c-colorlab` 色彩引擎** | ✅ 已完成 | 100% | `src/colorlab/`（全 MIT）+ [test_colorlab.py](../tests/test_colorlab.py) **6/6 PASS**；实证 α7C `av-cam.bin + 0x926922` 405 节点置换表；ΔE00 较旧打包器降低 **21×–36×**；生成 `out/a7c_probe9.bin` |
| **Step 3：开源 `mlv2` + 60fps `PerfFix` + `MenuTouchFull`** | ✅ 主干完成 | 85% | **全部核心依赖已本机编通并通过 Unicorn 仿真**：MIT `mlv2`（Core 39/39 + Guard 19/19 全 PASS）+ 60fps `PerfFix_a7c_fw200.mod`（全 PASS）；`MenuTouchFull` 为完全独立的附加插件，后续随时可补 |
| **Step 4：旗舰 `A7CLook` + 极速 SD-Boot** | ✅ 离线验收完成 | 100% | **全套 MIT 开源编通并通过 Unicorn 仿真**：`A7CLookPick.mod`（1,692 B，单选一键直返取景）+ `A7CLookTune.mod`（6,624 B，6 轴实时微调 + 零挂载只读 FAT32/exFAT `/ZVC/` 热导入）+ `a7c_preload.so`（2,036 B，零 libc 挂钩 `bsa_server`）+ `a7c_bootd_arm`（12,016 B，自动恢复上次滤镜 + `boot.guard` + `/A7C_OFF`） |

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
