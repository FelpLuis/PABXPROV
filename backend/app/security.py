"""Autenticação: hash de senha (PBKDF2) e tokens JWT."""
import base64
import hashlib
import hmac
import ipaddress
import os
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import AppSession, User

_ITERATIONS = 240_000
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2${_ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt_b64, digest_b64 = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt_b64), int(iterations))
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except (ValueError, TypeError):
        return False


def generate_secret(length: int = 16) -> str:
    alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _allowed_networks() -> list:
    return [ipaddress.ip_network(i.strip(), strict=False) for i in get_settings().panel_allowed_ips.split(",") if i.strip()]


ALLOWED_NETWORKS = _allowed_networks()


def ip_allowed(host: str | None) -> bool:
    """Painel/API/webphone só para os IPs de PABX_PANEL_ALLOWED_IPS (vazio = todos). Loopback sempre."""
    if not ALLOWED_NETWORKS:
        return True
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    return ip.is_loopback or any(ip in net for net in ALLOWED_NETWORKS)


def user_from_token(token: str, db: Session) -> User | None:
    """Usuário ativo do token; token de sessão do app (sid) só vale enquanto a sessão não for revogada."""
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
        user = db.get(User, int(payload["sub"]))
        sid = payload.get("sid")
        if sid is not None:
            sess = db.get(AppSession, int(sid))
            if not sess or not user or sess.user_id != user.id:
                return None
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None
    return user if user and user.active else None


def create_token(user: User, sid: int | None = None) -> str:
    settings = get_settings()
    payload = {"sub": str(user.id), "role": user.role, "tenant_id": user.tenant_id}
    if sid is None:
        payload["exp"] = datetime.now(timezone.utc) + timedelta(minutes=settings.token_expire_minutes)
    else:
        payload["sid"] = sid  # sem prazo: vale até o administrador revogar
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    user = user_from_token(token, db)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciais inválidas", {"WWW-Authenticate": "Bearer"})
    return user


def require_roles(*roles: str):
    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Sem permissão")
        return user

    return checker


require_superadmin = require_roles("superadmin")
require_admin = require_roles("superadmin", "admin")
require_supervisor = require_roles("superadmin", "admin", "supervisor")


def resolve_tenant_id(user: User, tenant_id: int | None) -> int:
    """Superadmin escolhe a empresa via ?tenant_id=; demais usuários ficam presos à sua empresa."""
    if user.role == "superadmin":
        if tenant_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Informe tenant_id")
        return tenant_id
    if user.tenant_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Usuário sem empresa")
    return user.tenant_id
