// gapbox_viewer.exe: the host-side game viewer. Reads the raw BGRA frame ring the guest writes into the shared memory
// section (src/guest/native/ring.h), uploads only the dirty rects into a D3D11 texture and presents it through a
// flip-model swap chain. No encoding anywhere. Keys, mouse and game pads go back to the guest over AF_HYPERV port
// 0x1711 (src/common/proto.h GbpInputPacket). The section is mapped read-only; every guest field is bounds-checked.
//
// Without --host-hwnd it is a normal app window (menu: Fullscreen, Send Ctrl+Alt+Del, Stop VM, Minimize, Close).
// With --host-hwnd it becomes a child of that window and keeps the picture letterboxed inside it; fullscreen then
// turns the host's top-level window borderless over the monitor, so screen recorders keep capturing one window.
// Never topmost; F11 toggles fullscreen; Win keys go to the guest through a low-level hook while the viewer has focus;
// fullscreen leaves by itself when no frame or heartbeat came for 2 s or the VM is gone; Ctrl+Alt+End leaves
// fullscreen and frees the mouse.
//
// Usage: gapbox_viewer.exe [--host-hwnd <n>] [--vm-guid <guid>] [--ring <name>] [--mutex <name>] [--log <file>]
//                          [--state <state.json>] [--control <control.cmd>] [--stats <file>] [--audio <file>] [--no-pad]
//   --host-hwnd  window to live inside (decimal handle), e.g. the Gapbox app's viewport
//   --vm-guid    VM runtime id for the hv sockets (else "runtime_id" from --state, reread on every reconnect)
//   --ring       shared section name, default Global\GapboxRing
//   --mutex      single-instance mutex, default Local\GapboxViewer
//   --log        log file, default %TEMP%\gapbox_viewer.log
//   --state      runner state JSON: "runtime_id" and "phase" (idle/stopped/error closes the viewer)
//   --control    the runner's control file; Stop VM writes "STOP" into it
//   --stats      written once a second after the first picture: "shown N", "game N", "pad N" lines
//   --audio      host volume settings file, plain text, one "key value" pair per line, ASCII, keys lower case:
//                  volume 80      integer 0-100, clamped; default 100
//                  mute 1         0 = sound on, any other number = muted; default 0
//                Missing file or key keeps the default; unknown keys are skipped; parsing stops at the first line
//                that is not "word number". Read at start and again on WM_APP + 3 with wParam 3.
//   --no-pad     no game pad input: raw input for pads is not registered and nothing pad-related is sent
// The host app may post WM_APP + 3 (WM_HOSTCMD) to the viewer: wParam 1 = toggle fullscreen, 2 = Ctrl+Alt+Del,
// 3 = reread --audio.
#include <winsock2.h>
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_5.h>
#include <d3dcompiler.h>
#pragma comment(lib, "d3dcompiler.lib")
#include <wrl/client.h>
#include <atomic>
#include <cstdio>
#include <share.h>
#include <cstring>
#include <string>
#include <vector>
#include <algorithm>
#include "ring.h"
#include "proto.h"
#include "pcopy.h"  // multi-threaded frame copy
using Microsoft::WRL::ComPtr;

// set from the command line in wWinMain; an empty path turns that feature off
static std::wstring kSection = L"Global\\GapboxRing";
static std::wstring kMutex = L"Local\\GapboxViewer";
static std::wstring kState, kControl, kFps, kAudioSet;
static bool g_noPad;  // --no-pad: no game pad input at all (the guest then keeps its own pad idle)
static FILE* g_log;
#define LOG(...) do { if (g_log) { fprintf(g_log, __VA_ARGS__); fputc('\n', g_log); } } while (0)  // flushed once a second on the UI thread (WM_APP + 2)
static std::atomic<uint32_t> g_shownFps;  // shown fps + 1 (0 = no picture yet); the UI thread writes the stats file

enum { ID_FULL = 1, ID_CAD, ID_STOP, ID_MIN, ID_CLOSE };
enum { WM_WINKEY = WM_APP + 1, WM_HOSTCMD = WM_APP + 3 };   // WINKEY: wp = scancode | 0x100 ext, lp = up; HOSTCMD: see the header
static HWND g_hwnd;
static HMENU g_menu;
static RECT g_fullrc;               // monitor rect fullscreen must keep
static HWND g_parent;               // host window we are a WS_CHILD of, or null = own window
static bool g_full;
static RECT g_restore;             // windowed rect to return to
static std::atomic<uint32_t> g_w{0}, g_h{0};
static std::atomic<bool> g_box{false};  // picture letterboxed inside the client (GPU scale path), mouse maps to it
// The guest-aspect rect centered in a cw x ch client; the render viewport and mouse_abs use the same one.
static RECT view_rect(LONG cw, LONG ch, LONG gw, LONG gh) {
    LONG vw = cw, vh = ch;
    const long long a = (long long)cw * gh, b = (long long)ch * gw;
    if (gw > 0 && gh > 0 && (a > b ? a - b : b - a) * 100 > (a > b ? a : b) * 3) {  // within 3% of the shape: fill, no bars
        if (a > b) vw = (LONG)((long long)ch * gw / gh); else vh = (LONG)((long long)cw * gh / gw); }
    LONG x = (cw - vw) / 2, y = (ch - vh) / 2; return {x, y, x + vw, y + vh};
}
static uint64_t g_presents;         // Present calls (render thread only)
static std::atomic<ULONGLONG> g_alive{0};   // tick of the last new frame or guest heartbeat (render thread)
static GUID g_vm;  // first id; each connect rereads runtime_id (RESTART gives a new id, the viewer stays)
static bool vm_from_state(GUID* g);
static std::atomic<SOCKET> g_in{INVALID_SOCKET};
static bool g_down[512];
static bool g_win_swallowed[2];    // LWin, RWin downs we took from the host: their key-up is taken too
static UINT g_scf = DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT; static UINT g_pf = DXGI_PRESENT_DO_NOT_WAIT;  // no vsync: + ALLOW_TEARING when supported
static HANDLE g_lw = nullptr; static bool g_ready = false;
static std::atomic<int> g_padn{0};  // pads connected (UI timer), "pad N" in the stats file
// keys, Win keys and the pad go to the guest only while the viewer itself has the keyboard focus inside the
// foreground window (host window or our fullscreen popup); a click on the picture gives it focus
static bool in_focus() {
    HWND fg = GetForegroundWindow(); GUITHREADINFO gi = {sizeof(gi)};
    return g_hwnd && fg && (fg == g_hwnd || fg == GetAncestor(g_hwnd, GA_ROOT)) &&
           GetGUIThreadInfo(GetWindowThreadProcessId(fg, nullptr), &gi) && gi.hwndFocus == g_hwnd;
}

struct SockaddrHv { ADDRESS_FAMILY Family; USHORT Reserved; GUID VmId; GUID ServiceId; };
#include "pad_send.h"  // game pad on the input socket (RawInput events) + lag stats
static void send_pkt(uint16_t op, int32_t p1, int32_t p2) {
    SOCKET s = g_in; if (s == INVALID_SOCKET) return;
    // p3 = host send time in us, even (odd = pad); the guest echoes it after SendInput
    uint32_t t = (uint32_t)qpc_us(now_qpc()) & ~1u; if (!t) t = 2;
    GbpInputPacket p = {GBP_MAGIC_INPUT, GBP_PROTO_VERSION, op, p1, p2, t};
    send(s, (const char*)&p, sizeof(p), 0);
}
static DWORD WINAPI input_conn(LPVOID) {  // keeps one connection to the guest listener; blocking recv = 0 CPU
    for (;;) {
        SOCKET s = socket(GBP_AF_HYPERV, SOCK_STREAM, GBP_HV_PROTOCOL_RAW);
        GUID vm = g_vm, t; if (vm_from_state(&t)) vm = t;
        SockaddrHv a = {34, 0, vm, {GBP_INPUT_PORT, 0xfacb, 0x11e6, {0xbd, 0x58, 0x64, 0x00, 0x6a, 0x79, 0x86, 0xd3}}};
        if (s != INVALID_SOCKET && connect(s, (sockaddr*)&a, sizeof(a)) == 0) {
            LOG("input connected"); g_padfresh = true; g_in = s;
            LagStat L = {"keys/mouse"}, P = {"pad"}; uint32_t e[2]; int got = 0, r;  // echoes of p3: lag = round trip / 2
            while ((r = recv(s, (char*)e + got, (got >= 4 && !e[0] ? 8 : 4) - got, 0)) > 0) {
                got += r;
                if (got == 4 && e[0]) { got = 0; lag_add(e[0] & 1 ? P : L, ((uint32_t)qpc_us(now_qpc()) - e[0]) / 2); }
                else if (got == 8) { got = 0; rumble_post((uint8_t)e[1], (uint8_t)(e[1] >> 8)); }  // u32 0 + big | small << 8
            }
            g_in = INVALID_SOCKET; LOG("input disconnected"); pad_stop();
        }
        if (s != INVALID_SOCKET) closesocket(s);
        Sleep(1000);
    }
}
static void key(UINT sc, bool up) {
    sc &= 0x1FF; if (g_down[sc] == !up) return; g_down[sc] = !up;
    send_pkt(GBP_IN_KEY, sc & 0xFF, (up ? 1 : 0) | ((sc & 0x100) ? 2 : 0));
}
static void release_all() { for (UINT i = 0; i < 512; ++i) if (g_down[i]) key(i, true); }

