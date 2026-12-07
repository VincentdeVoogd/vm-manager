"""Beveiliging van de lokale API.

Ook al luistert de backend alleen op 127.0.0.1, een website die je in je browser opent
kan nog steeds requests naar localhost sturen. Daarom:
- elk /api-request moet ``Authorization: Bearer <token>`` meesturen (token per opstart);
- CORS staat alleen de eigen frontend toe;
- TrustedHost weigert vreemde Host-headers (bescherming tegen DNS-rebinding).
"""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, Request, WebSocket, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer = HTTPBearer(auto_error=False)


async def require_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    expected: str = request.app.state.api_token
    # compare_digest: constante tijd, geen timing-lek over hoeveel tekens kloppen.
    if credentials is None or not secrets.compare_digest(
        credentials.credentials.encode(), expected.encode()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Ongeldig of ontbrekend API-token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def ws_origin_allowed(websocket: WebSocket) -> bool:
    """Origin-check voor WebSockets: CORS geldt niet voor WebSockets, dus anders kan elke
    website in je browser er een openen naar localhost."""
    allowed: list[str] = websocket.app.state.ws_allowed_origins
    return websocket.headers.get("origin") in allowed
