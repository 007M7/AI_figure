# ESP32-C3 固件 `0.5.21` 通信协议

> 本文定义设备与服务端之间的 WebSocket 控制与音频协议（含 `0.5.21` 新增 F1–F8）。  
> 与历史文档中“上行 100 ms”旧文冲突时，以本文为准（服务端同时兼容 40 ms 与 100 ms 上行）。

---

## 1. 传输与音频格式

- **链路**：单条持久 WebSocket（`wss://` over TLS 1.2 纯 PSK 套件；`SERVER_USE_TLS=0` 仅限局域网明文调试）。断线指数退避重连 `1 s → 30 s` 封顶；Ping/Pong 间隔 `30 s`，Pong 超时 `70 s`。
- **帧类型**：
  - `Binary frame`：裸 **PCM16LE / 16 kHz / 单声道**，无头部。
  - `Text frame`：UTF-8 JSON 控制消息（单帧上限 `WS_TEXT_MAX = 384 B`，无堆分配顶层 JSON 扫描）。
- **缓冲与分包参数（与服务端一致，本次未改）**：

| 参数 | `0.5.21` 真实值 | 对应样本 / 字节 | 服务端常量 |
| --- | ---: | --- | --- |
| 上行帧长 | `40 ms`（`buf.up_ms`） | `640` 样本 / `1280 B`（兼容 `100 ms`） | — |
| 下行帧长 | `100 ms` | `1600` 样本 / `3200 B` | `FRAME_MS = 100` |
| 首包预缓冲 / 突发 | `300 ms`（`buf.pre_ms`） | `9600 B` | `BURST_MS = 300` |
| 设备环形缓冲 | `512 ms`（`buf.ring_ms`） | `16384 B` | `DEVICE_RING_MS = 512` |
| 单程延迟估算兜底 | — | — | `one_way_ms = 40` |

---

## 2. 上行消息（设备 → 服务器）

### 2.1 `hello`（连上 WS 后首帧）

```json
{
  "t": "hello",
  "dev": "figure-01",
  "fw": "0.5.21",
  "caps": ["played"],
  "buf": {
    "pre_ms": 300,
    "ring_ms": 512,
    "up_ms": 40
  },
  "lab": 1,
  "mobile_voice": 1,
  "desktop_standby": 1,
  "mobile_interrupt": 1,
  "volume_control": 1,
  "up_ms": 1234,
  "dc": 0,
  "ud": 0
}
```

- `fw`：`"0.5.21"`（可带构建后缀）。
- `caps`：声明支持 `"played"` 播放回执。
- **两个 `up_ms` 说明**：顶层 `up_ms` 为 0.5.17+ 既有的开机运行时间（ms）；`buf.up_ms` 才是上行分包时长（`40 ms`）。服务端读取分包时长时必须读 `buf.up_ms`。
- `dc`：上次断连码（`0=BOOT, 1=PARTIAL_WRITE, 2=TCP_LOST, 3=PONG_TIMEOUT, 4=REMOTE_CLOSE, 5=OTHER`）。
- `ud`：累计上行丢帧数。

### 2.2 `turn_start` / `turn_end` / `abort`

- `{"t":"turn_start"}`：按键按下开始录音，随后推送 40 ms 二进制 PCM 帧。
- `{"t":"turn_end"}`：按键松开（录音满 `250 ms` 时先发出尾帧再发此消息）。
- `{"t":"abort"}`：打断（物理打断、`lab_interrupt`、短按 `< 250 ms` 取消、或 `WAITING` 60 s 超时）。**先发 `abort` 再关功放**，不切断连接。

### 2.3 `played`（`0.5.21` 新增，F1）

```json
{"t":"played","seq":7,"ms":1240,"complete":true}
```

- 每个被接受的 `audio_begin(seq)` **发且只发一次**：
  - `complete: true`：收到匹配的 `audio_end`、缓冲放空并完成 DMA 排空与关功放后发送；`ms` 为实际写入样本换算的毫秒数。
  - `complete: false`：物理打断、`lab_interrupt`、播放中收到 `error`（F3）、`enterError`（连接仍活时）或防御性新录音时，在立即停播清环后发送；`ms` 取 `min(已写入样本, I2S DMA 实际送出样本)`。
- 服务端注记：若服务端将思考音拼在同一 `seq` 回复开头，`ms` 包含思考音时长，记"已说"前需先扣除。
- 未收到 `audio_begin` 的回合不发 `played`。旧服务端会忽略未知 `t`，不影响现网。

### 2.4 `lab_status` / `lab_result`（沿用 0.5.17+）

- `lab_status`：`{"t":"lab_status","state":"IDLE|REC|WAIT|PLAY|ERR","usb":0|1,"mv":4100,"rssi":-42,"volume":78}`
- `lab_result`：`{"t":"lab_result","id":"<32位小写hex>","status":"running|completed|failed|rejected","code":"..."}`

---

## 3. 下行消息（服务器 → 设备）

| `t` | 关键字段 | 设备行为 |
| --- | --- | --- |
| `ready` | `sr`（须为 `16000`） | 重置 `s_lastSeq = -1` 与活跃播放态，进 `IDLE`（重复 `ready` 不打断录音） |
| `audio_begin` | `seq`（非负 int32，连接内严格递增） | 仅在 `WAITING` 且 `seq >= 0 && seq > s_lastSeq` 时接受；否则忽略 |
| （Binary） | 裸 PCM16LE 16 kHz 单声道 | 仅在接收门控开启时入环；否则丢弃以保帧边界（F5） |
| `audio_end` | `seq` | 仅当 `s_seqActive && seq == s_seq` 时标记结束，排空后发 `played(complete:true)` |
| `cue` | `name` | **F6**：记日志后一律忽略，不再播固件内置"咕噜"冒泡音 |
| `asr` / `reply` / `compliance` | — | **F7**：静默忽略，串口不打印文本 |
| `error` | `code`, `msg` | **F3 / F4 / F7**：`code` 按不透明 UTF-8 解析（最长 `63 B`，截断不破多字节字符），绝不解析/显示/朗读/打印 `msg`。`PLAYING` 下立即清环停 I2S 回 `IDLE` 并发 `played(complete:false)`（不播提示音）；`WAITING` 下回 `IDLE` 并可播短提示音。所有错误码均不自动重试、不重连 |
| `lab_identify` / `lab_voice` / `lab_interrupt` / `lab_volume` | `id`、`volume` | 沿用 0.5.17+；`lab_interrupt` 同步发 `played(complete:false)` |
| 未知 `t` | — | 静默忽略 |

---

## 4. `seq` 生命周期与隐私

- `ready` 或断线重置 `s_lastSeq = -1`；`abort` 或 `PLAYING` 期间 `error` 立即关闭音频接收并清空缓冲，旧帧与旧 `audio_begin`/`audio_end` 全部拒收，直到收到严格递增的新 `audio_begin`。
- 设备不落盘任何录音、ASR 或回复文本；NVS 仅保留 `net` 与 `control`；串口不打印对话文本与 `error.msg`。
