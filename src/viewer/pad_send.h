// Game pads, included by viewer.cpp after g_in and LOG: raw input reports (Sony pads parsed here, others read through
// XInput) go to the guest as GBP_IN_PAD pairs (hvp_proto.h), and game rumble comes back on the same socket.
#include <xinput.h>
#include <algorithm>
#include <vector>
#include <unordered_map>
#include "hvp_proto.h"
#pragma comment(lib, "xinput.lib")

static HvPad g_padlast;              // last state sent (UI thread)
static std::atomic<bool> g_padfresh{true};  // new connection: resend the held state
static std::atomic<int> g_padsrc{0}; // 1 = XInput, 2 = Sony HID: who changed last gets the rumble
static std::atomic<int> g_xi{-1};    // XInput slot in use
static wchar_t g_sonypath[512];      // Sony HID path for the rumble writer
static std::atomic<int> g_sonykind{0};  // 1 DualSense USB, 2 DualSense BT, 3 DS4 (no rumble)
static LARGE_INTEGER g_qf;

static uint64_t now_qpc() { LARGE_INTEGER q; QueryPerformanceCounter(&q); return (uint64_t)q.QuadPart; }
static uint64_t qpc_us(uint64_t q) { if (!g_qf.QuadPart) QueryPerformanceFrequency(&g_qf); return q / g_qf.QuadPart * 1000000ull + q % g_qf.QuadPart * 1000000ull / g_qf.QuadPart; }

// Collects lag samples and logs their percentiles; one LagStat per thread.
struct LagStat { const char* name; std::vector<uint32_t> v; ULONGLONG t0; };
static void lag_add(LagStat& L, uint32_t us) {
    L.v.push_back(us);
    ULONGLONG t = GetTickCount64(); if (!L.t0) L.t0 = t;
    if (L.v.size() < 1000 && !(t - L.t0 > 10000 && L.v.size() >= 20)) return;
    std::sort(L.v.begin(), L.v.end());
    size_t n = L.v.size();
    double p50 = L.v[n / 2] / 1000.0, p99 = L.v[(std::min)(n - 1, n * 99 / 100)] / 1000.0, mx = L.v[n - 1] / 1000.0;
    LOG("%s lag n=%zu p50=%.3fms p99=%.3fms max=%.3fms", L.name, n, p50, p99, mx);
    L.v.clear(); L.t0 = t;
}

static void pad_put(const HvPad& in, int src) {  // UI thread: send at once when anything changed
    SOCKET s = g_in; HvPad p = in_focus() ? in : HvPad{};  // unfocused = released pad
    if (s == INVALID_SOCKET || (!g_padfresh && !memcmp(&p, &g_padlast, sizeof(p)))) return;
    g_padlast = p; g_padfresh = false; if (src) g_padsrc = src;
    uint32_t t = (uint32_t)qpc_us(now_qpc()) | 1;
    GbpInputPacket k[2] = {
        {GBP_MAGIC_INPUT, GBP_PROTO_VERSION, GBP_IN_PAD, (int32_t)(p.buttons | p.lt << 16 | (uint32_t)p.rt << 24),
         (int32_t)((uint16_t)p.lx | (uint32_t)(uint16_t)p.ly << 16), 0},
        {GBP_MAGIC_INPUT, GBP_PROTO_VERSION, GBP_IN_PAD_R, (int32_t)((uint16_t)p.rx | (uint32_t)(uint16_t)p.ry << 16), 0, t}};
    send(s, (const char*)k, sizeof(k), 0);  // one send: the pair arrives together
}

