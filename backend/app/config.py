"""Configurações da aplicação (lidas de variáveis de ambiente / .env)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PABX_", extra="ignore")

    app_name: str = "PABX Cloud"
    timezone: str = "America/Sao_Paulo"
    database_url: str = "postgresql+psycopg://pabx:pabx@localhost:5432/pabx"
    secret_key: str = "troque-esta-chave"
    token_expire_minutes: int = 60 * 12

    # Usuário administrador inicial (revendedor / superadmin)
    admin_email: str = "admin@pabx.local"
    admin_password: str = "admin123"

    # Asterisk Manager Interface
    ami_enabled: bool = True
    ami_host: str = "127.0.0.1"
    ami_port: int = 5038
    ami_user: str = "pabxapi"
    ami_secret: str = "troque-ami"
    # WebSocket SIP do Asterisk (só local; o navegador chega por /api/webphone/ws no próprio painel)
    asterisk_ws_url: str = "ws://127.0.0.1:8088/ws"

    # Diretórios compartilhados com o Asterisk
    asterisk_conf_dir: str = "/etc/asterisk/pabx"
    recordings_dir: str = "/var/spool/asterisk/monitor"
    sounds_dir: str = "/var/lib/asterisk/sounds/pabx"

    # Endereço público do servidor SIP (usado em NAT / exibição para o cliente)
    sip_public_host: str = "sip.seudominio.com.br"
    sip_port: int = 5060

    # Painel: IPs/redes autorizados a acessar o painel e a API (vírgula). Vazio = todos.
    # Ex.: "190.111.108.146" ou "190.111.108.146,10.0.0.0/8". 127.0.0.1 é sempre permitido.
    panel_allowed_ips: str = ""

    # Discador
    dialer_enabled: bool = True
    dialer_tick_seconds: float = 2.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