// Win keys never reach a normal window (the host shell takes them). While the viewer is the foreground window the
// hook takes LWin/RWin from the host and posts them to the viewer; a down it took always gets its up taken and sent
// too, even if focus moved meanwhile, so neither side keeps a stuck key. The hook only posts: it returns at once.
static LRESULT CALLBACK kb_hook(int code, WPARAM wp, LPARAM lp) {
    if (code == HC_ACTION) {
        auto* k = (const KBDLLHOOKSTRUCT*)lp;
        if (k->vkCode == VK_LWIN || k->vkCode == VK_RWIN) {
            int i = k->vkCode == VK_RWIN; bool up = (k->flags & LLKHF_UP) != 0;
            if (up ? g_win_swallowed[i] : in_focus() && !IsIconic(GetAncestor(g_hwnd, GA_ROOT))) {
                g_win_swallowed[i] = !up;
                PostMessageW(g_hwnd, WM_WINKEY, (k->scanCode & 0xFF) | 0x100, up);
                return 1;
            }
        }
    }
    return CallNextHookEx(nullptr, code, wp, lp);
}

static std::string state_field(const char* key);
static void audio_settings();
static HWND g_hostroot;   // the host's top-level window while it is borderless fullscreen around us
static bool guest_monitor(MONITORINFO* out) {  // the host monitor whose mode = the guest frame (1:1 there)
    struct C { MONITORINFO mi; bool ok; } c = {{sizeof(MONITORINFO)}, false};
    {   // the window's own monitor first, so two equal screens never send fullscreen to the other one
        HWND at = g_parent ? GetAncestor(g_parent, GA_ROOT) : g_hwnd;
        MONITORINFOEXW mx = {}; mx.cbSize = sizeof(mx); DEVMODEW dm = {}; dm.dmSize = sizeof(dm);
        if (at && GetMonitorInfoW(MonitorFromWindow(at, MONITOR_DEFAULTTONEAREST), &mx) && EnumDisplaySettingsW(mx.szDevice, ENUM_CURRENT_SETTINGS, &dm)
            && g_w && dm.dmPelsWidth == g_w && dm.dmPelsHeight == g_h) {
            c.mi.rcMonitor = mx.rcMonitor; c.mi.rcWork = mx.rcWork; if (out) *out = c.mi; return true; }
    }
    EnumDisplayMonitors(nullptr, nullptr, [](HMONITOR m, HDC, LPRECT, LPARAM l) -> BOOL {
        C& c = *(C*)l; MONITORINFOEXW mx = {}; mx.cbSize = sizeof(mx); DEVMODEW dm = {}; dm.dmSize = sizeof(dm);
        if (GetMonitorInfoW(m, &mx) && EnumDisplaySettingsW(mx.szDevice, ENUM_CURRENT_SETTINGS, &dm) && g_w && dm.dmPelsWidth == g_w && dm.dmPelsHeight == g_h) {
            c.mi.rcMonitor = mx.rcMonitor; c.mi.rcWork = mx.rcWork; c.ok = true; return FALSE; }
        return TRUE; }, (LPARAM)&c);
    if (c.ok && out) *out = c.mi; return c.ok;
}
// Fullscreen inside a host window keeps the picture inside the host's top-level: that top-level turns borderless
// over the monitor, its other children are hidden and we cover its whole client, so a screen recorder capturing that
// window keeps the same HWND in both modes.
static LONG_PTR g_hoststyle; static RECT g_hostrect; static std::vector<HWND> g_hidden;
static void host_full(bool on) {
    if (on) {
        g_hostroot = GetAncestor(g_parent, GA_ROOT); g_hoststyle = GetWindowLongPtrW(g_hostroot, GWL_STYLE);
        // a viewer killed while fullscreen leaves the host frameless; never save that as its normal style
        if ((g_hoststyle & WS_CAPTION) != WS_CAPTION) g_hoststyle = (g_hoststyle & ~WS_POPUP) | WS_OVERLAPPEDWINDOW;
        GetWindowRect(g_hostroot, &g_hostrect);
        g_hidden.clear();
        for (HWND c = GetWindow(g_hostroot, GW_CHILD); c; c = GetWindow(c, GW_HWNDNEXT))
            if (c != g_hwnd && c != g_parent && IsWindowVisible(c)) g_hidden.push_back(c);
        SetParent(g_hwnd, g_hostroot);
        SetWindowLongPtrW(g_hostroot, GWL_STYLE, (g_hoststyle & ~(WS_OVERLAPPEDWINDOW | WS_MAXIMIZE)) | WS_POPUP);
        SetWindowPos(g_hostroot, HWND_NOTOPMOST, g_fullrc.left, g_fullrc.top, g_fullrc.right - g_fullrc.left, g_fullrc.bottom - g_fullrc.top, SWP_FRAMECHANGED | SWP_SHOWWINDOW);
        for (HWND c : g_hidden) ShowWindow(c, SW_HIDE);
        if (g_parent != g_hostroot) ShowWindow(g_parent, SW_HIDE);
        RECT c; GetClientRect(g_hostroot, &c);
        SetWindowPos(g_hwnd, HWND_TOP, 0, 0, c.right, c.bottom, SWP_SHOWWINDOW);
        SetForegroundWindow(g_hostroot); SetFocus(g_hwnd);
    } else if (g_hostroot) {
        if (IsWindow(g_hostroot)) {
            for (HWND c : g_hidden) if (IsWindow(c)) ShowWindow(c, SW_SHOWNA);
            if (g_parent != g_hostroot && IsWindow(g_parent)) ShowWindow(g_parent, SW_SHOWNA);
            SetWindowLongPtrW(g_hostroot, GWL_STYLE, g_hoststyle);
            SetWindowPos(g_hostroot, nullptr, g_hostrect.left, g_hostrect.top, g_hostrect.right - g_hostrect.left, g_hostrect.bottom - g_hostrect.top, SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW);
        }
        g_hostroot = nullptr; g_hidden.clear();
    }
}
static void set_full(bool on) {
    if (on == g_full) return;
    g_full = on;
    ClipCursor(nullptr);  // the viewer never confines the host mouse, in any mode
    if (g_parent) {
        if (on) { MONITORINFO mi = {sizeof(mi)}; if (!guest_monitor(&mi)) GetMonitorInfoW(MonitorFromWindow(g_parent, MONITOR_DEFAULTTONEAREST), &mi); g_fullrc = mi.rcMonitor; host_full(true); }
        else { host_full(false); SetWindowLongPtrW(g_hwnd, GWL_STYLE, WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS); SetParent(g_hwnd, g_parent); PostMessageW(g_hwnd, WM_APP, 0, 0); }
        LOG("fullscreen %s (inside the host window)", on ? "on" : "off"); return;
    }
    if (on) {
        // the popup alone covers the monitor, so DWM can flip it directly
        MONITORINFO mi = {sizeof(mi)}; if (!guest_monitor(&mi)) GetMonitorInfoW(MonitorFromWindow(g_hwnd, MONITOR_DEFAULTTONEAREST), &mi);
        g_fullrc = mi.rcMonitor;
        GetWindowRect(g_hwnd, &g_restore);
        SetMenu(g_hwnd, nullptr);
        SetWindowLongPtrW(g_hwnd, GWL_STYLE, WS_POPUP | WS_VISIBLE);
        // HWND_NOTOPMOST: other windows, Task Manager and Alt+Tab can always come in front
        SetWindowPos(g_hwnd, HWND_NOTOPMOST, mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right - mi.rcMonitor.left,
                     mi.rcMonitor.bottom - mi.rcMonitor.top, SWP_FRAMECHANGED | SWP_SHOWWINDOW);
        SetForegroundWindow(g_hwnd); SetFocus(g_hwnd);
    } else {
        SetWindowLongPtrW(g_hwnd, GWL_STYLE, WS_OVERLAPPEDWINDOW | WS_VISIBLE);
        SetMenu(g_hwnd, g_menu);
        SetWindowPos(g_hwnd, HWND_NOTOPMOST, g_restore.left, g_restore.top, g_restore.right - g_restore.left,
                     g_restore.bottom - g_restore.top, SWP_FRAMECHANGED | SWP_SHOWWINDOW);
    }
    LOG("fullscreen %s", on ? "on" : "off");
}
static LPARAM g_gamefps;  // game presents/s x10 from WM_APP + 2 (UI thread)
static bool g_auto_full;  // auto fullscreen done; re-armed when the guest drops (VM restart)
static void leave_full(const char* why) {  // safety exit: window back, mouse free, cursor visible, keys up
    if (g_full) LOG("leaving fullscreen: %s", why);
    if (strcmp(why, "Esc") && strcmp(why, "Ctrl+Alt+End")) g_auto_full = false;
    set_full(false); ClipCursor(nullptr); release_all();
}
static void fit_window() {  // first guest layout: client area = guest size (capped to the work area), centered
    if (g_parent) {  // child: the largest guest-aspect rect centered in the host window, so resizing keeps the picture
        if (g_full) return;
        RECT p, c, w; GetClientRect(g_parent, &p); GetClientRect(g_hwnd, &c);
        LONG pw = p.right, ph = p.bottom, gw = g_w ? (LONG)g_w.load() : 16, gh = g_h ? (LONG)g_h.load() : 9, cw = pw, ch = ph;
        if ((long long)pw * gh > (long long)ph * gw) cw = (LONG)((long long)ph * gw / gh); else ch = (LONG)((long long)pw * gh / gw);
        GetWindowRect(g_hwnd, &w); MapWindowPoints(nullptr, g_parent, (POINT*)&w, 2);
        if (c.right != cw || c.bottom != ch || w.left != (pw - cw) / 2 || w.top != (ph - ch) / 2)
            SetWindowPos(g_hwnd, nullptr, (pw - cw) / 2, (ph - ch) / 2, cw, ch, SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW);
        return;
    }
    uint32_t w = g_w ? g_w.load() : 1280, h = g_h ? g_h.load() : 720;
    MONITORINFO mi = {sizeof(mi)}; GetMonitorInfoW(MonitorFromWindow(g_hwnd, MONITOR_DEFAULTTONEAREST), &mi);
    // a normal window; F11 gives 1:1 fullscreen
    RECT r = {0, 0, (LONG)w, (LONG)h};
    AdjustWindowRectExForDpi(&r, WS_OVERLAPPEDWINDOW, TRUE, 0, GetDpiForWindow(g_hwnd));
    LONG ww = r.right - r.left, wh = r.bottom - r.top, aw = mi.rcWork.right - mi.rcWork.left, ah = mi.rcWork.bottom - mi.rcWork.top;
    if (ww > aw || wh > ah) { double s = (double)aw / ww < (double)ah / wh ? (double)aw / ww : (double)ah / wh; ww = (LONG)(ww * s); wh = (LONG)(wh * s); }
    g_restore = {mi.rcWork.left + (aw - ww) / 2, mi.rcWork.top + (ah - wh) / 2, 0, 0};
    g_restore.right = g_restore.left + ww; g_restore.bottom = g_restore.top + wh;
    if (!g_full) SetWindowPos(g_hwnd, HWND_NOTOPMOST, g_restore.left, g_restore.top, ww, wh, SWP_SHOWWINDOW);
}
static void mouse_abs(LPARAM lp) {  // client coords -> 0..65535 over the picture rect (letterbox-aware)
    RECT c; GetClientRect(g_hwnd, &c);
    if (g_box) c = view_rect(c.right, c.bottom, (LONG)g_w.load(), (LONG)g_h.load());
    int cw = c.right - c.left, ch = c.bottom - c.top; if (cw < 2 || ch < 2) return;
    int x = (short)LOWORD(lp) - c.left, y = (short)HIWORD(lp) - c.top;
    x = x < 0 ? 0 : x >= cw ? cw - 1 : x; y = y < 0 ? 0 : y >= ch ? ch - 1 : y;
    send_pkt(GBP_IN_MOUSE_ABS, (int)((long long)x * 65535 / (cw - 1)), (int)((long long)y * 65535 / (ch - 1)));
}
// Games that want the mouse locked stop when it leaves the screen, so a click on the picture while a game
// presents locks the mouse: host cursor hidden and kept in the picture, raw mouse deltas go to the guest as relative
// moves. Freed by Ctrl+Alt+End, by losing focus (Alt+Tab, Win key) or when the game stops presenting.
static bool g_lock;
static void lock_clip() { RECT c; GetClientRect(g_hwnd, &c); MapWindowPoints(g_hwnd, nullptr, (POINT*)&c, 2); ClipCursor(&c); }
static void set_lock(bool on, const char* why) {
    if (on == g_lock) return;
    g_lock = on;
    RAWINPUTDEVICE d = {1, 2, on ? 0u : (DWORD)RIDEV_REMOVE, on ? g_hwnd : nullptr};
    RegisterRawInputDevices(&d, 1, sizeof(d));
    if (on) lock_clip(); else ClipCursor(nullptr);
    SetCursor(on ? nullptr : LoadCursorW(nullptr, IDC_ARROW));
    LOG("mouse lock %s: %s", on ? "on" : "off", why);
}
static void send_cad() {  // scancodes: Ctrl 0x1D, Alt 0x38, Del 0x53 (E0)
    release_all();
    key(0x1D, false); key(0x38, false); key(0x153, false); key(0x153, true); key(0x38, true); key(0x1D, true);
}
static void stop_vm() {  // the runner reads STOP from its control file and shuts the VM down; the viewer closes after
    FILE* f = nullptr;
    if (kControl.empty()) { LOG("stop vm: no --control file given"); return; }
    if (!_wfopen_s(&f, kControl.c_str(), L"wb") && f) { fputs("STOP", f); fclose(f); LOG("stop vm requested"); }
    else LOG("stop vm: cannot write the control file");
}
static LRESULT CALLBACK wndproc(HWND hwnd, UINT m, WPARAM wp, LPARAM lp) {
    static const int kBtn[][3] = {{WM_LBUTTONDOWN, 1, 1}, {WM_LBUTTONUP, 1, 0}, {WM_RBUTTONDOWN, 2, 1}, {WM_RBUTTONUP, 2, 0},
                                  {WM_MBUTTONDOWN, 4, 1}, {WM_MBUTTONUP, 4, 0}};
    switch (m) {
    case WM_INPUT:
        if (g_lock) { RAWINPUT ri; UINT n = sizeof(ri);
            if (GetRawInputData((HRAWINPUT)lp, RID_INPUT, &ri, &n, sizeof(RAWINPUTHEADER)) != (UINT)-1 && ri.header.dwType == RIM_TYPEMOUSE) {
                if (!(ri.data.mouse.usFlags & MOUSE_MOVE_ABSOLUTE) && (ri.data.mouse.lLastX || ri.data.mouse.lLastY))
                    send_pkt(GBP_IN_MOUSE_REL, ri.data.mouse.lLastX, ri.data.mouse.lLastY);
                return DefWindowProcW(hwnd, m, wp, lp); } }
        if (!g_noPad) pad_raw((HRAWINPUT)lp);
        return DefWindowProcW(hwnd, m, wp, lp);
    case WM_INPUT_DEVICE_CHANGE: if (!g_noPad) pad_change(wp, (HANDLE)lp); return 0;
    case WM_KEYDOWN: case WM_SYSKEYDOWN: case WM_KEYUP: case WM_SYSKEYUP: {
        bool up = m == WM_KEYUP || m == WM_SYSKEYUP;
        if (wp == VK_F11) { if (!up && !(lp & (1 << 30))) set_full(!g_full); return 0; }
        if (wp == VK_ESCAPE && g_full) { if (!up) leave_full("Esc"); return 0; }  // Esc brings the window frame back
        if (wp == VK_END && !up && (GetKeyState(VK_CONTROL) & 0x8000) && (GetKeyState(VK_MENU) & 0x8000)) {
            set_lock(false, "Ctrl+Alt+End"); leave_full("Ctrl+Alt+End"); return 0;
        }
        key(((lp >> 16) & 0xFF) | ((lp & (1 << 24)) ? 0x100 : 0), up);
        return 0;  // Alt+F4, Alt etc. go to the guest; the top bar is used with the mouse
    }
    case WM_WINKEY: key((UINT)wp, lp != 0); return 0;
    case WM_HOSTCMD: if (wp == 1) set_full(!g_full); else if (wp == 2) send_cad(); else if (wp == 3) audio_settings(); return 0;
    case WM_SYSCHAR: case WM_CHAR: return 0;
    case WM_COMMAND:
        switch (LOWORD(wp)) {
        case ID_FULL: set_full(!g_full); return 0;
        case ID_CAD: send_cad(); return 0;
        case ID_STOP: stop_vm(); return 0;
        case ID_MIN: ShowWindow(hwnd, SW_MINIMIZE); return 0;
        case ID_CLOSE: DestroyWindow(hwnd); return 0;
        }
        break;
    case WM_MOUSEMOVE: if (!g_lock) mouse_abs(lp); return 0;  // absolute in both modes: the guest cursor sits under the host one
    case WM_LBUTTONDOWN: case WM_LBUTTONUP: case WM_RBUTTONDOWN: case WM_RBUTTONUP: case WM_MBUTTONDOWN: case WM_MBUTTONUP:
        if (!g_lock) mouse_abs(lp);
        if (m == WM_LBUTTONDOWN && !g_lock && g_gamefps >= 200 && in_focus()) set_lock(true, "click while the game presents");
        for (auto& b : kBtn) if (b[0] == (int)m) send_pkt(GBP_IN_MOUSE_BTN, b[1], b[2]);
        if (m == WM_LBUTTONDOWN || m == WM_RBUTTONDOWN || m == WM_MBUTTONDOWN) { SetFocus(hwnd); SetCapture(hwnd); } else ReleaseCapture();
        return 0;
    case WM_XBUTTONDOWN: case WM_XBUTTONUP:
        send_pkt(GBP_IN_MOUSE_BTN, HIWORD(wp) == XBUTTON1 ? 8 : 16, m == WM_XBUTTONDOWN); return TRUE;
    case WM_MOUSEWHEEL: send_pkt(GBP_IN_MOUSE_WHEEL, GET_WHEEL_DELTA_WPARAM(wp), 0); return 0;
    case WM_MOUSEHWHEEL: send_pkt(GBP_IN_MOUSE_WHEEL, 0, GET_WHEEL_DELTA_WPARAM(wp)); return 0;
    case WM_SETCURSOR:  // the host draws the arrow (zero lag); the guest has no mouse device so it draws none
        if (LOWORD(lp) == HTCLIENT) { SetCursor(g_lock ? nullptr : LoadCursorW(nullptr, IDC_ARROW)); return TRUE; }
        break;
    case WM_KILLFOCUS: set_lock(false, "focus lost"); release_all(); pad_put(HvPad{}, 0); ClipCursor(nullptr); break;  // nothing stays held
    case WM_APP: fit_window(); return 0;  // guest layout changed
    case WM_APP + 2: {  // wp = ring frames/s x10, lp = game presents/s x10 (0 = counter not running)
        wchar_t t[128]; g_gamefps = lp;
        if (lp) swprintf(t, 128, L"Gapbox - game %u fps | shown %u fps", (unsigned)(lp / 10), (unsigned)(wp / 10));
        else swprintf(t, 128, L"Gapbox - shown %u fps", (unsigned)(wp / 10));
        SetWindowTextW(hwnd, t);
        if (uint32_t sh = g_shownFps.load(); sh && !kFps.empty()) { FILE* f = nullptr;  // file I/O stays off the render thread
            if (!_wfopen_s(&f, kFps.c_str(), L"wb") && f) { fprintf(f, "shown %u\ngame %u\npad %d\n", sh - 1, (unsigned)(lp / 10), g_padn.load()); fclose(f); } }
        if (g_log) fflush(g_log);
        return 0;
    }
    case WM_TIMER: {  // 250 ms watchdog: a stalled or gone VM never holds the screen
        static ULONGLONG last_state = 0; ULONGLONG now = GetTickCount64();
        if (g_full && g_alive && now - g_alive > 2000) leave_full("no new frame or heartbeat for 2 s");
        if (g_parent && !IsWindow(g_parent)) { LOG("host window gone: closing"); DestroyWindow(hwnd); return 0; }
        if (g_full) { HWND top = g_hostroot ? g_hostroot : hwnd; RECT r; GetWindowRect(top, &r);  // stay on the 1:1 monitor
            if (!EqualRect(&r, &g_fullrc)) SetWindowPos(top, nullptr, g_fullrc.left, g_fullrc.top,
                g_fullrc.right - g_fullrc.left, g_fullrc.bottom - g_fullrc.top, SWP_NOZORDER | SWP_NOACTIVATE);
            if (g_hostroot) { RECT c, m; GetClientRect(g_hostroot, &c); GetClientRect(hwnd, &m);
                if (c.right != m.right || c.bottom != m.bottom) SetWindowPos(hwnd, HWND_TOP, 0, 0, c.right, c.bottom, SWP_NOACTIVATE); } }
        if (g_lock) { if (!in_focus() || IsIconic(GetAncestor(hwnd, GA_ROOT))) set_lock(false, "not in front");
            else if (g_gamefps < 100) set_lock(false, "game stopped presenting"); else lock_clip(); }
        if (g_parent) fit_window();   // follow the host window's size (a non-elevated host cannot move an elevated child: UIPI)
        if (now - last_state >= 1000) {
            last_state = now;
            int n = 0; XINPUT_STATE xs;
            for (auto& d : g_rawpads) n += d.second.kind != 0;
            for (DWORD i = 0; i < 4; ++i) n += XInputGetState(i, &xs) == ERROR_SUCCESS;
            g_padn = n;
            std::string ph = state_field("phase");
            if (ph == "idle" || ph == "stopped" || ph == "error") { leave_full("vm gone"); LOG("vm phase %s: closing", ph.c_str()); DestroyWindow(hwnd); }
        }
        return 0;
    }
    case WM_ERASEBKGND: return 1;
    case WM_DESTROY: set_lock(false, "closing"); host_full(false); ClipCursor(nullptr); release_all(); PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(hwnd, m, wp, lp);
}

static bool layout_ok(const GbRingHeader& h, size_t view) {
    return h.guest_magic == GB_GUEST_MAGIC && h.version == GB_RING_VERSION && h.header_bytes == GB_HEADER_BYTES &&
           h.format == GB_FORMAT_BGRA8 && h.width >= 1 && h.width <= GB_MAX_WIDTH && h.height >= 1 && h.height <= GB_MAX_HEIGHT &&
           h.stride == h.width * 4 && h.slot_count >= GB_MIN_SLOTS && h.slot_count <= GB_MAX_SLOTS &&
           h.slot0_off == GB_HEADER_BYTES && h.slot_bytes == gb_slot_bytes(h.width, h.height) &&
           h.slot0_off + h.slot_count * h.slot_bytes <= view;
}
// Draws the frame into the letterboxed rect when the client is not the frame's size: Catmull-Rom (9 bilinear taps) to
// enlarge, an area filter to shrink. DXGI's own STRETCH is soft and skips source pixels.
static const char kScaleHlsl[] = R"(
Texture2D t : register(t0); SamplerState s : register(s0);
cbuffer C : register(b0) { float2 src; float2 dst; };
struct V { float4 p : SV_Position; float2 uv : TEXCOORD0; };
V vs(uint i : SV_VertexID) { V o; float2 q = float2((i << 1) & 2, i & 2); o.uv = q; o.p = float4(q * float2(2, -2) + float2(-1, 1), 0, 1); return o; }
float4 S(float2 u) { return t.SampleLevel(s, u, 0); }
float4 ps(V v) : SV_Target {
    float2 r = src / dst, uv = v.uv;
    if (r.x <= 1 && r.y <= 1) {
        float2 sp = uv * src - 0.5, tc = floor(sp) + 0.5, f = sp - floor(sp);
        float2 w0 = f * (-0.5 + f * (1.0 - 0.5 * f)), w1 = 1.0 + f * f * (-2.5 + 1.5 * f);
        float2 w2 = f * (0.5 + f * (2.0 - 1.5 * f)), w3 = f * f * (-0.5 + 0.5 * f);
        float2 w12 = w1 + w2, t0 = (tc - 1) / src, t3 = (tc + 2) / src, t12 = (tc + w2 / w12) / src;
        float4 c = (S(float2(t0.x, t0.y)) * w0.x + S(float2(t12.x, t0.y)) * w12.x + S(float2(t3.x, t0.y)) * w3.x) * w0.y
                 + (S(float2(t0.x, t12.y)) * w0.x + S(float2(t12.x, t12.y)) * w12.x + S(float2(t3.x, t12.y)) * w3.x) * w12.y
                 + (S(float2(t0.x, t3.y)) * w0.x + S(float2(t12.x, t3.y)) * w12.x + S(float2(t3.x, t3.y)) * w3.x) * w3.y;
        return float4(saturate(c.rgb), 1);
    }
    int2 n = clamp((int2)ceil(r), 1, 6); float4 c = 0;
    for (int y = 0; y < n.y; ++y) for (int x = 0; x < n.x; ++x) c += S(uv + ((float2(x, y) + 0.5) / n - 0.5) * r / src);
    return float4(c.rgb / (n.x * n.y), 1);
}
)";
static bool make_scaler(ID3D11Device* dev, ComPtr<ID3D11VertexShader>& vs, ComPtr<ID3D11PixelShader>& ps,
                        ComPtr<ID3D11SamplerState>& smp, ComPtr<ID3D11Buffer>& cb) {
    ComPtr<ID3DBlob> v, p, err;
    if (FAILED(D3DCompile(kScaleHlsl, sizeof(kScaleHlsl) - 1, "scale", nullptr, nullptr, "vs", "vs_4_0", D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &v, &err)) ||
        FAILED(D3DCompile(kScaleHlsl, sizeof(kScaleHlsl) - 1, "scale", nullptr, nullptr, "ps", "ps_4_0", D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &p, &err))) {
        LOG("scale shader compile failed: %s", err ? (const char*)err->GetBufferPointer() : "?"); return false;
    }
    D3D11_SAMPLER_DESC sd = {D3D11_FILTER_MIN_MAG_MIP_LINEAR, D3D11_TEXTURE_ADDRESS_CLAMP, D3D11_TEXTURE_ADDRESS_CLAMP, D3D11_TEXTURE_ADDRESS_CLAMP};
    sd.ComparisonFunc = D3D11_COMPARISON_NEVER; sd.MaxLOD = D3D11_FLOAT32_MAX;
    D3D11_BUFFER_DESC bd = {16, D3D11_USAGE_DEFAULT, D3D11_BIND_CONSTANT_BUFFER};
    return SUCCEEDED(dev->CreateVertexShader(v->GetBufferPointer(), v->GetBufferSize(), nullptr, &vs)) &&
           SUCCEEDED(dev->CreatePixelShader(p->GetBufferPointer(), p->GetBufferSize(), nullptr, &ps)) &&
           SUCCEEDED(dev->CreateSamplerState(&sd, &smp)) && SUCCEEDED(dev->CreateBuffer(&bd, nullptr, &cb));
}
// one line per size change: frame, client (physical px), monitor mode, DPI and which path presents it
static void log_size(uint32_t w, uint32_t h, LONG cw, LONG ch, bool gpu) {
    MONITORINFOEXW mi = {}; mi.cbSize = sizeof(mi); GetMonitorInfoW(MonitorFromWindow(g_hwnd, MONITOR_DEFAULTTONEAREST), &mi);
    DEVMODEW dm = {}; dm.dmSize = sizeof(dm); EnumDisplaySettingsW(mi.szDevice, ENUM_CURRENT_SETTINGS, &dm);
    RECT v = view_rect(cw, ch, (LONG)w, (LONG)h);
    const char* how = (LONG)w == cw && (LONG)h == ch ? "1:1" : !gpu ? "dxgi-stretch" : (LONG)w > v.right - v.left ? "area-down" : "bicubic-up";
    LOG("size %s frame %ux%u client %ldx%ld view %ldx%ld+%ld+%ld monitor %lux%lu@%lu dpi %u scale %s%s", g_full ? "fullscreen" : "windowed",
        w, h, cw, ch, v.right - v.left, v.bottom - v.top, v.left, v.top, dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency,
        GetDpiForWindow(g_hwnd), how, dm.dmPelsWidth && (dm.dmPelsWidth != w || dm.dmPelsHeight != h) ? " (guest mode differs from this monitor)" : "");
}
static DWORD WINAPI render(LPVOID) {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_ABOVE_NORMAL);
    HANDLE sec = nullptr; const uint8_t* base = nullptr; size_t view = 0;
    while (!base) {  // the runner creates the section before the VM starts; wait for it
        if ((sec = OpenFileMappingW(FILE_MAP_READ, FALSE, kSection.c_str())) && (base = (const uint8_t*)MapViewOfFile(sec, FILE_MAP_READ, 0, 0, 0))) break;
        if (sec) CloseHandle(sec);
        Sleep(500);
    }
    MEMORY_BASIC_INFORMATION mbi = {}; VirtualQuery(base, &mbi, sizeof(mbi)); view = mbi.RegionSize;
    LOG("section mapped read-only, %zu bytes", view);
    auto* rh = (const volatile GbRingHeader*)base;

    ComPtr<ID3D11Device> dev; ComPtr<ID3D11DeviceContext> ctx;
    D3D_FEATURE_LEVEL fl = D3D_FEATURE_LEVEL_11_0;
    if (FAILED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT | D3D11_CREATE_DEVICE_SINGLETHREADED, &fl, 1, D3D11_SDK_VERSION, &dev, nullptr, &ctx))) {
        LOG("D3D11CreateDevice failed"); ExitProcess(3);
    }
    ComPtr<IDXGIDevice1> dxd; dev.As(&dxd); dxd->SetMaximumFrameLatency(1);
    ComPtr<IDXGIAdapter> ad; dxd->GetAdapter(&ad);
    ComPtr<IDXGIFactory2> fac; ad->GetParent(IID_PPV_ARGS(&fac));
    ComPtr<IDXGISwapChain1> sc; ComPtr<ID3D11Texture2D> tex, up; ComPtr<IDXGIOutput> out;
    ComPtr<ID3D11VertexShader> svs; ComPtr<ID3D11PixelShader> sps; ComPtr<ID3D11SamplerState> smp; ComPtr<ID3D11Buffer> scb;
    ComPtr<ID3D11ShaderResourceView> srv, srvUp; bool fromUp = false; float lk[4] = {};  // a full frame is shown straight from up
    const bool gpu = make_scaler(dev.Get(), svs, sps, smp, scb); g_box = gpu;
    uint32_t bw = 0, bh = 0; LONG lw = -1, lh = -1; uint32_t lfw = 0, lfh = 0; bool lfull = false;  // back buffer size; last logged
    static PCopy pc; pc.start(); std::vector<uint32_t> upl, pubv, wq, vbl;  // per-stage us per frame
    uint64_t upEnd = 0;
    uint32_t w = 0, h = 0, slots = 0; uint64_t gen = ~0ull, shown = 0, hb = 0; bool full = true;
    RECT cr = {};

    // while frames flow, poll the ring every 0.5 ms and present a new frame at once; after 0.5 s without one, wait for vblanks
    HANDLE tm = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    ULONGLONG lastNew = 0; uint64_t lastUs = 0, offMin = ~0ull, pq = 0; uint32_t ppub = 0; bool pend = false, rs = false; std::vector<uint32_t> lag, ft;
    for (;;) {
        if (tm && sc && GetTickCount64() - lastNew < 500) {  // a new frame already in the ring never waits
            if (rh->latest_seq == shown) { LARGE_INTEGER d; d.QuadPart = -5000; SetWaitableTimer(tm, &d, 0, nullptr, nullptr, FALSE); WaitForSingleObject(tm, 2); } }
        else if (!out || FAILED(out->WaitForVBlank())) Sleep(sc ? 6 : 250);  // paced to the display, no busy loop
        uint64_t g0 = rh->layout_gen; GbRingHeader hd; memcpy(&hd, (const void*)rh, 128);   // snapshot; validate the copy, never the live bytes
        if (rh->layout_gen != g0 || hd.layout_gen != g0) hd.guest_magic = 0;  // torn by layout(): treat as not ready
        if (hd.guest_heartbeat_qpc != hb) { hb = hd.guest_heartbeat_qpc; g_alive = GetTickCount64(); }
        {   // once a second the UI thread gets the game's fps and the ring's frame rate for the title
            static ULONGLONG t0 = 0; static uint64_t s0 = 0, p0 = 0; ULONGLONG now = GetTickCount64();
            if (now - t0 >= 1000) {
                if (t0 && g_presents) g_shownFps = (uint32_t)((g_presents - p0) * 1000ull / (now - t0)) + 1;
                {   // every 10 s, game fps next to shown fps
                    static ULONGLONG m0 = 0; static uint64_t mp = 0, gsum = 0, gn = 0; gsum += rh->present_fps_x10; ++gn;
                    if (!m0) { m0 = now; mp = g_presents; gsum = gn = 0; }
                    else if (now - m0 >= 10000) { double sh = (g_presents - mp) * 1000.0 / (now - m0), ga = gsum / 10.0 / gn;
                        LOG("fps game %.1f shown %.1f match %.1f%%", ga, sh, ga > 0 ? sh * 100.0 / ga : 0.0); m0 = now; mp = g_presents; gsum = gn = 0;
                        // visible top-level windows of the viewer and the host window's process; one window = 1
                        DWORD pids[2] = {GetCurrentProcessId(), 0}; if (g_parent) GetWindowThreadProcessId(g_parent, &pids[1]);
                        struct C { DWORD* p; int n; } cw = {pids, 0};
                        EnumWindows([](HWND x, LPARAM l) -> BOOL { auto* c = (C*)l; DWORD q = 0; GetWindowThreadProcessId(x, &q);
                            if ((q == c->p[0] || q == c->p[1]) && IsWindowVisible(x) && !GetWindow(x, GW_OWNER)) ++c->n; return TRUE; }, (LPARAM)&cw);
                        LOG("windows visible top-level=%d", cw.n); }
                }
                p0 = g_presents;
                uint64_t L = hd.latest_seq;
                WPARAM ring = t0 && L >= s0 ? (WPARAM)((L - s0) * 10000ull / (now - t0)) : 0;
                PostMessageW(g_hwnd, WM_APP + 2, ring, (LPARAM)rh->present_fps_x10);
                t0 = now; s0 = L;
            }
        }
        if (!layout_ok(hd, view)) { gen = ~0ull; continue; }
        if (hd.layout_gen != gen || hd.width != w || hd.height != h) {
            bool same = tex && sc && hd.width == w && hd.height == h;  // capture restarted at the same size: keep the old picture up
            w = hd.width; h = hd.height; slots = hd.slot_count; gen = hd.layout_gen; full = true; shown = 0; offMin = ~0ull; fromUp = false; lk[0] = 0;
            if (!same) {
            D3D11_TEXTURE2D_DESC td = {w, h, 1, 1, DXGI_FORMAT_B8G8R8A8_UNORM, {1, 0}, D3D11_USAGE_DEFAULT, D3D11_BIND_SHADER_RESOURCE, 0, 0};
            tex.Reset(); srv.Reset(); dev->CreateTexture2D(&td, nullptr, &tex);
            if (gpu && tex) dev->CreateShaderResourceView(tex.Get(), nullptr, &srv);
            td.Usage = D3D11_USAGE_DYNAMIC; td.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;  // full frames: Map + 4-thread copy
            up.Reset(); srvUp.Reset(); dev->CreateTexture2D(&td, nullptr, &up);
            if (gpu && up) dev->CreateShaderResourceView(up.Get(), nullptr, &srvUp);
            RECT c0; GetClientRect(g_hwnd, &c0);  // buffers = client size (frame size only without the shader)
            bw = gpu && c0.right > 0 && c0.bottom > 0 ? (uint32_t)c0.right : w; bh = gpu && c0.right > 0 && c0.bottom > 0 ? (uint32_t)c0.bottom : h;
            if (!sc) {
                // STRETCH only covers the moment between a resize and ResizeBuffers, and the case without the shader
                { ComPtr<IDXGIFactory5> f5; BOOL t = FALSE; if (SUCCEEDED(fac.As(&f5)) && SUCCEEDED(f5->CheckFeatureSupport(DXGI_FEATURE_PRESENT_ALLOW_TEARING, &t, sizeof(t))) && t) { g_scf |= DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING; g_pf |= DXGI_PRESENT_ALLOW_TEARING; } LOG("tearing %d", t); }
                DXGI_SWAP_CHAIN_DESC1 sd = {bw, bh, DXGI_FORMAT_B8G8R8A8_UNORM, FALSE, {1, 0}, DXGI_USAGE_RENDER_TARGET_OUTPUT, 3,
                                            DXGI_SCALING_STRETCH, DXGI_SWAP_EFFECT_FLIP_DISCARD, DXGI_ALPHA_MODE_IGNORE, g_scf};
                if (FAILED(fac->CreateSwapChainForHwnd(dev.Get(), g_hwnd, &sd, nullptr, nullptr, &sc))) { LOG("swap chain failed"); ExitProcess(4); }
                fac->MakeWindowAssociation(g_hwnd, DXGI_MWA_NO_ALT_ENTER);
                sc->GetContainingOutput(&out);
                // at most one queued frame, so the chain always takes the newest
                { ComPtr<IDXGISwapChain2> s2; if (SUCCEEDED(sc.As(&s2))) { s2->SetMaximumFrameLatency(1); g_lw = s2->GetFrameLatencyWaitableObject(); } LOG("present vsync waitable=%d", g_lw ? 1 : 0); }
            } else sc->ResizeBuffers(3, bw, bh, DXGI_FORMAT_B8G8R8A8_UNORM, g_scf);
            g_w = w; g_h = h; PostMessageW(g_hwnd, WM_APP, 0, 0);
            }
            LOG("layout gen %llu: %ux%u slots %u refresh %u mHz", (unsigned long long)gen, w, h, slots, hd.refresh_mhz);
        }
        RECT c; GetClientRect(g_hwnd, &c);
        bool resized = memcmp(&c, &cr, sizeof(c)) != 0; cr = c;  // window resized/fullscreen: present again to rescale
        rs |= resized;
        if (gpu && sc && c.right > 0 && c.bottom > 0 && ((uint32_t)c.right != bw || (uint32_t)c.bottom != bh)) {
            bw = c.right; bh = c.bottom;  // no RTV/back buffer is held between frames, so this always succeeds
            if (FAILED(sc->ResizeBuffers(3, bw, bh, DXGI_FORMAT_B8G8R8A8_UNORM, g_scf))) LOG("resize buffers %ux%u failed", bw, bh);
            rs = true;
        }
        if (sc && w && (c.right != lw || c.bottom != lh || w != lfw || h != lfh || g_full != lfull)) {
            lw = c.right; lh = c.bottom; lfw = w; lfh = h; lfull = g_full; log_size(w, h, lw, lh, gpu);
        }
        uint64_t L = hd.latest_seq;
        auto slot = [&](uint64_t n) { return (const volatile GbSlotHeader*)(base + hd.slot0_off + (n % slots) * hd.slot_bytes); };
        // upload a new frame at once, never gated by the chain; only the present waits for the waitable
        if (L && L != shown && slot(L)->seq == L && slot(L)->layout_gen == gen) {
            g_alive = GetTickCount64();
            // rects to upload: frame L's rects if L == shown+1, the union over shown+1..L if within the ring, else all
            static D3D11_BOX boxes[GB_MAX_RECTS]; uint32_t nb = 0;
            if (!full && L > shown && L - shown < slots) {
                for (uint64_t n = shown + 1; n <= L && !full; ++n) {
                    auto* s = slot(n); if (s->seq != n) { full = true; break; }
                    uint32_t rc = s->rect_count;
                    if (rc == GB_RECTS_FULL || rc > GB_MAX_RECTS || nb + rc > GB_MAX_RECTS) { full = true; break; }
                    for (uint32_t i = 0; i < rc; ++i) {
                        uint32_t x = s->rects[i].x, y = s->rects[i].y, rw = s->rects[i].w, rh2 = s->rects[i].h;
                        if (x >= w || y >= h || !rw || !rh2) continue;
                        boxes[nb++] = {x, y, 0, x + (rw < w - x ? rw : w - x), y + (rh2 < h - y ? rh2 : h - y), 1};
                    }
                    if (s->seq != n) full = true;                // lapped while reading its rects
                }
            } else full = true;
            const uint8_t* px = (const uint8_t*)slot(L) + GB_SLOT_HDR_BYTES;
            if (full) { boxes[0] = {0, 0, 0, w, h, 1}; nb = 1; }
            uint64_t u0 = now_qpc(), area = 0;
            for (uint32_t i = 0; i < nb; ++i) area += (uint64_t)(boxes[i].right - boxes[i].left) * (boxes[i].bottom - boxes[i].top);
            D3D11_MAPPED_SUBRESOURCE mp;  // over half the frame changed: copy the whole frame on 4 threads
            if (up && area * 2 > (uint64_t)w * h && SUCCEEDED(ctx->Map(up.Get(), 0, D3D11_MAP_WRITE_DISCARD, 0, &mp))) {
                pc.copy((uint8_t*)mp.pData, mp.RowPitch, px, hd.stride, (size_t)w * 4, h);
                ctx->Unmap(up.Get(), 0); fromUp = true;  // tex catches up on the next partial frame
            } else {
                if (fromUp) { ctx->CopyResource(tex.Get(), up.Get()); fromUp = false; }
                for (uint32_t i = 0; i < nb; ++i)
                    ctx->UpdateSubresource(tex.Get(), 0, &boxes[i], px + (size_t)boxes[i].top * hd.stride + boxes[i].left * 4, hd.stride, 0);
            }
            upEnd = now_qpc(); upl.push_back((uint32_t)(qpc_us(upEnd) - qpc_us(u0))); pubv.push_back((uint32_t)slot(L)->publish_us);
            pq = slot(L)->qpc; ppub = slot(L)->publish_us;
            if (slot(L)->seq != L || slot(L)->layout_gen != gen) { full = true; continue; }  // the writer lapped this slot mid-copy
            full = false; shown = L; pend = true;
        }
        if (!pend && !rs) continue;  // nothing new
        rs = false;
        if (full) continue;  // tex was torn by a lap: wait for the full upload
        // Without tearing, present only when the chain can take a frame, and keep the waitable's token until a Present
        // succeeds (WAS_STILL_DRAWING would lose it). Sync interval 0 lets DWM show the newest frame at each vblank.
        static bool tok = false;
        if (g_lw && !tok && !(g_pf & DXGI_PRESENT_ALLOW_TEARING)) {
             if (WaitForSingleObject(g_lw, 0) == WAIT_TIMEOUT) { rs = true; continue; } tok = true; }
        uint64_t q0 = now_qpc();
        ComPtr<ID3D11Texture2D> bb; sc->GetBuffer(0, IID_PPV_ARGS(&bb));
        if (!gpu || (bw == w && bh == h))  // 1:1; the FLIP_DISCARD back buffer is undefined, so always copy the whole frame
            ctx->CopyResource(bb.Get(), fromUp ? up.Get() : tex.Get());
        else {
            ComPtr<ID3D11RenderTargetView> rtv; dev->CreateRenderTargetView(bb.Get(), nullptr, &rtv);
            RECT v = view_rect((LONG)bw, (LONG)bh, (LONG)w, (LONG)h);
            static const float black[4] = {0, 0, 0, 1}; if (v.right - v.left < (LONG)bw || v.bottom - v.top < (LONG)bh) ctx->ClearRenderTargetView(rtv.Get(), black);  // bars only
            float k[4] = {(float)w, (float)h, (float)(v.right - v.left), (float)(v.bottom - v.top)};
            if (memcmp(k, lk, sizeof(k))) { ctx->UpdateSubresource(scb.Get(), 0, nullptr, k, 0, 0); memcpy(lk, k, sizeof(k)); }
            D3D11_VIEWPORT vp = {(float)v.left, (float)v.top, k[2], k[3], 0, 1};
            ID3D11RenderTargetView* rt = rtv.Get(); ID3D11ShaderResourceView* sv = fromUp ? srvUp.Get() : srv.Get(); ID3D11SamplerState* sm = smp.Get(); ID3D11Buffer* cbp = scb.Get();
            ctx->OMSetRenderTargets(1, &rt, nullptr); ctx->RSSetViewports(1, &vp);
            ctx->IASetInputLayout(nullptr); ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            ctx->VSSetShader(svs.Get(), nullptr, 0); ctx->PSSetShader(sps.Get(), nullptr, 0);
            ctx->PSSetShaderResources(0, 1, &sv); ctx->PSSetSamplers(0, 1, &sm); ctx->PSSetConstantBuffers(0, 1, &cbp);
            ctx->Draw(3, 0);
            ID3D11ShaderResourceView* nsv = nullptr; ctx->PSSetShaderResources(0, 1, &nsv);  // tex is a copy target next frame
            ctx->OMSetRenderTargets(0, nullptr, nullptr);  // ResizeBuffers fails while the back buffer is bound
        }
        // DO_NOT_WAIT: a full flip queue must not block this thread; the frame stays pending for the next tick
        if (sc->Present(0, g_pf) == DXGI_ERROR_WAS_STILL_DRAWING) { rs = true; continue; }
        ++g_presents; tok = false;
        {   // present -> vblank time, from the DXGI frame statistics
            static uint64_t pqpc[16]; static UINT lastPc; UINT pc2 = 0;
            if (SUCCEEDED(sc->GetLastPresentCount(&pc2))) pqpc[pc2 & 15] = q0;
            DXGI_FRAME_STATISTICS fs;
            if (SUCCEEDED(sc->GetFrameStatistics(&fs)) && fs.PresentCount != lastPc && pc2 - fs.PresentCount < 16) {
                lastPc = fs.PresentCount; uint64_t a = pqpc[fs.PresentCount & 15], v = (uint64_t)fs.SyncQPCTime.QuadPart;
                if (a && v > a) vbl.push_back((uint32_t)(qpc_us(v) - qpc_us(a)));
            }
        }
        if (!pend) continue;  // rescale only: no lag sample
        pend = false; wq.push_back((uint32_t)(qpc_us(q0) - qpc_us(upEnd)));
        {   // Guest capture to host present. The two clocks differ, so publish -> present is measured relative to the
            // fastest frame seen (shared memory has almost no transit time).
            uint64_t now = qpc_us(now_qpc()), pub = pq / 10 + ppub, off = now - pub;
            if (off < offMin) offMin = off;
            lag.push_back((uint32_t)(ppub + (off - offMin)));
            if (lastUs) ft.push_back((uint32_t)(now - lastUs));
            lastUs = now; lastNew = GetTickCount64();
            if (lag.size() >= 1000) {
                auto pct = [](std::vector<uint32_t>& v, int p) { if (v.empty()) return 0.0; auto m = v.begin() + v.size() * p / 100; std::nth_element(v.begin(), m, v.end()); return *m / 1000.0; };
                double l50 = pct(lag, 50), l99 = pct(lag, 99), f50 = pct(ft, 50), f99 = pct(ft, 99);
                LOG("frame lag n=%zu capture->present p50=%.2fms p99=%.2fms | frame time p50=%.2fms p99=%.2fms", lag.size(), l50, l99, f50, f99);
                LOG("frame stages guest capture->publish p50=%.2fms p99=%.2fms | host arrive->upload p50=%.2fms p99=%.2fms"
                    " | upload->present p50=%.2fms p99=%.2fms | present->vblank p50=%.2fms p99=%.2fms n=%zu",
                    pct(pubv, 50), pct(pubv, 99), pct(upl, 50), pct(upl, 99), pct(wq, 50), pct(wq, 99), pct(vbl, 50), pct(vbl, 99), vbl.size());
                lag.clear(); ft.clear(); upl.clear(); pubv.clear(); wq.clear(); vbl.clear();
            }
        }
    }
}

