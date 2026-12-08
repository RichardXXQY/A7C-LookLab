# Sony α7C (`ILCE-7C`, FW 2.00) 中期开发与优化路线图 (`a7c_Enhance`)

> **制定依据**：基于本地 `refs/` 中全部 **7 个仓库** 的一手源码审计：
> - **α7C 现有方案**：`sony-a7c-open-plugin`、`a7c-look-picker`
> - **BIONZ X 同代上游**：`zv-e10-toolkit`、`ZV-E10-Custom-LUT` (v0.3.3)、`bionz-x-research`、`A6400-Extra-Menu`
> - **跨代算法/UX 参考**：`a7c2-tools`（含 MIT 上游 `R5ColorLab`）

---

## 一、上游深度调研的四大关键突破

在逐行审计 4 个上游仓库后，我们发现了 **4 个直接改变 α7C 工程路线的决定性事实**：

### 1. 无需等待闭源项目开源：`bionz-x-research` 已自带 MIT 版 α7C FW 2.00 全套底座 + QEMU 仿真器
- `refs/bionz-x-research`（MIT 协议）已经包含：
  - **完整的开源 `mlv2` / `SMOD v2` 框架（`--target a7c`）**：直接锁定 α7C FW 2.00（`39119_05.2021111501`），已包含实测验证的 `viewUnified2.so`/`libObj.so`/`libtestcmd.so` 偏移、以及关键的 **α7C CPU 2/3 亲和性死锁修复（`MLV2_FLUSH_CPU_MASK = 0x3`）**。
  - **45 处 α7C FW 2.00 映射点**：`tools/fw_profiles/profiles/ilce7c-fw200-8260.json` 已完成 20/29 个 `MenuTouchFull` 偏移及 `MLV2`/`WiFiSync`/`MTL` 偏移。
  - **25+ 开源 `SMOD v2` 插件源码**：`MenuTouchFull`、`ModsUI`（全实体键+拨盘+OSD 渲染）、`PerfFix`（UI 60fps 加速）、`ModsTabLook`、`RearLcd60fps`、`FocusBracket`、`SilentShutterUnlock`、`BitrateBoost`、`MovieNR`、`DcvSoft`、`SLog3Ext` 等。
  - **双层离线测试体系**：秒级 **Unicorn ARMv7 单元测试** + 专为 α7C FW 2.00 打造的 **`qemu-a7c` 全系统仿真器**（能跑真实 `im.elf` + 640×480 OSD + Web 虚拟背板 + 0.25s 热重载 `.mod`），**改代码前无需拿真机冒险**！

### 2. 重大 Bug 发现：现有 α7C `.cube` 打包脚本存在 4 处硬件级编码错误
通过交叉比对 `ZV-E10-Custom-LUT/training/`、`a7c2-tools/r5fit/` 与 `sony-a7c-open-plugin/a7c_pack_lut_bundle.py`，我们定位到当前 α7C `.cube` 转换器的 **4 个致命缺陷**：
1. **缺失 405 节点硬件物理重排表**：直接按逻辑 `(yi, cbi, cri)` 写入 `grid405`，未做 BIONZ X 固件的 405 节点逻辑→物理置换（`grid_tables.json`），导致网格色偏错位。
2. **位打包顺序写反（`dY` 与 `dCr` 互换！）**：`a7c_pack_lut_bundle.py:60` 写成 `(d_cr << 16) | (d_cb << 8) | d_y`，而硬件正确顺序是 `((dY & 0x7F) << 16) | ((dCb & 0x7F) << 8) | (dCr & 0x7F)`！
3. **写死错误的 `coef[8]` 中性值**：硬编码 `[0,0,0,0,128,128,128,128]`（在 BIONZ X 硬件中相当于 2× 增益且无剪切），而硬件真实恒等值应为 `[-42,-86,-42,-86,64,64,64,64]`。
4. **未过 Gamma 就求残差导致影调双倍叠加**：计算 `grid405` 残差时直接用 `matrix @ rgb`（未经过 `gamma96`），把对比度曲线重复塞进了 `dY`，且缺乏平滑正则与非线性 `Cb/Cr` 压扩建模。

