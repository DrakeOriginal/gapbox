/* ring.h: the frame-ring layout shared by the guest writer (gapbox_capture.exe, gbshm.sys)
   and the host reader (gapbox_viewer.exe). C and C++, x64, little endian, all fields naturally aligned.
   Frames are raw BGRA pixels.

   Region = the HCS Devices.SharedMemory.Regions section (host CreateFileMappingW; the guest sees it past
   its RAM). Layout:
     [0, 4096)                          GbRingHeader
     [slot0_off + k*slot_bytes, ...)    slot k, k < slot_count:
         [0, 4096)                      GbSlotHeader (seq, time, this frame's dirty rects)
         [4096, 4096 + stride*height)   full BGRA frame (B8G8R8A8_UNORM, top-down, stride = width*4)

   Host, before the VM starts: writes magic = GB_HOST_MAGIC and region_bytes (the section size); the rest is 0.
   The guest driver finds the region by that magic. The guest writer then fills the layout fields and sets
   guest_magic = GB_GUEST_MAGIC last; it bumps layout_gen whenever width/height/slots change (reader re-reads
   the layout and does a full upload).

   Writer, frame n (n = 1, 2, ...), slot k = n % slot_count:
     1. slot.seq = 0; sfence           (slot is being written)
     2. copy into slot pixels every rect that changed since that slot last held a frame (so EVERY complete slot
        is the full, exact frame n), write slot.qpc/layout_gen/rect_count/rects (= the rects of frame n vs n-1)
     3. sfence; slot.seq = n; sfence; latest_seq = n
   Reader (host, untrusted input, bounds-check everything against GB_MAX_* and region_bytes):
     L = latest_seq; slot = L % slot_count; require slot.seq == L; copy pixels/rects; require slot.seq == L again
     (else the writer lapped it: retry with the new latest_seq). Last shown frame S: if L == S+1 upload slot L's
     rects; if 1 < L-S < slot_count upload the union of rects of slots S+1..L (each must still have seq == its n);
     else or rect_count == GB_RECTS_FULL upload the whole frame. */
#pragma once
#include <stdint.h>
#include <stddef.h>

#define GB_HOST_MAGIC   0x31474E52584F4247ull /* bytes "GBOXRNG1": host writes at offset 0 */
#define GB_GUEST_MAGIC  0x31545347584F4247ull /* bytes "GBOXGST1": guest writes when the layout is valid */
#define GB_RING_VERSION 1u
#define GB_HEADER_BYTES 4096u
#define GB_SLOT_HDR_BYTES 4096u
#define GB_FORMAT_BGRA8 87u                   /* DXGI_FORMAT_B8G8R8A8_UNORM */
#define GB_MAX_WIDTH    3840u
#define GB_MAX_HEIGHT   2160u
#define GB_MIN_SLOTS    2u
#define GB_MAX_SLOTS    8u
#define GB_MAX_RECTS    254u                  /* (4096 - 32) / 16 */
#define GB_RECTS_FULL   0xFFFFFFFFu           /* rect_count: whole frame changed */
#define GB_REGION_BYTES (128ull << 20)        /* section size the host creates: 3 slots of 3840x2160, 8 of 2560x1440 */

/* guest_status */
#define GB_ST_STARTING 0u
#define GB_ST_RUNNING  1u
#define GB_ST_ERROR    2u

typedef struct GbRect { uint32_t x, y, w, h; } GbRect;

