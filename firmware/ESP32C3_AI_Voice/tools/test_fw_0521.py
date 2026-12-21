"""Comprehensive host-side verification for firmware 0.5.21 requirements F1-F8.

Compiles real session.cpp, proto.cpp, net_ws.cpp, ring.cpp, and button.cpp
with native g++ (-std=c++17 -Wall -Wextra -Werror) and drives real RFC 6455
WebSocket frames through transportRead/transportWrite. Never reads secrets.h.
"""
from pathlib import Path
import json
import re
import shutil
import subprocess
import tempfile

project = Path(__file__).resolve().parents[1]
compiler = shutil.which("g++")
if not compiler:
    raise SystemExit("A native g++ compiler is required")

# ---------------------------------------------------------------- Static checks (F7, F8)
cmake_text = (project / "CMakeLists.txt").read_text(encoding="utf-8")
assert 'set(PROJECT_VER "0.5.21")' in cmake_text, "CMake PROJECT_VER must be 0.5.21"
main_cmake = (project / "main" / "CMakeLists.txt").read_text(encoding="utf-8")
assert "bubble.cpp" not in main_cmake, "bubble.cpp must be removed from main/CMakeLists.txt"
assert not (project / "bubble.cpp").exists(), "bubble.cpp must be removed"
assert not (project / "bubble.h").exists(), "bubble.h must be removed"

nvs_namespaces = set()
for cpp in sorted(project.glob("*.cpp")):
    text = cpp.read_text(encoding="utf-8", errors="ignore")
    for m in re.finditer(r'nvs_open\(\s*"([^"]+)"', text):
        nvs_namespaces.add(m.group(1))
assert nvs_namespaces <= {"net", "control"}, f"Unexpected NVS namespaces: {nvs_namespaces}"
assert nvs_namespaces == {"net", "control"}, f"Expected net & control NVS namespaces, got {nvs_namespaces}"
print(f"PASS: static checks (PROJECT_VER=0.5.21, bubble removed, NVS={sorted(nvs_namespaces)})")

stubs = {
    "platform.h": """#pragma once
#include <cstdint>
#include <cstdio>
#include <cstring>
extern uint32_t nowMs;
inline uint32_t appMillis() { return nowMs; }
inline void appDelay(uint32_t n) { nowMs += n; }
""",
    "secrets.h": """#pragma once
#define DEVICE_ID "test-fw-0521"
#define SERVER_HOST "test.invalid"
#define SERVER_PORT 8766
#define SERVER_WS_PATH "/"
#define SERVER_USE_TLS 0
""",
    "driver/gpio.h": """#pragma once
#include <cstdint>
using gpio_num_t = int;
struct gpio_config_t { uint64_t pin_bit_mask; int mode; int pull_up_en; };
constexpr int GPIO_MODE_INPUT = 1, GPIO_PULLUP_DISABLE = 0;
extern int level;
inline int gpio_get_level(gpio_num_t) { return level; }
inline int gpio_config(const gpio_config_t*) { return 0; }
""",
    "esp_err.h": "#pragma once\n#include <cassert>\n#define ESP_ERROR_CHECK(x) assert((x)==0)\n",
    "esp_netif_ip_addr.h": "#pragma once\nstruct esp_ip4_addr_t { unsigned addr; };\n",
    "esp_random.h": "#pragma once\ninline unsigned esp_random() { return 0x11223344u; }\n",
    "lwip/sockets.h": """#pragma once
struct fd_set { int fd; };
struct timeval { long tv_sec, tv_usec; };
#define FD_ZERO(p) ((p)->fd=-1)
#define FD_SET(n,p) ((p)->fd=(n))
#define FD_ISSET(n,p) ((p)->fd==(n))
inline int select(int,fd_set*,fd_set*,fd_set*,timeval*) { return 1; }
""",
}

