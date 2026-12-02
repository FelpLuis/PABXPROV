#!/usr/bin/env bash
# =============================================================================
# PABX Cloud - instalação nativa (sem Docker) para Ubuntu 24.04
# Funciona em VM ou container LXC do Proxmox.
#
# Uso (como root, dentro da pasta do projeto):
#   sudo bash install/install.sh
#
# Rodar novamente atualiza o sistema (código e configuração base do Asterisk)
# mantendo senhas, banco de dados, gravações e áudios.
#
# Variáveis opcionais (na primeira instalação):
#   EXTERNAL_IP=203.0.113.10      IP público (padrão: detectado)
#   LOCAL_NET=192.168.0.0/16      rede interna/LAN do Proxmox (padrão: detectada)
#   SIP_PUBLIC_HOST=sip.dominio   domínio/IP usado pelos ramais (padrão: EXTERNAL_IP)
#   ADMIN_EMAIL=admin@dominio     login inicial do painel
#   PANEL_PORT=48443              porta do painel (padrão: 48443)
#   PANEL_TLS=1                   1 = HTTPS com certificado autoassinado (padrão), 0 = HTTP
#   PANEL_ALLOWED_IPS=1.2.3.4     IPs/redes que podem abrir o painel (vírgula). "all" = qualquer IP
#   Para mudar porta/HTTPS depois, rode de novo com as variáveis (ex.: PANEL_PORT=50443 bash install/install.sh)
# =============================================================================
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR=/opt/pabx
ENV_FILE=/etc/pabx/pabx.env
AST_ETC=/etc/asterisk
# valores passados na linha de comando têm prioridade sobre o arquivo de configuração
CLI_PANEL_PORT="${PANEL_PORT:-}"
CLI_PANEL_TLS="${PANEL_TLS:-}"
CLI_PANEL_ALLOWED_IPS="${PANEL_ALLOWED_IPS:-}"

