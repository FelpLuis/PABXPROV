#!/usr/bin/env bash
# Gera o app Windows: pasta portátil (zip) e instalador Setup.exe. Roda em Linux (sem Wine).
# Requisitos: Node 18+, npm, makensis (apt install nsis), python3 com Pillow, zip.
set -euo pipefail
cd "$(dirname "$0")"
VERSION="$(node -p 'require("./package.json").version')"
npm install --no-audit --no-fund
mkdir -p build dist
# webphone embutido para o modo "outro PABX" (sem servidor UPDOWN)
rm -rf web && cp -r ../../frontend web
python3 - <<'PY'
from PIL import Image
Image.open("icon.png").save("build/icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
PY
rm -rf "dist/UPDOWN Webphone-win32-x64"
# @electron/packager grava ícone e versão no .exe com "resedit" (JavaScript puro, sem Wine)
npx electron-packager . "UPDOWN Webphone" --platform=win32 --arch=x64 --out=dist --overwrite \
  --icon=build/icon.ico --app-version="$VERSION" --win32metadata.CompanyName="UPDOWN INTERNET" \
  --win32metadata.FileDescription="UPDOWN Webphone" --win32metadata.ProductName="UPDOWN Webphone" \
  --ignore='^/(dist|build|build\.sh|installer\.nsi|node_modules/\.cache)' --asar
(cd dist && rm -f "UPDOWN-Webphone-${VERSION}-win64-portatil.zip" && zip -qr "UPDOWN-Webphone-${VERSION}-win64-portatil.zip" "UPDOWN Webphone-win32-x64")
makensis -V2 -DVERSION="$VERSION" installer.nsi
ls -lh dist/*.exe dist/*.zip
