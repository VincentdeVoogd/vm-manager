# Bouwt de volledige desktop-app met installer (geen administratorrechten nodig):
#   1. backend      -> backend\dist\vmm-backend\     (PyInstaller)
#   2. IP-sniffer   -> backend\dist\vmm-ipsniffer\   (PyInstaller)
#   3. frontend + Tauri-venster + NSIS-installer
#
#   .\build-desktop.ps1
#
# Resultaat: frontend\src-tauri\target\release\bundle\nsis\VM Manager_<versie>_x64-setup.exe
# Vereist: uv, Node.js, Rust (rustup) en de Visual Studio C++ Build Tools.

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

foreach ($tool in 'uv', 'npm', 'cargo') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool niet gevonden in PATH" }
}

& (Join-Path $root 'backend\build-sidecar.ps1')
& (Join-Path $root 'backend\ipsniffer\build.ps1')

Push-Location (Join-Path $root 'frontend')
try {
    npm ci
    if ($LASTEXITCODE -ne 0) { throw 'npm ci mislukt' }
    npm run tauri build
    if ($LASTEXITCODE -ne 0) { throw 'tauri build mislukt' }
}
finally {
    Pop-Location
}
Get-ChildItem (Join-Path $root 'frontend\src-tauri\target\release\bundle\nsis\*.exe') |
    ForEach-Object { Write-Host "`nInstaller: $($_.FullName)" }