> **结论**：哪怕机内连一行二进制都不改，仅凭**重写一个正确的 BIONZ X 感知拟合器**（零真机风险），就能让 α7C 自定义 `.cube`/`.dcp` 直出画质产生质的飞跃！

### 3. 彻底厘清并解决「开机慢、必须开蓝牙、8 次热换包上限、动态色度降级」
- **开机慢 & 必须开蓝牙的根因**：BIONZ X 默认启用休眠快照（WBI `nflasha5` / `ssboot.bin`），`im.elf` 从内存快照唤醒不走 `execve()`，导致 `/etc/ld.so.preload` 只能苦等 ~14 秒后的 `bsa_server` 点火（而 `a7c-look-picker` 还白等了 22 秒无效死循环）。
  - **保守解法（不动 WBI）**：删掉 22s 死等 + 像 `bionz-x-research/sd_boot_ilce6400a.sh` 一样自行 `mount -t tmpfs /tmp_bt` + 用 `mlv2` 取代 `postMouseRelease` 懒加载（消除「半按快门+轻触屏幕」）→ 压至 **~10–15s**。
  - **彻底解法（参考 `ZV-E10-Custom-LUT`）**：安全清除 WBI 头部 512 B（官方 `ud_wbi_drop.elf` + 双备份校验），让 `im.elf` 冷启动直触 `/etc/ld.so.preload` + `SIGSTOP` 20ms 极速冻结（取代慢速 190 线程 `ptrace`）→ **~2–5s 加载且彻底免蓝牙、飞行模式可用**！
- **8 次热换包上限已根治**：`ZV-E10-Custom-LUT` v0.3.3 的 `module_fl4.c` 已通过 **2 代滑窗（`hot_current`/`hot_previous`）+ `kallsyms_lookup_name("vfree")`** 实现**无限次热换包**，且同时提供了**零栈增量统一 EC Gamma Hook**（修复 Auto HDR 重启）、**PP/PE 自动旁路**、**Creative Style 归一化**以及 **`coef24` 24 项动态色度**。

### 4. 清晰的开源协议边界（避免未来法务/混编雷区）

| 仓库 / 模块 | 协议 | 在 `a7c_Enhance` 中的安全使用策略 |
| --- | --- | --- |
| `bionz-x-research` (`mlv2`, `mods/*`, `tools/fw_profiles`) | **MIT** | ✅ 可直接复用并扩展（保留 MIT 署名） |
| `zv-e10-toolkit` (`linux/host/*`) | **MIT** | ✅ 可直接复用适配 α7C 备份/通信工具 |
| `a7c2-tools/src/looks/looktool/r5fit/upstream/R5ColorLab/` | **MIT** | ✅ 可直接复用 CIEDE2000 损失与 FISTA 网格算法 |
| `ZV-E10-Custom-LUT` (`src/fl4_kmod/`, `training/`, `src/zvc_boot/`) | **GPL-3.0** | ⚠️ **独立子项目按 GPL-3.0 发布**（Linux `.ko` 本身须 GPL；用户态经系统调用边界解耦） |
| `a7c-look-picker`、`A6400-Extra-Menu` 增量、`a7c2-tools` 主体、`sony-a7c-open-plugin` | **PolyForm NC 1.0.0** | 🚫 **不直接拷贝代码**，仅作架构思路参考，干净室重写以保持本项目清晰可控 |
| `bionz-x-research/emulators/qemu-a7c/` | **GPL-2.0** | 🛠️ 仅作本地离线开发仿真工具，不随产物分发 |

---

## 二、痛点 → 上游技术方案映射表

