# α7C 滤镜 / LUT 标准化转换与离线预演工作流（v1.2）

> **无需再拍色卡标定、通常无需上机试拍**：基于 [a7c_fw200_calibration.json](a7c_fw200_calibration.json) v2（全 15 帧 + 14-bit IMX410 RAW 实测，四级管线误差 `0.23～0.55 ΔE00`），你可以在电脑上完成 **「一键转包 → 硬件安全质检 → 单张 `.ARW` 实景预演 → 校验拷卡」** 全闭环。

---

## 1. 一键将 `.cube` / `.dcp` 转换为 α7C `.bin` 包

统一使用 [convert_lut_pack.py](../src/colorlab/convert_lut_pack.py)：

### 方式 A：直接丢文件夹或文件（自动识别色彩空间）

```powershell
# 转换文件夹内 1~14 个 .cube / .dcp，输出 8.3 包并校验写入 SD 卡 E:\ZVC\
.venv\Scripts\python.exe src\colorlab\convert_lut_pack.py my_luts\ `
  --out out\03_my.bin `
  --deploy-sd E:
```

- **自动色彩空间识别规则**：
  - `.dcp` → 自动 `pre-gamma + srgb + auto-EV`（跳过机内 S 曲线，避免双重叠加反差）
  - 含 `S-Log3` / `V-Log` / `F-Log` / `F-Log2` / `C-Log3` / `N-Log` / `LogC3` 关键字或注释的 `.cube` → 自动 `pre-gamma + 对应 Log 空间 + auto-EV`
  - 普通 Rec.709 / sRGB 创意 `.cube` → 自动 `display + srgb`
- 手动覆盖色彩空间示例：
  ```powershell
  .venv\Scripts\python.exe src\colorlab\convert_lut_pack.py lut1.cube lut2.cube `
    --domain pre-gamma --in-space slog3-sgamut3-cine --auto-ev `
    --out out\03_slog.bin
  ```

### 方式 B：用 JSON 清单（推荐维护长期专题包）

```json
{
  "looks": [
    {
      "name": "HNCS Clean",
      "file": "refs/hncs/HNCS_X2D_II_LookOnly_sRGB.cube",
      "domain": "display",
      "in_space": "srgb",
      "auto_ev": false
    },
    {
      "name": "HNCS X2D2 DCP",
      "file": "refs/hncs/HNCS-Hasselblad-X2D-II.dcp",
      "domain": "pre-gamma",
      "in_space": "srgb",
      "auto_ev": true
    }
  ]
}
```

```powershell
.venv\Scripts\python.exe src\colorlab\convert_lut_pack.py --manifest my_pack.json --out out\02_hncs.bin --deploy-sd E:
```

---

## 2. 单张 `.ARW` 离线全量预演（无需上机试拍）

使用 [render_pack_preview.py](../src/colorlab/render_pack_preview.py)，丢进任意一张 **以标准 ST 拍摄的 `.ARW`（或 `.JPG`）**，即可在电脑上按真机精确硬件模型秒出所有滤镜对比拼图：

```powershell
# 预演默认主力包 (01_daily + 02_hncs 全部 18 款) -> out\previews\
.venv\Scripts\python.exe src\colorlab\render_pack_preview.py DSC05512.ARW

# 预演自定义新包
.venv\Scripts\python.exe src\colorlab\render_pack_preview.py DSC05512.ARW --packs out\03_my.bin
```

- **推荐选片习惯**：挑 3 张风格互补的旧 `.ARW`（强光多彩 + 人像肤色 + 室内弱光）跑一遍预演，满意后再拷上 SD 卡。
- **注意边界**：
  - 预演用 `.ARW` 需为机内 `Standard (ST)` 拍摄（内嵌 `1616×1080` 预览图带精确白平衡与镜头校正，逆向误差仅 `0.012 ΔE00`）；
  - 预览图里已死白到 `255` 的极端过曝高光无法再还原高光滚降，其余肤色/色相/饱和度/反差均与实拍高度一致。

---

## 3. 内置的 6 道防翻车护栏

1. **实锤顺时针 `coef8` 硬件布局 + 9 段 Gamma 横轴**：严格匹配 ILCE-7C FW 2.00 真机寄存器（`0.23～0.55 ΔE00`），彻底杜绝通道错位。
2. **中性灰矩阵行和严格锁死 `[1024, 1024, 1024]`**：与索尼原厂 `FL/FL2/FL3/IN/PT` 一致，彻底根治白位与高光偏蓝/偏粉。
3. **广色域 Log LUT 死黑边角奇异点屏蔽**：自动降权极端合成边角骤降为 `[0,0,0]` 的奇异点，避免矩阵与网格被拉爆。
4. **硬件安全包络 + 近中性网格平滑**：矩阵对角 `≤ 1510`、非对角 `[-460, +350]`、色度增益 `[32, 165]`、5×9×9 网格 `[-48, +48]` 且近中性环限幅 `±12`。
5. **自动质检门禁（`PASS / WARN / FAIL`）**：逐槽核验 `val dE00`、灰轴非预期漂移、矩阵/色度范围与亮度暗部压死比例；任一槽位 `FAIL` 自动阻断写盘与部署。
6. **exFAT 8.3 文件名与容量强制校验**：强制校验输出文件为 8.3 短名（≤8 字符主干 + `.bin`），单包上限 **14 款**（机内最多挂载 **13 包 = 182 款**）。

---

## 4. 上机热切步骤

1. 确认 `.bin` 已拷入 SD 卡根目录 `/ZVC/`（如 `03_my.bin`）。
2. 插卡开机 → 进菜单 `Mods → A7C Look Pack`：
   - 新增或改名 `.bin` 后，先点一次 **`Scan /ZVC List`** 实时刷新真实包名（零 Flash 写入）；
   - 选中目标包加载（若只是覆盖了同名旧包，直接重新点选该包即可刷新机身缓存）。
3. 切到 `Mods → A7C Look` 即可直接看到新包的真实滤镜名并拍摄。
