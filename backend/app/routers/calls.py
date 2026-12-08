"""Registro de chamadas (CDR), gravações, áudios, painel ao vivo e dashboard."""
import asyncio
import csv
import io
import re
import shutil
import subprocess
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from time import monotonic as _monotonic
from zoneinfo import ZoneInfo

import jwt
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import schemas
from ..asterisk.ami import get_ami
from ..config import get_settings
from ..db import SessionLocal, get_db
from ..dialer.engine import get_engine
from ..models import AudioFile, CallRecord, Campaign, Extension, Intercom, SipGateway, Tenant, User
from ..security import get_current_user, require_admin, require_supervisor, resolve_tenant_id
from .common import audit, tenant_scope

router = APIRouter()


# ---------------- CDR ----------------
def agent_channel_prefixes(tenant: Tenant, ext: Extension) -> list[str]:
    """Canais de um ramal: aparelho, webphone e o canal local usado pelas filas."""
    ep = f"PJSIP/{tenant.slug}_{ext.number}"
    return [f"{ep}-", f"{ep}w-", f"Local/{ext.number}@ring-{tenant.slug}-"]


def _cdr_query(db: Session, tenant: Tenant, user: User, filters: dict):
    tz = ZoneInfo(get_settings().timezone)
    q = select(CallRecord).where(CallRecord.tenant_id == tenant.id)
    if filters.get("start_date"):
        q = q.where(CallRecord.start >= datetime.combine(filters["start_date"], time.min, tz))
    if filters.get("end_date"):
        q = q.where(CallRecord.start < datetime.combine(filters["end_date"] + timedelta(days=1), time.min, tz))
    for field in ("direction", "disposition", "campaign_id"):
        if filters.get(field) not in (None, ""):
            q = q.where(getattr(CallRecord, field) == filters[field])
    if filters.get("number"):
        like = f"%{filters['number']}%"
        q = q.where(or_(CallRecord.src.like(like), CallRecord.dst.like(like), CallRecord.callerid.like(like)))
    if user.role == "agent":
        ext = db.get(Extension, user.extension_id) if user.extension_id else None
        if not ext:
            return q.where(CallRecord.id == -1)
        pats = [f"{p}%" for p in agent_channel_prefixes(tenant, ext)]
        q = q.where(or_(*[c.like(p) for p in pats for c in (CallRecord.channel, CallRecord.dstchannel)]))
    return q


def _filters(
    start_date: date | None = None,
    end_date: date | None = None,
    direction: str | None = None,
    disposition: str | None = None,
    campaign_id: int | None = None,
    number: str | None = None,
) -> dict:
    return locals()


