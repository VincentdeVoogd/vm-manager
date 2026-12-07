# CLAUDE.md — VM Manager

## Wat is dit project?

Een eigen app met een **betere interface voor VMware Workstation Pro op Windows**.
We schrijven géén eigen hypervisor: VMware Workstation blijft de motor die de VM's draait.
Deze app is een nieuwe beheerlaag (lokale backend) + een moderne interface erbovenop.
De bestaande VM's van Vincent (lokale `.vmx`/`.vmdk`-images) moeten gewoon blijven werken.

Eigenaar: Vincent (student Cybersecurity, AP Hogeschool). Communiceer in het **Nederlands**.
Leg keuzes kort uit, want het is ook een leerproject.

Platform: **Windows 10/11**, VMware Workstation Pro 17+ (gratis voor persoonlijk gebruik).
Alles draait lokaal op de pc van de gebruiker.

## Waarom? (de problemen die we oplossen)

1. **Netwerkoverzicht in VMware is onduidelijk.** Je ziet niet in één oogopslag welke VM aan
   welk netwerk hangt, met welk IP, en of dat netwerk internet heeft.
   → **Netwerkkaart**: één kolom per VMnet (bridged/VMnet0, host-only/VMnet1, NAT/VMnet8,
   custom VMnets en LAN segments) met subnet, DHCP, internettoegang en alle VM's met hun IP.
   Waarschuwing als een VM via bridged zichtbaar is op het thuisnetwerk.
2. **Schaling (zeker op Windows/HiDPI) is onhandig.**
   → Eigen console met schaalknop: *Passend*, *100%*, *125%*, *150%*.
3. **Telkens Ctrl+Alt om de muis vrij te krijgen.**
   → Eigen console via **VNC**: VNC gebruikt een absolute muis, dus geen "muis vangen".
   Schakelaar "Muis automatisch vrijgeven". Ctrl+Alt+Del, Win-toets e.d. via een menu.
4. **VMware Tools installeren in veel VM's is lastig / lukt soms niet.**
   → De app moet ook **zonder VMware Tools** zo goed mogelijk werken (zie "IP-adressen" en
   "Console"). Tonen per VM of Tools actief is, zonder dat het een vereiste wordt.

## Ontwerp

