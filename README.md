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

### 2. 编译机内 ARMv7 插件与实机部署（可选前置依赖）

本项目严守 Clean-Room MIT 红线，**不包含**第三方仓库与相机专有二进制。如需重新编译机内 `.mod` / `a7c_bootd` 或向真机刷入，请按需将以下上游项目放在本地忽略目录 `refs/`：
- **USB 通信**：`refs/sony-pmca-re`（[ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)）
- **菜单框架构建**：`refs/Sony-Mod-Loader`（MIT）+ `ziglang`（ARMv7 Cortex-A5 交叉编译）
- **内核色彩驱动**：用户需自备适用于 `ILCE-7C FW 2.00` 的 `zvc_fl4.ko`（放至 `out/zvc_fl4.ko` 或按 `deploy_a7c_enhance.py` 路径提示配置）

详细红线与部署命令见 👉 **[当前基线手册 (v1.2)](docs/current_baseline.md)** 与 **[LUT 转换与预演手册](docs/lut_conversion_workflow.md)**。

---

## 文档导航（完整索引见 [docs/README.md](docs/README.md)）

| 文档 | 内容说明 |
| :--- | :--- |
| **[当前基线手册 (v1.2)](docs/current_baseline.md)** | **首选入口**：机内架构、实锤硬件参数、永久红线、部署命令与 V2.0 备忘 |
| **[LUT 转换与离线预演手册](docs/lut_conversion_workflow.md)** | **日常高频**：`.cube/.dcp` 一键转包、单张 `.ARW` 离线试片与 8.3 拷卡步骤 |
| **[`libInfraFsys.so` 只读 ABI](docs/v1_1_infra_fsys_abi.md)** | SD 卡只读接口规范与 exFAT 8.3 路径铁律 |
| **[版本进度与变更日志](docs/PROGRESS.md)** | `v1.0 → v1.1 → v1.2` 完整里程碑与踩坑记录 |
| **[贡献指南 (Contributing)](CONTRIBUTING.md)** | 欢迎 PR：Clean-Room 红线、零真机测试与 Help Wanted 清单 |
| [版本归档 (`docs/archive/`)](docs/archive/) | 按 `v1.0/` 与 `v1.1/` 归档的历史规划与复盘（仅供参考，非当前规范） |

---

## License & Disclaimer

- 本仓库全部原创代码与文档以 **[MIT License](LICENSE)** 开源。
- 涉及相机固件、内存补丁与 SD-Boot 的操作均存在固有硬件风险，请务必先做全量只读备份并在理解所有安全红线后自行承担风险操作。
