// Frame copy split over the caller and 3 workers parked on events: one thread is too slow for a 1440p BGRA frame.
// Copies under 1 MB stay on the caller.
#pragma once
#include <windows.h>
#include <cstdint>
#include <cstring>
#include <emmintrin.h>
// Non-temporal stores, so a frame copy does not evict the game's data from the L3 cache.
static inline void nt_copy(uint8_t *d, const uint8_t *s, size_t n) {
    size_t h = (16 - ((uintptr_t)d & 15)) & 15; if (h > n) h = n; memcpy(d, s, h); d += h; s += h; n -= h;
    for (; n >= 64; n -= 64, d += 64, s += 64) {
        __m128i a = _mm_loadu_si128((const __m128i *)s), b = _mm_loadu_si128((const __m128i *)(s + 16)), c = _mm_loadu_si128((const __m128i *)(s + 32)), e = _mm_loadu_si128((const __m128i *)(s + 48));
        _mm_stream_si128((__m128i *)d, a); _mm_stream_si128((__m128i *)(d + 16), b); _mm_stream_si128((__m128i *)(d + 32), c); _mm_stream_si128((__m128i *)(d + 48), e);
    }
    memcpy(d, s, n);
}
struct PCopy {
    static const int kW = 3;
    HANDLE go[kW] = {}, done[kW] = {};
    uint8_t *dst = nullptr; const uint8_t *src = nullptr; size_t dp = 0, sp = 0, rowb = 0; uint32_t rows = 0;
    void band(int i, int n) {
        uint32_t a = (uint32_t)((uint64_t)rows * i / n), b = (uint32_t)((uint64_t)rows * (i + 1) / n);
        if (dp == sp && dp == rowb) nt_copy(dst + (size_t)a * dp, src + (size_t)a * sp, (size_t)(b - a) * dp);
        else for (uint32_t y = a; y < b; ++y) nt_copy(dst + (size_t)y * dp, src + (size_t)y * sp, rowb);
        _mm_sfence();
    }
    struct Arg { PCopy *p; int i; };
    static DWORD WINAPI worker(LPVOID v) {
        Arg a = *(Arg *)v; delete (Arg *)v;
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_NORMAL);
        for (;;) { WaitForSingleObject(a.p->go[a.i], INFINITE); a.p->band(a.i + 1, kW + 1); SetEvent(a.p->done[a.i]); }
    }
    void start() {
        for (int i = 0; i < kW; ++i) {
            go[i] = CreateEventW(nullptr, FALSE, FALSE, nullptr); done[i] = CreateEventW(nullptr, FALSE, FALSE, nullptr);
            HANDLE t = go[i] && done[i] ? CreateThread(nullptr, 0, worker, new Arg{this, i}, 0, nullptr) : nullptr;
            if (!t) { go[0] = nullptr; return; }  // no workers: every copy stays on the caller
            CloseHandle(t);
        }
    }
    void copy(uint8_t *d, size_t dpitch, const uint8_t *s, size_t spitch, size_t rowbytes, uint32_t nrows) {
        dst = d; src = s; dp = dpitch; sp = spitch; rowb = rowbytes; rows = nrows;
        if (!go[0] || rowbytes * nrows < (1u << 20)) { band(0, 1); return; }
        for (int i = 0; i < kW; ++i) SetEvent(go[i]);
        band(0, kW + 1);
        WaitForMultipleObjects(kW, done, TRUE, INFINITE);
    }
};
