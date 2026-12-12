// gapbox_audio.exe: loopback-captures the guest's default render endpoint (the virtual speaker) and streams
// float32 PCM over AF_HYPERV (hva_proto.h) to gapbox_viewer.exe.
#include <winsock2.h>
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <ksmedia.h>
#include <functiondiscoverykeys_devpkey.h>
#include <wrl/client.h>
#include <cstdarg>
#include <cstdio>
#include <vector>
#include "hva_proto.h"
using Microsoft::WRL::ComPtr;

struct SockAddrHv { ADDRESS_FAMILY Family; USHORT Reserved; GUID VmId; GUID ServiceId; };
static FILE *g_log;
static void say(const char *f, ...) {
    if (!g_log) return;
    SYSTEMTIME t; GetLocalTime(&t);
    fprintf(g_log, "%02d:%02d:%02d ", t.wHour, t.wMinute, t.wSecond);
    va_list a; va_start(a, f); vfprintf(g_log, f, a); va_end(a);
    fputc('\n', g_log); fflush(g_log);
}

static bool send_all(SOCKET s, const void *p, int n) {
    for (const char *c = (const char *)p; n > 0;) { int r = send(s, c, n, 0); if (r <= 0) return false; c += r; n -= r; }
    return true;
}

static UINT active_endpoints(IMMDeviceEnumerator *en) {
    ComPtr<IMMDeviceCollection> col; UINT n = 0;
    if (SUCCEEDED(en->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &col))) col->GetCount(&n);
    return n;
}

static void dump_endpoints(IMMDeviceEnumerator *en) {  // state: 1 active, 2 disabled, 4 not present, 8 unplugged
    ComPtr<IMMDeviceCollection> col; UINT n = 0;
    if (FAILED(en->EnumAudioEndpoints(eRender, DEVICE_STATEMASK_ALL, &col))) return;
    col->GetCount(&n);
    for (UINT i = 0; i < n; ++i) {
        ComPtr<IMMDevice> d; ComPtr<IPropertyStore> ps; PROPVARIANT v; PropVariantInit(&v); DWORD st = 0;
        if (FAILED(col->Item(i, &d))) continue;
        d->GetState(&st);
        if (SUCCEEDED(d->OpenPropertyStore(STGM_READ, &ps))) ps->GetValue(PKEY_Device_FriendlyName, &v);
        say("endpoint %u state=%lu name=%ls", i, st, v.vt == VT_LPWSTR ? v.pwszVal : L"?");
        PropVariantClear(&v);
    }
}

