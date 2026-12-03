#!/usr/bin/env bash
# Gera o APK do UPDOWN Webphone sem Gradle nem SDK do Google, só com pacotes do Ubuntu:
#   apt install openjdk-17-jdk-headless android-sdk-platform-23 aapt zipalign apksigner dalvik-exchange python3-pil
# A chave de assinatura fica em release.keystore (+ keystore.properties). GUARDE-A: atualizações do app
# precisam da mesma chave, senão o Android recusa instalar por cima.
set -euo pipefail
cd "$(dirname "$0")"
ANDROID_JAR=/usr/lib/android-sdk/platforms/android-23/android.jar
VERSION="$(sed -n 's/.*android:versionName="\([^"]*\)".*/\1/p' AndroidManifest.xml)"
rm -rf gen obj out assets && mkdir -p gen obj out dist assets
# webphone embutido para o modo "outro PABX" (sem servidor UPDOWN)
cp -r ../../frontend assets/web

# ícones a partir do ícone do app
python3 - <<'PY'
from PIL import Image
src = Image.open("../../frontend/brand/app-512.png")
for name, size in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
    import os; os.makedirs(f"res/mipmap-{name}", exist_ok=True)
    src.resize((size, size), Image.LANCZOS).save(f"res/mipmap-{name}/ic_launcher.png", optimize=True)
PY

if [ ! -f release.keystore ]; then
  PASS="$(openssl rand -hex 16)"
  keytool -genkeypair -keystore release.keystore -storepass "$PASS" -keypass "$PASS" -alias updown \
    -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=UPDOWN INTERNET, O=UPDOWN, C=BR" >/dev/null 2>&1
  printf 'storePassword=%s\n' "$PASS" > keystore.properties
  chmod 600 release.keystore keystore.properties
  echo "Nova chave de assinatura criada em apps/android/release.keystore (guarde com segurança)."
fi
PASS="$(sed -n 's/^storePassword=//p' keystore.properties)"

aapt package -f -m -J gen -M AndroidManifest.xml -S res -I "$ANDROID_JAR"
# -encoding: o código tem acentos; sem isso falha em servidores sem locale UTF-8
javac -nowarn -encoding UTF-8 -source 8 -target 8 -bootclasspath "$ANDROID_JAR" -d obj $(find gen src -name '*.java') 2>&1 \
  | { grep -v "^warning\|^Note\|bootstrap class path" || true; }
[ "${PIPESTATUS[0]}" -eq 0 ] || { echo "ERRO: falha ao compilar o Java" >&2; exit 1; }
dalvik-exchange --dex --output=out/classes.dex obj
aapt package -f -M AndroidManifest.xml -S res -A assets -I "$ANDROID_JAR" -F out/unsigned.apk
[ -s out/classes.dex ] || { echo "ERRO: classes.dex não foi gerado" >&2; exit 1; }
(cd out && aapt add unsigned.apk classes.dex >/dev/null)
zipalign -f -p 4 out/unsigned.apk out/aligned.apk
apksigner sign --ks release.keystore --ks-pass "pass:$PASS" --ks-key-alias updown \
  --out "dist/UPDOWN-Webphone-${VERSION}.apk" out/aligned.apk
apksigner verify --print-certs "dist/UPDOWN-Webphone-${VERSION}.apk" | head -3
ls -lh dist/*.apk
