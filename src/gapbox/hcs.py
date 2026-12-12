"""Thin ctypes wrapper over the Host Compute Service API (computecore.dll), the same API Windows Sandbox uses."""
from __future__ import annotations

import ctypes
import json
from ctypes import POINTER, byref, c_long, c_uint32, c_void_p, c_wchar_p


class HcsError(RuntimeError):
    pass


def hx(hr: int) -> str:
    return hex(hr & 0xFFFFFFFF)


class Hcs:
    def __init__(self) -> None:
        d = ctypes.WinDLL("computecore.dll")
        d.HcsCreateOperation.restype = c_void_p
        d.HcsCreateOperation.argtypes = [c_void_p, c_void_p]
        d.HcsCloseOperation.restype = None
        d.HcsCloseOperation.argtypes = [c_void_p]
        d.HcsWaitForOperationResult.restype = c_long
        d.HcsWaitForOperationResult.argtypes = [c_void_p, c_uint32, POINTER(c_void_p)]
        d.HcsCreateComputeSystem.restype = c_long
        d.HcsCreateComputeSystem.argtypes = [c_wchar_p, c_wchar_p, c_void_p, c_void_p, POINTER(c_void_p)]
        for name in ("HcsStartComputeSystem", "HcsShutDownComputeSystem", "HcsTerminateComputeSystem",
                     "HcsGetComputeSystemProperties"):
            fn = getattr(d, name)
            fn.restype = c_long
            fn.argtypes = [c_void_p, c_void_p, c_wchar_p]
        d.HcsModifyComputeSystem.restype = c_long
        d.HcsModifyComputeSystem.argtypes = [c_void_p, c_void_p, c_wchar_p, c_void_p]
        d.HcsCloseComputeSystem.restype = None
        d.HcsCloseComputeSystem.argtypes = [c_void_p]
        d.HcsWaitForComputeSystemExit.restype = c_long
        d.HcsWaitForComputeSystemExit.argtypes = [c_void_p, c_uint32, POINTER(c_void_p)]
        self.d = d
        self._k32 = ctypes.WinDLL("kernel32")
        self._k32.LocalFree.argtypes = [c_void_p]
        self._k32.LocalFree.restype = c_void_p

    def call(self, fn, timeout_ms: int) -> tuple[bool, str]:
        """Run one HCS call on a fresh operation and wait for it. fn(op) returns the call's HRESULT."""
        op = self.d.HcsCreateOperation(None, None)
        if not op:
            return False, "HcsCreateOperation failed"
        try:
            hr = fn(op)
            out = c_void_p()
            hw = self.d.HcsWaitForOperationResult(op, timeout_ms, byref(out))
            text = ""
            if out.value:
                text = ctypes.wstring_at(out.value)
                self._k32.LocalFree(out)  # HCS allocates the result document; the caller frees it
            if hr < 0 or hw < 0:
                return False, f"hr={hx(hr)} wait={hx(hw)} {text}".strip()
            return True, text
        finally:
            self.d.HcsCloseOperation(op)


class ComputeSystem:
    def __init__(self, hcs: Hcs, vm_id: str, handle: c_void_p) -> None:
        self.hcs, self.id, self.handle = hcs, vm_id, handle
        self.exit_status = ""   # what Windows said about the VM's end

    @classmethod
    def create(cls, hcs: Hcs, vm_id: str, document: dict) -> "ComputeSystem":
        handle = c_void_p()
        doc = json.dumps(document)
        ok, msg = hcs.call(lambda op: hcs.d.HcsCreateComputeSystem(vm_id, doc, op, None, byref(handle)), 30000)
        if not ok:
            if handle.value:
                hcs.d.HcsCloseComputeSystem(handle)
            raise HcsError(f"HcsCreateComputeSystem failed: {msg}")
        return cls(hcs, vm_id, handle)

    def start(self) -> None:
        ok, msg = self.hcs.call(lambda op: self.hcs.d.HcsStartComputeSystem(self.handle, op, None), 30000)
        if not ok:
            raise HcsError(f"HcsStartComputeSystem failed: {msg}")

    def modify(self, request: dict) -> tuple[bool, str]:
        doc = json.dumps(request)
        return self.hcs.call(lambda op: self.hcs.d.HcsModifyComputeSystem(self.handle, op, doc, None), 15000)

    def exited(self) -> bool:
        """True once the VM has ended. The properties alone keep saying "running" after the guest powered off."""
        out = c_void_p()
        hr = self.hcs.d.HcsWaitForComputeSystemExit(self.handle, 0, byref(out))
        if out.value:
            self.exit_status = ctypes.wstring_at(out.value)
            self.hcs._k32.LocalFree(out)
        return hr >= 0

    def properties(self) -> dict | None:
        """Current properties (State, RuntimeId, ...); None once the system is gone."""
        if self.exited():
            return None
        ok, text = self.hcs.call(lambda op: self.hcs.d.HcsGetComputeSystemProperties(self.handle, op, None), 5000)
        if not ok:
            return None
        try:
            return json.loads(text) if text else {}
        except ValueError:
            return {}

    def shutdown(self) -> tuple[bool, str]:
        return self.hcs.call(lambda op: self.hcs.d.HcsShutDownComputeSystem(self.handle, op, None), 15000)

    def terminate(self) -> tuple[bool, str]:
        return self.hcs.call(lambda op: self.hcs.d.HcsTerminateComputeSystem(self.handle, op, None), 15000)

    def close(self) -> None:
        if self.handle.value:
            self.hcs.d.HcsCloseComputeSystem(self.handle)
            self.handle = c_void_p()
