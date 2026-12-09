# Sony α7C (ILCE-7C, FW 2.00) 增强方案深度调研与可行性分析报告

> **调研对象**：
> 1. [`waisiwei17/sony-a7c-open-plugin`](https://github.com/waisiwei17/sony-a7c-open-plugin)（本地克隆：`refs/sony-a7c-open-plugin`，包含 `v0.2.2-beta` 纯内存版与 `v0.3.0` SD-Boot 版）
> 2. [`harrisonzhenghanyu-web/a7c-look-picker`](https://github.com/harrisonzhenghanyu-web/a7c-look-picker)（本地克隆：`refs/a7c-look-picker`，V3.6）
> 3. [`dino2048/zv-e10-toolkit`](https://github.com/dino2048/zv-e10-toolkit)（本地克隆：`refs/zv-e10-toolkit`，上游工具链与救砖基础）
>
> **目标硬件与系统基线**：Sony α7C 一代（`ILCE-7C`），固件 **Ver. 2.00**（`/version.txt == 39119_05.2021111501`），SoC ARMv7 Cortex-A5 (`VFPv3-D16`, `softfp`)，嵌入式 Linux `3.0.27_nl-rt106+ SMP preempt mod_unload ARMv7`，`glibc 2.11.2`（用户态插件面向 `GLIBC_2.4`）。

---

## 一、三者关系与整体技术生态全景

这三个项目并非彼此孤立，而是构成了一条清晰的**「底层通信/备份救砖 → 内核 ISP 实时调色 → 原生 UI 注入与插件生态」**技术演进链：

```mermaid
flowchart TD
    PMCA["ma1co/Sony-PMCA-RE<br/>(USB Service Mode / Senser 协议基础)"]
    ZVE10["dino2048/zv-e10-toolkit<br/>(Windows Senser 帧长修复 / eMMC 备份 / BootROM 救砖架构)"]
    ZVC["dino2048/ZV-E10-Custom-LUT<br/>(zvc_fl4.ko 内核 BIONZ X ISP 实时 LUT 架构)"]
    A6400["PCIEARIA/A6400-Extra-Menu<br/>(ptrace 单模块 RAM 注入器 + ld.so.preload 引导)"]
    MLV2["ivica00/bionz-x-research<br/>(mlv2 / SMOD v2 多插件框架 + 第7个 Mods 菜单页)"]

    LP["harrisonzhenghanyu-web/a7c-look-picker<br/>(首个验证 α7C 2.00 zvc_fl4.ko; 开源 C11 原生 UI)"]
    OP["waisiwei17/sony-a7c-open-plugin<br/>(纯 RAM Beta + v0.3 SD-Boot 多插件 + 全触控 + 6轴调色)"]

    PMCA --> ZVE10
    ZVE10 -->|"Windows LengthDelimitedSenserDevice"| LP
    ZVE10 -->|"vendored vendor_usb/zve10_senser.py"| OP
    ZVC -->|"移植至 α7C 2.00"| LP
    LP -->|"共享完全一致的 zvc_fl4.ko (SHA256: cc8bc5de...)"| OP
    A6400 -->|"a7c-look-guard.elf + a6400-autoexec.so"| LP
    MLV2 -->|"mlv2_guard + core.bin + MenuTouchFull/LookPicker.mod"| OP
```

### 核心结论速览
1. **内核调色引擎完全同源**：`sony-a7c-open-plugin` 与 `a7c-look-picker` 使用的是**字节级完全一致**的内核模块 `zvc_fl4.ko`（14,252 B，SHA-256 `cc8bc5de7c0db6a613d11c8b2556f6ad621f3a865814607bc5153db853649963`），均源自 MIT 分支的 `ZV-E10-Custom-LUT`，由 `a7c-look-picker` 率先在 α7C FW 2.00 真机上验证跑通。
2. **USB 底层通信同源**：两者在 Windows 下能够稳定连接 α7C 工程模式（`054C:0336`），均直接依赖 `zv-e10-toolkit` 里的 `zve10_senser.py`（修复了原版 `Sony-PMCA-RE` 在 Windows `libusb-win32` 下读取 32 KiB 对齐包后的阻塞死锁）。
3. **上层架构分叉**：
   - **`a7c-look-picker`（开源教学/二次开发友好）**：采用单模块注入（`A6400-Extra-Menu` 的 `ptrace` 注入器），**完整开源了 C11 原生 UI 与加载器源码**及 504 项宿主单元测试，但功能相对克制（仅独立 LOOK 悬浮栏、仅 1 轴强度调节、换包需电脑+拔电池重启、无菜单全触控）。
   - **`sony-a7c-open-plugin`（日常使用体验最强，但核心二进制暂未开源）**：采用 `mlv2` / SMOD v2 多插件宿主架构，既提供**零 Flash 写入的纯 RAM Beta 版**，也提供 **v0.3 SD-Boot 持久化版**（原生第 7 菜单页 `Mods`、全菜单+Fn 触控 `MenuTouchFull.mod`、6 轴实时调色、SD 卡 `/ZVC/*.bin` 热导入、α7C 实机重新标定色彩、启动防循环保护 `boot.guard` 与 `A7C_OFF` 旁路），但目前 `main` 分支仅开源了 Python 部署/LUT 打包脚本，10 个机内二进制暂以预编译形式发布。
   - **`zv-e10-toolkit`（上游基础设施与安全范式）**：面向 ZV-E10（CXD90045）的双通道工程工具集——Linux 工程模式备份/控制 + RP2040 Pico BootROM 串口注入两阶段 Fastboot 救砖方案。**其裸机救砖二进制与分区表不可直接用于 α7C**，但其工程模式通信、双遍原始 eMMC 备份校验规范、以及 BootROM 串口协议思路是 α7C 深度开发的最佳参考。

---

## 二、核心底层原理解析

### 1. 索尼 α7C 硬件与嵌入式 Linux 运行机制
α7C 并非封闭单片机，其内部运行 **ARMv7 Cortex-A5 Linux `3.0.27_nl-rt106+` (PREEMPT_RT)** 系统并与 BIONZ X 影像处理管线协同工作：
- **核心主进程**：`/usr/bin/im.elf`（约 185–194 个线程），加载 `/usr/lib/libObj.so`、`/usr/lib/viewUnified2.so`、`/usr/lib/libtestcmd.so`、`/usr/lib/libInfraFsys.so` 等索尼原生库，负责整个相机 UI 场景图（`ux::wgtsys`，640×480）与交互调度。
- **极易踩坑的存储挂载特性**：
  - `/tmp` 与 `/etc` 共享 **eMMC 持久化分区 `/dev/nflasha10`**——往 `/tmp` 写文件会落盘且重启不消失！
  - **`/tmp_bt`（1 MiB）才是真正的纯内存 `tmpfs`**，且仅在相机开启**蓝牙（Bluetooth ON）且关闭飞行模式**时，由蓝牙服务（`libBTUtils.so` / `bsa_server`）自动挂载为 `rw`。这就是两个 α7C 项目都硬性要求「开启蓝牙」的根本原因。

### 2. USB 工程模式接入原理（Senser Protocol）
三个项目均基于 `ma1co/Sony-PMCA-RE` + `zv-e10-toolkit/linux/host/zve10_senser.py` 实现免拆机 Root 通信：
1. 相机 USB 连接模式设为**大容量存储（Mass Storage）**，枚举为 `VID:PID = 054C:0D29`（α7C；ZV-E10 为 `054C:0D95`）。
2. 主机发送 `StartSenser (1, 0x37ff, 0xd7aa)` 并完成 3 轮挑战-响应鉴权。
3. 相机重枚举为 **Sony USB Service Mode (`054C:0336`)**。
4. 通过 `LengthDelimitedSenserDevice` 修复 Windows `libusb-win32` 下的 ZLP 帧截断阻塞后，即可使用两套高权限通道：
   - **FileControl (`pFunc = 0xFF01`)**：不依赖 Shell 直接以 Root 权限读写任意路径（包括 `/version.txt`、`/setting/*`、甚至原始块设备 `/dev/nflasha*`）。
   - **Service Terminal (`0x00f1` / `0x601`)**：开启基于 USB Endpoint 1 的 BusyBox Root Shell，用于执行 `chmod`、`insmod`、注入器调用与环境探针。

### 3. BIONZ X 硬件 ISP 实时调色原理（`zvc_fl4.ko`）
`zvc_fl4.ko` **不是在 CPU 上软算 3D LUT**（Cortex-A5 算力完全无法实时软算高分辨率预览与拍照），而是直接劫持内核向 BIONZ X 硬件 ISP 提交色彩参数的路径：
1. **隐蔽系统调用控制面**：通过 `kallsyms_lookup_name` 定位 `sys_call_table` 并 Hook `sys_write`（`zvc_write_hook`），将特殊伪文件描述符 **`0x7E57`–`0x7E5E`** 映射为控制指令：
   - `FD_CATALOG (0x7E5E)`：开启/提交/中止 LUT 目录暂存（含 `hot_grid_banks` 热切换银行，**单次开机上限 8 次换包**，超限返回 `-28 / -ENOSPC` 以防止释放正在被硬件 DMA 读取的 Grid 内存）。
   - `FD_LOAD (0x7E5C)`：写入单槽位 2048 B ISP 参数包。
   - `FD_APPLY (0x7E5D)`：按值传递（非指针）32 位压缩 6 轴调色参数 `packed_adjust` + 槽位号 `1..count`（`0` 表示关闭）：
     - Bits `0..4`：对比度 `0..18`（中性 `9`）
     - Bits `5..9`：饱和度 `0..18`（中性 `9`）
     - Bits `10..14`：高光 `0..18`（中性 `9`）
     - Bits `15..19`：阴影 `0..18`（中性 `9`）
     - Bits `20..23`：褪色 `0..9`（中性 `0`）
     - Bits `24..27`：强度 `1..10`（10%–100%）
     - Bits `28..31`：必须为 `0`
2. **内核热补丁注入**：利用 `stop_machine()` 暂停所有核心，通过 ARM `MOVW/MOVT` 跳转指令热修补 4 处内核 ISP 提交流程（`coord_patch`、`grid_patch`、`pgamma_patch`、`gamma_site_patch`）并刷新 I-Cache。
3. **四级硬件级联调色管线**（`ZVLOOK01` v1 格式，单槽位载荷 2,040 B + 112 B 头 + 4 B CRC32 = 2,156 B）：
   - **3×3 色彩矩阵** (`matrix[9]`, `int16`, 单位 `1024`)
   - **8 项色度系数** (`coef[8]`, `int16`, 中性 `[0,0,0,0,128,128,128,128]`)
   - **96 点 10-bit 单调 Gamma 曲线** (`gamma96[96]`, `uint32`, `0..1023`)
   - **5×9×9 YCbCr 残差 3D 网格** (`grid405[405]`, 405 节点，每节点打包 3 个 7-bit 有符号偏移 `dY/dCb/dCr ∈ [-63, +63]`)
4. **画质与安全边界**：
   - 位于白平衡（K 值与 A-B/G-M 偏移）下游，**实时取景、直出 JPG、视频录制完全同步生效**。
   - **RAW (ARW) 传感器原始数据完全不受影响**（可放心 `RAW+JPG` 拍摄，底片无损）。
   - 仅支持逐像素色彩/影调变换，**无法实现胶片颗粒、光晕（Halation）、暗角或锐化**。

### 4. 原生 UI 进程注入与渲染机制对比

| 机制维度 | `a7c-look-picker` (V3.6) | `sony-a7c-open-plugin` (`mlv2` / SMOD v2) |
| --- | --- | --- |
| **注入器** | `a7c-look-guard.elf`（源自 `A6400-Extra-Menu`），`ptrace` 冻结 `im.elf` 约 190 个线程，扫描 `/proc/<pid>/maps` 零填充代码洞写入 416 B `payload.bin`，Hook `libObj.so` (`0x06632a88`) 调用 `dlopen("/tmp_bt/a7c-look-v3.so")` | `mlv2_guard`（13,412 B），`ptrace` 冻结 `im.elf` 约 194 线程，检验 PC 不在补丁点后原子写入 `M2SHLAY1` Shim（`mlv2.req` 目标 `0x05662800`）+ 3 处 Hook（异常自动 `ROLLBACK`），加载 `/tmp_bt/mlv2/core.bin` |
| **多插件能力** | 单模块（仅 Look UI） | **原生扩展出第 7 个 `★ Mods` 菜单标签页**，支持动态开关/重载多个 `SMOD v2` `.mod` 插件 |
| **UI 渲染方式** | 通过 `dlsym` 直接调用索尼原生 C++ `ux::wgtsys`（`GEN_Panel`/`GEN_Label`/`Layer`），零帧缓冲冲突；通过劫持 `WidgetBase::onAnimate` 虚表第 32 槽实现 15 ms 心跳轮询 | 同为 `im.elf` 原生 `ux::wgtsys` / `viewUnified2.so` 集成；`LookPicker.mod` 实现右侧半透明「毛玻璃导轨」（左侧 62% 无遮挡取景）与原生 `0x02076000` 中文字库 |
| **输入交互** | 轮询 `InfraInput::GetEventStatus`（仅长按 MENU 2 秒呼出）+ 触屏坐标轮询（不含拨盘/方向键、不吞噬底层事件） | `MenuTouchFull.mod` 完整接管 7 标签菜单、滑动翻页、1500+ 弹窗与 Fn 12 宫格触控；`LookPicker.mod` 支持实时 6 轴调节、A/B 原图对比、按键+触控 |
| **SD 卡读取** | 暂不支持（LUT 包存放在机身 `/setting/zvc/packs/`） | `core.bin` 与 `LookPicker.mod` 直接桥接 `/usr/lib/libInfraFsys.so`（`Fsys_FindFirst`/`Fsys_Open`，绕过内核块设备独占锁），实现 SD 卡 `/mods/*.mod` 与 `/ZVC/*.bin` 免电脑热读取 |
| **持久化机制** | `/etc/ld.so.preload` → `/etc/a6400-autoexec.so`（二改系统库 `libAK8975.so`）→ `/etc/autoexec.sh` → `/setting/zvc/zvc-boot.sh` | **纯 RAM 版**：零 Flash 写入，仅写 `/tmp_bt`；<br/>**v0.3 SD-Boot 版**：`/etc/ld.so.preload` → `/setting/a7c_boot/a7c_preload.so` (4.8 KiB) → `a7c_bootd.elf`（带 `boot.guard` 防重启循环保护） |

### 5. `zv-e10-toolkit` 上游备份与 BootROM 救砖机制
- **Linux 通道（正常开机）**：
  - 支持双遍原始 eMMC 镜像备份（`/dev/nflasha`、`nflashaB0`、`nflashaB1`）并做每 MiB 分片 SHA-256 + `fsync` + 宿主机回读校验。
  - 针对 ZV-E10 FW 2.03 关闭传统 FileControl/Terminal 的情况，实现了基于 AdjustControl `0x1001`（`Jiritsu` 加载 440 B `libJit.so`）的持久化 Root 通道与 8 MiB `tmpfs` 分块备份。
- **Fastboot 通道（系统变砖裸机恢复）**：
  - 使用树莓派 **RP2040 Pico** 接 24-pin USB-C 分线板，通过开漏（Open-Drain）48 kbaud 8O1 UART 协议向 D−/D+ 发送重置脉冲与 BootROM 串口记录（`SET_UNLOCK` + `MEM_WRITE` + `SET_ENTRY`），将 `<8 KiB` Stage 1 注入 eSRAM，启动 DWC3 High-Speed USB Fastboot，再加载 Stage 2（初始化 Arasan SDHCI eMMC + 发送 Darwin 电源 MCU `0x16` 保活帧避免 4 分钟自动重启），实现全量用户分区 `fetch`/`flash`。
  - **对 α7C 的关键提示**：`fastboot/pico/PROTOCOL.md` 与 `darwin.c` 明确指出 α7C 与 ZV-E10 共享相同的 BootROM 串口帧格式与 Darwin `0x16` 保活帧设计；但 **BootROM 解锁码 `V`（需从 α7C 自身 `boot0` EXBL 偏移 `0x200` 提取）、eMMC 分区表布局、以及 SoC 外设寄存器地址必须针对 α7C 单独验证，严禁直接对 α7C 运行 ZV-E10 的 `stage1.bin`/`stage2-flash.bin`**。

---

## 三、三大方案横向对比

| 维度 | `sony-a7c-open-plugin` (`beta-stage1-ram`) | `sony-a7c-open-plugin` (`v0.3-sd-boot`) | `a7c-look-picker` (`V3.6`) | `zv-e10-toolkit` (上游参考) |
| --- | --- | --- | --- | --- |
| **定位** | 零写入纯内存体验版 | 日常主力 SD 卡多插件版 | 开源原生 LOOK 悬浮选色器 | ZV-E10 备份/工程/裸机救砖套件 |
| **α7C FW 2.00 直接可用** | ✅ 是（实机验证） | ✅ 是（实机验证） | ✅ 是（实机验证） | ⚠️ 仅 `zve10_senser.py` 与思路复用，脚本硬编码 ZV-E10 基线 |
| **机身 Flash/eMMC 写入** | **0 字节**（纯 `/tmp_bt` RAM） | 仅 64 KiB (`/setting/a7c_boot/`) + 34 B (`/etc/ld.so.preload`) | `/setting/zvc/*` + `/etc/` 3 文件（含多个 LUT 包） | 备份模式为 0 写入（FW 2.03 Jiritsu 临时写 `/tmp/jiritsu`） |
| **重启后留存** | 拔电池 ≥30 秒 100% 恢复原厂 | 自动加载（支持 `A7C_OFF` 文件或换普通卡一键旁路） | 自动加载（需电脑跑卸载脚本移除 hook） | — |
| **核心功能** | 第 7 菜单页 `Mods`、全菜单触控、6 轴 LUT、SD 卡 `/ZVC/` 热导入 | 同左 + **α7C 色彩重标定** + SD 卡 `/mods/` 自动加载 + `boot.guard` | 原生毛玻璃 LOOK 侧栏 + 强度调节 + 7 套内置包 | 双遍全量 eMMC 备份、BootROM Dump、Pico 裸机救砖 |
| **源码开放度** | Python 部署/LUT 打包开源；**机内二进制闭源** | 同左（文档称稳定后逐步开源） | **UI (`look_ui.c`/`look_menu.c`) 与加载器全开源 C11**；`zvc_fl4.ko` 与 `a6400-autoexec.so` 预编译 | **全栈 MIT 开源**（含 ARM 汇编与裸机 C 源码） |
| **开源协议限制** | PolyForm Noncommercial 1.0.0（严禁商用，闭源二进制禁逆向重打包） | 同左 | PolyForm Noncommercial 1.0.0（严禁商用） | MIT（极度宽松） |
| **变砖风险** | **近乎为零** | **极低**（有防冲突检查、`boot.guard`、字节回读校验） | **低**（但缺少 `boot.guard` 且与 `open-plugin` 互斥） | 只读备份极低；误写 `boot0`/LBA0 为永久硬砖 |

---

## 四、操作可行性与风险评估

### 1. 硬性前置条件核对（执行前必查）
1. **机型与固件版本**：必须是 **Sony α7C 一代 (`ILCE-7C`) + 官方固件 `Ver. 2.00`**（菜单查看 `设置 → 版本`；实机 `/version.txt` 必须为 `39119_05.2021111501`）。
   - 若为 FW 1.00/2.02/2.03 或 α7C II / α7CR：**严禁强行刷入**（脚本会自动拦截，切勿绕过检查）。
2. **相机设置**：
   - `蓝牙功能` = **开**，`飞行模式` = **关**（否则 `/tmp_bt` 不会挂载为 `tmpfs`）。
   - `USB 连接` = **大容量存储（Mass Storage）**，禁用 MTP / 电脑遥控。
   - 电量 > 40%，使用可靠的数据线直连主板 USB 口（避免劣质 Hub）。
3. **Windows 驱动环境**：
   - 需要用 **Zadig** 分两阶段将 `054C:0D29`（大容量存储）和首次切模式后的 `054C:0336`（工程模式）均绑定为 **`libusb-win32`**（切忌选 WinUSB 或 libusbK）。操作完成后可在设备管理器卸载还原正常读卡/连接。

### 2. 风险矩阵与关键避坑点

| 风险项 | 等级 | 触发场景 | 规避与应对方案 |
| --- | --- | --- | --- |
| **叠加安装两套 `/etc/ld.so.preload` 钩子** | **高（可能导致启动死锁）** | 同时安装 `a7c-look-picker` 和 `sony-a7c-open-plugin v0.3` | **严格二选一！** `v0.3` 安装脚本已有 exit code 3 硬拦截；若曾装过另一套必须先彻底卸载并确认 `/etc/ld.so.preload` 干净。 |
| **往 `/tmp` 误写或误删** | **中高** | 以为 `/tmp` 是内存盘而随意操作 | α7C 的 `/tmp` 与 `/etc` 共享持久化 eMMC 分区 `nflasha10`（如 `a7c-look-picker` 中 `/tmp/a6400-autoexec.so` 与 `/etc` 同 inode），**所有临时文件必须限定在 `/tmp_bt`**。 |
| **开机前 15–40 秒操作按键/触屏** | **低（软卡死）** | `ptrace` 冻结 `im.elf` 约 190 个线程注入期间触发 UI 事件 | 冷开机等待 15–20s（`v0.3`）或 30–60s（`look-picker`）再操作；若卡死，**拔电池 30 秒即可恢复**。 |
| **热切换 SD 卡 LUT 包超过 8 次** | **低（功能提示）** | 单次开机内切换超过 8 个不同 `.bin` 包 | `zvc_fl4.ko` 故意返回 `-28 (-ENOSPC)` 保护硬件 DMA 内存；重启相机即可清零计数。 |
| **Windows `libusb-win32` 断连/驱动异常** | **低（部署失败）** | 未给 `054C:0336` 绑定 `libusb-win32` 或切模式未重插 | 先执行纯内存的 `--mode check` 验证链路畅通，再决定是否写入。 |
| **未备份直接写持久化配置** | **中（心理/排错成本）** | `/etc/ld.so.preload` 意外损坏时缺乏基线参照 | 在执行任何持久化写入前，先利用只读模式读取保存 `/version.txt`、`/etc/ld.so.preload` 与关键分区/文件备份。 |

### 3. 推荐分阶段实操路径（稳妥零踩坑）
1. **第 0 步（只读体检与备份）**：核对相机固件是否为 `Ver. 2.00` → 配置 Windows `libusb-win32` → 先运行 `sony-a7c-open-plugin/release/beta-stage1-ram/deploy_a7c_beta.py --mode check` 验证通信与版本锁，并可基于 `zv-e10-toolkit` 思路先做一份只读基线备份（`/etc`、`/setting` 及原始 eMMC 镜像）。
2. **第 1 步（零风险纯内存体验）**：使用 `sony-a7c-open-plugin` 的 **`beta-stage1-ram`（纯 RAM 版）** 跑通全流程。**全程 0 字节 Flash 写入**，直接在实机上体验全菜单触控、6 轴胶片直出和自定义 `.cube` LUT。不满意只需拔电池 30 秒，相机与出厂一模一样。
3. **第 2 步（决定是否持久化）**：
   - 若追求**开箱即用的最强日常体验**（全菜单触控 + α7C 标定色 + SD 卡自由插拔管理 + 6 轴调色）：刷入 `sony-a7c-open-plugin` 的 **`v0.3-sd-boot`**（并在 SD 卡备用一个 `A7C_OFF` 旁路思路）。
   - 若追求**代码完全透明可控、准备自己改 C 代码编译**：刷入或改造 **`a7c-look-picker`**。

---

## 五、基于现有项目的优化与二次开发可行性（`a7c_Enhance` 后续方向）

结合三个项目的代码开放状态，我们在本仓库 `a7c_Enhance` 中有 **4 条由浅入深、极具价值的二次开发路线**：

### 路线 A（立即可做、零风险、通吃两套方案）：升级 `.cube` → BIONZ X 高精度色彩拟合与标定工具
- **现状痛点**：`a7c_pack_lut_bundle.py`（MIT 开源）目前存在明显优化空间：
  1. 硬件第 2 级 **`coef[8]` 色度系数目前完全硬编码为中性值 `[0,0,0,0,128,128,128,128]`**，浪费了 BIONZ X 硬件色度管线的自由度；
  2. `3×3` 矩阵仅在 `4×4×4` 稀疏内部网格上做普通线性最小二乘拟合，未按人眼感知色差（CIELAB $\Delta E_{2000}$）或肤色/高光区域加权；
  3. 未针对 α7C 实机色彩偏移特性（如 `COLOR_OPTIMIZATION.md` 指出的欠饱和、暖光偏品红、黑白暗部残余色噪）提供自动化补偿与预览工具。
- **优化方向**：
  - 在 `src/` 开发增强版 LUT 编译器：联合优化 `matrix[9]` + `coef[8]` + `gamma96[96]` + `grid405[405]`（结合 $\Delta E_{2000}$ 损失函数与暗部色度阈值抑制，彻底消除黑白/低饱和 LUT 的暗部彩噪）。
  - 集成 α7C `RAW+JPG` 闭环自动标定脚本（拍一张色卡即可拟合出 α7C 专属前置补偿矩阵），直接打包为标准 `ZVLOOK01` `.bin` 放进 SD 卡 `/ZVC/` 即插即用（注意规避 18 槽位去重冲突，推荐单包 ≤ 17 槽位）。

### 路线 B（中等难度、高自由度）：基于开源 `a7c-look-picker` 打造完全开源的「增强版全功能 UI」
`a7c-look-picker` 已经打通了完整的 **Cortex-A5 `softfp` + `GLIBC ≤ 2.11.2` 交叉编译流水线、504 项宿主单元测试、以及 `ux::wgtsys` 原生渲染框架**，且它底层的 `zvc_fl4.ko` 与 `open-plugin` **完全相同**！我们可以直接在其开源代码上补齐关键短板：
1. **解锁完整 6 轴实时调色**：`look_ui.c` 里的 `pack_adjust()` 已经写好了全部 6 轴位域（对比度/饱和度/高光/阴影/褪色/强度），只需扩展 UI 子面板和配置持久化，**零内核改动**即可追平 6 轴体验。
2. **解锁免重启热换包 & 机内切包器**：对 `zvc_fl4.ko` 符号表分析发现，它**已经内置** `hot_prepared`、`hot_staging`、`hot_grid_banks` 等热换包符号；同时可先低成本实现机内枚举 `/setting/zvc/packs/*.bin` 切换 `/setting/zvc/active`，再对接 `FD_CATALOG` 热切换指令实现免拔电池换包。
3. **接入 SD 卡读取（`libInfraFsys.so`）**：`im.elf` 已映射 `libInfraFsys.so`，在 `look_ui.c` 中通过 `dlsym` 绑定文件系统读取接口即可直接读取 SD 卡 `/ZVC/*.bin`。
4. **解锁物理拨盘 / 方向键 / 自定义键（EVF 取景可用）**：`InfraInput::GetEventStatus` 已解析就绪，通过探测 `0x150100f0` 附近的按键事件码，可实现**不依赖触屏的全实体按键操控**（解决戴眼镜/强光下用 EVF 无法选 LUT 的痛点）。
5. **代码工程修复**：修复 `install_hook_fileonly.py` / `remove_hook_fileonly.py` 硬编码路径未读取 `A7C_TOOLKIT_HOST` 的小 Bug、增加卸载清理钩子、优化左侧栏位布局避免遮挡原厂图标。

### 路线 C（安全基建）：移植 `zv-e10-toolkit` 的 α7C 只读全量备份与体检工具
- 利用 `zv-e10-toolkit` 严苛的双遍校验、分片 SHA-256 与 Fail-Closed 设计范式，适配 α7C 的 `054C:0D29` PID 与 `39119_05.2021111501` 基线，在 `src/` 沉淀一套**「α7C 专用一键只读体检 + 全量 eMMC/配置安全备份脚本」**，在未来任何实验前先握紧「后悔药」。

### 路线 D（中长期进阶）：编写全新 SMOD v2 插件扩展 α7C 更多功能
- 借助 `ivica00/bionz-x-research` 的开源 SMOD v2 规范（或等待 `sony-a7c-open-plugin` 后续开源 `src/`），利用相同的 `ux::wgtsys` 悬浮层与 `InfraInput` 机制，开发 LUT 之外的实用相机增强插件（例如：**自定义画幅参考线 2.39:1 / 65:24 XPAN、极简拍照参数 HUD、自定义间隔拍摄/定时助手、对焦辅助或自定义按键映射**），直接放入 SD 卡 `/mods/` 加载。

---

## 六、参考文件索引

- `refs/sony-a7c-open-plugin/README.md`、`docs/COLOR_OPTIMIZATION.md`、`docs/LUT_IMPORT_GUIDE.md`、`docs/UPGRADE_AND_FAQ.md`、`THIRD_PARTY_NOTICES.md`
- `refs/sony-a7c-open-plugin/release/beta-stage1-ram/deploy_a7c_beta.py`、`a7c_pack_lut_bundle.py`
- `refs/sony-a7c-open-plugin/release/v0.3-sd-boot/deploy_a7c_sd_boot.py`
- `refs/a7c-look-picker/docs/01-architecture.md`、`02-package-format.md`、`03-ui-spec.md`、`05-upstream-looks.md`、`ISSUES.md`
- `refs/a7c-look-picker/src/look_ui.c`、`look_menu.c`、`v3_loader.c`、`build_v3.py`、`tools/v3_package.py`、`tools/deploy_v3_full.py`
- `refs/zv-e10-toolkit/README.md`、`linux/host/zve10_senser.py`、`linux/host/zve10_backup_raw.py`、`linux/host/zve10_jiritsu.py`、`fastboot/pico/PROTOCOL.md`、`fastboot/stage2/src/darwin.c`
