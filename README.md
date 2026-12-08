# a7c_Enhance

Sony α7C 一代（`ILCE-7C`, FW 2.00）**全开源（MIT）**硬件级自定义色彩直出、60fps 菜单加速、实机闭环 ISP 标定与保 WBI 瞬启 SD-Boot 增强套件。

> **状态**：**V1.0 已完成全链路开发、6 套离线/Unicorn 仿真及真机闭环标定与 SD-Boot 实测验收！**  
> **新对话 / V2.0 接手请先读 👉 [V1.0 完整复盘与 V2.0 交接手册](docs/v1_retrospective_and_v2_handoff.md)**

---

## 核心特性（V1.0 实机已验证）

- **保原厂 WBI ~1 秒瞬启**：绝不触碰 WBI（`nflasha5`）、`/usr`、`/system`、`/` 与内核；仅在 `/setting/a7c_enhance/` 写入 ~148 KiB + 36 B `/etc/ld.so.preload`。
- **断电/换电池自动恢复上次滤镜**：开机自动加载 `zvc_fl4.ko`、恢复上次滤镜与 6 轴微调，并自动同步内存 `A7CLookPick.mod` 菜单高亮状态（一键切回原厂）。
- **三代机硬件级自定义滤镜直出 + 0 延迟监看 + 14-bit 无损 ARW**：
  - `A7CLookPick.mod`：原生第 7 页 `Mods` 15 槽单选列表（EVF/实体方向键/拨轮盲操，14 款实机标定日常胶片滤镜）；
  - `A7CLookTune.mod`：6 轴实时硬件微调 + 零挂载只读 FAT32/exFAT `/ZVC/*.bin` 免电脑热换包 + 一键复位；
  - `PerfFix_a7c_fw200.mod`：60fps 丝滑菜单加速。
- **实机 10 帧三脚架闭环 ISP 标定（`0.53–0.58 ΔE00`）**：
  - 标定参数已落盘 [docs/a7c_fw200_calibration.json](docs/a7c_fw200_calibration.json)，支持将任意 `.cube` / `.dcp` 精准拟合为 α7C 原生 `ZVLOOK01` 包。
- **三重安全防线**：`boot.guard` 2 次异常自动熔断 + SD 卡根目录 `A7C_OFF` 物理急停 + `--mode uninstall-sdboot` 一键卸载回出厂。

---

## 文档导航

| 文档 | 内容说明 |
| --- | --- |
| **[V1.0 复盘与 V2.0 交接手册](docs/v1_retrospective_and_v2_handoff.md)** | **新会话首选入口**：机内现状、底层踩坑红线、一键构建/测试/部署命令与 V2.0 路线图 |
| **[项目进度追踪日志](docs/PROGRESS.md)** | 全阶段里程碑、定量数据与意外点记录 |
| **[α7C FW 2.00 实机标定模型](docs/a7c_fw200_calibration.json)** | 10 帧闭环差分标定实测参数（矩阵、色度、Gamma96、3D 网格） |
| [V1.0 初始完善方案](docs/v1_plan.md) | 初始红线原则与四步实施计划 |
| [Step 1 启动链离线审计](docs/step1_boot_chain_audit.md) | `nflasha.raw` WBI 唤醒链与 `execve()` 穷举结论 |
| [α7C FW 2.00 符号解析表](docs/a7c_fw200_symbols.json) | `PerfFix` / `ModsUI` / `libInfraFsys` / `MenuTouchFull` 偏移清单 |
| [调研分析报告](docs/research_analysis.md) & [中期路线图](docs/midterm_roadmap.md) | 7 个上游参考仓深度审计与长期架构蓝图 |

---

## 目录结构

```text
a7c_Enhance/
├── docs/                           # 规划、复盘、进度日志、标定 JSON 与符号表
├── src/
│   ├── colorlab/                   # MIT 色彩引擎：CIEDE2000、4 级 BIONZ X 模型、.cube/.dcp、10 帧标定与重拟合
│   ├── mods/
│   │   ├── mlv2_a7c/               # MIT mlv2 加载框架（core.bin / mlv2.req / mlv2_guard_arm）构建脚本
│   │   ├── perf_fix_a7c/           # MIT 60fps 菜单加速插件（PerfFix_a7c_fw200.mod）
│   │   └── a7c_look/               # MIT A7CLookPick.mod / A7CLookTune.mod + 零挂载 FAT32/exFAT 读取器
│   ├── boot/                       # MIT 零 libc 触发壳 a7c_preload.so + 极速自启守卫 a7c_bootd_arm
│   ├── deploy_a7c_enhance.py       # 统一真机部署/体检/热更/卸载脚本（check / ram / install-sdboot / update-bootd / uninstall-sdboot）
│   ├── a7c_inspect.py              # 只读机内环境体检
│   ├── a7c_backup.py               # 只读双遍校验全量 eMMC 备份 + FW 2.00 库离线提取
│   ├── audit_boot_chain.py         # 离线启动链与 WBI 审计工具
│   └── resolve_a7c_fw200_symbols.py# FW 2.00 二进制符号与序言解析器
├── tests/                          # 6 套全自动离线与 ARMv7 Unicorn 仿真测试套件
├── refs/                           # 本地参考/上游仓（已 .gitignore）
├── backups/ & fw_extract/          # 私有真机备份与固件提取（已严格 .gitignore，绝不入库）
└── build/ & out/                   # 本地构建中间文件与输出产物（已 .gitignore）
```
