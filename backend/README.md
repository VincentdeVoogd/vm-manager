# VM Manager – backend

Lokale FastAPI-backend bovenop VMware Workstation Pro (vmrest + .vmx + VMware-netwerkconfig).

## Eenmalig: vmrest instellen

```powershell
& "C:\Program Files\VMware\VMware Workstation\vmrest.exe" -C
```

Bewaar dezelfde gebruiker + wachtwoord in Windows Credential Manager (niet in de repo):

```powershell
uv run python -c "import keyring, getpass; keyring.set_password('vm-manager-vmrest', input('gebruiker: '), getpass.getpass('wachtwoord: '))"
```

Zet daarna `VMM_VMREST_USER=<gebruiker>` (of beide via `VMM_VMREST_USER`/`VMM_VMREST_PASSWORD`).

## Starten

```powershell
uv run fastapi dev app/main.py          # echte VMware (vmrest moet draaien)
$env:HYPERVISOR="fake"; uv run fastapi dev app/main.py   # zonder VMware
```

Bij opstart wordt een API-token getoond (of zet zelf `VMM_API_TOKEN`). Elk `/api`-request
heeft `Authorization: Bearer <token>` nodig. Met `VMM_VMREST_AUTOSTART=true` start de backend
vmrest zelf als het nog niet draait.

## Endpoints (mijlpaal 1)

| Endpoint | Inhoud |
|---|---|
| `GET /health` | leeft de backend? (geen token nodig) |
| `GET /api/vms` | lijst VM's met status, CPU, RAM |
| `GET /api/vms/{id}` | detail met adapters, netwerk en IP (+ bron) |
| `GET /api/networks` | Netwerkkaart: netwerken met VM's, subnet, DHCP, internet, waarschuwing |
| `GET /api/host` | hostnaam, OS, fysieke adapters, vmrest bereikbaar? |
| `POST /api/vms/{id}/power` | body `{"action": "...", "gui": false}` → nieuwe status |

Acties (mijlpaal 2): `start`, `shutdown` (netjes, vereist VMware Tools), `poweroff`
(forceer uit), `suspend`, `pause`, `resume`. Met `"gui": true` opent `start` de VM ook in
het Workstation-venster (via vmrun).

- **409** `action_not_allowed`: past niet bij de toestand (bv. starten terwijl hij aan staat),
  of er loopt al een actie op die VM.
- **409** `action_failed`: VMware weigerde (bv. netjes afsluiten zonder Tools), met tip.
- Versleutelde VM's (vTPM): vmrest weigert die; status komt dan uit `vmrun list` (+ `.vmss`
  voor suspend) en acties gaan via vmrun. Het VM-wachtwoord geeft de backend nooit mee.

## Console (mijlpaal 4)

| Endpoint | Inhoud |
|---|---|
| `POST /api/vms/{id}/console/enable` | body `{"confirm": true}`; VNC aan in de `.vmx` |
| `POST /api/vms/{id}/console/disable` | body `{"confirm": true}`; VNC uit |
| `POST /api/vms/{id}/console/session` | eenmalig ticket (30 s) + VNC-wachtwoord |
| `WS /api/vms/{id}/console/ws?ticket=…` | WebSocket ↔ VNC (TCP), voor noVNC |

- `enable`/`disable` alleen als de VM **uit** staat (niet bij suspend) en niet versleuteld is.
  Eerst een backup: `<naam>.vmx.vmm-backup-<datum>-<tijd>` (alleen de `.vmx`, ~4 KB; per VM
  blijven de laatste 5 staan, oudere ruimt de backend op na een geslaagde wijziging). Zet altijd
  `RemoteDisplay.vnc.ip = "127.0.0.1"`: zonder die sleutel luistert VMware op 0.0.0.0 én [::]
  (gemeten met Workstation 26.0.1). Kiest een vrije poort (5901–5999) en een willekeurig wachtwoord
  van 8 tekens (VNC gebruikt er maar 8).
- De WebSocket heeft geen Bearer-token (kan een browser niet meesturen), maar een eenmalig
  ticket gebonden aan de VM, plus een Origin-check (alleen de eigen frontend). De proxy
  verbindt altijd met 127.0.0.1.
