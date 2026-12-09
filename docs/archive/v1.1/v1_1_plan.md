# `a7c_Enhance` v1.1 升级计划与真机 SD 卡实测结论

> **文档状态**：v1.1 正式版「4 插件解耦架构」离线开发与全量仿真已完成（Steps 1.1-A / 1.1-B / 1.1-D ✅，待真机热更与 Step 1.1-C 实拍）
> **最新构建产物**：`out/A7CLookPick.mod`（1,956 B）、`out/A7CLookPack.mod`（7,692 B，独立 SD `/ZVC/` 多包热切换器，`RLC1` 仅重定位 `libInfraFsys.so`）、`out/A7CLookTune.mod`（2,348 B，纯 6 轴微调，零重定位）、`out/boot/a7c_bootd_arm`（13,168 B，零冗余开机 SD 轮询）

---

## 一、2026-12-08 真机排障核心结论（实证铁律，v1.1 严禁踩重复坑）

在引入哈苏 HNCS 外部 LUT 并使用 64 GB exFAT SD 卡实测 `/ZVC/` 热导入时，通过只读提取真机 `/tmp_bt/a7c_boot.log`、`/tmp_bt/mods/mod_loader.log` 与 `dmesg`，最终实锤了 **3 条关键底层硬件事实**：

### 1. `/dev/mmca10p1` 在 α7C 根文件系统里根本不存在
- `/proc/partitions` 里内核把 SD 卡显示为 `mmca10 (250:10)` / `mmca10p1 (250:11)`；
- 但 α7C 静态 `/dev/` 目录里实际节点名称是 **`/dev/mmca` (`250:10`)** 与 **`/dev/mmca1` (`250:11`)**（`/dev/mmca10p1` 返回 `-ENOENT`）。

### 2. 32 位 ARM Linux 3.0.27 打开 ≥ 2 GiB 块设备必须带 `O_LARGEFILE (0x20000)`
- 不带 `O_LARGEFILE` 打开 64 GB / 128 GB SD 卡块设备会被内核直接拒掉（`-EOVERFLOW`）。现已在 [a7c_zvc_abi.h](../src/mods/a7c_look/a7c_zvc_abi.h) 补齐 `A7C_O_LARGEFILE (0400000L)` 与 Unicorn 硬门禁。

### 3. 【最核心架构结论】α7C 取景期间 Linux 侧裸读 `/dev/mmca1` 不可行！
真机实时 `dmesg` 实证如下：
```text
[    1.713017] mmc_mmcp_detect_uhs() hw_id:0x0, card_ocr:0xFF8000
[    2.097189]  mmca10: p1
[  148.767988] mmc_hwip_system_off START    <-- 取景态点击 Reload /ZVC 触发 Linux 读 /dev/mmca1
[  149.069211] mmc_hwip_system_off END
[  150.169127] end_request: I/O error, dev mmca10, sector 32768
[  150.169322] Buffer I/O error on device mmca10p1, logical block 0
```
- **原因**：在 α7C（UHS-II SD 控制器）上，正常取景/拍摄期间 SD 硬件控制器由 **索尼 RTOS（`PrFILE` / `libInfraFsys.so`）独占管电源并在空闲时自动断电（`mmc_hwip_system_off`）**；Linux 侧直接裸读 `/dev/mmca1` 会直接报 `Buffer I/O error`（且读整盘 `/dev/mmca` 更会立刻触发 `mmc_hwip_system_off`）。
- **开机时序**：拔电池冷启后 `mmca10: p1` 要到 `t = 2.097 s` 才探测完，早于 `a7c_bootd_arm` 异步后台读卡窗口，因此开机也会回退读取 Flash 缓存 `/setting/a7c_enhance/looks.bin`。
- **正确解法**：在 `im.elf` 进程内运行的插件（`A7CLookTune.mod`）必须通过 **索尼官方 `libInfraFsys.so`**（只读调用 `Fsys_GetMountDrives` / `Fsys_FindFirst` / `Fsys_FindNext` / `Fsys_Open` / `Fsys_Read` / `Fsys_Close`）读取 SD 卡——由索尼 RTOS 自身安全唤醒 SD 控制器并处理 FAT32/exFAT，**0 冲突、0 `I/O error`、100% 兼容 32GB/64GB/128GB 大卡**。