typedef struct GbRingHeader {
    uint64_t magic;              /*   0 host: GB_HOST_MAGIC */
    uint64_t region_bytes;       /*   8 host: section size */
    uint32_t version;            /*  16 guest: GB_RING_VERSION */
    uint32_t header_bytes;       /*  20 guest: GB_HEADER_BYTES */
    volatile uint64_t guest_magic; /* 24 guest: GB_GUEST_MAGIC once the fields below are valid */
    uint32_t width;              /*  32 */
    uint32_t height;             /*  36 */
    uint32_t stride;             /*  40 = width * 4 */
    uint32_t format;             /*  44 GB_FORMAT_BGRA8 */
    uint32_t slot_count;         /*  48 GB_MIN_SLOTS..GB_MAX_SLOTS */
    uint32_t refresh_mhz;        /*  52 guest display refresh, e.g. 165000 */
    uint64_t slot_bytes;         /*  56 GB_SLOT_HDR_BYTES + stride*height rounded up to 4096 */
    uint64_t slot0_off;          /*  64 = GB_HEADER_BYTES */
    volatile uint64_t latest_seq; /* 72 last complete frame number, 0 = none */
    volatile uint64_t layout_gen; /* 80 bumped on every layout change */
    uint64_t qpc_freq;           /*  88 guest QueryPerformanceFrequency */
    volatile uint64_t host_heartbeat; /* 96 reserved for the host, not used */
    uint32_t guest_pid;          /* 104 */
    volatile uint32_t guest_status; /* 108 GB_ST_* */
    volatile uint64_t frames_written; /* 112 */
    volatile uint64_t guest_heartbeat_qpc; /* 120 guest QPC at last frame or idle tick (1 s) */
    /* the game's own fps (ETW presents of the busiest process), not the frames the display shows; 0 = not counted */
    volatile uint32_t present_fps_x10; /* 128 presents per second x10 */
    volatile uint32_t present_pid;     /* 132 process counted */
    volatile uint64_t present_qpc;     /* 136 guest QPC of the last update (1 s) */
    uint32_t host_hz;                  /* 144 host: monitor refresh rate; not read by the guest */
    uint8_t reserved[GB_HEADER_BYTES - 148];
} GbRingHeader;

typedef struct GbSlotHeader {
    volatile uint64_t seq;       /*   0 0 while writing, else frame number n */
    uint64_t qpc;                /*   8 guest QPC of the capture (WGC SystemRelativeTime) */
    uint64_t layout_gen;         /*  16 layout this frame was written with */
    uint32_t rect_count;         /*  24 rects of frame n vs n-1, or GB_RECTS_FULL */
    uint32_t publish_us;         /*  28 guest: capture -> slot published, microseconds (frame lag probe) */
    GbRect rects[GB_MAX_RECTS]; /* 32, ends exactly at 4096 */
} GbSlotHeader;

/* driver interface: \\.\GbShm, IOCTL_GB_MAP (METHOD_BUFFERED) returns GbMapOut; the mapping lives
   until the handle is closed (one client at a time). */
#define GB_DEVICE_PATH_W L"\\\\.\\GbShm"
#define IOCTL_GB_MAP 0x00222000u /* CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_ANY_ACCESS) */
typedef struct GbMapOut { uint64_t user_va; uint64_t region_bytes; uint64_t gpa; } GbMapOut;

#define GB_CHECK(name, cond) typedef char gb_check_##name[(cond) ? 1 : -1]
GB_CHECK(hdr_size, sizeof(GbRingHeader) == GB_HEADER_BYTES);
GB_CHECK(slot_size, sizeof(GbSlotHeader) == GB_SLOT_HDR_BYTES);
GB_CHECK(rect_size, sizeof(GbRect) == 16);
GB_CHECK(off_latest, offsetof(GbRingHeader, latest_seq) == 72);
GB_CHECK(off_hb, offsetof(GbRingHeader, guest_heartbeat_qpc) == 120);
GB_CHECK(off_pfps, offsetof(GbRingHeader, present_fps_x10) == 128);
GB_CHECK(off_rects, offsetof(GbSlotHeader, rects) == 32);

static inline uint64_t gb_slot_bytes(uint32_t width, uint32_t height) {
    return (GB_SLOT_HDR_BYTES + (uint64_t)width * 4u * height + 4095u) & ~4095ull;
}
