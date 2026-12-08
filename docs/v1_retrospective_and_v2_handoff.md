# `a7c_Enhance` V1.0 完整复盘与 V2.0 交接手册

> **用途**：供后续新对话 / V2.0 开发快速接手，阅读本文件 + [docs/PROGRESS.md](PROGRESS.md) 即可完整掌握目标硬件基线、机内当前状态、已踩坑的底层约束、一键构建/仿真/部署命令与 V2.0 路线图，无需翻阅冗长历史上下文。
> **当前版本**：**V1.0 正式交付版**（实机验收 100% PASS，提交基准 `80ae37a`）
> **目标机身**：Sony α7C 一代（`ILCE-7C`），固件 **Ver. 2.00**（`/version.txt == 39119_05.2021111501`），Linux `3.0.27_nl-rt106+ SMP preempt mod_unload ARMv7`，Cortex-A5 (`VFPv3-D16`, `softfp`, **无 NEON**)，`glibc 2.11.2`。

---

## 一、V1.0 交付成果与相机当前真实状态

### 1. 已实现核心能力（真机实测全部通过）
1. **保原厂 WBI ~1 秒瞬启的脱机自启（SD-Boot）**：
   - 严守红线：**0 字节触碰** WBI 分区（`nflasha5` = 60 MiB）、`/usr`、`/system`、`/`、内核与 Bootloader；
   - 正常开机 ~1.0–1.3 秒即可对焦快门拍摄（与原厂 WBI 瞬启体感一致）。
2. **断电/换电池自动恢复上次滤镜 + 菜单状态同步**：
   - 关机或拔电池彻底断电重开后，`a7c_bootd_arm` 自动加载 `zvc_fl4.ko`、上传 14 款 α7C 原生标定滤镜并恢复 `/setting/a7c_enhance/state.bin` 记录的滤镜与 6 轴微调；
   - 自动将当前生效槽位同步写入内存副本 `/tmp_bt/mods/A7CLookPick.mod`（置 `SMOD_V2_FLAG_AUTO_ON` + `default_val` 并重算 `SMNU` FNV-1a），打开 `Mods` 直接高亮当前滤镜并可一键切回 `Original (OFF)`。
3. **三代机硬件级自定义色彩直出 + 0 延迟监看 + 14-bit 无损 ARW**：
   - `A7CLookPick.mod`（15 槽原生单选列表：原厂 + 14 款日常滤镜，EVF / 实体方向键 / 前后拨轮盲操，选完半按快门直入拍摄）；
   - `A7CLookTune.mod`（8 行原生子菜单：强度/对比/饱和/高光/阴影/褪色 6 轴 `<1 ms` 实时微调 + 零挂载只读 FAT32/exFAT `/ZVC/*.bin` 热导入 + 一键复位）；
   - `PerfFix_a7c_fw200.mod`（60fps 菜单流畅度加速，7/7 原厂 Hook 精确还原）；
   - 开启 `RAW+JPG` 时，直出 JPG 与 EVF/LCD/标准视频同步生效，`.ARW` 原始传感器数据 100% 无损。
4. **实机 10 帧三脚架闭环差分 ISP 标定**：
   - 4 级 BIONZ X 硬件管线实测验证精度达到 **`0.53–0.58 ΔE00`**，纯硬件黑白 `P8` 残余色度 **`0.00000`**；
   - 专属硬件模型已永久落盘至 [docs/a7c_fw200_calibration.json](a7c_fw200_calibration.json)，据此原生重拟合 14 款日常 MIT 滤镜（`Fuji ClassicChr`、`Ricoh GR Pos`、`Leica M9 Std` 实拍明度误差 `< 0.04 EV`，灰阶偏色 `< 0.009`）。