---

## 二、当前机内稳定状态与已备齐资产

### 机内当前可放心日常使用的功能
- 保 WBI ~1 秒瞬启、断电/换电池自动恢复上次滤镜；
- 14 款 α7C 实机标定日常滤镜、`A7CLookTune` 6 轴微调与一键复位、`PerfFix` 60fps 菜单；
- `a7c_bootd_arm` 已内置 **动态滤镜真名同步**（以后只要 `/setting/a7c_enhance/looks.bin` 换成任意新包，开机菜单自动显示真实滤镜名和槽位数）；
- **v1.1 上线前唯一注意**：平时不要点 `A7C Look Tune` 第 7 行 `SD /ZVC Pack → Reload /ZVC`（点了也不伤机，只会静默跳过）。

### 已经提前完成的 v1.1 前置资产（全部通过离线/Unicorn 回归）
1. **α7C 实机标定外部 `.cube`/`.dcp` 转换引擎（100% MIT）**：
   - [calibrated_fitter.py](../src/colorlab/calibrated_fitter.py)：支持 `display` 域（sRGB→sRGB）与 `pre-gamma` 域（α7C 实测 pre-gamma 场景线性，避免二次叠加 RAW/Log 曲线，支持自动中灰 EV 对齐与灰阶中性锁）；
   - [cli.py](../src/colorlab/cli.py)：已支持 `--calib docs/a7c_fw200_calibration.json --domain {display,pre-gamma} --auto-ev`。
2. **4 款实测高精度哈苏 HNCS 候选包（已验证精度 `0.56–2.04 ΔE00`）**：
   - 开源源文件位于 `refs/hncs/`（MIT `ThomasHMD/hncs-lightroom-profile` v2.2 + Apache-2.0 `shenmintao/V-Log-Alchemy` v1.4 Phocus 4.0.1 X2D 逆向 65³ LUT）；
   - 生成脚本 [build_hncs_test_pack.py](../src/colorlab/build_hncs_test_pack.py)，产物 `out/hncs_test.bin`（4 槽：`HNCS Clean` / `HNCS X2D2 DCP` / `Phocus X2D Std` / `Phocus X2D Nat`）与定量报告 `out/hncs_test_report.json`。
3. **`libInfraFsys.so` 7 个官方只读接口地址已全部解析落盘**：
   - 见 [a7c_fw200_symbols.json](a7c_fw200_symbols.json) `infra_fsys` 段（`Fsys_Open`、`Fsys_Read`、`Fsys_Close`、`Fsys_FindFirst`、`Fsys_FindNext`、`Fsys_GetMountDrives`、`Fsys_Stat`）。

---

## 三、v1.1 升级路线图（按步推进，每步独立过离线仿真）

