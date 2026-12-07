#Requires -RunAsAdministrator
# Installeert (of vernieuwt) de VM Manager IP-sniffer als Windows-service.
#
#   cd backend
#   .\ipsniffer\install-ipsniffer.ps1                 # pipe leesbaar voor de aangemelde gebruiker
#   .\ipsniffer\install-ipsniffer.ps1 -User PC\naam   # of voor een andere gebruiker
#
# Wat het doet:
#  1. kopieert dist\vmm-ipsniffer naar "C:\Program Files\VM Manager\ipsniffer" (alleen
#     administrators kunnen daar schrijven, dus niemand kan het programma vervangen);
#  2. maakt de service aan (LocalSystem, automatisch starten, herstart bij een crash);
#  3. beperkt de Windows-privileges van de service tot het minimum;
#  4. bewaart in het register welke gebruiker de pipe mag lezen.

param(
    [string]$User,
    [string]$Source,
    # Alleen als de service met beperkte privileges niet werkt (zie README).
    [switch]$NoPrivilegeLimit
)

$ErrorActionPreference = 'Stop'
$ServiceName = 'VMManagerIpSniffer'
$Target = Join-Path $env:ProgramFiles 'VM Manager\ipsniffer'
$Exe = Join-Path $Target 'vmm-ipsniffer.exe'
if (-not $Source) { $Source = Join-Path (Split-Path -Parent $PSScriptRoot) 'dist\vmm-ipsniffer' }

if (-not (Test-Path (Join-Path $Source 'vmm-ipsniffer.exe'))) {
    throw "Niet gevonden: $Source\vmm-ipsniffer.exe. Eerst .\ipsniffer\build.ps1 draaien."
}

# Wie mag de pipe lezen? Standaard de gebruiker die nu aan het scherm is aangemeld (ook als
# dit venster via UAC met een ander administratoraccount draait).
if (-not $User) { $User = (Get-CimInstance Win32_ComputerSystem).UserName }
if (-not $User) {
    # Terugval 1: eigenaar van het bureaublad (explorer.exe)
    $explorer = Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" | Select-Object -First 1
    if ($explorer) {
        $owner = Invoke-CimMethod -InputObject $explorer -MethodName GetOwner
        if ($owner.User) { $User = "$($owner.Domain)\$($owner.User)" }
    }
}
if (-not $User) {
    # Terugval 2: het account van dit venster (bij UAC met je eigen account is dat jij)
    $User = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
}
$Sid = (New-Object System.Security.Principal.NTAccount($User)).Translate(
    [System.Security.Principal.SecurityIdentifier]).Value
if ($Sid -notmatch '^S-1-5-21(-\d+){4}$') { throw "Geen gewone gebruiker: $User ($Sid)" }
Write-Host "Pipe wordt leesbaar voor $User ($Sid)"

# Oude versie stoppen en verwijderen
$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host 'Bestaande service stoppen...'
    if ($existing.Status -ne 'Stopped') { Stop-Service -Name $ServiceName -Force }
    sc.exe delete $ServiceName | Out-Null
    Start-Sleep -Seconds 2
}

# Bestanden kopiëren
if (Test-Path $Target) { Remove-Item -Recurse -Force $Target }
New-Item -ItemType Directory -Force $Target | Out-Null
Copy-Item -Recurse -Force (Join-Path $Source '*') $Target

# Controle: gewone gebruikers mogen hier niets wijzigen (erft van Program Files).
$writeRights = 'Write|Modify|FullControl|CreateFiles|AppendData|ChangePermissions|TakeOwnership'
$bad = (Get-Acl $Target).Access | Where-Object {
    $_.AccessControlType -eq 'Allow' -and
    $_.IdentityReference -match 'Users|Everyone|Gebruikers|Iedereen|Authenticated' -and
    $_.FileSystemRights -match $writeRights
}
if ($bad) { throw "Onveilige rechten op ${Target}: gewone gebruikers kunnen schrijven." }

# Service aanmaken
New-Service -Name $ServiceName -BinaryPathName "`"$Exe`"" -DisplayName 'VM Manager IP-sniffer' `
    -Description 'Luistert passief mee op de VMware-netwerken en onthoudt welk MAC-adres welk IP gebruikt, voor VM Manager.' `
    -StartupType Automatic | Out-Null

$params = "HKLM:\SYSTEM\CurrentControlSet\Services\$ServiceName\Parameters"
New-Item -Path $params -Force | Out-Null
New-ItemProperty -Path $params -Name AllowedUserSid -Value $Sid -PropertyType String -Force | Out-Null

# Herstarten na een crash (na 1 min), teller na een dag op nul.
sc.exe failure $ServiceName reset= 86400 actions= restart/60000/restart/60000/none/0 | Out-Null

if (-not $NoPrivilegeLimit) {
    # Alleen deze privileges blijven over in het token (ook voor vnetsniffer, dat erft het).
    sc.exe privs $ServiceName SeChangeNotifyPrivilege/SeCreateGlobalPrivilege | Out-Null
}

Start-Service -Name $ServiceName
Start-Sleep -Seconds 3
Get-Service -Name $ServiceName | Format-Table Name, Status, StartType -AutoSize
Write-Host 'Klaar. Fouten staan in Logboeken > Windows-logboeken > Toepassing (bron: VMManagerIpSniffer).'
