"""Allocation logic tests with synthetic device topologies.

We build small, deterministic device lists that mimic real AM5/AM4 topologies:
    [00:00.0] host bridge
    [00:01.1] CPU root port  --(bus 01)-->  [01:00.0] GPU
    [00:02.4] CPU root port  --(bus 02)-->  [02:00.0] NVMe
    [00:08.1] chipset uplink --(bus 03)-->  [03:00.0] downstream switch port
                                             [04:00.0] SATA controller
"""
from laney import lane_model as lm
from laney.platforms import lookup_chipset


def _ep(bdf, parent, *, vid=0x10DE, did=0x2684, base=0x03, sub=0x00,
        cap_w=16, sta_w=16, cap_s=4, sta_s=4, desc="GPU", aspm=0):
    return lm.Device(
        bdf=bdf, vendor_id=vid, device_id=did,
        base_class=base, sub_class=sub, description=desc,
        is_bridge=False, parent_bdf=parent,
        link_cap_width=cap_w, link_cap_speed=cap_s,
        link_sta_width=sta_w, link_sta_speed=sta_s,
        aspm_enabled=aspm,
    )


def _bridge(bdf, parent=None):
    return lm.Device(
        bdf=bdf, vendor_id=0x1022, device_id=0x0000,
        base_class=0x06, sub_class=0x04, description="bridge",
        is_bridge=True, parent_bdf=parent,
    )


def _x670e_topology() -> list[lm.Device]:
    return [
        _bridge("00:00.0"),                          # host bridge
        _bridge("00:01.1"),                          # CPU root port -> GPU
        _bridge("00:02.4"),                          # CPU root port -> NVMe
        _bridge("00:08.1"),                          # chipset uplink
        _ep("01:00.0", "00:01.1",                    # GPU x16 Gen4
            vid=0x10DE, did=0x2684, desc="RTX 4090",
            cap_w=16, sta_w=16, cap_s=4, sta_s=4),
        _ep("02:00.0", "00:02.4",                    # NVMe x4 Gen4
            vid=0x144D, did=0xA80A, base=0x01, sub=0x08, desc="Samsung 990 Pro",
            cap_w=4, sta_w=4, cap_s=4, sta_s=4),
        _ep("04:00.0", "00:08.1",                    # SATA on chipset
            vid=0x1022, did=0x43EE, base=0x01, sub=0x06, desc="ASMedia SATA",
            cap_w=2, sta_w=2, cap_s=3, sta_s=3),
    ]


def test_cpu_lanes_attribution():
    platform = lookup_chipset(0x14D8)  # X670E
    alloc = lm.attribute_devices(_x670e_topology(), platform)
    assert alloc.cpu_lanes_used == 16 + 4
    assert alloc.cpu_lanes_free == 28 - 20


def test_chipset_attribution():
    platform = lookup_chipset(0x14D8)
    alloc = lm.attribute_devices(_x670e_topology(), platform)
    assert len(alloc.chipset_slots) == 1
    assert alloc.chipset_slots[0].device.description == "ASMedia SATA"


def test_warns_on_downgraded_gpu():
    devs = _x670e_topology()
    # GPU drops to x8 Gen3 because user populated a sharing M.2 slot.
    for d in devs:
        if d.bdf == "01:00.0":
            d.link_sta_width = 8
            d.link_sta_speed = 3
    platform = lookup_chipset(0x14D8)
    alloc = lm.attribute_devices(devs, platform)
    msgs = " ".join(alloc.warnings)
    assert "x8" in msgs and "x16" in msgs
    assert "Gen3" in msgs and "Gen4" in msgs


def test_warns_on_nvme_aspm():
    devs = _x670e_topology()
    for d in devs:
        if d.bdf == "02:00.0":
            d.aspm_enabled = 0b11
    platform = lookup_chipset(0x14D8)
    alloc = lm.attribute_devices(devs, platform)
    msgs = " ".join(alloc.warnings)
    assert "ASPM" in msgs
    assert "Samsung 990 Pro" in msgs


def test_chipset_uplink_saturation_under_one_for_idle_topology():
    platform = lookup_chipset(0x14D8)
    alloc = lm.attribute_devices(_x670e_topology(), platform)
    assert 0.0 < alloc.chipset_uplink_saturation() < 1.0


def test_chipset_uplink_saturation_flags_oversubscription():
    # Pile lots of fast devices on the chipset to trigger the warning.
    devs = [
        _bridge("00:00.0"),
        _bridge("00:08.1"),
    ]
    for i in range(6):
        devs.append(_ep(
            f"{0x10+i:02x}:00.0", "00:08.1",
            vid=0x144D, did=0xA80A, base=0x01, sub=0x08,
            desc=f"NVMe #{i}", cap_w=4, sta_w=4, cap_s=4, sta_s=4,
        ))
    platform = lookup_chipset(0x14D8)
    alloc = lm.attribute_devices(devs, platform)
    assert alloc.chipset_uplink_saturation() > 1.0
    assert any("oversubscribed" in w for w in alloc.warnings)


def test_x16_x16_bifurcated_does_not_overflow_budget():
    # Edge case: two x8 endpoints under one bifurcated x16 root port.
    devs = [
        _bridge("00:00.0"),
        _bridge("00:01.1"),
        _ep("01:00.0", "00:01.1", desc="GPU A", cap_w=8, sta_w=8, cap_s=4, sta_s=4),
        _ep("01:00.1", "00:01.1", desc="GPU B", cap_w=8, sta_w=8, cap_s=4, sta_s=4),
    ]
    platform = lookup_chipset(0x14D8)
    alloc = lm.attribute_devices(devs, platform)
    assert alloc.cpu_lanes_used == 16
    assert alloc.cpu_lanes_free == 28 - 16
