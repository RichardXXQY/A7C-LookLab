# `a7c_Enhance` 当前基线手册（v1.3 — 2026-12-10）

> **权威入口**：本文档是当前最新、唯一生效的架构与硬件真值基线。  
> **版本状态**：机身端 **v1.3**（4 插件解耦 + `libInfraFsys.so` exFAT/FAT32 多包热切 + `zvc_fl4.ko` 32 次热切上限 + `mlv2` OFF 状态原地热重载 + `-ENOSPC` 重启提示兜底）已在实机闭环验证；PC 色彩与工作流 **v1.2**（IMX410 + BIONZ X 全 15 帧闭环标定 v2 + 一键安全转包 + 单张 `.ARW` 离线预演）已全部落地并验证通过。  
> **历史文档**：v1.0 与 v1.1 早期规划/复盘已按版本号封存于 `docs/archive/v1.0/` 与 `docs/archive/v1.1/`，**切勿按归档文档中的旧 10 帧标定或旧 `coef8` 假设继续开发或重复标定**。

---

## 一、实机完整架构（v1.1 4 插件解耦栈）

### 1. 机身闪存部署（保 WBI 瞬启，仅占 ~155 KiB）
- `/etc/ld.so.preload`（36 B）：指向 `/setting/a7c_enhance/a7c_preload.so`，仅在 `/usr/bin/bsa_server` 启动时双 `fork` 异步拉起，不阻塞原厂 WBI（`~1s` 瞬启）。
- `/setting/a7c_enhance/`：
  - `a7c_bootd_arm`（13,168 B）：开机直读缓存 `looks.bin` 加载 `zvc_fl4.ko`、恢复上次滤镜与 6 轴微调、动态同步 `A7CLookPick.mod` 真名并暂存 4 个插件（已移除无效的 Linux 侧 SD 裸块轮询）。
  - `zvc_fl4.ko`（`14,252 B`，`zvc_fl4_cap32.ko`，SHA-256 `deea00b5d04a...`）：BIONZ X 4 级硬件色彩驱动，单次开机 3D Grid 热替换上限已由 8 次安全放宽至 **32 次**（[patch_zvc_kmod_cap32.py](../src/mods/a7c_look/patch_zvc_kmod_cap32.py) 1 字节常量补丁）。
  - `mlv2/`：`core.bin`（`20,360 B`，支持 OFF 状态原地热重载）+ `mlv2.req` + `mlv2_guard_arm`（MIT 开源菜单框架，第 7 页 `Mods`）。
  - `looks.bin`：当前激活滤镜包缓存（由 `A7C Look Pack` 切包时原子更新，无卡/格卡开机仍保留上次滤镜）。
  - `state.bin`（32 B）：上次激活槽位与 6 轴参数原子持久化。
- **Tab 7 (`Mods`) 4 个独立插件**：
  1. **`A7C Look`**（`A7CLookPick.mod`，1,956 B）：单选切换当前包内 `1..14` 款滤镜，动态显示真实滤镜名，支持 EVF/实体拨轮盲操（同包内切换 0 配额消耗）。
  2. **`A7C Look Pack`**（`A7CLookPack.mod`，8,172 B，5 处 `libInfraFsys.so` 重定位）：通过索尼官方 `libInfraFsys.so` 只读扫描 SD 卡 `/ZVC/*.bin`（最多 **13 包 = 182 款滤镜**）；`Scan /ZVC List` 零 Flash 写入实时刷新真实包名，选包即热切驱动、缓存 `looks.bin` 并自动刷新 `A7C Look` 真实滤镜名（即使 `A7C Look` 处于 OFF 也即时生效；若触达单次开机 32 次上限则自动缓存 `looks.bin` 并在菜单显示 `Reboot->包名`）。
  3. **`A7C Look Tune`**（`A7CLookTune.mod`，2,348 B，0 重定位）：纯粹 6 轴实时微调（强度/对比度/饱和度/高光/阴影/褪色；`Mod Status → OFF` 即干净复位中性）。
  4. **`PerfFix`**（`PerfFix_a7c_fw200.mod`，1,128 B）：60fps 菜单加速。

