"""Enumerate PCI devices on Windows and read their PCIe Capability blocks.

Two layers of discovery:
1. Brute-force scan via WinRing0: walk bus 0..255, device 0..31, function 0..7,
   read vendor ID, follow secondary-bus numbers reported by P2P bridges.
   This is the authoritative source — exactly what the OS sees at the
   hardware level, no PnP filtering.
2. Friendly names via Windows PnP: query Win32_PnPSignedDriver / SetupDi
   to get human-readable device descriptions, matched up by BDF.

The model produced here feeds straight into lane_model.attribute_devices().
"""
from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Optional

from . import pci_config as pc
from . import winring0
from .lane_model import Device

log = logging.getLogger(__name__)


def _bdf(bus: int, dev: int, func: int) -> str:
    return f"{bus:02x}:{dev:02x}.{func}"


def _is_multifunction(cfg: bytes) -> bool:
    return bool(cfg[pc.PCI_HEADER_TYPE] & 0x80)


def _secondary_bus(cfg: bytes) -> int:
    """For a PCI-to-PCI bridge (header type 1), the secondary bus number is at 0x19."""
    return cfg[0x19] if pc.is_bridge(cfg) else 0


def _build_device(bus: int, dev: int, func: int, cfg: bytes,
                  parent_bdf: Optional[str], pnp_names: dict[str, str]) -> Device:
    vendor, device_id = pc.vendor_device(cfg)
    base, sub, _prog = pc.class_code(cfg)
    bridge = pc.is_bridge(cfg)
    bdf = _bdf(bus, dev, func)
    description = pnp_names.get(bdf) or _fallback_name(vendor, device_id, base, sub)

    pcie_info = None
    caps = pc.walk_capabilities(cfg)
    if pc.CAP_ID_PCIE in caps:
        pcie_info = pc.parse_pcie_cap(cfg, caps[pc.CAP_ID_PCIE])

    return Device(
        bdf=bdf,
        vendor_id=vendor,
        device_id=device_id,
        base_class=base,
        sub_class=sub,
        description=description,
        is_bridge=bridge,
        parent_bdf=parent_bdf,
        link_cap_width=pcie_info.link_cap_max_width if pcie_info else None,
        link_cap_speed=pcie_info.link_cap_max_speed if pcie_info else None,
        link_sta_width=pcie_info.link_sta_cur_width if pcie_info else None,
        link_sta_speed=pcie_info.link_sta_cur_speed if pcie_info else None,
        aspm_enabled=pcie_info.aspm_enabled if pcie_info else 0,
        device_port_type=pcie_info.device_port_type if pcie_info else None,
    )


def _fallback_name(vendor: int, device_id: int, base: int, sub: int) -> str:
    vendor_name = {
        0x1022: "AMD",
        0x1002: "AMD",
        0x10DE: "NVIDIA",
        0x8086: "Intel",
        0x144D: "Samsung",
        0x1B4B: "Marvell",
        0x14C3: "MediaTek",
        0x10EC: "Realtek",
        0x1D6A: "Aquantia",
        0x1AF4: "Red Hat / virtio",
    }.get(vendor, f"Vendor {vendor:04X}")
    class_name = {
        (0x01, 0x06): "SATA controller",
        (0x01, 0x08): "NVMe controller",
        (0x02, 0x00): "Ethernet controller",
        (0x02, 0x80): "Network controller",
        (0x03, 0x00): "GPU",
        (0x04, 0x03): "Audio device",
        (0x06, 0x00): "Host bridge",
        (0x06, 0x04): "PCIe bridge",
        (0x0C, 0x03): "USB controller",
        (0x0C, 0x05): "SMBus",
    }.get((base, sub), f"class {base:02X}/{sub:02X}")
    return f"{vendor_name} {device_id:04X} ({class_name})"


def enumerate_pci_topology(pnp_names: Optional[dict[str, str]] = None) -> list[Device]:
    """Walk every responsive (bus, dev, func) and return a flat device list.

    Bus 0 is the host bus; for bridges we recurse using the secondary-bus
    number embedded in their config header. We don't trust BIOS bus
    assignments to be sequential — we walk the tree.
    """
    pnp_names = pnp_names or {}
    devices: list[Device] = []
    visited_buses: set[int] = set()

    def walk_bus(bus: int, parent_bdf: Optional[str]) -> None:
        if bus in visited_buses or bus > 0xFF:
            return
        visited_buses.add(bus)
        for dev in range(32):
            cfg0 = winring0.read_config_space(bus, dev, 0, length=64)
            if cfg0 is None:
                continue
            funcs = range(8) if _is_multifunction(cfg0) else range(1)
            for func in funcs:
                cfg = winring0.read_config_space(bus, dev, func, length=256)
                if cfg is None:
                    continue
                d = _build_device(bus, dev, func, cfg, parent_bdf, pnp_names)
                devices.append(d)
                if d.is_bridge:
                    sec = _secondary_bus(cfg)
                    if sec and sec != bus:
                        walk_bus(sec, d.bdf)

    walk_bus(0, None)
    return devices


# ---- PnP friendly-name helper ---------------------------------------------

def collect_pnp_names() -> dict[str, str]:
    """Best-effort {bdf: friendly_name} map via Windows PnP.

    Uses pywin32's wmi module if available; if it fails we just return {} and
    the UI shows generated names like "AMD 14D8 (PCIe bridge)". Better-than-nothing
    rather than a hard dependency.
    """
    out: dict[str, str] = {}
    try:
        import wmi  # type: ignore[import-not-found]
    except ImportError:
        log.info("wmi module not available; PnP friendly names disabled")
        return out
    try:
        c = wmi.WMI()
        for entity in c.Win32_PnPEntity():
            device_id = (entity.DeviceID or "")
            if not device_id.startswith("PCI\\"):
                continue
            bdf = _bdf_from_pnp_id(device_id, entity)
            if bdf and entity.Name:
                out.setdefault(bdf, entity.Name)
    except Exception as e:  # noqa: BLE001 — WMI can throw a lot of weird stuff
        log.warning("PnP enumeration failed: %s", e)
    return out


def _bdf_from_pnp_id(device_id: str, entity) -> Optional[str]:
    """Extract bus:dev.func from a PnP DeviceID + companion location info.

    PnP DeviceIDs look like:
        PCI\\VEN_10DE&DEV_2684&SUBSYS_...&REV_A1\\4&...&0&0008
    The trailing component encodes (something) but bus number lives in
    Win32_PnPEntity.GetDeviceProperties() under DEVPKEY_Device_LocationInfo,
    which returns "PCI bus 1, device 0, function 0". That string is what we
    parse here — uglier than it should be, but it works without a driver.
    """
    loc = getattr(entity, "Description", None)  # placeholder; real impl in WMI proper
    # Try the LocationInformation property first via raw WMI.
    try:
        loc_info = entity.LocationInformation or ""
    except Exception:  # noqa: BLE001
        loc_info = ""
    import re
    m = re.search(r"PCI bus (\d+), device (\d+), function (\d+)", loc_info, re.IGNORECASE)
    if not m:
        return None
    bus = int(m.group(1))
    dev = int(m.group(2))
    func = int(m.group(3))
    return _bdf(bus, dev, func)


# ---- Public entry point ---------------------------------------------------

def probe() -> list[Device]:
    """Full hardware probe: PnP names + brute-force PCI walk."""
    names = collect_pnp_names()
    return enumerate_pci_topology(names)