### Step 1.1-A：离线反汇编验证 `libInfraFsys.so` 只读调用约定（0 实机风险）— ✅ 已完成
- **独立验证报告**：[v1_1_infra_fsys_abi.md](v1_1_infra_fsys_abi.md)（直接在 Unicorn 中加载并执行本地提取的真机 `fw_extract/ilce7c-fw200/usr/lib/libInfraFsys.so` ELF 对合成 FAT32 磁盘做真实挂载与读写验证）。
- **关键实证发现（避免真机踩大坑）**：
  - `Fsys_GetMountDrives(void)` **无出参**，直接在 `r0` 返回 26 位挂载盘符掩码（`bit 0 = 'A'`）；
  - `Fsys_FindFirst("A:/ZVC/*", 0x80, fb[2112])` + `Fsys_FindNext(fb)` 在 ILCE-7C FW 2.00（Family B）上返回完整长文件名（`*(const char **)fb`），同时 FAT32 短名别名位于 `fb + 0x4a2`，无 `FindClose`；
  - **【核心 8.3 铁律】**：`Fsys_Open(path, &h, 1)` 内部 `fsys_CreatePathInfo()` **严格要求 8.3 文件名**（文件名主干 `1..8` 字符、无空格 + `.bin`），超过 8 字符（如 `hncs_test.bin`、`a7c_daily_14.bin`）会直接返回 `0x80000041`！
    - FAT32 卡上由 `a7c_fsys_ro.h` 自动回退读取 `fb + 0x4a2` 短名别名（支持任意长文件名）；
    - **64 GB / 128 GB exFAT 卡上没有 8.3 短别名，因此放入 `/ZVC/` 的包名必须为 8.3 格式**（例如 `01_daily.bin`、`02_hncs.bin`、`03_film.bin`）。

### Step 1.1-B：v1.1 正式版「4 插件职责解耦」架构 — ✅ 已完成（离线 + 真实 `libInfraFsys.so` 联合仿真 100% PASS）
- **Tab 7 (`Mods`) 第 1 页 4 插件职责划分**（单页 6 项，全在第 1 页一眼直达）：
  1. **`A7C Look`（[a7c_look_pick.c](../src/mods/a7c_look/a7c_look_pick.c)，1,956 B）**：单选切换当前包内的 `1..14` 款滤镜，动态显示真实滤镜名，零重定位；
  2. **`A7C Look Pack`（[a7c_look_pack.c](../src/mods/a7c_look/a7c_look_pack.c)，7,692 B，独立新插件）**：
     - 经 `RLC1`（构建期硬校验仅含 `libInfraFsys.so`，5 个字面量槽位，`--bss 49152`）只读扫描 SD `/ZVC/`；
     - 单选列表共 15 项（16 行含 `< Back`）：`Keep Current` + **`Scan /ZVC List`** + 最多 **13 个包**（`13 × 14 = 182` 款滤镜，建议保持「`01_daily.bin` 跨品牌主力 14 槽 + `02_hncs.bin` 哈苏专题 + 后续按需新增专题包」）；
     - 点击 **`Scan /ZVC List`**：零 Flash 写入，只读扫描 SD `/ZVC/` 后实时将包列表刷新成真实文件名（如 `01_daily`、`02_hncs`），并通过 `SMNU` FNV-1a 校验和差分守卫实现 **100% 幂等（0 重载循环）**；
     - 选中任意包：立即热切 `zvc_fl4.ko`（失败冷载兜底）、原子缓存 `/setting/a7c_enhance/looks.bin`、越界槽位钳位至槽位 1、动态重建 `/tmp_bt/mods/A7CLookPick.mod` 真名（1↔3 块自由升降）并触发 `/tmp_bt/mlv2/reload`，同步写纯 RAM 诊断日志 `/tmp_bt/a7c_fsys.log`；
  3. **`A7C Look Tune`（[a7c_look_tune.c](../src/mods/a7c_look/a7c_look_tune.c)，2,348 B）**：**纯 6 轴实时微调**（已移除 `SD /ZVC Pack` 与存在 UI 不同步的 `Reset Tune`；`Mod Status → OFF` 即干净复位中性且 UI 100% 同步；零 `RLC1`、`--bss 32`）；
  4. **`PerfFix`（`PerfFix_a7c_fw200.mod`，1,128 B）**：60fps 菜单加速。
