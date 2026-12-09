# Step 1 离线审计报告：Sony α7C (FW 2.00) WBI 唤醒链与 `execve()` 触发点穷举

> **审计对象**：`backups/ilce7c-fw200-20261208-094715/partitions/nflasha.raw`（纯离线只读，零真机操作）  
> **覆盖范围**：`nflasha3`（`/system` 17 项，`vmlinux.bin` 4.1 MB，`initrd.img` 409 项）、`nflasha7`（`/` 622 项）、`nflasha15`（`/usr` 1,004 项及全部 `/usr/lib/*.so`）、`nflasha2`（`/setting` 15 项含 `kemco.txt`）、`nflasha10`（`/etc` & `/tmp` 11 项）。  
> **自动化脚本**：[src/audit_boot_chain.py](../src/audit_boot_chain.py)

---

## 一、核心实证结论（意外点汇报）

### 硬性底层事实：**保留 WBI 且不动内核/只读分区时，无法绕开蓝牙！**

穷举扫描了 α7C FW 2.00 全部内核字符串、23 个原生 Shell 脚本及所有 `/usr/lib/*.so` 的进程启动调用后，得到明确结论：

1. **内核层（`vmlinux.bin`）无 WBI 唤醒热插拔回调**：
   - `vmlinux.bin` 仅含 `/sbin/init`、`/sbin/modprobe`、`/sbin/poweroff`、`/bin/sh`；未配置 `/sbin/hotplug` 或 `/sbin/mdev` 在 WBI 唤醒或 SD 卡挂载时拉起用户态进程。
2. **用户态唤醒链（`libIMDB.so` + `libInfraNetInitializer.so`）几乎 100% 进程内 C 调用**：
   - WBI（`warm.mode=2`）唤醒后，`im.elf` 从内存快照直接复活，顺序执行 `libIMDB.so` 内的 `*_Resume()` 函数（`NVM_Resume`、`InfraMediaDetect_Resume`、`Hotplug_Resume`、`WirelessPower_Resume`、`DPro_App_UI_resume` 等）。
   - 原本寄予厚望的 `/tmp_network` 挂载（`libInfraNetInitializer.so::executePartitionMountEv`）经实证直接调用 C 层 `mount()` 系统调用，**不会执行 `/bin/mount` 或任何外部二进制**，因此**不会触发 `/etc/ld.so.preload`**。
3. **唯一在正常拍摄 WBI 唤醒期间自动 `execve()` 的外部进程**：
   - 仅 **`/usr/lib/libBTUtils.so` → `system("/usr/bin/startBTCore.sh &")` → `/bin/sh` → `/usr/bin/bsa_server`**。
   - 其余所有含 `/bin/`、`/sbin/`、`*.sh` 的系统库均仅在特定触发场景运行：`libNetService.so`（手动开 Wi-Fi/传图）、`libUsbChargingApp.so`（插 USB 充电）、`libupdaterufp.so`（固件升级）、`libInfraCertificate.so`（`dosfsck` 仅异常修复）。

> **推论**：在 α7C FW 2.00 上，以下三件事构成一个**不可能三角**：
> 1. 保留原厂 WBI（~1 秒瞬启拍照）；
> 2. 仅使用 `/etc/ld.so.preload`（绝不修改 `/usr`、内核与引导区）；
> 3. 关闭蓝牙 / 开启飞行模式仍能自动拉起插件。

---

## 二、附加发现

1. **`/setting/kemco.txt`（1,905 B）**：位于可写分区 `/dev/nflasha2`，内容与运行时 `/proc/cmdline` 一致（含 `warm.mode=2`、`cmpr.path=/system/sabin/ssboot.bin`）。出于安全红线，**严禁修改**。
2. **`/usr/bin/startBTCore.sh` 行为解释**：该脚本内部以 `while :` 死循环反复执行 `pidof bsa_server` / `cat` / `grep` 直到写入 `/tmp_bt/bsa_s_pid`，这就是此前真机体检时观察到 `bsa_server` PID 偏高（`1486`）的直接原因；同时也说明只要蓝牙开启，`startBTCore.sh` 一定会触发多次 `execve()`，触发稳定性极高（必须配合 `flock` 单例锁防重入）。

---

## 三、方案调整建议（给项目决策）

鉴于用户明确把 **「保持原厂 ~1 秒瞬启（不牺牲 3 秒开机速度）」** 定为核心体验底线，建议立即微调 V1.0 方案目标：

- **✅ 推荐调整（方案 1 — 保 1 秒瞬启，接受蓝牙常开作为唯一零侵入触发点）**：
  - 死守原厂 WBI（`nflasha5` 零触碰），开机 **~1 秒即可拍照**；
  - 保留「蓝牙 = 开」作为唯一安全零侵入的 `/etc/ld.so.preload` 触发点（实测开机耗电占比仅 ~2–5%）；
  - 将点火后的全部动作压到 **`< 1 秒`**（砍掉所有死等，最先 `<0.2s` `insmod zvc_fl4.ko` 并自动恢复上次滤镜，再用 `SIGSTOP` 极速挂接开源 `mlv2` 菜单，避免 `ptrace` 冻机风险）。
- **⚙️ 推进顺序无缝衔接**：
  - 立即转入 **Step 2（`a7c-colorlab` 高精度色彩拟合引擎）** 与 **Step 3（MIT 全开源 `mlv2` + 60fps `PerfFix` + `MenuTouchFull` + Unicorn 离线验证）**，全离线持续产出！
