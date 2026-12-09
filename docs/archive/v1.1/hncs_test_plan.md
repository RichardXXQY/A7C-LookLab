# α7C 哈苏 HNCS 滤镜转换与 SD 卡实机测试指南

> **⚠️ 历史归档提示**：本文档中第 3 节「通过旧版裸块 `/dev/mmca1` 热导入」已于 2026-12-08 真机 `dmesg` 实证在 α7C 取景态不可行（触发 `mmc_hwip_system_off`）。最新结论与 v1.1 `libInfraFsys.so` 迁移计划请见 **[../v1_1_plan.md](../v1_1_plan.md)**；本文档保留其中的 **4 槽哈苏拟合指标与色块验证数据** 供参考。
>
> **输出滤镜包**：`out/hncs_test.bin`（`8,648 B`，`ZVLOOK01` v1，4 槽，CRC32 `0x7810fc17`）
> **标定基准**：`docs/a7c_fw200_calibration.json`（ILCE-7C FW 2.00 实机 10 帧标定，硬件管线精度 `0.53–0.58 ΔE00`）
> **详细报告**：`out/hncs_test_report.json`

---

## 一、4 个测试槽位与机内菜单对照表

由于当前机内 `A7CLookPick.mod` 菜单文字是编译期静态打包（原 14 款日常包名称），通过 SD 卡热导入 `hncs_test.bin` 后，**槽位 1–4 对应的硬件滤镜已切换为以下 4 款哈苏 HNCS**（槽位 5–14 超过当前包 4 槽上限，切过去不会生效）：

| 槽位 | 机内 `A7CLookPick` 当前显示名 | 实际生效滤镜 | 源文件与接入域 | 实测验证 ΔE00（均值 / P95） | 灰阶最大色偏 | 中灰 `0.50` 映射 | 风格特点 |
| :---: | --- | --- | --- | :---: | :---: | :---: | --- |
| **01** | `Sony FL` | **HNCS Clean** | `HNCS_X2D_II_LookOnly_sRGB.cube`<br>（`display` 域，Phocus 4.2.3 纯 `36×8×8` LookTable） | **0.56 / 1.32** | `0.0147` | `0.497` | **最稳直出**。完全保留 α7C ST 原厂曝光与反差，只迁移哈苏 X2D II 色彩科学，适合叠加 `A7CLookTune` 6 轴微调。 |
| **02** | `Sony FL2` | **HNCS X2D2 DCP** | `HNCS-Hasselblad-X2D-II.dcp`<br>（`pre-gamma` 线性接入，auto-EV `+0.70`，完整 LookTable + 29 点 ToneCurve） | **0.70 / 1.53** | **`0.0029`** | `0.496` | **最完整 Phocus 4.2.3 还原**。以 α7C `pre-gamma` 场景线性跳过索尼 ST 曲线，直接走哈苏曲线（黑位柔和、高光顺滑、灰阶极净）。 |
| **03** | `Sony FL3` | **Phocus X2D Std** | `Hasselblad_Standard_Phocus_X2D_VLog_sRGB_65.cube`<br>（`pre-gamma` → V-Gamut/V-Log，auto-EV `+0.81`） | **1.88 / 6.30** | `0.0136` | `0.499` | **真 Phocus 4.0.1 X2D Standard 管线逆向**。日光 `ColorCorrect` CbCr 表 + 标准胶片曲线，天空蓝更深邃、黄红温润不发焦。 |
| **04** | `Sony IN` | **Phocus X2D Nat** | `Hasselblad_Nature_Phocus_X2D_VLog_sRGB_65.cube`<br>（`pre-gamma` → V-Gamut/V-Log，auto-EV `+0.82`） | **2.04 / 6.54** | `0.0230` | `0.499` | **真 Phocus 4.0.1 X2D Nature 户外版**。在 Standard 基础上叠加 Phocus Nature 渐变表，暗部更扎实、风光绿植/天空更有张力。 |

---

## 二、为什么接入 `pre-gamma` 线性域是关键突破？