static int16_t ax(uint8_t v) { return (int16_t)(v * 257 - 32768); }
static int16_t ay(uint8_t v) { return (int16_t)(32767 - v * 257); }  // Sony up = 0, Xbox up = +
static bool sony_parse(const uint8_t* r, DWORD n, int kind, HvPad& p) {
    bool ds5 = kind != 3; int o, lt, rt, b;  // b = first button byte; lt/rt = trigger offsets
    if (r[0] == 0x31 && ds5 && n >= 12) { o = 2; lt = o + 4; rt = o + 5; b = o + 7; }            // DualSense BT full
    else if (r[0] == 0x11 && !ds5 && n >= 12) { o = 3; b = o + 4; lt = o + 7; rt = o + 8; }      // DS4 BT full
    else if (r[0] == 0x01 && ds5 && kind == 1 && n >= 11) { o = 1; lt = o + 4; rt = o + 5; b = o + 7; }  // DualSense USB
    else if (r[0] == 0x01 && n >= 10) { o = 1; b = o + 4; lt = o + 7; rt = o + 8; }  // DS4 USB, BT simple
    else return false;
    uint8_t b0 = r[b], b1 = r[b + 1], b2 = r[b + 2];
    static const uint16_t hat[9] = {0x1, 0x9, 0x8, 0xA, 0x2, 0x6, 0x4, 0x5, 0};  // N NE E SE S SW W NW none
    uint16_t x = hat[(b0 & 15) < 9 ? (b0 & 15) : 8];
    if (b0 & 0x10) x |= 0x4000;  // square -> X
    if (b0 & 0x20) x |= 0x1000;  // cross -> A
    if (b0 & 0x40) x |= 0x2000;  // circle -> B
    if (b0 & 0x80) x |= 0x8000;  // triangle -> Y
    if (b1 & 0x01) x |= 0x0100;  // L1 -> LB
    if (b1 & 0x02) x |= 0x0200;  // R1 -> RB
    if (b1 & 0x10) x |= 0x0020;  // share/create -> Back
    if (b1 & 0x20) x |= 0x0010;  // options -> Start
    if (b1 & 0x40) x |= 0x0040;  // L3
    if (b1 & 0x80) x |= 0x0080;  // R3
    if (b2 & 0x01) x |= 0x0400;  // PS -> Guide
    if (b2 & 0x02) x |= 0x0020;  // touchpad click -> Back
    p = {}; p.buttons = x; p.lt = r[lt]; p.rt = r[rt];
    p.lx = ax(r[o]); p.ly = ay(r[o + 1]); p.rx = ax(r[o + 2]); p.ry = ay(r[o + 3]);
    return true;
}

static uint32_t crc32b(uint32_t c, const uint8_t* p, size_t n) {
    c = ~c;
    while (n--) { c ^= *p++; for (int k = 0; k < 8; ++k) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1))); }
    return ~c;
}
static void rumble(uint8_t big, uint8_t sml) {
    if (g_padsrc == 1 || g_sonykind == 0) {
        int i = g_xi; if (i >= 0) { XINPUT_VIBRATION v = {(WORD)(big * 257), (WORD)(sml * 257)}; XInputSetState(i, &v); }
        if (g_padsrc == 1) return;
    }
    int kind = g_sonykind; if (kind != 1 && kind != 2) return;  // DS4 rumble is not supported
    static HANDLE w = INVALID_HANDLE_VALUE; static wchar_t wpath[512]; static uint8_t seq;
    if (w != INVALID_HANDLE_VALUE && wcscmp(wpath, g_sonypath)) { CloseHandle(w); w = INVALID_HANDLE_VALUE; }
    if (w == INVALID_HANDLE_VALUE) {
        w = CreateFileW(g_sonypath, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, 0, nullptr);
        wcscpy_s(wpath, g_sonypath);
        if (w == INVALID_HANDLE_VALUE) return;
    }
    uint8_t r[78] = {}; DWORD put = 0, n;
    if (kind == 1) { n = 48; r[0] = 0x02; r[1] = 0x03; r[3] = sml; r[4] = big; }  // USB: compat vibration, LEDs untouched
    else {
        n = 78; r[0] = 0x31; r[1] = (uint8_t)(seq++ << 4); r[2] = 0x10; r[3] = 0x03; r[5] = sml; r[6] = big;
        uint8_t a2 = 0xA2; uint32_t c = crc32b(crc32b(0, &a2, 1), r, 74);
        memcpy(r + 74, &c, 4);
    }
    if (!WriteFile(w, r, n, &put, nullptr)) { CloseHandle(w); w = INVALID_HANDLE_VALUE; }
}

// A Bluetooth DualSense write takes milliseconds and games set the motors every frame, so one thread writes only the latest change.
static std::atomic<uint32_t> g_rum{0}; static HANDLE g_rumev, g_rumdone;
static DWORD WINAPI rumble_thread(LPVOID) {
    for (uint32_t last = 0;;) { WaitForSingleObject(g_rumev, INFINITE); uint32_t v = g_rum; if (v != last) { last = v; rumble((uint8_t)v, (uint8_t)(v >> 8)); } SetEvent(g_rumdone); }
}
static void rumble_post(uint8_t big, uint8_t sml) { g_rum = big | sml << 8; if (g_rumev) SetEvent(g_rumev); }

