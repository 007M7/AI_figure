# AI Figure 固件 · ESP-IDF 6.1.0（`0.5.21` 冻结候选 RC）

当前版本 **`0.5.21`（RC，代码审阅通过，待硬件上板验收后正式冻结）**。  
V2 主板使用 `ESP32-C3-WROOM-02-N4`（4 MB Flash，无 PSRAM），V1 为 `ESP32-C3-MINI-1-H4X`，两版沿用相同 GPIO。

完整硬件交接说明、改动表、刷板红线与 4 项上板验收清单见 **[docs/firmware-handoff-0.5.21-rc-2026-12-21.md](../../docs/firmware-handoff-0.5.21-rc-2026-12-21.md)**；完整通信协议见 **[docs/firmware-0.5.21-protocol.md](../../docs/firmware-0.5.21-protocol.md)**；变更记录见 **[docs/firmware-0.5.21-changelog.md](../../docs/firmware-0.5.21-changelog.md)**。

## 管脚速查

| 功能 | GPIO | 说明 |
| --- | ---: | --- |
| PDM 麦克风 DATA / CLK | 0 / 6 | LMD2718T261-OA1，L/R 接 GND |
| 功放 BCLK / WS / DIN | 4 / 5 / 7 | NS4168，16 位 Philips I2S，左右复制同一单声道 |
| 功放 CTRL | 10 | 低电平关断，高电平选右声道 |
| PTT 录音键 | 3 | 外部 100 kΩ 上拉，按下接地；深睡唯一唤醒脚 |
| 状态 LED | 8 | V2 已移除 LED；驱动保留熄灯兼容（低电平点亮） |
| 电池 ADC | 1 | VBAT 经 1 MΩ / 1 MΩ 分压 + 100 nF |
| USB 检测 | 20 | VBUS 经 68 kΩ / 100 kΩ 分压；不可唤醒深睡 |
| USB Serial-JTAG | 18 / 19 | 烧录与日志；应用不使用 UART |
| BOOT 焊盘（`TP3`） | 9 | 与 `EN`（`TP1`）配合进 ROM 下载模式 |

## 0.5.21 关键变化

- 音频格式：**16 kHz / PCM16LE / 单声道**；上行每包 **40 ms（640 样本 / 1280 B）**，服务端兼容 100 ms；下行每包 100 ms（3200 B），预缓冲 `300 ms`，环形缓冲 `512 ms`。
- 新增 `{"t":"played","seq":N,"ms":M,"complete":true/false}` 实际播放回执（F1），并在 `hello` 声明 `caps:["played"]` 与 `buf:{"pre_ms":300,"ring_ms":512,"up_ms":40}`（F2）。
- 播放中收到任何 `error` 立即清环停 I2S 回 `IDLE` 并发 `played(complete:false)`（F3）；全部错误码按不透明 UTF-8 处理、不重试不重连（F4）。
- 严格拒绝过期 `seq` 的二进制帧与旧 `audio_begin`/`audio_end`（F5）。
- 移除旧固件内置"咕噜"冒泡合成（`bubble.cpp`/`bubble.h` 已删除），思考音改由服务端音频流下发（F6）。
- 串口日志不再打印 `asr`、`reply`、`compliance` 或 `error.msg` 文本；NVS 仅保留 `net`、`control`（F7）。

## 构建与主机测试

1. 从 `secrets.h.example` 复制并填写本地 `secrets.h`（严禁提交或上传）。
2. 确保 `TEMP`/`TMP` 为纯 ASCII 路径，执行 ESP-IDF `6.1.0` 构建：

```powershell
.\tools\build.ps1
```

3. 主机侧回归测试（需要 `g++` 与 Python 3；`test_ble_control.py` 需传入构建生成的 `cJSON` 目录）：

```powershell
python tools\test_fw_0521.py
python tools\test_session_recovery.py
python tools\test_battery_adc.py
python tools\test_button.py
python tools\test_ble_control.py --cjson-dir <managed_components\espressif__cjson\cJSON>
g++ -std=c++17 -Wall -Wextra -Werror tests\host_tests.cpp pdm_filter.cpp -o host_tests.exe && .\host_tests.exe
```

## 烧录红线

- 分区：`ota_0 @ 0x20000` 存正式固件（`0.5.21` 镜像 `1,367,424 B`），`ota_1 @ 0x200000` 存压测固件。
- **严禁整片擦除**；**动板前必须先整片备份 4 MiB**；**严禁刷入合成凭据测试镜像**；刷写后读回校验。
