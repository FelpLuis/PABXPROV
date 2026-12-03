"""Utilitários compartilhados pelas rotas: escopo de empresa, CRUD genérico, auditoria."""

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..asterisk.service import apply_config_sync
from ..db import get_db
from ..models import AuditLog, Extension, Intercom, Ivr, Queue, Tenant, User
from ..security import get_current_user, require_admin, resolve_tenant_id


def tenant_scope(
    tenant_id: int | None = Query(None, description="Obrigatório para o superadmin"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Tenant:
    tid = resolve_tenant_id(user, tenant_id)
    tenant = db.get(Tenant, tid)
    if not tenant:
        raise HTTPException(404, "Empresa não encontrada")
    return tenant


def audit(db: Session, user: User | None, tenant_id: int | None, action: str, detail: str | None = None) -> None:
    db.add(AuditLog(tenant_id=tenant_id, user_id=user.id if user else None, action=action, detail=detail))


def schedule_apply(background: BackgroundTasks) -> None:
    background.add_task(apply_config_sync)


def ensure_number_free(db: Session, tenant_id: int, number: str, model: Any = None, obj_id: int | None = None) -> None:
    """Ramais, filas, URAs e interfones compartilham o mesmo plano de numeração da empresa."""
    # trava a linha da empresa: duas criações simultâneas do mesmo número não passam juntas (PostgreSQL)
    db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
    for m, label in ((Extension, "ramal"), (Queue, "fila"), (Ivr, "URA"), (Intercom, "interfone")):
        q = select(m.id).where(m.tenant_id == tenant_id, m.number == number)
        if m is model and obj_id is not None:
            q = q.where(m.id != obj_id)
        if db.scalar(q):
            raise HTTPException(409, f"Número {number} já usado por um(a) {label}")


def crud_router(
    prefix: str,
    model: Any,
    in_schema: type[BaseModel],
    out_schema: type[BaseModel],
    label: str,
    numbered: bool = False,
    before_save: Callable[[Session, Tenant, dict, Any | None], None] | None = None,
    apply_on_change: bool = True,
) -> APIRouter:
    """Cria rotas list/get/create/update/delete restritas à empresa do usuário."""
    router = APIRouter(prefix=prefix, tags=[label])

    def _get(db: Session, tenant: Tenant, obj_id: int):
        obj = db.get(model, obj_id)
        if not obj or obj.tenant_id != tenant.id:
            raise HTTPException(404, f"{label} não encontrado(a)")
        return obj

    @router.get("", response_model=list[out_schema])
    def list_items(tenant: Tenant = Depends(tenant_scope), db: Session = Depends(get_db)):
        return db.scalars(select(model).where(model.tenant_id == tenant.id).order_by(model.id)).all()

    @router.get("/{obj_id}", response_model=out_schema)
    def get_item(obj_id: int, tenant: Tenant = Depends(tenant_scope), db: Session = Depends(get_db)):
        return _get(db, tenant, obj_id)

    @router.post("", response_model=out_schema, status_code=201)
    def create_item(
        data: in_schema,  # type: ignore[valid-type]
        background: BackgroundTasks,
        tenant: Tenant = Depends(tenant_scope),
        user: User = Depends(require_admin),
        db: Session = Depends(get_db),
    ):
        values = data.model_dump(mode="json")
        if numbered:
            ensure_number_free(db, tenant.id, values["number"])
        if before_save:
            before_save(db, tenant, values, None)
        obj = model(tenant_id=tenant.id, **values)
        db.add(obj)
        db.flush()
        audit(db, user, tenant.id, f"{label}.criar", f"id={obj.id}")
        db.commit()
        if apply_on_change:
            schedule_apply(background)
        return obj

    @router.put("/{obj_id}", response_model=out_schema)
    def update_item(
        obj_id: int,
        data: in_schema,  # type: ignore[valid-type]
        background: BackgroundTasks,
        tenant: Tenant = Depends(tenant_scope),
        user: User = Depends(require_admin),
        db: Session = Depends(get_db),
    ):
        obj = _get(db, tenant, obj_id)
        values = data.model_dump(mode="json")
        if numbered:
            ensure_number_free(db, tenant.id, values["number"], model, obj.id)
        if before_save:
            before_save(db, tenant, values, obj)
        for k, v in values.items():
            setattr(obj, k, v)
        audit(db, user, tenant.id, f"{label}.alterar", f"id={obj.id}")
        db.commit()
        if apply_on_change:
            schedule_apply(background)
        return obj

    @router.delete("/{obj_id}", status_code=204)
    def delete_item(
        obj_id: int,
        background: BackgroundTasks,
        tenant: Tenant = Depends(tenant_scope),
        user: User = Depends(require_admin),
        db: Session = Depends(get_db),
    ):
        obj = _get(db, tenant, obj_id)
        db.delete(obj)
        audit(db, user, tenant.id, f"{label}.excluir", f"id={obj_id}")
        db.commit()
        if apply_on_change:
            schedule_apply(background)

    return router
