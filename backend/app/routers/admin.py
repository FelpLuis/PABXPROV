"""Autenticação, empresas (revenda) e usuários."""
import logging
import time

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import schemas
from ..db import get_db
from ..models import AppSession, CallRecord, Campaign, Extension, Tenant, Trunk, User
from ..security import create_token, get_current_user, hash_password, require_admin, require_superadmin, verify_password
from .common import audit, schedule_apply
from .webphone import GatewayIn, _gateway_out, _my_gateway, delete_user_gateway, save_user_gateway

router = APIRouter()
log = logging.getLogger("pabx.auth")


# ---------------- auth ----------------
# Força bruta: no máximo 10 senhas erradas por IP a cada 15 min.
# shortcut: contagem em memória de um processo; se a API rodar com vários workers, mover para o banco/Redis
LOGIN_FAILS: dict[str, list[float]] = {}
LOGIN_MAX, LOGIN_WINDOW = 10, 15 * 60


@router.post("/auth/login", response_model=schemas.TokenOut, tags=["auth"])
def login(
    request: Request, form: OAuth2PasswordRequestForm = Depends(), persist: bool = False, db: Session = Depends(get_db)
):
    """persist=true (app do Windows): login sem prazo, encerrado só por "Revogar acesso" no painel."""
    ip = request.client.host if request.client else "?"
    now = time.monotonic()
    fails = [t for t in LOGIN_FAILS.get(ip, []) if now - t < LOGIN_WINDOW]
    if len(fails) >= LOGIN_MAX:
        raise HTTPException(429, "Muitas tentativas de login. Aguarde 15 minutos.")
    user = db.scalar(select(User).where(User.email == form.username.strip().lower()))
    if not user or not user.active or not verify_password(form.password, user.password_hash):
        LOGIN_FAILS[ip] = fails + [now]
        log.warning("Falha de login para %s de %s", form.username.strip()[:80], ip)
        raise HTTPException(401, "E-mail ou senha inválidos")
    LOGIN_FAILS.pop(ip, None)
    if user.tenant_id:
        tenant = db.get(Tenant, user.tenant_id)
        if not tenant or not tenant.active:
            raise HTTPException(403, "Empresa suspensa. Contate seu fornecedor.")
    sid = None
    if persist:
        sess = AppSession(user_id=user.id)
        db.add(sess)
        db.commit()
        sid = sess.id
    return schemas.TokenOut(access_token=create_token(user, sid), user=schemas.UserOut.model_validate(user))


@router.get("/auth/me", response_model=schemas.UserOut, tags=["auth"])
def me(user: User = Depends(get_current_user)):
    return user


# ---------------- empresas ----------------
@router.get("/tenants", response_model=list[schemas.TenantOut], tags=["empresas"])
def list_tenants(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Tenant).order_by(Tenant.name)
    if user.role != "superadmin":
        q = q.where(Tenant.id == user.tenant_id)
    return db.scalars(q).all()


@router.post("/tenants", response_model=schemas.TenantOut, status_code=201, tags=["empresas"])
def create_tenant(
    data: schemas.TenantCreate,
    background: BackgroundTasks,
    user: User = Depends(require_superadmin),
    db: Session = Depends(get_db),
):
    if db.scalar(select(Tenant.id).where(Tenant.slug == data.slug)):
        raise HTTPException(409, "Identificador (slug) já existe")
    values = data.model_dump(exclude={"admin_name", "admin_email", "admin_password"})
    tenant = Tenant(**values)
    db.add(tenant)
    db.flush()
    if data.admin_email and data.admin_password:
        email = data.admin_email.strip().lower()
        if db.scalar(select(User.id).where(User.email == email)):
            raise HTTPException(409, "E-mail do administrador já cadastrado")
        db.add(
            User(
                tenant_id=tenant.id,
                name=data.admin_name or data.name,
                email=email,
                password_hash=hash_password(data.admin_password),
                role="admin",
            )
        )
    audit(db, user, tenant.id, "empresa.criar", tenant.slug)
    db.commit()
    schedule_apply(background)
    return tenant


