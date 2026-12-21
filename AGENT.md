# ESP32-C3 AI Voice — 设备侧规格（0.5.21 冻结版）

> 硬件以 `hardware/DESIGN_CONSTRAINTS.md` 和对应 V1/V2 版本原理图为准；引脚、电源策略、构建和烧录见 `BUILD.md`。
> 完整线协议见交付根目录 `PROTOCOL.md`。
> 说明：本文同步修正原固件仓 `AGENT.md` 中过时的“上行 100 ms / 1600 样本 / 3200 字节”表述为 0.5.19 起实际采用的 **40 ms / 640 样本 / 1280 字节**（服务器同时兼容 100 ms），并同步 0.5.21 的 F1–F8 变更。

---

## 1. 分工

- **本文件** = 设备侧：设备↔服务器协议、音频播放规则、状态机、资源约束、TLS-PSK、BLE 配网。设备不认识任何云厂商。
- **`SERVER.md`** = 服务器侧：厂商协议（ASR / TTS / LLM）、会话编排、对话历史、密钥。

两边的交界是 §3 的 WS 协议。冲突时以本文件与 `PROTOCOL.md` 为准。

## 2. 当前选型

| 项 | 取值 |
|---|---|
| 主板 | AI_figure 定制板：V1 ESP32-C3-MINI-1-H4X / V2 ESP32-C3-WROOM-02-N4（GPIO 相同）（单核 RISC-V 160 MHz，4 MB flash，无 PSRAM） |
| 固件 | `0.5.21`，ESP-IDF 6.1.0 原生接口，入口 `main.cpp / app_main()` |
| 麦克风 | LMD2718T261 PDM，软件抽取到 16 kHz PCM |
| 功放 | NS4168 I2S，AMP_CTRL 控制关断和声道 |
| 架构 | 设备 ⇄ 自建服务器 ⇄ 云 API。设备只有一条持久 WS |
| 传输 | `wss://` + TLS-PSK（TLS 1.2，纯 PSK 套件）；`SERVER_USE_TLS=0` 退回明文，只用于局域网调试 |

---

## 3. 设备 ↔ 服务器协议

### 3.1 传输

一条持久 WebSocket，开机即连，断线指数退避重连（1 s → 2 s → 4 s → … → 30 s 封顶）。保活用 WebSocket 的 ping/pong 控制帧，30 s 一次，连续两次无 pong 视为断线。

用 opcode 区分控制和音频，不自定义帧头：

```
Binary frame  =  裸 PCM16LE / 16 kHz / 单声道，无任何头部
Text   frame  =  JSON 控制消息
```

设备收到 binary 帧时边从 socket 读边写进播放环形缓冲，不落地完整帧，内存恒定（§6）。

### 3.2 消息

**上行（设备 → 服务器）**

```json
{"t":"hello","dev":"figure-01","fw":"0.5.21","caps":["played"],"buf":{"pre_ms":300,"ring_ms":512,"up_ms":40},"lab":1,"mobile_voice":1,"desktop_standby":1,"mobile_interrupt":1,"volume_control":1,"up_ms":1234,"dc":0,"ud":0}
{"t":"turn_start"}                                      // 按键按下
{"t":"turn_end"}                                        // 按键松开
{"t":"abort"}                                           // 打断（barge-in）
{"t":"played","seq":7,"ms":1240,"complete":true}        // 0.5.21 新增：每个 seq 仅发一次的实际播放回执
```

`turn_start` 与 `turn_end` 之间夹 binary PCM 帧，**40 ms / 640 样本 / 1280 字节**一包（0.5.19 起；服务器同时兼容旧版 100 ms / 3200 字节）。

**下行（服务器 → 设备）**

```json
{"t":"ready","sr":16000}                  // 握手确认
{"t":"cue","name":"thinking"}             // 0.5.21 按 ARCH-02 停用固件冒泡音，记日志后忽略
{"t":"audio_begin","seq":7}               // 之后的 binary 帧属于第 7 回合
{"t":"audio_end","seq":7}                 // 本回合音频结束 → 放空后收尾 → 关功放并回执 played(complete:true)
{"t":"asr","text":"...","final":true}     // 设备静默忽略（0.5.21 不打印串口日志）
{"t":"reply","text":"..."}                // 设备静默忽略（0.5.21 不打印串口日志）
{"t":"compliance","...":"..."}            // 设备静默忽略
{"t":"error","code":"chat_failed","msg":"..."} // 播放中立即清环停 I2S 回 IDLE 并发 played(complete:false)
```

设备必须容忍未知的 `t` 值并静默忽略，好让服务器先行升级。消息只有这几种，设备侧手写顶层 JSON 字符串匹配，不引 JSON 库；`error.code` 按不透明 UTF-8 字符串处理，不解析、不打印、不分支处理 `error.msg`。

### 3.3 三个必须实现的细节

**(a) `seq` 回合号。** 打断时服务器可能还有在途音频帧在 TCP 缓冲里。设备记住当前 `seq` 与本次连接已接收的最大 `seq`：收到单调递增的新 `audio_begin` 才认 `seq` 并开始接收；`abort` 之后到下一个合法新 `audio_begin` 之间的 binary 帧及过期 `audio_begin`/`audio_end` 一律丢弃。

**(b) 背压靠 TCP，不做应用层流控。** 设备只在播放环形缓冲有空间时才从 socket 读，TCP 窗口自然反压到服务器。服务器配合做速率整形：首包突发 300 ms，之后按 1× 实时喂。

**(c) 打断与报错不掐连接。** 发 `{"t":"abort"}` 或收到 `{"t":"error",...}`（含 `authority_unavailable`）均保持 WS 连接不断开、不自动重试。