在转换验证中发现：两套完全独立的哈苏参考源（法国作者实测 Phocus 4.2.3 的 `HNCS-Hasselblad-X2D-II.dcp` 与 `V-Log-Alchemy` 二进制逆向 Phocus 4.0.1 的 `Standard` LUT），在接入 α7C 实机反解的 **post-matrix pre-gamma 线性域（`lin_pre_gamma`）** 后，灰阶曲线几乎重合到了小数点后三位：

- `black10 (0.100)` → `0.114`（暗部柔和不死黑）
- `gray50 (0.500)` → `0.496–0.499`（中灰零曝光偏移）
- `white85 (0.850)` → `0.874`（高光顺滑滚降）

相比把显示域 sRGB 硬喂给 RAW DCP / V-Log LUT（会导致二次叠加反差、黄橙 B 通道压到 0），`pre-gamma` 接入能真正用哈苏 Phocus 影调曲线替换索尼原厂 ST 曲线。

---

## 三、SD 卡热导入测试步骤（免 USB、不刷机）

1. **拷包上卡**：
   - 将 SD 卡插入电脑，在根目录新建或打开 `ZVC` 文件夹；
   - **清空 `ZVC/` 里其他 `.bin`**（`A7CLookTune` 的 `Reload /ZVC` 只读取 `/ZVC/` 下按目录顺序命中的第一个 `.bin`）；
   - 将 [`out/hncs_test.bin`](../out/hncs_test.bin) 复制为 SD 卡 **`/ZVC/hncs_test.bin`**。
2. **机内热加载**：
   - SD 卡插回 α7C 开机（正常约 1 秒瞬启，确认蓝牙开、飞行模式关）；
   - `MENU → ★ (Mods) → A7C Look Tune`；
   - 先切到第 8 行 **`Reset Tune` → `Reset to 0`**（清零之前可能残留的 6 轴微调）；
   - 切到第 7 行 **`SD /ZVC` → `Reload /ZVC`** 并按 `OK`（驱动热刷入 4 槽哈苏包并更新缓存）。
3. **机内切换与实拍 A/B**：
   - 打开 `★ (Mods) → A7C Look`，依次切 **`Original (OFF)`** 与 **槽位 1–4（`Sony FL / FL2 / FL3 / IN`）**，建议开 **`RAW+JPG`** 同场景各拍 1 张：
     - 日光人像 / 肤色（看是否去除了索尼轻微黄青）
     - 户外绿植 / 草木（看绿色是否自然通透）
     - 蓝天 / 夕阳高光（看蓝天过渡与高光滚降）
     - 室内暖光 / 红色橙色物体（看饱和红橙是否层次分明）
4. **测试完毕恢复 14 款日常包（同样免 USB）**：
   - 把 SD 卡 `/ZVC/hncs_test.bin` 删掉，换入 [`out/a7c_daily_14.bin`](../out/a7c_daily_14.bin)；
   - 机内再点一次 `A7C Look Tune → SD /ZVC → Reload /ZVC` 即刻切回全部 14 款日常滤镜。

---

## 四、后续复用命令行（任意新 `.cube` / `.dcp`）

已将实机标定引擎接入 `src/colorlab/cli.py`，后续任意外部滤镜均可一键转换：

```powershell
# 1. 显示域 sRGB -> sRGB LUT（如自制或网购 Rec.709 / sRGB .cube）
.\.venv\Scripts\python.exe -B -m src.colorlab.cli fit `
  --calib docs/a7c_fw200_calibration.json --domain display `
  -o out/custom_srgb.bin "path/to/my_look.cube::My Look"

# 2. 场景线性 RAW .dcp 或 Log->sRGB .cube（自动对齐中灰 0.50）
.\.venv\Scripts\python.exe -B -m src.colorlab.cli fit `
  --calib docs/a7c_fw200_calibration.json --domain pre-gamma --in-space vlog --auto-ev `
  -o out/custom_log.bin "path/to/log_to_srgb.cube::Log Look"

# 3. 一键重编本 4 槽哈苏测试包
.\.venv\Scripts\python.exe -B src/colorlab/build_hncs_test_pack.py
```