5. **全链路离线仿真与三重安全防线**：
   - **6 套全自动化离线 / ARMv7 Unicorn 测试套件**（100% PASS）；
   - **`boot.guard`** 2 次异常自动熔断旁路 + **SD 卡 `/A7C_OFF`** 物理急停开关 + **`--mode uninstall-sdboot`** 一键清零恢复出厂；
   - 双遍校验全量原始 eMMC 备份存档于本地忽略目录 `backups/ilce7c-fw200-20261208-094715/`。

### 2. 相机当前已固化文件清单（总计 ~148 KiB Flash + 36 B Preload）

| 机内路径 | 大小 | SHA-256 (前 12 位) | 说明 |
| --- | ---: | --- | --- |
| `/etc/ld.so.preload` | 36 B | `aa32cfedc9be` | 内容仅一行：`/setting/a7c_enhance/a7c_preload.so` |
| `/setting/a7c_enhance/a7c_preload.so` | 2,036 B | `eebb688536f7` | 零 `libc` 预加载触发器，仅命中 `/usr/bin/bsa_server` 双 fork |
| `/setting/a7c_enhance/a7c_bootd_arm` | 13,748 B | `a2d653eb73ab` | 静态 ARMv7 musl 极速自启守卫（含内存 UI 槽位同步） |
| `/setting/a7c_enhance/mlv2_guard_arm` | 59,832 B | `fcba9a25c7af` | MIT 开源 `mlv2` 原子注入器（23 处重定位 + 字节校验） |
| `/setting/a7c_enhance/mlv2.req` | 1,512 B | `7c6884109a6e` | ILCE-7C FW 2.00 shim 请求包 |
| `/setting/a7c_enhance/core.bin` | 20,208 B | `eea91ea61efd` | MIT `mlv2` 核心（`MLV2_FLUSH_CPU_MASK=0x3`） |
| `/setting/a7c_enhance/PerfFix_a7c_fw200.mod` | 1,128 B | `60d4f155169b` | MIT 60fps 菜单插件 |
| `/setting/a7c_enhance/A7CLookPick.mod` | 1,956 B | `3c2cc27e9879` | MIT 15 槽原生单选滤镜器 |
| `/setting/a7c_enhance/A7CLookTune.mod` | 7,112 B | `2b5cb68e4d80` | MIT 6 轴微调 + 零挂载 SD `/ZVC/` 热导入 |
| `/setting/a7c_enhance/looks.bin` | 30,208 B | `573ae839d998` | MIT 14 款 α7C 实机标定 `ZVLOOK01` v1 滤镜包 |
| `/setting/a7c_enhance/zvc_fl4.ko` | 14,252 B | `cc8bc5de7c0d` | α7C FW 2.00 验证版内核 ISP 驱动（唯一待 V2.0 自编的预编译模块） |
| `/setting/a7c_enhance/state.bin` | 32 B | 运行时动态 | 原子保存当前滤镜槽位、6 轴微调与包 CRC32 |
| `/setting/a7c_enhance/boot.guard` | 12 B | 运行时动态 | 2 次失败熔断计数器（正常启动完成自动清零为 0） |

---

## 二、已踩坑的核心底层事实与硬性红线（V2.0 必读！）

> 以下每一条都是 V1.0 真机或 Unicorn 仿真中用血泪经验实证出来的，V2.0 严禁重蹈覆辙：

1. **存储与挂载红线**：
   - `/tmp` 与 `/etc` 共享 **eMMC 持久化分区 `/dev/nflasha10`**——往 `/tmp` 写东西会落盘！真正纯内存盘只有 **`/tmp_bt`（1 MiB tmpfs）**，且仅在蓝牙开启、飞行模式关闭时由蓝牙服务挂载。
   - **严禁在 Linux 侧对 `/dev/mmca10p1`（SD 卡）执行 `mount -o rw`**：索尼 RTOS 同时独占写卡，Linux 挂载写会直接损坏 FAT32/exFAT 文件系统！所有 SD 卡读取必须走只读块解析（见 [a7c_sd_ro.h](../src/mods/a7c_look/a7c_sd_ro.h)）或 `libInfraFsys.so`。
