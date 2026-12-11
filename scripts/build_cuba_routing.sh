#!/usr/bin/env bash
# Rutas de Cuba para IAmapro (Valhalla 3.6.3, la misma versión del motor de la
# app) con el OpenStreetMap de hoy. Sin la base de países (admins): con ella
# todo lo que caía fuera de sus polígonos quedaba «se maneja por la
# izquierda» (toda Cuba en el recorte, y la base naval de Guantánamo), y el
# motor contaba las salidas de las rotondas por el lado equivocado: «segunda
# salida» en todas (Cojímar, Villa Panamericana, el Obelisco…). Sin ella cada
# calle trae su lado (derecha), como los datos de agosto. No basta con no dar
# el archivo: hay que poner use_admin_db en falso, o Valhalla busca el lado en
# la base que no abrió y sale «izquierda» igual. Al final se comprueba en la
# Rotonda de Cojímar que el motor diga «derecha».
# Los datos de rutas de agosto de 2026 tenían calles con el sentido único al
# revés o de una vía siendo de doble vía (San Pedro y
# Lombillo, en el Cerro), y la ruta daba la vuelta a la manzana en vez de
# seguir recto.
# Pero OpenStreetMap también tiene sentidos mal: San Pedro de Ayestarán a
# Santa Catalina está al revés desde 2017 (usuario, 11 dic: de Ayestarán a
# Independencia es de un sentido, de Independencia a Panorama de doble, y de
# Ayestarán a Santa Catalina del otro sentido). Las calles confirmadas están
# en cuba-correcciones.json: se ponen antes de hacer las rutas
# (scripts/corregir_cuba.py) y al final se comprueban con sus rutas de
# control (scripts/controles_cuba.py); si una falla, no se publican.
# Toma Centroamérica de Geofabrik y la recorta a los límites del paquete
# cuba-core: así entra toda la isla con la base naval de Guantánamo.
# Uso: build_cuba_routing.sh   (deja out/cuba-routing/valhalla_tiles.tar y semaforos.geojson)
set -euo pipefail

WORK="${WORK:-$PWD/work/cuba-routing}"
OUT="${OUT:-$PWD/out/cuba-routing}"
VALHALLA_IMAGE="ghcr.io/valhalla/valhalla:3.6.3"
BBOX="-85.2,19.5,-73.8,23.4"
mkdir -p "$WORK" "$OUT"

echo "::group::Descargar Centroamérica (Geofabrik u OpenStreetMap Francia)"
# Grande (cientos de MB): si se corta, sigue desde donde iba. Geofabrik a
# veces no deja conectar a las máquinas de GitHub (8 dic, «curl: (7)»):
# entonces, el mismo recorte de OpenStreetMap Francia.
if ! curl -fL --retry 2 --retry-delay 10 --retry-all-errors -C - -o "$WORK/region.osm.pbf" \
  "https://download.geofabrik.de/central-america-latest.osm.pbf"; then
  rm -f "$WORK/region.osm.pbf"
  curl -fL --retry 8 --retry-delay 20 --retry-all-errors -C - -o "$WORK/region.osm.pbf" \
    "https://download.openstreetmap.fr/extracts/central-america.osm.pbf"
fi
ls -la "$WORK/region.osm.pbf"
echo "::endgroup::"

echo "::group::Recortar Cuba"
osmium extract -b "$BBOX" -s smart "$WORK/region.osm.pbf" -o "$WORK/cuba.osm.pbf" --overwrite
osmium fileinfo -g header.option.osmosis_replication_timestamp "$WORK/region.osm.pbf" \
  > "$OUT/osm-fecha.txt" || date -u +%FT%TZ > "$OUT/osm-fecha.txt"
rm -f "$WORK/region.osm.pbf"
ls -la "$WORK/cuba.osm.pbf"
echo "OSM de: $(cat "$OUT/osm-fecha.txt")"
echo "::endgroup::"

echo "::group::Sentidos confirmados (cuba-correcciones.json)"
PY="${PY:-python3}"
"$PY" scripts/corregir_cuba.py cuba-correcciones.json "$WORK/cuba.osm.pbf" "$WORK/cuba-corregido.osm.pbf"
mv "$WORK/cuba-corregido.osm.pbf" "$WORK/cuba.osm.pbf"
rm -rf "$WORK/controles"
"$PY" scripts/controles_cuba.py pedidos cuba-correcciones.json "$WORK/controles"
echo "::endgroup::"

echo "::group::Semáforos (para el mapa)"
# Todos los semáforos de Cuba que tiene OpenStreetMap (ODbL), base naval de
# Guantánamo incluida: el mapa de IAmapro los dibuja (usuario, 7 dic: «que
# salgan todos los semáforos en el mapa, todos los que existen en toda Cuba»).
osmium tags-filter "$WORK/cuba.osm.pbf" n/highway=traffic_signals n/crossing=traffic_signals \
  -o "$WORK/semaforos.osm.pbf" --overwrite
osmium export "$WORK/semaforos.osm.pbf" -f geojson -o "$OUT/semaforos.geojson" --overwrite
echo "semáforos: $(grep -o '"Point"' "$OUT/semaforos.geojson" | wc -l)"
echo "::endgroup::"

echo "::group::Rutas (Valhalla)"
mkdir -p "$WORK/valhalla_tiles"
docker run --rm -v "$WORK":/data -w /data "$VALHALLA_IMAGE" bash -c '
  set -e
  valhalla_build_config \
    --mjolnir-tile-dir /data/valhalla_tiles \
    --mjolnir-tile-extract /data/valhalla_tiles.tar \
    --mjolnir-timezone /data/valhalla_tiles/timezones.sqlite \
    --mjolnir-admin "" \
    --mjolnir-data-processing-use-admin-db False \
    --mjolnir-concurrency "$(nproc)" > /data/valhalla.json
  valhalla_build_timezones > /data/valhalla_tiles/timezones.sqlite || echo "sin husos horarios"
  valhalla_build_tiles -c /data/valhalla.json /data/cuba.osm.pbf
  valhalla_build_extract -c /data/valhalla.json -v
  grep -q "\"use_admin_db\": false" /data/valhalla.json || { echo "use_admin_db sigue en verdadero"; exit 1; }
  ruta=$(valhalla_service /data/valhalla.json route "{\"locations\":[{\"lat\":23.1040,\"lon\":-82.3520},{\"lat\":23.1560,\"lon\":-82.2950}],\"costing\":\"auto\",\"format\":\"osrm\"}" 2>/dev/null || true)
  if echo "$ruta" | grep -q "\"driving_side\":\"left\""; then
    echo "las rutas dicen que en Cuba se maneja por la izquierda"; exit 1
  fi
  # La app las baja sola (publish_cuba_routing.sh): sin comprobar, no salen.
  echo "$ruta" | grep -q "\"driving_side\":\"right\"" || { echo "no se pudo comprobar el lado de manejo"; exit 1; }
  echo "lado de manejo: derecha"
  for pedido in /data/controles/control-*.json; do
    valhalla_service /data/valhalla.json route "$(cat "$pedido")" \
      > "/data/controles/respuesta-${pedido##*/control-}" 2>/dev/null || true
  done
'
"$PY" scripts/controles_cuba.py comprobar cuba-correcciones.json "$WORK/controles"
sudo rm -rf "$WORK/valhalla_tiles"
cp "$WORK/valhalla_tiles.tar" "$OUT/valhalla_tiles.tar"
(cd "$OUT" && sha256sum valhalla_tiles.tar > valhalla_tiles.tar.sha256)
ls -la "$OUT"
echo "::endgroup::"
