/* gbshm.sys: maps the shared-memory region (GB_HOST_MAGIC at offset 0) into one process (gapbox_capture.exe) on
   IOCTL_GB_MAP. Kernel types and imports are declared by hand so the build needs no WDK (x64 only). */
#include "ring.h"
typedef long NTSTATUS;
typedef long long i64;
typedef unsigned char u8;
typedef struct { i64 Base; i64 Bytes; } PHYS_RANGE;
typedef struct { unsigned short Length, MaximumLength; const wchar_t *Buffer; } USTR;

__declspec(dllimport) void *MmMapIoSpace(i64 pa, uint64_t bytes, int cacheType);
__declspec(dllimport) void MmUnmapIoSpace(void *va, uint64_t bytes);
__declspec(dllimport) PHYS_RANGE *MmGetPhysicalMemoryRanges(void);
__declspec(dllimport) void ExFreePoolWithTag(void *p, uint32_t tag);
__declspec(dllimport) void *IoAllocateMdl(void *va, uint32_t len, u8 secondary, u8 charge, void *irp);
__declspec(dllimport) void IoFreeMdl(void *mdl);
__declspec(dllimport) void MmBuildMdlForNonPagedPool(void *mdl);
__declspec(dllimport) void *MmMapLockedPagesSpecifyCache(void *mdl, char mode, int cache, void *addr, uint32_t bug, uint32_t prio);
__declspec(dllimport) void MmUnmapLockedPages(void *va, void *mdl);
__declspec(dllimport) NTSTATUS IoCreateDevice(void *drv, uint32_t ext, USTR *name, uint32_t type, uint32_t ch, u8 excl, void **dev);
__declspec(dllimport) void IoDeleteDevice(void *dev);
__declspec(dllimport) NTSTATUS IoCreateSymbolicLink(USTR *link, USTR *name);
__declspec(dllimport) NTSTATUS IoDeleteSymbolicLink(USTR *link);
__declspec(dllimport) void __fastcall IofCompleteRequest(void *irp, char boost);
__declspec(dllimport) void *IoGetCurrentProcess(void);
void _mm_mfence(void);
#pragma intrinsic(_mm_mfence)

#define MmCached 1
#define UserMode 1
#define MAP_PRIO (16u | 0x40000000u) /* NormalPagePriority | MdlMappingNoExecute */
#define DEV_NAME L"\\Device\\GbShm"
#define DOS_NAME L"\\DosDevices\\GbShm"
#define U(s) { sizeof(s) - 2, sizeof(s), s }
/* x64 IRP / IO_STACK_LOCATION / DRIVER_OBJECT offsets */
#define IRP_SYSBUF(i) (*(void **)((u8 *)(i) + 0x18))
#define IRP_STATUS(i) (*(NTSTATUS *)((u8 *)(i) + 0x30))
#define IRP_INFO(i)   (*(uint64_t *)((u8 *)(i) + 0x38))
#define IRP_SL(i)     (*(u8 **)((u8 *)(i) + 0xB8))
#define DRV_UNLOAD(d) (*(void **)((u8 *)(d) + 0x68))
#define DRV_MJ(d, n)  (((void **)((u8 *)(d) + 0x70))[n])

static void *g_dev, *g_kva, *g_mdl, *g_uva, *g_proc;
static i64 g_gpa;
static uint64_t g_bytes;

static int in_ram(PHYS_RANGE *r, i64 pa) {
    for (; r && r->Bytes; ++r)
        if (pa >= r->Base && pa < r->Base + r->Bytes) return 1;
    return 0;
}

static uint64_t probe_one(i64 pa, PHYS_RANGE *ram) {
    volatile uint64_t *h; uint64_t n = 0;
    if (pa <= 0 || in_ram(ram, pa)) return 0;
    h = (volatile uint64_t *)MmMapIoSpace(pa, 4096, MmCached);
    if (!h) return 0;
    if (h[0] == GB_HOST_MAGIC) n = h[1];
    MmUnmapIoSpace((void *)h, 4096);
    return (n >= (1u << 20) && n <= (1ull << 30) && !(n & 4095)) ? n : 0;
}

