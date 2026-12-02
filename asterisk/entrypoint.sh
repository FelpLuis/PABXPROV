#!/bin/sh
# Prepara a configuração do Asterisk a partir dos modelos em /opt/pabx-conf
set -e

EXTERNAL_IP="${EXTERNAL_IP:-$(curl -fsS --max-time 5 https://api.ipify.org || echo 127.0.0.1)}"
LOCAL_NET="${LOCAL_NET:-10.0.0.0/8}"
AMI_USER="${AMI_USER:-pabxapi}"
AMI_SECRET="${AMI_SECRET:?defina AMI_SECRET}"

for f in /opt/pabx-conf/*.conf; do
  sed -e "s#__EXTERNAL_IP__#${EXTERNAL_IP}#g" \
      -e "s#__AMI_USER__#${AMI_USER}#g" \
      -e "s#__AMI_SECRET__#${AMI_SECRET}#g" \
      "$f" | awk -v nets="$LOCAL_NET" '/__LOCAL_NET__/ { n = split(nets, a, ","); for (i = 1; i <= n; i++) { line = $0; sub(/__LOCAL_NET__/, a[i], line); print line } next } { print }' \
    > "/etc/asterisk/$(basename "$f")"
done

# Arquivos gerados pela API (podem ainda não existir no primeiro start)
mkdir -p /etc/asterisk/pabx /var/spool/asterisk/monitor /var/lib/asterisk/sounds/pabx/sys
for f in pjsip_pabx.conf extensions_pabx.conf queues_pabx.conf; do
  [ -f "/etc/asterisk/pabx/$f" ] || : > "/etc/asterisk/pabx/$f"
done

# Áudios em português (opcional): monte em /var/lib/asterisk/sounds/pt_BR
echo "Asterisk: IP externo ${EXTERNAL_IP}, rede local ${LOCAL_NET}"
exec "$@"
