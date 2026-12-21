# 小鲸 V2 硬件固件交接说明 · `0.5.21-rc`（给硬件同事）

> **日期**：2026-12-21  
> **状态**：**冻结候选（RC）** — 代码审阅已全部通过，**暂未正式冻结、暂未刷板**  
> **分支**：`007M7/AI_figure` → `release/esp32-0.5.21-rc-20261221`  
> **SDK**：ESP-IDF `6.1.0`（目标芯片 `esp32c3`）

---

## 1. 一句话现状与版本演进

- 当前代码已满足 `0.5.21` 全部功能与隐私要求（F1–F8），并通过 6 套主机回归与 ESP-IDF `6.1.0` 双编译（合成 + 正式）。
- 因现有测试主板故障（USB `Port Reset Failed`），**上板验收尚未执行**。等主板修好或换新后，完成第 5 节的 **4 项上板测试**再正式冻结并刷板。
- **演进路径**：`0.5.17`（公开交接基线） → `0.5.18`（PDM DMA 重复字修复） → `0.5.19`（上行改 40 ms） → `0.5.20`（空闲堆连续 4 次低值才重启，已过 24 h 压测） → **`0.5.21`（F1–F8 对齐最新服务端）**。

---

## 2. V2 主板硬件与电源核对表

- **模组**：`ESP32-C3-WROOM-02-N4`（单核 RISC-V 160 MHz，4 MB Flash，无 PSRAM；与 V1 `MINI-1-H4X` 引脚一致）。
- **已定设计取舍**：无 LED、无 NTC、电池自带保护板、无 OTA（仅 `esptool` 线刷）、不开 Secure Boot / Flash 加密、严格半双工（仅按键打断，无回声消除）、设备端不做 AI 推理。

| 功能 | GPIO | 硬件说明 |
| --- | ---: | --- |
| PDM 麦克风 DATA / CLK | 0 / 6 | LMD2718T261-OA1，L/R 接地；软件抽取到 16 kHz PCM |
| 功放 BCLK / WS / DIN | 4 / 5 / 7 | NS4168，16 位 Philips I2S，左右声道复制同一单声道 |
| 功放 CTRL | 10 | 低电平关断，高电平选右声道 |
| PTT 键（唯一用户按键） | 3 | 外部 100 kΩ 上拉，按下接地；**深睡唯一唤醒脚** |
| 电池电压检测 | 1 | `ADC1_CH1`，VBAT 经 1 MΩ / 1 MΩ 分压 + 100 nF 滤波 |
| USB 插入检测 | 20 | VBUS 经 68 kΩ / 100 kΩ 分压；**不能唤醒深睡** |
| USB Serial-JTAG | 18 / 19 | 烧录与日志（`VID_303A&PID_1001`），无 UART 排针 |
| `BOOT` / `EN` 焊盘 | `9` / `CHIP_EN` | 按住 `BOOT` 点按 `EN` 进 ROM 下载模式（测试板背面有丝印） |

**电源与休眠规则**：
- 插 USB 时保持在线，不因空闲深睡。
- 纯电池待机 **20 分钟**进深睡；低于 **3.6 V 持续 3 s** 进低压深睡；恢复需 **≥ 3.8 V 或插 USB**。
- 深睡仅允许 **PTT 键（GPIO3）** 唤醒；插 USB 不唤醒。
- 无线仅支持 **2.4 GHz Wi-Fi** + BLE（常驻管理服务 + 开机按住键 3 s 独立配网）。

---

## 3. `0.5.21` 核心改动速览（F1–F8）

| 项 | 改动摘要 | 对硬件/联调的意义 |
| --- | --- | --- |
| **F1 播放回执** | 每个 `seq` 发且只发一次 `{"t":"played","seq":N,"ms":M,"complete":true/false}`，`ms` 按 I2S DMA 实际输出样本计算（扣静音预填与欠载） | 上板核对与录音实测误差 `≤ 60 ms` |
| **F2 握手声明** | `hello` 新增 `"caps":["played"]` 和 `"buf":{"pre_ms":300,"ring_ms":512,"up_ms":40}`；`WS_TEXT_MAX` 扩至 `384 B` | 服务端参数**无需跟着改** |
| **F3 出错即清空** | 播放中收到任何 `error` 立即清环、停 I2S/关功放、回 `IDLE`，发 `played(complete:false)`，**不播错误提示音** | 上板核对收到 `error` 到无声 `≤ 100 ms` |
| **F4 错误码安全** | 错误码扩至 `64 B`、顶层 JSON 解析、UTF-8 截断不破字符；所有错误回 `IDLE`、不重试、不重连、不读 `msg` | 遇到中文/未知错误码不崩溃、不死循环 |
| **F5 过期 `seq`** | `abort` 后丢弃全部旧音频帧；只接受严格递增的新 `audio_begin` | 打断时无旧声窜入 |
| **F6 思考音** | 删除内置"咕噜"冒泡代码（`bubble.cpp`/`bubble.h`）；`cue` 记日志后忽略，思考音统一由服务端下发 | 减少无用音频逻辑 |
| **F7 隐私与 NVS** | 串口不打印 `asr` / `reply` / `compliance` / `error.msg` 文本；NVS 仅保留 `net`、`control` | 不落盘用户录音与对话文字 |
| **F8 版本号** | `FW_VERSION` 与 `PROJECT_VER` 统一为 `0.5.21` | `hello.fw` 可直接核对 |

