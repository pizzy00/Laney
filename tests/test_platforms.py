from laney import platforms as p


def test_x570_lookup():
    b = p.lookup_chipset(0x1480)
    assert b is not None
    assert b.cpu_lanes == 24
    assert b.cpu_gen == "4.0"
    assert b.socket == "AM4"


def test_b650_lookup():
    b = p.lookup_chipset(0x14DB)
    assert b is not None
    assert b.cpu_lanes == 28
    assert b.cpu_gen == "5.0"
    assert b.socket == "AM5"


def test_unknown_chipset_returns_none():
    assert p.lookup_chipset(0xFFFF) is None


def test_detect_chipset_via_amd_device():
    devices = [
        {"vendor_id": 0x10DE, "device_id": 0x2684},   # NVIDIA GPU
        {"vendor_id": 0x1022, "device_id": 0x14D8},   # AMD X670E
        {"vendor_id": 0x8086, "device_id": 0x1234},   # Intel NIC
    ]
    b = p.detect_chipset(devices)
    assert b is not None
    assert b.name.startswith("AM5")


def test_detect_chipset_skips_amd_non_chipset():
    devices = [
        {"vendor_id": 0x1022, "device_id": 0x1639},  # some random AMD device
    ]
    assert p.detect_chipset(devices) is None


def test_decode_cpuid_eax_zen3():
    # Vermeer (Zen 3): family 0x19, model 0x21, stepping 0
    eax = 0x00A20F10  # ext_family=0x0A, ext_model=2, base_family=0xF, base_model=1, stepping=0
    family, model, stepping = p.decode_cpuid_eax(eax)
    assert family == 0x19
    assert model == 0x21
    assert stepping == 0


def test_decode_cpuid_eax_zen4():
    # Raphael (Zen 4): family 0x19, model 0x61
    eax = 0x00A60F12
    family, model, _ = p.decode_cpuid_eax(eax)
    assert family == 0x19
    assert model == 0x61


def test_socket_inference_threadripper_overrides():
    assert p.socket_from_family(0x19, "AMD Ryzen Threadripper PRO 5995WX") == "TR/EPYC"
