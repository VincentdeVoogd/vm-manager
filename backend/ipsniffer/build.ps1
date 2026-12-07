# Bouwt de IP-sniffer-service tot een losse map met vmm-ipsniffer.exe (PyInstaller, onedir).
# Geen administratorrechten nodig. Daarna: install-ipsniffer.ps1 als administrator.
#
#   cd backend
#   .\ipsniffer\build.ps1

$ErrorActionPreference = 'Stop'
$backend = Split-Path -Parent $PSScriptRoot
Push-Location $backend
try {
    uv sync --group helper
    if ($LASTEXITCODE -ne 0) { throw 'uv sync mislukt' }
    # pywinpty heeft OpenConsole.exe naast conpty.dll nodig. PyInstaller neemt dat .exe niet
    # vanzelf mee; zonder valt ConPTY terug op conhost.exe en stoppen de processen meteen
    # (0xC000013A, gemeten).
    $winptyDir = uv run --group helper python -c "import os, winpty; print(os.path.dirname(winpty.__file__))"
    if ($LASTEXITCODE -ne 0) { throw 'pywinpty niet gevonden' }
    $openConsole = Join-Path $winptyDir.Trim() 'OpenConsole.exe'
    if (-not (Test-Path $openConsole)) { throw "Niet gevonden: $openConsole" }
    # onedir i.p.v. onefile: geen uitpakken naar een tijdelijke map bij elke start.
    uv run --group helper pyinstaller --noconfirm --clean --onedir `
        --name vmm-ipsniffer `
        --paths . `
        --hidden-import win32timezone `
        --add-binary "$openConsole;winpty" `
        --distpath dist --workpath build\pyinstaller --specpath build `
        ipsniffer\service.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller mislukt' }
    Write-Host ''
    Write-Host "Klaar: $backend\dist\vmm-ipsniffer\vmm-ipsniffer.exe"
    Write-Host 'Installeer nu als administrator:  .\ipsniffer\install-ipsniffer.ps1'
}
finally {
    Pop-Location
}