@router.put("/tenants/{tenant_id}", response_model=schemas.TenantOut, tags=["empresas"])
def update_tenant(
    tenant_id: int,
    data: schemas.TenantBase,
    background: BackgroundTasks,
    user: User = Depends(require_superadmin),
    db: Session = Depends(get_db),
):
    tenant = db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Empresa não encontrada")
    if data.slug != tenant.slug:
        raise HTTPException(422, "O identificador (slug) não pode ser alterado")
    for k, v in data.model_dump().items():
        setattr(tenant, k, v)
    audit(db, user, tenant.id, "empresa.alterar", tenant.slug)
    db.commit()
    schedule_apply(background)
    return tenant


@router.delete("/tenants/{tenant_id}", status_code=204, tags=["empresas"])
def delete_tenant(
    tenant_id: int, background: BackgroundTasks, user: User = Depends(require_superadmin), db: Session = Depends(get_db)
):
    tenant = db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Empresa não encontrada")
    db.delete(tenant)
    audit(db, user, None, "empresa.excluir", tenant.slug)
    db.commit()
    schedule_apply(background)


@router.get("/reseller/summary", tags=["empresas"])
def reseller_summary(user: User = Depends(require_superadmin), db: Session = Depends(get_db)):
    """Visão do revendedor: empresas, ramais, troncos, receita mensal."""
    tenants = db.scalars(select(Tenant).order_by(Tenant.name)).all()
    ext_counts = dict(db.execute(select(Extension.tenant_id, func.count()).group_by(Extension.tenant_id)).all())
    trunk_counts = dict(db.execute(select(Trunk.tenant_id, func.count()).group_by(Trunk.tenant_id)).all())
    call_counts = dict(db.execute(select(CallRecord.tenant_id, func.count()).group_by(CallRecord.tenant_id)).all())
    camp_counts = dict(db.execute(select(Campaign.tenant_id, func.count()).group_by(Campaign.tenant_id)).all())
    rows = [
        {
            "id": t.id,
            "name": t.name,
            "slug": t.slug,
            "active": t.active,
            "extensions": ext_counts.get(t.id, 0),
            "max_extensions": t.max_extensions,
            "trunks": trunk_counts.get(t.id, 0),
            "calls": call_counts.get(t.id, 0),
            "campaigns": camp_counts.get(t.id, 0),
            "monthly_price": t.monthly_price,
        }
        for t in tenants
    ]
    return {
        "tenants": rows,
        "total_tenants": len(tenants),
        "active_tenants": sum(1 for t in tenants if t.active),
        "monthly_revenue": round(sum(t.monthly_price for t in tenants if t.active), 2),
        "total_extensions": sum(ext_counts.values()),
    }


# ---------------- usuários ----------------
def _scope_user_query(user: User, tenant_id: int | None):
    q = select(User).order_by(User.name)
    if user.role == "superadmin":
        if tenant_id is not None:
            q = q.where(User.tenant_id == tenant_id)
    else:
        q = q.where(User.tenant_id == user.tenant_id)
    return q


def _check_user_payload(actor: User, data: schemas.UserBase, db: Session) -> None:
    if actor.role != "superadmin":
        if data.role == "superadmin":
            raise HTTPException(403, "Sem permissão para criar superadmin")
        data.tenant_id = actor.tenant_id
    elif data.role != "superadmin" and data.tenant_id is None:
        raise HTTPException(422, "Informe a empresa do usuário")
    if data.role == "superadmin":
        data.tenant_id = None
    if data.extension_id:
        ext = db.get(Extension, data.extension_id)
        if not ext or ext.tenant_id != data.tenant_id:
            raise HTTPException(422, "Ramal inválido")


