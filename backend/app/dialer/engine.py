"""Motor do discador automático (cobrança).

Fluxo:
 1. sync_campaign_from_ixc() importa os inadimplentes do IXC como contatos da campanha.
 2. A cada tick, para cada campanha 'running' dentro da janela de horário, o motor
    origina chamadas (AMI Originate assíncrono) até o limite de canais.
 3. Quando o cliente atende, o Asterisk executa o call flow (contexto dialer-c{id}),
    que emite UserEvents (DialerResult / DialerHangup) tratados aqui.
 4. Falhas (não atende, ocupado, congestionado) são reagendadas até max_attempts,
    alternando entre os telefones do cliente.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select

from ..config import get_settings
from ..db import SessionLocal
from ..integrations.ixc import IxcClient, IxcFilters, plain_text
from ..models import Campaign, CampaignContact, IxcIntegration, Tenant, Trunk, utcnow

log = logging.getLogger("pabx.dialer")

FINAL_STATUSES = {"transferred", "promise", "optout", "completed", "paid", "paid_claimed", "callback"}
RETRY_RESULTS = {"no_answer", "busy", "failed", "congestion", "no_input", "machine", "answered"}
# Códigos 'Reason' do OriginateResponse
ORIGINATE_REASONS = {"0": "failed", "1": "failed", "3": "no_answer", "4": "answered", "5": "busy", "8": "congestion"}


# ---------------------------------------------------------------------------
# Janela de horário
# ---------------------------------------------------------------------------
def in_schedule(campaign: Campaign, now: datetime | None = None) -> bool:
    tz = ZoneInfo(get_settings().timezone)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    if campaign.schedule_days and now.isoweekday() not in campaign.schedule_days:
        return False
    hhmm = now.strftime("%H:%M")
    return (campaign.schedule_start or "00:00") <= hhmm < (campaign.schedule_end or "23:59")


# ---------------------------------------------------------------------------
# Importação do IXC
# ---------------------------------------------------------------------------
def sync_campaign_from_ixc(campaign_id: int) -> dict:
    with SessionLocal() as db:
        campaign = db.get(Campaign, campaign_id)
        if not campaign:
            raise ValueError("Campanha não encontrada")
        integ = db.scalar(select(IxcIntegration).where(IxcIntegration.tenant_id == campaign.tenant_id))
        if not integ or not integ.active:
            raise ValueError("Integração IXC não configurada para esta empresa")
        client = IxcClient(integ.base_url, integ.user_id, integ.token, integ.verify_ssl)
        debtors = client.fetch_debtors(IxcFilters.from_dict(campaign.ixc_filters))

        existing = {
            c.external_id: c
            for c in db.scalars(select(CampaignContact).where(CampaignContact.campaign_id == campaign_id)).all()
        }
        seen: set[str] = set()
        created = updated = 0
        for d in debtors:
            seen.add(d.client_id)
            contact = existing.get(d.client_id)
            if contact is None:
                contact = CampaignContact(campaign_id=campaign_id, external_id=d.client_id, status="pending")
                db.add(contact)
                created += 1
            else:
                updated += 1
                if contact.status == "paid":
                    contact.status = "pending"
            contact.name = d.name[:160]
            contact.document = d.document
            contact.phones = d.phones
            contact.amount_due = d.amount_due
            contact.oldest_due_date = d.oldest_due_date
            contact.invoices = d.invoices
        # Quem saiu da lista de inadimplentes pagou (ou foi negociado no IXC)
        paid = 0
        for ext_id, contact in existing.items():
            if ext_id not in seen and contact.status in ("pending", "no_answer", "busy", "failed"):
                contact.status = "paid"
                paid += 1
        integ.last_sync_at = utcnow()
        db.commit()
        return {"importados": created, "atualizados": updated, "baixados_como_pagos": paid, "total_ixc": len(debtors)}


# ---------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------
@dataclass
class ActiveCall:
    campaign_id: int
    contact_id: int
    started: float
    answered: bool = False


class DialerEngine:
    def __init__(self, ami):
        self.ami = ami
        self.active: dict[str, ActiveCall] = {}  # ActionID -> chamada
        self._task: asyncio.Task | None = None
        self._running = False
        ami.on_event("OriginateResponse", self._on_originate_response)
        ami.on_event("UserEvent", self._on_user_event)

    async def start(self) -> None:
        await asyncio.to_thread(self._reset_dialing)
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="dialer")

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    @staticmethod
    def _reset_dialing() -> None:
        """Contatos presos em 'dialing' (ex.: reinício do serviço) voltam para a fila."""
        with SessionLocal() as db:
            for c in db.scalars(select(CampaignContact).where(CampaignContact.status.in_(("dialing", "answered")))):
                c.status = "failed"
            db.commit()

    def active_count(self, campaign_id: int | None = None) -> int:
        return sum(1 for c in self.active.values() if campaign_id is None or c.campaign_id == campaign_id)

    async def _loop(self) -> None:
        tick = get_settings().dialer_tick_seconds
        while self._running:
            try:
                if self.ami.connected:
                    await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Erro no tick do discador")
            await asyncio.sleep(tick)

    async def tick(self) -> None:
        self._expire_stale()
        jobs = await asyncio.to_thread(self._pick_jobs)
        for job in jobs:
            await self._originate(job)

    def _expire_stale(self) -> None:
        now = time.monotonic()
        for aid, call in list(self.active.items()):
            limit = 4 * 3600 if call.answered else 180
            if now - call.started > limit:
                self.active.pop(aid, None)

    def _pick_jobs(self) -> list[dict]:
        jobs: list[dict] = []
        now = utcnow()
        with SessionLocal() as db:
            campaigns = db.scalars(select(Campaign).where(Campaign.status == "running")).all()
            busy_contacts = {c.contact_id for c in self.active.values()}
            for camp in campaigns:
                if not in_schedule(camp):
                    continue
                tenant = db.get(Tenant, camp.tenant_id)
                trunk = db.get(Trunk, camp.trunk_id) if camp.trunk_id else None
                if not tenant or not tenant.active or not trunk or not trunk.active:
                    continue
                tenant_campaigns = {x.id for x in campaigns if x.tenant_id == tenant.id}
                tenant_active = sum(1 for c in self.active.values() if c.campaign_id in tenant_campaigns)
                free = min(camp.max_channels - self.active_count(camp.id), tenant.max_dialer_channels - tenant_active)
                if free <= 0:
                    continue
                q = (
                    select(CampaignContact)
                    .where(
                        CampaignContact.campaign_id == camp.id,
                        CampaignContact.status.in_(("pending", "no_answer", "busy", "failed", "no_input", "machine", "answered", "congestion")),
                        CampaignContact.attempts < camp.max_attempts,
                        or_(CampaignContact.next_attempt_at.is_(None), CampaignContact.next_attempt_at <= now),
                    )
                    .order_by(CampaignContact.attempts, CampaignContact.oldest_due_date, CampaignContact.id)
                    .limit(free + len(busy_contacts))
                )
                picked = 0
                for contact in db.scalars(q).all():
                    if picked >= free:
                        break
                    if contact.id in busy_contacts or not contact.phones:
                        continue
                    phone = contact.phones[contact.phone_index % len(contact.phones)]
                    contact.status = "dialing"
                    contact.attempts += 1
                    contact.last_call_at = now
                    jobs.append(
                        {
                            "campaign_id": camp.id,
                            "contact_id": contact.id,
                            "endpoint": f"trunk_{tenant.slug}_{trunk.id}",
                            "number": f"{trunk.dial_prefix or ''}{phone}",
                            "callerid": camp.callerid or trunk.callerid or "",
                            "timeout": camp.ring_timeout,
                            "tenant": tenant.slug,
                            "amount": f"{contact.amount_due:.2f}",
                            "phone": phone,
                            "name": plain_text(contact.name)[:40],
                        }
                    )
                    picked += 1
                # Campanha sem mais contatos a discar -> finaliza
                if picked == 0 and self.active_count(camp.id) == 0:
                    remaining = db.scalar(
                        select(func.count(CampaignContact.id)).where(
                            CampaignContact.campaign_id == camp.id,
                            CampaignContact.status.notin_(tuple(FINAL_STATUSES)),
                            CampaignContact.attempts < camp.max_attempts,
                        )
                    )
                    if remaining == 0:
                        camp.status = "finished"
            db.commit()
        return jobs

    async def _originate(self, job: dict) -> None:
        fields = [
            ("Channel", f"PJSIP/{job['number']}@{job['endpoint']}"),
            ("Context", f"dialer-c{job['campaign_id']}"),
            ("Exten", "s"),
            ("Priority", "1"),
            ("Timeout", str(job["timeout"] * 1000)),
            ("CallerID", job["callerid"]),
            ("Account", job["tenant"]),
            ("Async", "true"),
            ("Variable", f"CONTACT_ID={job['contact_id']}"),
            ("Variable", f"CAMPAIGN_ID={job['campaign_id']}"),
            ("Variable", f"AMOUNT={job['amount']}"),
            ("Variable", f"CONTACT_PHONE={job['phone']}"),
            ("Variable", f"CONTACT_NAME={job['name']}"),
        ]
        try:
            resp = await self.ami.send_action("Originate", fields, timeout=10)
        except Exception as exc:  # noqa: BLE001
            log.warning("Originate falhou: %s", exc)
            await asyncio.to_thread(self.record_result, job["contact_id"], "failed")
            return
        if resp.get("Response") != "Success":
            await asyncio.to_thread(self.record_result, job["contact_id"], "failed")
            return
        self.active[resp["ActionID"]] = ActiveCall(job["campaign_id"], job["contact_id"], time.monotonic())

    # ---------------- eventos ----------------
    async def _on_originate_response(self, event: dict) -> None:
        call = self.active.get(event.get("ActionID", ""))
        if not call:
            return
        if event.get("Response") == "Success":
            call.answered = True
            call.started = time.monotonic()
            await asyncio.to_thread(self.record_result, call.contact_id, "answered", final=False)
        else:
            self.active.pop(event["ActionID"], None)
            result = ORIGINATE_REASONS.get(str(event.get("Reason", "0")), "failed")
            await asyncio.to_thread(self.record_result, call.contact_id, result)

    async def _on_user_event(self, event: dict) -> None:
        name = event.get("UserEvent")
        try:
            contact_id = int(event.get("ContactId", ""))
        except ValueError:
            return
        if name == "DialerResult":
            await asyncio.to_thread(self.record_result, contact_id, event.get("Result", "completed"), event.get("Digit"))
        elif name == "DialerHangup":
            for aid, call in list(self.active.items()):
                if call.contact_id == contact_id:
                    self.active.pop(aid, None)
            await asyncio.to_thread(self._finish_contact, contact_id)

    # ---------------- persistência ----------------
    @staticmethod
    def record_result(contact_id: int, result: str, digit: str | None = None, final: bool = True) -> None:
        with SessionLocal() as db:
            contact = db.get(CampaignContact, contact_id)
            if not contact:
                return
            campaign = db.get(Campaign, contact.campaign_id)
            contact.last_result = result
            if digit:
                contact.last_dtmf = digit
            if result in FINAL_STATUSES:
                contact.status = result
            elif not final:
                contact.status = result
            else:
                contact.status = result if result in RETRY_RESULTS else "failed"
                if contact.phones:
                    contact.phone_index = (contact.phone_index + 1) % len(contact.phones)
                retry = campaign.retry_interval_min if campaign else 60
                contact.next_attempt_at = utcnow() + timedelta(minutes=retry)
            db.commit()

    @staticmethod
    def _finish_contact(contact_id: int) -> None:
        """No desligamento: se atendeu mas não houve resultado, agenda nova tentativa."""
        with SessionLocal() as db:
            contact = db.get(CampaignContact, contact_id)
            if contact and contact.status in ("answered", "dialing"):
                campaign = db.get(Campaign, contact.campaign_id)
                contact.status = "no_input" if contact.status == "answered" else "failed"
                contact.next_attempt_at = utcnow() + timedelta(minutes=campaign.retry_interval_min if campaign else 60)
                db.commit()


_engine: DialerEngine | None = None


def get_engine() -> DialerEngine | None:
    return _engine


def set_engine(engine: DialerEngine | None) -> None:
    global _engine
    _engine = engine
