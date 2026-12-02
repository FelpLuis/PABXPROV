"""Identidade visual do painel (white-label): nome, cores, logo e contatos."""
import base64

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Setting, User
from ..security import require_superadmin
from .common import audit

router = APIRouter(prefix="/branding", tags=["identidade visual"])

HEX = r"^#[0-9a-fA-F]{6}$"
# Valores provisórios: substitua pelas cores/logo oficiais da UPDOWN no painel (Sistema > Identidade visual)
DEFAULTS = {
    "company_name": "UPDOWN Telecom",
    "product_name": "PABX em Nuvem",
    "tagline": "Telefonia em nuvem para o seu negócio",
    "primary_color": "#1650d8",
    "accent_color": "#0fb5ae",
    "sidebar_color": "#0b1530",
    "logo": None,
    "logo_dark": None,
    "support_phone": "",
    "support_email": "",
    "website": "",
}
MAX_LOGO_BYTES = 512 * 1024
LOGO_TYPES = {"image/png", "image/svg+xml", "image/jpeg", "image/webp"}


class BrandingIn(BaseModel):
    company_name: str = Field(min_length=1, max_length=80)
    product_name: str = Field("", max_length=80)
    tagline: str = Field("", max_length=160)
    primary_color: str = Field(pattern=HEX)
    accent_color: str = Field(pattern=HEX)
    sidebar_color: str = Field(pattern=HEX)
    support_phone: str = Field("", max_length=40)
    support_email: str = Field("", max_length=120)
    website: str = Field("", max_length=200)


def get_branding(db: Session) -> dict:
    row = db.get(Setting, "branding")
    return {**DEFAULTS, **(row.value if row else {})}


def _save(db: Session, data: dict) -> dict:
    row = db.get(Setting, "branding")
    if row is None:
        row = Setting(key="branding", value={})
        db.add(row)
    row.value = {**(row.value or {}), **data}
    db.commit()
    return get_branding(db)


@router.get("")
def read_branding(db: Session = Depends(get_db)):
    """Público: a tela de login também usa a identidade visual."""
    return get_branding(db)


@router.put("")
def update_branding(data: BrandingIn, user: User = Depends(require_superadmin), db: Session = Depends(get_db)):
    audit(db, user, None, "branding.alterar", data.company_name)
    return _save(db, data.model_dump())


@router.post("/logo")
def upload_logo(
    variant: str = "light",
    file: UploadFile = File(...),
    user: User = Depends(require_superadmin),
    db: Session = Depends(get_db),
):
    """variant=light (fundo claro) ou dark (fundo escuro / menu lateral)."""
    if variant not in ("light", "dark"):
        raise HTTPException(422, "variant deve ser light ou dark")
    if file.content_type not in LOGO_TYPES:
        raise HTTPException(422, "Envie PNG, SVG, JPG ou WEBP")
    content = file.file.read(MAX_LOGO_BYTES + 1)
    if len(content) > MAX_LOGO_BYTES:
        raise HTTPException(422, "Logo deve ter no máximo 512 KB")
    data_url = f"data:{file.content_type};base64,{base64.b64encode(content).decode()}"
    key = "logo" if variant == "light" else "logo_dark"
    audit(db, user, None, "branding.logo", variant)
    return _save(db, {key: data_url})


@router.delete("/logo")
def delete_logo(variant: str = "light", user: User = Depends(require_superadmin), db: Session = Depends(get_db)):
    return _save(db, {"logo" if variant == "light" else "logo_dark": None})
