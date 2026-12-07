"""VM Manager openen in de gewone webbrowser (vanuit de desktop-app).

Het probleem: de browser moet het API-token kennen, maar het token mag niet in de adresbalk
(dan staat het in je browsergeschiedenis, en het blijft geldig zolang de app draait).

Daarom:
1. de desktop-app vraagt (mét token) ``POST /api/browser/open``;
2. de backend maakt een eenmalige code (60 s geldig) en opent zelf de standaardbrowser op
   ``http://127.0.0.1:<poort>/#login=<code>``. Het deel na ``#`` (fragment) wordt nooit naar
   een server gestuurd, dus het komt ook niet in logs;
3. de pagina in de browser ruilt de code via ``POST /auth/browser-login`` in voor het token
   en haalt de code meteen uit de adresbalk. Een gebruikte of verlopen code werkt niet meer.
"""

from __future__ import annotations

import logging
import webbrowser
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

CODE_SCOPE = "browser-login"  # TicketStore koppelt een ticket aan een "doel"

router = APIRouter(prefix="/browser", tags=["browser"])  # onder /api, dus mét token
public_router = APIRouter(prefix="/auth", tags=["browser"])  # zonder token


class OpenRequest(BaseModel):
    # Alleen een pagina van de app zelf (bv. /machines/ABC), nooit een andere site.
    path: str = Field(default="/", pattern=r"^/[A-Za-z0-9/_-]{0,200}$")


class BrowserLogin(BaseModel):
    code: str = Field(min_length=20, max_length=100)


class BrowserToken(BaseModel):
    token: str


def default_opener(url: str) -> None:
    # webbrowser gebruikt op Windows os.startfile: geen shell, en de URL maken we zelf.
    if not webbrowser.open(url):
        raise OSError("Geen standaardbrowser gevonden")


@router.post("/open", status_code=status.HTTP_204_NO_CONTENT)
async def open_in_browser(request: Request, body: OpenRequest | None = None) -> Response:
    origin: str | None = request.app.state.public_origin
    if origin is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Openen in de browser kan alleen vanuit de desktop-app.",
        )
    code = request.app.state.login_codes.issue(CODE_SCOPE)
    opener: Callable[[str], None] = request.app.state.open_url
    try:
        path = body.path if body else "/"
        opener(f"{origin}{path}#login={code}")
    except OSError as exc:
        log.warning("Browser openen mislukt: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Kon de standaardbrowser niet openen.",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@public_router.post("/browser-login")
async def browser_login(body: BrowserLogin, request: Request) -> BrowserToken:
    if not request.app.state.login_codes.redeem(body.code, CODE_SCOPE):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Deze link is verlopen of al gebruikt. Open opnieuw vanuit de desktop-app.",
        )
    return BrowserToken(token=request.app.state.api_token)
