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

## Testen

```powershell
uv run pytest
uv run ruff check .
```
