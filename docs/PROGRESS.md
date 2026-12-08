# `a7c_Enhance` 项目进度追踪日志

> 实时记录每个阶段的完成状态、核心技术发现、意外点与方案调整。

---

## 总览看板

| 阶段 | 状态 | 完成度 | 关键产物 / 备注 |
| --- | --- | --- | --- |
| **Phase 0：调研与全量只读备份** | ✅ 已完成 | 100% | 7 个参考/上游仓深度审计；α7C FW 2.00 双遍验真 1.86 GiB eMMC 备份 + 11 个 FW 系统库离线提取；纯 RAM `beta` 与 `v0.3` 实拍 A/B 验收 |
| **Step 1：WBI 唤醒链离线摸底** | ✅ 已完成 | 100% | [step1_boot_chain_audit.md](step1_boot_chain_audit.md) — 实证保留 WBI 时唯一自动 `execve()` 为蓝牙 `startBTCore.sh`，已锁定「保 WBI 1s 瞬启 + 蓝牙触发 + <1s 点火后加载」 |
| **Step 2：`a7c-colorlab` 色彩引擎** | ✅ 已完成 | 100% | `src/colorlab/`（全 MIT）+ [test_colorlab.py](../tests/test_colorlab.py) **6/6 PASS**；实证 α7C `av-cam.bin + 0x926922` 405 节点置换表；ΔE00 较旧打包器降低 **21×–36×**；生成 `out/a7c_probe9.bin` |
| **Step 3：开源 `mlv2` + 60fps `PerfFix` + `MenuTouchFull`** | 🔄 进行中 | 85% | **已全部本机编通并通过 Unicorn 仿真**：MIT `mlv2`（`core.bin` / `mlv2.req` / `mlv2_guard_arm`，Core 39/39 + Guard 19/19 全 PASS）+ 60fps `PerfFix_a7c_fw200.mod`（全 PASS）；剩余：`MenuTouchFull` 9 处待核位点（可选） |
| **Step 4：旗舰 `A7CLook.mod` + 极速 SD-Boot** | ⏳ 待开始 | 0% | 整合 Step 1–3 成果（记忆上次滤镜 + 实体键/EVF + SD `/dev/mmca10p1` + `SIGSTOP` 极速挂载） |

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
- **[检查点] 下次会话无缝续接点**：
  1. （可选收尾 Step 3）核验 `ilce7c-fw200-8260.json` 中 9 处待确认 `MTF.*` 偏移并编通 `MenuTouchFull_a7c_fw200.mod`（或先直接推进 Step 4）。
  2. （核心 Step 4）基于 MIT `a7c-colorlab` + `mlv2` + `SendAttachEvent (0x008b8c2c)` 开发旗舰 `A7CLook.mod`（记忆上次滤镜、实体拨轮/EVF 盲操、SD `/ZVC/*.bin` 读入）+ `<1 秒` 极速 SD-Boot 触发壳（`SIGSTOP` 冻结 + `boot.guard` + `A7C_OFF` 急停开关）。
