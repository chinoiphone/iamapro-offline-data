#!/usr/bin/env bash
# Publica los trozos de carriles (ver build_lanes.py) como archivos de un
# Release, o los reemplaza si ya existe. Uso: TAG=us-carriles publish_lanes.sh <carpeta>
set -euo pipefail
FOLDER="$1"
TAG="${TAG:-us-carriles}"

if ! gh release view "$TAG" >/dev/null 2>&1; then
  gh release create "$TAG" --latest=false \
    --title "Carriles de EE. UU." \
    --notes "Hacia dónde va cada carril al llegar a un cruce o a una salida, para IAmapro. Datos © colaboradores de OpenStreetMap (ODbL). Formato: ver scripts/build_lanes.py."
fi

# GitHub no deja subir más de 80 archivos por minuto: por tandas.
find "$FOLDER" -name '*.bin' | sort > lista.txt
echo "$(wc -l < lista.txt) trozos"
split -l 50 lista.txt tanda-
for batch in tanda-*; do
  mapfile -t files < "$batch"
  for attempt in 1 2 3 4; do
    gh release upload "$TAG" "${files[@]}" --clobber && break
    [ "$attempt" = 4 ] && exit 1
    sleep $((attempt * 60))
  done
  sleep 40
done
