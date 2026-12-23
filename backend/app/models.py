"""Modelos de dados do PABX multiempresa (revenda)."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Revenda / empresas
# ---------------------------------------------------------------------------
class Tenant(Base):
    """Empresa cliente da revenda. Cada uma tem seu próprio contexto no Asterisk."""

    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    document: Mapped[str | None] = mapped_column(String(32))  # CNPJ/CPF
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Limites do plano vendido
    max_extensions: Mapped[int] = mapped_column(Integer, default=10)
    max_trunks: Mapped[int] = mapped_column(Integer, default=2)
    max_channels: Mapped[int] = mapped_column(Integer, default=10)
    max_dialer_channels: Mapped[int] = mapped_column(Integer, default=5)
    record_calls: Mapped[bool] = mapped_column(Boolean, default=True)
    monthly_price: Mapped[float] = mapped_column(Float, default=0.0)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    extensions: Mapped[list[Extension]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    trunks: Mapped[list[Trunk]] = relationship(back_populates="tenant", cascade="all, delete-orphan")


class User(Base):
    """Usuário do painel. role: superadmin (revendedor), admin (empresa), supervisor, agent."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(20), default="admin")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    extension_id: Mapped[int | None] = mapped_column(ForeignKey("extensions.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class IntercomHttp(Base):
    """Abertura da porta pela API HTTP do porteiro (ex.: Hikvision ISAPI), feita pelo servidor.
    number confere que a linha ainda é do mesmo interfone (ids podem ser reaproveitados no SQLite)."""

    __tablename__ = "intercom_http"

    intercom_id: Mapped[int] = mapped_column(ForeignKey("intercoms.id", ondelete="CASCADE"), primary_key=True)
    number: Mapped[str] = mapped_column(String(10))
    url: Mapped[str] = mapped_column(String(300))
    username: Mapped[str] = mapped_column(String(80))
    password: Mapped[str] = mapped_column(String(120))


class AppSession(Base):
    """Login do app do Windows: não expira; só sai quando o administrador revoga (apaga a linha)."""

    __tablename__ = "app_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------------------
