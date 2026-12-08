"""Aplica a configuração no Asterisk e processa eventos (CDR)."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..config import get_settings
from ..db import SessionLocal
from ..models import CallRecord, Tenant
from . import confgen
from .ami import AMIClient, get_ami

log = logging.getLogger("pabx.asterisk")

RELOAD_MODULES = ("res_pjsip.so", "pbx_config.so", "app_queue.so")


def apply_config_sync() -> dict:
    """Gera os arquivos e pede reload ao Asterisk. Pode ser chamada de uma thread."""
    settings = get_settings()
    with SessionLocal() as db:
        files = confgen.write_config(db, settings.asterisk_conf_dir)
    result = {"files": sorted(files), "reloaded": False}
    ami = get_ami()
    if ami and ami.connected:
        try:
            for module in RELOAD_MODULES:
                ami.run_sync(ami.reload(module))
            result["reloaded"] = True
        except Exception as exc:  # noqa: BLE001
            log.warning("Falha no reload do Asterisk: %s", exc)
            result["error"] = str(exc)
    return result


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        naive = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return naive.replace(tzinfo=ZoneInfo(get_settings().timezone))


def infer_direction(channel: str, dstchannel: str, campaign_id: int | None) -> str:
    if campaign_id:
        return "dialer"
    # gw_N- = conta no PABX externo (Erasoft); gw_Nw- é o webphone do usuário, que conta como ramal
    if channel.startswith("PJSIP/trunk_") or re.match(r"PJSIP/gw_[0-9]+-", channel):
        return "inbound"
    if dstchannel.startswith("PJSIP/trunk_") or re.match(r"PJSIP/gw_[0-9]+-", dstchannel):
        return "outbound"
    return "internal"


def _int_or_none(value) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def store_cdr(event: dict) -> CallRecord:
    """Converte um evento AMI 'Cdr' em registro no banco."""
    channel = event.get("Channel", "") or ""
    dstchannel = event.get("DestinationChannel", "") or ""
    campaign_id = _int_or_none(event.get("CampaignId"))
    with SessionLocal() as db:
        tenant_id = None
        account = event.get("AccountCode")
        if account:
            tenant_id = db.scalar(select(Tenant.id).where(Tenant.slug == account))
        rec = CallRecord(
            tenant_id=tenant_id,
            uniqueid=event.get("UniqueID", ""),
            linkedid=event.get("LinkedID") or event.get("UniqueID"),
            start=_parse_ts(event.get("StartTime")),
            answer=_parse_ts(event.get("AnswerTime")),
            end=_parse_ts(event.get("EndTime")),
            src=event.get("Source"),
            dst=event.get("Destination"),
            callerid=event.get("CallerID"),
            direction=infer_direction(channel, dstchannel, campaign_id),
            channel=channel[:128],
            dstchannel=dstchannel[:128],
            context=event.get("DestinationContext"),
            lastapp=event.get("LastApplication"),
            duration=_int_or_none(event.get("Duration")) or 0,
            billsec=_int_or_none(event.get("BillableSeconds")) or 0,
            disposition=event.get("Disposition"),
            recording=event.get("UserField") or None,
            campaign_id=campaign_id,
            contact_id=_int_or_none(event.get("ContactId")),
        )
        db.add(rec)
        db.commit()
        return rec


# Teclas digitadas em cada chamada (linkedid), desde a URA, para o webphone de quem atende.
# shortcut: fica em memória (perde-se ao reiniciar a API e não é compartilhado entre processos); usar Redis/banco se escalar
CALL_DIGITS: dict[str, dict] = {}
DIGITS_TTL = 2 * 3600


def record_dtmf(event: dict) -> None:
    """Guarda as teclas recebidas pelo Asterisk vindas de quem está na linha."""
    channel = event.get("Channel", "")
    if event.get("Direction") != "Received" or not channel.startswith("PJSIP/") or not event.get("Digit"):
        return
    now = time.time()
    if len(CALL_DIGITS) > 5000 or (CALL_DIGITS and now - min(e["t"] for e in CALL_DIGITS.values()) > DIGITS_TTL):
        for k in [k for k, e in CALL_DIGITS.items() if now - e["t"] > DIGITS_TTL]:
            CALL_DIGITS.pop(k, None)
    lid = event.get("Linkedid") or event.get("Uniqueid", "")
    entry = CALL_DIGITS.setdefault(lid, {"tenant": event.get("AccountCode", ""), "items": [], "t": now})
    entry["t"] = now
    entry["items"].append({"digit": event["Digit"], "channel": channel, "at": now})


def register_handlers(ami: AMIClient) -> None:
    import asyncio

    ami.on_event("DTMFEnd", record_dtmf)

    async def on_cdr(event: dict) -> None:
        await asyncio.to_thread(store_cdr, event)

    ami.on_event("Cdr", on_cdr)
