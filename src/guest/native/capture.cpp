// gapbox_capture.exe: captures the game window (the primary display while there is none) with Windows.Graphics.Capture
// into the shared-memory ring (ring.h), and turns the host's keys, mouse and pad packets into guest input.
#include <winsock2.h>
#include <windows.h>
#include <string>
#include <d3d11_4.h>
#include <dxgi.h>
#include <deque>
#include <condition_variable>
#include <intrin.h>
#include <share.h>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <vector>
#include <thread>
#include <mutex>
#include <unordered_map>
#include <evntrace.h>
#include <evntcons.h>
#include <dwmapi.h>
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "dwmapi.lib")
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include "ring.h"
#include "proto.h"
#include <setupapi.h>
#include <atomic>
#include "hvp_proto.h"
#include "pcopy.h"
static PCopy g_pc;
#pragma comment(lib, "setupapi.lib")

namespace wgc = winrt::Windows::Graphics::Capture;
namespace wd3d = winrt::Windows::Graphics::DirectX::Direct3D11;
using winrt::com_ptr;

static uint32_t kWantW = 1920, kWantH = 1080;  // C:\Gapbox\display.txt overrides (read_config)
static const size_t kPendCap = 64;  // rects remembered per slot before it falls back to a full copy

static FILE *g_log;
static void say(const char *fmt, ...) {
    if (!g_log) return;
    SYSTEMTIME t; GetLocalTime(&t);
    fprintf(g_log, "%02d:%02d:%02d.%03d ", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds);
    va_list ap; va_start(ap, fmt); vfprintf(g_log, fmt, ap); va_end(ap);
    fputc('\n', g_log); fflush(g_log);
}

static uint64_t qpc() { LARGE_INTEGER q; QueryPerformanceCounter(&q); return (uint64_t)q.QuadPart; }

struct SockAddrHv { ADDRESS_FAMILY Family; USHORT Reserved; GUID VmId; GUID ServiceId; };

static HWND volatile g_win;  // the captured game window, null = whole monitor

// WGC window capture shows the DWM extended frame bounds (no drop shadow).
static bool win_rect(HWND w, RECT &r) {
    return SUCCEEDED(DwmGetWindowAttribute(w, DWMWA_EXTENDED_FRAME_BOUNDS, &r, sizeof(r))) || GetWindowRect(w, &r);
}

// The host sends 0..65535 over the picture: map it onto the captured window, then onto the primary screen.
static void map_abs(LONG &x, LONG &y) {  // window rect and screen size are cached for 100 ms to save a DWM call per move
    static HWND cw; static RECT r; static int sw, sh; static ULONGLONG t;
    HWND w = g_win; ULONGLONG now = GetTickCount64();
    if (w != cw || now - t >= 100) { cw = w; t = now; if (!w || !win_rect(w, r)) r = {}; sw = GetSystemMetrics(SM_CXSCREEN); sh = GetSystemMetrics(SM_CYSCREEN); }
    if (!w || r.right <= r.left || r.bottom <= r.top) return;
    if (sw < 2 || sh < 2) return;
    LONG px = r.left + (LONG)((long long)x * (r.right - r.left - 1) / 65535);
    LONG py = r.top + (LONG)((long long)y * (r.bottom - r.top - 1) / 65535);
    px = px < 0 ? 0 : px >= sw ? sw - 1 : px; py = py < 0 ? 0 : py >= sh ? sh - 1 : py;
    x = (LONG)((long long)px * 65535 / (sw - 1)); y = (LONG)((long long)py * 65535 / (sh - 1));
}

static void send_input(const GbpInputPacket &p) {
    if (p.magic != GBP_MAGIC_INPUT || p.version != GBP_PROTO_VERSION) return;
    INPUT in[5] = {}; UINT n = 0;
    auto mouse = [&](DWORD f, LONG dx = 0, LONG dy = 0, DWORD data = 0) {
        in[n].type = INPUT_MOUSE; in[n].mi.dwFlags = f; in[n].mi.dx = dx; in[n].mi.dy = dy; in[n].mi.mouseData = data; ++n;
    };
    switch (p.opcode) {
    case GBP_IN_KEY:
        in[0].type = INPUT_KEYBOARD; in[0].ki.wScan = (WORD)(p.p1 & 0xFF);
        in[0].ki.dwFlags = KEYEVENTF_SCANCODE | ((p.p2 & 1) ? KEYEVENTF_KEYUP : 0) | ((p.p2 & 2) ? KEYEVENTF_EXTENDEDKEY : 0);
        n = 1; break;
    case GBP_IN_MOUSE_ABS: { LONG x = p.p1 & 0xFFFF, y = p.p2 & 0xFFFF; map_abs(x, y); mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, x, y); break; }
    case GBP_IN_MOUSE_REL: mouse(MOUSEEVENTF_MOVE, p.p1, p.p2); break;
    case GBP_IN_MOUSE_BTN: {
        bool d = p.p2 != 0; uint32_t m = (uint32_t)p.p1;
        if (m & 1) mouse(d ? MOUSEEVENTF_LEFTDOWN : MOUSEEVENTF_LEFTUP);
        if (m & 2) mouse(d ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_RIGHTUP);
        if (m & 4) mouse(d ? MOUSEEVENTF_MIDDLEDOWN : MOUSEEVENTF_MIDDLEUP);
        if (m & 8) mouse(d ? MOUSEEVENTF_XDOWN : MOUSEEVENTF_XUP, 0, 0, XBUTTON1);
        if (m & 16) mouse(d ? MOUSEEVENTF_XDOWN : MOUSEEVENTF_XUP, 0, 0, XBUTTON2);
        break;
    }
    case GBP_IN_MOUSE_WHEEL:
        if (p.p1) mouse(MOUSEEVENTF_WHEEL, 0, 0, (DWORD)p.p1);
        if (p.p2) mouse(MOUSEEVENTF_HWHEEL, 0, 0, (DWORD)p.p2);
        break;
    default: break;
    }
    if (n) SendInput(n, in, sizeof(INPUT));
}

// The pad is a ViGEmBus virtual Xbox 360 pad driven by raw IOCTLs (no ViGEmClient library); packets are in hvp_proto.h.
#ifndef FILE_DEVICE_BUS_EXTENDER
#define FILE_DEVICE_BUS_EXTENDER 0x2A
#endif
#define VIGEM_IOCTL(i) CTL_CODE(FILE_DEVICE_BUS_EXTENDER, 0x801 + (i), METHOD_BUFFERED, (i) == 0x200 ? FILE_READ_DATA | FILE_WRITE_DATA : FILE_WRITE_DATA)  // ViGEmBus Common.h: only the notification IOCTL is RW
static const GUID kVigem = {0x96E42B22, 0xF5E9, 0x42F8, {0xB0, 0x43, 0xED, 0x0F, 0x93, 0x2F, 0x01, 0x4F}};
struct VgPlug { ULONG Size, SerialNo, TargetType; USHORT Vid, Pid; };
struct VgSerial { ULONG Size, SerialNo; };
struct VgReport { ULONG Size, SerialNo; USHORT buttons; UCHAR lt, rt; SHORT lx, ly, rx, ry; };
struct VgNotify { ULONG Size, SerialNo; UCHAR Large, Small, Led; };

