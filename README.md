# a7c_Enhance

Sony α7C (`ILCE-7C`, FW 2.00) 固件/内存增强、色彩科学拟合与全开源插件开发研究项目。

## 文档与进度

- **[V1.0 初始完善方案](docs/v1_plan.md)** — 红线原则与四步落地计划
- **[实时进度追踪日志](docs/PROGRESS.md)** — 当前阶段、实证结果与意外点记录
- [现有方案调研分析](docs/research_analysis.md) — α7C 两套现有方案与 `zv-e10-toolkit` 深度分析
- [中期开发优化路线图](docs/midterm_roadmap.md) — 7 个参考/上游仓库全栈审计与长期架构蓝图

## 目录结构

- `docs/` — 方案规划、进度日志、离线审计报告
- `src/` — 本项目自研脚本、工具链与开源插件源码
  - `src/a7c_inspect.py` — 纯只读机内环境体检脚本
  - `src/a7c_backup.py` — 纯只读双遍 eMMC 备份与 FW 2.00 开发库提取器
  - `src/deploy_ram_v03_looks.py` — 零写入纯 RAM 加载 `v0.3` 重校色 `LookPicker.mod` 工具
- `refs/` — 7 个本地克隆参考/上游仓库（已 `.gitignore`）
- `backups/` & `fw_extract/` — 私有真机备份与离线提取系统库（已严格 `.gitignore`，绝不入库）
