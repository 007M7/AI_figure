# CHANGELOG — 固件 `0.5.21-rc`（相对 `0.5.20-idle-heap`）

- **基线**：正式固件 `0.5.20-idle-heap`（`ota_0 @ 0x20000`，镜像 `1,367,408 B`，SHA-256 `dda419b8991a42336a3b4ccacd4da69f2b4c4006ecf6a404472c79f14f93f422`）
- **目标**：`0.5.21`（RC 冻结候选，ESP-IDF `6.1.0`，目标 `esp32c3`）
- **前序分支演进**：`0.5.17-handoff` → `0.5.18`（PDM 重复字修复） → `0.5.19`（上行改 `40 ms`） → `0.5.20`（空闲堆连续 4 次低值重启） → `0.5.21`（F1–F8）

---

## F1–F8 逐项改动

| 编号 | 要求 | `0.5.20-idle-heap` 现状 | `0.5.21` 改动 | 涉及文件 |
| --- | --- | --- | --- | --- |
| **F1** | 每个 `seq` 仅发一次 `played`，`ms` 按 I2S 实际输出样本计 | 无 `played` 回执；无 DMA 完成计数 | 注册 `on_sent`/`on_send_q_ovf` 实现 `audioTxClockedSamples()`；新增 `protoBuildPlayed()` 与唯一入口 `emitPlayed()`（播完发 `complete:true`，中断/报错发 `complete:false` 并取 `min(已写入, DMA 送出)`） | `audio_io.h`、`audio_io.cpp`、`proto.h`、`proto.cpp`、`session.cpp` |
| **F2** | `hello` 声明 `caps` 与 `buf` | 局部缓冲 `256 B`，无 `caps`/`buf` | `config.h` 派生 `UPLINK_CHUNK_MS=40`、`RING_MS=512`、`PREBUFFER_MS=300` 并将 `WS_TEXT_MAX` 扩至 `384`；`hello` 新增 `"caps":["played"]` 和 `"buf":{"pre_ms":300,"ring_ms":512,"up_ms":40}` | `config.h`、`proto.cpp`、`session.cpp` |
| **F3** | 播放中收到 `error` 立即清环停 I2S 回 `IDLE` | 仅 `WAITING` 处理 `error` | `PLAYING` 下收到 `error` 立即 `stopAudioAll(true)`、置 `IDLE`、发 `played(complete:false)`、不排 `cueError()`，满足 `< 100 ms` 无声要求 | `session.cpp` |
| **F4** | 错误码回 `IDLE`、不重试不重连、不读 `msg`、支持 UTF-8 | `name[24]` 易截断；旧 `findValue()` 无嵌套隔离 | `name[64]`；`findValue()` 升级为零堆分配顶层 JSON 扫描器；`readStr()` 截断时不破 UTF-8 多字节字符；只读 `code` 不读 `msg` | `proto.h`、`proto.cpp`、`session.cpp` |
| **F5** | `abort` 后丢弃旧 `seq` 音频直到新 `audio_begin` | 缺 `s_lastSeq` 单调递增校验 | 新增 `s_lastSeq`（`READY`/`enterError` 重置 `-1`）；仅接受 `WAITING` 且 `seq >= 0 && seq > s_lastSeq` 的 `audio_begin` | `session.cpp` |
| **F6** | 停用固件内置"咕噜"思考音 | 仍编入 `bubble.cpp` | 移除 `bubble.cpp`/`bubble.h` 及全部调用；`CUE` 记日志后忽略，改由服务端下发音频流 | `main/CMakeLists.txt`、`session.cpp`（删 `bubble.*`） |
| **F7** | 隐私与 NVS 约束 | 串口打印完整 `asr`/`reply`/`error` JSON | 删除 `ASR`/`REPLY` 打印；`ERROR_MSG` 仅打 `code` 不打 `msg`；NVS 仅保留 `net`、`control` | `session.cpp` |
| **F8** | `hello.fw` 为 `0.5.21` | `0.5.20-idle-heap`（`CMakeLists.txt` 停在 `0.5.18-pdm-fix`） | `FW_VERSION` 与 `PROJECT_VER` 统一改为 `0.5.21` | `config.h`、`CMakeLists.txt` |

---

## 附加与不变项

- 新增 `tools/test_fw_0521.py` 覆盖 F1–F8 真实 RFC 6455 帧测试；更新 `tools/test_session_recovery.py` 移除 `bubble.h` 依赖；更新 `tests/host_tests.cpp` 对齐 `0.5.18+` PDM 重复字格式。
- 同步根 `AGENT.md` 与注释中的 `100 ms` → `40 ms` 上行说明及 `60 s` 等待超时说明。
- **保持不变**：半双工与 `250 ms` 短按取消、`WAITING_TIMEOUT_MS=60000`、USB 在线 / 纯电池 20 分钟深睡与 `3600 mV/3 s` 低压保护、常驻 BLE 管理与独立配网、分区布局（`ota_0 @ 0x20000` / `ota_1 @ 0x200000`）、`0.5.20` 空闲堆重启规则、TLS-PSK（`Q-01`）。