static bool vio(HANDLE h, int i, void *in, DWORD inl, void *out, DWORD outl) {  // one event per thread, not per report
    static thread_local HANDLE ev = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    OVERLAPPED o = {}; o.hEvent = ev; DWORD got = 0;
    BOOL ok = DeviceIoControl(h, VIGEM_IOCTL(i), in, inl, out, outl, &got, &o);
    if (!ok && GetLastError() == ERROR_IO_PENDING) ok = GetOverlappedResult(h, &o, &got, TRUE);
    return ok != FALSE;
}
static HANDLE vigem_open() {
    HANDLE h = INVALID_HANDLE_VALUE;
    HDEVINFO di = SetupDiGetClassDevsW(&kVigem, nullptr, nullptr, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
    if (di == INVALID_HANDLE_VALUE) return h;
    SP_DEVICE_INTERFACE_DATA d = {sizeof(d)};
    for (DWORD i = 0; h == INVALID_HANDLE_VALUE && SetupDiEnumDeviceInterfaces(di, nullptr, &kVigem, i, &d); ++i) {
        DWORD need = 0; SetupDiGetDeviceInterfaceDetailW(di, &d, nullptr, 0, &need, nullptr);
        std::vector<BYTE> b(need + 8); auto det = (PSP_DEVICE_INTERFACE_DETAIL_DATA_W)b.data(); det->cbSize = sizeof(*det);
        if (!need || !SetupDiGetDeviceInterfaceDetailW(di, &d, det, need, nullptr, nullptr)) continue;
        h = CreateFileW(det->DevicePath, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                        FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OVERLAPPED, nullptr);
        if (h == INVALID_HANDLE_VALUE) continue;
        VgSerial v = {8, 1};  // CHECK_VERSION: SerialNo field carries the API version (1)
        if (!vio(h, 2, &v, 8, nullptr, 0)) { say("vigem version check failed err=%lu", GetLastError()); CloseHandle(h); h = INVALID_HANDLE_VALUE; }
    }
    SetupDiDestroyDeviceInfoList(di);
    return h;
}
static ULONG vigem_plug(HANDLE h) {
    for (ULONG s = 1; s <= 16; ++s) {
        VgPlug p = {sizeof(p), s, 0, 0x045E, 0x028E};  // Xbox 360 wired
        if (!vio(h, 0, &p, sizeof(p), nullptr, 0)) continue;
        VgSerial w = {8, s}; vio(h, 3, &w, 8, nullptr, 0);  // wait until the pad is ready
        return s;
    }
    say("vigem plugin failed err=%lu", GetLastError());
    return 0;
}

static HANDLE g_vg = INVALID_HANDLE_VALUE;
static std::atomic<ULONG> g_serial{0};
static std::mutex g_cmx;
static std::atomic<SOCKET> g_cli{INVALID_SOCKET};
static void cli_send(const void *b, int n) {  // input socket writes come from two threads (echo, rumble)
    std::lock_guard<std::mutex> l(g_cmx);
    SOCKET s = g_cli; if (s != INVALID_SOCKET) send(s, (const char *)b, n, 0);
}
static void pad_rumble() {  // each wait pends until the game sets the motors
    for (uint32_t last = 0;;) {
        VgNotify n = {sizeof(n), g_serial};
        if (!vio(g_vg, 0x200, &n, sizeof(n), &n, sizeof(n))) { say("vigem rumble wait ended err=%lu", GetLastError()); return; }
        uint32_t m[2] = {0, (uint32_t)(n.Large | n.Small << 8)};
        if (m[1] != last) { last = m[1]; cli_send(m, 8); }  // games set the motors every frame, so only changes are sent
    }
}
static void pad_init() {
    for (int i = 0; i < 300 && (g_vg = vigem_open()) == INVALID_HANDLE_VALUE; ++i) Sleep(200);
    ULONG s = g_vg != INVALID_HANDLE_VALUE ? vigem_plug(g_vg) : 0;
    say("pad: vigem %s, virtual Xbox 360 pad %s (serial %lu)", g_vg != INVALID_HANDLE_VALUE ? "open" : "missing", s ? "plugged" : "not plugged", s);
    g_serial = s;
    if (s) pad_rumble();
}
static void pad_apply(const GbpInputPacket &a, const GbpInputPacket &b) {  // a = PAD, b = PAD_R
    static uint16_t seen; static int n;
    ULONG s = g_serial; if (!s) return;
    uint16_t bt = (uint16_t)a.p1;
    VgReport r = {sizeof(r), s, bt, (UCHAR)(a.p1 >> 16), (UCHAR)((uint32_t)a.p1 >> 24),
                  (SHORT)a.p2, (SHORT)(a.p2 >> 16), (SHORT)b.p1, (SHORT)(b.p1 >> 16)};
    vio(g_vg, 0x201, &r, sizeof(r), nullptr, 0);
    if ((bt & ~seen) && ++n <= 50) say("pad buttons 0x%04x", bt);
    seen = bt;
}

static void input_thread() {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);  // input goes ahead of capture
    WSADATA w; WSAStartup(MAKEWORD(2, 2), &w);
    for (;;) {
        SOCKET ls = socket(GBP_AF_HYPERV, SOCK_STREAM, GBP_HV_PROTOCOL_RAW);
        SockAddrHv a = {}; a.Family = GBP_AF_HYPERV;
        a.ServiceId = { GBP_INPUT_PORT, 0xfacb, 0x11e6, { 0xbd, 0x58, 0x64, 0x00, 0x6a, 0x79, 0x86, 0xd3 } };
        if (ls == INVALID_SOCKET || bind(ls, (sockaddr *)&a, sizeof(a)) || listen(ls, 1)) {
            say("input listen err=%d", WSAGetLastError());
            if (ls != INVALID_SOCKET) closesocket(ls);
            Sleep(5000); continue;
        }
        for (;;) {
            SOCKET cs = accept(ls, nullptr, nullptr);
            if (cs == INVALID_SOCKET) break;
            say("input client connected"); { SOCKET none = INVALID_SOCKET; g_cli.compare_exchange_strong(none, cs); }  // rumble goes to the first client
            std::thread([cs] {  // one thread per client, so a stuck socket does not block a new viewer
                SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
                GbpInputPacket p, pad = {}; char buf[1024]; int got = 0, r;
                while ((r = recv(cs, buf + got, (int)sizeof(buf) - got, 0)) > 0) {
                    got += r; int off = 0;
                    for (; got - off >= (int)sizeof(p); off += (int)sizeof(p)) {
                        memcpy(&p, buf + off, sizeof(p));
                        if (p.opcode == GBP_IN_PAD) { pad = p; continue; }
                        // only the last absolute move of a batch is injected
                        if (p.opcode == GBP_IN_MOUSE_ABS && !p.p3 && got - off >= 2 * (int)sizeof(p)) {
                            GbpInputPacket nx; memcpy(&nx, buf + off + sizeof(p), sizeof(nx));
                            if (nx.opcode == GBP_IN_MOUSE_ABS) continue;
                        }
                        if (p.opcode == GBP_IN_PAD_R) pad_apply(pad, p); else send_input(p);
                        if (p.p3) { std::lock_guard<std::mutex> l(g_cmx); send(cs, (const char *)&p.p3, 4, 0); }  // echo the stamp: the host logs input lag
                    }
                    memmove(buf, buf + off, got -= off);
                }
                { std::lock_guard<std::mutex> l(g_cmx); if (g_cli == cs) g_cli = INVALID_SOCKET; }
                pad_apply(GbpInputPacket{}, GbpInputPacket{});  // client gone: release every button, center the sticks
                closesocket(cs);
            }).detach();
        }
        closesocket(ls);
    }
}

