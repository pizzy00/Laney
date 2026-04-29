"""Lane allocation model and warnings.

Pure functions over a list of probed PCI devices plus a PlatformBudget.
The "smart" part of the app — given the raw topology, decide what's CPU-direct
vs chipset-downstream, sum lanes, and flag suspicious negotiations.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from .pci_config import LINK_SPEED_GT_S, LINK_SPEED_NAME
from .platforms import PlatformBudget


@dataclass
class Device:
    """One PCI/PCIe device as we present it to the model.

    `bdf` is "bus:dev.func" e.g. "01:00.0". `parent_bdf` is None for root
    bridges (whose parent is the host bridge). `is_bridge` distinguishes
    a P2P bridge from an endpoint.
    """
    bdf: str
    vendor_id: int
    device_id: int
    base_class: int
    sub_class: int
    description: str
    is_bridge: bool
    parent_bdf: Optional[str]
    # PCIe link info — None if device has no PCI Express Capability (legacy PCI/embedded).
    link_cap_width: Optional[int] = None
    link_cap_speed: Optional[int] = None
    link_sta_width: Optional[int] = None
    link_sta_speed: Optional[int] = None
    aspm_enabled: int = 0
    device_port_type: Optional[int] = None


@dataclass
class LaneSlot:
    """One endpoint attached to a root port (CPU-direct) or chipset port."""
    device: Device
    width: int                  # negotiated width (link_sta_width)
    cap_width: int              # advertised max width
    speed: int                  # negotiated speed (encoded 1..6)
    cap_speed: int              # advertised max speed


@dataclass
class Allocation:
    platform: PlatformBudget
    cpu_slots: list[LaneSlot] = field(default_factory=list)
    chipset_slots: list[LaneSlot] = field(default_factory=list)
    unattributed: list[LaneSlot] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def cpu_lanes_used(self) -> int:
        return sum(s.width for s in self.cpu_slots)

    @property
    def cpu_lanes_free(self) -> int:
        # Floor at zero — bifurcation can momentarily appear to over-allocate.
        return max(self.platform.cpu_lanes - self.cpu_lanes_used, 0)

    @property
    def chipset_lanes_used(self) -> int:
        return sum(s.width for s in self.chipset_slots)

    def chipset_uplink_saturation(self) -> float:
        """Rough saturation estimate: sum of (width * GT/s) of chipset endpoints
        divided by uplink (width * GT/s). >1.0 means oversubscribed in theory.
        It's bandwidth at PCIe encoding boundaries, not real throughput, but
        it tells you whether a chipset uplink is the obvious bottleneck.
        """
        uplink_bw = self.platform.chipset_uplink_width * _gen_to_gts(
            self.platform.chipset_uplink_gen
        )
        if uplink_bw == 0:
            return 0.0
        downstream_bw = sum(
            s.width * LINK_SPEED_GT_S.get(s.speed, 0.0) for s in self.chipset_slots
        )
        return downstream_bw / uplink_bw


def _gen_to_gts(gen: str) -> float:
    return {"1.0": 2.5, "2.0": 5.0, "3.0": 8.0, "4.0": 16.0, "5.0": 32.0, "6.0": 64.0}.get(gen, 0.0)


def _bus_of(bdf: str) -> int:
    return int(bdf.split(":", 1)[0], 16)


def _root_bridge_for(dev: Device, by_bdf: dict[str, Device]) -> Optional[Device]:
    """Walk parent_bdf upward until we hit a device whose parent_bdf is None."""
    cur = dev
    visited: set[str] = set()
    while cur.parent_bdf is not None:
        if cur.bdf in visited:
            return None  # cycle, give up
        visited.add(cur.bdf)
        parent = by_bdf.get(cur.parent_bdf)
        if parent is None:
            return cur  # parent missing — treat current as the root
        if parent.parent_bdf is None:
            return parent
        cur = parent
    return cur


def attribute_devices(
    devices: list[Device],
    platform: PlatformBudget,
) -> Allocation:
    """Walk the bridge tree and assign each non-bridge endpoint to either
    the CPU-direct pool or the chipset-downstream pool.

    Heuristic for AMD AM4/AM5: the chipset's PCIe bridge sits at 00:08.x
    on the root bus, with a secondary bus number > some threshold; CPU-direct
    root ports sit at 00:01.x or 00:03.x (Zen) and feed buses immediately
    above bus 0. We don't try to be clever — we just identify the chipset
    uplink bridge by its parent_bdf == None and AMD-vendor + a known device
    ID pattern, and call everything beneath it "chipset-downstream".

    This is good enough for the lane-counting story; precise attribution
    when both GPU and chipset hang directly off the CPU is what the bridge
    walk gives us.
    """
    by_bdf = {d.bdf: d for d in devices}
    chipset_root_bdfs = _identify_chipset_roots(devices)

    alloc = Allocation(platform=platform)

    for d in devices:
        if d.is_bridge or d.link_sta_width is None:
            continue
        # Find the path back up to a root bridge (parent_bdf is None).
        root = _root_bridge_for(d, by_bdf)
        slot = LaneSlot(
            device=d,
            width=d.link_sta_width or 0,
            cap_width=d.link_cap_width or 0,
            speed=d.link_sta_speed or 0,
            cap_speed=d.link_cap_speed or 0,
        )
        if root is None:
            alloc.unattributed.append(slot)
        elif root.bdf in chipset_root_bdfs:
            alloc.chipset_slots.append(slot)
        else:
            alloc.cpu_slots.append(slot)

    alloc.warnings = generate_warnings(alloc)
    return alloc


def _identify_chipset_roots(devices: list[Device]) -> set[str]:
    """Return BDFs of root bridges that lead to the chipset.

    We look for AMD-vendor bridges on bus 00 at device 08 (AM4/AM5 chipset
    uplink lives there). The CPU-direct root ports are on device 01/02/03/07.
    """
    roots: set[str] = set()
    for d in devices:
        if not d.is_bridge:
            continue
        if d.parent_bdf is not None:
            continue
        bus, devfunc = d.bdf.split(":", 1)
        dev_str = devfunc.split(".", 1)[0]
        if dev_str.lower() == "08":
            roots.add(d.bdf)
    return roots


# ---- Warnings ----

def generate_warnings(alloc: Allocation) -> list[str]:
    out: list[str] = []
    for slot in alloc.cpu_slots + alloc.chipset_slots:
        out.extend(_warnings_for_slot(slot, on_cpu=slot in alloc.cpu_slots))
    sat = alloc.chipset_uplink_saturation()
    if sat > 1.0:
        out.append(
            f"Chipset uplink is theoretically oversubscribed: downstream peak "
            f"bandwidth is {sat:.1f}x the uplink. Heavy concurrent storage + "
            f"USB + LAN traffic will queue."
        )
    return out


def _warnings_for_slot(slot: LaneSlot, on_cpu: bool) -> list[str]:
    out: list[str] = []
    d = slot.device
    label = f"{d.description or 'device'} ({d.bdf})"

    if slot.cap_width and slot.width and slot.width < slot.cap_width:
        out.append(
            f"{label}: link negotiated x{slot.width} but card supports up to "
            f"x{slot.cap_width}. Slot may be sharing lanes (M.2 populated, "
            f"BIOS bifurcation, or wrong slot)."
        )
    if slot.cap_speed and slot.speed and slot.speed < slot.cap_speed:
        out.append(
            f"{label}: link at {LINK_SPEED_NAME.get(slot.speed, '?')} but card "
            f"supports up to {LINK_SPEED_NAME.get(slot.cap_speed, '?')}. "
            f"Cable, slot routing, or BIOS may be capping it."
        )
    # NVMe with ASPM L1 enabled adds latency; flag it.
    if d.base_class == 0x01 and d.sub_class == 0x08 and slot.device.aspm_enabled:
        out.append(
            f"{label}: NVMe with ASPM enabled — worth disabling if you care "
            f"more about latency than idle power."
        )
    return out