2. **WBI 唤醒链不可变事实**（见 [step1_boot_chain_audit.md](step1_boot_chain_audit.md)）：
   - 保留 WBI（`warm.mode=2`）且不改 `/usr` 与内核时，正常开机唯一自动 `execve()` 的外部进程是 `libBTUtils.so` → `/usr/bin/startBTCore.sh` → `/usr/bin/bsa_server`。因此日常必须保持 **蓝牙 = 开、飞行模式 = 关**。
3. **ARMv7 Cortex-A5 与 `ziglang 0.17.1` 编译铁律**：
   - 目标 CPU **无 NEON**，所有编进相机的二进制（`.mod`/`.so`/静态 ELF）必须强制带 `-mcpu=cortex_a5 -mfloat-abi=softfp -Xclang -target-feature -Xclang -neon`；Thumb SMOD v2 还必须带 `-Xclang -target-feature -Xclang +no-movt`、`MLV2_FLUSH_CPU_MASK=0x3`（避免 α7C CPU 2/3 亲和性死锁）。
   - **SMOD v2 无 `.got` 陷阱**：`mod_v2.ld` 丢弃 `.got*`，Clang `-fpie` 对 `extern` 符号默认会生成 `.got` 引用导致运行崩溃；凡引用 `__smod_bss[]` 必须同时加 `__attribute__((visibility("hidden")))` 与 `-fdirect-access-external-data`，且 freestanding 代码严禁出现非 2 次幂整数除法（会引入 `__aeabi_uidiv`）。
   - **`RLC1` 重定位基准陷阱**：`src/mods/reference_layout_ilce7c_fw200.txt` 必须过滤掉 `/dev/mem` 宽映射行（仅保留 `.so` 行），否则 `pack_mod_v2.py` 会把 `libObj.so` 误标成 `mem`。
   - **Windows 沙箱提示**：`zig cc` 在 Windows 沙箱内做原子重命名会报 `Unexpected`，编译脚本需沙箱外运行；而全部 Python 与 Unicorn 测试均可在标准沙箱内秒跑。
   - **`zig/musl` `SYS_readv (145)` 提示**：静态 musl `fread()` 调用 `SYS_readv`（145）而非 glibc `SYS_read`（3），Unicorn 仿真器需使用 [test_mlv2_a7c_guard_unicorn.py](../tests/test_mlv2_a7c_guard_unicorn.py) 转发桩。
4. **BIONZ X 4 级硬件色彩实证参数**：
   - `av-cam.bin + 0x926922` 精确命中 405 节点逻辑→物理网格置换表；
   - 打包格式严格为 `((dY & 0x7F) << 16) | ((dCb & 0x7F) << 8) | (dCr & 0x7F)`，实测 `dY+16 = 0.06275`（严格 `16/255`）；
   - 索尼原厂 96 点 `TRUE_SONY_GAMMA` 在索引 **79** 处饱和到 `1023`（`g[48] = 640`，非均匀到 95）；
   - `ZVLOOK01` v2 `coef24[:8]` 转 v1 `coef8` 的精确基准偏移是 **`REFERENCE_T = [-32, -32, -32, -32, +128, +128, +128, +128]`**；
   - **α7C vs ZV-E10 饱和度差异根因**：α7C 原厂 `ST` 实测矩阵 `[1203,-360,93, 0,1169,-234, -219,-46,1249]`、色度增益均值 `88.0`（远高于 ZV-E10 的 `64.0`），直接把 ZV-E10 配方搬到 α7C 会掉到 `~0.67×` 饱和度——所有新滤镜应优先通过 `docs/a7c_fw200_calibration.json` 闭环拟合。