harness = r'''
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <string>
#include <vector>

#include "config.h"
#include "audio_io.h"
#include "cue.h"
#include "device_settings.h"
#include "led.h"
#include "net_wifi.h"
#include "net_ws.h"
#include "power.h"
#include "proto.h"
#include "ring.h"
#include "session.h"
#include "transport.h"

uint32_t nowMs = 1000;
int level = 1;

// Fake device settings / wifi / power / led / cue / audio
const char *deviceServerHost() { return "127.0.0.1"; }
uint16_t deviceServerPort() { return 8766; }
bool netWifiIsUp() { return true; }
int32_t netWifiRssi() { return -42; }
void netWifiForceRetry() {}
bool powerUsbPresent() { return true; }
int powerBatteryMv() { return 4100; }
void powerNoteActivity() {}
void ledSet(LedMode) {}
void ledUpdate() {}

static int g_cueLinkUp = 0, g_cueLinkDown = 0, g_cueErr = 0, g_cueIdentify = 0;
void cueLinkUp() { ++g_cueLinkUp; }
void cueLinkDown() { ++g_cueLinkDown; }
void cueError() { ++g_cueErr; }
bool cueIdentify() { ++g_cueIdentify; return true; }

static bool g_capturing = false, g_playing = false;
static uint16_t g_gain = OUTPUT_GAIN_DEFAULT;
static uint32_t g_writtenSamples = 0;
static uint32_t g_dmaLagSamples = 0;  // simulated unclocked samples still in DMA
static uint32_t g_totalAudioStarts = 0;
static uint32_t g_totalAudioWrites = 0;

bool audioIsCapturing() { return g_capturing; }
bool audioIsPlaying() { return g_playing; }
bool audioStartCapture() { g_playing = false; g_capturing = true; return true; }
void audioStopCapture() { g_capturing = false; }
bool audioStartPlayback() {
  g_capturing = false;
  g_playing = true;
  g_writtenSamples = 0;
  ++g_totalAudioStarts;
  return true;
}
void audioStopPlayback() { g_playing = false; }
void audioCutPlayback() { g_playing = false; }
size_t audioRead(int16_t *dst, size_t n, uint32_t) {
  if (!g_capturing) return 0;
  n = std::min(n, (size_t)FRAME_SAMPLES);
  std::fill_n(dst, n, int16_t(123));
  nowMs += 20;
  return n;
}
size_t audioWrite(const int16_t *, size_t n, uint32_t) {
  if (!g_playing) return 0;
  g_writtenSamples += (uint32_t)n;
  g_totalAudioWrites += (uint32_t)n;
  nowMs += 20;
  return n;
}
uint32_t audioTxUnderruns() { return 0; }
uint32_t audioTxClockedSamples() {
  return g_writtenSamples > g_dmaLagSamples ? (g_writtenSamples - g_dmaLagSamples) : 0;
}
void setOutputGain(uint16_t g) { g_gain = g > 256 ? 256 : g; }
uint16_t getOutputGain() { return g_gain; }

// Fake TCP transport carrying real RFC 6455 frames
static bool g_tcpUp = false;
static std::deque<uint8_t> g_rxWire;
static std::vector<uint8_t> g_txAccum;
static std::vector<std::string> g_txTexts;
static std::vector<std::vector<uint8_t>> g_txBins;
static uint32_t g_connectCount = 0;

static void pushServerFrame(uint8_t opcode, const uint8_t *data, size_t len) {
  g_rxWire.push_back(uint8_t(0x80 | opcode));
  if (len < 126) {
    g_rxWire.push_back(uint8_t(len));
  } else {
    assert(len <= 65535);
    g_rxWire.push_back(126);
    g_rxWire.push_back(uint8_t((len >> 8) & 0xFF));
    g_rxWire.push_back(uint8_t(len & 0xFF));
  }
  for (size_t i = 0; i < len; ++i) g_rxWire.push_back(data[i]);
}
static void pushServerText(const std::string &s) {
  pushServerFrame(0x1, reinterpret_cast<const uint8_t *>(s.data()), s.size());
}
static void pushServerPcmMs(uint32_t ms, int16_t sample = 1000) {
  const size_t samples = (size_t)ms * SAMPLE_RATE_HZ / 1000u;
  std::vector<uint8_t> buf(samples * 2);
  for (size_t i = 0; i < samples; ++i) {
    buf[i * 2] = uint8_t(sample & 0xFF);
    buf[i * 2 + 1] = uint8_t((sample >> 8) & 0xFF);
  }
  for (size_t off = 0; off < buf.size(); off += 3200) {
    size_t chunk = std::min<size_t>(3200, buf.size() - off);
    pushServerFrame(0x2, buf.data() + off, chunk);
  }
}

static void parseTxWire() {
  for (;;) {
    // Handle HTTP upgrade request from wsConnect()
    if (g_txAccum.size() >= 4 && memcmp(g_txAccum.data(), "GET ", 4) == 0) {
      const std::string s(g_txAccum.begin(), g_txAccum.end());
      const size_t end = s.find("\r\n\r\n");
      if (end == std::string::npos) return;
      g_txAccum.erase(g_txAccum.begin(), g_txAccum.begin() + (ptrdiff_t)(end + 4));
      const std::string resp = "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n";
      for (char ch : resp) g_rxWire.push_back((uint8_t)ch);
      continue;
    }
    if (g_txAccum.size() < 2) return;
    const uint8_t opcode = g_txAccum[0] & 0x0F;
    const bool masked = (g_txAccum[1] & 0x80) != 0;
    assert(masked);
    size_t len = g_txAccum[1] & 0x7F;
    size_t off = 2;
    if (len == 126) {
      if (g_txAccum.size() < 4) return;
      len = ((size_t)g_txAccum[2] << 8) | g_txAccum[3];
      off = 4;
    }
    if (g_txAccum.size() < off + 4 + len) return;
    const uint8_t mask[4] = {g_txAccum[off], g_txAccum[off+1], g_txAccum[off+2], g_txAccum[off+3]};
    std::vector<uint8_t> payload(len);
    for (size_t i = 0; i < len; ++i) payload[i] = g_txAccum[off + 4 + i] ^ mask[i & 3];
    g_txAccum.erase(g_txAccum.begin(), g_txAccum.begin() + (ptrdiff_t)(off + 4 + len));
    if (opcode == 0x1) g_txTexts.emplace_back(payload.begin(), payload.end());
    else if (opcode == 0x2) g_txBins.push_back(std::move(payload));
  }
}

bool transportConnected() { return g_tcpUp; }
void transportClose() { g_tcpUp = false; }
bool transportConnect() {
  g_tcpUp = true;
  ++g_connectCount;
  g_rxWire.clear();
  return true;
}
int transportFd() { return g_tcpUp ? 1 : -1; }
int transportRead(uint8_t *dst, size_t n) {
  if (!g_tcpUp || g_rxWire.empty()) return -1;
  size_t k = std::min(n, g_rxWire.size());
  for (size_t i = 0; i < k; ++i) {
    dst[i] = g_rxWire.front();
    g_rxWire.pop_front();
  }
  return (int)k;
}
size_t transportWrite(const uint8_t *data, size_t n, uint32_t) {
  if (!g_tcpUp) return 0;
  g_txAccum.insert(g_txAccum.end(), data, data + n);
  parseTxWire();
  return n;
}

static void tick(int n = 1) {
  while (n--) { nowMs += 2; sessionUpdate(); }
}
static void edge(int value) {
  level = value;
  tick();
  nowMs += 26;
  tick();
}
static void doTurnHold(uint32_t holdMs = 360) {
  edge(0);
  uint32_t steps = holdMs / 20;
  while (steps--) tick();
  edge(1);
}

int main() {
  setvbuf(stdout, nullptr, _IONBF, 0);
  FILE *log = fopen("tx_frames.jsonl", "w");
  assert(log);
  auto flushTx = [&]() {
    for (const auto &s : g_txTexts) {
      fprintf(log, "%s\n", s.c_str());
    }
    fflush(log);
  };

  sessionBegin();
  tick(); // connects, upgrades WS, sends real hello frame!
  assert(wsIsConnected());
  assert(g_txTexts.size() == 1);
  // Check hello JSON frame is captured for Python strict JSON verification (F2, F8)
  pushServerText("{\"t\":\"ready\",\"sr\":16000}");
  tick();
  assert(sessionState() == VoiceState::IDLE);
  g_cueErr = 0; g_cueLinkUp = 0; g_cueLinkDown = 0;

  // --- F6: cue thinking must NOT start audio or write samples
  doTurnHold(360);
  assert(sessionState() == VoiceState::WAITING);
  uint32_t startsBefore = g_totalAudioStarts, writesBefore = g_totalAudioWrites;
  pushServerText("{\"t\":\"cue\",\"name\":\"thinking\"}");
  tick(30);
  assert(!audioIsPlaying());
  assert(g_totalAudioStarts == startsBefore);
  assert(g_totalAudioWrites == writesBefore);

  // --- F1 case 1: normal completion of 400 ms (seq=1) -> played(seq=1, ms=400, complete=true)
  pushServerText("{\"t\":\"audio_begin\",\"seq\":1}");
  pushServerPcmMs(400);
  pushServerText("{\"t\":\"audio_end\",\"seq\":1}");
  tick(60);
  assert(sessionState() == VoiceState::IDLE);
  assert(!audioIsPlaying());

  // --- F1 case 2: bargeIn during playback with 45 ms DMA lag (seq=2, received 500 ms)
  g_dmaLagSamples = 45 * SAMPLE_RATE_HZ / 1000u; // 720 samples
  doTurnHold(360);
  pushServerText("{\"t\":\"audio_begin\",\"seq\":2}");
  pushServerPcmMs(500);
  tick(5); // prebuffer 300ms reached, starts playing & writes several frames
  assert(sessionState() == VoiceState::PLAYING && audioIsPlaying());
  edge(0); // physical barge-in!
  assert(sessionState() == VoiceState::RECORDING);
  // F5: inject 10 stale binary frames right after abort -> must be discarded
  pushServerPcmMs(200, 7777);
  tick(15); // hold >250ms so release enters WAITING instead of short-tap cancel
  assert(ringUsed() == 0);
  edge(1); // finish recording -> WAITING
  assert(sessionState() == VoiceState::WAITING);
  // F5: stale audio_begin seq=2 and seq=1 must be rejected!
  pushServerText("{\"t\":\"audio_begin\",\"seq\":2}");
  tick();
  assert(sessionState() == VoiceState::WAITING);
  pushServerText("{\"t\":\"audio_begin\",\"seq\":1}");
  tick();
  assert(sessionState() == VoiceState::WAITING);
  // F5: new audio_begin seq=4 must succeed
  g_dmaLagSamples = 0;
  pushServerText("{\"t\":\"audio_begin\",\"seq\":4}");
  pushServerPcmMs(200);
  pushServerText("{\"t\":\"audio_end\",\"seq\":4}");
  tick(30);
  assert(sessionState() == VoiceState::IDLE);

  // --- F1 case 3: interrupt before prebuffer finishes (seq=5) -> played(seq=5, ms=0, complete=false)
  doTurnHold(360);
  pushServerText("{\"t\":\"audio_begin\",\"seq\":5}");
  pushServerPcmMs(100); // below 300 ms prebuffer
  tick(2);
  assert(sessionState() == VoiceState::PLAYING && !audioIsPlaying());
  edge(0); // bargeIn before playStarted
  tick(15); // hold >250ms so release enters WAITING
  edge(1); // -> WAITING

  // --- F1 case 4: empty audio_begin + audio_end (seq=6) -> played(seq=6, ms=0, complete=true)
  pushServerText("{\"t\":\"audio_begin\",\"seq\":6}");
  pushServerText("{\"t\":\"audio_end\",\"seq\":6}");
  tick(5);
  assert(sessionState() == VoiceState::IDLE);

  // --- F1 case 5: lab_interrupt during playback (seq=7) -> played(seq=7, ms>0, complete=false)
  doTurnHold(360);
  g_dmaLagSamples = 20 * SAMPLE_RATE_HZ / 1000u;
  pushServerText("{\"t\":\"audio_begin\",\"seq\":7}");
  pushServerPcmMs(500);
  tick(5);
  assert(sessionState() == VoiceState::PLAYING && audioIsPlaying());
  pushServerText("{\"t\":\"lab_interrupt\",\"id\":\"11111111111111111111111111111111\"}");
  tick();
  assert(sessionState() == VoiceState::IDLE && !audioIsPlaying() && ringUsed() == 0);
  g_dmaLagSamples = 0;

  // --- F3: PLAYING receives audio_end immediately followed by error(chat_failed) in same batch
  g_cueErr = 0;
  uint32_t connBefore = g_connectCount;
  doTurnHold(360);
  pushServerText("{\"t\":\"audio_begin\",\"seq\":8}");
  pushServerPcmMs(500);
  tick(5);
  assert(sessionState() == VoiceState::PLAYING && audioIsPlaying());
  pushServerText("{\"t\":\"audio_end\",\"seq\":8}");
  pushServerText("{\"t\":\"error\",\"code\":\"chat_failed\",\"msg\":\"SENTINEL_ERR_MSG_SECRET\"}");
  tick();
  assert(sessionState() == VoiceState::IDLE);
  assert(!audioIsPlaying());
  assert(ringUsed() == 0);
  assert(g_cueErr == 0);                 // silent immediate stop (<100 ms requirement)
  assert(wsIsConnected() && g_connectCount == connBefore);

  // --- F4: test all required error codes + Chinese + long UTF-8 + forged nested JSON in msg
  const char *codes[] = {
    "asr_empty",
    "asr_failed",
    "device_unbound",
    "empty_turn",
    "turn_too_long",
    "chat_failed",
    "tts_failed",
    "context_failed",
    "authority_unavailable",
    "\xe7\xbb\x91\xe5\xae\x9a\xe6\x8f\x90\xe7\xa4\xba_failed", // 绑定提示_failed
    "\xe5\x9b\x9e\xe5\xa3\xb0_failed",                         // 回声_failed
    "未知错误码_非常长非常长非常长非常长非常长非常长非常长非常长非常长_end",
  };
  int seq = 20;
  for (const char *code : codes) {
    connBefore = g_connectCount;
    // WAITING path
    doTurnHold(360);
    std::string errMsg = std::string("{\"t\":\"error\",\"msg\":\"SENTINEL_ERR_MSG_SECRET {\\\"t\\\":\\\"ready\\\",\\\"code\\\":\\\"fake\\\",\\\"seq\\\":99}\",\"code\":\"") + code + "\"}";
    pushServerText(errMsg);
    tick();
    assert(sessionState() == VoiceState::IDLE);
    assert(wsIsConnected() && g_connectCount == connBefore);
    // PLAYING path
    doTurnHold(360);
    pushServerText("{\"t\":\"audio_begin\",\"seq\":" + std::to_string(seq) + "}");
    pushServerPcmMs(400);
    tick(4);
    assert(sessionState() == VoiceState::PLAYING);
    pushServerText(errMsg);
    tick();
    assert(sessionState() == VoiceState::IDLE && !audioIsPlaying() && ringUsed() == 0);
    assert(wsIsConnected() && g_connectCount == connBefore);
    ++seq;
  }

  // --- F7: verify asr and reply text NEVER leak to stdout/stderr
  pushServerText("{\"t\":\"asr\",\"text\":\"SENTINEL_ASR_SECRET\",\"final\":true}");
  pushServerText("{\"t\":\"reply\",\"text\":\"SENTINEL_REPLY_SECRET\"}");
  pushServerText("{\"t\":\"compliance\",\"mode\":\"safe\",\"note\":\"SENTINEL_COMPLIANCE_SECRET\"}");
  tick(3);

  flushTx();
  fclose(log);

  // Also test protoBuildPlayed truncation/edge & UTF-8 boundary truncation directly
  ProtoMsg pm;
  std::string longUtf8 = "{\"t\":\"error\",\"code\":\"";
  for (int i = 0; i < 30; ++i) longUtf8 += "\xe4\xb8\xad"; // 30 x 3B = 90B
  longUtf8 += "\"}";
  protoParse(longUtf8.c_str(), longUtf8.size(), &pm);
  assert(pm.t == MsgType::ERROR_MSG);
  const size_t blen = strlen(pm.name);
  assert(blen > 0 && blen < sizeof(pm.name) && (blen % 3) == 0); // no broken UTF-8 lead/continuation

  // Verify nested/string key spoofing in protoParse
  const char *spoof = "{\"t\":\"error\",\"msg\":\"\\\"seq\\\":999,\\\"code\\\":\\\"spoofed\\\"\",\"code\":\"real_code\"}";
  protoParse(spoof, strlen(spoof), &pm);
  assert(pm.t == MsgType::ERROR_MSG && strcmp(pm.name, "real_code") == 0);

  // Check uplink audio frames are 40 ms (1280 B) except short tail
  assert(!g_txBins.empty());
  assert(g_txBins[0].size() == NET_CHUNK_BYTES && NET_CHUNK_BYTES == 1280);

  puts("HOST_0521_HARNESS_DONE");
  return 0;
}
'''

