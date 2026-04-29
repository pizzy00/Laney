# WinRing0 driver — vendoring instructions

This app needs a kernel-mode driver to read PCI Express Capability registers,
because Windows does not expose negotiated PCIe link width/speed through any
public user-mode API. We use **WinRing0** (originally OpenLibSys), the same
driver used by HWiNFO, OpenHardwareMonitor, CPU-Z's PCIe panel, and many
overclocking tools.

We do not ship the driver in this repo. You must drop two files in this
directory before the app can read hardware:

```
drivers/
    WinRing0x64.dll
    WinRing0x64.sys
```

## Where to get a signed copy

Windows requires kernel drivers to be signed (or test-signing must be enabled,
which is not recommended). Use one of these signed builds:

1. **OpenHardwareMonitor's vendored copy.**
   https://github.com/openhardwaremonitor/openhardwaremonitor — drivers are
   under `Hardware/` in the source tree of older releases (pre-libreware fork).

2. **HWiNFO's signed build** (Roland Schaubl).
   Bundled inside any HWiNFO64 portable release — you can extract the two
   files from the install directory after a normal install.

3. **OpenLibSys.org** original release, if still available.

## SHA256 verification

After downloading, record the SHA256 in this file (replace the placeholders)
so future copies on other machines can be verified against the same baseline:

```
WinRing0x64.dll  SHA256 = <fill in once placed>
WinRing0x64.sys  SHA256 = <fill in once placed>
```

PowerShell one-liner:

```powershell
Get-FileHash .\WinRing0x64.dll -Algorithm SHA256
Get-FileHash .\WinRing0x64.sys -Algorithm SHA256
```

## Why a kernel driver?

Reading PCIe Link Status from the PCI Express Capability requires PCI config
space access at offsets > 0xFF (extended config) or, in some cases, MMCONFIG
reads, neither of which is exposed by Windows to user mode. WinRing0 exposes
them via an IOCTL and is the de-facto solution.

## Security note

WinRing0 is a powerful driver — it allows arbitrary PCI config reads, MSR
reads, and (in builds that include it) writes. Our code calls **only the
read paths**, and the service binds to loopback only. Anyone who already has
code execution on this machine could install their own WinRing0 instance, so
this isn't a new risk surface, but it's worth being explicit.

If you'd rather not run a kernel driver, fall back to the WMI/setupapi-only
mode by setting the env var `PCIE_LANES_NO_DRIVER=1` (planned for v0.2 — not
yet implemented).
