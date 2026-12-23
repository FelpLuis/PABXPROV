"""Schemas (Pydantic) de entrada e saída da API."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DestType = Literal["extension", "queue", "ivr", "external", "hangup"]
NUM_RE = re.compile(r"^[0-9]{2,8}$")


def _check_number(v: str) -> str:
    if not NUM_RE.match(v):
        raise ValueError("Use apenas dígitos (2 a 8)")
    return v


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------- auth ----------------
class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserBase(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=160)
    role: Literal["superadmin", "admin", "supervisor", "agent"] = "admin"
    active: bool = True
    tenant_id: int | None = None
    extension_id: int | None = None


class UserCreate(UserBase):
    password: str = Field(min_length=6)


class UserUpdate(UserBase):
    password: str | None = Field(default=None, min_length=6)


class UserOut(ORM, UserBase):
    id: int


# ---------------- tenants ----------------
class TenantBase(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=20, pattern=r"^[a-z][a-z0-9]{1,19}$")
    document: str | None = None
    active: bool = True
    max_extensions: int = Field(10, ge=1, le=10000)
    max_trunks: int = Field(2, ge=0, le=500)
    max_channels: int = Field(10, ge=1, le=5000)
    max_dialer_channels: int = Field(5, ge=0, le=1000)
    record_calls: bool = True
    monthly_price: float = 0.0
    notes: str | None = None


class TenantCreate(TenantBase):
    admin_name: str | None = None
    admin_email: str | None = None
    admin_password: str | None = Field(default=None, min_length=6)


class TenantOut(ORM, TenantBase):
    id: int
    created_at: datetime


# ---------------- extensions ----------------
class ExtensionBase(BaseModel):
    number: str
    name: str = Field(min_length=1, max_length=120)
    callerid_external: str | None = None
    max_contacts: int = Field(2, ge=1, le=10)
    record_calls: bool = True
    allow_external: bool = True
    ring_timeout: int = Field(30, ge=5, le=300)
    noanswer_dest_type: DestType | None = None
    noanswer_dest_value: str | None = None
    active: bool = True

    _num = field_validator("number")(_check_number)


class ExtensionCreate(ExtensionBase):
    secret: str | None = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9]+$")


class ExtensionOut(ORM, ExtensionBase):
    id: int
    tenant_id: int
    sip_username: str | None = None


# ---------------- trunks ----------------
class TrunkBase(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    host: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9.\-]+$")
    port: int = Field(5060, ge=1, le=65535)
    transport: Literal["udp", "tcp", "tls"] = "udp"
    username: str | None = None
    secret: str | None = None
    auth_username: str | None = None
    from_user: str | None = None
    from_domain: str | None = None
    registration: bool = True
    match_ips: str | None = None
    codecs: str = "alaw,ulaw,g729"
    max_channels: int = Field(30, ge=1, le=5000)
    dial_prefix: str | None = Field(default=None, pattern=r"^[0-9+#*]*$")
    callerid: str | None = None
    default_dest_type: DestType | None = None
    default_dest_value: str | None = None
    active: bool = True


class TrunkOut(ORM, TrunkBase):
    id: int
    tenant_id: int
    secret: str | None = Field(default=None, exclude=True)  # senha da operadora nunca sai da API


# ---------------- routes ----------------
class BusinessHours(BaseModel):
    days: list[int] = [1, 2, 3, 4, 5]
    start: str = Field("08:00", pattern=r"^\d{2}:\d{2}$")
    end: str = Field("18:00", pattern=r"^\d{2}:\d{2}$")


class InboundRouteBase(BaseModel):
    name: str
    did: str = Field(min_length=1, max_length=32, pattern=r"^\+?[0-9A-Za-z]+$")
    trunk_id: int | None = None
    dest_type: DestType
    dest_value: str | None = None
    business_hours: BusinessHours | None = None
    closed_dest_type: DestType | None = None
    closed_dest_value: str | None = None
    active: bool = True


class InboundRouteOut(ORM, InboundRouteBase):
    id: int
    tenant_id: int


class OutboundRouteBase(BaseModel):
    name: str
    patterns: list[str] = Field(min_length=1)
    strip_digits: int = Field(0, ge=0, le=10)
    prepend: str | None = Field(default=None, pattern=r"^[0-9+]*$")
    trunk_ids: list[int] = Field(min_length=1)
    priority: int = 10
    active: bool = True

    @field_validator("patterns")
    @classmethod
    def _patterns(cls, v: list[str]) -> list[str]:
        for p in v:
            if not re.match(r"^_?[0-9XZN.!\[\]\-+*#]+$", p):
                raise ValueError(f"Padrão inválido: {p}")
        return v


class OutboundRouteOut(ORM, OutboundRouteBase):
    id: int
    tenant_id: int


# ---------------- queues / ivr / audio ----------------
class QueueBase(BaseModel):
    number: str
    name: str
    strategy: Literal["ringall", "leastrecent", "fewestcalls", "random", "rrmemory", "linear", "wrandom"] = "rrmemory"
    timeout: int = Field(20, ge=5, le=300)
    max_wait: int = Field(300, ge=10, le=7200)
    wrapup_time: int = Field(5, ge=0, le=600)
    announce_audio_id: int | None = None
    member_extension_ids: list[int] = []
    failover_dest_type: DestType | None = None
    failover_dest_value: str | None = None
    active: bool = True

    _num = field_validator("number")(_check_number)


class QueueOut(ORM, QueueBase):
    id: int
    tenant_id: int


class IvrOption(BaseModel):
    digit: str = Field(pattern=r"^[0-9*#]$")
    dest_type: DestType
    dest_value: str | None = None


class IvrBase(BaseModel):
    number: str
    name: str
    audio_id: int | None = None
    timeout: int = Field(5, ge=1, le=60)
    max_retries: int = Field(2, ge=0, le=10)
    options: list[IvrOption] = []
    timeout_dest_type: DestType | None = None
    timeout_dest_value: str | None = None
    active: bool = True

    _num = field_validator("number")(_check_number)


class IntercomBase(BaseModel):
    number: str
    name: str = Field(min_length=1, max_length=120)
    secret: str | None = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9]+$")
    auth_mode: Literal["register", "ip"] = "register"
    ip_address: str | None = Field(default=None, pattern=r"^\d{1,3}(\.\d{1,3}){3}$")
    dtmf_mode: Literal["rfc4733", "info", "inband", "auto"] = "info"
    video: bool = True
    door_code: str | None = Field(default=None, max_length=10, pattern=r"^[0-9*#]*$")
    dest_type: DestType | None = None
    dest_value: str | None = None
    active: bool = True

    _num = field_validator("number")(_check_number)


class IntercomOut(ORM, IntercomBase):
    id: int
    tenant_id: int
    secret: str | None = Field(default=None, exclude=True)  # senha só em /intercoms/{id}/provisioning (admin)
    sip_user: str


class IvrOut(ORM, IvrBase):
    id: int
    tenant_id: int


class AudioOut(ORM):
    id: int
    tenant_id: int
    name: str
    filename: str
    created_at: datetime


# ---------------- CDR ----------------
class CallRecordOut(ORM):
    id: int
    tenant_id: int | None
    uniqueid: str
    start: datetime | None
    answer: datetime | None
    end: datetime | None
    src: str | None
    dst: str | None
    callerid: str | None
    direction: str | None
    channel: str | None
    dstchannel: str | None
    duration: int
    billsec: int
    disposition: str | None
    recording: str | None
    campaign_id: int | None
    contact_id: int | None


# ---------------- dialer ----------------
class FlowOption(BaseModel):
    digit: str = Field(pattern=r"^[0-9*#]$")
    action: Literal["transfer", "hangup", "repeat"] = "hangup"
    dest_type: DestType | None = None
    dest_value: str | None = None
    audio_id: int | None = None
    result: Literal["transferred", "promise", "optout", "callback", "completed", "paid_claimed"] = "completed"


class CallFlow(BaseModel):
    mode: Literal["ivr", "queue", "trunk_queue"] = "ivr"  # trunk_queue: fila do PABX externo, discada pelo tronco
    queue: str | None = None
    intro_audio_id: int | None = None
    audio_ids: list[int] = []
    say_amount: bool = False
    timeout: int = Field(6, ge=1, le=30)
    max_retries: int = Field(2, ge=0, le=5)
    options: list[FlowOption] = []
    machine_audio_id: int | None = None


class IxcFiltersIn(BaseModel):
    min_days_overdue: int = Field(5, ge=0, le=3650)
    max_days_overdue: int = Field(180, ge=1, le=3650)
    min_amount: float = 0.0
    filial_id: str | None = None
    max_clients: int = Field(5000, ge=1, le=100000)


class CampaignBase(BaseModel):
    name: str
    trunk_id: int | None = None
    callerid: str | None = None
    max_channels: int = Field(3, ge=1, le=500)
    max_attempts: int = Field(3, ge=1, le=20)
    retry_interval_min: int = Field(60, ge=1, le=10080)
    ring_timeout: int = Field(30, ge=10, le=120)
    schedule_days: list[int] = [1, 2, 3, 4, 5, 6]
    schedule_start: str = Field("08:00", pattern=r"^\d{2}:\d{2}$")
    schedule_end: str = Field("20:00", pattern=r"^\d{2}:\d{2}$")
    amd_enabled: bool = False
    flow: CallFlow = CallFlow()
    source: Literal["ixc", "manual"] = "ixc"
    ixc_filters: IxcFiltersIn = IxcFiltersIn()


class CampaignOut(ORM, CampaignBase):
    id: int
    tenant_id: int
    status: str
    created_at: datetime
    stats: dict | None = None


class ContactIn(BaseModel):
    name: str
    phones: list[str] = Field(min_length=1)
    document: str | None = None
    amount_due: float = 0.0
    external_id: str | None = None


class ContactOut(ORM):
    id: int
    campaign_id: int
    external_id: str | None
    name: str
    document: str | None
    phones: list
    amount_due: float
    oldest_due_date: str | None
    status: str
    attempts: int
    last_result: str | None
    last_dtmf: str | None
    last_call_at: datetime | None
    next_attempt_at: datetime | None


class IxcIntegrationIn(BaseModel):
    base_url: str = Field(pattern=r"^https?://[^\s]+$")
    user_id: str
    token: str
    verify_ssl: bool = True
    active: bool = True
    client_url: str | None = Field(None, pattern=r"^(https?://\S+)?$")


class IxcIntegrationOut(ORM):
    id: int
    tenant_id: int
    base_url: str
    user_id: str
    verify_ssl: bool
    active: bool
    client_url: str | None = None
    last_sync_at: datetime | None
    token_set: bool = True


TokenOut.model_rebuild()