| α7C 当前痛点 | 目标指标 | 选定技术路径 | 主要参考上游 |
| --- | --- | --- | --- |
| `.cube` 转换色偏、暗部彩噪、不支持 `.dcp`/Log LUT | Mean $\Delta E_{00} < 1.5$，支持 20+ 色彩空间 & `.dcp` & 配套 Lightroom `.dcp` | 修正 4 处硬件编码 Bug + 4 级硬件精确前向模型 + CIEDE2000 / FISTA + 9 槽单卡实机标定 | `ZV-E10-Custom-LUT/training/` + `R5ColorLab` (MIT) + `a7c2-tools` (`dcpexport` 思路) |
| 闭源不可审计 / `a7c-look-picker` 功能残缺 | **100% 全栈开源**：第 7 页 `Mods` + 全菜单触控 + 6 轴调色 + 实体拨盘/EVF 操作 + SD 卡免电脑换包 | 以 MIT `mlv2` (`--target a7c`) 为统一插件底座，自研全开源 `LookPickerV2.mod` + 移植 `MenuTouchFull` / `PerfFix` / `ModsUI` | `bionz-x-research` + `A6400-Extra-Menu` (`ViewCreativeStyle` UI 思路) |
| 开机等 30–60s + 冻机风险 + 繁琐「四步唤醒」 | 保守版 ≤12s 且免轻触点火；进阶无 WBI 版 ≤5s 且免蓝牙 | 切换到 `mlv2` + `SIGSTOP` 冻结 + 自挂 `/tmp_bt` tmpfs + 可选 WBI 清除与 `boot.guard` 双击熔断 | `ZV-E10-Custom-LUT/src/zvc_boot/` + `bionz-x-research/mlv2/` |
| 热换包上限 8 次 / 缺 24 项动态色度 / Auto HDR 风险 | 无限次热换包 + `coef24` 动态色度 + 统一零栈 EC Gamma + PP/PE 旁路 | Fork GPL-3.0 `src/fl4_kmod/` 并抽取 `board_a7c_200.h`，通过 Unicorn 离线回归验证后编译新版 `zvc_fl4_a7c.ko` | `ZV-E10-Custom-LUT/src/fl4_kmod/` |
| 缺乏真机前验证手段与备份安全网 | 任何改机代码先过 **Unicorn + `qemu-a7c`**；写 Flash 前有双遍全量 eMMC 备份 | 移植 α7C 只读备份脚本 + 建立本地 FW 2.00 二进制提取与 `qemu-a7c` 离线联调流水线 | `zv-e10-toolkit` + `bionz-x-research/emulators/qemu-a7c/` |

---

## 三、目标架构设计（`a7c_Enhance` 全栈蓝图）

```mermaid
flowchart TB
    subgraph Host["宿主机工具链 (MIT · Python / PySide6)"]
        A1["a7c-backup<br/>双遍只读 eMMC & 配置备份 / 体检"]
        A2["a7c-colorlab<br/>高精度 .cube/.dcp → ZVLOOK01 拟合器<br/>(CIEDE2000 + 9槽实机标定 + 配套 .dcp)"]
        A3["a7c-studio (GUI)<br/>18槽包管理 + 原图/拟合分屏预览 + ΔE 报表"]
    end

    subgraph DevTest["离线测试与仿真闭环 (零真机风险)"]
        T1["Unicorn ARMv7 单元/回归 CI"]
        T2["qemu-a7c 全系统仿真器 (FW 2.00)"]
    end

    subgraph Camera["Sony α7C FW 2.00 机内全开源运行栈"]
        B1["Boot & Guard 层<br/>ld.so.preload + boot.guard 熔断 + 自挂 tmpfs + SIGSTOP 快注"]
        B2["MIT mlv2 / SMOD v2 插件宿主<br/>(core.bin 第7菜单页 + 独立 exFAT/FAT32 SD 读取)"]
        B3["MIT 插件集 (SD /mods/)<br/>A7CLook.mod (6轴+拨盘EVF+热切)<br/>MenuTouchFull.mod / PerfFix.mod (UI 60fps)<br/>RearLcd60fps.mod / FocusBracket.mod"]
        B4["GPL-3.0 内核模块 (独立子仓)<br/>zvc_fl4_a7c.ko (vfree无限热切 + EC Gamma + coef24)"]
    end

    A1 -.->|"提取 FW 2.00 镜像/SO"| T1 & T2
    A2 & A3 -->|"SD 卡 /ZVC/*.bin"| B3
    B1 --> B2 --> B3
    B3 -->|"Linux write() 系统调用边界 (0x7E57..0x7E5E)"| B4
    T1 & T2 -.->|"离线验证通过后部署"| Camera
```

---

## 四、中期开发与优化计划（5 阶段 · 约 12–16 周）

### 阶段 0（第 1–2 周）：安全基建、真机备份与离线仿真环境搭建
> **目标**：先握紧“后悔药”，建好离线仿真沙盒，后续所有开发 90% 在电脑上完成，避免反复折腾真机。