### 3.4 联调排查顺序

设备和服务器连不通时，按这个顺序往下查，不要跳着猜：

| # | 看什么 | 不对时问题在哪 |
|---|---|---|
| 1 | 串口有没有打印出 IP | WiFi：凭据、是不是 2.4 GHz、信号强度 |
| 2 | 服务器有没有收到 `hello` | WS / TLS 握手：地址、端口、PSK、防火墙 |
| 3 | 服务器有没有收到 binary 帧，每帧是不是 1280 B（40 ms） | 上行打包或掩码 |
| 4 | 服务器说已下发，设备 ring 水位却不涨 | 下行帧解析或背压逻辑 |
| 5 | ring 涨了但没声音或断续 | 音频层和 loop 时序 |

上行帧发不出去时整帧丢弃，不发半帧：WS 帧发一半会破坏帧边界，ASR 丢 40 ms 比整条链路卡死强。

---

## 4. 音频格式和播放

- 双向恒为 **16 kHz / PCM16LE / 单声道**。服务器负责让上游满足这一点，设备不做格式协商；`ready` 里的 `sr` 只用于开机断言，对不上就报错。
- I2S0 的 RX（PDM 录音）和 TX（播放）分开申请，各自只在用的时候开时钟。TX 为 16 位 Philips 立体声，两个声道写同一个单声道 PCM。
- **开始播放**：TX 停着时用静音预填满全部 DMA（也冲掉被打断回复的残留）→ 使能 TX → 拉高 AMP_CTRL → 等 `AMP_WAKE_MS`。
- **正常结束**：补几帧静音把真实音频推出去 → 等 `AMP_TAIL_MS` → 关功放、停 TX → 发送 `{"t":"played","seq":N,"ms":M,"complete":true}`。
- **打断 / 播放中报错**：`audioCutPlayback()` 立刻关功放、停 TX、清空环形缓冲，不保护尾音，按 I2S DMA 实际送出样本数发送 `{"t":"played","seq":N,"ms":M,"complete":false}`。
- **欠载**：TX 开 `auto_clear`，DMA 欠载时硬件输出零。
- **预缓冲**：收到 `audio_begin` 后攒够 `PREBUFFER_BYTES`（300 ms）再起播；回复很短、没攒够就收到 `audio_end` 时，直接播已有的部分。

## 5. 状态机

```cpp
enum class VoiceState {
    IDLE,          // 功放关，等按键。WS 已连接且已收到 ready
    RECORDING,     // 按住：边录边推 40 ms PCM 帧
    WAITING,       // 松开：已发 turn_end，等服务器
    PLAYING,       // 收到 audio_begin，播放中（仍在下载）
    ERROR_STATE,   // WiFi 或 WS 断了。此状态下按键 = 立刻重连
};
```

- 总超时：从 `turn_end` 到收到 `audio_begin` 最多 `WAITING_TIMEOUT_MS`（60 s）。
- `WAITING` 时收到 `error`：立刻回 `IDLE` 并可播短错误提示音，不自动重试、不重连。
- `PLAYING` 时收到任何 `error`（含 `audio_end` 后紧跟 `chat_failed`）：立即清环、停 I2S/关功放、回 `IDLE`，按实际播出的 I2S 样本数发 `played(complete:false)`；不排错误提示音以保证 `< 100 ms` 静默。
- **思考音（ARCH-02 / F6）**：0.5.21 停用固件自带的"咕噜"冒泡合成（`bubble.*` 已移除），思考音统一由服务器以 PCM 下行音频流（`THINKING_CLIP_PATH`）下发。
- **打断**：任意非 `IDLE` 状态按下按键 → 先发 `{"t":"abort"}` → 立刻关功放并清环 → 发 `played(complete:false)` → 丢弃后续旧 `seq` binary 帧直到下一个合法 `audio_begin` → 进 `RECORDING`。

## 6. 资源和实时约束

400 KB SRAM，无 PSRAM。

1. **音频循环内不动态分配内存。** 播放环形缓冲是静态数组：`RING_BYTES` = 16 KB（512 ms）。
2. **极简 WebSocket 客户端**：边从 socket 读边写进环形缓冲，`WS_TEXT_MAX` = 384 B。
3. **实时路径上不用浮点。** 提示音使用查表与定点相位累加，PDM 滤波使用定点。
4. **空闲堆遥测（0.5.20 起）**：非录放音期间约每 10 s 打印 `[TLM]`；仅在 `IDLE`/`ERROR_STATE` 且未录放音时，连续 4 次最大连续块低于 `HEAP_MIN_MAXALLOC` 才触发软复位。

## 7. TLS-PSK、隐私与 NVS

- TLS 1.2 纯 PSK 套件（`Q-01` 共用一把 PSK，量产前再评定）。
- **隐私（F7）**：设备不保存任何录音、识别文字或回复，不写 Flash；正式版串口日志不打印对话文字与 `error.msg`；NVS 仅保留 `net/*` 与 `control/*`（加 ESP-IDF Wi-Fi/PHY 底层分区）。

## 8. BLE 配网与离线管理 / 历史演进

- 保留 0.5.17–0.5.20 全部 BLE 配网与离线管理、USB 在线 / 纯电池 20 分钟深睡、短按 `< 250 ms` 取消、PDM 修复（0.5.18）、40 ms 上行（0.5.19）与空闲堆重启规则（0.5.20）。
- 分区保持不变：正式固件在 `0x20000`（`ota_0`），压测固件在 `0x200000`（`ota_1`）。
