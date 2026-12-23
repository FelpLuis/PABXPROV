"""Rotas de telefonia: ramais, troncos, rotas, filas e URAs."""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import schemas
from ..config import get_settings
from ..db import get_db
from ..models import AudioFile, Extension, InboundRoute, Intercom, IntercomHttp, Ivr, OutboundRoute, Queue, Tenant, Trunk, User
from ..security import generate_secret, require_admin
from .common import audit, crud_router, ensure_number_free, schedule_apply, tenant_scope


# ---------------- validações ----------------
def _check_ids(db: Session, model, tenant: Tenant, ids, label: str) -> None:
    ids = [i for i in ids if i is not None]
    if not ids:
        return
    found = set(db.scalars(select(model.id).where(model.tenant_id == tenant.id, model.id.in_(ids))).all())
    missing = set(ids) - found
    if missing:
        raise HTTPException(422, f"{label} inválido(s): {sorted(missing)}")


def _trunk_before_save(db: Session, tenant: Tenant, values: dict, obj) -> None:
    if obj is None:
        count = db.scalar(select(func.count(Trunk.id)).where(Trunk.tenant_id == tenant.id))
        if count >= tenant.max_trunks:
            raise HTTPException(403, f"Limite de troncos do plano atingido ({tenant.max_trunks})")
    elif not values.get("secret"):
        values["secret"] = obj.secret  # manter senha atual se não informada


def _inbound_before_save(db, tenant, values, obj):
    _check_ids(db, Trunk, tenant, [values.get("trunk_id")], "Tronco")


def _outbound_before_save(db, tenant, values, obj):
    _check_ids(db, Trunk, tenant, values["trunk_ids"], "Tronco")


def _queue_before_save(db, tenant, values, obj):
    _check_ids(db, Extension, tenant, values["member_extension_ids"], "Ramal")
    _check_ids(db, AudioFile, tenant, [values.get("announce_audio_id")], "Áudio")


def _ivr_before_save(db, tenant, values, obj):
    _check_ids(db, AudioFile, tenant, [values.get("audio_id")], "Áudio")


trunks_router = crud_router("/trunks", Trunk, schemas.TrunkBase, schemas.TrunkOut, "tronco", before_save=_trunk_before_save)
inbound_router = crud_router(
    "/inbound-routes", InboundRoute, schemas.InboundRouteBase, schemas.InboundRouteOut, "rota de entrada",
    before_save=_inbound_before_save,
)
outbound_router = crud_router(
    "/outbound-routes", OutboundRoute, schemas.OutboundRouteBase, schemas.OutboundRouteOut, "rota de saída",
    before_save=_outbound_before_save,
)
queues_router = crud_router(
    "/queues", Queue, schemas.QueueBase, schemas.QueueOut, "fila", numbered=True, before_save=_queue_before_save
)
def _intercom_before_save(db, tenant, values, obj):
    if values["auth_mode"] == "ip" and not values.get("ip_address"):
        raise HTTPException(422, "Informe o IP do porteiro para o modo por IP")
    if not values.get("secret"):
        values["secret"] = obj.secret if obj else generate_secret(16)


intercoms_router = crud_router(
    "/intercoms", Intercom, schemas.IntercomBase, schemas.IntercomOut, "interfone", numbered=True,
    before_save=_intercom_before_save,
)


