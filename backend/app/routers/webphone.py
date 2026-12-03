"""Webphone no navegador: configuração SIP do usuário e túnel WebSocket até o Asterisk."""
import asyncio
import logging

import websockets
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal, get_db
from ..models import Extension, Intercom, Tenant, User
from ..security import get_current_user, ip_allowed, user_from_token

log = logging.getLogger("pabx.webphone")
router = APIRouter(prefix="/webphone", tags=["webphone"])


@router.get("/config")
def webphone_config(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Credenciais do ramal web do usuário (o gêmeo WebRTC do ramal vinculado em Usuários)."""
    ext = db.get(Extension, user.extension_id) if user.extension_id else None
    if not ext or not ext.active:
        raise HTTPException(404, "Vincule um ramal ao seu usuário (Usuários > Editar > Ramal) para usar o webphone")
    tenant = db.get(Tenant, ext.tenant_id)
    intercoms = db.scalars(select(Intercom).where(Intercom.tenant_id == tenant.id, Intercom.active.is_(True))).all()
    return {
        "username": f"{tenant.slug}_{ext.number}w",
        "password": ext.secret,
        "number": ext.number,
        "display_name": ext.name,
        "domain": get_settings().sip_public_host or "pabx",
        "ws_path": "/api/webphone/ws",
        "intercoms": [{"number": i.number, "name": i.name, "door_code": i.door_code or ""} for i in intercoms],
    }


@router.websocket("/ws")
async def sip_websocket(ws: WebSocket, token: str = ""):
    """Repassa SIP sobre WebSocket entre o navegador e o Asterisk (mesma porta/certificado do painel)."""
    if not ip_allowed(ws.client.host if ws.client else None):
        await ws.close(code=1008)
        return
    with SessionLocal() as db:
        if not user_from_token(token, db):
            await ws.close(code=1008)
            return
    await ws.accept(subprotocol="sip")
    try:
        upstream = await websockets.connect(get_settings().asterisk_ws_url, subprotocols=["sip"], open_timeout=5)
    except (OSError, websockets.WebSocketException) as exc:
        log.warning("Asterisk WebSocket indisponível: %s", exc)
        await ws.close(code=1011)
        return

    async def browser_to_asterisk():
        while True:
            await upstream.send(await ws.receive_text())

    async def asterisk_to_browser():
        async for msg in upstream:
            await ws.send_text(msg if isinstance(msg, str) else msg.decode())

    tasks = [asyncio.create_task(browser_to_asterisk()), asyncio.create_task(asterisk_to_browser())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
        await upstream.close()
        try:
            await ws.close()
        except RuntimeError:
            pass