- Het VNC-wachtwoord staat leesbaar in de `.vmx` (zo bewaart VMware het zelf); de backend
  geeft het alleen via de API met token, en logt het nooit.

## Snapshots (mijlpaal 5)

| Endpoint | Inhoud |
|---|---|
| `GET /api/vms/{id}/snapshots` | boom (id, naam, datum, ouder, "huidig") + eventueel `pending` |
| `POST /api/vms/{id}/snapshots` | body `{"name": "..."}` → 201 |
| `POST /api/vms/{id}/snapshots/{sid}/revert` | body `{"confirm": true}` |
| `DELETE /api/vms/{id}/snapshots/{sid}?with_children=false` | verwijderen |

- Lezen uit de `.vmsd` (alleen lezen); wijzigen altijd via `vmrun`. vmrun spreekt een
  snapshot aan met zijn pad (`basis/na update`), dus namen zonder `/`, `\` of `"`.
- **Draaiende VM**: VMware neemt een "lazy snapshot". De snapshot staat er na ±1 s, maar het
  geheugen wordt daarna traag weggeschreven (gemeten: 2 GB RAM ≈ 3,5 min) en `vmrun` wacht
  daarop. De backend antwoordt zodra de snapshot in de `.vmsd` staat, met `pending`; vmrun
  loopt op de achtergrond verder en blokkeert zolang andere acties op die VM (409).
  Een fout op de achtergrond komt één keer mee als `background_error`.
- Versleutelde VM's: `supported: false` (vmrun vraagt dan het VM-wachtwoord).

## Klonen en templates (mijlpaal 6)

| Endpoint | Inhoud |
|---|---|
| `POST /api/vms/{id}/clone` | body `{"name": "...", "type": "linked"\|"full", "snapshot_id": "1"}` → 201 + nieuwe VM |
| `PUT /api/vms/{id}/template` | body `{"template": true, "confirm": true}` → template-modus aan/uit |

- Via `vmrun clone`; de kloon komt naast het origineel: `<VM-map>/<naam>/<naam>.vmx`.
  De naam wordt dus een mapnaam: geen `\ / : * ? " < > |`, geen `..`, geen gereserveerde
  Windows-namen (CON, NUL, COM1…), en de map mag nog niet bestaan.
- **Gekoppeld** (linked): heeft een snapshot nodig, duurt < 1 s en neemt weinig plaats (deelt de
  schijf van die snapshot). Die snapshot kan daarna niet meer verwijderd worden zolang de kloon
  bestaat; de backend weigert dat (409) en toont `used_by_clones` per snapshot.
  Verwijder je een kloon, dan laat VMware de link in de `.vmsd` van het origineel staan; de
  backend negeert links naar `.vmx`-bestanden die niet meer bestaan.
  **Volledig** (full): onafhankelijke kopie; zonder snapshot moet de VM uit staan. Kan bij grote
  schijven lang duren (het request wacht tot vmrun klaar is).
- vmrun kopieert de `.vmx`, dus ook VNC-poort en -wachtwoord. Daarom krijgt de kloon meteen een
  eigen poort, een nieuw wachtwoord en `RemoteDisplay.vnc.ip = "127.0.0.1"`. Template-modus
  wordt niet overgenomen.
- vmrun maakt `uuid.bios` leeg; bij de eerste start geeft VMware de kloon zelf een nieuwe UUID en
  een nieuw MAC-adres, zonder vraag (gemeten, WS 26.0.1).
- Registreren via vmrest `POST /vms/registration`; code 147 ("already added") is goed, want
  vmrun zet de kloon meestal zelf al in de bibliotheek.
- Template-modus (`templateVM = "TRUE"` in de `.vmx`): alleen als de VM uit staat, met backup.

## VM verwijderen

`DELETE /api/vms/{id}?confirm=true` → 204. Wist de VM **met al zijn bestanden** (vmrest
`DELETE /vms/{id}`); kan niet ongedaan worden. Alleen als:

- de VM **uit** staat (niet bij suspend of pauze),
- template-modus **uit** staat,
- de VM **niet versleuteld** is,
- **geen gekoppelde kloon** hem nog nodig heeft (`linked_clones` in `GET /api/vms/{id}`).

