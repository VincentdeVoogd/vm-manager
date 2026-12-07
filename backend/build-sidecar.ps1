# Bouwt de backend tot een losse map met vmm-backend.exe (PyInstaller, onedir), voor de
# desktop-app (Tauri neemt de map mee als resource). Geen administratorrechten nodig.
#
#   cd backend
#   .\build-sidecar.ps1

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    uv sync --group helper
    if ($LASTEXITCODE -ne 0) { throw 'uv sync mislukt' }
    # onedir i.p.v. onefile: onefile pakt zich bij elke start uit naar %TEMP% (trager, en een
    # map die andere processen van dezelfde gebruiker kunnen aanpassen voor hij start).
    # --collect-submodules: uvicorn, keyring en onze eigen modules laden delen pas bij gebruik,
    # die ziet PyInstaller anders niet.
    uv run --group helper pyinstaller --noconfirm --clean --onedir `
        --name vmm-backend `
        --paths . `
        --collect-submodules app `
        --collect-submodules uvicorn `
        --collect-submodules keyring `
        --collect-submodules win32ctypes `
        --noconsole `
        --distpath dist --workpath build\pyinstaller --specpath build `
        sidecar.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller mislukt' }
    Write-Host ''
    Write-Host "Klaar: $PSScriptRoot\dist\vmm-backend\vmm-backend.exe"
}
finally {
    Pop-Location
}