static uint8_t *g_reg;
static uint64_t g_regBytes;
static GbRingHeader *H() { return (GbRingHeader *)g_reg; }

// The guest display runs at its highest refresh rate, so DWM does not hold the game to the host monitor's rate.
static uint32_t max_hz() {
    DEVMODEW m = {}; m.dmSize = sizeof(m); uint32_t best = 60;
    for (DWORD i = 0; EnumDisplaySettingsW(nullptr, i, &m); ++i)
        if (m.dmPelsWidth == kWantW && m.dmPelsHeight == kWantH && m.dmDisplayFrequency > best) best = m.dmDisplayFrequency;
    return best;
}

// A game in exclusive full screen sets its own mode again each time, so stop after three tries per window.
static uint32_t ensure_mode(HWND win) {
    static HWND forWin; static int tries;
    if (win && win != forWin) { forWin = win; tries = 0; }
    DEVMODEW dm = {}; dm.dmSize = sizeof(dm);
    EnumDisplaySettingsW(nullptr, ENUM_CURRENT_SETTINGS, &dm);
    uint32_t kWantHz = max_hz();
    if ((dm.dmPelsWidth != kWantW || dm.dmPelsHeight != kWantH || dm.dmDisplayFrequency != kWantHz) && (!win || tries++ < 3)) {
        DEVMODEW w = dm;
        w.dmPelsWidth = kWantW; w.dmPelsHeight = kWantH; w.dmDisplayFrequency = kWantHz;
        w.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY;
        LONG r = ChangeDisplaySettingsExW(nullptr, &w, nullptr, CDS_UPDATEREGISTRY, nullptr);
        say("mode was %lux%lu@%lu set %ux%u@%u -> %ld", dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency, kWantW, kWantH, kWantHz, r);
        EnumDisplaySettingsW(nullptr, ENUM_CURRENT_SETTINGS, &dm);
    }
    return dm.dmDisplayFrequency * 1000u;
}

