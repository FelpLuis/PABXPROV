"""Webphone no navegador: configuração SIP do usuário e túnel WebSocket até o Asterisk."""
import asyncio
import hashlib
import ipaddress
import logging
import re
import secrets
import socket
from datetime import timedelta
from urllib.request import parse_http_list, parse_keqv_list
from urllib.parse import urlsplit
from typing import Literal

import httpx
import websockets
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..asterisk.ami import get_ami
from ..asterisk.service import CALL_DIGITS, apply_config_sync
from ..config import get_settings
from ..db import SessionLocal, get_db
from ..integrations.ixc import IxcClient, normalize_phone
from ..models import CallRecord, Campaign, CampaignContact, Extension, Intercom, IntercomHttp, IxcIntegration, Queue, SipGateway, Tenant, User, utcnow
from .calls import agent_channel_prefixes
from .common import audit
from ..security import generate_secret, get_current_user, ip_allowed, user_from_token

log = logging.getLogger("pabx.webphone")
router = APIRouter(prefix="/webphone", tags=["webphone"])


def _user_extension(user: User, db: Session) -> tuple[Extension, Tenant]:
    ext = db.get(Extension, user.extension_id) if user.extension_id else None
    if not ext or not ext.active:
        raise HTTPException(404, "Vincule um ramal ao seu usuário (Usuários > Editar > Ramal) para usar o webphone")
    return ext, db.get(Tenant, ext.tenant_id)


def _intercoms(tenant_id: int, db: Session) -> list[dict]:
    """Porteiros da empresa para o webphone: tocam nele e têm o botão Abrir porta (HTTP ou código DTMF)."""
    ics = db.scalars(select(Intercom).where(Intercom.tenant_id == tenant_id, Intercom.active.is_(True))).all()
    http = {c.intercom_id: c.number for c in db.scalars(select(IntercomHttp).where(IntercomHttp.intercom_id.in_([i.id for i in ics])))}
    return [{"number": i.number, "name": i.name, "door_code": i.door_code or "", "http": http.get(i.id) == i.number} for i in ics]


