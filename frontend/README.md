# VM Manager – frontend

SvelteKit 3 (Svelte 5, TypeScript) als statische SPA (`adapter-static`), zodat Tauri de
gebouwde bestanden later rechtstreeks kan laden.

## Eenmalig

```powershell
npm install
Copy-Item .env.example .env.local   # en vul VITE_API_TOKEN in
```

`VITE_API_TOKEN` moet gelijk zijn aan `VMM_API_TOKEN` van de backend. `.env.local` staat in
`.gitignore`.

## Ontwikkelen

Start eerst de backend op poort 8765 (Vite proxy't `/api` daarheen):

```powershell
cd ..\backend; $env:VMM_API_TOKEN="devtoken"; $env:VMM_VMREST_USER="vince"; uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Zonder VMware: zet ook `$env:HYPERVISOR="fake"`. Daarna, in deze map:

```powershell
npm run dev
```

Open http://localhost:5173.

## Controleren

```powershell
npm test          # vitest (format- en API-helpers)
npm run check     # svelte-check (types)
npm run build     # statische build in build/
```

## Structuur

- `src/lib/api.ts`: API-client (token mee, fouten → `ApiError`)
- `src/lib/types.ts`: spiegel van de backendmodellen
- `src/lib/format.ts`: labels, kleuren per netwerktype, knoppen per toestand
- `src/lib/state.svelte.ts`: gedeelde VM-lijst en zoekterm
- `src/routes/machines`: zijbalk + overzicht + VM-detail
- `src/routes/networks`: Netwerkkaart

Imports via `#lib/...` gebruiken de bestandsextensie (`#lib/api.ts`): dat is hoe SvelteKit 3
de Node-subpath-import `#lib/*` instelt.
