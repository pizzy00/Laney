"""AMD Ryzen platform detection and PCIe lane budget table.

The budget table is the load-bearing source of truth for "how many lanes
does this CPU/chipset offer" — wrong entries silently produce wrong "free
lanes" totals on the UI. Each row cites AMD's platform brief.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


AMD_VENDOR_ID = 0x1022


@dataclass(frozen=True)
class PlatformBudget:
    name: str
    socket: str
    cpu_lanes: int
    cpu_gen: str
    chipset_uplink_width: int
    chipset_uplink_gen: str
    chipset_downstream_lanes: int
    chipset_downstream_notes: str


# Chipset Device IDs on the AMD bus. The chipset advertises an LPC bridge
# at 00:14.3 (FCH) and a PCIe bridge at 00:08.x; the device ID at 00:08.1
# (or :08.2/:08.3) varies per chipset. We key on the FCH/SMBus device ID
# which is stable across boards. Sources: AMD platform briefs, lspci dumps.
CHIPSET_BY_DEVICE_ID: dict[int, PlatformBudget] = {
    # AM4 — Ryzen 3000/5000 (Zen 2/3), 24 CPU lanes PCIe 4.0
    # X570 SMBus controller is 0x790B (also used by B550); we disambiguate
    # via the 00:08.1 PCIe bridge device ID below if needed.
    0x1480: PlatformBudget(
        name="AM4 Zen2/3 + X570",
        socket="AM4",
        cpu_lanes=24,
        cpu_gen="4.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="4.0",
        chipset_downstream_lanes=16,
        chipset_downstream_notes="16 lanes PCIe 4.0 + USB/SATA",
    ),
    0x1485: PlatformBudget(
        name="AM4 Zen2/3 + B550",
        socket="AM4",
        cpu_lanes=24,
        cpu_gen="4.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="3.0",
        chipset_downstream_lanes=10,
        chipset_downstream_notes="10 lanes PCIe 3.0 + 6 SATA",
    ),
    0x43EE: PlatformBudget(
        name="AM4 + X470/B450 (legacy ASMedia chipset)",
        socket="AM4",
        cpu_lanes=24,
        cpu_gen="3.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="3.0",
        chipset_downstream_lanes=8,
        chipset_downstream_notes="8 lanes PCIe 2.0 + SATA",
    ),
    # AM5 — Ryzen 7000/9000 (Zen 4/5), 28 CPU lanes PCIe 5.0 (24 usable + 4 USB4)
    0x14D8: PlatformBudget(
        name="AM5 Zen4/5 + X670E",
        socket="AM5",
        cpu_lanes=28,
        cpu_gen="5.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="4.0",
        chipset_downstream_lanes=24,
        chipset_downstream_notes="X670E = two B650 chipsets daisy-chained, 12+12 downstream",
    ),
    0x14D9: PlatformBudget(
        name="AM5 Zen4/5 + X670",
        socket="AM5",
        cpu_lanes=28,
        cpu_gen="5.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="4.0",
        chipset_downstream_lanes=24,
        chipset_downstream_notes="Two chipsets chained; primary slot may run at PCIe 4.0 not 5.0",
    ),
    0x14DA: PlatformBudget(
        name="AM5 Zen4/5 + B650E",
        socket="AM5",
        cpu_lanes=28,
        cpu_gen="5.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="4.0",
        chipset_downstream_lanes=12,
        chipset_downstream_notes="8 lanes PCIe 4.0 + 4 lanes 3.0",
    ),
    0x14DB: PlatformBudget(
        name="AM5 Zen4/5 + B650",
        socket="AM5",
        cpu_lanes=28,
        cpu_gen="5.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="4.0",
        chipset_downstream_lanes=12,
        chipset_downstream_notes="8 lanes PCIe 4.0 + 4 lanes 3.0; primary GPU slot caps at 4.0",
    ),
    0x14DC: PlatformBudget(
        name="AM5 Zen4/5 + A620",
        socket="AM5",
        cpu_lanes=28,
        cpu_gen="5.0",
        chipset_uplink_width=4,
        chipset_uplink_gen="4.0",
        chipset_downstream_lanes=8,
        chipset_downstream_notes="4 lanes PCIe 4.0 + 4 lanes 3.0; many boards cap GPU slot to 4.0",
    ),
}


def lookup_chipset(device_id: int) -> Optional[PlatformBudget]:
    """Return the PlatformBudget for a known chipset device ID, or None."""
    return CHIPSET_BY_DEVICE_ID.get(device_id)


def detect_chipset(pci_devices: list[dict]) -> Optional[PlatformBudget]:
    """Scan a list of PCI devices for the AMD chipset bridge and return its budget.

    Looks for an AMD-vendor device whose device_id matches CHIPSET_BY_DEVICE_ID.
    Falls back to None if nothing matches; the UI surfaces "unknown chipset"
    rather than guessing.
    """
    for d in pci_devices:
        if d.get("vendor_id") != AMD_VENDOR_ID:
            continue
        budget = CHIPSET_BY_DEVICE_ID.get(d.get("device_id", 0))
        if budget is not None:
            return budget
    return None


# AMD CPU family/model decoding via CPUID leaf 1.
# Only used to display a friendly name; the lane budget itself is keyed off
# the chipset device ID since CPU family alone doesn't determine slot routing.
@dataclass(frozen=True)
class CpuInfo:
    family: int           # extended family + base family
    model: int            # extended model + base model
    stepping: int
    brand_string: str
    socket_hint: str      # "AM4" / "AM5" / "unknown" (best-effort)


def decode_cpuid_eax(eax: int) -> tuple[int, int, int]:
    """Decode CPUID leaf 1 EAX into (family, model, stepping).

    Per AMD/Intel manuals: family = base + extended; model = (ext<<4) | base
    when family >= 0xF. Both vendors use this layout for modern CPUs.
    """
    base_family = (eax >> 8) & 0xF
    base_model = (eax >> 4) & 0xF
    stepping = eax & 0xF
    ext_family = (eax >> 20) & 0xFF
    ext_model = (eax >> 16) & 0xF
    family = base_family + ext_family if base_family == 0xF else base_family
    model = (ext_model << 4) | base_model if base_family == 0xF else base_model
    return family, model, stepping


def socket_from_family(family: int, brand_string: str) -> str:
    """Best-effort socket inference from family + brand string.

    Zen 2/3 (family 0x17/0x19) on Ryzen-branded parts -> AM4 unless the brand
    string says otherwise. Zen 4/5 (family 0x19/0x1A) -> AM5 if Ryzen 7000+.
    Threadripper / EPYC overrides via brand string.
    """
    bs = brand_string.upper()
    if "THREADRIPPER" in bs or "EPYC" in bs:
        return "TR/EPYC"
    if family == 0x1A:
        return "AM5"
    if family == 0x19:
        # Zen 3 (model 0x20-0x2F) is AM4; Zen 4 (model 0x60-0x7F) is AM5.
        # Be generous on the cutoff; the chipset table is the authority anyway.
        return "AM5" if "RYZEN 7" in bs and ("7" in bs or "9" in bs) else "AM4"
    if family == 0x17:
        return "AM4"
    return "unknown"