struct RawPad { int kind; wchar_t path[256]; };  // kind 0 = read XInput, 1 DualSense USB, 2 DualSense BT, 3 DS4
static std::unordered_map<HANDLE, RawPad> g_rawpads;
static void pad_init(HWND w) {  // game pads (1/5) and joysticks (1/4): one WM_INPUT per pad report, nothing when idle
    RAWINPUTDEVICE d[2] = {{1, 4, RIDEV_INPUTSINK | RIDEV_DEVNOTIFY, w}, {1, 5, RIDEV_INPUTSINK | RIDEV_DEVNOTIFY, w}};
    LOG("pad raw input %s", RegisterRawInputDevices(d, 2, sizeof(d[0])) ? "on" : "failed");
    g_rumev = CreateEventW(nullptr, FALSE, FALSE, nullptr); g_rumdone = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    CloseHandle(CreateThread(nullptr, 0, rumble_thread, nullptr, 0, nullptr));
}
static void pad_raw(HRAWINPUT h) {
    alignas(8) BYTE buf[2048]; UINT n = sizeof(buf);
    if (GetRawInputData(h, RID_INPUT, buf, &n, sizeof(RAWINPUTHEADER)) == (UINT)-1) return;
    RAWINPUT* ri = (RAWINPUT*)buf; if (ri->header.dwType != RIM_TYPEHID) return;
    const RAWHID& r = ri->data.hid;
    auto it = g_rawpads.find(ri->header.hDevice);
    if (it == g_rawpads.end()) {  // first report of this device: identify it once
        RawPad d = {}; RID_DEVICE_INFO di = {sizeof(di)}; UINT dn = sizeof(di), pn = 256;
        GetRawInputDeviceInfoW(ri->header.hDevice, RIDI_DEVICEINFO, &di, &dn);
        GetRawInputDeviceInfoW(ri->header.hDevice, RIDI_DEVICENAME, d.path, &pn);
        DWORD v = di.hid.dwVendorId, p = di.hid.dwProductId; bool ds5 = p == 0x0CE6 || p == 0x0DF2;
        if (v == 0x054C && (ds5 || p == 0x05C4 || p == 0x09CC)) d.kind = !ds5 ? 3 : r.dwSizeHid == 64 ? 1 : 2;
        LOG("pad device %04lx:%04lx report %lu bytes -> %s", v, p, r.dwSizeHid, d.kind ? "sony" : "xinput");
        it = g_rawpads.emplace(ri->header.hDevice, d).first;
    }
    HvPad p = {};
    if (int k = it->second.kind) {
        if (!r.dwCount || !sony_parse(r.bRawData + (r.dwCount - 1) * r.dwSizeHid, r.dwSizeHid, k, p)) return;
        if (wcscmp(g_sonypath, it->second.path)) wcscpy_s(g_sonypath, it->second.path);
        g_sonykind = k; pad_put(p, 2); return;
    }
    for (int j = 0, i0 = g_xi < 0 ? 0 : (int)g_xi; j < 4; ++j) {  // try the last used slot first
        int i = (i0 + j) & 3; XINPUT_STATE st;
        if (XInputGetState(i, &st) != ERROR_SUCCESS) continue;
        const XINPUT_GAMEPAD& g = st.Gamepad; g_xi = i;
        p.buttons = g.wButtons; p.lt = g.bLeftTrigger; p.rt = g.bRightTrigger;
        p.lx = g.sThumbLX; p.ly = g.sThumbLY; p.rx = g.sThumbRX; p.ry = g.sThumbRY;
        pad_put(p, 1); return;
    }
}
static void pad_change(WPARAM wp, HANDLE dev) {  // WM_INPUT_DEVICE_CHANGE: when a pad leaves, release everything in the guest
    if (wp != GIDC_REMOVAL) return;
    g_rawpads.erase(dev); g_xi = -1; g_sonykind = 0; LOG("pad device removed");
    pad_put(HvPad{}, 0);
}
static void pad_stop() { if (g_rum) { rumble_post(0, 0); WaitForSingleObject(g_rumdone, 300); } }  // never leave a motor running
