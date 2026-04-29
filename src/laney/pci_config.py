"""PCI / PCIe config-space register parsing.

Pure functions over byte/integer inputs — no I/O. Anything that reads from
real hardware lives in winring0.py / hw_probe.py.

References:
- PCI Local Bus Specification 3.0 (header layout, capability list)
- PCI Express Base Specification 4.0/5.0, sec. 7.5.3 (PCI Express Capability)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


# Standard PCI config header offsets (Type 0 / endpoint).
PCI_VENDOR_ID = 0x00
PCI_DEVICE_ID = 0x02
PCI_STATUS = 0x06
PCI_CLASS_CODE = 0x09  # 3 bytes: programming IF, subclass, base class
PCI_HEADER_TYPE = 0x0E
PCI_CAPABILITIES_PTR = 0x34

# Status register bit 4 = Capabilities List present.
PCI_STATUS_CAP_LIST = 0x10

# Capability IDs we care about.
CAP_ID_PCIE = 0x10
CAP_ID_MSI = 0x05
CAP_ID_MSIX = 0x11
CAP_ID_PM = 0x01

# Offsets within the PCI Express Capability structure (relative to cap base).
PCIE_CAP_FLAGS = 0x02       # PCI Express Capabilities (16-bit)
PCIE_DEV_CAP = 0x04         # 32-bit
PCIE_DEV_CTL = 0x08         # 16-bit
PCIE_DEV_STA = 0x0A         # 16-bit
PCIE_LINK_CAP = 0x0C        # 32-bit
PCIE_LINK_CTL = 0x10        # 16-bit
PCIE_LINK_STA = 0x12        # 16-bit
PCIE_LINK_CAP2 = 0x2C       # 32-bit (PCIe 3.0+)


# Link speed encoding. Spec values 1..6; 0 means "unsupported / not yet trained".
LINK_SPEED_GT_S = {
    0: 0.0,
    1: 2.5,   # Gen1
    2: 5.0,   # Gen2
    3: 8.0,   # Gen3
    4: 16.0,  # Gen4
    5: 32.0,  # Gen5
    6: 64.0,  # Gen6
}

LINK_SPEED_NAME = {
    0: "no link",
    1: "Gen1 (2.5 GT/s)",
    2: "Gen2 (5.0 GT/s)",
    3: "Gen3 (8.0 GT/s)",
    4: "Gen4 (16 GT/s)",
    5: "Gen5 (32 GT/s)",
    6: "Gen6 (64 GT/s)",
}


@dataclass(frozen=True)
class PciExpressInfo:
    cap_offset: int
    device_port_type: int       # 0=endpoint, 4=root port, 6=upstream sw, 7=downstream sw, etc.
    link_cap_max_speed: int     # encoded 1..6
    link_cap_max_width: int     # 1, 2, 4, 8, 16, 32
    link_sta_cur_speed: int     # encoded 1..6
    link_sta_cur_width: int
    aspm_supported: int         # bit field: 1=L0s, 2=L1, 3=L0s+L1
    aspm_enabled: int           # bit field as above


def header_type(cfg: bytes) -> int:
    """Header type with multi-function bit masked off."""
    return cfg[PCI_HEADER_TYPE] & 0x7F


def has_capabilities(cfg: bytes) -> bool:
    status = int.from_bytes(cfg[PCI_STATUS:PCI_STATUS + 2], "little")
    return bool(status & PCI_STATUS_CAP_LIST)


def walk_capabilities(cfg: bytes) -> dict[int, int]:
    """Return {cap_id: offset} for every cap in the linked list.

    Capabilities form a linked list rooted at byte 0x34. Each entry is
    [cap_id (1B)] [next_ptr (1B)] [...]. A next_ptr of 0 terminates.
    Pointers are masked to 0xFC because the bottom 2 bits are reserved.
    Loops are defended against by a visited set.
    """
    if not has_capabilities(cfg):
        return {}
    found: dict[int, int] = {}
    visited: set[int] = set()
    ptr = cfg[PCI_CAPABILITIES_PTR] & 0xFC
    while ptr != 0 and ptr not in visited and ptr + 1 < len(cfg):
        visited.add(ptr)
        cap_id = cfg[ptr]
        next_ptr = cfg[ptr + 1] & 0xFC
        # First-write-wins: if a buggy device lists a cap twice, keep the first.
        found.setdefault(cap_id, ptr)
        ptr = next_ptr
    return found


def parse_pcie_cap(cfg: bytes, cap_offset: int) -> Optional[PciExpressInfo]:
    """Decode the PCI Express Capability block at the given offset."""
    end = cap_offset + PCIE_LINK_CAP2 + 4
    if end > len(cfg):
        return None

    flags = int.from_bytes(cfg[cap_offset + PCIE_CAP_FLAGS:cap_offset + PCIE_CAP_FLAGS + 2], "little")
    device_port_type = (flags >> 4) & 0xF

    link_cap = int.from_bytes(cfg[cap_offset + PCIE_LINK_CAP:cap_offset + PCIE_LINK_CAP + 4], "little")
    max_speed = link_cap & 0xF
    max_width = (link_cap >> 4) & 0x3F
    aspm_supported = (link_cap >> 10) & 0x3

    link_sta = int.from_bytes(cfg[cap_offset + PCIE_LINK_STA:cap_offset + PCIE_LINK_STA + 2], "little")
    cur_speed = link_sta & 0xF
    cur_width = (link_sta >> 4) & 0x3F

    link_ctl = int.from_bytes(cfg[cap_offset + PCIE_LINK_CTL:cap_offset + PCIE_LINK_CTL + 2], "little")
    aspm_enabled = link_ctl & 0x3

    return PciExpressInfo(
        cap_offset=cap_offset,
        device_port_type=device_port_type,
        link_cap_max_speed=max_speed,
        link_cap_max_width=max_width,
        link_sta_cur_speed=cur_speed,
        link_sta_cur_width=cur_width,
        aspm_supported=aspm_supported,
        aspm_enabled=aspm_enabled,
    )


def vendor_device(cfg: bytes) -> tuple[int, int]:
    return (
        int.from_bytes(cfg[PCI_VENDOR_ID:PCI_VENDOR_ID + 2], "little"),
        int.from_bytes(cfg[PCI_DEVICE_ID:PCI_DEVICE_ID + 2], "little"),
    )


def class_code(cfg: bytes) -> tuple[int, int, int]:
    """Return (base_class, sub_class, prog_if). PCI stores them little-endian
    starting at offset 0x09: prog_if, sub_class, base_class."""
    prog_if = cfg[PCI_CLASS_CODE]
    sub_class = cfg[PCI_CLASS_CODE + 1]
    base_class = cfg[PCI_CLASS_CODE + 2]
    return base_class, sub_class, prog_if


def is_bridge(cfg: bytes) -> bool:
    """A device is a PCI-to-PCI bridge if its header type is 1."""
    return header_type(cfg) == 1


def device_port_type_name(t: int) -> str:
    return {
        0: "PCIe endpoint",
        1: "Legacy PCIe endpoint",
        4: "Root port",
        5: "Upstream switch port",
        6: "Downstream switch port",
        7: "PCIe-to-PCI bridge",
        8: "PCI-to-PCIe bridge",
        9: "Root complex integrated endpoint",
        10: "Root complex event collector",
    }.get(t, f"type {t}")