5. **USB 工程模式退出铁律**：
   - 每次通过 USB 工程模式（`054C:0336`，包括 `check` / `ram` / `install-sdboot` / `update-bootd`）操作完相机后，**拔线后务必拔电池 ≥30 秒冷启一次**，否则索尼原厂固件可能滞留在工程模式退出态（表现为屏幕黑屏或关机背光不灭）。日常正常拍摄不进工程模式则完全不会遇到。
6. **许可证红线**：
   - 本仓库 `src/`、`tests/`、`docs/` 坚持 **100% Clean-Room MIT**，严禁从 `refs/` 中 PolyForm Noncommercial 项目（`sony-a7c-open-plugin`、`a7c-look-picker`、`A6400-Extra-Menu`）复制代码或拆解闭源二进制；未来若自研 Linux 内核模块 `.ko`，应单独划分子目录按 GPL-2.0/3.0 隔离。

---

## 三、代码地图与一键命令速查表

### 核心文件索引
- **色彩科学与标定引擎 (`src/colorlab/`)**：
  - `color_math.py`（CIEDE2000 + 17 种色彩空间）、`bionz_x_model.py`（4 级硬件模型）、`lut_io.py`（`.cube`/离线 `.dcp`/`ZVLOOK01` v1&v2/配套 Lightroom `.dcp` 导出）、`fitter.py`（CIEDE2000 + FISTA 3D Laplacian 拟合器）
  - `probe_pack.py`（9 槽硬件探针包生成器）、`gen_calib_chart.py`（140 色块标定图）、`calibrate_a7c.py`（10 帧差分标定求解器）、`refit_daily_a7c.py`（基于 `a7c_fw200_calibration.json` 原生重拟合 14 款日常包）
- **机内插件与引导壳**：
  - `src/mods/mlv2_a7c/build_mlv2_a7c.py` — 构建 MIT `core.bin` / `mlv2.req` / `mlv2_guard_arm`
  - `src/mods/perf_fix_a7c/` — 60fps 菜单插件 `PerfFix_a7c_fw200.mod`
  - `src/mods/a7c_look/` — `a7c_zvc_abi.h`、`a7c_sd_ro.h`、`a7c_look_pick.c`、`a7c_look_tune.c`、`build_a7c_look.py`
  - `src/boot/` — `a7c_preload.c`、`a7c_bootd.c`、`build_a7c_boot.py`
- **真机通信、备份与部署**：
  - `src/a7c_inspect.py`、`src/a7c_backup.py`、`src/audit_boot_chain.py`、`src/resolve_a7c_fw200_symbols.py`
  - `src/deploy_a7c_enhance.py` — 统一 5 模式运维工具（`check` / `ram` / `install-sdboot` / `update-bootd` / `uninstall-sdboot`）

### 一键常用命令（Windows PowerShell，项目根目录执行）

```powershell
# 1. 全套构建（需在 Windows 本机/沙箱外运行 ziglang）
.\.venv\Scripts\python.exe -B src/mods/mlv2_a7c/build_mlv2_a7c.py
.\.venv\Scripts\python.exe -B src/mods/perf_fix_a7c/build_perf_fix_a7c.py
.\.venv\Scripts\python.exe -B src/colorlab/refit_daily_a7c.py
.\.venv\Scripts\python.exe -B src/mods/a7c_look/build_a7c_look.py
.\.venv\Scripts\python.exe -B src/boot/build_a7c_boot.py

# 2. 全量 6 套离线 / Unicorn 回归测试（全部秒跑）
.\.venv\Scripts\python.exe -B tests/test_colorlab.py
.\.venv\Scripts\python.exe -B tests/test_perffix_a7c_unicorn.py
.\.venv\Scripts\python.exe -B refs/bionz-x-research/tools/native_camera/mlv2/test_mlv2_a7c_unicorn.py out/mlv2_a7c_fw200 fw_extract/ilce7c-fw200/usr/lib
.\.venv\Scripts\python.exe -B tests/test_mlv2_a7c_guard_unicorn.py
.\.venv\Scripts\python.exe -B tests/test_a7clook_mods_unicorn.py
.\.venv\Scripts\python.exe -B tests/test_a7c_bootd_unicorn.py

# 3. 真机运维（Mass Storage + 蓝牙开 + Zadig libusb-win32 已绑好）
.\.venv\Scripts\python.exe -B src/deploy_a7c_enhance.py --mode check
.\.venv\Scripts\python.exe -B src/deploy_a7c_enhance.py --mode ram
.\.venv\Scripts\python.exe -B src/deploy_a7c_enhance.py --mode update-bootd --confirm-flash
.\.venv\Scripts\python.exe -B src/deploy_a7c_enhance.py --mode install-sdboot --confirm-flash
.\.venv\Scripts\python.exe -B src/deploy_a7c_enhance.py --mode uninstall-sdboot
```