@router.get("/calls", tags=["chamadas"])
def list_calls(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    filters: dict = Depends(_filters),
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = _cdr_query(db, tenant, user, filters)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(CallRecord.start.desc(), CallRecord.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "items": [schemas.CallRecordOut.model_validate(r) for r in rows]}


@router.get("/calls/export.csv", tags=["chamadas"])
def export_calls(
    filters: dict = Depends(_filters),
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = _cdr_query(db, tenant, user, filters).order_by(CallRecord.start.desc()).limit(100_000)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["data", "origem", "destino", "callerid", "direcao", "status", "duracao", "falado", "campanha", "gravacao"])
    tz = ZoneInfo(get_settings().timezone)
    for r in db.scalars(q):
        w.writerow([
            r.start.astimezone(tz).strftime("%d/%m/%Y %H:%M:%S") if r.start else "",
            r.src, r.dst, r.callerid, r.direction, r.disposition, r.duration, r.billsec,
            r.campaign_id or "", "sim" if r.recording else "não",
        ])
    return StreamingResponse(
        iter(["﻿" + buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=chamadas.csv"},
    )


def _user_from_query_token(token: str = Query(...), db: Session = Depends(get_db)) -> User:
    """<audio src=...> não envia header Authorization; aceita ?token= nas gravações."""
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
        user = db.get(User, int(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Token inválido") from None
    if not user or not user.active:
        raise HTTPException(401, "Token inválido")
    return user


@router.get("/calls/{call_id}/recording", tags=["chamadas"])
def get_recording(
    call_id: int,
    tenant_id: int | None = None,
    user: User = Depends(_user_from_query_token),
    db: Session = Depends(get_db),
):
    tid = resolve_tenant_id(user, tenant_id)
    rec = db.get(CallRecord, call_id)
    if not rec or rec.tenant_id != tid or not rec.recording:
        raise HTTPException(404, "Gravação não encontrada")
    tenant = db.get(Tenant, tid)
    if user.role == "agent":
        ext = db.get(Extension, user.extension_id) if user.extension_id else None
        prefixes = tuple(agent_channel_prefixes(tenant, ext)) if ext else ()
        if not prefixes or not ((rec.channel or "").startswith(prefixes) or (rec.dstchannel or "").startswith(prefixes)):
            raise HTTPException(403, "Sem permissão")
    base = Path(get_settings().recordings_dir).resolve()
    path = (base / rec.recording).resolve()
    if base not in path.parents or not rec.recording.startswith(tenant.slug + "/") or not path.is_file():
        raise HTTPException(404, "Arquivo de gravação não encontrado")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


# ---------------- dashboard ----------------
def _dashboard_db(tenant_id: int) -> dict:
    tz = ZoneInfo(get_settings().timezone)
    today = datetime.combine(datetime.now(tz).date(), time.min, tz)
    base = and_(CallRecord.tenant_id == tenant_id, CallRecord.start >= today)
    with SessionLocal() as db:
        by_dir = dict(db.execute(select(CallRecord.direction, func.count()).where(base).group_by(CallRecord.direction)).all())
        by_disp = dict(db.execute(select(CallRecord.disposition, func.count()).where(base).group_by(CallRecord.disposition)).all())
        talk = db.scalar(select(func.coalesce(func.sum(CallRecord.billsec), 0)).where(base))
        hours = [0] * 24
        for (start,) in db.execute(select(CallRecord.start).where(base)).all():
            if start:
                hours[start.astimezone(tz).hour] += 1
        engine = get_engine()
        campaigns = [{"id": c.id, "name": c.name, "active_calls": engine.active_count(c.id) if engine else 0}
                     for c in db.scalars(select(Campaign).where(Campaign.tenant_id == tenant_id, Campaign.status == "running"))]
    answered = by_disp.get("ANSWERED", 0)
    return {
        "today": {
            "total": sum(by_dir.values()),
            "by_direction": by_dir,
            "by_disposition": by_disp,
            "answered": answered,
            "talk_seconds": int(talk or 0),
            "avg_talk_seconds": int((talk or 0) / answered) if answered else 0,
            "by_hour": hours,
        },
        "running_campaigns": campaigns,
    }


@router.get("/dashboard", tags=["dashboard"])
async def dashboard(tenant: Tenant = Depends(tenant_scope)):
    # consultas em thread: o loop principal também atende o AMI (CDR), o discador e o túnel do webphone
    data = await asyncio.to_thread(_dashboard_db, tenant.id)
    data["live"] = await _live_snapshot(tenant)
    return data


# ---------------- ao vivo ----------------
def device_state(raw: str | None) -> str:
    """AMI devolve "Not in use", "In use", "Ring+Inuse"...; o painel usa NOT_INUSE, INUSE, RINGINUSE."""
    s = (raw or "").upper().replace(" ", "_").replace("+", "")
    return {"NOT_IN_USE": "NOT_INUSE", "IN_USE": "INUSE", "ON_HOLD": "ONHOLD"}.get(s, s)


# As listas do Asterisk são do servidor inteiro: busca no máximo a cada 3 s e reaproveita para todas as telas abertas
_AMI_CACHE: dict = {"at": 0.0, "data": None}
_AMI_LOCK = asyncio.Lock()


async def _ami_lists(ami) -> tuple[list, list]:
    async with _AMI_LOCK:
        if _AMI_CACHE["data"] is None or _monotonic() - _AMI_CACHE["at"] > 3:
            channels = await ami.send_list_action("CoreShowChannels")
            endpoints = await ami.send_list_action("PJSIPShowEndpoints")
            _AMI_CACHE.update(at=_monotonic(), data=(channels, endpoints))
        return _AMI_CACHE["data"]


def _intercom_endpoints(tenant: Tenant) -> dict:
    with SessionLocal() as db:  # porteiros com registro têm endpoint numérico (ex.: 80001), sem o prefixo da empresa
        return {ic.endpoint(tenant.slug): ic.number for ic in db.scalars(select(Intercom).where(Intercom.tenant_id == tenant.id))}


async def _live_snapshot(tenant: Tenant) -> dict:
    ami = get_ami()
    if not ami or not ami.connected:
        return {"connected": False, "channels": [], "endpoints": []}
    ic_by_ep = await asyncio.to_thread(_intercom_endpoints, tenant)
    prefix = f"{tenant.slug}_"
    trunk_prefix = f"trunk_{tenant.slug}_"
    try:
        channels, endpoints = await _ami_lists(ami)
    except Exception as exc:  # noqa: BLE001
        return {"connected": False, "error": str(exc), "channels": [], "endpoints": []}
    chans = [
        {
            "channel": c.get("Channel"),
            "callerid": c.get("CallerIDNum"),
            "connected": c.get("ConnectedLineNum"),
            "state": c.get("ChannelStateDesc"),
            "application": c.get("Application"),
            "duration": c.get("Duration"),
            "exten": c.get("Exten"),
            "bridge": c.get("BridgeId"),
        }
        for c in channels
        if c.get("AccountCode") == tenant.slug
    ]
    eps = []
    states = {e.get("ObjectName", ""): device_state(e.get("DeviceState")) for e in endpoints}
    for e in endpoints:
        name = e.get("ObjectName", "")
        if name in ic_by_ep:
            eps.append({"type": "interfone", "name": ic_by_ep[name], "endpoint": name, "state": device_state(e.get("DeviceState"))})
            continue
        if name.startswith(prefix) and name.endswith("w") and name[:-1] in states:
            continue  # webphone: somado ao ramal abaixo
        if name.startswith(prefix):
            st = device_state(e.get("DeviceState"))
            web = states.get(name + "w", "UNAVAILABLE")
            if st in ("UNAVAILABLE", "INVALID", "") and web not in ("UNAVAILABLE", "INVALID", ""):
                st = web  # só o webphone está conectado
            eps.append({"type": "ramal", "name": name[len(prefix):], "endpoint": name, "state": st})
        elif name.startswith(trunk_prefix):
            eps.append({"type": "tronco", "name": name, "endpoint": name, "state": device_state(e.get("DeviceState"))})
    return {"connected": True, "channels": chans, "endpoints": eps}


@router.get("/live", tags=["ao vivo"])
async def live(tenant: Tenant = Depends(tenant_scope)):
    return await _live_snapshot(tenant)


def _own_channel(tenant: Tenant, channel: str, db: Session) -> None:
    gw = re.match(r"^PJSIP/gw_([0-9]+)w?-[0-9a-f]+$", channel or "")  # usuário ligado a outro PABX (ex.: Erasoft)
    if gw and (g := db.get(SipGateway, int(gw[1]))) and g.tenant_id == tenant.id:
        return
    if not re.match(rf"^PJSIP/(trunk_)?{tenant.slug}_[0-9A-Za-z_]+-[0-9a-f]+$", channel or ""):
        raise HTTPException(403, "Canal não pertence à empresa")


class HangupIn(BaseModel):
    channel: str


class OriginateIn(BaseModel):
    extension: str
    number: str


class SpyIn(BaseModel):
    supervisor_extension: str = ""  # vazio = ramal vinculado ao usuário
    channel: str
    mode: str = "listen"  # listen | whisper | barge


def _ami_or_503():
    ami = get_ami()
    if not ami or not ami.connected:
        raise HTTPException(503, "Asterisk indisponível")
    return ami


@router.post("/live/hangup", tags=["ao vivo"])
async def hangup(
    data: HangupIn, tenant: Tenant = Depends(tenant_scope), user: User = Depends(require_supervisor), db: Session = Depends(get_db)
):
    _own_channel(tenant, data.channel, db)
    resp = await _ami_or_503().send_action("Hangup", [("Channel", data.channel)])
    return {"ok": resp.get("Response") == "Success", "message": resp.get("Message")}


@router.post("/live/originate", tags=["ao vivo"])
async def click_to_call(
    data: OriginateIn,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Click-to-call: toca o ramal e, ao atender, disca para o número."""
    if not re.match(r"^[0-9]{2,8}$", data.extension) or not re.match(r"^\+?[0-9*#]{2,20}$", data.number):
        raise HTTPException(422, "Ramal ou número inválido")
    ext = db.scalar(select(Extension).where(Extension.tenant_id == tenant.id, Extension.number == data.extension))
    if not ext:
        raise HTTPException(404, "Ramal não encontrado")
    if user.role == "agent" and user.extension_id != ext.id:
        raise HTTPException(403, "Só é possível discar do seu ramal")
    resp = await _ami_or_503().send_action(
        "Originate",
        [
            ("Channel", f"PJSIP/{tenant.slug}_{ext.number}"),
            ("Context", f"from-ext-{tenant.slug}"),
            ("Exten", data.number),
            ("Priority", "1"),
            ("CallerID", f"Discar {data.number} <{data.number}>"),
            ("Account", tenant.slug),
            ("Timeout", "30000"),
            ("Async", "true"),
        ],
    )
    return {"ok": resp.get("Response") == "Success", "message": resp.get("Message")}


@router.post("/live/spy", tags=["ao vivo"])
async def spy(
    data: SpyIn,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    """Monitoria: o ramal do supervisor escuta (ou sussurra / entra) em uma ligação da empresa."""
    _own_channel(tenant, data.channel, db)
    q = select(Extension).where(Extension.tenant_id == tenant.id)
    if data.supervisor_extension:
        q = q.where(Extension.number == data.supervisor_extension)
    elif user.extension_id:
        q = q.where(Extension.id == user.extension_id)
    else:
        raise HTTPException(422, "Informe o ramal que vai escutar (seu usuário não tem ramal vinculado)")
    ext = db.scalar(q)
    if not ext:
        raise HTTPException(404, "Ramal do supervisor não encontrado")
    # q = sem bipe, E = sai quando a ligação escutada termina; escuta os dois lados (sem "o")
    opts = {"listen": "qE", "whisper": "qEw", "barge": "qEB"}.get(data.mode, "qE")
    resp = await _ami_or_503().send_action(
        "Originate",
        [
            # ring-<empresa> toca aparelho e webphone do ramal (inclusive no modo outro PABX)
            ("Channel", f"Local/{ext.number}@ring-{tenant.slug}"),
            ("Application", "ChanSpy"),
            ("Data", f"{data.channel},{opts}"),  # canal exato: "1001" não pode pegar "1001w" ou "10010"
            ("CallerID", f"Monitoria <{ext.number}>"),
            ("Account", tenant.slug),
            ("Async", "true"),
        ],
    )
    return {"ok": resp.get("Response") == "Success", "message": resp.get("Message")}


# ---------------- áudios ----------------
ALLOWED_AUDIO = {".wav", ".mp3", ".gsm", ".ogg"}


def convert_audio(src: Path, dst_wav: Path) -> None:
    """Converte para WAV 8 kHz mono 16 bits (formato nativo do Asterisk)."""
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(src), "-ar", "8000", "-ac", "1", "-acodec", "pcm_s16le", str(dst_wav)],
            check=True,
            timeout=120,
        )
    elif src.suffix.lower() == ".wav":
        shutil.copyfile(src, dst_wav)
    else:
        raise HTTPException(422, "ffmpeg não instalado: envie o áudio em WAV 8kHz mono")


@router.get("/audios", response_model=list[schemas.AudioOut], tags=["áudios"])
def list_audios(tenant: Tenant = Depends(tenant_scope), db: Session = Depends(get_db)):
    return db.scalars(select(AudioFile).where(AudioFile.tenant_id == tenant.id).order_by(AudioFile.name)).all()


@router.post("/audios", response_model=schemas.AudioOut, status_code=201, tags=["áudios"])
def upload_audio(
    name: str = Form(...),
    file: UploadFile = File(...),
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_AUDIO:
        raise HTTPException(422, f"Formato não suportado. Use: {', '.join(sorted(ALLOWED_AUDIO))}")
    sounds = Path(get_settings().sounds_dir)
    rel = f"{tenant.slug}/{uuid.uuid4().hex[:12]}"
    tmp = sounds / tenant.slug / f".upload{suffix}"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    with tmp.open("wb") as fh:
        shutil.copyfileobj(file.file, fh, length=1024 * 1024)
    try:
        convert_audio(tmp, sounds / f"{rel}.wav")
    except subprocess.SubprocessError as exc:
        raise HTTPException(422, f"Falha ao converter áudio: {exc}") from None
    finally:
        tmp.unlink(missing_ok=True)
    audio = AudioFile(tenant_id=tenant.id, name=name[:120], filename=rel)
    db.add(audio)
    audit(db, user, tenant.id, "audio.enviar", name)
    db.commit()
    return audio


@router.get("/audios/{audio_id}/file", tags=["áudios"])
def download_audio(
    audio_id: int, tenant_id: int | None = None, user: User = Depends(_user_from_query_token), db: Session = Depends(get_db)
):
    tid = resolve_tenant_id(user, tenant_id)
    audio = db.get(AudioFile, audio_id)
    if not audio or audio.tenant_id != tid:
        raise HTTPException(404, "Áudio não encontrado")
    path = Path(get_settings().sounds_dir) / f"{audio.filename}.wav"
    if not path.is_file():
        raise HTTPException(404, "Arquivo não encontrado")
    return FileResponse(path, media_type="audio/wav")


@router.delete("/audios/{audio_id}", status_code=204, tags=["áudios"])
def delete_audio(
    audio_id: int, tenant: Tenant = Depends(tenant_scope), user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    audio = db.get(AudioFile, audio_id)
    if not audio or audio.tenant_id != tenant.id:
        raise HTTPException(404, "Áudio não encontrado")
    (Path(get_settings().sounds_dir) / f"{audio.filename}.wav").unlink(missing_ok=True)
    db.delete(audio)
    db.commit()