- **核心任务**：
  1. **开发 `src/backup/a7c_backup.py`**（基于 MIT `zv-e10-toolkit`）：适配 α7C `054C:0D29` 与 `/version.txt == 39119_05.2021111501` 双读锁定，实现只读体检 + 关键目录（`/etc`、`/setting`）+ 双遍原始 eMMC 备份（`/dev/nflasha`、`B0`、`B1`）及分片 SHA-256 校验。
  2. **提取本地开发固件基线（严格 `.gitignore`，绝不入库）**：从备份镜像提取 α7C FW 2.00 的 `av-cam.bin`、`im.elf`、`viewUnified2.so`、`libObj.so`、`CautionConfig.so`、`libtestcmd.so`、`libInfraFsys.so`。
  3. **打通两级离线验证环境**：
     - 跑通 `bionz-x-research` 的 `test_mlv2_a7c_unicorn.py`；
     - 在 WSL2 下基于自己的备份镜像跑通 `emulators/qemu-a7c/`（验证能开机到菜单且通过 `hostwin` 热推 `.mod`）。
- **里程碑验收**：手头握有经过离线 SHA-256 验真的全量 α7C 备份；`qemu-a7c` 成功进入第 7 页 `Mods` 菜单。
- **真机风险**：**极低（纯只读操作，零写入）**。

---

### 阶段 1（第 3–5 周）：零风险突破 — 新一代 α7C 色彩拟合引擎（`a7c-colorlab`）
> **目标**：零改机风险直接解决“自定义 LUT 偏色/彩噪/不支持 Log 与 DCP”的最大画质痛点，产物立即可配合现有 `sony-a7c-open-plugin`（纯内存版或 v0.3）实拍检验！

- **核心任务**：
  1. **单卡 9 槽实机硬件标定包（`src/colorlab/probe_pack.py`）**：
     - 借鉴 `a7c2-tools/measuredfit.py`，生成一个 9 槽 `ZVLOOK01` v1 探针包（基准 + `dY/dCb/dCr` 单轴偏移 + 3D 斜坡 + `coef[0..7]` 单项探针），用 α7C 拍一组色卡 `RAW+JPG`：
     - 100% 实证 α7C FW 2.00 的 `grid405` 405 节点置换表、位打包顺序、非线性 `Cb/Cr` 压扩曲线 `(A, K)` 以及 `coef[8]` 缩放比例，彻底消除“盲猜硬件参数”。
  2. **构建 MIT 干净室 4 级感知拟合器（`src/colorlab/fit_a7c.py`）**：
     - 完整修正 `a7c_pack_lut_bundle.py` 的 4 处硬件 Bug；
     - 复用 MIT `R5ColorLab` 的可微 CIEDE2000 损失与 FISTA 3D Laplacian 平滑网格求解器；
     - 支持 **20+ 输入色彩空间**（S-Log2/3、Rec.709、Display P3、F-Log、V-Log、C-Log 等）与 **离线 Adobe `.dcp` 输入**；
     - 支持同时导出 **`ZVLOOK01` v1**（立刻可用）与 **v2 (`coef24`)**（为阶段 4 预备），并内置黑白/低饱和暗部色度钳位抑制。
  3. **配套 `.dcp` 导出（RAW/JPG 双端色彩统一）**：
     - Clean-room 实现基于用户自有 α7C Camera ST `.dcp` 的 `ProfileToneCurve` + `ProfileLookTableData` 导出，实现机内直出 JPG 与 Lightroom 导入 ARW 色彩一致。
- **里程碑验收**：同一批经典胶片 `.cube`/`.dcp` 在新旧工具下的测试集 Mean $\Delta E_{00}$ 降低 ≥50%（目标 $< 1.5$），α7C 实拍无网格错位、无黑白暗部彩噪。
- **真机风险**：**零（纯 SD 卡 `.bin` 数据文件，可配合纯 RAM 版直接试拍）**。

---

### 阶段 2（第 6–8 周）：全开源 `mlv2` 底座 + 高价值基础插件全家桶（告别闭源依赖）
> **目标**：把 α7C 的机内插件宿主与日常高频插件彻底 **100% 开源化**，摆脱闭源二进制黑盒，并解决「全菜单触控」「界面卡顿」痛点。