### 2. SD 卡 `/ZVC/` 当前终版滤镜包（cal v2 全 `[PASS]`）
- `01_daily.bin`（`30,208 B`，14 款跨品牌主力日常包，SHA-256 `8ddda2b6bb6bbfbb...`）：
  - Slot 01–05：索尼原厂硬件表直通（`FL` / `FL2` / `FL3` / `IN` / `PT`）
  - Slot 06–14：基于 v2 标定原生重拟合（`Fuji ClassicChr / ClassicNeg / Provia / Reala Ace / Acros B&W`、`Ricoh GR Pos / Neg`、`Leica M9 Std`、`Kodak Portra400`）
- `02_hncs.bin`（`8,648 B`，4 款哈苏 HNCS 专题包，SHA-256 `53a00cd2418d71f3...`）：
  - `HNCS Clean`（`0.51 ΔE00`）、`HNCS X2D2 DCP`（`0.58 ΔE00`）、`Phocus X2D Std`（`1.10 ΔE00`）、`Phocus X2D Nat`（`1.35 ΔE00`），4 款矩阵行和严格 `[1024, 1024, 1024]`、灰轴偏色 `0.0000`。
- `03_arri.bin`（`12,960 B`，6 款阿莱电影机色彩专题包，SHA-256 `05e9a17552c52d63...`，全 6 槽 `[PASS]`）：
  - `ARRI K1S1` / `ARRI K1S1 Bright`（LogC3 Classic 709，`0.85–0.87 ΔE00`）、`ARRI 709` / `ARRI 709 Bright`（LogC3 现代 709，`0.82–0.86 ΔE00`）、`ARRI REVEAL` / `ARRI REVEAL Bright`（ALEXA 35 LogC4/AWG4，`1.23–1.27 ΔE00`），统一采用 `linear-srgb + BT.1886 Gamma 2.4 → sRGB` 链路，兼顾扎实电影暗部与丝滑高光滚降。

---

## 二、已实锤的 ILCE-7C FW 2.00 + IMX410 硬件参数（永久固化，无需重标定）

经 15 帧三脚架单变量探针（`DSC07809`–`DSC07823`，`RAW+JPEG`，`09_cal14.bin`）全闭环反演并落盘于 [a7c_fw200_calibration.json](a7c_fw200_calibration.json)（schema `a7c-fw200-calibration/2`），**所有硬件方程误差均压在 8-bit JPEG 量化底噪以内**：

| 阶段 | ILCE-7C FW 2.00 实锤硬件规律 | 实测闭环 `ΔE00` |
| :--- | :--- | :---: |
| **IMX410 14-bit CMOS** | 无压缩 `6048×4024`（RGGB），黑电平 `[512,512,512,512]`，白电平 `16383`；前级为纯对角白平衡缩放（非对角 `< 0.015`） | `RAW → P01 Base`: **`0.450`**<br>`RAW → 原厂 ST`: **`1.018`** |
| **Stage 1: `matrix9` (Q10)** | **行主序**（`lin @ M.T`），支持负值经奇对称 Gamma 透传；原厂 ST 与所有中性灰滤镜**强制锁死三行行和 `[1024, 1024, 1024]`** | `P02 MatRG`: **`0.504`**<br>`P03 MatNeg`: **`0.775`** |
| **Stage 2: `gamma96`** | 索尼 **9 段硬件横轴** `(2,2,3,4,4,4,4,3,3)` + 奇对称插值 | `P04 GamAxis`: **`0.411`** |
| **Stage 3: `coef[0..7]`** | **顺时针 90° 色轮布局**（注意：与 ZV-E10 社区旧文档不同！）<br>• `coef[0..3]` 剪切 = `(rg≥0→Cb, bg<0→Cr, rg<0→Cb, bg≥0→Cr)`，BT.601 中性 **`[-86, -42, -86, -42]`**<br>• `coef[4..7]` 增益 = **`(Cr+红, Cb-黄, Cr-青, Cb+蓝)`**，中性 `[64, 64, 64, 64]` | **8 项单变量探针全在<br>`0.234～0.348`** |
| **Stage 4: `grid405`** | `5×9×9` YCbCr 残差网格（7-bit 有符号），置换表位于 `av-cam.bin + 0x926922` | `P13 GridRmp`: **`0.553`** |