with tempfile.TemporaryDirectory(prefix="fw0521-test-") as folder:
    root = Path(folder)
    for name in (
        "config.h", "session.h", "button.h", "audio_io.h", "cue.h", "led.h",
        "net_wifi.h", "net_ws.h", "proto.h", "ring.h", "transport.h",
        "device_settings.h", "power.h",
        "session.cpp", "button.cpp", "proto.cpp", "net_ws.cpp", "ring.cpp",
    ):
        shutil.copyfile(project / name, root / name)
    for name, content in stubs.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (root / "test_fw0521.cpp").write_text(harness, encoding="utf-8")
    exe = root / "test_fw0521.exe"
    subprocess.run(
        [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
         "-static-libgcc", "-static-libstdc++", "-I", str(root),
         str(root / "test_fw0521.cpp"),
         str(root / "session.cpp"), str(root / "button.cpp"),
         str(root / "proto.cpp"), str(root / "net_ws.cpp"), str(root / "ring.cpp"),
         "-o", str(exe)],
        check=True,
    )
    proc = subprocess.run([str(exe)], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        print("=== STDOUT ===\n" + proc.stdout)
        print("=== STDERR ===\n" + proc.stderr)
        raise SystemExit(proc.returncode)
    combined_log = proc.stdout + proc.stderr
    assert "HOST_0521_HARNESS_DONE" in combined_log

    # F7: verify zero privacy leaks in serial logs
    for sentinel in ("SENTINEL_ASR_SECRET", "SENTINEL_REPLY_SECRET", "SENTINEL_ERR_MSG_SECRET", "SENTINEL_COMPLIANCE_SECRET"):
        assert sentinel not in combined_log, f"Privacy leak detected in stdout/stderr: {sentinel}"
    print("PASS: F7 zero ASR/reply/error.msg/compliance text in serial logs")

    # Parse every transmitted WS JSON text frame
    frames = [json.loads(line) for line in (root / "tx_frames.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    hellos = [f for f in frames if f.get("t") == "hello"]
    assert len(hellos) == 1, f"Expected 1 hello, got {len(hellos)}"
    hello = hellos[0]
    assert hello["fw"] == "0.5.21", f"F8 failed: {hello}"
    assert "played" in hello.get("caps", []), f"F2 caps failed: {hello}"
    assert hello.get("buf") == {"pre_ms": 300, "ring_ms": 512, "up_ms": 40}, f"F2 buf failed: {hello}"
    assert hello.get("lab") == 1 and hello.get("mobile_voice") == 1 and hello.get("volume_control") == 1
    assert len(json.dumps(hello, separators=(",", ":"))) <= 384
    print(f"PASS: F2 & F8 hello JSON verified ({len(json.dumps(hello, separators=(',', ':')))} B): {json.dumps(hello, separators=(',', ':'))}")

    played = [f for f in frames if f.get("t") == "played"]
    by_seq = {}
    for p in played:
        s = p["seq"]
        assert s not in by_seq, f"F1 duplicate played for seq={s}: {played}"
        by_seq[s] = p

    assert by_seq[1] == {"t": "played", "seq": 1, "ms": 400, "complete": True}, by_seq[1]
    assert by_seq[2]["complete"] is False and 0 < by_seq[2]["ms"] < 500, by_seq[2]
    assert by_seq[4] == {"t": "played", "seq": 4, "ms": 200, "complete": True}, by_seq[4]
    assert by_seq[5] == {"t": "played", "seq": 5, "ms": 0, "complete": False}, by_seq[5]
    assert by_seq[6] == {"t": "played", "seq": 6, "ms": 0, "complete": True}, by_seq[6]
    assert by_seq[7]["complete"] is False and 0 < by_seq[7]["ms"] < 500, by_seq[7]
    assert by_seq[8]["complete"] is False and 0 < by_seq[8]["ms"] < 500, by_seq[8]
    for s in range(20, 32):
        assert s in by_seq and by_seq[s]["complete"] is False and by_seq[s]["ms"] <= 400, f"seq={s}: {by_seq.get(s)}"
    assert len(by_seq) == 7 + 12, f"Expected 19 played receipts, got {len(by_seq)}: {sorted(by_seq)}"
    print(f"PASS: F1/F3/F4/F5/F6 verified across {len(by_seq)} played receipts (exactly once per seq)")
    print("ALL 0.5.21 HOST TESTS PASSED")
