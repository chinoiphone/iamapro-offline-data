#!/usr/bin/env python3
"""Informe de lo que cambia en las rutas de Cuba, para revisarlo antes de publicar.

Las calles de Cuba casi no cambian; lo que cambia cada mes es OpenStreetMap,
que edita gente voluntaria (de agosto a diciembre de 2026, 163 de 169 tramos
los cambió una sola persona, y San Pedro, en el Cerro, salió al revés). Por eso
las rutas nuevas no se publican solas: este informe dice qué tramos cambiaron
de sentido o de paso de carros entre las rutas publicadas y las nuevas, y
alguien que conozca esas calles decide.

Uso: informe_cuba_routing.py publicadas.tar nuevas.tar informe.md [cambios.json]
(lee los valhalla_tiles.tar directamente: sin Valhalla ni otras librerías)

cambios.json es la lista que enseña la app en «Hay rutas nuevas» (va dentro
de cuba-routing.json al publicar): provincia, calle, qué cambió (reversed,
oneWay, twoWay, closed, opened) y dónde.
"""
import collections
import json
import struct
import sys
import tarfile

# Rectángulos de las provincias (los de OfflineRegion.swift en IAmapro): se
# elige el más pequeño que contiene el punto, así que es aproximado.
PROVINCES = [
    ("Pinar del Río", 21.75, -84.98, 23.05, -82.83), ("Artemisa", 22.45, -83.39, 23.17, -82.47),
    ("La Habana", 22.88, -82.58, 23.29, -82.06), ("Mayabeque", 22.48, -82.44, 23.18, -81.55),
    ("Matanzas", 22.02, -82.08, 23.32, -80.47), ("Villa Clara", 21.92, -80.70, 23.25, -78.98),
    ("Cienfuegos", 21.75, -80.95, 22.65, -79.76), ("Sancti Spíritus", 21.45, -80.20, 22.72, -78.86),
    ("Ciego de Ávila", 21.40, -79.30, 22.75, -77.83), ("Camagüey", 20.55, -78.75, 22.58, -76.48),
    ("Las Tunas", 20.48, -77.85, 21.67, -76.20), ("Holguín", 20.25, -76.82, 21.45, -74.70),
    ("Granma", 19.80, -77.78, 21.05, -75.95), ("Santiago de Cuba", 19.82, -76.75, 20.78, -75.18),
    ("Guantánamo", 19.75, -75.62, 20.78, -73.95), ("Isla de la Juventud", 21.42, -83.32, 22.10, -82.48),
]
CLASSES = ["autopista", "troncal", "principal", "secundaria", "terciaria", "sin clasificar", "de barrio", "de servicio"]
AUTO = 1  # kAutoAccess de Valhalla


def bits(value, start, count):
    return (value >> start) & ((1 << count) - 1)


def zigzag(data, pos):
    result = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return (result >> 1) ^ -(result & 1), pos


def read_ways(path):
    """{way de OSM: nombres, si los carros van a favor / en contra del way,
    clase y un punto}, leído de las baldosas de Valhalla 3.6 del tar."""
    ways = {}
    with tarfile.open(path) as tar:
        for member in tar:
            if not member.name.endswith(".gph"):
                continue
            d = tar.extractfile(member).read()
            word = struct.unpack_from("<Q", d, 40)[0]
            nodes, edges = bits(word, 0, 21), bits(word, 21, 21)
            if edges == 0:
                continue
            transitions = struct.unpack_from("<I", d, 48)[0] & 0x3FFFFF
            info_offset, text_offset = struct.unpack_from("<II", d, 104)
            base = 272 + nodes * 32 + transitions * 8
            for i in range(edges):
                o = base + i * 48
                w0, w1 = struct.unpack_from("<QQ", d, o)
                w3, w4 = struct.unpack_from("<II", d, o + 20)
                forward = bits(w0, 61, 1)
                e = info_offset + bits(w1, 0, 25)
                low, high = struct.unpack_from("<II", d, e)
                inner = struct.unpack_from("<I", d, e + 8)[0]
                way_id = low | (bits(high, 23, 8) << 32) | (bits(inner, 20, 8) << 40)
                way = ways.get(way_id)
                if way is None:
                    count = bits(inner, 0, 4)
                    names = []
                    for k in range(count):
                        name_info = struct.unpack_from("<I", d, e + 12 + 4 * k)[0]
                        if bits(name_info, 29, 1):
                            continue
                        start = text_offset + bits(name_info, 0, 24)
                        names.append(d[start:d.index(b"\0", start)].decode("utf-8", "replace"))
                    lat, pos = zigzag(d, e + 12 + 4 * count + bits(inner, 28, 2))
                    lon, _ = zigzag(d, pos)
                    way = ways[way_id] = {"names": names, "f": False, "r": False,
                                          "class": bits(w3, 18, 3), "point": (lat / 1e6, lon / 1e6)}
                if bits(w4, 0, 12) & AUTO:
                    way["f" if forward else "r"] = True
    return ways


