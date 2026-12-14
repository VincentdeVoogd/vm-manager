# VM Manager

Een betere interface voor **VMware Workstation Pro** op Windows.

VM Manager is géén eigen hypervisor: VMware Workstation blijft de VM's draaien. Deze app is
een nieuwe beheerlaag (een lokale backend) met een moderne interface erbovenop. Je bestaande
VM's (`.vmx`/`.vmdk`) blijven gewoon werken, ook in VMware zelf.

![Overzicht van de machines](docs/screenshots/machines.jpg)

## Waarom?

| Probleem in VMware | Oplossing in VM Manager |
|---|---|
| Je ziet niet in één oogopslag welke VM aan welk netwerk hangt, met welk IP | **Netwerkkaart** en **Topologie**: per VMnet het subnet, DHCP, internettoegang en alle VM's met hun IP |
| Telkens Ctrl+Alt om de muis vrij te krijgen | Eigen **console via VNC**: absolute muis, niets wordt "gevangen" |
| Schaling op HiDPI-schermen is onhandig | Schaalknop in de console: *Passend*, *100%*, *150%* |
| VMware Tools installeren lukt niet altijd | Werkt zo goed mogelijk **zonder Tools**: IP-adressen via DHCP-leases en een passieve sniffer, plakken door te typen |

## Functies

- **Machines**: VM's per status in de zijbalk, starten, netjes afsluiten, forceer uit,
  pauzeren, suspend, en **Alles uit** voor alle draaiende VM's in één keer.
- **Console** (noVNC, rechtstreeks in de app):
  - toetsenbord in *fysieke* modus (werkt ook met AZERTY) of in *tekens*-modus;
  - menu voor Ctrl+Alt+Del, de Windows-toets en andere toetscombinaties;
  - **plakken zonder VMware Tools**: de tekst wordt als toetsaanslagen getypt;
  - **Gast instellen**: toetsenbord op Belgisch zetten, VMware Tools installeren;
  - tot **4 VM's naast elkaar**: sleep een VM uit de zijbalk naar het scherm.
- **Netwerkkaart**: één kolom per netwerk (bridged, host-only, NAT, custom VMnets en LAN
  segments), met een waarschuwing als een VM via bridged zichtbaar is op je thuisnetwerk.
- **Topologie**: netwerken en VM's als tekening, met verbindingen die je zelf kunt tekenen
  (bv. een tunnel tussen twee firewalls).
- **IP-adressen met bron**: via VMware Tools, DHCP-leases van VMware, statische koppelingen
  of de optionele **IP-sniffer** (een Windows-service die passief meeluistert op de VMnets).
- **Instellingen**: vCPU, geheugen, netwerkadapters en ISO. Het netwerk wisselen kan ook
  terwijl de VM draait.
- **Snapshots** (tijdlijn, maken, terugzetten, verwijderen) en **klonen/templates**.
- **Command palette** (Ctrl+K) en **live status** via een WebSocket.
- **Desktop-app** (Tauri) met één installer; de backend draait als sidecar.

| Netwerkkaart | Topologie |
|---|---|
| ![Netwerkkaart](docs/screenshots/netwerkkaart.png) | ![Topologie](docs/screenshots/topologie.png) |

*De screenshots zijn gemaakt met de nep-backend (`HYPERVISOR=fake`).*

## Architectuur

```
[Frontend: SvelteKit (TypeScript) in een Tauri-venster of browser]
        │ HTTP + WebSocket (alleen 127.0.0.1, met API-token)
[Backend: Python (FastAPI)]
   ├── vmrest  (REST API van Workstation Pro)
   ├── vmrun   (snapshots, klonen, gastinfo)
   ├── .vmx-bestanden lezen/schrijven (altijd met backup)
   ├── VMware-netwerkconfig en DHCP-leases lezen
   └── WebSocket → VNC-proxy voor de console
        │
[VMware Workstation Pro → VM's]
```

De routers van de backend kennen alleen een abstracte `HypervisorBackend`. Er zijn twee
implementaties: `VMwareBackend` (echt) en `FakeBackend` (voor tests en voor ontwikkelen
zonder VMware).

## Vereisten

- Windows 10/11
- VMware Workstation Pro 17+ (gratis voor persoonlijk gebruik), met **vmrest** ingesteld
- Ontwikkelen: [uv](https://docs.astral.sh/uv/) (Python 3.12+) en Node.js
- Desktop-app bouwen: daarnaast Rust (rustup) en de Visual Studio C++ Build Tools

## Aan de slag

**1. vmrest instellen (eenmalig)**

```powershell
& "C:\Program Files\VMware\VMware Workstation\vmrest.exe" -C
```

Kies een gebruiker en wachtwoord. Dezelfde gegevens vul je bij de eerste start in de app in;
ze worden bewaard in Windows Credential Manager, nooit in een bestand.

**2. Backend**

```powershell
cd backend
uv sync
$env:VMM_API_TOKEN = "kies-een-token"; $env:VMM_VMREST_AUTOSTART = "true"
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Zonder VMware: zet ook `$env:HYPERVISOR = "fake"`.

**3. Frontend**

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local   # zet VITE_API_TOKEN gelijk aan VMM_API_TOKEN
npm run dev
```

Open http://localhost:5173.

**Desktop-app met installer bouwen**

```powershell
.\build-desktop.ps1
```

Meer details staan in [backend/README.md](backend/README.md) en
[frontend/README.md](frontend/README.md).

## Testen

```powershell
cd backend;  uv run pytest; uv run ruff check
cd frontend; npm test; npm run check
```

## Beveiliging

Dit is een cybersecurityproject, dus de app is bewust streng:

- Backend en VNC luisteren **alleen op 127.0.0.1**, nooit op 0.0.0.0.
- Elke API-aanvraag vraagt een **willekeurig token**; CORS en de Origin van WebSockets worden
  gecontroleerd. Zo kan een willekeurige website in je browser de API niet aanspreken.
- De console-WebSocket gebruikt **eenmalige tickets** (30 s geldig).
- vmrest-gegevens en VNC-wachtwoorden staan in **Windows Credential Manager**, nooit in de
  repo of in logs.
- `vmrun` draait altijd met een argumentenlijst (`subprocess.run([...])`), nooit via een shell.
- Een `.vmx` wordt nooit gewijzigd terwijl de VM draait, en er komt **altijd eerst een
  backup** (de 5 nieuwste blijven bewaard).
- Alle invoer (VM-id's, paden, namen) wordt gevalideerd; alleen `.vmx`-bestanden die vmrest
  zelf teruggeeft worden gebruikt.

## Status

Een persoonlijk leerproject, in actieve ontwikkeling. Gebruik op eigen risico en maak
snapshots van VM's die je belangrijk vindt.
