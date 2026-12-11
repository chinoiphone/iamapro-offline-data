#!/usr/bin/env python3
"""Rutas de control de cuba-correcciones.json.

  controles_cuba.py pedidos correcciones.json carpeta
      escribe en la carpeta un pedido de ruta por control (control-N.json)
  controles_cuba.py comprobar correcciones.json carpeta
      lee las respuestas (respuesta-N.json) y falla si una ruta no cumple:
      «max_m» = por ahí se puede ir directo; «min_m» = está prohibido, la ruta
      tiene que dar la vuelta.
"""
import json
import os
import sys


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in ("pedidos", "comprobar"):
        sys.exit(__doc__)
    modo, archivo, carpeta = sys.argv[1:]
    with open(archivo, encoding="utf-8") as f:
        controles = json.load(f)["controles"]
    os.makedirs(carpeta, exist_ok=True)
    malos = 0
    for i, c in enumerate(controles):
        if modo == "pedidos":
            pedido = {
                "locations": [
                    {"lat": c["desde"][0], "lon": c["desde"][1]},
                    {"lat": c["hasta"][0], "lon": c["hasta"][1]},
                ],
                "costing": "auto",
                "format": "osrm",
            }
            with open(os.path.join(carpeta, f"control-{i}.json"), "w") as f:
                json.dump(pedido, f)
            continue
        metros = None
        try:
            # valhalla_service puede escribir avisos antes de la respuesta.
            with open(os.path.join(carpeta, f"respuesta-{i}.json")) as f:
                for linea in f:
                    if '"routes"' in linea:
                        metros = json.loads(linea[linea.index("{"):])["routes"][0]["distance"]
        except (OSError, ValueError, KeyError, IndexError):
            metros = None
        if metros is None:
            print(f"MAL  {c['nombre']}: sin ruta")
            malos += 1
            continue
        bien = metros <= c.get("max_m", float("inf")) and metros >= c.get("min_m", 0)
        print(f"{'bien' if bien else 'MAL '} {c['nombre']}: {metros:.0f} m")
        malos += 0 if bien else 1
    if modo == "pedidos":
        print(f"pedidos: {len(controles)}")
    elif malos:
        sys.exit(f"{malos} rutas de control no cumplen: no se publican estas rutas")


if __name__ == "__main__":
    main()
