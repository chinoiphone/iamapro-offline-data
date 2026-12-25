#!/usr/bin/env python3
"""Los carriles de EE. UU. para IAmapro: hacia dónde va cada uno al llegar a un
cruce o a una salida (`turn:lanes` de OpenStreetMap).

Uso: build_lanes.py <carpeta> <carriles.osm.pbf>...  (uno por estado; lo que
esté en dos, en la frontera, sale una vez)

La app los busca en el punto de cada giro de la ruta, así que de cada calle solo
hace falta su final: dónde está, hacia dónde se llega y qué dice cada carril, de
izquierda a derecha. Salen trozos de 1° × 2° (`N37W122.bin`: de la latitud 37 a
la 38 y de la longitud -122 a la -120), comprimidos (deflate). Dentro, texto:

    1                         versión
    33490,10913,145,l|s|s|sr  latitud y longitud desde la esquina del trozo
                              (cienmilésimas de grado), rumbo y carriles

Letras: a izquierda cerrada, l izquierda, b izquierda suave, s recto, c derecha
suave, r derecha, d derecha cerrada, u vuelta en U. Un carril vacío no tiene
flecha pintada.
"""
import collections
import json
import math
import os
import sys
import zlib

LETTERS = {
    "reverse": "u", "sharp_left": "a", "left": "l", "slight_left": "b", "through": "s",
    "slight_right": "c", "right": "r", "sharp_right": "d",
}
ORDER = "ualbscrd"
# Lo que se mira hacia atrás para saber con qué rumbo se llega (metros).
APPROACH = 25


def encode(text):
    """«left|through|through;right» → «l|s|sr»; nada si no dice nada útil."""
    lanes = []
    for lane in text.split("|"):
        letters = {LETTERS.get(turn.strip().lower(), "") for turn in lane.split(";")}
        lanes.append("".join(sorted((x for x in letters if x), key=ORDER.index)))
    if len(lanes) < 2 or len(lanes) > 12 or not any(lanes):
        return None
    return "|".join(lanes)


def approaches(tags):
    """[(carriles, 1 si se va como está dibujada la calle, -1 si al revés)]"""
    highway = tags.get("highway", "")
    if not highway or highway in ("construction", "proposed", "abandoned", "razed"):
        return []
    found = []
    oneway = tags.get("oneway", "").lower()
    both = tags.get("turn:lanes")
    if both:
        if oneway in ("-1", "reverse"):
            found.append((both, -1))
        elif oneway in ("yes", "true", "1") or highway == "motorway" or tags.get("junction") in ("roundabout", "circular"):
            found.append((both, 1))
        # De doble sentido y sin decir en cuál: no se sabe, no se usa.
    if tags.get("turn:lanes:forward"):
        found.append((tags["turn:lanes:forward"], 1))
    if tags.get("turn:lanes:backward"):
        found.append((tags["turn:lanes:backward"], -1))
    return found


def meters(a, b):
    """Distancia corta, en plano."""
    x = (b[1] - a[1]) * 111320 * math.cos(math.radians((a[0] + b[0]) / 2))
    y = (b[0] - a[0]) * 111320
    return math.hypot(x, y)


def bearing(a, b):
    x = (b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    y = b[0] - a[0]
    return round(math.degrees(math.atan2(x, y))) % 360


def arrival(points):
    """El final de la calle y con qué rumbo se llega."""
    end, back, walked = points[-1], points[-1], 0.0
    for point in reversed(points[:-1]):
        walked += meters(point, back)
        back = point
        if walked >= APPROACH:
            break
    return None if walked < 1 else (end, bearing(back, end))


def cell(lat, lon):
    south, west = math.floor(lat), math.floor(lon / 2) * 2
    name = f"{'N' if south >= 0 else 'S'}{abs(south):02d}{'E' if west >= 0 else 'W'}{abs(west):03d}"
    return name, south, west


def main(folder, sources):
    import osmium

    cells = collections.defaultdict(set)
    ways = skipped = 0
    for source in sources:
        for way in osmium.FileProcessor(source, osmium.osm.NODE | osmium.osm.WAY).with_locations():
            if not way.is_way():
                continue
            tags = dict(way.tags)
            points = [(n.location.lat, n.location.lon) for n in way.nodes if n.location.valid()]
            if len(points) < 2:
                continue
            for text, direction in approaches(tags):
                lanes = encode(text)
                reached = arrival(points if direction > 0 else points[::-1]) if lanes else None
                if not reached:
                    skipped += 1
                    continue
                ways += 1
                (lat, lon), heading = reached
                name, south, west = cell(lat, lon)
                cells[name].add((round((lat - south) * 1e5), round((lon - west) * 1e5), heading, lanes))

    os.makedirs(folder, exist_ok=True)
    sizes = {}
    for name, records in cells.items():
        text = "1\n" + "\n".join(",".join(map(str, r)) for r in sorted(records)) + "\n"
        packer = zlib.compressobj(9, zlib.DEFLATED, -15)
        data = packer.compress(text.encode("ascii")) + packer.flush()
        with open(os.path.join(folder, name + ".bin"), "wb") as file:
            file.write(data)
        sizes[name] = (len(records), len(data))
    biggest = sorted(sizes.items(), key=lambda item: -item[1][1])[:5]
    print(json.dumps({
        "carriles": ways, "sin_uso": skipped, "trozos": len(cells),
        "bytes": sum(size for _, size in sizes.values()), "mayores": biggest,
    }, ensure_ascii=False))
    if not cells:
        sys.exit("No salió ningún carril.")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
