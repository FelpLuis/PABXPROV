"""Discador automático (cobrança) e integração IXC Provedor."""
import asyncio
import csv
import io
import logging
import re
import unicodedata

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import schemas
from ..db import get_db
from ..dialer.engine import get_engine, sync_campaign_from_ixc
from ..integrations.ixc import IxcClient, IxcFilters, normalize_phone
from ..models import AudioFile, Campaign, CampaignContact, IxcIntegration, Tenant, Trunk, User
from ..security import require_admin, require_supervisor
from .common import audit, schedule_apply, tenant_scope

log = logging.getLogger("pabx.dialer")
router = APIRouter(tags=["discador"])


# ---------------- IXC ----------------
@router.get("/ixc", response_model=schemas.IxcIntegrationOut | None)
def get_ixc(tenant: Tenant = Depends(tenant_scope), db: Session = Depends(get_db)):
    return db.scalar(select(IxcIntegration).where(IxcIntegration.tenant_id == tenant.id))


@router.put("/ixc", response_model=schemas.IxcIntegrationOut)
def save_ixc(
    data: schemas.IxcIntegrationIn,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    integ = db.scalar(select(IxcIntegration).where(IxcIntegration.tenant_id == tenant.id))
    if integ is None:
        integ = IxcIntegration(tenant_id=tenant.id)
        db.add(integ)
    for k, v in data.model_dump().items():
        if k == "token" and not v and integ.token:
            continue
        setattr(integ, k, v)
    audit(db, user, tenant.id, "ixc.salvar", data.base_url)
    db.commit()
    return integ


def _ixc_client(db: Session, tenant: Tenant) -> IxcClient:
    integ = db.scalar(select(IxcIntegration).where(IxcIntegration.tenant_id == tenant.id))
    if not integ:
        raise HTTPException(404, "Integração IXC não configurada")
    return IxcClient(integ.base_url, integ.user_id, integ.token, integ.verify_ssl)


@router.post("/ixc/test")
def test_ixc(tenant: Tenant = Depends(tenant_scope), user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        return _ixc_client(db, tenant).test_connection()
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise HTTPException(502, f"Falha ao conectar no IXC: {exc}") from None


@router.post("/ixc/preview")
def preview_ixc(
    filters: schemas.IxcFiltersIn,
    limit: int = Query(50, ge=1, le=500),
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    """Mostra os inadimplentes que seriam importados com esses filtros."""
    f = IxcFilters.from_dict(filters.model_dump())
    f.max_clients = min(f.max_clients, limit)
    try:
        debtors = _ixc_client(db, tenant).fetch_debtors(f)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise HTTPException(502, f"Falha ao consultar o IXC: {exc}") from None
    return [d.__dict__ for d in debtors]


# ---------------- campanhas ----------------
def _get_campaign(db: Session, tenant: Tenant, cid: int) -> Campaign:
    c = db.get(Campaign, cid)
    if not c or c.tenant_id != tenant.id:
        raise HTTPException(404, "Campanha não encontrada")
    return c


def _stats(db: Session, cid: int) -> dict:
    rows = db.execute(
        select(CampaignContact.status, func.count()).where(CampaignContact.campaign_id == cid).group_by(CampaignContact.status)
    ).all()
    stats = {s: n for s, n in rows}
    stats["total"] = sum(stats.values())
    engine = get_engine()
    stats["active_calls"] = engine.active_count(cid) if engine else 0
    return stats


def _validate_campaign(db: Session, tenant: Tenant, data: schemas.CampaignBase) -> None:
    if data.trunk_id:
        t = db.get(Trunk, data.trunk_id)
        if not t or t.tenant_id != tenant.id:
            raise HTTPException(422, "Tronco inválido")
    if data.max_channels > tenant.max_dialer_channels:
        raise HTTPException(403, f"Plano permite no máximo {tenant.max_dialer_channels} canais de discador")
    flow = data.flow
    audio_ids = {*flow.audio_ids, flow.intro_audio_id, flow.machine_audio_id, *(o.audio_id for o in flow.options)}
    audio_ids.discard(None)
    if audio_ids:
        found = set(db.scalars(select(AudioFile.id).where(AudioFile.tenant_id == tenant.id, AudioFile.id.in_(audio_ids))))
        if audio_ids - found:
            raise HTTPException(422, f"Áudio(s) inválido(s): {sorted(audio_ids - found)}")
    if flow.mode == "queue" and not flow.queue:
        raise HTTPException(422, "Informe a fila de destino do call flow")


def _out(db: Session, c: Campaign) -> schemas.CampaignOut:
    out = schemas.CampaignOut.model_validate(c)
    out.stats = _stats(db, c.id)
    return out


@router.get("/campaigns", response_model=list[schemas.CampaignOut])
def list_campaigns(tenant: Tenant = Depends(tenant_scope), db: Session = Depends(get_db)):
    camps = db.scalars(select(Campaign).where(Campaign.tenant_id == tenant.id).order_by(Campaign.id.desc())).all()
    return [_out(db, c) for c in camps]


@router.get("/campaigns/{cid}", response_model=schemas.CampaignOut)
def get_campaign(cid: int, tenant: Tenant = Depends(tenant_scope), db: Session = Depends(get_db)):
    return _out(db, _get_campaign(db, tenant, cid))


@router.post("/campaigns", response_model=schemas.CampaignOut, status_code=201)
def create_campaign(
    data: schemas.CampaignBase,
    background: BackgroundTasks,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    _validate_campaign(db, tenant, data)
    c = Campaign(tenant_id=tenant.id, **data.model_dump(mode="json"))
    db.add(c)
    db.flush()
    audit(db, user, tenant.id, "campanha.criar", c.name)
    db.commit()
    schedule_apply(background)
    return _out(db, c)


@router.put("/campaigns/{cid}", response_model=schemas.CampaignOut)
def update_campaign(
    cid: int,
    data: schemas.CampaignBase,
    background: BackgroundTasks,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    c = _get_campaign(db, tenant, cid)
    _validate_campaign(db, tenant, data)
    for k, v in data.model_dump(mode="json").items():
        setattr(c, k, v)
    audit(db, user, tenant.id, "campanha.alterar", c.name)
    db.commit()
    schedule_apply(background)
    return _out(db, c)


@router.delete("/campaigns/{cid}", status_code=204)
def delete_campaign(
    cid: int,
    background: BackgroundTasks,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    c = _get_campaign(db, tenant, cid)
    if c.status == "running":
        raise HTTPException(409, "Pause a campanha antes de excluir")
    db.delete(c)
    db.commit()
    schedule_apply(background)


@router.post("/campaigns/{cid}/sync-ixc")
async def campaign_sync_ixc(
    cid: int,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    _get_campaign(db, tenant, cid)
    try:
        return await asyncio.to_thread(sync_campaign_from_ixc, cid)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (httpx.HTTPError, RuntimeError) as exc:
        raise HTTPException(502, f"Falha ao consultar o IXC: {exc}") from None


# ---------------- contatos ----------------
@router.get("/campaigns/{cid}/contacts")
def list_contacts(
    cid: int,
    status: str | None = None,
    search: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    tenant: Tenant = Depends(tenant_scope),
    db: Session = Depends(get_db),
):
    _get_campaign(db, tenant, cid)
    q = select(CampaignContact).where(CampaignContact.campaign_id == cid)
    if status:
        q = q.where(CampaignContact.status == status)
    if search:
        q = q.where(CampaignContact.name.ilike(f"%{search}%") | CampaignContact.document.ilike(f"%{search}%"))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(CampaignContact.id).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "items": [schemas.ContactOut.model_validate(r) for r in rows]}


def _add_contact(db: Session, cid: int, data: schemas.ContactIn) -> bool:
    phones = [p for p in (normalize_phone(x) for x in data.phones) if p]
    if not phones:
        return False
    db.add(
        CampaignContact(
            campaign_id=cid, external_id=data.external_id, name=data.name[:160], document=data.document,
            phones=list(dict.fromkeys(phones)), amount_due=data.amount_due,
        )
    )
    return True


@router.post("/campaigns/{cid}/contacts", status_code=201)
def add_contact(
    cid: int,
    data: schemas.ContactIn,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    _get_campaign(db, tenant, cid)
    if not _add_contact(db, cid, data):
        raise HTTPException(422, "Nenhum telefone válido")
    db.commit()
    return {"ok": True}


@router.post("/campaigns/{cid}/contacts/import-csv")
def import_csv(
    cid: int,
    file: UploadFile = File(...),
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    """CSV com colunas: nome;telefone[;telefone2;documento;valor] (separador ; ou ,), ou o relatório de boletos do IXC."""
    _get_campaign(db, tenant, cid)
    text = file.file.read().decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(text[:2048], delimiters=";,") if text.strip() else csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    ok = skipped = 0
    for row in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        phones = [row.get(k, "") for k in ("telefone", "telefone2", "celular", "fone", "telefone celular", "telefone comercial", "whatsapp")]
        try:
            amount = float((row.get("valor") or "0").replace(".", "").replace(",", ".")) if "," in (row.get("valor") or "") else float(row.get("valor") or 0)
        except ValueError:
            amount = 0.0
        contact = schemas.ContactIn(
            name=row.get("nome") or row.get("razão social/nome") or row.get("razão social") or row.get("cliente") or "Sem nome", phones=[p for p in phones if p] or ["0"],
            document=row.get("documento") or row.get("cpf") or None, amount_due=amount,
            external_id=row.get("id") or None,  # relatório do IXC tem 2 colunas ID: fica a última (a do cliente)
        )
        if _add_contact(db, cid, contact):
            ok += 1
        else:
            skipped += 1
    db.commit()
    return {"importados": ok, "ignorados": skipped}


def mailing_text(value: str | None) -> str:
    """Texto para o mailing do Erasoft: sem acento, ponto, traço ou outro símbolo."""
    plain = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^A-Za-z0-9 ]", " ", plain).split())


@router.get("/campaigns/{cid}/contacts/mailing.csv")
def export_mailing(
    cid: int,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    """Mailing para importar no discador do Erasoft: só letras, números e espaços; telefones e CPF só com dígitos."""
    _get_campaign(db, tenant, cid)
    contacts = db.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid).order_by(CampaignContact.id)).all()
    integ = db.scalar(select(IxcIntegration).where(IxcIntegration.tenant_id == tenant.id, IxcIntegration.active.is_(True)))
    missing = [c for c in contacts if not c.document and c.external_id]
    if integ and missing:  # planilha sem CPF: completa pelo IXC (ID do cliente) e guarda
        ixc = IxcClient(integ.base_url, integ.user_id, integ.token, integ.verify_ssl, timeout=8)
        try:
            with ixc._client() as hc:
                for c in missing:
                    cli = ixc.fetch_client(hc, c.external_id)
                    if cli and cli.get("cnpj_cpf"):
                        c.document = cli["cnpj_cpf"][:32]
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            log.warning("IXC: falha ao completar CPF do mailing: %s", exc)
        db.commit()
    width = max([len(c.phones) for c in contacts] + [1])
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["ID", "NOME", "CPF", *[f"TELEFONE{i + 1}" for i in range(width)]])
    for c in contacts:
        w.writerow([re.sub(r"\D", "", c.external_id or ""), mailing_text(c.name), re.sub(r"\D", "", c.document or ""),
                    *[re.sub(r"\D", "", p) for p in c.phones], *[""] * (width - len(c.phones))])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename=mailing-{cid}.csv"})


# Rota genérica de ação deve ficar por último para não capturar /sync-ixc, /contacts...
@router.post("/campaigns/{cid}/{action}", response_model=schemas.CampaignOut)
def campaign_action(
    cid: int,
    action: str,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_supervisor),
    db: Session = Depends(get_db),
):
    """Ações: start, pause, reset (reabre contatos não finalizados)."""
    c = _get_campaign(db, tenant, cid)
    if action == "start":
        if not c.trunk_id:
            raise HTTPException(422, "Defina o tronco de saída da campanha")
        c.status = "running"
    elif action == "pause":
        c.status = "paused"
    elif action == "reset":
        for contact in db.scalars(select(CampaignContact).where(CampaignContact.campaign_id == c.id)):
            if contact.status not in ("transferred", "promise", "optout", "paid", "paid_claimed"):
                contact.status, contact.attempts, contact.next_attempt_at = "pending", 0, None
        if c.status == "finished":
            c.status = "paused"
    else:
        raise HTTPException(404, "Ação inválida")
    audit(db, user, tenant.id, f"campanha.{action}", c.name)
    db.commit()
    return _out(db, c)