Visueel ontwerp: https://claude.ai/artifact/MvTft9HkNXDNJq6iZqfksv
- **VM-console**: links zijbalk met VM's (gegroepeerd, met status), bovenaan zoekbalk met
  command palette (Ctrl+K), midden de console met schaal-/muisbalk, rechts "Netwerk van deze VM"
  (adapters, IP, welke VM's op hetzelfde netwerk) en laatste snapshots.
- **Netwerkkaart**: host-balk (fysieke adapter) bovenaan, daaronder kolommen per netwerk.

Stijl: lichte interface, donkere console, font Inter (+ JetBrains Mono voor IP's), één blauwe
accentkleur (#1d4ed8). Kleur per netwerktype: intern/custom paars, NAT cyaan, host-only oranje,
bridged roze. Toegankelijk: echte `<button>`/`<label>`, contrast ≥ 4.5:1.

## Architectuur

```
[Frontend (TS) in browser, later Tauri-venster]
        │ HTTP + WebSocket (alleen 127.0.0.1)
[Python backend (FastAPI)]
   ├── vmrest  (REST API van Workstation, http://127.0.0.1:8697/api)
   ├── vmrun   (CLI van Workstation: snapshots, guest-info, clone)
   ├── .vmx-bestanden lezen/schrijven (config, VNC aanzetten)
   ├── VMware-netwerkconfig lezen (C:\ProgramData\VMware\...)
   └── websockify-proxy: VNC (TCP) → WebSocket voor noVNC in de frontend
        │
[VMware Workstation Pro → VM's]
```

- **Backend**: Python 3.12+, **FastAPI**, **httpx** (voor vmrest), Pydantic voor modellen.
  Projectbeheer met **uv** (`uv init`, `uv add`, `uv run`).
- **Frontend**: TypeScript + **Svelte (SvelteKit, static adapter)** of React + Vite.
  Console met **noVNC**.
- **Desktop-app (latere mijlpaal)**: **Tauri**-venster rond de frontend; de Python-backend
  wordt meegeleverd als sidecar (gebundeld met PyInstaller) en door Tauri gestart.

### VMware-interfaces: wat gebruiken we waarvoor?

| Taak | Bron |
|---|---|
| Lijst VM's, VM-info, CPU/RAM | vmrest `GET /vms`, `GET /vms/{id}` |
| Aan/uit/pauze/suspend | vmrest `PUT /vms/{id}/power` (body: `on`, `off`, `shutdown`, `suspend`, `pause`, `unpause`) |
| Netwerkadapters van een VM | vmrest `GET /vms/{id}/nic` (+ `.vmx` als fallback) |
| Netwerken (VMnets) | vmrest `GET /vmnet`, `GET /vmnet/{vmnet}/mactoip`, portforwards |
| Subnets/DHCP-config | `C:\ProgramData\VMware\vmnetdhcp.conf`, `vmnetnat.conf` (alleen lezen) |
| Snapshots | **vmrun** (`snapshot`, `listSnapshots`, `revertToSnapshot`, `deleteSnapshot`) — vmrest heeft hier geen endpoints voor |
| Clonen | vmrun `clone` of vmrest `POST /vms` |
| IP van de gast | zie "IP-adressen" |

vmrest is enkel in **Workstation Pro**. Eenmalig instellen: `vmrest.exe -C` (gebruiker +
wachtwoord), daarna `vmrest.exe` starten. De backend controleert bij opstart of vmrest bereikbaar
is en kan het zelf starten als subprocess. Paden (`vmrest.exe`, `vmrun.exe`) uit config, met als
standaard `C:\Program Files (x86)\VMware\VMware Workstation\`. **Controleer exacte endpoints en
velden tegen de API Explorer van de geïnstalleerde versie** (vmrest serveert die zelf).

### IP-adressen (ook zonder VMware Tools)

Probeer in deze volgorde en toon de bron in de UI:
1. vmrest `GET /vms/{id}/ip` / `nicips` (vereist VMware Tools).
2. MAC-adres van de adapter koppelen aan de DHCP-leases van VMware:
   `C:\ProgramData\VMware\vmnetdhcp.leases` (NAT en host-only).
3. Statische koppelingen uit `GET /vmnet/{vmnet}/mactoip`.
4. Anders: "onbekend" (bv. bridged zonder Tools, of statisch IP in de gast).

### Console (de kern van de betere UX)

- Per VM de ingebouwde **VNC-server van Workstation** aanzetten in de `.vmx`
  (`RemoteDisplay.vnc.enabled = "TRUE"`, `RemoteDisplay.vnc.port = "59xx"`, wachtwoord via de
  daarvoor bedoelde instelling). Alleen wijzigen terwijl de VM uit staat, en altijd eerst een
  **backup** van de `.vmx` maken. Controleer de exacte sleutels in de VMware-documentatie.
- Backend kiest een vrije poort per VM, bindt alleen op `127.0.0.1`, en proxy't via
  websockify naar de frontend. noVNC toont het beeld.
- Schaling: noVNC `scaleViewport` (Passend) of vaste schaal. Met Tools kan de gastresolutie
  ook mee veranderen; zonder Tools blijft de resolutie vast en schalen we alleen het beeld.
- Toetsenbord: invoer alleen naar de VM als het consolevenster focus heeft; geen grab.
- Fallback als VNC niet beschikbaar is: knop "Open in VMware" (`vmrun start <vmx> gui`).

## Mappenstructuur (voorstel)

```
vm-manager/
├── CLAUDE.md
├── backend/
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py              # FastAPI-app, routers koppelen
│   │   ├── config.py            # instellingen (paden, vmrest-URL, credentials uit env)
│   │   ├── models.py            # Pydantic: VM, Network, Adapter, Snapshot, HostInfo
│   │   ├── hypervisor/
│   │   │   ├── base.py          # abstracte HypervisorBackend (Strategy-patroon)
│   │   │   ├── vmware/
│   │   │   │   ├── backend.py   # VMwareBackend: combineert onderstaande
│   │   │   │   ├── vmrest.py    # httpx-client voor vmrest
│   │   │   │   ├── vmrun.py     # wrapper rond vmrun.exe (subprocess, args als lijst)
│   │   │   │   ├── vmx.py       # .vmx parsen/schrijven (key = "value"), met backup
│   │   │   │   └── netconfig.py # vmnetdhcp.conf / leases lezen
│   │   │   └── fake_backend.py  # in-memory nep-data voor tests en frontend-werk
│   │   ├── routers/             # vms.py, networks.py, snapshots.py, console.py, host.py
│   │   └── services/            # IP-resolutie, VNC-poortbeheer, websockify
│   └── tests/                   # met voorbeeld-.vmx en -lease-bestanden als fixtures
└── frontend/
    └── src/ (routes: /machines, /machines/[id], /networks)
```

**Ontwerpprincipe**: routers kennen alleen de abstracte `HypervisorBackend`. Implementaties:
`VMwareBackend` (echt) en `FakeBackend` (tests/ontwikkeling zonder VMware). Later kan er een
`HyperVBackend` bij, zonder de rest te wijzigen.

## Mijlpalen

1. **Verbinding + lezen**: vmrest-client, `GET /api/vms`, `GET /api/vms/{id}` met adapters,
   `GET /api/networks` met VM's per netwerk en IP-resolutie (met bron), `GET /api/host`.
2. **Acties**: start, afsluiten (netjes), forceer uit, pauze/hervat, suspend.
3. **Frontend v1**: zijbalk, VM-detail, Netwerkkaart volgens het ontwerp. Eerst tegen
   `FakeBackend`, dan tegen VMware.
4. **Console**: VNC aanzetten per VM (met bevestiging + `.vmx`-backup), websockify, noVNC,
   schaalknop, menu met toetscombinaties.
5. **Snapshots** via vmrun: tijdlijn, aanmaken, terugzetten, verwijderen.
6. **Klonen / templates**: VM klonen uit een basis-VM (waar VMware Tools al in zit).
7. **Command palette (Ctrl+K)** en live status (polling of WebSocket).
8. **Desktop-app**: Tauri + backend als sidecar, één installer.

Werk mijlpaal per mijlpaal; elke mijlpaal levert iets werkends en getests op.

## Ontwikkelen en testen

- Backend starten: `uv run fastapi dev app/main.py` (luistert op 127.0.0.1).
- Zonder VMware: `HYPERVISOR=fake`.
- Tests: `pytest` + FastAPI `TestClient`; vmrest mocken met `respx`; vmrun-wrapper testen
  met een nep-executable of door `subprocess.run` te mocken. Parsers testen met fixtures.
- Linting/formatting: `ruff`. Type hints overal.
- Let op Windows: paden met `pathlib`, `.vmx` is UTF-8, sommige VMware-bestanden zijn in
  `C:\ProgramData` en vereisen leesrechten (niet schrijven zonder expliciete vraag).

## Code-afspraken

- Python: OOP waar het past, type hints, Pydantic voor alle API-in- en output.
  Geen ruwe vmrest-JSON doorgeven aan de frontend; altijd eigen modellen.
- Fouten van vmrest/vmrun omzetten naar nette HTTP-fouten (404, 409, 502 als vmrest niet draait).
- Nooit een `.vmx` wijzigen terwijl de VM aan staat; altijd backup vóór wijzigen.
- Commentaar en commit-berichten mogen in het Nederlands. Kleine, gerichte commits.

## Beveiliging (cybersecurity-project, dus serieus nemen)

- Backend en VNC-poorten **alleen op 127.0.0.1**, nooit op 0.0.0.0.
- Lokale API toch beveiligen: willekeurig token bij opstart, frontend stuurt het mee
  (voorkomt dat een willekeurige website in de browser de API aanspreekt). CORS strikt.
- vmrest-credentials en VNC-wachtwoorden uit environment of Windows Credential Manager
  (`keyring`), nooit in de repo of in logs.
- `vmrun` altijd via `subprocess.run([...])` met een argumentenlijst, nooit `shell=True`.
- Valideer alle input (VM-id's, paden, namen); geen path traversal, alleen `.vmx`-bestanden
  die vmrest zelf teruggeeft.
