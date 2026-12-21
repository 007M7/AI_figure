#pragma once
#include <stddef.h>
#include <stdint.h>

// Unpack the C3 raw-mono DMA copies, then CIC3 /32 and FIR /2 to 16 kHz PCM.
// Unique PDM words are consumed MSB first. All state survives partial DMA reads.
class PdmFilter {
 public:
  void reset();
  size_t process(const uint16_t *words, size_t count, int16_t *pcm, size_t capacity);
  bool formatError() const { return dmaError_; }
 private:
  uint32_t integrator_[3] = {}, comb_[3] = {};
  int32_t history_[63] = {};
  unsigned bitCount_ = 0, firPosition_ = 0, phase_ = 0;
  int32_t dcX_ = 0, dcY_ = 0;
  uint16_t dmaWord_ = 0;
  bool dmaPending_ = false, dmaError_ = false;
  unsigned startupPairs_ = 64; // ~1 ms; microphone/RX startup can contain invalid pairs.
};
