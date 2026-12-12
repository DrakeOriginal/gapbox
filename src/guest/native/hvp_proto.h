// Game pad packets on the input socket (GbpInputPacket in proto.h), sent when the host pad changes:
//   GBP_IN_PAD   p1 = buttons (XINPUT_GAMEPAD_* bits) | lt << 16 | rt << 24, p2 = (uint16)lx | ly << 16, p3 = 0
//   GBP_IN_PAD_R p1 = (uint16)rx | ry << 16, p2 = 0, p3 = host stamp | 1
// The guest applies the pair at PAD_R, then echoes p3.
// Rumble, guest -> host on the same socket: u32 0 (a stamp is never 0), u32 big | small << 8.
#pragma once
#include <stdint.h>
#define GBP_IN_PAD   7
#define GBP_IN_PAD_R 8
struct HvPad { uint16_t buttons; uint8_t lt, rt; int16_t lx, ly, rx, ry; };