> **关键结论**：新导入任意 `.cube` / `.dcp` 滤镜时，**不再需要拿相机拍色卡重标定**；直接运行转换器 + 单张标准 ST `.ARW` 离线预演即可达到与真机几乎一致的效果（详见 [lut_conversion_workflow.md](lut_conversion_workflow.md)）。

---

## 三、永久硬件与工程红线

1. **绝不触碰只读/关键分区**：绝不修改 WBI（`nflasha5`）、`/usr`、`/system`、`/`、内核或 Bootloader；所有固化文件严格限定在 `/setting/a7c_enhance/` 与 `/etc/ld.so.preload`。
2. **SD 卡只读与 8.3 文件名铁律**：
   - 严禁 Linux 侧裸读 `/dev/mmca*`（取景态由索尼 RTOS 独占 SD 控制器电源，裸读会触发 `mmc_hwip_system_off` → `I/O error`），必须经 `libInfraFsys.so` 只读接口（详见 [v1_1_infra_fsys_abi.md](v1_1_infra_fsys_abi.md)）。
   - **64GB/128GB exFAT 卡 `/ZVC/` 下的 `.bin` 必须为 8.3 短文件名**（主干 1–8 字符无空格 + `.bin`，如 `01_daily.bin`、`03_fuji.bin`），否则 `Fsys_Open` 拒载并返回 `0x80000041`。
3. **ARM 编译铁律**：所有机内插件与守护进程使用 `zig cc` 目标 `armv7a-linux-musleabihf -mcpu=cortex-a5 -mfpu=none -mfloat-abi=soft -mno-unaligned-access` + `+no-movt`（禁 NEON，禁 `MOVW/MOVT` 跨模块重定位）。
4. **USB 工程模式退出**：刷机/热更完成后必须**拔 USB + 拔电池 ≥ 30 秒**彻底冷启；任何异常均可通过 SD 卡根目录放空文件 `A7C_OFF` 物理急停，或 `boot.guard` 2 次异常自动熔断。
5. **100% Clean-Room MIT**：严禁复制 `refs/` 中 PolyForm Noncommercial 仓库的任何源码。

---

## 四、常用一键命令速查

```powershell
# 1. 运行色彩引擎全量回归（含顺时针 coef8 象限、row_sum=1024 与 8.3 守卫）
.venv\Scripts\python.exe tests\test_colorlab.py

# 2. 转换任意新 .cube / .dcp 为 8.3 滤镜包并校验拷入 SD 卡
.venv\Scripts\python.exe src\colorlab\convert_lut_pack.py my_luts\ --out out\03_my.bin --deploy-sd E:

# 3. 用单张标准 ST 拍的 .ARW 离线预演全部滤镜效果（无需上机试拍）
.venv\Scripts\python.exe src\colorlab\render_pack_preview.py 你的照片.ARW

# 4. 机身只读体检 / 仅热更插件与守护进程 / 一键卸载回出厂
.venv\Scripts\python.exe src\deploy_a7c_enhance.py --mode check
.venv\Scripts\python.exe src\deploy_a7c_enhance.py --mode update-bootd --confirm-flash
.venv\Scripts\python.exe src\deploy_a7c_enhance.py --mode uninstall-sdboot --confirm-flash
```

---

## 五、后续可选演进方向（V2.0 备忘）

当前 v1.2 已形成完整闭环，以下均为非必需的按需扩展：
- **`render_pack_preview.py --from-raw`**：基于已实测的 IMX410 14-bit 传感器矩阵，直接从原始 Bayer 解码预览（支持非 ST 拍摄的 `.ARW` 及极限高光滚降预览）；
- **更多专题 `.bin` 包**：按品牌/题材自由扩展至最多 13 包（182 款），如富士胶片专题包、黑白银盐专题包、电影色调专题包；
- **`MenuTouchFull` 独立插件**：全菜单触控增强（若需要触屏操作菜单再单独补齐）。
