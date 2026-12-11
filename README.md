# A7C-LookLab

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Camera](https://img.shields.io/badge/Camera-Sony%20ILCE--7C%20FW%202.00-black.svg)](docs/current_baseline.md)
[![Calibration](https://img.shields.io/badge/ISP%20Calibration-0.23--0.55%20%CE%94E00-brightgreen.svg)](docs/a7c_fw200_calibration.json)

**Sony α7C 一代（`ILCE-7C`, FW 2.00）全开源 MIT 硬件级色彩直出、实机完整 ISP/CMOS 标定与离线 LUT/RAW 色彩实验室（底层机身增强套件代号：`a7c_Enhance`）。**

> **English TL;DR**: Clean-room MIT enhancement suite for **Sony α7C (`ILCE-7C`, FW 2.00)** featuring:
> - **Zero-latency in-camera hardware color looks** (untouched 14-bit ARW, preserves factory ~1s WBI instant-on boot);
> - **Decoupled 4-mod native `Mods` menu** (`A7C Look`, `A7C Look Pack` via Sony `libInfraFsys.so` supporting up to 13 exFAT/FAT32 SD packs = 182 looks, `A7C Look Tune` 6-axis live tuner, and 60fps `PerfFix`);
> - **Empirically verified ILCE-7C FW 2.00 + IMX410 4-stage BIONZ X hardware model (`0.23–0.55 ΔE00`)**, discovering ILCE-7C's clockwise 90° `coef[0..7]` register layout and 9-segment EC gamma axis;
> - **Standalone `.cube`/`.dcp` → `.bin` converter with 6 hardware safety gates** + **single-`.ARW` offline look previewer**.  
> Contributions & cross-camera ports welcome — see [CONTRIBUTING.md](CONTRIBUTING.md)!

![A7C-LookLab v1.2 Hardware Look Showcase](docs/assets/showcase_looks.jpg)

---

## 核心特性（v1.2 实机已验证）

- **保原厂 WBI ~1 秒瞬启**：绝不触碰 WBI（`nflasha5`）、`/usr`、`/system`、`/` 与内核；仅写入 `/setting/a7c_enhance/`（~155 KiB）+ 36 B `/etc/ld.so.preload`。
- **断电/换电池自动恢复上次滤镜**：开机自动加载驱动、恢复上次滤镜与 6 轴微调，并动态同步菜单真实滤镜名与高亮状态。
- **Tab 7 (`Mods`) 4 插件清爽分工（0 延迟取景 + 14-bit 无损 ARW）**：
  - **`A7C Look`**（`A7CLookPick.mod`）：单选切换当前包内 `1..14` 款滤镜，动态显示真实滤镜名，支持 EVF/拨轮盲操；
  - **`A7C Look Pack`**（`A7CLookPack.mod`）：经索尼官方 `libInfraFsys.so` 只读多包热切换（最多 **13 包 = 182 款滤镜**、`Scan /ZVC List` 实时刷包名、兼容 64GB/128GB exFAT 8.3 文件名）；
  - **`A7C Look Tune`**（`A7CLookTune.mod`）：纯粹 6 轴实时硬件微调（关闭 `Mod Status → OFF` 即干净复位中性）；
  - **`PerfFix`**（`PerfFix_a7c_fw200.mod`）：60fps 丝滑菜单加速。
- **v1.2 亚量化噪声级真机标定（`0.23–0.55 ΔE00`，永久固化）**：
  - 全 15 帧三脚架探针 + 14-bit 无压缩 IMX410 RAW 实锤 ILCE-7C FW 2.00 四级硬件方程（顺时针 90° `coef[0..7]`、9 段 Gamma 横轴、中性灰矩阵严格 `row_sum = 1024`），落盘于 [docs/a7c_fw200_calibration.json](docs/a7c_fw200_calibration.json)。
- **100% 独立离线 LUT 转包与单张 `.ARW` 预演**：
  - [convert_lut_pack.py](src/colorlab/convert_lut_pack.py)：一键将 `.cube` / `.dcp` 转为 8.3 `.bin` 包，内置 6 道硬件安全护栏与 `PASS/WARN/FAIL` 质检门禁；
  - [render_pack_preview.py](src/colorlab/render_pack_preview.py)：仅需 1 张标准 ST `.ARW` 即可在电脑上高精度预演全部滤镜实景效果。
- **三重安全防线**：`boot.guard` 2 次异常自动熔断 + SD 卡根目录 `A7C_OFF` 物理急停 + `--mode uninstall-sdboot` 一键卸载回出厂。

---

## 预置滤镜包与实景对比（`packs/`，下载即拷入 SD 卡 `/ZVC/`）

仓库 `packs/` 目录提供 **3 套已通过 ILCE-7C FW 2.00 真机标定与 6 道硬件安全门禁的 8.3 短名 `.bin` 包（共 24 款滤镜）**，可直接拷入 SD 卡 `/ZVC/` 目录使用（注：`.bin` 仅包含面向 ILCE-7C BIONZ X 硬件拟合出的寄存器参数表，不包含任何第三方原始 `.cube`/`.dcp` 源文件）：

### 1. 日常主力跨品牌包 — [`packs/01_daily.bin`](packs/01_daily.bin)（14 款）
包含索尼原厂 `FL / FL2 / FL3 / IN / PT`、富士 `ClassicChr / ClassicNeg / Provia / Reala Ace / Acros B&W`、理光 `GR Pos / Neg`、徕卡 `M9 Std`、柯达 `Portra 400`。

![Daily 14 Looks Comparison](docs/assets/preview_daily_14.jpg)

### 2. 哈苏自然色彩专题包 — [`packs/02_hncs.bin`](packs/02_hncs.bin)（4 款）
包含 `HNCS Clean`、`HNCS X2D2 DCP`、`Phocus X2D Std`、`Phocus X2D Nat`，矩阵行和严格锁死 `[1024, 1024, 1024]`、灰轴零偏色。

![Hasselblad HNCS 4 Looks Comparison](docs/assets/preview_hncs_4.jpg)

### 3. 阿莱电影机色彩专题包 — [`packs/03_arri.bin`](packs/03_arri.bin)（6 款）
基于 `linear-srgb → AWG3/LogC3 & AWG4/LogC4 → BT.1886 Gamma 2.4 → sRGB` 完整电影色彩科学链路，覆盖三代阿莱风格（标准电影反差 + `+0.35 EV` 日常通透 `Bright` 双档位）：`ARRI K1S1`、`ARRI K1S1 Bright`、`ARRI 709`、`ARRI 709 Bright`、`ARRI REVEAL`、`ARRI REVEAL Bright`（全 6 槽 `0.82–1.27 ΔE00`，`[PASS]`）。

![ARRI Cinema 6 Looks Comparison](docs/assets/preview_arri_6.jpg)

---

## 快速开始（Quick Start）

### 1. 仅使用色彩引擎 / 转包 / `.ARW` 预演（零外部仓依赖）

```bash
git clone https://github.com/RichardXXQY/A7C-LookLab.git
cd A7C-LookLab
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 运行色彩引擎全量单测（9/9 PASS）
python tests/test_colorlab.py

# 一键将任意 1..14 个 .cube / .dcp 转为 α7C 8.3 滤镜包
python src/colorlab/convert_lut_pack.py my_luts/ --out out/03_my.bin

# 用单张标准 ST .ARW 在电脑上离线预演效果
python src/colorlab/render_pack_preview.py photo.ARW --packs out/03_my.bin
```

### 2. 完整实机部署教程（Step-by-Step Deployment Guide）

本项目严守 Clean-Room MIT 红线，**不包含**第三方仓库与相机专有二进制。如需自行编译机内 ARMv7 插件并部署到 **Sony α7C 一代（`ILCE-7C`, FW `2.00`）**，请按以下步骤操作：

#### 前置环境与依赖准备
- **本地 `refs/` 外部开源依赖**（放入本地 `.gitignore` 忽略目录 `refs/`）：
  - `refs/sony-pmca-re`（[ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)，USB 通信）
  - `refs/Sony-Mod-Loader`（MIT，构建 `mlv2` 菜单框架与打包 `.mod`）
  - 交叉编译工具：`ziglang`（编译 ARMv7 Cortex-A5 无 NEON 目标）
  - 内核色彩驱动：自备适用于 `ILCE-7C FW 2.00` 的 `zvc_fl4.ko`（放至 `out/zvc_fl4.ko`）
- **Windows USB 驱动**：首次连接相机前，先用 `Zadig` 将相机 USB 接口替换为 `libusb-win32` 驱动（操作完毕后可在设备管理器卸载还原）。

#### 机身端必做设置（极易遗漏！）
1. **必须开启蓝牙**：相机菜单 `网络 → 蓝牙设置 → 蓝牙功能 = 开`（**无需配对手机**，只需保持开关为“开”）。
   > **原因**：本项目死守原厂 WBI（~1 秒瞬启），借助索尼蓝牙守护进程 `bsa_server` 作为唯一零侵入自启触发点；**如果关闭蓝牙，开机将不会拉起 `a7c_bootd` 与第 7 页 `Mods`**。
2. **USB 连接模式**：设为 **`大容量存储 (Mass Storage)`**（刷机期间保持电量充足，建议 > 50%）。
3. **日常直出拍摄设定**：`图片配置文件 (PP) = 关`、`创意风格 = 标准 ST (0/0/0)`、`DRO 动态范围优化 = 关`（避免双重叠加反差；白平衡在前级正常生效）。

#### 5 步标准部署流程

```powershell
# Step 1：只读体检 & 全量 eMMC 备份（首次必做，妥善保存 backups/）
python src/deploy_a7c_enhance.py --mode check
python src/a7c_backup.py

# Step 2：准备 SD 卡滤镜包（exFAT 64GB/128GB 卡必须使用 8.3 短文件名！）
# 在 SD 卡根目录建 /ZVC/，放入如 01_daily.bin、02_hncs.bin（每包 ≤ 14 款，最多 13 包）

# Step 3：纯 RAM 零风险试跑（0 字节写机身 Flash，拔电池即复原，强烈建议先跑）
python src/deploy_a7c_enhance.py --mode ram

# Step 4：确认无误后，固化安装保 WBI 瞬启 SD-Boot
python src/deploy_a7c_enhance.py --mode install-sdboot --confirm-flash

# （后续仅升级插件或守护进程，不动 looks.bin 与 ld.so.preload）
python src/deploy_a7c_enhance.py --mode update-bootd --confirm-flash
```

- **Step 5（刷完冷启 & 首次切包）**：
  1. 终端显示全部回读校验 `OK` 后，**拔掉 USB 线并取出电池 ≥ 30 秒**彻底冷启；
  2. 确认相机 **蓝牙功能 = 开**，开机约 1 秒即进入取景并自动挂载第 7 页 **`Mods`**；
  3. 进 `Mods → A7C Look Pack` 点一次 **`Scan /ZVC List`** 刷出 SD 卡真实包名，选包后切到 **`A7C Look`** 即可直接盲操切换滤镜。

详细硬件原理与更多命令见 👉 **[当前基线手册 (v1.3)](docs/current_baseline.md)** 与 **[LUT 转换与预演手册](docs/lut_conversion_workflow.md)**。

---

## 文档导航（完整索引见 [docs/README.md](docs/README.md)）

| 文档 | 内容说明 |
| :--- | :--- |
| **[当前基线手册 (v1.3)](docs/current_baseline.md)** | **首选入口**：机内架构、实锤硬件参数、永久红线、部署命令与 V2.0 备忘 |
| **[LUT 转换与离线预演手册](docs/lut_conversion_workflow.md)** | **日常高频**：`.cube/.dcp` 一键转包、单张 `.ARW` 离线试片与 8.3 拷卡步骤 |
| **[`libInfraFsys.so` 只读 ABI](docs/v1_1_infra_fsys_abi.md)** | SD 卡只读接口规范与 exFAT 8.3 路径铁律 |
| **[版本进度与变更日志](docs/PROGRESS.md)** | `v1.0 → v1.1 → v1.2 → v1.3` 完整里程碑与踩坑记录 |
| **[贡献指南 (Contributing)](CONTRIBUTING.md)** | 欢迎 PR：Clean-Room 红线、零真机测试与 Help Wanted 清单 |
| [版本归档 (`docs/archive/`)](docs/archive/) | 按 `v1.0/` 与 `v1.1/` 归档的历史规划与复盘（仅供参考，非当前规范） |

---

## ⚠️ 刷机风险提示与救砖恢复指南（Safety & Unbrick Guide）

> **重要声明**：涉及相机 Flash 写入与内核驱动加载的操作均存在固有硬件风险。**本项目仅适配 Sony α7C 一代（`ILCE-7C`, 固件 `FW 2.00`）**，严禁跨机型或跨固件版本强行刷入！

### 刷机前必读 4 条铁律
1. **先备份再操作**：首次操作前务必先执行只读全量备份（`src/a7c_backup.py`）并妥善保存 `backups/`。
2. **先纯 RAM 试跑，再固化 SD-Boot**：建议先用 `--mode ram`（0 字节写机身 Flash，拔电池即恢复出厂）验证稳定，再执行 `--mode install-sdboot --confirm-flash`。
3. **死守分区红线**：本项目绝不修改 WBI（`nflasha5`）、`/usr`、`/system`、`/`、内核或 Bootloader，仅写入 `/setting/a7c_enhance/` 与 `/etc/ld.so.preload`（36 B）。
4. **刷完必须冷启**：刷入/热更完成后，务必**拔掉 USB 线并取出电池 ≥ 30 秒**再开机，防止停留在 USB 工程模式导致黑屏假死。

### 三层救砖 / 恢复方案（从轻到重）

| 层级 | 适用现象 | 恢复步骤（实测有效） |
| :--- | :--- | :--- |
| **L1：物理急停（免连电脑，5 秒恢复）** | 开机黑屏、画面偏色异常、菜单卡死或想临时纯原厂拍摄 | 1. 拔电池彻底关机，取出 SD 卡插电脑；<br>2. 在 **SD 卡根目录新建一个名为 `A7C_OFF` 的空文件**（无扩展名）；<br>3. 插回相机开机：`a7c_bootd_arm` 会立刻跳过所有驱动与插件加载，相机 **100% 原厂状态开机**。 |
| **L2：自动熔断保护（无需人工干预）** | 连续两次开机启动未完成 | `a7c_bootd_arm` 内置 `boot.guard` 看门狗，连续 **2 次**未成功写通 `OK` 后，第 3 次开机自动熔断跳过加载并回退原厂，防止无限重启。 |
| **L3：一键彻底卸载回出厂** | 想彻底清除所有机身改动 | 相机连 USB 进入工程模式后执行：<br>`python src/deploy_a7c_enhance.py --mode uninstall-sdboot --confirm-flash`<br>自动移除 `/etc/ld.so.preload` 与 `/setting/a7c_enhance/`，**拔线拔电池 ≥ 30 秒**即恢复 100% 出厂状态。 |

---

## License & Disclaimer

- 本仓库全部原创代码与文档以 **[MIT License](LICENSE)** 开源。
- 涉及相机固件、内存补丁与 SD-Boot 的操作均存在固有硬件风险，请在充分理解上述风险与恢复机制后自行承担风险操作。