- **核心任务**：
  1. **搭建 `src/firmware/mlv2_a7c/`（基于 MIT `bionz-x-research`）**：
     - 固化 `--target a7c`（FW 2.00）构建链（采用 `zig cc` 独立交叉编译，免去提取索尼私有 `.so` 的繁琐依赖），集成 `MLV2_FLUSH_CPU_MASK = 0x3` 与自动化 relocation/NO-NEON 门禁检查。
  2. **补全 α7C FW 2.00 固件符号表（`tools/fw_profiles`）**：
     - 用 `resolve.py` 针对阶段 0 提取的 FW 2.00 二进制，补齐 `ilce7c-fw200-8260.json` 中剩余 9 处 `MenuTouchFull` 偏移、以及 `PerfFix`、`ModsUI`、`RearLcd60fps`、`ViewCreativeStyle` 的精确地址，全量通过 Unicorn 离线测试。
  3. **在 `qemu-a7c` 联调并发布首批全开源 `.mod`（MIT）**：
     - `MenuTouchFull.mod`（完整菜单 + 弹窗 + Fn 触控，支持开关以防干扰特定触控对焦习惯）
     - `PerfFix.mod`（解除 30fps UI 上限至 60fps、加速按键连发与菜单滚动——极大改善 α7C 老菜单迟滞感）
     - `ModsTabLook.mod`（第 7 页原生图标与样式）
     - `RearLcd60fps.mod` / `FocusBracket.mod`（按需可选）
- **里程碑验收**：全部模块在 Unicorn CI 与 `qemu-a7c` 零报错运行；在真机纯内存模式下验证第 7 页 `Mods`、全菜单触控与 60fps 菜单流畅度。
- **真机风险**：**极低（纯 RAM 部署验证，拔电池 30 秒还原）**。

---

### 阶段 3（第 9–11 周）：打造开源旗舰 `A7CLook.mod` + 极速无蓝牙自启框架
> **目标**：一次性攻克 `a7c-look-picker` 的全部体验短板（开机等 37s、繁琐四步唤醒、纯触控不可 EVF 盲操、仅 1 轴调节、无 SD 热换包、强制开蓝牙）。

- **核心任务**：
  1. **开发新一代开源 `A7CLook.mod`（`SMOD v2`，MIT）**：
     - **原生透明 UI + 全实体键/拨盘/EVF 支持**：借鉴 `A6400-Extra-Menu` / `ZV-E10-Custom-LUT` 的 **`ViewCreativeStyle` 劫持思路**（或结合 `ModsUI` 的 `InfraInput::SendAttachEvent` 拦截），支持后拨盘/方向键/自定义键呼出与盲操，彻底解放 EVF 拍摄！
     - **完整 6 轴实时调色 + 每槽独立记忆 + A/B 原图对比**：充分利用 `FD_APPLY (0x7E5D)` 的全部 6 轴位域（对比度/饱和度/高光/阴影/褪色/强度），加上原生锐度调节。
     - **独立只读 SD 卡 `/ZVC/*.bin` 热导入**：结合 `bionz-x-research/card_read.c`（或 `libInfraFsys.so` 只读桥接），支持 FAT32/exFAT SD 卡免电脑随时切换滤镜包。
  2. **极速、抗冻机、免蓝牙的 SD-Boot 引导架构**：
     - **双模式引导设计**：
       - *标准模式（不动 WBI，最稳妥）*：自挂 `/tmp_bt` 4 MiB `tmpfs` + 200 ms 轮询 + `SIGSTOP` 快速线程冻结（取代慢速 190 线程 `ptrace`）+ `boot.guard` 双击自动熔断 + SD 卡 `A7C_OFF` 零字节一键旁路 → 开机等待压至 **~10–15s**，彻底消灭“半按快门+轻触屏幕”仪式。
       - *极速免蓝牙模式（可选进阶）*：参考 `ZV-E10-Custom-LUT/tools/wbi.py`，通过双备份校验的 WBI 失效流程让 `im.elf` 冷启动直触 `/etc/ld.so.preload` → **~2–5s 就绪，彻底告别蓝牙常开限制**。
- **里程碑验收**：冷开机自动就绪（免轻触点火）、可用拨盘/EVF 盲操切换 18 档滤镜与 6 轴参数、SD 卡直接热换包、插普通白卡或放 `A7C_OFF` 干净回退原厂。