# Telefonia
# ---------------------------------------------------------------------------
class Extension(Base):
    __tablename__ = "extensions"
    __table_args__ = (UniqueConstraint("tenant_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(120))
    secret: Mapped[str] = mapped_column(String(64))
    callerid_external: Mapped[str | None] = mapped_column(String(32))
    max_contacts: Mapped[int] = mapped_column(Integer, default=2)
    record_calls: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_external: Mapped[bool] = mapped_column(Boolean, default=True)
    webrtc: Mapped[bool] = mapped_column(Boolean, default=False)
    ring_timeout: Mapped[int] = mapped_column(Integer, default=30)
    # destino quando não atende (ex.: fila, outro ramal)
    noanswer_dest_type: Mapped[str | None] = mapped_column(String(20))
    noanswer_dest_value: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    tenant: Mapped[Tenant] = relationship(back_populates="extensions")

    @property
    def endpoint(self) -> str:
        return f"{self.tenant.slug}_{self.number}"


class Trunk(Base):
    """Linha tronco SIP (operadora). Pode registrar ou ser autenticada por IP."""

    __tablename__ = "trunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    host: Mapped[str] = mapped_column(String(120))
    port: Mapped[int] = mapped_column(Integer, default=5060)
    transport: Mapped[str] = mapped_column(String(10), default="udp")
    username: Mapped[str | None] = mapped_column(String(80))
    secret: Mapped[str | None] = mapped_column(String(120))
    auth_username: Mapped[str | None] = mapped_column(String(80))
    from_user: Mapped[str | None] = mapped_column(String(80))
    from_domain: Mapped[str | None] = mapped_column(String(120))
    registration: Mapped[bool] = mapped_column(Boolean, default=True)
    match_ips: Mapped[str | None] = mapped_column(String(255))  # IPs da operadora (separados por vírgula)
    codecs: Mapped[str] = mapped_column(String(80), default="alaw,ulaw,g729")
    max_channels: Mapped[int] = mapped_column(Integer, default=30)
    dial_prefix: Mapped[str | None] = mapped_column(String(10))  # prefixo adicionado na discagem
    callerid: Mapped[str | None] = mapped_column(String(32))
    # Destino padrão para chamadas recebidas sem DID cadastrado
    default_dest_type: Mapped[str | None] = mapped_column(String(20))
    default_dest_value: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    tenant: Mapped[Tenant] = relationship(back_populates="trunks")

    @property
    def endpoint(self) -> str:
        return f"trunk_{self.tenant.slug}_{self.id}"


class InboundRoute(Base):
    """Roteamento de DID (número recebido) para um destino."""

    __tablename__ = "inbound_routes"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    trunk_id: Mapped[int | None] = mapped_column(ForeignKey("trunks.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    did: Mapped[str] = mapped_column(String(32))
    dest_type: Mapped[str] = mapped_column(String(20))  # extension|queue|ivr|hangup
    dest_value: Mapped[str | None] = mapped_column(String(32))
    # Horário de atendimento (opcional)
    business_hours: Mapped[dict | None] = mapped_column(JSON)  # {"days":[1..7],"start":"08:00","end":"18:00"}
    closed_dest_type: Mapped[str | None] = mapped_column(String(20))
    closed_dest_value: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class OutboundRoute(Base):
    """Rota de saída: padrões de discagem -> troncos (em ordem de failover)."""

    __tablename__ = "outbound_routes"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    patterns: Mapped[list] = mapped_column(JSON, default=list)  # ex.: ["_0XX9XXXXXXXX", "_9XXXXXXXX"]
    strip_digits: Mapped[int] = mapped_column(Integer, default=0)
    prepend: Mapped[str | None] = mapped_column(String(16))
    trunk_ids: Mapped[list] = mapped_column(JSON, default=list)
    priority: Mapped[int] = mapped_column(Integer, default=10)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Intercom(Base):
    """Porteiro/interfone IP (ex.: Intelbras XPE): tronco SIP virtual que chama qualquer número interno."""

    __tablename__ = "intercoms"

    @property
    def sip_user(self) -> str:
        """Usuário SIP só com números (porteiros Intelbras não aceitam letras) e único no servidor inteiro."""
        return str(80000 + self.id)

    def endpoint(self, slug: str) -> str:
        """Com registro o endpoint tem o nome do usuário numérico (o Asterisk acha o aparelho pelo usuário);
        por IP fica {empresa}_{número}."""
        return f"{slug}_{self.number}" if self.auth_mode == "ip" and self.ip_address else self.sip_user
    __table_args__ = (UniqueConstraint("tenant_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(120))
    secret: Mapped[str] = mapped_column(String(64))
    auth_mode: Mapped[str] = mapped_column(String(10), default="register")  # register | ip
    ip_address: Mapped[str | None] = mapped_column(String(45))
    dtmf_mode: Mapped[str] = mapped_column(String(10), default="info")
    video: Mapped[bool] = mapped_column(Boolean, default=True)
    door_code: Mapped[str | None] = mapped_column(String(10))  # informativo: código DTMF de abertura configurado no porteiro
    dest_type: Mapped[str | None] = mapped_column(String(20))  # destino quando o porteiro chama sem número
    dest_value: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SipGateway(Base):
    """Conta SIP de outro PABX sem WebSocket (ex.: Erasoft): o Asterisk registra nela, como um softphone,
    e faz a ponte com o webphone do usuário (WebRTC <-> SIP UDP/TCP)."""

    __tablename__ = "sip_gateways"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    host: Mapped[str] = mapped_column(String(120))
    port: Mapped[int] = mapped_column(Integer, default=5060)
    transport: Mapped[str] = mapped_column(String(10), default="udp")
    username: Mapped[str] = mapped_column(String(80))
    auth_username: Mapped[str | None] = mapped_column(String(80))
    password: Mapped[str] = mapped_column(String(120))  # da conta externa (o Asterisk precisa dela para registrar)
    display_name: Mapped[str | None] = mapped_column(String(80))
    secret: Mapped[str] = mapped_column(String(40))  # senha do endpoint WebRTC gw_{id}w, só para o dono

    @property
    def endpoint(self) -> str:
        return f"gw_{self.id}"


class Queue(Base):
    """Fila de atendimento (call center)."""

    __tablename__ = "queues"
    __table_args__ = (UniqueConstraint("tenant_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(80))
    strategy: Mapped[str] = mapped_column(String(20), default="rrmemory")
    timeout: Mapped[int] = mapped_column(Integer, default=20)
    max_wait: Mapped[int] = mapped_column(Integer, default=300)
    wrapup_time: Mapped[int] = mapped_column(Integer, default=5)
    announce_audio_id: Mapped[int | None] = mapped_column(ForeignKey("audio_files.id", ondelete="SET NULL"))
    member_extension_ids: Mapped[list] = mapped_column(JSON, default=list)
    failover_dest_type: Mapped[str | None] = mapped_column(String(20))
    failover_dest_value: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class AudioFile(Base):
    __tablename__ = "audio_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    filename: Mapped[str] = mapped_column(String(200))  # caminho relativo em sounds_dir, sem extensão
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Ivr(Base):
    """URA: toca um áudio e direciona conforme a tecla digitada."""

    __tablename__ = "ivrs"
    __table_args__ = (UniqueConstraint("tenant_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(80))
    audio_id: Mapped[int | None] = mapped_column(ForeignKey("audio_files.id", ondelete="SET NULL"))
    timeout: Mapped[int] = mapped_column(Integer, default=5)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    # [{"digit":"1","dest_type":"queue","dest_value":"600"}]
    options: Mapped[list] = mapped_column(JSON, default=list)
    timeout_dest_type: Mapped[str | None] = mapped_column(String(20))
    timeout_dest_value: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------------------
# Registro de chamadas (CDR)
# ---------------------------------------------------------------------------
class CallRecord(Base):
    __tablename__ = "call_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="SET NULL"), index=True)
    uniqueid: Mapped[str] = mapped_column(String(64), index=True)
    linkedid: Mapped[str | None] = mapped_column(String(64), index=True)
    start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    answer: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    src: Mapped[str | None] = mapped_column(String(64), index=True)
    dst: Mapped[str | None] = mapped_column(String(64), index=True)
    callerid: Mapped[str | None] = mapped_column(String(128))
    direction: Mapped[str | None] = mapped_column(String(16))  # inbound|outbound|internal|dialer
    channel: Mapped[str | None] = mapped_column(String(128))
    dstchannel: Mapped[str | None] = mapped_column(String(128))
    context: Mapped[str | None] = mapped_column(String(80))
    lastapp: Mapped[str | None] = mapped_column(String(40))
    duration: Mapped[int] = mapped_column(Integer, default=0)
    billsec: Mapped[int] = mapped_column(Integer, default=0)
    disposition: Mapped[str | None] = mapped_column(String(20), index=True)
    recording: Mapped[str | None] = mapped_column(String(255))
    campaign_id: Mapped[int | None] = mapped_column(Integer, index=True)
    contact_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------------------
# Discador / cobrança
# ---------------------------------------------------------------------------
class IxcIntegration(Base):
    """Credenciais do IXC Provedor de cada empresa."""

    __tablename__ = "ixc_integrations"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), unique=True)
    base_url: Mapped[str] = mapped_column(String(200))  # https://ixc.seuprovedor.com.br
    user_id: Mapped[str] = mapped_column(String(20))
    token: Mapped[str] = mapped_column(String(200))
    verify_ssl: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    client_url: Mapped[str | None] = mapped_column(String(300))  # tela do cadastro do cliente, com {id}
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft|running|paused|finished
    trunk_id: Mapped[int | None] = mapped_column(ForeignKey("trunks.id", ondelete="SET NULL"))
    callerid: Mapped[str | None] = mapped_column(String(32))
    max_channels: Mapped[int] = mapped_column(Integer, default=3)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    retry_interval_min: Mapped[int] = mapped_column(Integer, default=60)
    ring_timeout: Mapped[int] = mapped_column(Integer, default=30)
    # Janela de discagem
    schedule_days: Mapped[list] = mapped_column(JSON, default=lambda: [1, 2, 3, 4, 5, 6])  # 1=seg ... 7=dom
    schedule_start: Mapped[str] = mapped_column(String(5), default="08:00")
    schedule_end: Mapped[str] = mapped_column(String(5), default="20:00")
    amd_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Call flow (ver dialer/flow.py)
    flow: Mapped[dict] = mapped_column(JSON, default=dict)
    # Origem dos contatos
    source: Mapped[str] = mapped_column(String(16), default="ixc")  # ixc|manual
    ixc_filters: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CampaignContact(Base):
    __tablename__ = "campaign_contacts"
    __table_args__ = (UniqueConstraint("campaign_id", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(40))  # id do cliente no IXC
    name: Mapped[str] = mapped_column(String(160))
    document: Mapped[str | None] = mapped_column(String(32))
    phones: Mapped[list] = mapped_column(JSON, default=list)
    amount_due: Mapped[float] = mapped_column(Float, default=0.0)
    oldest_due_date: Mapped[str | None] = mapped_column(String(10))
    invoices: Mapped[list] = mapped_column(JSON, default=list)
    # pending|dialing|answered|completed|failed|no_answer|busy|transferred|promise|optout|paid
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    phone_index: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[str | None] = mapped_column(String(60))
    last_dtmf: Mapped[str | None] = mapped_column(String(10))
    last_call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(Integer, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(80))
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Setting(Base):
    """Configurações globais (chave/valor), ex.: identidade visual."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