@intercoms_router.get("/{obj_id}/provisioning")
def intercom_provisioning(
    obj_id: int, tenant: Tenant = Depends(tenant_scope), user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    """Dados para a tela "Configurações SIP" do porteiro (só administradores veem a senha)."""
    ic = db.get(Intercom, obj_id)
    if not ic or ic.tenant_id != tenant.id:
        raise HTTPException(404, "Interfone não encontrado")
    s = get_settings()
    return {"servidor": s.sip_public_host, "porta": s.sip_port, "usuario": ic.sip_user, "senha": ic.secret}


class IntercomHttpIn(BaseModel):
    url: str = Field(max_length=300, pattern=r"^https?://[^\s]+$")
    username: str = Field(min_length=1, max_length=80, pattern=r"^[^\r\n]*$")
    password: str = Field("", max_length=120, pattern=r"^[^\r\n]*$")  # vazio = manter a atual


def _intercom_http(obj_id: int, tenant: Tenant, db: Session) -> tuple[Intercom, IntercomHttp | None]:
    ic = db.get(Intercom, obj_id)
    if not ic or ic.tenant_id != tenant.id:
        raise HTTPException(404, "Interfone não encontrado")
    cfg = db.get(IntercomHttp, ic.id)
    return ic, cfg if cfg and cfg.number == ic.number else None


@intercoms_router.get("/{obj_id}/http")
def get_intercom_http(
    obj_id: int, tenant: Tenant = Depends(tenant_scope), user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    """Abertura da porta pela API HTTP do porteiro (sem a senha)."""
    _, cfg = _intercom_http(obj_id, tenant, db)
    return {"url": cfg.url, "username": cfg.username} if cfg else None


@intercoms_router.put("/{obj_id}/http")
def save_intercom_http(
    obj_id: int, data: IntercomHttpIn, tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    ic, cfg = _intercom_http(obj_id, tenant, db)
    if not cfg and not data.password:
        raise HTTPException(422, "Informe a senha do porteiro")
    stale = db.get(IntercomHttp, ic.id)  # linha de um interfone apagado que tinha o mesmo id
    if stale and stale is not cfg:
        db.delete(stale)
        db.flush()
    if not cfg:
        cfg = IntercomHttp(intercom_id=ic.id)
        db.add(cfg)
    cfg.number, cfg.url, cfg.username = ic.number, data.url, data.username
    if data.password:
        cfg.password = data.password
    audit(db, user, tenant.id, "interfone.http", f"{ic.number} {data.url}")
    db.commit()
    return {"url": cfg.url, "username": cfg.username}


@intercoms_router.delete("/{obj_id}/http", status_code=204)
def delete_intercom_http(
    obj_id: int, tenant: Tenant = Depends(tenant_scope), user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    ic = db.get(Intercom, obj_id)
    if not ic or ic.tenant_id != tenant.id:
        raise HTTPException(404, "Interfone não encontrado")
    cfg = db.get(IntercomHttp, ic.id)
    if cfg:
        db.delete(cfg)
        db.commit()
ivrs_router = crud_router("/ivrs", Ivr, schemas.IvrBase, schemas.IvrOut, "URA", numbered=True, before_save=_ivr_before_save)


# ---------------- ramais ----------------
extensions_router = APIRouter(prefix="/extensions", tags=["ramal"])


def _ext_out(ext: Extension, tenant: Tenant) -> schemas.ExtensionOut:
    out = schemas.ExtensionOut.model_validate(ext)
    out.sip_username = f"{tenant.slug}_{ext.number}"
    return out


def _get_ext(db: Session, tenant: Tenant, ext_id: int) -> Extension:
    ext = db.get(Extension, ext_id)
    if not ext or ext.tenant_id != tenant.id:
        raise HTTPException(404, "Ramal não encontrado")
    return ext


@extensions_router.get("", response_model=list[schemas.ExtensionOut])
def list_extensions(tenant: Tenant = Depends(tenant_scope), db: Session = Depends(get_db)):
    exts = db.scalars(select(Extension).where(Extension.tenant_id == tenant.id).order_by(Extension.number)).all()
    return [_ext_out(e, tenant) for e in exts]


@extensions_router.get("/{ext_id}/provisioning")
def extension_provisioning(
    ext_id: int, tenant: Tenant = Depends(tenant_scope), user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    """Dados para configurar o telefone IP / softphone."""
    ext = _get_ext(db, tenant, ext_id)
    s = get_settings()
    return {
        "servidor": s.sip_public_host,
        "porta": s.sip_port,
        "usuario": f"{tenant.slug}_{ext.number}",
        "senha": ext.secret,
        "ramal": ext.number,
        "nome": ext.name,
        "transporte": "UDP",
    }


@extensions_router.post("", response_model=schemas.ExtensionOut, status_code=201)
def create_extension(
    data: schemas.ExtensionCreate,
    background: BackgroundTasks,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    count = db.scalar(select(func.count(Extension.id)).where(Extension.tenant_id == tenant.id))
    if count >= tenant.max_extensions:
        raise HTTPException(403, f"Limite de ramais do plano atingido ({tenant.max_extensions})")
    ensure_number_free(db, tenant.id, data.number)
    values = data.model_dump()
    values["secret"] = values.get("secret") or generate_secret(16)
    ext = Extension(tenant_id=tenant.id, **values)
    db.add(ext)
    db.flush()
    audit(db, user, tenant.id, "ramal.criar", ext.number)
    db.commit()
    schedule_apply(background)
    return _ext_out(ext, tenant)


@extensions_router.post("/bulk", response_model=list[schemas.ExtensionOut], status_code=201)
def bulk_create_extensions(
    start: int,
    count: int,
    background: BackgroundTasks,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Cria ramais em lote (ex.: start=1001, count=20)."""
    if count < 1 or count > 500:
        raise HTTPException(422, "count entre 1 e 500")
    existing = db.scalar(select(func.count(Extension.id)).where(Extension.tenant_id == tenant.id))
    if existing + count > tenant.max_extensions:
        raise HTTPException(403, f"Limite de ramais do plano atingido ({tenant.max_extensions})")
    created = []
    for n in range(start, start + count):
        number = str(n)
        schemas.ExtensionBase(number=number, name=f"Ramal {number}")  # valida
        ensure_number_free(db, tenant.id, number)
        ext = Extension(tenant_id=tenant.id, number=number, name=f"Ramal {number}", secret=generate_secret(16))
        db.add(ext)
        created.append(ext)
    db.flush()
    audit(db, user, tenant.id, "ramal.lote", f"{start}..{start + count - 1}")
    db.commit()
    schedule_apply(background)
    return [_ext_out(e, tenant) for e in created]


@extensions_router.put("/{ext_id}", response_model=schemas.ExtensionOut)
def update_extension(
    ext_id: int,
    data: schemas.ExtensionCreate,
    background: BackgroundTasks,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    ext = _get_ext(db, tenant, ext_id)
    ensure_number_free(db, tenant.id, data.number, Extension, ext.id)
    values = data.model_dump()
    if not values.get("secret"):
        values.pop("secret", None)
    for k, v in values.items():
        setattr(ext, k, v)
    audit(db, user, tenant.id, "ramal.alterar", ext.number)
    db.commit()
    schedule_apply(background)
    return _ext_out(ext, tenant)


@extensions_router.delete("/{ext_id}", status_code=204)
def delete_extension(
    ext_id: int,
    background: BackgroundTasks,
    tenant: Tenant = Depends(tenant_scope),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    ext = _get_ext(db, tenant, ext_id)
    db.delete(ext)
    audit(db, user, tenant.id, "ramal.excluir", ext.number)
    db.commit()
    schedule_apply(background)