@router.get("/users", response_model=list[schemas.UserOut], tags=["usuários"])
def list_users(
    tenant_id: int | None = Query(None), user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    return db.scalars(_scope_user_query(user, tenant_id)).all()


@router.post("/users", response_model=schemas.UserOut, status_code=201, tags=["usuários"])
def create_user(
    data: schemas.UserCreate, background: BackgroundTasks, user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    _check_user_payload(user, data, db)
    email = data.email.strip().lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "E-mail já cadastrado")
    new = User(**data.model_dump(exclude={"password", "email"}), email=email, password_hash=hash_password(data.password))
    db.add(new)
    audit(db, user, new.tenant_id, "usuario.criar", email)
    db.commit()
    if new.extension_id:
        schedule_apply(background)  # supervisor com ramal já pode escutar por código
    return new


@router.put("/users/{user_id}", response_model=schemas.UserOut, tags=["usuários"])
def update_user(
    user_id: int, data: schemas.UserUpdate, background: BackgroundTasks,
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if not target or (user.role != "superadmin" and target.tenant_id != user.tenant_id):
        raise HTTPException(404, "Usuário não encontrado")
    _check_user_payload(user, data, db)
    email = data.email.strip().lower()
    if db.scalar(select(User.id).where(User.email == email, User.id != user_id)):
        raise HTTPException(409, "E-mail já cadastrado")
    # ramal, papel ou ativo mudam o dialplan: webphone de "outro PABX" e quem pode escutar por código (*5)
    relink = (target.extension_id, target.role, target.active) != (data.extension_id, data.role, data.active)
    for k, v in data.model_dump(exclude={"password", "email"}).items():
        setattr(target, k, v)
    target.email = email
    if data.password:
        target.password_hash = hash_password(data.password)
    db.commit()
    if relink:
        schedule_apply(background)
    return target


@router.delete("/users/{user_id}", status_code=204, tags=["usuários"])
def delete_user(
    user_id: int, background: BackgroundTasks, user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    target = db.get(User, user_id)
    if not target or (user.role != "superadmin" and target.tenant_id != user.tenant_id):
        raise HTTPException(404, "Usuário não encontrado")
    if target.id == user.id:
        raise HTTPException(422, "Você não pode excluir a si mesmo")
    delete_user_gateway(target, db)
    db.delete(target)
    db.commit()
    schedule_apply(background)  # tira o acesso à escuta por código


# ---------------- PABX externo do usuário (ex.: Erasoft) ----------------
def _target_user(user_id: int, user: User, db: Session) -> User:
    target = db.get(User, user_id)
    if not target or (user.role != "superadmin" and target.tenant_id != user.tenant_id):
        raise HTTPException(404, "Usuário não encontrado")
    return target


@router.post("/users/{user_id}/revoke", tags=["usuários"])
def revoke_user_sessions(user_id: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Desloga o usuário dos apps do Windows (logins sem prazo)."""
    target = _target_user(user_id, user, db)
    n = db.query(AppSession).filter(AppSession.user_id == target.id).delete()
    audit(db, user, target.tenant_id, "usuario.revogar", target.email)
    db.commit()
    return {"revoked": n}


@router.get("/users/{user_id}/gateway", tags=["usuários"])
def get_user_gateway(user_id: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    gw = _my_gateway(_target_user(user_id, user, db), db)
    if not gw:
        return None
    out = _gateway_out(gw, db)
    for k in ("sip_username", "sip_password", "intercoms"):  # credenciais do webphone ficam só com o próprio usuário
        out.pop(k)
    return out


@router.put("/users/{user_id}/gateway", tags=["usuários"])
def put_user_gateway(
    user_id: int, data: GatewayIn, background: BackgroundTasks, user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    target = _target_user(user_id, user, db)
    save_user_gateway(target, data, db)
    audit(db, user, target.tenant_id, "usuario.pabx_externo", f"{target.email} -> {data.username}@{data.host}")
    db.commit()
    schedule_apply(background)
    return get_user_gateway(user_id, user, db)


@router.delete("/users/{user_id}/gateway", status_code=204, tags=["usuários"])
def del_user_gateway(user_id: int, background: BackgroundTasks, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    if delete_user_gateway(_target_user(user_id, user, db), db):
        schedule_apply(background)
