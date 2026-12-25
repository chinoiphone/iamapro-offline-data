#!/usr/bin/env python3
"""Comprueba los carriles con otra cosa que dice el mapa: a dónde lleva cada carril
(`destination:lanes`) y a dónde va cada calle que sale (`destination`).

Uso: check_lanes.py ESTADO.osm.pbf [cuántos enseñar]"""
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


def check(streets, tags_of):
    """[(cómo quedó, latitud, longitud, carriles, flechas nuestras, carriles del letrero)]"""
    for way in streets.ways:
        for text, side in streets.ways[way][4]:
            lanes = text.split("|")
            said = places_by_lane(tags_of[way], side, len(lanes))
            reached = said and b.junction(streets, way, side, text)
            found = reached and b.exits(streets, way, side, reached)
            if not found:
                continue
            origin = reached[0][-1]
            options = []
            for step in reached[1]:
                point = b.along(streets.walk(step, 100)[0], 40)
                if point:
                    options.append((places(tags_of[step[0]], step[2]), (
                        (point[1] - origin[1]) * 111320 * math.cos(math.radians(origin[0])), (point[0] - origin[0]) * 111320)))
            if len(options) < 2 or not all(names for names, _ in options):
                continue
            by_lane = [[bool(lane & names) for lane in said] for names, _ in options]
            # Cada carril tiene que llevar a alguna, y las ramas ser distintas.
            if not all(map(any, zip(*by_lane))) or any(not any(good) for good in by_lane) or by_lane[0] == by_lane[1]:
                continue
            for good, (_, point) in zip(by_lane, options):
                arrows, _, shape, later = min(found, key=lambda f: math.dist(f[2][0], point))
                ours = [b.is_good(lane, arrows + later) for lane in lanes] if arrows + later else []
                if not any(ours) or math.dist(shape[0], point) > 4:
                    how = "callado"
                elif ours == good:
                    how = "igual"
                elif all(a or not c for a, c in zip(ours, good)):
                    how = "de más"
                elif all(c or not a for a, c in zip(ours, good)):
                    how = "de menos"
                else:
                    how = "distinto"
                yield how, origin[0], origin[1], text, arrows + later, "".join("x" if g else "-" for g in good)


def main(path, shown=40):
    tags_of = {}
    add = b.Streets.add

    def remember(self, way, tags, nodes):
        tags_of[way] = tags
        add(self, way, tags, nodes)

    b.Streets.add = remember
    found = list(check(b.read(path), tags_of))
    print(json.dumps(collections.Counter(how for how, *_ in found), ensure_ascii=False))
    for how, lat, lon, *rest in [f for f in found if f[0] not in ("igual", "callado")][:shown]:
        print(f"{how:9s} {lat:.5f},{lon:.5f}", *rest)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 40)
