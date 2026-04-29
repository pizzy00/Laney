# Laney service install

`install_service.ps1` registers `laney-svc` as a Windows Service via NSSM so
the web GUI starts at boot, before any user logs in. The default bind is
`0.0.0.0:8765` so the page is reachable from your LAN — same idea as the
Linux pcie-watch sibling.

## Files needed in this directory before running

- `nssm.exe` — download from https://nssm.cc/download (the 64-bit build).
  Verify the SHA256 against the download page.

## Files needed in `..\drivers\` before the service is useful

- `WinRing0x64.dll`
- `WinRing0x64.sys`

See `..\drivers\README.md` for sources.

## Install

Open PowerShell as Administrator, then:

```powershell
cd path\to\laney\service
Set-ExecutionPolicy -Scope Process Bypass
.\install_service.ps1
```

Open http://127.0.0.1:8765 once it reports "Running".

## Uninstall

```powershell
.\uninstall_service.ps1
```

## Logs

- `laney.out.log`
- `laney.err.log`

Both rotate at 1 MiB.

## Loopback-only override

If you want to undo the LAN binding and only listen on `127.0.0.1`:

```powershell
.\install_service.ps1 -BindHost 127.0.0.1
```
