#!/usr/bin/env bash
# Publica las rutas de Cuba que deja build_cuba_routing.sh para que IAmapro
# las baje sola (sin versión nueva en la App Store): un Release
# cuba-routing-AAAA.MM.DD con cuba-routing.zip (el valhalla_tiles.tar
# comprimido: 105 MB → unos 37 MB) y cuba-routing.json en main, que la app
# lee para saber si hay datos más nuevos que los suyos.
# Uso: publish_cuba_routing.sh   (después de build_cuba_routing.sh)
set -euo pipefail
OUT="${OUT:-$PWD/out/cuba-routing}"
TAR="$OUT/valhalla_tiles.tar"
ZIP="$OUT/cuba-routing.zip"
ENGINE="3.6.3"

# Unos datos a medias no se publican (los buenos pesan unos 105 MB).
TAR_BYTES=$(stat -c %s "$TAR")
if [ "$TAR_BYTES" -lt 80000000 ]; then
  echo "::error::valhalla_tiles.tar pesa solo $TAR_BYTES bytes: no se publica."
  exit 1
fi

OSM_DATE="$(head -1 "$OUT/osm-fecha.txt" | tr -d '[:space:]')"
VERSION="$(echo "$OSM_DATE" | cut -c1-10 | tr '-' '.')"
if ! [[ "$VERSION" =~ ^[0-9]{4}\.[0-9]{2}\.[0-9]{2}$ ]]; then
  echo "::error::fecha de OpenStreetMap rara: «$OSM_DATE»"
  exit 1
fi
TAG="cuba-routing-$VERSION"

rm -f "$ZIP"
(cd "$OUT" && zip -q -9 "$ZIP" valhalla_tiles.tar)
ZIP_BYTES=$(stat -c %s "$ZIP")
ZIP_SHA=$(sha256sum "$ZIP" | cut -d' ' -f1)
TAR_SHA=$(sha256sum "$TAR" | cut -d' ' -f1)
URL="https://github.com/${GITHUB_REPOSITORY}/releases/download/$TAG/cuba-routing.zip"

# La lista de calles que cambiaron, para el aviso «Hay rutas nuevas» de la
# app. La deja el informe de la construcción; si es de antes (sin lista), se
# hace aquí contra las rutas publicadas ahora.
CHANGES="$OUT/cambios.json"
if [ ! -s "$CHANGES" ]; then
  PUBLISHED_URL="$(python3 -c "import json;print(json.load(open('cuba-routing.json'))['url'])")"
  rm -rf /tmp/publicadas /tmp/publicadas.zip
  curl -fsSL -o /tmp/publicadas.zip "$PUBLISHED_URL"
  unzip -o -q /tmp/publicadas.zip -d /tmp/publicadas
  python3 scripts/informe_cuba_routing.py /tmp/publicadas/valhalla_tiles.tar "$TAR" /tmp/informe.md "$CHANGES"
fi

python3 - "$OUT/cuba-routing.json" "$CHANGES" <<PY
import json, sys
json.dump({
    "schemaVersion": 1,
    "version": "$VERSION",
    "osmDate": "$OSM_DATE",
    "url": "$URL",
    "byteCount": $ZIP_BYTES,
    "sha256": "$ZIP_SHA",
    "tarByteCount": $TAR_BYTES,
    "tarSha256": "$TAR_SHA",
    "engine": "$ENGINE",
    "changes": json.load(open(sys.argv[2], encoding="utf-8")),
}, open(sys.argv[1], "w"), indent=2, ensure_ascii=False)
open(sys.argv[1], "a").write("\n")
PY
cat "$OUT/cuba-routing.json"

if gh release view "$TAG" >/dev/null 2>&1; then
  gh release upload "$TAG" "$ZIP" "$OUT/cuba-routing.json" --clobber
else
  gh release create "$TAG" "$ZIP" "$OUT/cuba-routing.json" \
    --title "Rutas de Cuba · $VERSION" \
    --notes "Rutas sin conexión de Cuba para IAmapro (Valhalla $ENGINE), con el OpenStreetMap del $OSM_DATE. Datos © colaboradores de OpenStreetMap (ODbL)."
fi

# Que el archivo se baje entero antes de decirle a la app que existe.
curl -fsSL -o /tmp/comprobar.zip "$URL"
[ "$(sha256sum /tmp/comprobar.zip | cut -d' ' -f1)" = "$ZIP_SHA" ] || { echo "::error::el Release no coincide"; exit 1; }
rm -f /tmp/comprobar.zip

git config user.name "IAmapro"
git config user.email "iamapro@users.noreply.github.com"
for attempt in 1 2 3; do
  git fetch -q origin main
  git checkout -q -B publicar origin/main
  cp "$OUT/cuba-routing.json" cuba-routing.json
  git add cuba-routing.json
  git diff --cached --quiet && { echo "cuba-routing.json sin cambios"; exit 0; }
  git commit -q -m "Rutas de Cuba $VERSION"
  git push -q origin HEAD:main && { echo "publicado: $TAG"; exit 0; }
  sleep 10
done
echo "::error::no se pudo subir cuba-routing.json"
exit 1
