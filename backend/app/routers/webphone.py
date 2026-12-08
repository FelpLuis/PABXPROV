"""Webphone no navegador: configuração SIP do usuário e túnel WebSocket até o Asterisk."""
import asyncio
import logging
import re
from typing import Literal

import websockets
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..asterisk.ami import get_ami
from ..asterisk.service import CALL_DIGITS, apply_config_sync
from ..config import get_settings
from ..db import SessionLocal, get_db
from ..models import CallRecord, Extension, Intercom, SipGateway, Tenant, User
from .calls import agent_channel_prefixes
from ..security import generate_secret, get_current_user, ip_allowed, user_from_token

log = logging.getLogger("pabx.webphone")
router = APIRouter(prefix="/webphone", tags=["webphone"])


def _user_extension(user: User, db: Session) -> tuple[Extension, Tenant]:
    ext = db.get(Extension, user.extension_id) if user.extension_id else None
    if not ext or not ext.active:
        raise HTTPException(404, "Vincule um ramal ao seu usuário (Usuários > Editar > Ramal) para usar o webphone")
    return ext, db.get(Tenant, ext.tenant_id)


@router.get("/config")
def webphone_config(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Credenciais do ramal web do usuário (o gêmeo WebRTC do ramal vinculado em Usuários)."""
    ext, tenant = _user_extension(user, db)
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


SIP_ID = r"^[A-Za-z0-9_.+*#-]+$"


class GatewayIn(BaseModel):
    host: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(5060, ge=1, le=65535)
    transport: Literal["udp", "tcp"] = "udp"
    username: str = Field(min_length=1, max_length=80, pattern=SIP_ID)
    auth_username: str | None = Field(None, max_length=80, pattern=r"^[A-Za-z0-9_.+*#-]*$")
    password: str = Field("", max_length=120, pattern=r"^[^\r\n]*$")  # vazio = manter a atual
    display_name: str | None = Field(None, max_length=80)


def _gateway_out(gw: SipGateway, db: Session) -> dict:
    """Dados da conta externa (sem a senha dela) + credenciais do endpoint WebRTC do próprio usuário."""
    status = "desconhecido"
    ami = get_ami()
    if ami and ami.connected:
        try:
            out = ami.run_sync(ami.command(f"pjsip show registration {gw.endpoint}"), timeout=3)
            m = re.search(r"\b(Registered|Unregistered|Rejected|Stopped)\b", out or "")
            status = {"Registered": "registrado", "Rejected": "recusado (usuário/senha)", "Unregistered": "não registrado",
                      "Stopped": "parado"}.get(m.group(1), "desconhecido") if m else "aguardando"
        except Exception:  # noqa: BLE001 - status é só informativo
            pass
    return {
        "host": gw.host, "port": gw.port, "transport": gw.transport, "username": gw.username,
        "auth_username": gw.auth_username or "", "display_name": gw.display_name or "", "status": status,
        "sip_username": gw.endpoint + "w", "sip_password": gw.secret,
        "domain": get_settings().sip_public_host or "pabx", "ws_path": "/api/webphone/ws",
        # porteiros da empresa: tocam neste webphone (pelo ramal UPDOWN do usuário) e têm o botão Abrir porta
        "intercoms": [{"number": i.number, "name": i.name, "door_code": i.door_code or ""} for i in
                      db.scalars(select(Intercom).where(Intercom.tenant_id == gw.tenant_id, Intercom.active.is_(True)))],
    }


def _my_gateway(user: User, db: Session) -> SipGateway | None:
    return db.scalar(select(SipGateway).where(SipGateway.user_id == user.id))


@router.get("/gateway")
def get_gateway(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Conta de outro PABX sem WebSocket usada pelo webphone deste usuário (ou null)."""
    gw = _my_gateway(user, db)
    return _gateway_out(gw, db) if gw else None


@router.put("/gateway")
def save_gateway(data: GatewayIn, background: BackgroundTasks, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Como no MicroSIP/3CX: só domínio, usuário e senha. O servidor registra a conta e faz a ponte com o webphone."""
    tenant_id = user.tenant_id or (db.get(Extension, user.extension_id).tenant_id if user.extension_id else None)
    if not tenant_id:
        raise HTTPException(400, "Usuário sem empresa: entre com um usuário de empresa para usar outro PABX")
    gw = _my_gateway(user, db)
    if not gw and not data.password:
        raise HTTPException(400, "Informe a senha da conta SIP")
    if not gw:
        gw = SipGateway(user_id=user.id, tenant_id=tenant_id, secret=generate_secret(24))
        db.add(gw)
    values = data.model_dump()
    if password := values.pop("password"):
        gw.password = password
    for k, v in values.items():
        setattr(gw, k, v)
    db.commit()
    background.add_task(apply_config_sync)
    return _gateway_out(gw, db)


@router.delete("/gateway", status_code=204)
def delete_gateway(background: BackgroundTasks, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    gw = _my_gateway(user, db)
    if gw:
        db.delete(gw)
        db.commit()
        background.add_task(apply_config_sync)


@router.get("/digits/{linkedid}")
def call_digits(linkedid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Teclas que o outro lado digitou nesta chamada desde a URA (sem as do próprio usuário)."""
    ext, tenant = _user_extension(user, db)
    entry = CALL_DIGITS.get(linkedid)
    if not entry or entry["tenant"] != tenant.slug:
        return {"digits": []}
    own = tuple(p for p in agent_channel_prefixes(tenant, ext) if p.startswith("PJSIP/"))
    return {"digits": [i["digit"] for i in entry["items"] if not i["channel"].startswith(own)]}


@router.get("/history")
def call_history(limit: int = 50, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Últimas ligações do ramal do usuário (aparelho, webphone e filas), do registro de chamadas."""
    ext, tenant = _user_extension(user, db)
    prefixes = agent_channel_prefixes(tenant, ext)
    q = (
        select(CallRecord)
        .where(CallRecord.tenant_id == tenant.id)
        .where(or_(*[c.like(f"{p}%") for p in prefixes for c in (CallRecord.channel, CallRecord.dstchannel)]))
        .order_by(CallRecord.start.desc(), CallRecord.id.desc())
        .limit(min(max(limit, 1), 200))
    )
    items = []
    for r in db.scalars(q):
        outgoing = (r.channel or "").startswith(tuple(prefixes))
        items.append({
            "id": r.id,
            "start": r.start,
            "direction": "out" if outgoing else "in",
            "missed": not outgoing and r.disposition != "ANSWERED",
            "number": (r.dst if outgoing else r.src) or "",
            "name": "" if outgoing else (r.callerid or ""),
            "billsec": r.billsec,
            "disposition": r.disposition,
        })
    return items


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