**音频与缓冲参数（均未改动，与服务端对齐）**：
- 双向格式：`16 kHz / PCM16LE / 单声道`
- 上行帧长：`40 ms`（`640` 样本 / `1280 B`，服务端兼容 `100 ms`）
- 下行帧长：`100 ms`（`3200 B`）
- 预缓冲 / 首包突发：`300 ms`（`9600 B`）
- 环形缓冲：`512 ms`（`16384 B`）
- `WAITING` 上限：`60 s`；短按 `< 250 ms` 取消本回合

---

## 4. 分区、构建与刷板红线

### 分区布局（4 MB Flash，严禁改动）

| 分区 | 偏移 | 大小 | 用途 |
| --- | ---: | ---: | --- |
| `nvs` | `0x9000` | `0x6000` | Wi-Fi（`net`）与所有者/服务地址（`control`） |
| `otadata` | `0xf000` | `0x2000` | 启动槽选择 |
| `phy_init` | `0x11000` | `0x1000` | 射频校准 |
| `ota_0` | `0x20000` | `0x1E0000` | **正式固件**（`0.5.21` 占 `1,367,424 B`，余 `30%`） |
| `ota_1` | `0x200000` | `0x1E0000` | 压测固件 |

### 构建命令（Windows + ESP-IDF `6.1.0`）

1. 将本地真实 `secrets.h` 放入 `firmware/ESP32C3_AI_Voice/`（模板见 `secrets.h.example`，**严禁提交仓库**）。
2. 设置纯 ASCII `TEMP`/`TMP` 后执行：

```powershell
cd firmware\ESP32C3_AI_Voice
.\tools\build.ps1
```

### 正式构建镜像摘要（仅供参考核对，**镜像本身不入库**）

| 产物 | 字节数 | SHA-256 |
| --- | ---: | --- |
| `ai_figure.bin`（`ota_0 @ 0x20000`） | `1,367,424 B` | `9994edeec5b73972f642f39e0b1623bd7a462e50364f1f934a31ba96c3e4e418` |
| `bootloader/bootloader.bin`（`0x0`） | `21,232 B` | `5f49358a03d63e5466a9f32570526060a630867286f1da65c7031ad6dd571ad6` |
| `partition_table/partition-table.bin`（`0x8000`） | `3,072 B` | `1b86379629900670bd43147c3a873a424695a67765fd1bdb28b1bffc21be137a` |
| `ota_data_initial.bin`（`0xf000`） | `8,192 B` | `7d2c7ac4888bfd75cd5f56e8d61f69595121183afc81556c876732fd3782c62f` |

> **刷板 4 条红线**：
> 1. **只刷正式凭据构建的镜像**；合成测试镜像（`79dcf705ecdb6d6c…`）严禁刷入任何真实主板。
> 2. **严禁整片擦除**（保护 `nvs` 与 `phy_init`）；仅更新 `ota_0 @ 0x20000`。
> 3. **动板前必须先做 4 MiB 整片备份**，刷后读回 `1,367,424 B` 校验 SHA-256。
> 4. **需第 5 节 4 项验收通过 + 台账登记 + 用户确认后，才转为正式冻结版**。

```powershell
# 1) 动板前整片备份
python -m esptool --chip esp32c3 --port COMx --baud 460800 read-flash 0x0 0x400000 backup-before-0521.bin
# 2) 仅刷正式应用分区 ota_0
python -m esptool --chip esp32c3 --port COMx --baud 460800 --before default-reset --after hard-reset write-flash --flash-mode dio --flash-size 4MB --flash-freq 80m 0x20000 build-idf61\ai_figure.bin
# 3) 读回校验
python -m esptool --chip esp32c3 --port COMx --baud 460800 read-flash 0x20000 1367424 readback-0521-app.bin
```

---

## 5. 拿到可用主板后的 4 项上板验收清单（正式冻结前提）

| # | 验收项 | 判定标准 | 当前状态 |
| --- | --- | --- | --- |
| 1 | F1 / F3 计时测量 | `played.ms` 与实录时长误差 **≤ 60 ms**；播放中收到 `error` 到完全无声 **≤ 100 ms** | 等板子 |
| 2 | 30 分钟连续对话堆曲线 | 对比 `0.5.20` 空闲堆基线，无持续泄漏或异常软复位 | 等板子 |
| 3 | `AGY-A1-FINAL` D1–D4 | 真机播放与计时用例通过（注：服务端将思考音拼在回复开头，计"已说"时需扣除） | 等板子 |
| 4 | 镜像台账登记 | 将**同一次构建**的正式镜像 SHA-256 写入版本台账（若与 `9994edeec5b73972…` 不同，需重测） | 等板子 |

---

## 6. 配套文档

- 完整通信协议：[firmware-0.5.21-protocol.md](firmware-0.5.21-protocol.md)
- 详细变更对照：[firmware-0.5.21-changelog.md](firmware-0.5.21-changelog.md)
- 设备侧总规格：[AGENT.md](../AGENT.md)
- 固件目录说明：[firmware/ESP32C3_AI_Voice/README.md](../firmware/ESP32C3_AI_Voice/README.md)
