"""PABX Cloud - API + painel web."""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect, select, text

from .asterisk.ami import AMIClient, set_ami
from .asterisk.service import apply_config_sync, register_handlers
from .config import get_settings
from .db import Base, SessionLocal, engine
from .dialer.engine import DialerEngine, set_engine
from .models import User
from .routers import admin, branding, calls, dialer, system, telephony, webphone
from .security import hash_password, ip_allowed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("pabx")

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
DOWNLOADS_DIR = FRONTEND_DIR.parent / "downloads"  # apps do webphone gerados por install/build-apps.sh


# colunas criadas depois da tabela: create_all não altera tabela existente
NEW_COLUMNS = {"ixc_integrations": {"client_url": "VARCHAR(300)"}}


def init_db() -> None:
    Base.metadata.create_all(engine)
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in NEW_COLUMNS.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols.items():
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
    s = get_settings()
    with SessionLocal() as db:
        if not db.scalar(select(User.id).where(User.role == "superadmin")):
            db.add(
                User(
                    name="Administrador",
                    email=s.admin_email.lower(),
                    password_hash=hash_password(s.admin_password),
                    role="superadmin",
                )
            )
            db.commit()
            log.info("Superadmin criado: %s", s.admin_email)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    init_db()
    ami = dialer_engine = None
    if s.ami_enabled:
        ami = AMIClient(s.ami_host, s.ami_port, s.ami_user, s.ami_secret)
        register_handlers(ami)
        set_ami(ami)
        await ami.start()
        if s.dialer_enabled:
            dialer_engine = DialerEngine(ami)
            set_engine(dialer_engine)
            await dialer_engine.start()
        # gera a configuração assim que o Asterisk estiver conectado
        asyncio.create_task(_initial_apply(ami))
    yield
    if dialer_engine:
        await dialer_engine.stop()
    if ami:
        await ami.stop()
    set_ami(None)
    set_engine(None)


async def _initial_apply(ami: AMIClient) -> None:
    for _ in range(60):
        if ami.connected:
            break
        await asyncio.sleep(2)
    try:
        await asyncio.to_thread(apply_config_sync)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao aplicar configuração inicial")


app = FastAPI(title="PABX Cloud", version="1.0.0", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

@app.middleware("http")
async def restrict_by_ip(request: Request, call_next):
    """Bloqueia o painel/API para IPs fora de PABX_PANEL_ALLOWED_IPS (quando configurado)."""
    host = request.client.host if request.client else None
    if not ip_allowed(host):
        log.warning("Acesso ao painel bloqueado para %s", host)
        return PlainTextResponse("Acesso não autorizado a partir deste endereço IP.", status_code=403)
    response = await call_next(request)
    if not request.url.path.startswith(("/api/", "/downloads/")):
        # páginas e /static sempre revalidadas (ETag → 304): após atualizar, o navegador não mistura HTML novo com CSS/JS antigo
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


for r in (
    admin.router,
    branding.router,
    telephony.extensions_router,
    telephony.trunks_router,
    telephony.inbound_router,
    telephony.outbound_router,
    telephony.queues_router,
    telephony.ivrs_router,
    telephony.intercoms_router,
    webphone.router,
    calls.router,
    dialer.router,
    system.router,
):
    app.include_router(r, prefix="/api")


@app.get("/api/health", include_in_schema=False)
def health():
    return {"ok": True}


if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
    if DOWNLOADS_DIR.is_dir():  # criada pelo install.sh (a API roda sem permissão para criar em /opt/pabx)
        app.mount("/downloads", StaticFiles(directory=DOWNLOADS_DIR), name="downloads")

    @app.get("/", include_in_schema=False)
    @app.get("/webphone", include_in_schema=False)  # mesmo app em modo só-webphone (janela própria / PWA)
    def index():
        return FileResponse(FRONTEND_DIR / "index.html")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(FRONTEND_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(FRONTEND_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})