// Streams to one client until the socket or the device fails; false = no endpoint yet.
static bool stream(SOCKET cs) {
    static HRESULT last_no_dev = S_OK;
    ComPtr<IMMDeviceEnumerator> en; ComPtr<IMMDevice> dev; ComPtr<IAudioClient> cap, ren;
    ComPtr<IAudioCaptureClient> cc; ComPtr<IAudioRenderClient> rc;
    HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&en));
    if (SUCCEEDED(hr)) hr = en->GetDefaultAudioEndpoint(eRender, eConsole, &dev);
    if (FAILED(hr)) {
        if (hr != last_no_dev) say("no render endpoint hr=0x%08lx active=%u", hr, en ? active_endpoints(en.Get()) : 0);
        last_no_dev = hr; return false;
    }
    last_no_dev = S_OK;
    WAVEFORMATEX *mf = nullptr;
    hr = dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void **)cap.GetAddressOf());
    if (SUCCEEDED(hr)) hr = dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void **)ren.GetAddressOf());
    if (SUCCEEDED(hr)) hr = cap->GetMixFormat(&mf);
    if (FAILED(hr)) { say("endpoint open hr=0x%08lx", hr); CoTaskMemFree(mf); return true; }
    const WAVEFORMATEXTENSIBLE *x = mf->wFormatTag == WAVE_FORMAT_EXTENSIBLE ? (const WAVEFORMATEXTENSIBLE *)mf : nullptr;
    bool isf = mf->wBitsPerSample == 32 && (mf->wFormatTag == WAVE_FORMAT_IEEE_FLOAT || (x && x->SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT));
    bool is16 = mf->wBitsPerSample == 16 && (mf->wFormatTag == WAVE_FORMAT_PCM || (x && x->SubFormat == KSDATAFORMAT_SUBTYPE_PCM));
    if (!isf && !is16) { say("mix format unsupported tag=%u bits=%u", mf->wFormatTag, mf->wBitsPerSample); CoTaskMemFree(mf); return true; }
    hr = cap->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, 200000, 0, mf, nullptr);
    if (SUCCEEDED(hr)) hr = ren->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 1000000, 0, mf, nullptr);
    if (SUCCEEDED(hr)) hr = cap->GetService(IID_PPV_ARGS(&cc));
    if (SUCCEEDED(hr)) hr = ren->GetService(IID_PPV_ARGS(&rc));
    UINT32 rbuf = 0; BYTE *d;
    if (SUCCEEDED(hr)) hr = ren->GetBufferSize(&rbuf);
    // a silent render stream keeps loopback packets coming while the game is quiet
    if (SUCCEEDED(hr) && SUCCEEDED(rc->GetBuffer(rbuf, &d))) rc->ReleaseBuffer(rbuf, AUDCLNT_BUFFERFLAGS_SILENT);
    if (SUCCEEDED(hr)) hr = ren->Start();
    if (SUCCEEDED(hr)) hr = cap->Start();
    const UINT32 ch = mf->nChannels;
    HvAudioHdr h = { HVA_MAGIC, mf->nSamplesPerSec, ch, x ? x->dwChannelMask : 0 };
    say("streaming %u Hz %u ch %s mask=0x%x hr=0x%08lx", h.rate, ch, isf ? "f32" : "s16", h.mask, hr);
    CoTaskMemFree(mf);
    if (FAILED(hr) || !send_all(cs, &h, sizeof h)) return true;
    std::vector<float> out;
    unsigned long long frames = 0, disc = 0; ULONGLONG t0 = GetTickCount64();
    for (;;) {
        Sleep(5);
        UINT32 pad, n;
        if (FAILED(hr = ren->GetCurrentPadding(&pad))) break;
        if (pad < rbuf / 2 && SUCCEEDED(rc->GetBuffer(rbuf - pad, &d))) rc->ReleaseBuffer(rbuf - pad, AUDCLNT_BUFFERFLAGS_SILENT);
        while (SUCCEEDED(hr = cc->GetNextPacketSize(&n)) && n) {
            BYTE *b; UINT32 fr; DWORD fl;
            if (FAILED(hr = cc->GetBuffer(&b, &fr, &fl, nullptr, nullptr))) break;
            out.resize((size_t)fr * ch);
            if (fl & AUDCLNT_BUFFERFLAGS_SILENT) memset(out.data(), 0, out.size() * 4);
            else if (isf) memcpy(out.data(), b, out.size() * 4);
            else for (size_t i = 0; i < out.size(); ++i) out[i] = ((const short *)b)[i] / 32768.0f;
            if ((fl & AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) && frames) ++disc;
            cc->ReleaseBuffer(fr);
            frames += fr;
            if (!send_all(cs, out.data(), (int)(out.size() * 4))) { hr = S_FALSE; break; }
        }
        if (hr != S_OK) break;
        if (GetTickCount64() - t0 >= 60000) { say("60s frames=%llu discontinuities=%llu", frames, disc); frames = disc = 0; t0 = GetTickCount64(); }
    }
    say("stream end hr=0x%08lx", hr);
    cap->Stop(); ren->Stop();
    return true;
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    wchar_t p[MAX_PATH]; GetModuleFileNameW(nullptr, p, MAX_PATH);
    wcscpy_s(wcsrchr(p, L'\\') + 1, MAX_PATH - (wcsrchr(p, L'\\') + 1 - p), L"gapbox_audio.log");
    g_log = _wfsopen(p, L"w", _SH_DENYWR);
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    timeBeginPeriod(1);
    SetPriorityClass(GetCurrentProcess(), ABOVE_NORMAL_PRIORITY_CLASS);
    { ComPtr<IMMDeviceEnumerator> en;
      if (SUCCEEDED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&en)))) { say("start: active render endpoints=%u", active_endpoints(en.Get())); dump_endpoints(en.Get()); } }
    WSADATA w; WSAStartup(MAKEWORD(2, 2), &w);
    for (;;) {
        SOCKET ls = socket(34, SOCK_STREAM, 1);
        SockAddrHv a = {}; a.Family = 34;
        a.ServiceId = { HVA_PORT, 0xfacb, 0x11e6, { 0xbd, 0x58, 0x64, 0x00, 0x6a, 0x79, 0x86, 0xd3 } };
        if (ls == INVALID_SOCKET || bind(ls, (sockaddr *)&a, sizeof(a)) || listen(ls, 1)) {
            say("listen err=%d", WSAGetLastError());
            if (ls != INVALID_SOCKET) closesocket(ls);
            Sleep(5000); continue;
        }
        for (;;) {
            SOCKET cs = accept(ls, nullptr, nullptr);
            if (cs == INVALID_SOCKET) break;
            if (!stream(cs)) Sleep(200);  // the audio driver may still be installing; the host reconnects
            closesocket(cs);
        }
        closesocket(ls);
    }
}
