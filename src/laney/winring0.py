"""Thin ctypes wrapper around WinRing0x64.dll.

WinRing0 (originally OpenLibSys) is a kernel-mode driver that exposes
PCI config space, MSRs, and I/O ports to user mode. We use ONLY the
read-side PCI config functions; the write-side functions are deliberately
not bound here.

Signed builds of WinRing0x64.sys + .dll are available from several open
source projects (HWiNFO author's signed copy, OpenHardwareMonitor's vendored
copy). Drop both files into ../drivers/ next to this package — see
drivers/README.md for source links and SHA256 verification steps.

If the DLL/driver is missing, every call raises WinRing0Unavailable so
the rest of the app can degrade to a "driver not installed" UI state.
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import c_ulong, c_byte, c_void_p, c_uint32
from pathlib import Path
from typing import Optional


class WinRing0Unavailable(RuntimeError):
    pass


_DLL: Optional[ctypes.CDLL] = None


def _candidate_dll_paths() -> list[Path]:
    """Where we look for WinRing0x64.dll, in priority order."""
    here = Path(__file__).resolve().parent
    return [
        here.parent.parent / "drivers" / "WinRing0x64.dll",
        here.parent.parent.parent / "drivers" / "WinRing0x64.dll",
        Path(os.environ.get("WINRING0_DIR", "")) / "WinRing0x64.dll" if os.environ.get("WINRING0_DIR") else Path(),
    ]


def _load() -> ctypes.CDLL:
    global _DLL
    if _DLL is not None:
        return _DLL
    if sys.platform != "win32":
        raise WinRing0Unavailable("WinRing0 only runs on Windows")

    for p in _candidate_dll_paths():
        if p and p.is_file():
            try:
                dll = ctypes.WinDLL(str(p))
            except OSError as e:
                raise WinRing0Unavailable(f"Failed to load {p}: {e}") from e
            _bind(dll)
            if not bool(dll.InitializeOls()):
                raise WinRing0Unavailable(
                    f"InitializeOls() returned false from {p}. "
                    "The driver is probably not installed or not signed."
                )
            _DLL = dll
            return dll
    raise WinRing0Unavailable(
        "WinRing0x64.dll not found in any of: "
        + ", ".join(str(p) for p in _candidate_dll_paths() if p)
    )


def _bind(dll: ctypes.CDLL) -> None:
    # BOOL InitializeOls(void)
    dll.InitializeOls.restype = c_byte
    dll.InitializeOls.argtypes = []

    # void DeinitializeOls(void)
    dll.DeinitializeOls.restype = None
    dll.DeinitializeOls.argtypes = []

    # DWORD ReadPciConfigDword(DWORD pciAddress, DWORD regAddress)
    dll.ReadPciConfigDword.restype = c_uint32
    dll.ReadPciConfigDword.argtypes = [c_uint32, c_uint32]

    # BOOL ReadPciConfigDwordEx(DWORD pciAddress, DWORD regAddress, PDWORD value)
    dll.ReadPciConfigDwordEx.restype = c_byte
    dll.ReadPciConfigDwordEx.argtypes = [c_uint32, c_uint32, ctypes.POINTER(c_uint32)]

    # void GetDriverVersion(BYTE*, BYTE*, BYTE*, BYTE*)
    dll.GetDriverVersion.restype = c_byte
    dll.GetDriverVersion.argtypes = [ctypes.POINTER(c_byte)] * 4


def pci_bdf_to_address(bus: int, device: int, function: int) -> int:
    """WinRing0 packs (bus, device, function) into a single DWORD."""
    return ((bus & 0xFF) << 8) | ((device & 0x1F) << 3) | (function & 0x07)


def read_dword(bus: int, device: int, function: int, register: int) -> Optional[int]:
    """Return one DWORD from PCI config space, or None on failure.

    `register` is a byte offset; the driver requires DWORD alignment.
    A return of all-ones (0xFFFFFFFF) typically means "no device responding"
    on PCI, so we surface it as None.
    """
    dll = _load()
    addr = pci_bdf_to_address(bus, device, function)
    out = c_uint32(0)
    ok = dll.ReadPciConfigDwordEx(addr, register & ~0x3, ctypes.byref(out))
    if not ok:
        return None
    if out.value == 0xFFFFFFFF and register == 0:
        # Reading vendor/device at register 0 as 0xFFFFFFFF means no device.
        return None
    return out.value


def read_config_space(bus: int, device: int, function: int, length: int = 256) -> Optional[bytes]:
    """Read the first `length` bytes of config space (rounded to DWORD)."""
    if length % 4:
        length = (length + 3) & ~0x3
    out = bytearray(length)
    for off in range(0, length, 4):
        dw = read_dword(bus, device, function, off)
        if dw is None:
            if off == 0:
                return None
            # Partial read past the responding region — pad with 0xFF as PCI does.
            out[off:off + 4] = b"\xFF\xFF\xFF\xFF"
            continue
        out[off:off + 4] = dw.to_bytes(4, "little")
    return bytes(out)


def driver_version() -> str:
    dll = _load()
    parts = [c_byte(0) for _ in range(4)]
    dll.GetDriverVersion(*[ctypes.byref(p) for p in parts])
    return ".".join(str(p.value & 0xFF) for p in parts)
