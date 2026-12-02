"""Status do sistema e aplicação manual da configuração."""
import asyncio

from fastapi import APIRouter, Depends

from ..asterisk.ami import get_ami
from ..asterisk.service import apply_config_sync
from ..config import get_settings
from ..dialer.engine import get_engine
from ..models import User
from ..security import get_current_user, require_superadmin

router = APIRouter(prefix="/system", tags=["sistema"])


@router.get("/status")
def status(user: User = Depends(get_current_user)):
    ami = get_ami()
    engine = get_engine()
    s = get_settings()
    return {
        "app": s.app_name,
        "asterisk_connected": bool(ami and ami.connected),
        "dialer_running": engine is not None,
        "dialer_active_calls": engine.active_count() if engine else 0,
        "sip_host": s.sip_public_host,
        "sip_port": s.sip_port,
    }


@router.post("/apply")
async def apply(user: User = Depends(require_superadmin)):
    """Regera todos os arquivos do Asterisk e recarrega os módulos."""
    return await asyncio.to_thread(apply_config_sync)


@router.get("/asterisk/{what}")
async def asterisk_info(what: str, user: User = Depends(require_superadmin)):
    """Diagnóstico (somente revendedor): registrations | contacts | channels."""
    commands = {
        "registrations": "pjsip show registrations",
        "contacts": "pjsip show contacts",
        "channels": "core show channels",
        "version": "core show version",
    }
    ami = get_ami()
    if what not in commands or not ami or not ami.connected:
        return {"output": "Indisponível"}
    return {"output": await ami.command(commands[what])}