@router.get("/config")
def webphone_config(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Credenciais do ramal web do usuário (o gêmeo WebRTC do ramal vinculado em Usuários)."""
    ext, tenant = _user_extension(user, db)
    return {
        "username": f"{tenant.slug}_{ext.number}w",
        "password": ext.secret,
        "number": ext.number,
        "display_name": ext.name,
        "domain": get_settings().sip_public_host or "pabx",
        "ws_path": "/api/webphone/ws",
        "intercoms": _intercoms(tenant.id, db),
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
        "intercoms": _intercoms(gw.tenant_id, db),
    }


# Hikvision ISAPI: o mesmo PUT da página do porteiro (Controle de acesso > abrir porta)
HIK_OPEN = '<RemoteControlDoor version="2.0" xmlns="http://www.isapi.org/ver20/XMLSchema"><cmd>open</cmd></RemoteControlDoor>'


def _blocked_host(host: str) -> bool:
    """Nunca chama o próprio servidor nem endereços de metadados da nuvem (o endereço vem do painel)."""
    try:
        ips = {ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, None)}
    except (OSError, ValueError):
        return False  # não resolve: a requisição falha sozinha com a mensagem de conexão
    return any(ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast for ip in ips)


def _door_cfg(number: str, user: User, db: Session) -> tuple[Intercom, IntercomHttp]:
    ic = db.scalar(select(Intercom).where(Intercom.tenant_id == user.tenant_id, Intercom.number == number, Intercom.active.is_(True)))
    cfg = db.get(IntercomHttp, ic.id) if ic else None
    if not cfg or cfg.number != ic.number:
        raise HTTPException(404, "Abertura por HTTP não configurada para este interfone")
    return ic, cfg


def _digest(cfg: IntercomHttp, challenge: str) -> str:
    """Resposta digest (RFC 7616) para PUT na URL do porteiro: a senha nunca sai do servidor."""
    if not challenge.lower().startswith("digest "):
        raise HTTPException(422, "O porteiro pediu uma autenticação diferente de digest")
    f = parse_keqv_list(parse_http_list(challenge[7:]))
    algo = f.get("algorithm", "MD5").upper()
    hfn = {"MD5": hashlib.md5, "SHA-256": hashlib.sha256}.get(algo)
    if not hfn or "nonce" not in f:
        raise HTTPException(422, "Desafio digest do porteiro não suportado")
    h = lambda v: hfn(v.encode()).hexdigest()  # noqa: E731
    u = urlsplit(cfg.url)
    uri = (u.path or "/") + (f"?{u.query}" if u.query else "")
    ha1, ha2, nonce = h(f"{cfg.username}:{f.get('realm', '')}:{cfg.password}"), h(f"PUT:{uri}"), f["nonce"]
    parts = [f'username="{cfg.username}"', f'realm="{f.get("realm", "")}"', f'nonce="{nonce}"', f'uri="{uri}"', f"algorithm={algo}"]
    if "auth" in [q.strip() for q in f.get("qop", "").split(",")]:
        cnonce = secrets.token_hex(8)
        parts += ["qop=auth", "nc=00000001", f'cnonce="{cnonce}"', f'response="{h(f"{ha1}:{nonce}:00000001:{cnonce}:auth:{ha2}")}"']
    else:
        parts.append(f'response="{h(f"{ha1}:{nonce}:{ha2}")}"')
    if "opaque" in f:
        parts.append(f'opaque="{f["opaque"]}"')
    return "Digest " + ", ".join(parts)


class DoorSignIn(BaseModel):
    challenge: str | None = Field(default=None, max_length=1000)


@router.post("/door/{number}/sign")
def sign_door(number: str, body: DoorSignIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """App Windows na rede do porteiro abre a porta direto: recebe a URL e, com o desafio do porteiro, a autorização."""
    ic, cfg = _door_cfg(number, user, db)
    out = {"url": cfg.url, "body": HIK_OPEN}
    if body.challenge:
        out["authorization"] = _digest(cfg, body.challenge)
        audit(db, user, ic.tenant_id, "porta.abrir", f"{ic.number} {ic.name} (pelo app)")
        db.commit()
    return out


@router.post("/door/{number}")
async def open_door(number: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Botão Abrir porta: o servidor chama a API HTTP do porteiro (autenticação digest)."""
    ic, cfg = _door_cfg(number, user, db)
    host = urlsplit(cfg.url).hostname or ""
    if await asyncio.to_thread(_blocked_host, host):
        raise HTTPException(422, "Endereço do porteiro não permitido")
    try:
        # porteiros usam certificado próprio no HTTPS; a senha vai em digest (nunca em texto puro)
        async with httpx.AsyncClient(timeout=6, verify=False, follow_redirects=False) as client:
            r = await client.put(cfg.url, content=HIK_OPEN, headers={"Content-Type": "application/xml"},
                                 auth=httpx.DigestAuth(cfg.username, cfg.password))
    except httpx.HTTPError as exc:
        log.warning("Porteiro %s inacessível em %s: %s", ic.number, host, exc)
        raise HTTPException(502, "O servidor não alcançou o porteiro (confira o redirecionamento de porta/VPN)") from None
    if r.status_code in (401, 403):
        raise HTTPException(502, "O porteiro recusou o usuário/senha da abertura")
    if r.status_code >= 300:
        raise HTTPException(502, f"O porteiro respondeu {r.status_code} ao pedido de abertura")
    audit(db, user, ic.tenant_id, "porta.abrir", f"{ic.number} {ic.name}")
    db.commit()
    return {"ok": True}


def _my_gateway(user: User, db: Session) -> SipGateway | None:
    return db.scalar(select(SipGateway).where(SipGateway.user_id == user.id))


@router.get("/directory")
def directory(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Lista ao transferir: colegas com o ramal no PABX externo, agrupados pelas filas (setores).

    De-para: o ramal externo tem o mesmo número do ramal interno que é membro da fila.
    Primeiro as filas do próprio usuário, depois as outras e por fim quem não está em fila ("Outros")."""
    ext_num = dict(db.execute(select(Extension.id, Extension.number).where(Extension.tenant_id == user.tenant_id)).all())
    rows = db.execute(select(User.id, User.name, User.extension_id, SipGateway.username)
                      .outerjoin(SipGateway, SipGateway.user_id == User.id)
                      .where(User.tenant_id == user.tenant_id, User.active.is_(True))).all()
    # número de cada usuário: o ramal externo; sem ele, o ramal interno vinculado (só para achar o setor de quem transfere)
    nums = {uid: {n for n in (gw, ext_num.get(eid)) if n} for uid, _, eid, gw in rows}
    people = sorted(((name, gw, uid) for uid, name, _, gw in rows if gw and uid != user.id), key=lambda p: p[0].lower())
    groups, placed = [], set()
    for q in db.scalars(select(Queue).where(Queue.tenant_id == user.tenant_id, Queue.active.is_(True))):
        members = {ext_num.get(i) for i in q.member_extension_ids or []} - {None}
        users = [{"name": n, "ext": e} for n, e, uid in people if nums[uid] & members]
        placed |= {u["ext"] for u in users}
        groups.append({"queue": q.name, "number": q.number, "mine": bool(nums.get(user.id, set()) & members), "users": users})
    groups = [g for g in groups if g["users"]]
    groups.sort(key=lambda g: (not g["mine"], g["queue"].lower()))
    rest = [{"name": n, "ext": e} for n, e, _ in people if e not in placed]
    if rest:
        groups.append({"queue": "Outros", "number": None, "mine": False, "users": rest})
    return groups


@router.get("/gateway")
def get_gateway(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Conta de outro PABX sem WebSocket usada pelo webphone deste usuário (ou null)."""
    gw = _my_gateway(user, db)
    return _gateway_out(gw, db) if gw else None


def save_user_gateway(target: User, data: GatewayIn, db: Session) -> SipGateway:
    """Conta do PABX externo do usuário, cadastrada no painel (como no MicroSIP/3CX: domínio, usuário e senha).
    O servidor registra nela e faz a ponte com o webphone; o usuário só faz login no app."""
    tenant_id = target.tenant_id or (db.get(Extension, target.extension_id).tenant_id if target.extension_id else None)
    if not tenant_id:
        raise HTTPException(400, "Usuário sem empresa não pode usar outro PABX")
    gw = _my_gateway(target, db)
    if not gw and not data.password:
        raise HTTPException(400, "Informe a senha da conta SIP do PABX externo")
    if not gw:
        gw = SipGateway(user_id=target.id, tenant_id=tenant_id, secret=generate_secret(24))
        db.add(gw)
    values = data.model_dump()
    if password := values.pop("password"):
        gw.password = password
    for k, v in values.items():
        setattr(gw, k, v)
    db.commit()
    return gw


def delete_user_gateway(target: User, db: Session) -> bool:
    gw = _my_gateway(target, db)
    if gw:
        db.delete(gw)
        db.commit()
    return bool(gw)


@router.get("/digits/{linkedid}")
def call_digits(linkedid: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Teclas que o outro lado digitou nesta chamada desde a URA (sem as do próprio usuário)."""
    ext, tenant = _user_extension(user, db)
    entry = CALL_DIGITS.get(linkedid)
    if not entry or entry["tenant"] != tenant.slug:
        return {"digits": []}
    own = tuple(p for p in agent_channel_prefixes(tenant, ext) if p.startswith("PJSIP/"))
    return {"digits": [i["digit"] for i in entry["items"] if not i["channel"].startswith(own)]}


def _ixc(tenant: Tenant, db: Session) -> IxcClient | None:
    integ = db.scalar(select(IxcIntegration).where(IxcIntegration.tenant_id == tenant.id, IxcIntegration.active.is_(True)))
    return IxcClient(integ.base_url, integ.user_id, integ.token, integ.verify_ssl, timeout=8) if integ else None


def _contact_info(c: CampaignContact, tenant: Tenant, db: Session, phone: str = "") -> dict:
    ixc = _ixc(tenant, db)
    if not c.document and c.external_id and ixc:  # planilha sem CPF: busca no IXC pelo ID do cliente e guarda
        try:
            with ixc._client() as hc:
                cli = ixc.fetch_client(hc, c.external_id)
            if cli and cli.get("cnpj_cpf"):
                c.document = cli["cnpj_cpf"][:32]
                db.commit()
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            log.warning("IXC: falha ao buscar o cliente %s: %s", c.external_id, exc)
    phone = phone or (c.phones[c.phone_index % len(c.phones)] if c.phones else "")
    return {"id": c.external_id or "", "name": c.name, "document": c.document or "", "phone": phone}


def _with_url(info: dict, tenant: Tenant, db: Session) -> dict:
    """Link do IXC para o card: o modelo do painel (com {id}) ou, sem ele, a tela inicial do IXC."""
    row = db.execute(select(IxcIntegration.client_url, IxcIntegration.base_url).where(IxcIntegration.tenant_id == tenant.id)).first()
    cid = re.sub(r"\D", "", info.get("id") or "")  # só dígitos: o ID vai dentro de uma URL
    if not info or not row:
        return info
    # o IXC abre o cadastro numa janela dentro do adm.php, sem ID no endereço: o webphone copia o ID para colar na busca
    home = re.sub(r"(/adm\.php|/webservice/v1)+/?$", "", row.base_url.strip().rstrip("/"), flags=re.I) + "/adm.php"
    return {**info, "id": cid, "url": row.client_url.replace("{id}", cid) if row.client_url and cid else home}


@router.get("/contact/{contact_id}")
def dialer_contact(contact_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Contato da campanha do discador que está sendo transferido para este webphone."""
    tenant = db.get(Tenant, user.tenant_id) if user.tenant_id else None  # usuário só com PABX externo não tem ramal aqui
    if not tenant:
        return {}
    c = db.scalar(select(CampaignContact).join(Campaign).where(CampaignContact.id == contact_id, Campaign.tenant_id == tenant.id))
    return _with_url(_contact_info(c, tenant, db), tenant, db) if c else {}


@router.get("/client/{phone}")
def caller_client(phone: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Cliente do IXC dono do número que está ligando (ligação de fora, ex.: pelo PABX externo)."""
    tenant = db.get(Tenant, user.tenant_id) if user.tenant_id else None
    if not tenant:
        return {}
    p = normalize_phone(phone)
    if not p:
        log.info("Webphone: número %s não parece telefone, sem busca do cliente", phone)
        return {}
    # discador transferido para a fila do PABX externo: chega com o número do cliente na bina
    recent = db.scalars(select(CampaignContact).join(Campaign).where(
        Campaign.tenant_id == tenant.id, CampaignContact.last_call_at >= utcnow() - timedelta(minutes=30)
    ).order_by(CampaignContact.last_call_at.desc())).all()
    c = next((c for c in recent if p in c.phones), None)
    if c:
        return _with_url(_contact_info(c, tenant, db, p), tenant, db)
    ixc = _ixc(tenant, db)
    if not ixc:
        return {}
    try:
        cli = ixc.find_client_by_phone(phone)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        log.warning("IXC: falha ao buscar o cliente do número %s: %s", phone, exc)
        return {}
    if not cli:
        log.info("IXC: nenhum cliente com o telefone %s (recebido como %s)", p, phone)
        return {}
    return _with_url({"id": str(cli.get("id") or ""), "name": (cli.get("razao") or cli.get("fantasia") or "").strip(),
                      "document": cli.get("cnpj_cpf") or "", "phone": normalize_phone(phone)}, tenant, db)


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
