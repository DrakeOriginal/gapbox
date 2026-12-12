#pragma once
// Input wire protocol, shared by gapbox_viewer.exe (host, connects) and gapbox_capture.exe (guest, listens).
// AF_HYPERV stream on service {GBP_INPUT_PORT-facb-11e6-bd58-64006a7986d3}.

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GBP_AF_HYPERV       34
#define GBP_HV_PROTOCOL_RAW 1

#define GBP_INPUT_PORT      0x1711u

#define GBP_MAGIC_INPUT     0x53425849u  // 'GBPI'
#define GBP_PROTO_VERSION   1u

// Input opcodes (host -> guest)
#define GBP_IN_KEY          1u   // scancode + flags (bit0=up, bit1=e0, bit2=e1)
#define GBP_IN_MOUSE_ABS    2u   // normalized 0..65535 x, y + button mask
#define GBP_IN_MOUSE_REL    3u   // raw relative dx, dy + button mask (for 3D games)
#define GBP_IN_MOUSE_BTN    4u   // button mask change (bit0=L, bit1=R, bit2=M, bit3=X1, bit4=X2)
#define GBP_IN_MOUSE_WHEEL  5u   // wheel delta (vertical in dx, horizontal in dy)

#pragma pack(push, 1)
typedef struct GbpInputPacket {
    uint32_t magic;        // GBP_MAGIC_INPUT
    uint16_t version;      // GBP_PROTO_VERSION
    uint16_t opcode;       // GBP_IN_*
    int32_t  p1;           // scancode / abs_x / rel_dx / btn_mask / wheel_v
    int32_t  p2;           // key_flags / abs_y / rel_dy / btn_down / wheel_h
    uint32_t p3;           // host time stamp the guest echoes back (even = keys/mouse, odd = pad)
} GbpInputPacket;          // 20 bytes fixed
#pragma pack(pop)

#ifdef __cplusplus
}
#endif