---

## 四、V2.0 后续开发路线图（按投入产出比排序）

新对话开启时，直接指定以下任意模块即可低成本无缝续接：

| 优先级 | 代号 | 目标与具体工作项 |
| --- | --- | --- |
| **P0** | **V2.0-A：`.cube` / `.dcp` / HNCS 一键适配 CLI** | 把 `docs/a7c_fw200_calibration.json` 接入 `src/colorlab/cli.py`，支持一条命令把任意外部 `.cube` / `.dcp`（含哈苏 HNCS、胶片预设）精准拟合为 α7C 原生 `ZVLOOK01` `.bin` + 配套 Lightroom `.dcp`，直接拷入 SD 卡 `/ZVC/` 免刷机热用。 |
| **P0** | **V2.0-B：动态滤镜名同步（`a7c_bootd_arm`）** | 目前 `A7CLookPick.mod` 的 14 个菜单名称在编译期静态打包；在 `a7c_bootd_arm` 的 `stage_look_pick_mod()` 中直接从当前激活的 `looks.bin`（或 SD `/ZVC/*.bin`）读取真实 UTF-8/ASCII 槽位名写入内存盘 `A7CLookPick.mod` 的 `SMNU` 表并重算 FNV-1a，实现**SD 卡换任意自定义包，菜单自动显示新包里的滤镜名**，彻底告别电脑重编 `.mod`！ |
| **P1** | **V2.0-C：全菜单触控 `MenuTouchFull_a7c_fw200.mod`** | 核验 [a7c_fw200_symbols.json](a7c_fw200_symbols.json) 中剩余 9 处待确认 `MTF.*` 偏移（`viewUnified2.so` 弹窗控制函数），基于 MIT `bionz-x-research` 编通并 Unicorn 验通开源版全菜单触控插件，直接丢进 `/setting/a7c_enhance/` 即可与现有插件共存。 |
| **P1** | **V2.0-D：全开源自编 α7C `zvc_fl4.ko`（解锁 24 项动态色度）** | 基于 MIT `refs/ZV-E10-Custom-LUT/src/fl4_kmod/` 与本地 `fw_extract/ilce7c-fw200/system/av-cam.bin` 定位 α7C 内核 5 处 Hook 偏移，自编开源 `.ko`，彻底移除最后一个预编译二进制，并解锁 `coef24` 三亮度段动态色度（进一步压低高光/暗部色偏）。 |
| **P2** | **V2.0-E：ModsUI 可视化侧栏 / 快捷键呼出** | 利用已精确定位的 `InfraInput::SendAttachEvent`（`0x008b8c2c`），在 `mlv2` 的 `MlUiApi` 上开发轻量级自定义键一键呼出浮层（兼顾取景无遮挡预览与实体拨轮切换）。 |
| **P2** | **V2.0-F：RP2040 Pico α7C 裸机救砖固件验证** | 从已备份的 `nflashaB0.raw` EXBL 偏移 `0x200` 提取 α7C 专属 BootROM 解锁码 `V`，在本地构建 α7C 专属裸机 Fastboot 恢复方案作为终极兜底。 |
