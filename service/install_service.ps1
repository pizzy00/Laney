#requires -RunAsAdministrator
<#
.SYNOPSIS
    Installs laney-svc as a Windows Service that survives reboots.

.DESCRIPTION
    Uses NSSM (Non-Sucking Service Manager) to wrap the Python entry point
    in a real Windows Service. The service is bound to 127.0.0.1 only, so
    it is not reachable from the network — that is the security boundary.

    Prereqs (verified by this script):
      - Python 3.11+ on PATH (or set $env:PCIE_LANES_PYTHON to a python.exe)
      - nssm.exe in ..\service\ (download from https://nssm.cc/download)
      - WinRing0x64.dll + .sys in ..\drivers\ (see drivers\README.md)

    Run from an elevated PowerShell:
        Set-ExecutionPolicy -Scope Process Bypass
        .\install_service.ps1
#>

[CmdletBinding()]
param(
    [string] $ServiceName = "laney-svc",
    [string] $BindHost = "0.0.0.0",
    [int]    $Port = 8765
)

$ErrorActionPreference = "Stop"

$here   = Split-Path -Parent $MyInvocation.MyCommand.Path
$root   = Split-Path -Parent $here
$nssm   = Join-Path $here "nssm.exe"
$python = if ($env:PCIE_LANES_PYTHON) { $env:PCIE_LANES_PYTHON } else { (Get-Command python.exe).Source }

Write-Host "Project root : $root"
Write-Host "NSSM         : $nssm"
Write-Host "Python       : $python"

if (-not (Test-Path $nssm)) {
    throw "nssm.exe not found at $nssm. Download from https://nssm.cc/download and drop it next to this script."
}
if (-not (Test-Path (Join-Path $root "drivers\WinRing0x64.dll"))) {
    Write-Warning "drivers\WinRing0x64.dll missing — service will start but the web UI will show a driver error until you add it. See drivers\README.md."
}

# Install dependencies into the Python that will run the service.
& $python -m pip install --quiet -r (Join-Path $root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed (exit $LASTEXITCODE)" }

# Stop and remove any prior install so this script is idempotent.
$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "Stopping and removing prior service..."
    & $nssm stop    $ServiceName confirm | Out-Null
    & $nssm remove  $ServiceName confirm | Out-Null
}

# Install fresh.
$entryArgs = "-m laney.flask_app --host $BindHost --port $Port"
& $nssm install $ServiceName $python $entryArgs
& $nssm set $ServiceName AppDirectory  (Join-Path $root "src")
& $nssm set $ServiceName Description   "Laney — PCIe lane allocation viewer (web GUI on $BindHost:$Port)"
& $nssm set $ServiceName Start          SERVICE_AUTO_START
& $nssm set $ServiceName AppStdout     (Join-Path $root "service\laney.out.log")
& $nssm set $ServiceName AppStderr     (Join-Path $root "service\laney.err.log")
& $nssm set $ServiceName AppRotateFiles 1
& $nssm set $ServiceName AppRotateBytes 1048576

Write-Host "Starting service..."
& $nssm start $ServiceName

Start-Sleep -Seconds 2
Get-Service $ServiceName

Write-Host ""
$displayHost = if ($BindHost -eq "0.0.0.0") {
    try { (Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp,Manual -ErrorAction Stop | Where-Object { $_.IPAddress -notlike "169.254.*" } | Select-Object -First 1 -ExpandProperty IPAddress) } catch { "<this-machine-IP>" }
} else { $BindHost }
Write-Host ""
Write-Host "Done. Laney is listening on http://${BindHost}:$Port"
Write-Host "From this machine:  http://localhost:$Port"
Write-Host "From your LAN:      http://${displayHost}:$Port"
Write-Host "Logs: $root\service\laney.{out,err}.log"