def state(way):
    if way is None:
        return "no existe"
    return {(True, True): "doble sentido", (True, False): "un sentido", (False, True): "un sentido",
            (False, False): "sin paso de carros"}[(way["f"], way["r"])]


# Qué cambió, en la lista de la app (la app lo dice en su idioma).
CHANGE_CODES = {
    "al revés": "reversed",
    "doble sentido → un sentido": "oneWay",
    "sin paso de carros → un sentido": "opened",
    "sin paso de carros → doble sentido": "opened",
    "un sentido → doble sentido": "twoWay",
    "un sentido → sin paso de carros": "closed",
    "doble sentido → sin paso de carros": "closed",
}
# Lo que la app enseña como mucho (cuba-routing.json no debe pesar mucho).
MAX_APP_CHANGES = 500


def app_changes(rows):
    """Los tramos para la app: los de una misma calle y provincia con el
    mismo cambio van una sola vez (una calle partida en varios ways)."""
    seen, changes = set(), []
    for prov, name, _kind, change, way_id, (lat, lon) in rows:
        street = "" if name == "(sin nombre)" else name
        code = CHANGE_CODES.get(change)
        key = (prov, street, code)
        if code is None or (street and key in seen):
            continue
        seen.add(key)
        changes.append({"province": "" if prov == "fuera de las provincias" else prov,
                        "street": street, "change": code, "way": way_id,
                        "lat": round(lat, 6), "lon": round(lon, 6)})
    return changes[:MAX_APP_CHANGES]


def province(point):
    lat, lon = point
    inside = [((n - s) * (e - w), name) for name, s, w, n, e in PROVINCES if s <= lat <= n and w <= lon <= e]
    return min(inside)[1] if inside else "fuera de las provincias"


def main():
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    old, new = read_ways(sys.argv[1]), read_ways(sys.argv[2])
    rows = []
    for way_id in set(old) & set(new):
        a, b = old[way_id], new[way_id]
        if (a["f"], a["r"]) == (b["f"], b["r"]):
            continue
        before, after = state(a), state(b)
        change = "al revés" if before == after == "un sentido" else f"{before} → {after}"
        rows.append((province(b["point"]), ", ".join(b["names"]) or "(sin nombre)", CLASSES[b["class"]],
                     change, way_id, b["point"]))
    added = [w for w in set(new) - set(old) if new[w]["f"] or new[w]["r"]]
    removed = [w for w in set(old) - set(new) if old[w]["f"] or old[w]["r"]]
    rows.sort(key=lambda r: (r[0] != "La Habana", r[0], r[1]))

    lines = ["# Rutas de Cuba: cambios para revisar", ""]
    if not rows:
        lines.append("Ningún tramo cambió de sentido ni de paso de carros.")
    else:
        lines.append(f"**{len(rows)} tramos cambiaron de sentido o de paso de carros.** "
                     "Las rutas nuevas no se publican hasta que alguien que conozca esas calles diga que están bien.")
    lines += ["", f"Tramos nuevos por los que pasan carros: {len(added)}. Tramos quitados: {len(removed)} "
              "(muchos son solo calles que OpenStreetMap partió en dos).", ""]
    by_province = collections.Counter(r[0] for r in rows)
    if rows:
        lines += ["| Provincia | Tramos |", "| --- | --- |"]
        lines += [f"| {p} | {n} |" for p, n in by_province.most_common()]
        lines += ["", "| Provincia | Calle | Tipo | Cambio | En el mapa |", "| --- | --- | --- | --- | --- |"]
        for prov, name, kind, change, way_id, (lat, lon) in rows[:300]:
            lines.append(f"| {prov} | {name} | {kind} | {change} | "
                         f"[way {way_id}](https://www.openstreetmap.org/way/{way_id}#map=18/{lat:.5f}/{lon:.5f}) |")
        if len(rows) > 300:
            lines.append(f"\n…y {len(rows) - 300} más.")
    lines += ["", "Para publicar estas rutas después de revisarlas: Actions → «Publicar rutas de Cuba ya "
              "comprobadas», con el número de esta construcción. Si una calle está mal, va a "
              "cuba-correcciones.json y se vuelven a hacer."]
    with open(sys.argv[3], "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if len(sys.argv) == 5:
        with open(sys.argv[4], "w", encoding="utf-8") as f:
            json.dump(app_changes(rows), f, ensure_ascii=False, indent=1)
            f.write("\n")
    print(f"tramos que cambiaron: {len(rows)} ({dict(by_province)}); nuevos {len(added)}, quitados {len(removed)}")


if __name__ == "__main__":
    main()
