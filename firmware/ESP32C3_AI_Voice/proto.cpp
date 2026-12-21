#include "platform.h"
#include "proto.h"
#include "config.h"
#include <string.h>
#include <stdlib.h>
#include <stdint.h>

static inline bool isWs(char c) {
  return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

// 跳过一个 JSON 字符串(进入时 *p == '"'),返回闭合 '"' 之后的指针;未闭合返回 nullptr。
static const char *skipString(const char *p, const char *end) {
  if (!p || p >= end || *p != '"') return nullptr;
  ++p;
  while (p < end) {
    if (*p == '\\') {
      p += (p + 1 < end) ? 2 : 1;
      continue;
    }
    if (*p == '"') return p + 1;
    ++p;
  }
  return nullptr;
}

// 跳过当前 JSON 值(字符串/对象/数组/基本字面量),返回该值结束后的位置。
static const char *skipValue(const char *p, const char *end) {
  while (p < end && isWs(*p)) ++p;
  if (p >= end) return end;
  if (*p == '"') {
    const char *next = skipString(p, end);
    return next ? next : end;
  }
  if (*p == '{' || *p == '[') {
    int depth = 0;
    while (p < end) {
      if (*p == '"') {
        const char *next = skipString(p, end);
        if (!next) return end;
        p = next;
        continue;
      }
      if (*p == '{' || *p == '[') ++depth;
      else if (*p == '}' || *p == ']') {
        if (--depth == 0) return p + 1;
      }
      ++p;
    }
    return end;
  }
  while (p < end && *p != ',' && *p != '}' && *p != ']' && !isWs(*p)) ++p;
  return p;
}

// 仅在最外层 JSON 对象(depth==1)里找 "key": ,返回值起始位置(跳过冒号和空白);
// 跳过字符串字面量与嵌套结构,防止 error.msg / asr.text / reply.text 内容干扰顶层字段解析。
static const char *findValue(const char *s, size_t len, const char *key) {
  const char *p = s;
  const char *const end = s + len;
  const size_t kl = strlen(key);
  while (p < end && isWs(*p)) ++p;
  if (p >= end || *p != '{') return nullptr;
  ++p;
  while (p < end) {
    while (p < end && (isWs(*p) || *p == ',')) ++p;
    if (p >= end || *p == '}') return nullptr;
    if (*p != '"') return nullptr;
    const char *kstart = p + 1;
    const char *kafter = skipString(p, end);
    if (!kafter || kafter <= kstart) return nullptr;
    const size_t klen = (size_t)(kafter - 1 - kstart);
    p = kafter;
    while (p < end && isWs(*p)) ++p;
    if (p >= end || *p != ':') return nullptr;
    ++p;
    while (p < end && isWs(*p)) ++p;
    if (klen == kl && memcmp(kstart, key, kl) == 0) {
      return (p < end) ? p : nullptr;
    }
    p = skipValue(p, end);
  }
  return nullptr;
}

static int32_t readInt(const char *p, const char *end, int32_t dflt) {
  if (!p) return dflt;
  bool neg = false;
  if (*p == '-') { neg = true; p++; }
  if (p >= end || *p < '0' || *p > '9') return dflt;
  uint32_t v = 0;
  const uint32_t limit = neg ? 2147483648u : 2147483647u;
  while (p < end && *p >= '0' && *p <= '9') {
    const uint32_t digit = (uint32_t)(*p++ - '0');
    if (v > (limit - digit) / 10u) return dflt;
    v = v * 10u + digit;
  }
  while (p < end && (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n')) ++p;
  if (p == end || (*p != ',' && *p != '}')) return dflt;
  if (neg && v == 2147483648u) return INT32_MIN;
  return neg ? -(int32_t)v : (int32_t)v;
}

// 读一个带引号的字符串到 dst(按不透明 UTF-8 字节串拷贝,始终以 \0 结尾;截断时不留半个 UTF-8 字符)。
static void readStr(const char *p, const char *end, char *dst, size_t cap) {
  if (!dst || cap == 0) return;
  dst[0] = '\0';
  if (!p || p >= end || *p != '"') return;
  ++p;
  size_t i = 0;
  bool truncated = false;
  while (p < end && *p != '"') {
    char ch = *p++;
    if (ch == '\\' && p < end) {
      ch = *p++;
    }
    if (i + 1 < cap) {
      dst[i++] = ch;
    } else {
      truncated = true;
      break;
    }
  }
  if (truncated && i > 0) {
    size_t start = i;
    while (start > 0 && ((unsigned char)dst[start - 1] & 0xC0u) == 0x80u) {
      --start;
    }
    if (start > 0) {
      const unsigned char lead = (unsigned char)dst[start - 1];
      size_t need = 1;
      if ((lead & 0xE0u) == 0xC0u)      need = 2;
      else if ((lead & 0xF0u) == 0xE0u) need = 3;
      else if ((lead & 0xF8u) == 0xF0u) need = 4;
      if (need > 1 && (i - (start - 1)) < need) {
        i = start - 1;
      }
    }
  }
  dst[i] = '\0';
}

size_t protoBuildHello(char *out, size_t cap, const char *dev, const char *fw) {
  int n = snprintf(out, cap,
      "{\"t\":\"hello\",\"dev\":\"%s\",\"fw\":\"%s\","
      "\"caps\":[\"played\"],"
      "\"buf\":{\"pre_ms\":%u,\"ring_ms\":%u,\"up_ms\":%u}}",
      dev, fw, (unsigned)PREBUFFER_MS, (unsigned)RING_MS, (unsigned)UPLINK_CHUNK_MS);
  return (n > 0 && (size_t)n < cap) ? (size_t)n : 0;
}

size_t protoBuildPlayed(char *out, size_t cap, int32_t seq, uint32_t ms, bool complete) {
  int n = snprintf(out, cap,
      "{\"t\":\"played\",\"seq\":%ld,\"ms\":%lu,\"complete\":%s}",
      (long)seq, (unsigned long)ms, complete ? "true" : "false");
  return (n > 0 && (size_t)n < cap) ? (size_t)n : 0;
}

void protoParse(const char *json, size_t len, ProtoMsg *out) {
  out->t = MsgType::UNKNOWN;
  out->seq = -1;
  out->sr = 0;
  out->volume = -1;
  out->name[0] = '\0';
  out->id[0] = '\0';

  const char *end = json + len;
  const char *v = findValue(json, len, "t");
  if (!v || *v != '"') return;
  const char *t = v + 1;

  // 逐个比。第一个字符先过一遍,省掉大部分 memcmp。
  struct { const char *s; MsgType m; } tbl[] = {
    { "ready",       MsgType::READY       },
    { "cue",         MsgType::CUE         },
    { "audio_begin", MsgType::AUDIO_BEGIN },
    { "audio_end",   MsgType::AUDIO_END   },
    { "asr",         MsgType::ASR         },
    { "reply",       MsgType::REPLY       },
    { "error",       MsgType::ERROR_MSG   },
    { "lab_identify", MsgType::LAB_IDENTIFY },
    { "lab_voice", MsgType::LAB_VOICE },
    { "lab_interrupt", MsgType::LAB_INTERRUPT },
    { "lab_volume", MsgType::LAB_VOLUME },
  };
  for (auto &e : tbl) {
    const size_t l = strlen(e.s);
    if ((size_t)(end - t) > l && memcmp(t, e.s, l) == 0 && t[l] == '"') {
      out->t = e.m;
      break;
    }
  }

  switch (out->t) {
    case MsgType::LAB_VOICE:
    case MsgType::LAB_INTERRUPT:
    case MsgType::LAB_VOLUME:
    case MsgType::LAB_IDENTIFY: {
      const char *p = findValue(json, len, "id");
      if (!p || end - p < 34 || p[0] != '"' || p[33] != '"') {
        out->t = MsgType::UNKNOWN;
        break;
      }
      for (int i = 0; i < 32; ++i) {
        const char ch = p[i + 1];
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
          out->t = MsgType::UNKNOWN;
          break;
        }
      }
      if (out->t != MsgType::UNKNOWN) {
        memcpy(out->id, p + 1, 32);
        out->id[32] = '\0';
      }
      if(out->t == MsgType::LAB_VOLUME) {
        const char *v=findValue(json,len,"volume"); int value=0;
        if(!v || v>=end || *v<'0'||*v>'9') {out->t=MsgType::UNKNOWN;break;}
        while(v<end && *v>='0'&&*v<='9'){value=value*10+(*v++-'0');if(value>100)break;}
        while(v<end && (*v==' '||*v=='\t'))++v;
        if(value>100 || v==end || (*v!=','&&*v!='}')){out->t=MsgType::UNKNOWN;break;}
        out->volume=value;
      }
      break;
    }
    case MsgType::READY:
      out->sr = readInt(findValue(json, len, "sr"), end, 0);
      break;
    case MsgType::AUDIO_BEGIN:
    case MsgType::AUDIO_END:
      out->seq = readInt(findValue(json, len, "seq"), end, -1);
      break;
    case MsgType::CUE:
      readStr(findValue(json, len, "name"), end, out->name, sizeof(out->name));
      break;
    case MsgType::ERROR_MSG:
      readStr(findValue(json, len, "code"), end, out->name, sizeof(out->name));
      break;
    default:
      break;
  }
}
