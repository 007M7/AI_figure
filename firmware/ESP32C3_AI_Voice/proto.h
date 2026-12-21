#pragma once
#include <stdint.h>
#include <stddef.h>

// 设备 ↔ 服务器控制消息的编解码。协议见 AGENT.md §3.2。
//
// **手写字符串匹配,不引 JSON 库**(AGENT.md §3.2)。理由是消息就这几种、
// 字段就这几个,而通用 JSON 库会为每条消息在堆上开文档对象 ——
// 为了省那点解析代码去换堆碎片不划算。
//
// 上行只有 hello 和 played 带参数,其余三条是编译期常量,直接发字面量。

#define PROTO_TURN_START  "{\"t\":\"turn_start\"}"
#define PROTO_TURN_END    "{\"t\":\"turn_end\"}"
#define PROTO_ABORT       "{\"t\":\"abort\"}"

enum class MsgType : uint8_t {
  UNKNOWN,        // 必须静默忽略,好让服务器先行升级(AGENT.md §3.2)
  READY,
  CUE,
  AUDIO_BEGIN,
  AUDIO_END,
  ASR,
  REPLY,
  ERROR_MSG,
  LAB_IDENTIFY,
  LAB_VOICE,
  LAB_INTERRUPT,
  LAB_VOLUME,
};

struct ProtoMsg {
  MsgType t;
  int32_t seq;          // audio_begin / audio_end
  int32_t sr;           // ready
  int32_t volume;       // lab_volume, validated 0..100
  char    name[64];     // cue 的 name / error 的 code(不透明 UTF-8 字符串)
  char    id[33];       // lab command: exactly 32 lowercase hexadecimal characters
};

// 把 hello 写进 out,返回长度(失败返回 0)。
size_t protoBuildHello(char *out, size_t cap, const char *dev, const char *fw);

// 把 played 回执写进 out,返回长度(失败返回 0)。
size_t protoBuildPlayed(char *out, size_t cap, int32_t seq, uint32_t ms, bool complete);

// 解析一条文本帧。json 不需要以 \0 结尾,len 说了算。
void protoParse(const char *json, size_t len, ProtoMsg *out);
