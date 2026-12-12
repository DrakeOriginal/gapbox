// Sound wire shared by gapbox_audio.exe (guest, listens) and gapbox_viewer.exe (host, connects).
// AF_HYPERV stream on service {HVA_PORT-facb-11e6-bd58-64006a7986d3}: one HvAudioHdr, then interleaved float32 frames.
#pragma once
#include <stdint.h>
#define HVA_PORT  0x1712u
#define HVA_MAGIC 0x31415648u  // "HVA1"
struct HvAudioHdr { uint32_t magic, rate, channels, mask; };