log() { echo -e "\e[1;32m==>\e[0m $*"; }
die() { echo -e "\e[1;31mERRO:\e[0m $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "execute como root (sudo bash install/install.sh)"
. /etc/os-release
[ "${ID}" = "ubuntu" ] || die "use Ubuntu 24.04 (o Debian 12 não tem o pacote do Asterisk)"
[ -f "$SRC_DIR/backend/app/main.py" ] || die "rode o script a partir da pasta do projeto"

# -----------------------------------------------------------------------------
log "Instalando pacotes (Asterisk, PostgreSQL, Python, ffmpeg)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q --no-install-recommends \
  asterisk asterisk-modules asterisk-core-sounds-en asterisk-core-sounds-en-gsm asterisk-moh-opsound-gsm \
  postgresql python3 python3-venv ffmpeg tzdata ca-certificates curl iproute2 openssl rsync

timedatectl set-timezone America/Sao_Paulo 2>/dev/null || ln -sf /usr/share/zoneinfo/America/Sao_Paulo /etc/localtime
apt-get install -y -q --no-install-recommends fail2ban >/dev/null 2>&1 || true

# -----------------------------------------------------------------------------
# Configuração (gerada uma única vez)
rand() { openssl rand -hex 24; }
if [ ! -f "$ENV_FILE" ]; then
  log "Gerando configuração em $ENV_FILE"
  mkdir -p /etc/pabx
  EXTERNAL_IP="${EXTERNAL_IP:-$(curl -fsS --max-time 5 https://api.ipify.org || hostname -I | awk '{print $1}')}"
  if [ -z "${LOCAL_NET:-}" ]; then
    LOCAL_NET="$(ip -o -f inet route show scope link | awk '$1 ~ /\// {print $1; exit}')"
    LOCAL_NET="${LOCAL_NET:-10.0.0.0/8}"
  fi
  ADMIN_PASSWORD="$(openssl rand -base64 12 | tr -d '/+=' | cut -c1-12)"
  cat > "$ENV_FILE" <<EOF
# PABX Cloud - configuração (gerada em $(date +%F))
PABX_DATABASE_URL=postgresql+psycopg://pabx:$(rand)@127.0.0.1:5432/pabx
PABX_SECRET_KEY=$(rand)$(rand)
PABX_ADMIN_EMAIL=${ADMIN_EMAIL:-admin@pabx.local}
PABX_ADMIN_PASSWORD=${ADMIN_PASSWORD}
PABX_AMI_HOST=127.0.0.1
PABX_AMI_PORT=5038
PABX_AMI_USER=pabxapi
PABX_AMI_SECRET=$(rand)
PABX_ASTERISK_CONF_DIR=/etc/asterisk/pabx
PABX_RECORDINGS_DIR=/var/spool/asterisk/monitor
PABX_SOUNDS_DIR=/var/lib/asterisk/sounds/pabx
PABX_SIP_PUBLIC_HOST=${SIP_PUBLIC_HOST:-$EXTERNAL_IP}
PABX_TIMEZONE=America/Sao_Paulo
# Usados na configuração do Asterisk
EXTERNAL_IP=${EXTERNAL_IP}
LOCAL_NET=${LOCAL_NET}
# Painel web
PANEL_PORT=${CLI_PANEL_PORT:-48443}
PANEL_TLS=${CLI_PANEL_TLS:-1}
EOF
  chmod 640 "$ENV_FILE"
  FIRST_INSTALL=1
fi
# atualiza/insere opções do painel (instalações antigas não tinham)
set_env() { if grep -q "^$1=" "$ENV_FILE"; then sed -i "s#^$1=.*#$1=$2#" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi; }
grep -q "^PANEL_PORT=" "$ENV_FILE" || set_env PANEL_PORT 48443
grep -q "^PANEL_TLS=" "$ENV_FILE" || set_env PANEL_TLS 1
if [ -n "$CLI_PANEL_PORT" ]; then set_env PANEL_PORT "$CLI_PANEL_PORT"; fi
if [ -n "$CLI_PANEL_TLS" ]; then set_env PANEL_TLS "$CLI_PANEL_TLS"; fi
grep -q "^PABX_PANEL_ALLOWED_IPS=" "$ENV_FILE" || set_env PABX_PANEL_ALLOWED_IPS ""
if [ "$CLI_PANEL_ALLOWED_IPS" = all ]; then set_env PABX_PANEL_ALLOWED_IPS ""
elif [ -n "$CLI_PANEL_ALLOWED_IPS" ]; then
  [[ "$CLI_PANEL_ALLOWED_IPS" =~ ^[0-9a-fA-F.:/,]+$ ]] || die "PANEL_ALLOWED_IPS inválido: $CLI_PANEL_ALLOWED_IPS"
  set_env PABX_PANEL_ALLOWED_IPS "$CLI_PANEL_ALLOWED_IPS"
fi
# shellcheck disable=SC1090
set -a; . "$ENV_FILE"; set +a
chgrp asterisk "$ENV_FILE"
[[ "$PANEL_PORT" =~ ^[0-9]+$ ]] && [ "$PANEL_PORT" -ge 1024 ] && [ "$PANEL_PORT" -le 65535 ] || die "PANEL_PORT inválida: $PANEL_PORT"

# -----------------------------------------------------------------------------
log "Configurando PostgreSQL"
DB_PASS="$(sed -E 's#.*//pabx:([^@]+)@.*#\1#' <<<"$PABX_DATABASE_URL")"
systemctl enable --now postgresql
if ! runuser -u postgres -- psql -tAc "select 1 from pg_roles where rolname='pabx'" | grep -q 1; then
  runuser -u postgres -- psql -q -c "create role pabx login password '${DB_PASS}'"
else
  runuser -u postgres -- psql -q -c "alter role pabx password '${DB_PASS}'"
fi
runuser -u postgres -- psql -tAc "select 1 from pg_database where datname='pabx'" | grep -q 1 \
  || runuser -u postgres -- createdb -O pabx pabx

# -----------------------------------------------------------------------------
log "Instalando a aplicação em $APP_DIR"
mkdir -p "$APP_DIR"
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' --exclude '.pytest_cache' --exclude '*.db' \
  "$SRC_DIR/backend" "$SRC_DIR/frontend" "$APP_DIR/"
[ -d "$APP_DIR/venv" ] || python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade pip
"$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/backend/requirements.txt"

# -----------------------------------------------------------------------------
log "Configurando o Asterisk"
if [ ! -d /etc/asterisk.dist ]; then
  cp -a "$AST_ETC" /etc/asterisk.dist   # cópia da configuração original do pacote
fi
for f in "$SRC_DIR"/asterisk/conf/*.conf; do
  sed -e "s#__EXTERNAL_IP__#${EXTERNAL_IP}#g" \
      -e "s#__AMI_USER__#${PABX_AMI_USER}#g" \
      -e "s#__AMI_SECRET__#${PABX_AMI_SECRET}#g" \
      "$f" | awk -v nets="$LOCAL_NET" '/__LOCAL_NET__/ { n = split(nets, a, ","); for (i = 1; i <= n; i++) { line = $0; sub(/__LOCAL_NET__/, a[i], line); print line } next } { print }' \
    > "$AST_ETC/$(basename "$f")"
done
mkdir -p "$AST_ETC/pabx" /var/spool/asterisk/monitor /var/lib/asterisk/sounds/pabx/sys
for f in pjsip_pabx.conf extensions_pabx.conf queues_pabx.conf; do
  [ -f "$AST_ETC/pabx/$f" ] || : > "$AST_ETC/pabx/$f"
done
chown -R asterisk:asterisk "$AST_ETC" /var/spool/asterisk/monitor /var/lib/asterisk/sounds/pabx
chmod 640 "$AST_ETC/manager.conf"

# -----------------------------------------------------------------------------
SCHEME=http
TLS_ARGS=""
if [ "$PANEL_TLS" = 1 ]; then
  SCHEME=https
  TLS_DIR=/etc/pabx/tls
  if [ ! -f "$TLS_DIR/cert.pem" ]; then
    log "Gerando certificado HTTPS autoassinado"
    mkdir -p "$TLS_DIR"
    SAN="IP:127.0.0.1"
    for h in $EXTERNAL_IP $PABX_SIP_PUBLIC_HOST $(hostname -I); do
      if [[ "$h" =~ ^[0-9.]+$ ]]; then SAN="$SAN,IP:$h"; elif [[ "$h" != *:* ]]; then SAN="$SAN,DNS:$h"; fi
    done
    SAN="$(tr ',' '\n' <<<"$SAN" | awk '!seen[$0]++' | paste -sd,)"
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=${PABX_SIP_PUBLIC_HOST}" \
      -addext "subjectAltName=$SAN" -keyout "$TLS_DIR/key.pem" -out "$TLS_DIR/cert.pem" >/dev/null 2>&1
  fi
  chown root:asterisk "$TLS_DIR"/*.pem && chmod 640 "$TLS_DIR"/*.pem
  TLS_ARGS="--ssl-keyfile $TLS_DIR/key.pem --ssl-certfile $TLS_DIR/cert.pem"
fi

log "Criando serviço pabx-api (porta $PANEL_PORT, $SCHEME)"
cat > /etc/systemd/system/pabx-api.service <<EOF
[Unit]
Description=PABX Cloud - API, painel e discador
After=network-online.target postgresql.service asterisk.service
Wants=network-online.target postgresql.service asterisk.service

[Service]
User=asterisk
Group=asterisk
EnvironmentFile=$ENV_FILE
WorkingDirectory=$APP_DIR/backend
ExecStart=$APP_DIR/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port $PANEL_PORT --proxy-headers $TLS_ARGS
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable asterisk >/dev/null 2>&1
systemctl restart asterisk
systemctl enable pabx-api >/dev/null 2>&1
systemctl restart pabx-api

# Proteção contra ataques SIP (força bruta de ramais)
if [ -d /etc/fail2ban/jail.d ]; then
  cat > /etc/fail2ban/jail.d/pabx.conf <<'JAIL'
[asterisk]
enabled  = true
logpath  = /var/log/asterisk/messages.log
maxretry = 5
findtime = 10m
bantime  = 1h
JAIL
  systemctl enable fail2ban >/dev/null 2>&1 || true
  systemctl restart fail2ban >/dev/null 2>&1 || log "aviso: fail2ban não iniciou (veja: journalctl -u fail2ban)"
fi

# -----------------------------------------------------------------------------
log "Aguardando o painel subir"
for _ in $(seq 1 30); do
  curl -kfsS "$SCHEME://127.0.0.1:$PANEL_PORT/api/health" >/dev/null 2>&1 && break
  sleep 1
done
curl -kfsS "$SCHEME://127.0.0.1:$PANEL_PORT/api/health" >/dev/null || die "painel não respondeu: journalctl -u pabx-api -n 50"

echo
echo "=============================================================="
echo " PABX Cloud instalado"
echo "   Painel:   ${SCHEME}://${EXTERNAL_IP}:${PANEL_PORT}"
if [ "$SCHEME" = https ]; then echo "             (certificado autoassinado: o navegador pede para confirmar na 1ª vez)"; fi
if [ "${FIRST_INSTALL:-0}" = 1 ]; then
  echo "   Login:    ${PABX_ADMIN_EMAIL}"
  echo "   Senha:    ${PABX_ADMIN_PASSWORD}   (troque após o primeiro acesso)"
fi
echo "   SIP:      ${PABX_SIP_PUBLIC_HOST}:5060  | IP externo: ${EXTERNAL_IP} | LAN: ${LOCAL_NET}"
echo "   Config:   ${ENV_FILE}"
echo "   Logs:     journalctl -u pabx-api -f   |   asterisk -rvvv"
echo "   Acesso:   ${PABX_PANEL_ALLOWED_IPS:-qualquer IP (defina PANEL_ALLOWED_IPS para restringir)}"
echo "   Firewall: liberar ${PANEL_PORT}/tcp, 5060/udp+tcp e 10000-20000/udp"
echo "=============================================================="
