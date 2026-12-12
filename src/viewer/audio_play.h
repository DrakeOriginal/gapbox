// Guest sound, included by viewer.cpp after LOG, g_vm and SockaddrHv: plays the PCM from gapbox_audio.exe (hva_proto.h)
// through shared-mode WASAPI. Clock drift is fixed by dropping or repeating one frame in 200.
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <avrt.h>
#include <ksmedia.h>
#include <cmath>
#include <vector>
#include "hva_proto.h"

static bool recv_all(SOCKET s, void *p, int n) {
    for (char *c = (char *)p; n > 0;) { int r = recv(s, c, n, 0); if (r <= 0) return false; c += r; n -= r; }
    return true;
}

// Volume and mute from the --audio file, read at start and on WM_HOSTCMD 3. The gain is applied after the peak is
// measured, so the logged peak is the guest's own level.
static std::atomic<float> g_gain{1.0f};
static void audio_settings() {
    int vol = 100, mute = 0; FILE* f = nullptr;
    if (!kAudioSet.empty() && !_wfopen_s(&f, kAudioSet.c_str(), L"rb") && f) {
        char k[16]; int v;
        while (fscanf_s(f, "%15s %d", k, (unsigned)sizeof(k), &v) == 2) { if (!strcmp(k, "volume")) vol = v < 0 ? 0 : v > 100 ? 100 : v; else if (!strcmp(k, "mute")) mute = v != 0; }
        fclose(f);
    }
    g_gain = mute ? 0.0f : vol / 100.0f;
    LOG("audio: volume %d%% mute %d", vol, mute);
}
static void audio_play(SOCKET s) {
    HvAudioHdr h;
    if (!recv_all(s, &h, sizeof h)) { static int n; if (++n == 1 || n % 30 == 0) LOG("audio: guest closed before header (no guest sound device yet) x%d", n); return; }
    if (h.magic != HVA_MAGIC || !h.rate || h.rate > 384000 || !h.channels || h.channels > 16) { LOG("audio: bad header"); return; }
    const uint32_t ch = h.channels, rate = h.rate; const size_t fb = 4u * ch;
    WAVEFORMATEXTENSIBLE wf = {};
    wf.Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE; wf.Format.nChannels = (WORD)ch; wf.Format.nSamplesPerSec = rate;
    wf.Format.wBitsPerSample = 32; wf.Format.nBlockAlign = (WORD)fb; wf.Format.nAvgBytesPerSec = rate * (DWORD)fb;
    wf.Format.cbSize = 22; wf.Samples.wValidBitsPerSample = 32; wf.SubFormat = KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
    wf.dwChannelMask = h.mask ? h.mask : ch == 2 ? (SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT) : ch == 1 ? SPEAKER_FRONT_CENTER : 0;
    ComPtr<IMMDeviceEnumerator> en; ComPtr<IMMDevice> dev; ComPtr<IAudioClient> ac; ComPtr<IAudioRenderClient> rc;
    HANDLE ev = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    UINT32 dbuf = 0;
    HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&en));
    if (SUCCEEDED(hr)) hr = en->GetDefaultAudioEndpoint(eRender, eConsole, &dev);
    if (SUCCEEDED(hr)) hr = dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void **)ac.GetAddressOf());
    if (SUCCEEDED(hr)) hr = ac->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM |
                                           AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY, 100000, 0, &wf.Format, nullptr);
    if (SUCCEEDED(hr)) hr = ac->SetEventHandle(ev);
    if (SUCCEEDED(hr)) hr = ac->GetService(IID_PPV_ARGS(&rc));
    if (SUCCEEDED(hr)) hr = ac->GetBufferSize(&dbuf);
    if (FAILED(hr)) { LOG("audio: host device open failed hr=0x%08lx", hr); CloseHandle(ev); return; }
    WSAEVENT se = WSACreateEvent(); WSAEventSelect(s, se, FD_READ | FD_CLOSE);  // this makes the socket non-blocking
    DWORD task = 0; HANDLE mm = AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
    // buffered sound: 35 ms, +5 ms per underrun up to 60 ms, -5 ms after a minute without one
    double target = rate * 0.035; const double band = rate * 0.008;
    const size_t cap = rate;  // 1 s ring
    std::vector<float> ring(cap * ch); std::vector<char> pend; static char buf[65536];
    size_t rd = 0, fill = 0; double avg = target; unsigned dc = 0;
    bool started = false, playing = false, heard = false;
    unsigned under = 0, dropped = 0, repeated = 0, silence = 0, overflow = 0, latN = 0, startSkip = 0; float peak = 0; double latSum = 0;
    ULONGLONG t0 = GetTickCount64(), lastRx = t0, steady = t0, rxN = 0;
    LOG("audio: guest stream %u Hz %u ch, host buffer %u frames, jitter target %.0f ms", rate, ch, dbuf, target * 1000.0 / rate);
    auto report = [&](const char *tag) {
        double min = (GetTickCount64() - t0) / 60000.0;
        LOG("audio: %s underruns=%u (%.1f/min) latency_ms=%.1f peak=%.3f dropped=%u repeated=%u silence=%u overflow=%u target_ms=%.0f start_skip=%u",
            tag, under, min > 0 ? under / min : 0.0, latN ? latSum / latN : 0.0, peak, dropped, repeated, silence, overflow, target * 1000.0 / rate, startSkip);
        if (!under && target > rate * 0.035) target -= rate * 0.005;
        under = dropped = repeated = silence = overflow = latN = startSkip = 0; peak = 0; latSum = 0; t0 = GetTickCount64();
    };
    HANDLE evs[2] = { se, ev };
    for (;;) {
        WaitForMultipleObjects(2, evs, FALSE, 200);
        WSANETWORKEVENTS ne; WSAEnumNetworkEvents(s, se, &ne);
        bool closed = false;
        for (;;) {
            int r = recv(s, buf, sizeof buf, 0);
            if (r > 0) { pend.insert(pend.end(), buf, buf + r); continue; }
            closed = r == 0 || WSAGetLastError() != WSAEWOULDBLOCK;
            break;
        }
        size_t nf = pend.size() / fb;
        {   // bulk copy in at most 2 slices; full ring drops the oldest
            const char *src = pend.data(); size_t k = nf;
            if (k > cap) { src += (k - cap) * fb; overflow += (unsigned)(k - cap); k = cap; }
            if (fill + k > cap) { size_t o = fill + k - cap; rd = (rd + o) % cap; fill -= o; overflow += (unsigned)o; }
            for (size_t left = k, wr = (rd + fill) % cap; left;) {
                size_t m = (std::min)(left, cap - wr); memcpy(&ring[wr * ch], src, m * fb);
                if (!heard) for (size_t j = 0; j < m * ch && !heard; ++j) heard = fabsf(((const float *)src)[j]) > 1e-4f;
                src += m * fb; left -= m; fill += m; wr = 0;
            }
        }
        pend.erase(pend.begin(), pend.begin() + nf * fb);
        if (closed) break;
        if (nf) {  // steady = since when data arrives in real time: no gap over 50 ms, no backlog sent faster
            ULONGLONG now = GetTickCount64(); rxN += nf;
            if (!started && (now - lastRx > 50 || rxN > (now - steady + 60) * rate / 1000)) { steady = now; rxN = 0; }
            lastRx = now;
        }
        if (!started) {
            // the guest sends a burst on connect and stalls while a game loads, which would run the device dry:
            // start at the first real sound after 1 s of steady stream, and skip the backlog once
            if (!heard || fill < target || GetTickCount64() - steady < 1000) continue;
            size_t skip = fill - (size_t)target; rd = (rd + skip) % cap; fill -= skip; startSkip += (unsigned)skip;
            if (FAILED(hr = ac->Start())) break; started = playing = true;
            LOG("audio: start after %llu ms, skipped %u frames", GetTickCount64() - t0, (unsigned)skip);
        }
        UINT32 padf; if (FAILED(hr = ac->GetCurrentPadding(&padf))) break;
        double tot = (double)fill + padf;  // what is queued in total: our ring + the device
        if (tot > (std::max)(target * 4, rate * 0.2) && fill) { size_t cut = (std::min)(fill, (size_t)(tot - target * 2)); rd = (rd + cut) % cap; fill -= cut; dropped += (unsigned)cut; tot -= cut; avg = target; }
        if (!playing) { if (tot < target) continue; playing = true; }  // re-primed after an underrun
        if (!fill) { if (!padf) { ++under; playing = false; LOG("audio: underrun at %llu ms, last data %llu ms ago", GetTickCount64() - t0, GetTickCount64() - lastRx); if (target < rate * 0.06) target += rate * 0.005; } continue; }
        UINT32 want = (std::min)((UINT32)(dbuf - padf), (UINT32)fill); if (!want) continue;
        BYTE *d; if (FAILED(hr = rc->GetBuffer(want, &d))) break;
        float *o = (float *)d;
        avg += (tot - avg) * 0.02;
        int step = avg > target + band ? 1 : avg < target - band ? -1 : 0;
        for (UINT32 i = 0; i < want; ++i) {
            float *f = o + (size_t)i * ch;
            if (!fill) { memset(f, 0, fb); ++silence; continue; }  // only after a drift drop on the last frame
            memcpy(f, &ring[rd * ch], fb);
            for (uint32_t c = 0; c < ch; ++c) peak = (std::max)(peak, fabsf(f[c]));
            if (float g = g_gain; g != 1.0f) for (uint32_t c = 0; c < ch; ++c) f[c] *= g;
            if (step < 0 && ++dc % 200 == 0) { ++repeated; continue; }  // play this frame twice
            rd = (rd + 1) % cap; --fill;
            if (step > 0 && ++dc % 200 == 0 && fill) { rd = (rd + 1) % cap; --fill; ++dropped; }
        }
        rc->ReleaseBuffer(want, 0);
        latSum += (fill + padf + want) * 1000.0 / rate; ++latN;
        if (GetTickCount64() - t0 >= 60000) report("60s");
    }
    report("end");
    LOG("audio: stream stopped hr=0x%08lx", hr);
    if (started) ac->Stop();
    if (mm) AvRevertMmThreadCharacteristics(mm);
    WSAEventSelect(s, se, 0); WSACloseEvent(se); CloseHandle(ev);
}

static DWORD WINAPI audio_conn(LPVOID) {  // keeps one connection to gapbox_audio.exe in the guest
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    for (;;) {
        SOCKET s = socket(GBP_AF_HYPERV, SOCK_STREAM, GBP_HV_PROTOCOL_RAW);
        GUID vm = g_vm, t; if (vm_from_state(&t)) vm = t;  // new VM id after RESTART
        SockaddrHv a = {34, 0, vm, {HVA_PORT, 0xfacb, 0x11e6, {0xbd, 0x58, 0x64, 0x00, 0x6a, 0x79, 0x86, 0xd3}}};
        if (s != INVALID_SOCKET && !connect(s, (sockaddr *)&a, sizeof a)) audio_play(s);
        if (s != INVALID_SOCKET) closesocket(s);
        Sleep(200);
    }
}