- **共享基础设施**：[a7c_fsys_ro.h](../src/mods/a7c_look/a7c_fsys_ro.h)（`list` + `read` 分离、FAT32 8.3 别名回退、exFAT 非 8.3 自动跳过）与 [a7c_pick_sync.h](../src/mods/a7c_look/a7c_pick_sync.h)（通用 SMOD v2 单选 `SMNU` 同步器，自动跳过可选 `RLC1` 表并支持幂等校验和差分）。
- **联合仿真实证**：[test_a7clook_mods_unicorn.py](../tests/test_a7clook_mods_unicorn.py) 直接把编出的 `out/A7CLookPack.mod`（以 `+0x1cb5b000` 偏移重定位）与**索尼真实提取的 `libInfraFsys.so` ELF** 联合跑通 `Scan /ZVC List`（刷出真实包名 `['01_daily', '02_hncs_test']` + 二次幂等无循环）及 `Pack 2 (4 槽 HNCS)` ↔ `Pack 1 (14 槽日常)` 往返热切，`mutex_balance == 0`、`card_writes == 0`、`RESULT PASS 0`。

### Step 1.1-C：v1.1 真机热更、SD 8.3 多包实测与哈苏 HNCS 实拍定版 — ⏳ 待真机执行
- **刷入前 SD 卡准备（关键：exFAT 必须使用 8.3 文件名！）**：
  - 将 `out/a7c_daily_14.bin` 拷入 SD 卡为 `E:\ZVC\01_daily.bin`（**Pack 1**，14 款跨品牌主力日常包）
  - 将 `out/hncs_test.bin` 拷入 SD 卡为 `E:\ZVC\02_hncs.bin`（**Pack 2**，4 款哈苏 HNCS 专题包；删掉或改名此前 9 字符的 `hncs_test.bin`！）
- **一键热更机身（自动上传 `a7c_bootd_arm` + `A7CLookPack.mod` + 精简版 `A7CLookTune.mod`，不动 WBI / `looks.bin` / `ld.so.preload`）**：
  ```powershell
  .\.venv\Scripts\python.exe -B src/deploy_a7c_enhance.py --mode update-bootd --confirm-flash
  ```
  刷入完成后**拔 USB、拔电池 ≥ 30 秒**冷启，进入 `Mods → A7C Look Pack` 实测 `Scan /ZVC List` 刷出真实包名并切换 `02_hncs` ↔ `01_daily`，按 4 组场景（日光人像、户外绿植、蓝天高光、室内暖光，`RAW+JPG`）完成哈苏验色定版。

### Step 1.1-D：移除 `a7c_bootd_arm` 开机多余的 0.4 秒裸块轮询 & 同步暂存 4 插件 — ✅ 已完成
- [a7c_bootd.c](../src/boot/a7c_bootd.c) 已复用共享 `a7c_pick_sync.h`、移除无意义的 `5×100 ms` `/dev/mmca1` 重试，开机直读 `/setting/a7c_enhance/looks.bin` 并自动暂存全部 4 个插件（`PerfFix`、`A7CLookPick`、`A7CLookPack`、`A7CLookTune`），保留单次非阻塞 `/A7C_OFF` 硬件急停检测。产物 **13,168 B**，[test_a7c_bootd_unicorn.py](../tests/test_a7c_bootd_unicorn.py) **8/8 PASS**。

---

## 四、常用命令速查（v1.1 外部滤镜转换）

```powershell
# 1. 显示域 sRGB -> sRGB LUT（面向直出 Rec.709 / sRGB 的 .cube）
.\.venv\Scripts\python.exe -B -m src.colorlab.cli fit `
  --calib docs/a7c_fw200_calibration.json --domain display `
  -o out/my_look.bin "path/to/look.cube::My Look"

# 2. 场景线性 RAW .dcp 或 Log->sRGB .cube（跳过索尼 ST 曲线，自动对齐中灰 0.50）
.\.venv\Scripts\python.exe -B -m src.colorlab.cli fit `
  --calib docs/a7c_fw200_calibration.json --domain pre-gamma --in-space vlog --auto-ev `
  -o out/my_phocus.bin "path/to/log_to_srgb.cube::Phocus Look"

# 3. 重编 4 槽哈苏 HNCS 测试包
.\.venv\Scripts\python.exe -B src/colorlab/build_hncs_test_pack.py
```
