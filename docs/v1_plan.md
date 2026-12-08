# `a7c_Enhance` V1.0 初始完善方案

> **目标机型**：Sony α7C 一代（`ILCE-7C`），FW `2.00`（`/version.txt == 39119_05.2021111501`，Linux `3.0.27_nl-rt106+`）  
> **状态**：已定稿，正式推进中（实时进展见 [PROGRESS.md](PROGRESS.md)）

---

## 一、不可妥协的工程红线

1. **死守原厂 ~1 秒瞬启手感**：**绝不破坏/清零原厂 WBI 休眠快照（`nflasha5`）**，除非未来发现零副作用替代机制并经人工再次批准。
2. **绝不触碰只读系统分区**：绝不修改 `/usr`（`nflasha15`）、`/`（`nflasha7`）、`/system`（`nflasha3`）、Bootloader（`B0`/`B1`）与分区表。
3. **现阶段零额外刷机**：所有分析、算法研发、偏移定位与机内插件构建均先在宿主机离线完成（基于已备份的 `nflasha.raw`、`fw_extract/` 与 **Unicorn ARMv7 仿真单测**）；确需真机验证时也仅用纯 RAM `/tmp_bt`（0 写入）且必须先汇报征得同意。
4. **全栈协议干净清晰**：宿主机工具与机内用户态 `mlv2`/`SMOD v2` 插件严格 **MIT**（基于 `bionz-x-research`、`R5ColorLab`、`zv-e10-toolkit` 及干净室实现，不拷贝 PolyForm NC 代码）；未来若涉内核模块则独立 **GPL-3.0** 子模块解耦。
5. **可逆与熔断保障**：最终持久化形态限定为「机身极简引导壳（`/setting/` + `/etc/ld.so.preload`）+ SD 卡 `/mods/` 与 `/ZVC/` + `boot.guard` 双击自动熔断 + `A7C_OFF` 一键旁路」。

---

## 二、V1.0 四步执行路线与验收标准

### Step 1：WBI 唤醒链离线深度摸底（攻克“10 秒等蓝牙”瓶颈）
- **输入**：本地只读镜像 `backups/ilce7c-fw200-20261208-094715/partitions/nflasha.raw` + `fw_extract/ilce7c-fw200/`。
- **核心任务**：
  1. 解析 `nflasha3`（`initrd.img`）、`nflasha7`（`/`）、`nflasha15`（`/usr`）中的全部启动/唤醒/热插拔脚本及二进制调用链；
  2. 检索 `im.elf`、`libObj.so`、`viewUnified2.so`、`libInfraFsys.so` 及内核 `call_usermodehelper`/热插拔配置，查明在**保留 WBI 且关闭蓝牙**条件下，开机 0–5 秒内是否存在比 `bsa_server` 更早触发的动态链接 `execve()` 进程；
  3. 给出基于一手证据的**最优无 WBI 改动触发策略**（若实证确实不存在更早触发点，则立刻汇报并评估调整策略）。
- **验收标准**：输出完整证据报告至 `docs/step1_boot_chain_audit.md`，明确最优触发点与预期加载秒数。

### Step 2：`a7c-colorlab` 高精度色彩拟合引擎（零风险画质突破）
- **核心任务**：
  1. 构建 MIT 干净室 BIONZ X 4 级硬件精确前向模型（`matrix[9]` → `gamma96[96]` → `coef[8]` → 405 节点物理置换 + `dY|dCb|dCr` 打包 + 非线性 `Cb/Cr` 压扩 `grid405[405]`），彻底修复现成脚本的 4 处硬件编码 Bug；
  2. 复用 MIT `R5ColorLab` 的可微 CIEDE2000 损失与 FISTA 3D Laplacian 平滑网格求解器，实现 Native-First 多阶段拟合器；
  3. 支持 20+ 输入色彩空间（sRGB/Rec.709/P3/S-Log2/S-Log3/F-Log/V-Log/C-Log 等）与离线 Adobe `.dcp` 读取；
  4. 支持单卡 9 槽硬件标定包生成 + 基于用户自有 α7C Camera ST `.dcp` 的**配套 Lightroom `.dcp` 导出**（实现机内 JPG 与后期 ARW 色彩一致）+ 亮度补偿选项（消除 `FL`/`FL3` 偏亮问题）。
- **验收标准**：离线测试集 Mean $\Delta E_{00}$ 较旧打包器降低 ≥50%（目标 $< 1.5$），完整通过自动化单测，生成的 `ZVLOOK01` `.bin` 严格通过 CRC32 与格式门禁。

### Step 3：MIT 全开源 `mlv2` 底座 + 60fps 丝滑菜单（`PerfFix` + `MenuTouchFull`）
- **核心任务**：
  1. 搭建本地无私有依赖交叉编译链（`zig cc` / `arm-none-eabi-gcc`，严格 `-mcpu=cortex-a5 -mfloat-abi=softfp`、零 NEON、重定位白名单检查）；
  2. 用 `bionz-x-research/tools/fw_profiles/` 对齐你真机提取的 `fw_extract/ilce7c-fw200/`，补全 `ilce7c-fw200-8260.json` 剩余 9 处 `MenuTouchFull` 偏移，以及 `PerfFix`（60fps UI 加速）、`ModsUI`、`ViewCreativeStyle` 的精确偏移；
  3. 全量通过 **Unicorn ARMv7 离线单元与集成测试**（验证补丁原字节门禁、重定位、ON/OFF 回滚）。
- **验收标准**：`mlv2_guard`、`mlv2.req`、`core.bin`、`PerfFix.mod`、`MenuTouchFull.mod` 全部 100% 开源构建并通过 Unicorn 回归测试。

### Step 4：开源旗舰 `A7CLook.mod` + 极速安全 SD-Boot 引导框架
- **核心任务**：
  1. 研发全开源 MIT `A7CLook.mod`（`SMOD v2`）：6 轴实时调色、**持久化记忆上次滤镜槽位与参数**、支持**物理拨盘/方向键/自定义键（EVF 盲操）**、基于实测 `/dev/mmca10p1` 的只读 FAT32/exFAT SD 卡 `/ZVC/*.bin` 热导入；
  2. 结合 Step 1 结论构建极速安全引导壳：两阶段异步启动（先 `<0.2s` 加载 `zvc_fl4.ko` 并恢复上次滤镜，再以 `SIGSTOP` 极速挂接 `mlv2` 菜单）、自挂 4 MiB `tmpfs`、`boot.guard` 双击自动熔断、`A7C_OFF` 零字节一键旁路与一键卸载器。
- **验收标准**：Unicorn 全链路测试通过；经用户批准后先做纯 RAM 真机验收，再由用户决定是否部署 SD-Boot。
