"""Topologie: zelf getekende verbindingen tussen VM's (de rest komt uit /api/networks)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, Response, status

from app.services.topology_links import LinkError, TopologyLink, TopologyLinkIn, TopologyLinkStore

router = APIRouter(prefix="/topology", tags=["topology"])


def _store(request: Request) -> TopologyLinkStore:
    return request.app.state.topology_links


@router.get("/links")
async def list_links(request: Request) -> list[TopologyLink]:
    return _store(request).list()


@router.post("/links", status_code=status.HTTP_201_CREATED)
async def add_link(body: TopologyLinkIn, request: Request) -> TopologyLink:
    try:
        return _store(request).add(body)
    except LinkError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.delete("/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_link(
    link_id: Annotated[str, Path(pattern=r"^[0-9a-f]{12}$")], request: Request
) -> Response:
    if not _store(request).remove(link_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verbinding niet gevonden")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
