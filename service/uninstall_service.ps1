#requires -RunAsAdministrator
[CmdletBinding()]
param([string] $ServiceName = "laney-svc")

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$nssm = Join-Path $here "nssm.exe"

if (-not (Test-Path $nssm)) {
    throw "nssm.exe not found at $nssm."
}

if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) {
    & $nssm stop   $ServiceName confirm | Out-Null
    & $nssm remove $ServiceName confirm
    Write-Host "Removed $ServiceName."
} else {
    Write-Host "$ServiceName is not installed."
}
