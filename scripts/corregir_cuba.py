#!/usr/bin/env python3
"""Pone a las calles de cuba-correcciones.json el sentido confirmado.

OpenStreetMap tiene calles con el sentido mal (San Pedro, en el Cerro: el
tramo de Ayestarán a Santa Catalina al revés desde 2017). Antes de hacer las
rutas, este programa cambia la etiqueta oneway de esas calles según el
archivo. Si una calle ya no está, o ya no va de un nodo al otro, termina con
error: las rutas no se hacen hasta revisar la corrección.

Con `clase`, además, la calle deja de ser un camino solo de a pie: hay calles
de tierra por las que pasan carros y que el mapa da por cerradas. Lleva la
clase (`highway`) que tenía antes de que la cerraran.

Uso: corregir_cuba.py correcciones.json entrada.osm.pbf salida.osm.pbf
"""
import json
import sys

import osmium


CLASES = ("residential", "unclassified", "service", "track")


def leer_correcciones(ruta):
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    correcciones = {}
    for c in datos["sentidos"]:
        if c["sentido"] not in ("un sentido", "doble sentido"):
            sys.exit(f"sentido desconocido en {c['calle']}: {c['sentido']}")
        if c.get("clase", "track") not in CLASES:
            sys.exit(f"clase desconocida en {c['calle']}: {c['clase']}")
        correcciones[int(c["way"])] = c
    return correcciones


def etiquetas_nuevas(way, c):
    """Las etiquetas del way con el sentido de la corrección."""
    nodos = [n.ref for n in way.nodes]
    desde, hasta = int(c["desde_nodo"]), int(c["hasta_nodo"])
    if desde not in nodos or hasta not in nodos:
        sys.exit(f"{c['calle']} ({c['tramo']}, way {way.id}) ya no va del nodo "
                 f"{desde} al {hasta}: revisar la corrección")
    etiquetas = {t.k: t.v for t in way.tags}
    for clave in ("oneway", "oneway:motor_vehicle", "oneway:vehicle", "oneway:motorcar"):
        etiquetas.pop(clave, None)
    if c["sentido"] == "un sentido":
        etiquetas["oneway"] = "yes" if nodos.index(desde) < nodos.index(hasta) else "-1"
    else:
        etiquetas["oneway"] = "no"
    if "clase" in c:
        etiquetas["highway"] = c["clase"]
    return etiquetas


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    correcciones = leer_correcciones(sys.argv[1])
    vistas = set()
    with osmium.SimpleWriter(sys.argv[3], overwrite=True) as salida:
        for obj in osmium.FileProcessor(sys.argv[2]):
            if obj.is_way() and obj.id in correcciones:
                c = correcciones[obj.id]
                antes = obj.tags.get("oneway", "(sin oneway)")
                etiquetas = etiquetas_nuevas(obj, c)
                salida.add(obj.replace(tags=etiquetas))
                vistas.add(obj.id)
                print(f"{c['calle']}, {c['tramo']}: oneway {antes} -> {etiquetas['oneway']}"
                      + (f", highway {obj.tags.get('highway')} -> {c['clase']}" if "clase" in c else ""))
            else:
                salida.add(obj)
    faltan = set(correcciones) - vistas
    if faltan:
        sys.exit(f"calles corregidas que ya no están en OpenStreetMap: {sorted(faltan)}")
    print(f"correcciones puestas: {len(vistas)}")


if __name__ == "__main__":
    main()
