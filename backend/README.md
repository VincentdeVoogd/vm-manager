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

## Testen

```powershell
uv run pytest
uv run ruff check .
```