static bool parse_guid(const wchar_t* s, GUID* g) {
    std::wstring x = s; if (!x.empty() && x[0] != L'{') x = L"{" + x + L"}";
    return SUCCEEDED(CLSIDFromString(x.c_str(), g));
}
static std::string state_field(const char* key) {  // string value of "key" in the --state file, "" if unreadable
    FILE* f = nullptr; if (kState.empty() || _wfopen_s(&f, kState.c_str(), L"rb") || !f) return "";
    char buf[8192]; size_t n = fread(buf, 1, sizeof(buf) - 1, f); fclose(f); buf[n] = 0;
    std::string k = std::string("\"") + key + "\"";
    const char* p = strstr(buf, k.c_str()); if (!p || !(p = strchr(p + k.size(), '"'))) return "";
    const char* e = strchr(++p, '"'); return e ? std::string(p, e) : "";
}
static bool vm_from_state(GUID* g) {
    std::string s = state_field("runtime_id"); if (s.size() != 36) return false;
    wchar_t x[40] = {}; for (int i = 0; i < 36; ++i) x[i] = (wchar_t)s[i];
    return parse_guid(x, g);
}

#include "audio_play.h"

int WINAPI wWinMain(HINSTANCE hi, HINSTANCE, PWSTR, int) {
    int argc = 0; wchar_t** argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    std::wstring vmArg, logPath;
    for (int i = 1; i < argc; ++i) {
        const wchar_t* a = argv[i]; const wchar_t* v = i + 1 < argc ? argv[i + 1] : nullptr; bool used = v != nullptr;
        if (!wcscmp(a, L"--no-pad")) { g_noPad = true; used = false; }
        else if (!v) break;
        else if (!wcscmp(a, L"--host-hwnd")) g_parent = (HWND)(ULONG_PTR)_wcstoui64(v, nullptr, 10);
        else if (!wcscmp(a, L"--vm-guid")) vmArg = v;
        else if (!wcscmp(a, L"--ring")) kSection = v;
        else if (!wcscmp(a, L"--mutex")) kMutex = v;
        else if (!wcscmp(a, L"--log")) logPath = v;
        else if (!wcscmp(a, L"--state")) kState = v;
        else if (!wcscmp(a, L"--control")) kControl = v;
        else if (!wcscmp(a, L"--stats")) kFps = v;
        else if (!wcscmp(a, L"--audio")) kAudioSet = v;
        else used = false;
        if (used) ++i;
    }
    HANDLE mx = CreateMutexW(nullptr, TRUE, kMutex.c_str());
    if (GetLastError() == ERROR_ALREADY_EXISTS) {  // exactly one window
        HWND o = FindWindowW(L"GapboxViewer", nullptr);
        if (o && IsWindowVisible(o)) { ShowWindow(o, SW_RESTORE); SetForegroundWindow(o); return 0; }
        // a hidden or closing copy may still hold the mutex; wait it out instead of quitting with nothing on screen
        DWORD w = WaitForSingleObject(mx, 5000); if (w != WAIT_OBJECT_0 && w != WAIT_ABANDONED) return 0;
    }
    if (g_parent && !IsWindow(g_parent)) g_parent = nullptr;  // a stale handle: fall back to an own window
    if (!kFps.empty()) _wremove(kFps.c_str());  // the host shows "waiting for picture" until the file is back
    // per-monitor v2, so the host window and this child agree on pixel sizes and fullscreen is never DWM-stretched
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (logPath.empty()) { wchar_t t[MAX_PATH]; DWORD n = GetTempPathW(MAX_PATH, t); if (n && n < MAX_PATH - 20) logPath = std::wstring(t) + L"gapbox_viewer.log"; }
    if (!logPath.empty()) g_log = _wfsopen(logPath.c_str(), L"w", _SH_DENYNO);  // readable while the viewer runs
    audio_settings();
    bool have_vm = !vmArg.empty() && parse_guid(vmArg.c_str(), &g_vm);
    if (!have_vm) have_vm = vm_from_state(&g_vm);
    LOG("vm id %s, %s", have_vm ? "known" : "missing (input off)", g_parent ? "inside the host window" : "own window");
    WSADATA wd; WSAStartup(MAKEWORD(2, 2), &wd);
    WNDCLASSEXW wc = {}; wc.cbSize = sizeof(wc); wc.lpfnWndProc = wndproc; wc.hInstance = hi;
    wc.lpszClassName = L"GapboxViewer"; wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.hIcon = (HICON)LoadImageW(hi, MAKEINTRESOURCEW(1), IMAGE_ICON, GetSystemMetrics(SM_CXICON),
                                 GetSystemMetrics(SM_CYICON), 0);  // viewer.rc
    wc.hIconSm = (HICON)LoadImageW(hi, MAKEINTRESOURCEW(1), IMAGE_ICON, GetSystemMetrics(SM_CXSMICON),
                                   GetSystemMetrics(SM_CYSMICON), 0);
    RegisterClassExW(&wc);
    g_menu = CreateMenu();
    AppendMenuW(g_menu, MF_STRING, ID_FULL, L"Fullscreen (F11)");
    AppendMenuW(g_menu, MF_STRING, ID_CAD, L"Send Ctrl+Alt+Del");
    AppendMenuW(g_menu, MF_STRING, ID_STOP, L"Stop VM");
    AppendMenuW(g_menu, MF_STRING, ID_MIN, L"Minimize");
    AppendMenuW(g_menu, MF_STRING, ID_CLOSE, L"Close");
    if (g_parent) {
        RECT r; GetClientRect(g_parent, &r);
        g_hwnd = CreateWindowExW(0, wc.lpszClassName, L"Gapbox", WS_CHILD | WS_CLIPSIBLINGS, 0, 0, r.right, r.bottom,
                                 g_parent, nullptr, hi, nullptr);
    }
    if (!g_hwnd) g_hwnd = CreateWindowExW(0, wc.lpszClassName, L"Gapbox", WS_OVERLAPPEDWINDOW, CW_USEDEFAULT, CW_USEDEFAULT, 1280, 760,
                             nullptr, g_menu, hi, nullptr);
    if (!GetParent(g_hwnd)) g_parent = nullptr;
    ChangeWindowMessageFilterEx(g_hwnd, WM_HOSTCMD, MSGFLT_ALLOW, nullptr);  // a non-elevated host may send its commands
    fit_window();
    ShowWindow(g_hwnd, SW_SHOWNORMAL);
    // the low-level hook has its own thread: a busy UI thread would delay every key on the PC
    static HANDLE hkev = CreateEventW(nullptr, TRUE, FALSE, nullptr); static HHOOK hk;
    CloseHandle(CreateThread(nullptr, 0, [](LPVOID p) -> DWORD {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
        hk = SetWindowsHookExW(WH_KEYBOARD_LL, kb_hook, (HINSTANCE)p, 0); SetEvent(hkev);
        MSG m; while (GetMessageW(&m, nullptr, 0, 0) > 0) {}
        return 0; }, hi, 0, nullptr));
    WaitForSingleObject(hkev, 2000);
    if (g_parent) {  // follow the host window's resize at once (a non-elevated host cannot move an elevated child: UIPI)
        DWORD hostpid = 0; GetWindowThreadProcessId(g_parent, &hostpid);
        SetWinEventHook(EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE, nullptr,
                        [](HWINEVENTHOOK, DWORD, HWND h, LONG o, LONG, DWORD, DWORD) { if (o == OBJID_WINDOW && g_parent && h == GetAncestor(g_parent, GA_ROOT)) fit_window(); },
                        hostpid, 0, WINEVENT_OUTOFCONTEXT);
        // a host that dies takes our child window with it without WM_DESTROY, and the watchdog timer goes too
        if (HANDLE host = OpenProcess(SYNCHRONIZE, FALSE, hostpid)) CloseHandle(CreateThread(nullptr, 0, [](LPVOID h) -> DWORD {
            WaitForSingleObject(h, INFINITE); Sleep(1000); LOG("host process gone: closing"); if (g_log) fflush(g_log);
            ClipCursor(nullptr); pad_stop(); ExitProcess(0); }, host, 0, nullptr));
    }
    LOG("win-key hook %s", hk ? "on" : "failed");
    if (!g_noPad) pad_init(g_hwnd);
    SetTimer(g_hwnd, 1, 250, nullptr);  // watchdog + VM-alive check (WM_TIMER)
    if (have_vm) CloseHandle(CreateThread(nullptr, 0, input_conn, nullptr, 0, nullptr));
    if (have_vm) CloseHandle(CreateThread(nullptr, 0, audio_conn, nullptr, 0, nullptr));
    CloseHandle(CreateThread(nullptr, 0, render, nullptr, 0, nullptr));
    MSG m; while (GetMessageW(&m, nullptr, 0, 0) > 0) { TranslateMessage(&m); DispatchMessageW(&m); }
    if (hk) UnhookWindowsHookEx(hk);
    ClipCursor(nullptr);
    pad_stop();
    ExitProcess(0);
}
