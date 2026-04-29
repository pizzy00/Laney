"""Tests for the PCI/PCIe register parsing.

We synthesize 256-byte config space dumps so we can verify the bit twiddling
without any hardware access. Layout matches a real PCIe endpoint with one
PCI Express Capability at offset 0x80.
"""
from laney import pci_config as pc


def _build_cfg(*, vendor=0x10DE, device=0x2684, link_cap=0, link_sta=0, link_ctl=0, has_caps=True) -> bytes:
    cfg = bytearray(256)
    # Vendor / Device ID
    cfg[0x00:0x02] = vendor.to_bytes(2, "little")
    cfg[0x02:0x04] = device.to_bytes(2, "little")
    # Status: bit 4 = capabilities list present
    cfg[0x06:0x08] = (0x0010 if has_caps else 0x0000).to_bytes(2, "little")
    # Class code: 0x030000 = VGA controller (display, VGA-compatible, prog_if 0)
    cfg[0x09] = 0x00
    cfg[0x0A] = 0x00
    cfg[0x0B] = 0x03
    # Header type 0 (endpoint)
    cfg[0x0E] = 0x00
    # Capabilities pointer -> 0x80
    cfg[0x34] = 0x80
    # Cap at 0x80: PCI Express (id 0x10), next ptr 0
    cfg[0x80] = pc.CAP_ID_PCIE
    cfg[0x81] = 0x00
    # PCIe Capabilities (flags) at +0x02: device/port type = 0 (endpoint) in bits 7:4
    cfg[0x82:0x84] = (0x0000).to_bytes(2, "little")
    # Link Cap at +0x0C
    cfg[0x8C:0x90] = link_cap.to_bytes(4, "little")
    # Link Ctl at +0x10
    cfg[0x90:0x92] = link_ctl.to_bytes(2, "little")
    # Link Sta at +0x12
    cfg[0x92:0x94] = link_sta.to_bytes(2, "little")
    return bytes(cfg)


def test_vendor_device_decoding():
    cfg = _build_cfg(vendor=0x1022, device=0x14D8)
    assert pc.vendor_device(cfg) == (0x1022, 0x14D8)


def test_class_code_byte_order():
    cfg = _build_cfg()
    base, sub, prog_if = pc.class_code(cfg)
    assert (base, sub, prog_if) == (0x03, 0x00, 0x00)


def test_walk_capabilities_finds_pcie_cap():
    cfg = _build_cfg()
    caps = pc.walk_capabilities(cfg)
    assert pc.CAP_ID_PCIE in caps
    assert caps[pc.CAP_ID_PCIE] == 0x80


def test_walk_capabilities_handles_no_cap_list():
    cfg = _build_cfg(has_caps=False)
    assert pc.walk_capabilities(cfg) == {}


def test_parse_pcie_cap_full_x16_gen5():
    # Link Cap: max_speed=5 (Gen5), max_width=16, ASPM L0s+L1 supported (bits 11:10=0b11)
    link_cap = 5 | (16 << 4) | (0b11 << 10)
    # Link Sta: cur_speed=5, cur_width=16
    link_sta = 5 | (16 << 4)
    cfg = _build_cfg(link_cap=link_cap, link_sta=link_sta)
    info = pc.parse_pcie_cap(cfg, 0x80)
    assert info is not None
    assert info.link_cap_max_speed == 5
    assert info.link_cap_max_width == 16
    assert info.link_sta_cur_speed == 5
    assert info.link_sta_cur_width == 16
    assert info.aspm_supported == 0b11


def test_parse_pcie_cap_downgraded_link():
    # Card capable of Gen5 x16, negotiated only Gen3 x8 — the kind of thing
    # we want to surface as a warning.
    link_cap = 5 | (16 << 4)
    link_sta = 3 | (8 << 4)
    cfg = _build_cfg(link_cap=link_cap, link_sta=link_sta)
    info = pc.parse_pcie_cap(cfg, 0x80)
    assert info.link_cap_max_speed == 5
    assert info.link_cap_max_width == 16
    assert info.link_sta_cur_speed == 3
    assert info.link_sta_cur_width == 8


def test_parse_pcie_cap_aspm_enabled():
    link_cap = 4 | (4 << 4) | (0b11 << 10)
    link_sta = 4 | (4 << 4)
    link_ctl = 0b11  # both L0s and L1 enabled
    cfg = _build_cfg(link_cap=link_cap, link_sta=link_sta, link_ctl=link_ctl)
    info = pc.parse_pcie_cap(cfg, 0x80)
    assert info.aspm_enabled == 0b11


def test_walk_capabilities_loop_safety():
    cfg = bytearray(256)
    cfg[0x06:0x08] = (0x0010).to_bytes(2, "little")
    cfg[0x34] = 0x40
    # Cap at 0x40 points back to 0x40 — a malformed loop.
    cfg[0x40] = 0x09
    cfg[0x41] = 0x40
    caps = pc.walk_capabilities(bytes(cfg))
    # We should record it once and bail rather than spin forever.
    assert caps == {0x09: 0x40}


def test_is_bridge_detection():
    cfg = bytearray(_build_cfg())
    cfg[0x0E] = 0x01  # header type 1 = P2P bridge
    assert pc.is_bridge(bytes(cfg)) is True
    cfg[0x0E] = 0x80 | 0x01  # multi-function bit + bridge
    assert pc.is_bridge(bytes(cfg)) is True
