# `docs/` 文档导航

> 本目录严格按 **「当前生效文档（v1.2） / 代码依赖机器数据 / 按版本号归档的历史文档」** 三层隔离。  
> **人或 Agent 接手开发时，只需阅读第 1、2 节**；`archive/` 中的历史规划与旧标定结论已被取代，**切勿当作当前规范执行**。

---

## 1. 当前生效文档（v1.2 首选入口）

| 文件 | 定位 | 什么时候读 |
| :--- | :--- | :--- |
| **[current_baseline.md](current_baseline.md)** | **当前基线手册（v1.2 唯一权威架构与硬件真值）** | **接手项目、查机内 4 插件架构、查实锤硬件方程（IMX410 + 顺时针 `coef8` + 9 段 Gamma）、查安全红线与一键命令时必读** |
| **[lut_conversion_workflow.md](lut_conversion_workflow.md)** | **标准化 LUT / DCP 转包与单张 `.ARW` 离线预演手册** | **导入新 `.cube` / `.dcp` 滤镜包、用 `.ARW` 离线看全滤镜效果、查质检门禁与 8.3 规则时必读** |
| **[v1_1_infra_fsys_abi.md](v1_1_infra_fsys_abi.md)** | **`libInfraFsys.so` 只读 C ABI 与 exFAT 8.3 铁律** | 维护或扩展 SD 卡只读热导入逻辑时必读（Unicorn 实测真机 ELF 验证） |
| **[PROGRESS.md](PROGRESS.md)** | **版本演进里程碑日志（v1.0 → v1.1 → v1.2）** | 快速了解各版本交付记录与关键踩坑史时查阅 |

---

## 2. 代码依赖的机器数据（勿随意移动或重命名）

| 文件 | 用途 | 依赖方 |
| :--- | :--- | :--- |
| **[a7c_fw200_calibration.json](a7c_fw200_calibration.json)** | ILCE-7C FW 2.00 + IMX410 实机 15 帧+ARW 完整标定模型（v2，`0.23–0.55 ΔE00`，永久固化无需重标定） | `calibrated_fitter.py`、`refit_daily_a7c.py`、`convert_lut_pack.py`、`render_pack_preview.py`、`test_colorlab.py` |
| **[a7c_fw200_symbols.json](a7c_fw200_symbols.json)** | ILCE-7C FW 2.00 精确符号偏移表（`PerfFix`、`ModsUI`、`libInfraFsys` 7 接口） | `resolve_a7c_fw200_symbols.py`、插件构建脚本 |

---

## 3. 按版本号归档的历史文档（`docs/archive/`，已过时，仅供追溯）

> ⚠️ 以下归档记录的是早期阶段的设计规划、调研报告或已被 v1.2 取代的旧版 10 帧标定过程，**不再代表当前状态**。

### `docs/archive/v1.0/`（V1.0 初始交付与底座阶段）
| 文件 | 说明 |
| :--- | :--- |
| [archive/v1.0/v1_retrospective_and_v2_handoff.md](archive/v1.0/v1_retrospective_and_v2_handoff.md) | V1.0 实机交付复盘与早期交接手册（已被 [current_baseline.md](current_baseline.md) 取代） |
| [archive/v1.0/v1_plan.md](archive/v1.0/v1_plan.md) | V1.0 最初方案规划 |
| [archive/v1.0/step1_boot_chain_audit.md](archive/v1.0/step1_boot_chain_audit.md) | `nflasha.raw` WBI 唤醒链离线审计报告 |
| [archive/v1.0/research_analysis.md](archive/v1.0/research_analysis.md) | Phase 0 上游 7 个参考仓调研审计 |
| [archive/v1.0/midterm_roadmap.md](archive/v1.0/midterm_roadmap.md) | 早期中期架构蓝图 |

### `docs/archive/v1.1/`（v1.1 多包热切开发阶段）
| 文件 | 说明 |
| :--- | :--- |
| [archive/v1.1/v1_1_plan.md](archive/v1.1/v1_1_plan.md) | v1.1 `libInfraFsys.so` 4 插件解耦升级计划与真机 SD `dmesg` 排障实锤（v1.1 已完成实机部署，结论已并入 [current_baseline.md](current_baseline.md)） |
| [archive/v1.1/hncs_test_plan.md](archive/v1.1/hncs_test_plan.md) | 早期哈苏 4 槽测试说明（已被 v1.2 工作流取代） |
