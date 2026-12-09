# Contributing to `a7c_Enhance`

欢迎任何对 **Sony BIONZ X 色彩科学、嵌入式 ARMv7 相机插件、或 LUT/DCP 色彩拟合** 感兴趣的开发者提交 Issue 和 Pull Request！  
Contributions, bug reports, look packs, and hardware research PRs are warmly welcome!

---

## 1. Clean-Room MIT 开源红线（License Hygiene）

- 本仓库全部源码采用 **MIT License**。
- **严禁**从 PolyForm Noncommercial 或专有固件中复制任何代码、反编译输出或二进制文件进入本仓库（例如原厂 `.so`/`av-cam.bin` 或非 MIT 驱动 `.ko`）。
- 只允许提交纯数值硬件标定/符号偏移 JSON、独立编写的 clean-room C/Python 代码与自动化测试。

---

## 2. 无需真机即可参与开发（Zero-Camera Dev & Testing）

绝大多数色彩算法与离线工具不依赖相机硬件，克隆后即可直接运行完整测试：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 1. Run colorlab unit & regression tests (0 external repo dependencies)
python tests/test_colorlab.py
```

若要构建与仿真机内 ARMv7 插件（`A7CLookPick / A7CLookPack / A7CLookTune / PerfFix / a7c_bootd`），需要：
- `ziglang`（通过 `pip` 或系统安装 `zig`，编译目标 `armv7a-linux-musleabihf -mcpu=cortex-a5 -mfpu=none -mfloat-abi=soft`）
- `unicorn`（ARMv7 离线仿真测试）
- 上游 MIT 工具仓库放在本地忽略目录 `refs/`（`Sony-Mod-Loader`、`sony-pmca-re`），详见 [README.md](README.md)。

---

## 3. 硬件安全铁律（Hardware Safety Redlines for PRs）

涉及机内 C 代码或部署脚本的 PR 必须严格遵守：
1. **绝不触碰** WBI（`nflasha5`）、`/usr`、`/system`、`/`、内核或 Bootloader；
2. 机内 SD 卡读取**只能通过 `libInfraFsys.so` 只读接口**（严禁 Linux 侧 `mount()` 或裸读 `/dev/mmca*`），并遵守 exFAT 8.3 文件名约束；
3. 所有 ARMv7 插件编译必须禁 NEON、禁 `MOVW/MOVT` 跨模块重定位，并通过对应的 Unicorn 仿真回归测试。

---

## 4. 欢迎认领的方向（Help Wanted / Good First Issues）

- **色彩与离线工具**：
  - 为 `render_pack_preview.py` 增加 `--from-raw` 模式（利用 `docs/a7c_fw200_calibration.json` 中已实测的 IMX410 14-bit 矩阵直接从原始 Bayer 解码预演，支持非 ST 拍的 `.ARW` 与高光滚降模拟）；
  - 整理更多开源 MIT / CC0 胶片与电影专题 `.bin` 清单（JSON manifest）。
- **跨机型移植与插件**：
  - 将 `A7CLookPack`（`libInfraFsys.so` 8.3 只读多包热切）与 `a7c_bootd` 适配到同代 BIONZ X 机身（如 A7 III / A6400 / A6600 / ZV-E10）；
  - 实现独立的 `MenuTouchFull` 全菜单触控插件。
- **工程体验**：
  - 为 `convert_lut_pack.py` 与 `render_pack_preview.py` 提供轻量图形界面（GUI）或 GitHub Actions CI 自动跑 `tests/test_colorlab.py`。