---

### 阶段 4（第 12–14 周）：自研开源 α7C 增强内核模块 `zvc_fl4_a7c.ko`（GPL-3.0 独立子模块）
> **目标**：从内核底层彻底消除“单次开机 8 次热换包上限”“Auto HDR 风险”“`coef24` 24 项动态色度缺失”三大天花板。

- **核心任务**：
  1. **模块化重构 `ZV-E10-Custom-LUT/src/fl4_kmod/`**：抽离 `board_a7c_200.h` 与 `board_zve10.h`，保留严苛的 `-march=armv5te` 重定位白名单校验与 Unicorn ARM 离线回归套件（`test_fl4_a7c_arm.py`）。
  2. **阶段 4A（先上稳健增强）**：
     - 移植 **2 代滑窗 + `fn_vfree` 回收**（并加 `zvc_last_sampled[ZVC_GRID]` 宽限期检查）→ **彻底解除 8 次热换包上限**；
     - 逆向并移植 α7C FW 2.00 的 **统一零栈 EC Gamma Hook**、**PP/PE 自动旁路（`FD_STAT`）** 以及 **Creative Style 归一化（防止黑白/复古风格污染自定义 LUT）**。
  3. **阶段 4B（进阶色彩天花板）**：
     - 基于阶段 0 提取的 α7C `av-cam.bin`，通过 Ghidra + Unicorn 回放定位 α7C 的 12 处色度插值器偏移与栈帧尺寸，完整移植 **`coef24` 24 项动态色度**，释放阶段 1 `a7c-colorlab` 的全量 v2 色彩能力。
- **里程碑验收**：Unicorn 对 α7C 真实 `av-cam.bin` 全路径单测通过；真机连续热切 20+ 次 SD 卡包不报错；开启 Picture Profile / Auto HDR 稳定无重启。

---

### 阶段 5（第 15–16 周）：可视化桌面配套工具（`a7c-studio`）与扩展插件
> **目标**：把专业命令行能力封装为小白也能安全上手的桌面工具，并拓展 LUT 之外的实用拍摄插件。

- **核心任务**：
  1. **桌面伴侣 `a7c-studio`（PySide6，参考 `a7c2-tools` 子进程隔离与诊断包 UX，但补上它缺失的视觉预览）**：
     - **实时分屏照片预览**：拖入一张 α7C 样片（JPG/ARW），实时对比「原厂 ST vs 原 `.cube`/`.dcp` vs 拟合后 α7C 实机预期效果」，直观展示 96 点 Gamma 曲线与 $\Delta E_{00}$ 热力图；
     - **18 槽卡片式拖拽编排**：可视化打包 SD 卡 `/ZVC/*.bin` 与配套 Lightroom `.dcp`；
     - **安全一键部署/体检/卸载/备份向导**：子进程隔离 + 全程审计日志 + 脱敏诊断包导出。
  2. **可选拓展插件（基于 MIT `SMOD v2`）**：
     - 自定义画幅参考线（2.39:1 / 65:24 XPAN / 4:5 社媒裁切框）
     - 5 GHz Wi-Fi 传图提速 / 自定义电子快门音

---

## 五、立即可执行的下一步（建议今天/本周启动）

考虑到风险最小化与收益最大化，建议按以下顺序直接开工：

1. **先做真机摸底**：确认你的 α7C 当前固件是否为 **`Ver. 2.00`**，并决定是否先跑一次 `sony-a7c-open-plugin` 的**纯 RAM Beta 版**感受下实机效果（0 写入，拔电池复原）。
2. **并行启动阶段 0 + 阶段 1**：
   - 如果手头暂时没接相机，可以**立刻先开发阶段 1 的 `a7c-colorlab` 核心引擎**（修正 4 处硬件编码 Bug + 接入 MIT `R5ColorLab` CIEDE2000 & FISTA 拟合器 + `.dcp`/多色彩空间支持），纯离线就能跑通基准测试并定量对比新旧算法色差！
   - 等相机连上电脑后，第一时间执行**阶段 0 的双遍只读备份**并把 FW 2.00 二进制喂给 Unicorn & `qemu-a7c`，正式切入机内开源插件研发。