Anders 409 met de reden. Daarna ruimt de backend onze eigen `.vmx`-backups op en de map, als
die dan leeg is. In de UI kan je pas op "Verwijderen" drukken als aan alles voldaan is en je de
naam van de VM hebt ingetypt.

## Live status (mijlpaal 7)

| Endpoint | Inhoud |
|---|---|
| `POST /api/events/session` | eenmalig ticket (30 s) voor de WebSocket |
| `WS /api/events/ws?ticket=…` | stuurt `{"vms": [...], "error": null}` bij elke wijziging |

- Eén poller in de backend (`StatusMonitor`), niet per browsertab: een ronde over alle VM's
  kost ~0,4 s (gemeten met 18 VM's). Hij draait alleen zolang er een venster verbonden is,
  elke `VMM_STATUS_INTERVAL` seconden (standaard 3), en stuurt alleen als er iets veranderd is.
  Zo zie je ook wat buiten de app gebeurt (bv. een VM starten in Workstation).
- Valt vmrest even weg, dan blijft de laatst bekende lijst staan, met `error`.
- Zelfde beveiliging als de console: ticket (aangevraagd met token) + Origin-check.
  Een ticket van de live status werkt niet voor een console en omgekeerd.

De frontend heeft een **command palette** (Ctrl+K): VM openen, power-acties ("start kali"),
Netwerkkaart. In de VM-console gaat Ctrl+K naar de VM, niet naar de palette.

## IP-sniffer (optioneel): IP's zonder VMware Tools

Zonder Tools kent VMware het IP van een VM alleen als VMware's eigen DHCP het uitdeelde.
Een statisch IP (bv. pfSense op een intern VMnet) blijft dan "onbekend". De **IP-sniffer** is
een kleine Windows-service die met VMware's eigen `vnetsniffer.exe` passief meeluistert op
de VMnets en onthoudt welk MAC-adres welk IP gebruikt. In de UI: bron *gezien op het
netwerk · 3 min geleden*. Komt na Tools, DHCP-lease en mactoip; wint alleen van een
**verlopen** lease als hij daarna een ander IP zag.

`vnetsniffer` werkt alleen als administrator. Daarom draait niet de backend als admin, maar
een aparte service die zo weinig mogelijk kan:

| Maatregel | Waarom |
|---|---|
| Alleen VMnets waar een **draaiende VM** met een verbonden adapter aan hangt, en die in het register (HKLM) staan | geen VM aan = geen vnetsniffer; neemt niets aan van de backend |
| `vnetsniffer.exe` alleen uit de Workstation-map in Program Files | de service start nooit een programma dat een gebruiker kan vervangen |
| Eigen bestanden in `C:\Program Files\VM Manager\ipsniffer` (installer controleert de rechten) | idem, voor de service zelf |
| Alleen MAC-adressen van VMware (00:0c:29, 00:50:56, …) | je thuistoestellen op bridged worden niet bewaard |
| Alleen MAC, IP, tijdstip; nooit pakketinhoud; max. 1024 regels, 1 u bewaard | dataminimalisatie; geen geheugen-DoS via valse ARP |
| IP uit een IP-pakket alleen als het in het subnet van dat VMnet ligt; ARP altijd | verkeer van buitenaf draagt het MAC van de router |
| Pipe `\\.\pipe\vm-manager-ipsniffer`: SYSTEM alles, één gebruiker alleen lezen, geen netwerkclients | geen andere gebruikers, niet via SMB |
| Pipe is alleen-uitgaand: de service leest niets van de client | geen opdrachten = geen aanvalsoppervlak |
| `FILE_FLAG_FIRST_PIPE_INSTANCE` + backend controleert het exe achter de pipe | een ander programma kan zich niet als service voordoen |
| `sc privs`: alleen SeChangeNotify + SeCreateGlobal | minder schade als er toch iets misgaat |
| vnetsniffer op lagere prioriteit | drukke downloads in een VM vertragen je pc minder |
| Welke VM's draaien: elke 10 s de `vmware-vmx.exe`-processen (alleen het echte uit Program Files); hun `.vmx` (laatste argument) lezen: max. 1 MB, alleen `ethernetN.present/startConnected/connectionType/vnet` | een `.vmx` kan de gebruiker wijzigen: die kan de service zo hooguit laten luisteren op een bestaand VMnet. Versleutelde VM's en LAN segments: overgeslagen |
| vnetsniffer in een onzichtbare console (ConPTY via `pywinpty`) | via een gewone pipe buffert vnetsniffer in blokken: op een stil VMnet kwam een ping minutenlang niet door |
| `winpty.PTY` i.p.v. `winpty.PtyProcess` | `PtyProcess` opent intern een TCP-socket op 127.0.0.1 en aanvaardt de eerste verbinding: een ander lokaal programma zou er valse regels in kunnen schuiven |

Installeren (eenmalig; bouwen als gewone gebruiker, installeren als administrator):

```powershell
cd backend
.\ipsniffer\build.ps1                 # → dist\vmm-ipsniffer\
# in een PowerShell "Als administrator uitvoeren":
.\ipsniffer\install-ipsniffer.ps1     # pipe leesbaar voor de aangemelde gebruiker
.\ipsniffer\uninstall-ipsniffer.ps1   # weer weg
```

Werkt het niet met beperkte privileges, installeer dan met `-NoPrivilegeLimit`. Fouten:
Logboeken → Windows-logboeken → Toepassing (bron `VMManagerIpSniffer`). Toestand bekijken
als gewone gebruiker:

```powershell
uv run python -c "from app.services.ip_sniffer import read_pipe; print(read_pipe())"
```

`GET /api/host` geeft `ip_sniffer` (`not_installed`, `running` of `error`, plus `active`: luistert nu mee). Zonder service
werkt alles gewoon, zonder deze bron. Uitzetten in de backend: `VMM_IP_SNIFFER=false`.
Niet ondersteund: LAN segments (hun id staat in je gebruikersprofiel, niet in HKLM) en VM's
met een zelfgekozen MAC buiten de VMware-reeksen.

De backend leest daarnaast de subnets uit het register
(`HKLM\SOFTWARE\VMware, Inc.\VMnetLib\VMnetConfig`): ook VMnets zonder DHCP of host-adapter
(die vmrest niet kent) krijgen zo een subnet.

## Desktop-app (mijlpaal 8)

De desktop-app (`frontend/src-tauri`, Tauri v2) start de backend zelf als **sidecar**:
`vmm-backend.exe --port <vrij> --parent-pid <venster>` met een willekeurig token in
`VMM_API_TOKEN` (environment, niet op de commandline: die is zichtbaar voor elk proces).
De frontend vraagt poort + token op via het Tauri-commando `backend_info`.

| Maatregel | Waarom |
|---|---|
| Alleen `127.0.0.1`, vrije poort per start | niet bereikbaar vanaf het netwerk |
| Nieuw token per start, CORS alleen `http://tauri.localhost` | andere websites/programma's kunnen de API niet gebruiken |
| Job Object met kill-on-close + `--parent-pid` | venster weg (ook crash) = backend en vmrest weg |
| CSP: `connect-src` alleen `127.0.0.1` | de frontend kan nergens anders naartoe praten |
| Geen shell-/bestandsplugins in Tauri | kleinere aanvalsoppervlakte in het venster |

**Eerste start**: `GET /api/setup` zegt of vmrest bereikbaar is en de gegevens kloppen. Zo niet,
dan toont de app een instelscherm; `PUT /api/setup/vmrest` test de gegevens eerst tegen
vmrest en bewaart ze pas daarna in Windows Credential Manager (`vm-manager-vmrest`). Draait
vmrest niet, dan start de backend het zelf (en stopt het weer).
Logs: `%LOCALAPPDATA%\VM Manager\logs\backend.log`.

Bouwen (vanuit de repo-map, geen admin nodig; vereist uv, Node.js, Rust en de VS C++ Build
Tools):

```powershell
.\build-desktop.ps1
```

De installer (`VM Manager_<versie>_x64-setup.exe`) installeert voor de hele pc en vraagt of de
optionele IP-sniffer-service erbij moet.

## Testen

```powershell
uv run pytest
uv run ruff check .
```
