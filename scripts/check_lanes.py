#!/usr/bin/env python3
"""Comprueba los carriles con otra cosa que dice el mapa: a dónde lleva cada carril
(`destination:lanes`) y a dónde va cada calle que sale (`destination`).

Uso: check_lanes.py ESTADO.osm.pbf [cuántos enseñar] [calles de los sitios malos.json]"""
import collections
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_lanes as b

KEYS = ("destination", "destination:ref", "destination:street", "destination:ref:to")


def words(text):
    return {word.strip().lower() for word in text.split(";") if word.strip()}


def places(tags, side):
    """Los letreros de una calle, sin saber de qué carril."""
    suffixes = (":forward" if side > 0 else ":backward", "")
    found = [words(tags[key + s]) for key in KEYS for s in suffixes if key + s in tags]
    for key in KEYS:
        for s in suffixes:
            found += [words(lane) for lane in tags.get(f"{key}:lanes{s}", "").split("|")]
    if tags.get("ref"):
        found.append(words(tags["ref"]))
    return set().union(*found)


def places_by_lane(tags, side, count):
    """Los letreros de cada carril; nada si alguno no dice."""
    suffixes = (":forward" if side > 0 else ":backward",) + (("",) if b.direction(tags) == side else ())
    found = [set() for _ in range(count)]
    for key in KEYS:
        for s in suffixes:
            lanes = tags.get(f"{key}:lanes{s}", "").split("|")
            if len(lanes) == count:
                for index, lane in enumerate(lanes):
                    found[index] |= words(lane)
    return found if all(found) else None


def far(point, line):
    """Metros de un punto a una línea."""
    best = math.inf
    for (x1, y1), (x2, y2) in zip(line, line[1:]):
        dx, dy = x2 - x1, y2 - y1
        along = max(0, min(1, ((point[0] - x1) * dx + (point[1] - y1) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
        best = min(best, math.dist(point, (x1 + along * dx, y1 + along * dy)))
    return best


def same_end(one, two):
    """¿Acaban las dos salidas en la misma calle? (El ramal para doblar y la esquina.)"""
    one, two = [(0, 0), *one], [(0, 0), *two]
    return min(far(one[-1], two), far(two[-1], one)) < 15


def check(streets, tags_of):
    """Por cada salida: (cómo quedó, latitud, longitud, carriles, flechas nuestras,
    carriles que encendemos, los del letrero, forma). «otra calle»: encendemos alguno que lleva a otra."""
    for way in streets.ways:
        for text, side in streets.ways[way][4]:
            lanes = text.split("|")
            said = places_by_lane(tags_of[way], side, len(lanes))
            reached = said and b.junction(streets, way, side, text)
            found = reached and b.exits(streets, way, side, reached)
            if not found:
                continue
            origin, options = reached[0][-1], reached[1]
            names = [places(tags_of[step[0]], step[2]) for step in options]
            if len(options) < 2 or not all(names):
                continue
            by_lane = [[bool(lane & some) for lane in said] for some in names]
            # Cada carril tiene que llevar a alguna, y las ramas ser distintas.
            if not all(map(any, zip(*by_lane))) or any(not any(good) for good in by_lane) or by_lane[0] == by_lane[1]:
                continue
            for arrows, _, shape, later, first, chosen in found:
                if len(first) != 1 or first[0] not in options:
                    continue
                good = by_lane[options.index(first[0])]
                shown = "".join(sorted({*arrows, *later}, key=b.ORDER.index))
                ours = [b.is_good(lane, shown) and (chosen is None or i in chosen) for i, lane in enumerate(lanes)] if shown else []
                strange = [n for n, (a, c) in enumerate(zip(ours, good)) if a and not c]
                if not any(ours):
                    how = "callado"
                elif ours == good:
                    how = "igual"
                elif not strange:
                    how = "parte"
                else:
                    others = [step for step, row in zip(options, by_lane) if any(row[n] for n in strange)]
                    how = "mismo fin" if all(
                        any(same_end(shape, f[2]) for f in found if f[4] == [step]) for step in others) else "otra calle"
                marks = "".join("x" if g else "-" for g in ours)
                yield how, origin[0], origin[1], text, shown, marks, "".join("x" if g else "-" for g in good), shape[:4]


def main(path, shown=40, folder=None):
    """Con `folder`: deja ahí las calles que rodean cada sitio malo, para mirarlo."""
    tags_of, doors = {}, []
    add, add_door = b.Streets.add, b.Streets.add_door

    def remember(self, way, tags, nodes):
        tags_of[way] = tags
        add(self, way, tags, nodes)

    def remember_door(self, tags, nodes):
        doors.append((tags, nodes))
        add_door(self, tags, nodes)

    b.Streets.add, b.Streets.add_door = remember, remember_door
    streets = b.read(path)
    found = list(check(streets, tags_of))
    print(json.dumps(collections.Counter(how for how, *_ in found), ensure_ascii=False))
    bad = [f for f in found if f[0] == "otra calle"]
    for how, lat, lon, *rest in bad[:shown]:
        print(f"{how} {lat:.5f},{lon:.5f}", *rest)
    if folder:
        places_ = [(lat, lon) for _, lat, lon, *_ in bad]

        def is_near(points):
            return any(abs(y - lat) < 0.0045 and abs(x - lon) < 0.006 for y, x in points for lat, lon in places_)

        ways = [(way, tags_of[way], list(zip(w[0], w[1]))) for way, w in streets.ways.items() if is_near(w[1])]
        ways += [(-n, tags, [(node[0], node[1:]) for node in nodes])
                 for n, (tags, nodes) in enumerate(doors, 1) if is_near([node[1:] for node in nodes])]
        with open(folder, "w") as file:
            json.dump([{"id": way, "tags": tags, "nodes": [n for n, _ in nodes],
                        "geometry": [{"lat": round(p[0], 6), "lon": round(p[1], 6)} for _, p in nodes]}
                       for way, tags, nodes in ways], file, separators=(",", ":"))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 40, *sys.argv[3:4])
