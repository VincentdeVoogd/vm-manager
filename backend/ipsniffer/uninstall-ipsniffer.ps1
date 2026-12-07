#Requires -RunAsAdministrator
# Verwijdert de VM Manager IP-sniffer-service en zijn bestanden. VM Manager werkt daarna
# gewoon verder, zonder de IP-bron "gezien op het netwerk".

$ErrorActionPreference = 'Stop'
$ServiceName = 'VMManagerIpSniffer'
$Target = Join-Path $env:ProgramFiles 'VM Manager\ipsniffer'

$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.Status -ne 'Stopped') { Stop-Service -Name $ServiceName -Force }
    sc.exe delete $ServiceName | Out-Null
    Write-Host 'Service verwijderd.'
}
if (Test-Path $Target) {
    Start-Sleep -Seconds 2
    Remove-Item -Recurse -Force $Target
    Write-Host "Map verwijderd: $Target"
}
$parent = Split-Path -Parent $Target
if ((Test-Path $parent) -and -not (Get-ChildItem $parent)) { Remove-Item $parent }
