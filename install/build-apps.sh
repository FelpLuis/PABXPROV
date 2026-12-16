#!/usr/bin/env bash
# Gera os apps do webphone NO PRÓPRIO SERVIDOR e publica para download no painel
# (https://SEU_IP:PORTA/downloads/..., só para os IPs liberados no painel).
#
# Uso (como root, na pasta do projeto, depois do install.sh):
#   bash install/build-apps.sh
#
# Requisitos: Node 18+ (o Ubuntu 22.04 tem Node 12; use o NodeSource). O resto é instalado aqui.
set -euo pipefail
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST=/opt/pabx/downloads
log() { echo -e "\e[1;32m==>\e[0m $*"; }
die() { echo -e "\e[1;31mERRO:\e[0m $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "execute como root"
command -v node >/dev/null && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 18 ] || die "instale o Node 18+ (ex.: NodeSource) e rode de novo"

log "Instalando ferramentas de build"
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -q --no-install-recommends nsis zip python3-pil openjdk-17-jdk-headless \
  android-sdk-platform-23 aapt zipalign apksigner dalvik-exchange >/dev/null

mkdir -p "$DEST"
log "Gerando o app Windows (baixa o Electron, ~110 MB)"
bash "$SRC_DIR/apps/desktop/build.sh"
newest() { ls -t "$@" | head -1; } # dist/ guarda versões antigas: publica só a recém-gerada
cp "$(newest "$SRC_DIR"/apps/desktop/dist/UPDOWN-Webphone-Setup-*.exe)" "$DEST/UPDOWN-Webphone-Setup.exe"
cp "$(newest "$SRC_DIR"/apps/desktop/dist/UPDOWN-Webphone-*-win64-portatil.zip)" "$DEST/UPDOWN-Webphone-portatil.zip"

# instalador .bat já apontado para este servidor (endereço + certificado fixado): o usuário só faz o login
[ -f /etc/pabx/pabx.env ] && . /etc/pabx/pabx.env
SERVER_URL="${SERVER_URL:-$( [ "${PANEL_TLS:-1}" = 1 ] && echo https || echo http )://${EXTERNAL_IP:-$(hostname -I | awk '{print $1}')}:${PANEL_PORT:-48443}}"
FP=""
[ -f /etc/pabx/tls/cert.pem ] && FP="sha256/$(openssl x509 -in /etc/pabx/tls/cert.pem -outform der | openssl dgst -sha256 -binary | base64)"
sed -e "s|__SERVER__|$SERVER_URL|" -e "s|__FP__|$FP|" -e 's/$/\r/' "$SRC_DIR/apps/desktop/instalar.bat.tpl" > "$DEST/UPDOWN-Webphone-Instalar.bat"

log "Gerando o app Android"
bash "$SRC_DIR/apps/android/build.sh"
cp "$(newest "$SRC_DIR"/apps/android/dist/UPDOWN-Webphone-*.apk)" "$DEST/UPDOWN-Webphone.apk"

# o app Windows confere esta versão e se atualiza sozinho (android: só informativo por enquanto)
WIN_V="$(node -p 'require("'"$SRC_DIR"'/apps/desktop/package.json").version')"
AND_V="$(sed -n 's/.*android:versionName="\([^"]*\)".*/\1/p' "$SRC_DIR/apps/android/AndroidManifest.xml")"
printf '{"windows": "%s", "android": "%s"}\n' "$WIN_V" "$AND_V" > "$DEST/versions.json"
chown -R asterisk:asterisk "$DEST" 2>/dev/null || true
echo
echo "Downloads publicados no painel:"
ls -lh "$DEST"
echo "Instalador pronto (já autenticado no servidor $SERVER_URL): /downloads/UPDOWN-Webphone-Instalar.bat"
echo "Links: /downloads/UPDOWN-Webphone-Setup.exe  /downloads/UPDOWN-Webphone.apk  /downloads/UPDOWN-Webphone-portatil.zip"
echo "Chave de assinatura do Android: $SRC_DIR/apps/android/release.keystore (guarde uma cópia em local seguro)"
