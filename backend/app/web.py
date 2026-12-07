"""De gebouwde frontend serveren, zodat VM Manager ook in een gewone browser werkt.

Alleen actief als ``VMM_STATIC_DIR`` gezet is (de desktop-app doet dat). In dev serveert Vite
de frontend en blijft dit uit.

De frontend is een SPA (SvelteKit, static adapter met ``fallback: index.html``): een pad als
``/machines/ABC`` bestaat niet als bestand, dus dan geven we index.html terug en kiest de
router in de browser de pagina. Paden onder /api, /auth en /health nooit: die horen bij de API.
"""

from __future__ import annotations

from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

API_PREFIXES = ("api/", "auth/", "health")

SECURITY_HEADERS = {
    # Niet in een iframe van een andere site (clickjacking).
    "Content-Security-Policy": "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class SpaFiles(StaticFiles):
    """StaticFiles (beschermt al tegen path traversal) + index.html als fallback."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or path.replace("\\", "/").startswith(API_PREFIXES):
                raise
            response = await super().get_response("index.html", scope)
        if path in ("", ".", "index.html") or not Path(path).suffix:
            # index.html nooit cachen: na een update moet de nieuwe versie geladen worden.
            response.headers["Cache-Control"] = "no-cache"
        response.headers.update(SECURITY_HEADERS)
        return response


def spa_files(directory: Path) -> SpaFiles:
    if not (directory / "index.html").is_file():
        raise RuntimeError(f"Geen index.html in {directory}")
    return SpaFiles(directory=directory, html=True)