static void reg_set(HKEY root, const wchar_t *path, const wchar_t *name, DWORD type, const void *v, DWORD n) {
    HKEY k; if (RegCreateKeyExW(root, path, 0, nullptr, 0, KEY_SET_VALUE, nullptr, &k, nullptr) == ERROR_SUCCESS) { RegSetValueExW(k, name, 0, type, (const BYTE *)v, n); RegCloseKey(k); }
}
// Makes a windowed game borderless and fills its monitor.
static void fill_monitor(HWND w) {
    if (!w || !IsWindow(w) || IsIconic(w)) return;
    MONITORINFO mi = { sizeof(mi) };
    if (!GetMonitorInfoW(MonitorFromWindow(w, MONITOR_DEFAULTTOPRIMARY), &mi)) return;
    RECT m = mi.rcMonitor, r; GetWindowRect(w, &r);
    LONG st = GetWindowLongW(w, GWL_STYLE), bad = WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX;
    if (!(st & bad) && EqualRect(&r, &m)) return;
    if (st & bad) SetWindowLongW(w, GWL_STYLE, (st & ~bad) | WS_POPUP);
    SetWindowPos(w, nullptr, m.left, m.top, m.right - m.left, m.bottom - m.top, SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
    say("game window filled %ldx%ld (was %ldx%ld style 0x%08lx)", m.right - m.left, m.bottom - m.top, r.right - r.left, r.bottom - r.top, st);
}

// A DPI-unaware game is drawn small and stretched by DWM: use 100% scaling (from the next sign-in) and mark the exe
// HIGHDPIAWARE.
static void dpi_fix(HWND game) {
    static bool once; static HWND logged;
    if (!once) {
        once = true; DWORD d = 96, one = 1;
        reg_set(HKEY_CURRENT_USER, L"Control Panel\\Desktop", L"LogPixels", REG_DWORD, &d, 4);
        reg_set(HKEY_CURRENT_USER, L"Control Panel\\Desktop", L"Win8DpiScaling", REG_DWORD, &one, 4);
        say("dpi system=%u (100%% = 96; LogPixels=96 set for the next sign-in)", GetDpiForSystem());
    }
    if (!game || game == logged) return;
    logged = game; DWORD pid = 0; GetWindowThreadProcessId(game, &pid);
    wchar_t exe[MAX_PATH] = {}; DWORD n = MAX_PATH;
    if (HANDLE p = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid)) { QueryFullProcessImageNameW(p, 0, exe, &n); CloseHandle(p); }
    static const wchar_t lay[] = L"~ HIGHDPIAWARE";
    if (exe[0]) reg_set(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows NT\\CurrentVersion\\AppCompatFlags\\Layers", exe, REG_SZ, lay, sizeof(lay));
    RECT c = {}; GetClientRect(game, &c);
    say("game window client %ldx%ld dpi %u awareness %d exe %ls", c.right, c.bottom, GetDpiForWindow(game),
        (int)GetAwarenessFromDpiAwarenessContext(GetWindowDpiAwarenessContext(game)), exe);
}

static GbSlotHeader *S(uint32_t k) { return (GbSlotHeader *)(g_reg + H()->slot0_off + k * H()->slot_bytes); }
static uint8_t *P(uint32_t k) { return (uint8_t *)S(k) + GB_SLOT_HDR_BYTES; }

struct Pending { bool full = true; std::vector<GbRect> r; };
static std::vector<Pending> g_pend;

static bool layout(uint32_t w, uint32_t h, uint32_t mhz) {
    GbRingHeader *hd = H();
    uint64_t sb = gb_slot_bytes(w, h), n = (g_regBytes - GB_HEADER_BYTES) / sb;
    if (n > GB_MAX_SLOTS) n = GB_MAX_SLOTS;
    // same size: keep the layout, because a new layout_gen makes the host rebuild its swap chain (blank frames)
    if (hd->guest_magic == GB_GUEST_MAGIC && hd->width == w && hd->height == h && hd->slot_count == (uint32_t)n && g_pend.size() == n) {
        hd->refresh_mhz = mhz;
        for (auto &p : g_pend) { p.full = true; p.r.clear(); }
        return true;
    }
    hd->guest_magic = 0; _mm_sfence();
    if (w == 0 || h == 0 || w > GB_MAX_WIDTH || h > GB_MAX_HEIGHT || n < GB_MIN_SLOTS) {
        hd->guest_status = GB_ST_ERROR;
        say("layout %ux%u does not fit region %llu (slots=%llu)", w, h, g_regBytes, n);
        return false;
    }
    hd->version = GB_RING_VERSION; hd->header_bytes = GB_HEADER_BYTES;
    hd->width = w; hd->height = h; hd->stride = w * 4; hd->format = GB_FORMAT_BGRA8;
    hd->slot_count = (uint32_t)n; hd->refresh_mhz = mhz; hd->slot_bytes = sb; hd->slot0_off = GB_HEADER_BYTES;
    LARGE_INTEGER f; QueryPerformanceFrequency(&f); hd->qpc_freq = (uint64_t)f.QuadPart;
    hd->guest_pid = GetCurrentProcessId(); hd->latest_seq = 0;
    for (uint32_t k = 0; k < n; ++k) S(k)->seq = 0;
    g_pend.assign((size_t)n, Pending{});
    hd->layout_gen = hd->layout_gen + 1;
    _mm_sfence();
    hd->guest_magic = GB_GUEST_MAGIC; hd->guest_status = GB_ST_RUNNING;
    say("layout %ux%u slots=%llu slot_bytes=%llu gen=%llu", w, h, n, sb, hd->layout_gen);
    return true;
}

static bool map_region() {
    HANDLE d = CreateFileW(GB_DEVICE_PATH_W, GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
    if (d == INVALID_HANDLE_VALUE) { say("open driver err=%lu", GetLastError()); return false; }
    GbMapOut o = {}; DWORD got = 0;
    if (!DeviceIoControl(d, IOCTL_GB_MAP, nullptr, 0, &o, sizeof(o), &got, nullptr) || got != sizeof(o)) {
        say("map ioctl err=%lu", GetLastError()); CloseHandle(d); return false;
    }
    g_reg = (uint8_t *)o.user_va; g_regBytes = o.region_bytes;  // the handle stays open: closing it removes the mapping
    say("region gpa=0x%llx bytes=%llu va=%p", o.gpa, o.region_bytes, g_reg);
    return H()->magic == GB_HOST_MAGIC;
}

static HANDLE g_ev;
static volatile bool g_closed;

// The capture thread queues GPU copies into one of kStages stages and publisher() reads them back, so capture does not
// wait for the GPU. Each stage remembers what changed since it was last filled, and only those rects are copied.
struct Job { int idx = 0; uint64_t when = 0; bool full = false; std::vector<GbRect> rects;
             wgc::Direct3D11CaptureFrame frame{ nullptr }; };  // held until its stage copy is read back
static const int kStages = 3;

// Each stage is kBands textures copied top to bottom, so band b is read back while the GPU copies band b+1.
static const int kBands = 2;  // each band costs a Flush()
static uint32_t band_h(uint32_t h) { return (h + kBands - 1) / kBands; }
static bool clip(const GbRect &r, uint32_t y0, uint32_t y1, GbRect &o) {
    uint32_t a = max(r.y, y0), e = min(r.y + r.h, y1);
    if (e <= a) return false;
    o = { r.x, a, r.w, e - a }; return true;
}
static bool g_lost;  // a frame was dropped after its rects were counted: the next published frame is marked whole
static uint64_t g_pubN, g_wake, g_mapw, g_cpy, g_pubT;  // [PUB] sums in qpc ticks: frame wake, Map wait, CPU copy

struct Cap {
    com_ptr<ID3D11Device> dev; com_ptr<ID3D11DeviceContext> ctx; com_ptr<ID3D11Texture2D> stage[kStages][kBands];
    Pending spend[kStages]; int cur = 0; bool busy[kStages] = {};
    std::mutex mx; std::condition_variable cv; std::deque<Job> q;
    wd3d::IDirect3DDevice rtdev{ nullptr };
    wgc::GraphicsCaptureItem item{ nullptr }; wgc::Direct3D11CaptureFramePool pool{ nullptr };
    wgc::GraphicsCaptureSession sess{ nullptr };
    winrt::Windows::Graphics::SizeInt32 size{};   // what goes to the ring (game window: its client area only)
    winrt::Windows::Graphics::SizeInt32 psize{};  // WGC frame size (game window: with title bar and borders)
    int ox = 0, oy = 0;                           // client area offset inside the WGC frame
    bool dirtyApi = false;
    int last = -1;         // the stage holding the newest whole picture (-1 = none yet)
    bool partial = false;  // frames since the last whole one were dirty rects only
};

// Crops a game window capture to its client area.
static void crop(Cap &c, HWND win) {
    c.ox = c.oy = 0; c.size = c.psize;
    if (!win) return;
    RECT fb, cr; POINT p = { 0, 0 };
    if (FAILED(DwmGetWindowAttribute(win, DWMWA_EXTENDED_FRAME_BOUNDS, &fb, sizeof(fb))) || !GetClientRect(win, &cr) || !ClientToScreen(win, &p)) return;
    int ox = p.x - fb.left, oy = p.y - fb.top, w = min((int)cr.right, c.psize.Width - ox), h = min((int)cr.bottom, c.psize.Height - oy);
    if (ox < 0 || oy < 0 || w < 64 || h < 64) return;
    c.ox = ox; c.oy = oy; c.size = { w, h };
}

static bool make_device(Cap &c) {
    D3D_DRIVER_TYPE types[] = { D3D_DRIVER_TYPE_HARDWARE, D3D_DRIVER_TYPE_WARP };
    for (auto t : types)
        if (SUCCEEDED(D3D11CreateDevice(nullptr, t, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0,
                                        D3D11_SDK_VERSION, c.dev.put(), nullptr, c.ctx.put()))) { say("d3d11 type=%d", t); break; }
    if (!c.dev) return false;
    com_ptr<IDXGIDevice> dx = c.dev.as<IDXGIDevice>();
    com_ptr<IInspectable> insp;
    if (FAILED(CreateDirect3D11DeviceFromDXGIDevice(dx.get(), insp.put()))) return false;
    c.rtdev = insp.as<wd3d::IDirect3DDevice>();
    if (auto mt = c.ctx.try_as<ID3D11Multithread>()) mt->SetMultithreadProtected(TRUE);  // shared with the publisher thread
    return true;
}

static void idle(Cap &c) {  // wait until the publisher holds no stage (before stages, ring layout or pool change)
    std::unique_lock<std::mutex> l(c.mx);
    c.cv.wait(l, [&] { for (bool b : c.busy) if (b) return false; return true; });
}

static bool make_stage(Cap &c) {
    idle(c);
    D3D11_TEXTURE2D_DESC d = {};
    d.Width = (UINT)c.size.Width; d.Height = (UINT)c.size.Height; d.MipLevels = 1; d.ArraySize = 1;
    d.Format = DXGI_FORMAT_B8G8R8A8_UNORM; d.SampleDesc.Count = 1; d.Usage = D3D11_USAGE_STAGING;
    d.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    c.cur = 0; c.last = -1; c.partial = false;
    uint32_t h = d.Height, bh = band_h(h);
    for (int i = 0; i < kStages; ++i) {
        c.spend[i] = Pending{};
        for (int b = 0; b < kBands; ++b) {
            c.stage[i][b] = nullptr;
            if (b * bh >= h) continue;
            d.Height = min(bh, h - b * bh);
            if (FAILED(c.dev->CreateTexture2D(&d, nullptr, c.stage[i][b].put()))) return false;
        }
    }
    return true;
}

static HWND g_badWin;  // a window whose capture failed is not retried until it is gone
static wchar_t g_gameExe[MAX_PATH];
static void read_config() {
    FILE *f = nullptr; char s[128] = {};
    if (!fopen_s(&f, "C:\\Gapbox\\display.txt", "rb") && f) {
        size_t n = fread(s, 1, sizeof(s) - 1, f); fclose(f); s[n] = 0;
        unsigned w = 0, h = 0;
        if (sscanf_s(s, "%u%*[xX]%u", &w, &h) == 2 && w >= 640 && h >= 480 && w <= GB_MAX_WIDTH && h <= GB_MAX_HEIGHT) { kWantW = w; kWantH = h; }
    }
    say("config: %ux%u", kWantW, kWantH);
}
static void read_game() {  // read again at every search: the game starts after this helper
    FILE *f = nullptr; char s[MAX_PATH] = {}; size_t k = 0;
    if (!fopen_s(&f, "C:\\Gapbox\\tools\\gb_game.txt", "rb") && f) {
        size_t n = fread(s, 1, sizeof(s) - 1, f); fclose(f); s[n] = 0;
        k = strcspn(s, "\r\n"); while (k && (s[k - 1] == ' ' || s[k - 1] == '\t')) --k;
    }
    for (size_t i = 0; i < k; ++i) g_gameExe[i] = (unsigned char)s[i];
    g_gameExe[k] = 0;
}
// The game's window is the largest visible, unowned top-level window of the process in gb_game.txt, or else of the
// process presenting 10+ fps. Null = none yet.
static HWND find_game() {
    read_game();
    struct Best { HWND w = nullptr; long long area = 0; DWORD ppid = 0; bool named = false; } b;
    if (g_reg && H()->present_fps_x10 >= 100) b.ppid = H()->present_pid;
    EnumWindows([](HWND w, LPARAM lp) -> BOOL {
        Best &b = *(Best *)lp;
        if (w == g_badWin || !IsWindowVisible(w) || IsIconic(w) || GetWindow(w, GW_OWNER)) return TRUE;
        DWORD cloaked = 0; DwmGetWindowAttribute(w, DWMWA_CLOAKED, &cloaked, sizeof(cloaked));
        if (cloaked) return TRUE;
        if (FindWindowExW(w, nullptr, L"Button", nullptr)) return TRUE;  // a message box or launcher dialog: stretching it would break it
        DWORD pid = 0; GetWindowThreadProcessId(w, &pid);
        if (!pid || pid == GetCurrentProcessId()) return TRUE;
        wchar_t path[MAX_PATH] = {}; DWORD n = MAX_PATH;
        HANDLE ph = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (!ph) return TRUE;
        BOOL ok = QueryFullProcessImageNameW(ph, 0, path, &n); CloseHandle(ph);
        if (!ok) return TRUE;
        const wchar_t *name = wcsrchr(path, L'\\'); name = name ? name + 1 : path;
        bool shell = !_wcsicmp(name, L"explorer.exe") || !_wcsicmp(name, L"dwm.exe");
        bool named = g_gameExe[0] && !_wcsicmp(name, g_gameExe);
        if (shell || (!named && pid != b.ppid)) return TRUE;
        RECT r; if (!win_rect(w, r)) return TRUE;
        long long a = (long long)(r.right - r.left) * (r.bottom - r.top);
        if (r.right - r.left >= 320 && r.bottom - r.top >= 240 && (named > b.named || (named == b.named && a > b.area))) { b.area = a; b.w = w; b.named = named; }
        return TRUE;
    }, (LPARAM)&b);
    if (g_badWin && !IsWindow(g_badWin)) g_badWin = nullptr;
    return b.w;
}

static bool start_capture(Cap &c, uint32_t mhz, HWND win) {
    auto interop = winrt::get_activation_factory<wgc::GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
    if (win) {
        if (FAILED(interop->CreateForWindow(win, winrt::guid_of<wgc::GraphicsCaptureItem>(), winrt::put_abi(c.item)))) return false;
    } else {
        HMONITOR mon = MonitorFromPoint({ 0, 0 }, MONITOR_DEFAULTTOPRIMARY);
        if (FAILED(interop->CreateForMonitor(mon, winrt::guid_of<wgc::GraphicsCaptureItem>(), winrt::put_abi(c.item)))) return false;
    }
    c.psize = c.item.Size(); crop(c, win);
    c.item.Closed([](auto &&, auto &&) { g_closed = true; SetEvent(g_ev); });
    c.pool = wgc::Direct3D11CaptureFramePool::CreateFreeThreaded(
        c.rtdev, winrt::Windows::Graphics::DirectX::DirectXPixelFormat::B8G8R8A8UIntNormalized, 5, c.psize);
    c.pool.FrameArrived([](auto &&, auto &&) { SetEvent(g_ev); });
    c.sess = c.pool.CreateCaptureSession(c.item);
    if (auto s2 = c.sess.try_as<wgc::IGraphicsCaptureSession2>()) s2.IsCursorCaptureEnabled(false);  // the host window draws the pointer
    if (auto s3 = c.sess.try_as<wgc::IGraphicsCaptureSession3>()) s3.IsBorderRequired(false);
    if (auto s4 = c.sess.try_as<wgc::IGraphicsCaptureSession4>()) {
        s4.DirtyRegionMode(wgc::GraphicsCaptureDirtyRegionMode::ReportOnly); c.dirtyApi = true;
    }
    if (auto s5 = c.sess.try_as<wgc::IGraphicsCaptureSession5>()) s5.MinUpdateInterval(winrt::Windows::Foundation::TimeSpan{ mhz ? (int64_t)(10000000000ll / mhz) : 20000 });  // one frame per guest vblank
    if (!make_stage(c) || !layout((uint32_t)c.size.Width, (uint32_t)c.size.Height, mhz)) return false;
    c.sess.StartCapture();
    g_win = win;
    say("capture %s %dx%d (frame %dx%d +%d+%d) dirty_api=%d", win ? "game window" : "monitor", c.size.Width, c.size.Height, c.psize.Width, c.psize.Height, c.ox, c.oy, (int)c.dirtyApi);
    return true;
}

static void add_rect(Pending &p, const GbRect &r) {
    if (p.full) return;
    if (p.r.size() >= kPendCap) { p.full = true; p.r.clear(); return; }
    p.r.push_back(r);
}

// Writes a finished stage into slot (seq % slot_count), copying only the rects that slot is missing.
// j.rects = what changed since the last written frame.
static void flush_frame(Cap &c, Job &j) {
    const std::vector<GbRect> &rects = j.rects; bool full = j.full; uint64_t when = j.when;
    GbRingHeader *hd = H();
    uint32_t w = hd->width, h = hd->height;
    for (auto &p : g_pend) { if (full) { p.full = true; p.r.clear(); } else for (auto &r : rects) add_rect(p, r); }
    uint64_t n = hd->latest_seq + 1;
    uint32_t k = (uint32_t)(n % hd->slot_count);
    Pending &pd = g_pend[k];
    GbRect all = { 0, 0, w, h };
    const GbRect *cp = pd.full ? &all : pd.r.data();
    size_t cn = pd.full ? 1 : pd.r.size();
    GbSlotHeader *s = S(k);
    uint8_t *dst = P(k);
    s->seq = 0; _mm_sfence();
    uint32_t bh = band_h(h);
    for (int b = 0; b < kBands; ++b) {
        ID3D11Texture2D *st = c.stage[j.idx][b].get();
        GbRect o; bool any = false;
        for (size_t i = 0; i < cn && !any; ++i) any = clip(cp[i], b * bh, (b + 1) * bh, o);
        if (!st || !any) continue;
        D3D11_MAPPED_SUBRESOURCE m; uint64_t t0 = qpc();
        HRESULT hr;  // a blocking Map would hold the context lock and stall the capture thread
        while ((hr = c.ctx->Map(st, 0, D3D11_MAP_READ, D3D11_MAP_FLAG_DO_NOT_WAIT, &m)) == DXGI_ERROR_WAS_STILL_DRAWING) SwitchToThread();
        if (FAILED(hr)) { pd.full = true; g_lost = true; return; }  // slot stays seq 0; the host never sees these rects
        uint64_t t1 = qpc(); g_mapw += t1 - t0;
        for (size_t i = 0; i < cn; ++i) {
            if (!clip(cp[i], b * bh, (b + 1) * bh, o)) continue;
            g_pc.copy(dst + (size_t)o.y * hd->stride + o.x * 4u, hd->stride, (uint8_t *)m.pData + (size_t)(o.y - b * bh) * m.RowPitch + o.x * 4u,
                      m.RowPitch, o.w * 4u, o.h);
        }
        c.ctx->Unmap(st, 0); g_cpy += qpc() - t1;
    }
    j.frame = nullptr;  // the stage copy is done, WGC may reuse that surface
    pd.full = false; pd.r.clear();
    uint64_t q = qpc(), f = hd->qpc_freq ? hd->qpc_freq : 10000000, now = q / f * 10000000 + q % f * 10000000 / f;  // 100 ns, as `when`
    s->qpc = when; s->layout_gen = hd->layout_gen; s->publish_us = now > when ? (uint32_t)((now - when) / 10) : 0;
    // the slot always holds the whole picture, so a frame may always be marked whole
    if (full || g_lost || rects.size() > GB_MAX_RECTS) s->rect_count = GB_RECTS_FULL;
    else { s->rect_count = (uint32_t)rects.size(); if (!rects.empty()) memcpy(s->rects, rects.data(), rects.size() * sizeof(GbRect)); }
    g_lost = false;
    _mm_sfence(); s->seq = n; _mm_sfence();
    hd->latest_seq = n; hd->frames_written = hd->frames_written + 1; hd->guest_heartbeat_qpc = qpc();
    g_pubT += s->publish_us; ++g_pubN;
    if (g_pubN >= 1000) {  // ms per frame; g_wake is in 100 ns units
        double ms = 1000.0 / f / g_pubN;
        say("[PUB] n=%llu publish=%.2f wake=%.2f mapwait=%.2f cpucopy=%.2f bands=%d", g_pubN, g_pubT / 1000.0 / g_pubN,
            g_wake / 10000.0 / g_pubN, g_mapw * ms, g_cpy * ms, kBands);
        g_pubN = g_wake = g_mapw = g_cpy = g_pubT = 0;
    }
}

// Copies only the rects the stage is missing from the captured texture and queues it for the publisher.
static void submit_frame(Cap &c, wgc::Direct3D11CaptureFrame const &frame, ID3D11Texture2D *tex, uint64_t when,
                         const std::vector<GbRect> &rects, bool full) {
    for (auto &p : c.spend) { if (full) { p.full = true; p.r.clear(); } else for (auto &r : rects) add_rect(p, r); }
    { uint64_t q = qpc(), f = H()->qpc_freq ? H()->qpc_freq : 10000000, now = q / f * 10000000 + q % f * 10000000 / f;
      g_wake += now > when ? now - when : 0; }
    int i;
    { std::unique_lock<std::mutex> l(c.mx);  // a stage the publisher is not reading
      c.cv.wait(l, [&] { for (bool b : c.busy) if (!b) return true; return false; });
      i = c.cur; while (c.busy[i]) i = (i + 1) % kStages; c.busy[i] = true; }
    c.cur = (i + 1) % kStages;
    Pending &sp = c.spend[i];
    GbRect all = { 0, 0, (uint32_t)c.size.Width, (uint32_t)c.size.Height };
    const GbRect *cp = sp.full ? &all : sp.r.data();
    size_t cn = sp.full ? 1 : sp.r.size();
    uint32_t bh = band_h(all.h);
    for (int b = 0; b < kBands; ++b) {  // a Flush per band, so the GPU starts on the first one at once
        for (size_t j = 0; j < cn; ++j) {
            GbRect o;
            if (!c.stage[i][b] || !clip(cp[j], b * bh, (b + 1) * bh, o)) continue;
            D3D11_BOX bx = { o.x + c.ox, o.y + c.oy, 0, o.x + o.w + c.ox, o.y + o.h + c.oy, 1 };
            c.ctx->CopySubresourceRegion(c.stage[i][b].get(), 0, o.x, o.y - b * bh, 0, tex, 0, &bx);
        }
        c.ctx->Flush();
    }
    sp.full = false; sp.r.clear();
    { std::lock_guard<std::mutex> l(c.mx); c.q.push_back(Job{ i, when, full, rects, frame }); c.last = i; }
    c.partial = !full;
    c.cv.notify_all();
}

// A still screen sends no frames, so a lost dirty rect would stay on the host until something moves: one second
// after the last partial frame, the newest stage goes out again as a whole frame.
static void republish(Cap &c) {
    int i;
    { std::lock_guard<std::mutex> l(c.mx); i = c.last; if (i < 0 || c.busy[i]) return; c.busy[i] = true; }
    uint64_t q = qpc(), f = H()->qpc_freq ? H()->qpc_freq : 10000000, now = q / f * 10000000 + q % f * 10000000 / f;
    { std::lock_guard<std::mutex> l(c.mx); c.q.push_back(Job{ i, now, true, {}, wgc::Direct3D11CaptureFrame{ nullptr } }); }
    c.partial = false;
    c.cv.notify_all();
}

static void publisher(Cap *cp) {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_ABOVE_NORMAL);
    Cap &c = *cp;
    for (;;) {
        Job j;
        { std::unique_lock<std::mutex> l(c.mx); c.cv.wait(l, [&] { return !c.q.empty(); }); j = std::move(c.q.front()); c.q.pop_front(); }
        flush_frame(c, j);
        j.frame = nullptr;
        { std::lock_guard<std::mutex> l(c.mx); c.busy[j.idx] = false; }
        c.cv.notify_all();
    }
}

// Game fps: an ETW session counts DXGI Present_Start events per process, whatever the display or capture shows.
static const GUID kDxgiProv = { 0xCA11C036, 0x0102, 0x4A2D, { 0xA6, 0xAD, 0xF0, 0x3C, 0xFE, 0xD5, 0xD3, 0xC9 } };
static const wchar_t kEtwName[] = L"GbPresentCount";
static std::mutex g_pmx;
static std::unordered_map<uint32_t, uint32_t> g_pcount;

// Present_Start (42) to Present_Stop (43) on one thread = how long the game blocks in Present.
static std::unordered_map<uint32_t, uint64_t> g_pstart, g_pblock;  // tid -> start qpc; pid -> blocked qpc ticks
static void WINAPI on_event(PEVENT_RECORD e) {
    USHORT id = e->EventHeader.EventDescriptor.Id;
    if ((id != 42 && id != 43) || e->EventHeader.ProcessId == GetCurrentProcessId()) return;
    std::lock_guard<std::mutex> l(g_pmx);
    uint64_t ts = (uint64_t)e->EventHeader.TimeStamp.QuadPart;
    if (id == 42) { ++g_pcount[e->EventHeader.ProcessId]; g_pstart[e->EventHeader.ThreadId] = ts; return; }
    auto it = g_pstart.find(e->EventHeader.ThreadId);
    if (it != g_pstart.end()) { g_pblock[e->EventHeader.ProcessId] += ts - it->second; g_pstart.erase(it); }
}
static bool dwm_frames(uint64_t &frames, uint64_t &refresh) {  // totals: frames composed by DWM, display refreshes
    static auto fn = (HRESULT(WINAPI *)(HWND, DWM_TIMING_INFO *))GetProcAddress(LoadLibraryW(L"dwmapi.dll"), "DwmGetCompositionTimingInfo");
    DWM_TIMING_INFO ti = {}; ti.cbSize = sizeof(ti);
    if (!fn || FAILED(fn(nullptr, &ti))) return false;
    frames = ti.cFrame; refresh = ti.cRefresh; return true;
}

static void present_thread() {
    struct { EVENT_TRACE_PROPERTIES p; wchar_t name[64]; } b;
    auto props = [&]() { memset(&b, 0, sizeof(b)); b.p.Wnode.BufferSize = sizeof(b); b.p.Wnode.Flags = WNODE_FLAG_TRACED_GUID;
                          b.p.Wnode.ClientContext = 1; b.p.LogFileMode = EVENT_TRACE_REAL_TIME_MODE;
                          b.p.LoggerNameOffset = offsetof(decltype(b), name); return &b.p; };
    ControlTraceW(0, kEtwName, props(), EVENT_TRACE_CONTROL_STOP);  // a session left by an earlier run
    TRACEHANDLE sh = 0;
    ULONG r = StartTraceW(&sh, kEtwName, props());
    if (r == ERROR_SUCCESS)
    {   // only events 42 and 43; if the filter is refused, take every DXGI event
        struct { EVENT_FILTER_EVENT_ID f; USHORT more; } ids = { { TRUE, 0, 2, { 42 } }, 43 };
        EVENT_FILTER_DESCRIPTOR fd = { (ULONGLONG)&ids, sizeof(EVENT_FILTER_EVENT_ID) + sizeof(USHORT), EVENT_FILTER_TYPE_EVENT_ID };
        ENABLE_TRACE_PARAMETERS tp = { ENABLE_TRACE_PARAMETERS_VERSION_2 }; tp.EnableFilterDesc = &fd; tp.FilterDescCount = 1;
        if (EnableTraceEx2(sh, &kDxgiProv, EVENT_CONTROL_CODE_ENABLE_PROVIDER, TRACE_LEVEL_INFORMATION, ~0ull, 0, 0, &tp) != ERROR_SUCCESS)
            r = EnableTraceEx2(sh, &kDxgiProv, EVENT_CONTROL_CODE_ENABLE_PROVIDER, TRACE_LEVEL_VERBOSE, ~0ull, 0, 0, nullptr);
    }
    if (r != ERROR_SUCCESS) { say("present counter: etw start err=%lu (game fps stays 0)", r); return; }
    EVENT_TRACE_LOGFILEW lf = {};
    lf.LoggerName = (LPWSTR)kEtwName;
    lf.ProcessTraceMode = PROCESS_TRACE_MODE_REAL_TIME | PROCESS_TRACE_MODE_EVENT_RECORD;
    lf.EventRecordCallback = on_event;
    TRACEHANDLE th = OpenTraceW(&lf);
    if (th == INVALID_PROCESSTRACE_HANDLE) { say("present counter: open err=%lu", GetLastError()); return; }
    std::thread([th]() mutable { ProcessTrace(&th, 1, nullptr, nullptr); }).detach();
    say("present counter on (DXGI Present_Start)");
    uint64_t t0 = qpc(), f = 0; { LARGE_INTEGER q; QueryPerformanceFrequency(&q); f = (uint64_t)q.QuadPart; }
    uint64_t df0 = 0, dr0 = 0, tick = 0; bool dok = dwm_frames(df0, dr0);
    for (;;) {
        Sleep(1000);
        std::unordered_map<uint32_t, uint32_t> m; std::unordered_map<uint32_t, uint64_t> bl;
        { std::lock_guard<std::mutex> l(g_pmx); m.swap(g_pcount); bl.swap(g_pblock); }
        uint64_t t1 = qpc(); uint32_t pid = 0, n = 0;
        for (auto &kv : m) if (kv.second > n) { n = kv.second; pid = kv.first; }
        uint64_t df1 = 0, dr1 = 0; bool dok1 = dwm_frames(df1, dr1);
        if (++tick % 5 == 0) {
            double s = (double)(t1 - t0) / f;
            say("[PACE] game=%.1f present_ms=%.2f dwm_fps=%.1f refresh_hz=%.1f dwm_ok=%d", n / s,
                n ? (double)bl[pid] * 1000.0 / f / n : 0.0, dok && dok1 ? (df1 - df0) / s : -1.0, dok && dok1 ? (dr1 - dr0) / s : -1.0, (int)(dok && dok1));
        }
        df0 = df1; dr0 = dr1; dok = dok1;
        GbRingHeader *hd = H();
        hd->present_fps_x10 = (uint32_t)((uint64_t)n * 10ull * f / (t1 - t0 ? t1 - t0 : 1));
        hd->present_pid = pid; _mm_sfence(); hd->present_qpc = t1;
        t0 = t1;
    }
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    wchar_t me[MAX_PATH] = {}; GetModuleFileNameW(nullptr, me, MAX_PATH);
    std::wstring dir = me; dir.resize(dir.find_last_of(L'\\') + 1);
    g_log = _wfsopen((dir + L"gapbox_capture.log").c_str(), L"a", _SH_DENYNO);
    HANDLE one = CreateMutexW(nullptr, TRUE, L"Global\\GapboxCaptureOne");
    if (GetLastError() == ERROR_ALREADY_EXISTS) { say("already running"); return 0; }
    (void)one;
    SetPriorityClass(GetCurrentProcess(), ABOVE_NORMAL_PRIORITY_CLASS); SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_ABOVE_NORMAL);  // the game runs at High
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);  // physical pixels, no DPI virtualization
    say("start pid=%lu", GetCurrentProcessId());
    read_config();
    std::thread(input_thread).detach();
    std::thread(pad_init).detach();
    while (!map_region()) Sleep(2000);  // the driver is not loaded or the host magic is not written yet
    std::thread(present_thread).detach();
    winrt::init_apartment(winrt::apartment_type::multi_threaded);
    g_ev = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    Cap c;
    bool hadWin = false;  // the last capture was a game window that just went away
    if (!make_device(c)) { say("no d3d11 device"); H()->guest_status = GB_ST_ERROR; return 1; }
    g_pc.start();
    std::thread(publisher, &c).detach();
    for (;;) {
        g_closed = false;
        HWND win = find_game();
        // a closed game window is usually replaced at once (launcher -> game, mode change): wait up to 3 s for the
        // next one instead of flashing the desktop
        for (int i = 0; hadWin && !win && i < 12; ++i) { H()->guest_heartbeat_qpc = qpc(); Sleep(250); win = find_game(); }
        hadWin = false;
        uint32_t mhz = ensure_mode(win);
        dpi_fix(win);
        fill_monitor(win);
        bool started = false;
        try { started = start_capture(c, mhz, win); }
        catch (winrt::hresult_error const &e) { say("capture start hr=0x%08x", (unsigned)e.code()); }
        if (!started) {
            say("capture start failed (%s)", win ? "game window; monitor next" : "monitor");
            if (win) g_badWin = win; else Sleep(2000);
            g_win = nullptr;
            try { if (c.sess) c.sess.Close(); if (c.pool) c.pool.Close(); } catch (...) {}
            c.sess = nullptr; c.pool = nullptr; c.item = nullptr;
            continue;
        }
        std::vector<GbRect> rects;
        ULONGLONG nextCheck = GetTickCount64() + 250, nextWin = GetTickCount64() + 1000, nextFull = 0;  // the first frame of a capture goes out whole: its dirty list may not cover the screen
        HWND cand = nullptr;  // monitor -> game window only when the same window is found twice in a row (1 s apart)
        while (!g_closed) {
            if (GetTickCount64() >= nextCheck) {
                nextCheck = GetTickCount64() + 250;
                // a minimized window sends no frames
                if (win && IsWindow(win) && IsIconic(win)) { ShowWindow(win, SW_RESTORE); SetForegroundWindow(win); }
                fill_monitor(win);
            }
            if (GetTickCount64() >= nextWin) {
                nextWin = GetTickCount64() + 1000;
                if (win) {
                    if (!IsWindow(win)) { hadWin = true; break; }
                    DWORD cl = 0; DwmGetWindowAttribute(win, DWMWA_CLOAKED, &cl, sizeof(cl));
                    if (!IsWindowVisible(win) || cl) { say("game window hidden; restarting capture"); hadWin = true; break; }
                    auto was = c.size; int wox = c.ox, woy = c.oy; crop(c, win);
                    if (wox != c.ox || woy != c.oy) nextFull = 0;  // the client area moved inside the same frame size
                    if (was.Width != c.size.Width || was.Height != c.size.Height) { hadWin = true; break; }
                }
                else { HWND g = find_game(); if (g && g == cand) break; cand = g; }
            }
            if (WaitForSingleObject(g_ev, 1000) == WAIT_TIMEOUT) { H()->guest_heartbeat_qpc = qpc(); if (c.partial) republish(c); continue; }
            bool resized = false;
            while (auto f = c.pool.TryGetNextFrame()) {
                auto cs = f.ContentSize();
                if (cs.Width != c.psize.Width || cs.Height != c.psize.Height) { c.psize = cs; resized = true; break; }
                bool got = false, full = false;
                rects.clear();
                if (c.dirtyApi) if (auto f2 = f.try_as<wgc::IDirect3D11CaptureFrame2>()) {
                    for (auto const &r : f2.DirtyRegions()) {
                        int x0 = max(r.X - c.ox, 0), y0 = max(r.Y - c.oy, 0), x1 = min(r.X + r.Width - c.ox, c.size.Width), y1 = min(r.Y + r.Height - c.oy, c.size.Height);
                        if (x1 > x0 && y1 > y0) { rects.push_back({ (uint32_t)x0, (uint32_t)y0, (uint32_t)(x1 - x0), (uint32_t)(y1 - y0) }); got = true; }
                    }
                }
                if (!got) full = true;  // no dirty list: treat it as a whole frame
                // one whole frame a second, in case WGC misses a dirty region
                if (GetTickCount64() >= nextFull) { nextFull = GetTickCount64() + 1000; full = true; }
                if (!full && rects.empty()) continue;
                auto acc = f.Surface().as<Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess>();
                com_ptr<ID3D11Texture2D> tex;
                if (FAILED(acc->GetInterface(__uuidof(ID3D11Texture2D), tex.put_void()))) continue;
                submit_frame(c, f, tex.get(), (uint64_t)f.SystemRelativeTime().count(), rects, full);
            }
            if (resized) {
                c.pool.Recreate(c.rtdev, winrt::Windows::Graphics::DirectX::DirectXPixelFormat::B8G8R8A8UIntNormalized, 5, c.psize);
                crop(c, win);
                if (!make_stage(c) || !layout((uint32_t)c.size.Width, (uint32_t)c.size.Height, ensure_mode(win))) { g_closed = true; break; }
            }
        }
        say("capture item closed or game window changed; restarting");
        g_win = nullptr;
        idle(c);  // the publisher must release every frame before the pool closes
        if (c.sess) c.sess.Close();
        if (c.pool) c.pool.Close();
        c.sess = nullptr; c.pool = nullptr; c.item = nullptr;
        Sleep(50);
    }
}