/* Map the region into kernel space. It sits past guest RAM, usually at 0x108000000, so that address is tried first. */
static NTSTATUS find_region(void) {
    PHYS_RANGE *ram = MmGetPhysicalMemoryRanges(), *r;
    i64 end = 0, a = 0x108000000ll, b;
    uint64_t n;
    if (g_mdl) return 0;
    for (r = ram; r && r->Bytes; ++r)
        if (r->Base + r->Bytes > end) end = r->Base + r->Bytes;
    n = probe_one(a, ram);
    for (b = (end + 0x1FFFFF) & ~0x1FFFFFll; !n && b < end + 0x80000000ll; b += 0x200000)
        if ((n = probe_one(b, ram)) != 0) a = b;
    for (b = 0x100000000ll; !n && b < end; b += 0x200000)
        if ((n = probe_one(b, ram)) != 0) a = b;
    if (ram) ExFreePoolWithTag(ram, 0);
    if (!n) return 0xC0000225; /* STATUS_NOT_FOUND */
    g_kva = MmMapIoSpace(a, n, MmCached);
    if (!g_kva) return 0xC000009A;
    g_mdl = IoAllocateMdl(g_kva, (uint32_t)n, 0, 0, 0);
    if (!g_mdl) { MmUnmapIoSpace(g_kva, n); g_kva = 0; return 0xC000009A; }
    MmBuildMdlForNonPagedPool(g_mdl);
    g_gpa = a; g_bytes = n;
    return 0;
}

static void unmap_user(void) {
    if (g_uva && IoGetCurrentProcess() == g_proc) { MmUnmapLockedPages(g_uva, g_mdl); g_uva = 0; g_proc = 0; }
}

static NTSTATUS complete(void *irp, NTSTATUS st, uint64_t info) {
    IRP_STATUS(irp) = st; IRP_INFO(irp) = info;
    IofCompleteRequest(irp, 0);
    return st;
}

static NTSTATUS on_ok(void *dev, void *irp) { (void)dev; return complete(irp, 0, 0); }

static NTSTATUS on_cleanup(void *dev, void *irp) { (void)dev; unmap_user(); return complete(irp, 0, 0); }

static NTSTATUS on_ioctl(void *dev, void *irp) {
    u8 *sl = IRP_SL(irp);
    GbMapOut *out = (GbMapOut *)IRP_SYSBUF(irp);
    NTSTATUS st;
    void *va = 0;
    (void)dev;
    if (*(uint32_t *)(sl + 0x18) != IOCTL_GB_MAP || *(uint32_t *)(sl + 0x8) < sizeof(GbMapOut))
        return complete(irp, 0xC0000010, 0); /* STATUS_INVALID_DEVICE_REQUEST */
    if (g_uva) return complete(irp, 0x80000011, 0); /* STATUS_DEVICE_BUSY: one client */
    st = find_region();
    if (st) return complete(irp, st, 0);
    __try {
        va = MmMapLockedPagesSpecifyCache(g_mdl, UserMode, MmCached, 0, 0, MAP_PRIO);
    } __except (1) {
        va = 0;
    }
    if (!va) return complete(irp, 0xC000009A, 0);
    g_uva = va; g_proc = IoGetCurrentProcess();
    out->user_va = (uint64_t)va; out->region_bytes = g_bytes; out->gpa = (uint64_t)g_gpa;
    return complete(irp, 0, sizeof(GbMapOut));
}

static void unload(void *drv) {
    USTR dos = U(DOS_NAME);
    (void)drv;
    IoDeleteSymbolicLink(&dos);
    if (g_dev) IoDeleteDevice(g_dev);
    if (g_mdl) IoFreeMdl(g_mdl);
    if (g_kva) MmUnmapIoSpace(g_kva, g_bytes);
}

NTSTATUS DriverEntry(void *drv, void *reg) {
    USTR name = U(DEV_NAME), dos = U(DOS_NAME);
    NTSTATUS st;
    (void)reg;
    st = IoCreateDevice(drv, 0, &name, 0x22 /* FILE_DEVICE_UNKNOWN */, 0x100 /* FILE_DEVICE_SECURE_OPEN */, 0, &g_dev);
    if (st < 0) return st;
    st = IoCreateSymbolicLink(&dos, &name);
    if (st < 0) { IoDeleteDevice(g_dev); g_dev = 0; return st; }
    DRV_MJ(drv, 0x00) = (void *)on_ok;      /* IRP_MJ_CREATE */
    DRV_MJ(drv, 0x02) = (void *)on_ok;      /* IRP_MJ_CLOSE */
    DRV_MJ(drv, 0x0E) = (void *)on_ioctl;   /* IRP_MJ_DEVICE_CONTROL */
    DRV_MJ(drv, 0x12) = (void *)on_cleanup; /* IRP_MJ_CLEANUP */
    DRV_UNLOAD(drv) = (void *)unload;
    find_region(); /* may fail when the host has not written the magic yet: the IOCTL retries */
    return 0;
}
