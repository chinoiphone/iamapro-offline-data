#!/usr/bin/env python3
"""Los carriles de EE. UU. para IAmapro: hacia dónde va cada uno al llegar a un
cruce o a una salida (`turn:lanes` de OpenStreetMap), y qué calles salen de ahí.

Uso:
  build_lanes.py estado <registros.txt> <calles.osm.pbf>   los de un estado
  build_lanes.py juntar <carpeta> <registros.txt>...       los trozos de la app

Una flecha sola no dice por qué carril ir: «izquierda» puede ser para la calle de
antes, y en una autopista las dos ramas van casi rectas. Por eso se sigue el mapa
desde el final de cada calle con carriles hasta donde se separan los caminos, y
se guarda cada salida con su forma y las flechas que llevan a ella. La app mira
cuál toma la ruta.

Salen trozos de 1° × 2° (`N37W122.bin`: de la latitud 37 a la 38 y de la longitud
-122 a la -120), comprimidos (deflate). Dentro, texto:

    3                                          versión
    33490,10913,145,l|s|s|sr,l-39:8,s22:33:45:66,r31:-25
        latitud y longitud donde se separan los caminos, desde la esquina del
        trozo (cienmilésimas de grado); rumbo con el que se llega; carriles, de
        izquierda a derecha; y las salidas: las flechas que llevan a ella (puede
        no haber) y por dónde pasa a los 40, 80, 140, 200, 300 y 450 m (metros al
        este y al norte), los que hagan falta para no confundirla con otra: otros
        mapas separan una salida de autopista hasta 200 m más adelante.
    33490,10913,145,l|l|r|r,lrABC-2:40,rD6:40
        Con la misma flecha se puede ir a dos calles. Si no basta con ella, detrás van
        los carriles, en mayúsculas: A es el primero de la izquierda.

Flechas: a izquierda cerrada, l izquierda, b izquierda suave, s recto, c derecha
suave, r derecha, d derecha cerrada, u vuelta en U. Un carril vacío no tiene
flecha pintada. Y por los que no se manda a nadie: h de varios ocupantes (el del
rombo), g de guagua, n cerrado o que se acaba. Los de bicicleta no salen.
"""
import collections
import functools
import itertools
import json
import math
import os
import sys
import zlib

LETTERS = {
    "reverse": "u", "sharp_left": "a", "left": "l", "slight_left": "b", "through": "s",
    "slight_right": "c", "right": "r", "sharp_right": "d",
}
ORDER = "ualbscrdhgn"
CARPOOL, BUS, CLOSED = "hgn"
ANGLES = {"a": -135, "l": -90, "b": -45, "s": 0, "c": 45, "r": 90, "d": 135}
# Lo que se mira hacia atrás para saber con qué rumbo se llega (metros).
APPROACH = 25
# A qué distancias se dice por dónde pasa cada salida.
SHAPE = (40, 80, 140, 200, 300, 450)
# Hasta dónde valen unos carriles si la calle sigue con los mismos.
REACH = 150
# Y si no se sabe que sean los mismos: el cruce, que a veces es un trozo aparte.
CROSSING = 25
DRIVABLE = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
    "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
}


# ---------------------------------------------------------------- Los carriles

def encode(text, special=(), bikes=()):
    """«left|through|through;right» → «l|s|sr»; nada si no dice nada útil.
    `special`: {índice: letra} de los que no son para cualquier carro; `bikes`:
    los de bicicleta."""
    lanes = []
    for index, lane in enumerate(text.split("|")):
        if index in bikes:
            continue
        turns = [turn.strip().lower() for turn in lane.split(";")]
        letters = {LETTERS.get(turn, "") for turn in turns}
        if index in special:
            letters.add(special[index])
        elif any(turn.startswith("merge") for turn in turns):
            letters.add(CLOSED)
        lanes.append("".join(sorted((x for x in letters if x), key=ORDER.index)))
    if len(lanes) < 2 or len(lanes) > 12 or not any(painted(lane) for lane in lanes):
        return None
    return "|".join(lanes)


def painted(lane):
    """Solo las flechas pintadas."""
    return "".join(x for x in lane if x in ANGLES or x == "u")


def special_lanes(tags, suffix):
    """({índice: letra} de los que no son para cualquier carro, los de bicicleta)"""
    count = len(tags["turn:lanes" + suffix].split("|"))

    def having(key, *values):
        lanes = tags.get(key + suffix, "").split("|")
        return {i for i, lane in enumerate(lanes) if lane.strip().lower() in values} if len(lanes) == count else set()

    # Por orden: lo último manda, que es lo que se ve pintado.
    special = {}
    for letter, lanes in (
        (CLOSED, having("access:lanes", "no", "private")),
        (CLOSED, having("vehicle:lanes", "no", "private")),
        (CLOSED, having("motor_vehicle:lanes", "no", "private")),
        (BUS, having("bus:lanes", "designated") | having("psv:lanes", "designated")),
        (CARPOOL, having("hov:lanes", "designated")),
    ):
        special.update(dict.fromkeys(lanes, letter))
    bikes = {i for i in having("bicycle:lanes", "designated") if special.get(i) not in (BUS, CARPOOL)}
    return special, bikes


def direction(tags):
    """1: solo se va como está dibujada; -1: solo al revés; 0: en los dos sentidos."""
    oneway = tags.get("oneway", "").lower()
    if oneway in ("-1", "reverse"):
        return -1
    if oneway in ("yes", "true", "1"):
        return 1
    if oneway != "no" and (tags.get("highway") == "motorway" or is_circle(tags)):
        return 1
    return 0


def lane_count(tags, side):
    """Cuántos carriles tiene en un sentido (1: como está dibujada); nada si no
    lo dice."""
    count = tags.get("lanes:forward" if side > 0 else "lanes:backward", "")
    if not count and direction(tags) == side:
        count = tags.get("lanes", "")
    return int(count) if count.isdigit() else None


def lanes_beyond(tags, side):
    """Cuántos carriles tendrá una calle a la que se entra. Si no lo dice: uno en un
    ramal, y la mitad donde se va en los dos sentidos."""
    count, all_lanes = lane_count(tags, side), tags.get("lanes", "")
    if count:
        return count
    if direction(tags) == 0:
        return int(all_lanes) // 2 if all_lanes.isdigit() and int(all_lanes) % 2 == 0 else None
    return 1 if tags.get("highway", "").endswith("_link") else None


def only_arrow(tags, side):
    """Las flechas de una calle de un solo carril en ese sentido (1: como está
    dibujada)."""
    suffixes = (":forward" if side > 0 else ":backward",) + (("",) if direction(tags) == side else ())
    said = next((tags[key + s] for s in suffixes for key in ("turn:lanes", "turn") if tags.get(key + s)), "")
    return {LETTERS.get(turn.strip().lower(), "s") for turn in said.split(";")} if said and "|" not in said else set()


def is_circle(tags):
    return tags.get("junction") in ("roundabout", "circular")


def is_street(tags):
    """¿Pasan los carros? De las de servicio, solo las que tienen nombre: las de
    los aeropuertos, no las entradas de los parqueos."""
    if tags.get("access") in ("no", "private") or tags.get("motor_vehicle") in ("no", "private"):
        return False
    return tags.get("highway") in DRIVABLE or (
        tags.get("highway") == "service" and "name" in tags and "service" not in tags)


def is_door(tags):
    """La entrada de un parqueo: no es una calle, pero puede tener su carril."""
    return tags.get("highway") == "service" and not is_street(tags) \
        and tags.get("service") not in ("parking_aisle", "drive-through", "emergency_access", "slipway")


def approaches(tags):
    """[(carriles, 1 si se va como está dibujada la calle, -1 si al revés)]"""
    if not is_street(tags):
        return []
    found = []
    if tags.get("turn:lanes") and direction(tags):
        # De doble sentido y sin decir en cuál: no se sabe, no se usa.
        found.append(("", direction(tags)))
    if tags.get("turn:lanes:forward") and direction(tags) >= 0:
        found.append((":forward", 1))
    if tags.get("turn:lanes:backward") and direction(tags) <= 0:
        found.append((":backward", -1))
    encoded = []
    for suffix, way in found:
        special, bikes = special_lanes(tags, suffix)
        # Si no cuadra con los que dice que tiene la calle, uno de los dos está mal.
        count = tags.get("lanes" + suffix, "")
        said = len(tags["turn:lanes" + suffix].split("|"))
        if count.isdigit() and int(count) not in (said, said - len(bikes)):
            continue
        lanes = encode(tags["turn:lanes" + suffix], special, bikes)
        if lanes:
            encoded.append((lanes, way))
    return encoded


# ------------------------------------------------------------------ El terreno

def meters(a, b):
    """Distancia corta, en plano."""
    x = (b[1] - a[1]) * 111320 * math.cos(math.radians((a[0] + b[0]) / 2))
    y = (b[0] - a[0]) * 111320
    return math.hypot(x, y)


def bearing(a, b):
    x = (b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    y = b[0] - a[0]
    return round(math.degrees(math.atan2(x, y))) % 360


def turn(start, end):
    """De un rumbo a otro: + a la derecha."""
    return (end - start + 540) % 360 - 180


def along(points, distance):
    """El punto a tantos metros; nada si no llega."""
    for a, b in zip(points, points[1:]):
        step = meters(a, b)
        if step >= distance:
            share = distance / step if step else 0
            return (a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share)
        distance -= step
    return None


def beyond(points, distance):
    """El punto a tantos metros, siguiendo derecho donde se acaba la calle."""
    left = distance - sum(meters(a, b) for a, b in zip(points, points[1:]))
    end, heading = points[-1], math.radians(Streets.heading(points))
    return (end[0] + left * math.cos(heading) / 111320,
            end[1] + left * math.sin(heading) / (111320 * math.cos(math.radians(end[0]))))


def cell(lat, lon):
    south, west = math.floor(lat), math.floor(lon / 2) * 2
    name = f"{'N' if south >= 0 else 'S'}{abs(south):02d}{'E' if west >= 0 else 'W'}{abs(west):03d}"
    return name, south, west


class Streets:
    """Las calles y cómo se unen."""

    def __init__(self):
        self.ways = {}
        self.at = collections.defaultdict(list)
        self.doors = collections.defaultdict(list)

    def add(self, way, tags, nodes):
        """`nodes`: [(número, latitud, longitud)]"""
        if len(nodes) < 2 or not is_street(tags):
            return
        self.ways[way] = (
            [n[0] for n in nodes], [(n[1], n[2]) for n in nodes], direction(tags), is_circle(tags),
            approaches(tags), (lane_count(tags, 1), lane_count(tags, -1)),
            tags.get("highway", "").endswith("_link"), tags.get("name") or tags.get("ref"),
            {side: only_arrow(tags, side) for side in (1, -1)},
            {side: lanes_beyond(tags, side) for side in (1, -1)})
        for index, node in enumerate(nodes):
            self.at[node[0]].append((way, index))

    def add_door(self, tags, nodes):
        """La entrada de un parqueo, después de todas las calles."""
        for index, node in enumerate(nodes):
            if node[0] not in self.at:
                continue
            for side in (1, -1):
                points = [(n[1], n[2]) for n in nodes[index::side]]
                if len(points) > 1 and direction(tags) * side >= 0:
                    self.doors[node[0]].append(points)

    def doors_to(self, node, heading, lanes, options):
        """Las entradas que tienen su carril: [(ángulo, puntos)]. Una por lado, si
        hay una flecha hacia ahí y ninguna calle."""
        streets = [turn(heading, self.leaving(o)) for o in options]
        found = []
        for side, letters in ((-1, "alb"), (1, "crd")):
            if not any(x in letters for x in lanes) or any(angle * side > 30 for angle in streets):
                continue
            doors = [(turn(heading, bearing(d[0], along(d, 15) or d[-1])), d) for d in self.doors.get(node, ())]
            doors = [d for d in doors if 45 <= d[0] * side <= 140]
            if doors:
                found.append(min(doors, key=lambda d: abs(abs(d[0]) - 90)))
        return found

    def out(self, node, previous):
        """Por dónde se puede seguir: [(calle, índice, 1 o -1)]"""
        found = []
        for way, index in self.at[node]:
            nodes, _, only = self.ways[way][:3]
            if only >= 0 and index + 1 < len(nodes) and nodes[index + 1] != previous:
                found.append((way, index, 1))
            if only <= 0 and index > 0 and nodes[index - 1] != previous:
                found.append((way, index, -1))
        return found

    def ends(self, step):
        """A dónde lleva un paso: (nodo, el de antes)."""
        way, index, side = step
        nodes = self.ways[way][0]
        return nodes[index + side], nodes[index]

    def point(self, step, end=1):
        way, index, side = step
        return self.ways[way][1][index + side * end]

    def has_lanes(self, step, count):
        """¿Dice que tiene tantos carriles?"""
        way, _, side = step
        return self.ways[way][5][0 if side > 0 else 1] == count

    def has_arrows(self, step, letters):
        """¿Hay ahí un carril con alguna de esas flechas?"""
        way, _, side = step
        return any(sense == side and set(letters) & set(lanes) for lanes, sense in self.ways[way][4])

    def says_lanes(self, step):
        return bool(self.lanes_of(step))

    def lanes_of(self, step):
        """Los que dice la calle en ese sentido; nada si no dice."""
        way, _, side = step
        return next((lanes.split("|") for lanes, sense in self.ways[way][4] if sense == side), [])

    def arrows_of(self, step):
        """Las flechas pintadas; un carril sin ninguna sigue recto."""
        way, _, side = step
        return {x for lane in self.lanes_of(step) for x in painted(lane) or "s"} or self.ways[way][8][side]

    def is_ramp(self, step):
        return self.ways[step[0]][6]

    def size(self, step):
        """Cuántos carriles tiene en ese sentido; nada si no se sabe."""
        return self.ways[step[0]][9][step[2]]

    def name(self, step):
        return self.ways[step[0]][7]

    def walk(self, step, length):
        """Los puntos por una salida, siempre por lo más recto, y hasta dónde se
        sabe: en la próxima bifurcación la ruta puede irse por la otra rama."""
        points = [self.point(step, 0)]
        walked, known = 0.0, None
        while True:
            points.append(self.point(step))
            walked += meters(points[-2], points[-1])
            if walked >= length:
                break
            node, previous = self.ends(step)
            options = self.out(node, previous)
            if not options:
                break
            heading = self.heading(points)
            ranked = sorted((abs(turn(heading, self.leaving(o))), i, o) for i, o in enumerate(options))
            if len(ranked) > 1 and ranked[1][0] < 35 and known is None and walked > 1:
                known = walked + 25
            step = ranked[0][2]
        return points, min(known or math.inf, walked)

    @staticmethod
    def heading(points):
        """Con qué rumbo se llega al último punto."""
        back, walked = points[-1], 0.0
        for point in reversed(points[:-1]):
            walked += meters(point, back)
            back = point
            if walked >= APPROACH:
                break
        return bearing(back, points[-1])

    def leaving(self, step):
        """El rumbo de los primeros metros de una salida."""
        way, index, side = step
        points = self.ways[way][1]
        start, walked, last = points[index], 0.0, points[index]
        index += side
        while 0 <= index < len(points):
            walked += meters(last, points[index])
            last = points[index]
            if walked >= 15:
                break
            index += side
        return bearing(start, last)


# --------------------------------------------------------- Qué flecha va a dónde

@functools.lru_cache(maxsize=200_000)
def assign(arrows, angles, aside=(), maybe=(), known=(), allowed=()):
    """Reparte las flechas distintas (de izquierda a derecha) entre las salidas
    (igual), sin cruzarse. `aside`: las salidas que se apartan de la calle, a las que
    no lleva el carril de seguir recto; `maybe`: los ramales que salen casi igual de
    rectos; `known`: las parejas (flecha, salida) que ya se saben; `allowed`: las
    flechas que pueden ser de cada salida (nada: cualquiera). Devuelve, por salida, las
    flechas seguras, y las que no encontraron salida."""
    NO_EXIT, NO_ARROW, SHARED, DOUBT = 60, 40, 30, 12
    best = {}
    # En una bifurcación todo va casi recto y manda el orden: el primer carril va
    # por la primera rama y el último por la última.
    is_fork = 2 <= len(angles) <= len(arrows) and max(angles) - min(angles) < 40 and max(map(abs, angles)) < 40
    fixed = {arrows.index(arrow): exit for arrow, exit in known}
    is_fork = is_fork and not known and not any(allowed)
    # Con una flecha por rama, aunque diga «izquierda» y «derecha».
    if is_fork and (arrows[0] in "bs" or len(arrows) == len(angles)):
        fixed[0] = 0
    if is_fork and (arrows[-1] in "sc" or len(arrows) == len(angles)):
        fixed[len(arrows) - 1] = len(angles) - 1
    straight = fixed.get(arrows.index("s")) if "s" in arrows else None
    if straight in maybe and is_fork:
        return ("",) * len(angles), ""  # El orden dice una cosa y el mapa otra.
    if straight in aside and is_fork:
        fixed = {}

    def explore(index, first, chosen, cost):
        if index == len(arrows):
            found = [c for c in chosen if c is not None]
            used = set(found)
            total = cost + NO_ARROW * (len(angles) - len(used)) + SHARED * (len(found) - len(used))
            for arrow, exit in enumerate(chosen):
                key = (arrow, exit)
                if total < best.get(key, (math.inf,))[0]:
                    best[key] = (total, chosen)
            return
        if index not in fixed:
            explore(index + 1, first, chosen + (None,), cost + NO_EXIT)
        for exit in [fixed[index]] if index in fixed else range(first, len(angles)):
            if allowed and allowed[exit] is not None and arrows[index] not in allowed[exit]:
                continue
            if index in fixed or arrows[index] != "s" or exit not in aside:
                explore(index + 1, exit, chosen + (exit,), cost + abs(ANGLES[arrows[index]] - angles[exit]))

    explore(0, 0, (), 0)
    result, lost = [""] * len(angles), ""
    for arrow, letter in enumerate(arrows):
        ranked = sorted((cost, -1 if exit is None else exit) for (a, exit), (cost, _) in best.items() if a == arrow)
        cost, exit = ranked[0]
        if exit < 0:
            lost += letter
        elif len(ranked) < 2 or ranked[1][0] - cost >= DOUBT:
            result[exit] += letter
    return tuple(result), lost


def serve(letters, angles, aside=(), maybe=(), known=(), allowed=()):
    """Las flechas que llevan a cada salida, y las que no llevan a ninguna."""
    arrows = tuple(x for x in ORDER if x in ANGLES and x in letters)
    each = assign(arrows, tuple(angles), tuple(aside), tuple(maybe), tuple(known), tuple(allowed))
    # Varias calles al mismo lado y una sola flecha: vale para todas (el ramal
    # para doblar a la derecha y la esquina de después). La de enfrente no, aunque
    # tuerza un poco.
    groups = []
    ahead = min((i for i in range(len(angles)) if i not in aside), key=lambda i: abs(angles[i]), default=None)
    if "s" not in arrows or ahead is None or abs(angles[ahead]) >= 45 or any(arrow == "s" for arrow, _ in known):
        ahead = None
    for index, angle in enumerate(angles):
        side = 0 if index == ahead else -1 if angle <= -25 else 1 if angle >= 25 else 0
        if any(exit == index and ANGLES[arrow] * side <= 0 for arrow, exit in known):
            side = 0
        kinds = [x for x in arrows if ANGLES[x] * side > 0]
        is_same = not allowed or not groups or allowed[groups[-1][1][0]] == allowed[index]
        if side and len(kinds) == 1 and groups and groups[-1][0] == side and is_same:
            groups[-1][1].append(index)
        else:
            groups.append((side if len(kinds) == 1 else 0, [index]))
    if len(groups) == len(angles):
        return list(each[0]), each[1]
    wanted = [next((ANGLES[x] for x in arrows if ANGLES[x] * side > 0), 0) if side else 0 for side, _ in groups]
    nearest = tuple(min((angles[i] for i in members), key=lambda a: abs(a - want))
                    for (_, members), want in zip(groups, wanted))
    served, lost = assign(arrows, nearest, *(
        tuple(i for i, (_, members) in enumerate(groups) if set(members) <= set(some)) for some in (aside, maybe)),
        tuple((arrow, next(i for i, (_, members) in enumerate(groups) if exit in members)) for arrow, exit in known),
        tuple(allowed[members[0]] for _, members in groups) if allowed else ())
    # Si así una flecha se queda sin calle, es que una de ellas es la suya: la
    # calle por la que se sigue derecho hace una curva.
    if len(each[1]) < len(lost):
        found = list(each[0])
        for side, members in groups:
            arrow = "".join(x for x in arrows if ANGLES[x] * side > 0)
            if len(members) > 1 and arrow not in each[1] and not any(arrow in found[i] for i in range(len(angles))):
                found = [found[i] or arrow if i in members else found[i] for i in range(len(angles))]
        return found, each[1]
    result = [""] * len(angles)
    for (_, members), found in zip(groups, served):
        for index in members:
            result[index] = found
    return result, lost


# ---------------------------------------------------------------- Las salidas

def side_of(origin, heading, point):
    """Metros a la derecha de donde se iba."""
    x = (point[1] - origin[1]) * 111320 * math.cos(math.radians(origin[0]))
    y = (point[0] - origin[0]) * 111320
    angle = math.radians(heading)
    return x * math.cos(angle) - y * math.sin(angle)


def junction(streets, way, side, lanes):
    """Donde se separan los caminos después de una calle con esos carriles:
    (puntos de la llegada, pasos que salen, entradas de parqueos); nada si no se
    sabe."""
    count = len(lanes.split("|"))
    nodes, points, _, circle = streets.ways[way][:4]
    if circle:
        return None
    trail = points[:] if side > 0 else points[::-1]
    step = (way, len(nodes) - 2, 1) if side > 0 else (way, 1, -1)
    walked, is_same = 0.0, True
    while True:
        # Pasado el final, el carril para doblar ya puede haberse acabado: era para
        # la entrada de un parqueo.
        if walked > REACH or (walked > CROSSING and not is_same):
            return None
        node, previous = streets.ends(step)
        options = streets.out(node, previous)
        if not options or any(streets.ways[o[0]][3] for o in options):
            return None  # Se acaba, o es una rotonda.
        heading = Streets.heading(trail)
        doors = streets.doors_to(node, heading, lanes, options) if walked <= CROSSING else []
        # Con una sola salida que dobla, ahí es donde se dobla (los otros
        # carriles van a sitios que no están en el mapa).
        if len(options) > 1 or doors or abs(turn(heading, streets.leaving(options[0]))) >= 40:
            return trail, options, doors
        step = options[0]
        if streets.says_lanes(step):
            return None  # Los carriles de esa mandan.
        is_same = is_same and streets.has_lanes(step, count)
        trail.append(streets.point(step))
        walked += meters(trail[-2], trail[-1])


def just_before(streets, way, side, lanes, letters):
    """Lo mismo que `junction`, desde una calle hacia el lado de esas flechas que
    sale unos metros antes de que acabe el tramo: al llegar a una avenida no
    siempre se corta en la primera calzada."""
    nodes, points = streets.ways[way][:2]
    nodes, points = nodes[::side], points[::side]
    places, walked = [], 0.0
    for index in range(len(nodes) - 2, 0, -1):
        walked += meters(points[index + 1], points[index])
        if walked > CROSSING:
            break
        places.append(index)

    def goes(angle):
        return any(angle * ANGLES[x] > 0 and abs(angle) >= 30 for x in letters if x in ANGLES)

    # Antes una calle que un parqueo.
    for only_streets in (True, False):
        for index in places:
            trail = points[:index + 1]
            heading, options = Streets.heading(trail), streets.out(nodes[index], nodes[index - 1])
            doors = [] if only_streets else streets.doors_to(nodes[index], heading, lanes, options)
            turns = [turn(heading, streets.leaving(o)) for o in options if o[0] != way] + [angle for angle, _ in doors]
            if any(goes(angle) for angle in turns):
                return trail, options, doors
    return None


def exits(streets, way, side, reached, is_before=False):
    """Las salidas del sitio al que llega una calle con carriles (`reached`: ver
    `junction`), de izquierda a derecha: [(flechas, ángulo, forma, flechas para más
    allá, por dónde empieza, sus carriles si no basta con las flechas)]; nada si no se
    sabe. `is_before`: empieza antes de que se acabe la calle."""
    trail, options, doors = reached
    origin, heading = trail[-1], Streets.heading(trail)
    arriving = (way, None, side)
    letters, count = streets.arrows_of(arriving), len(streets.lanes_of(arriving))
    # El que se acaba no llega al cruce.
    said = streets.lanes_of(arriving)
    places = [i for i, lane in enumerate(said) if CLOSED not in lane]
    lanes = [painted(said[i]) or "s" for i in places]

    # El rumbo con que se llega: el de los últimos metros, que puede venir en curva.
    arrival = bearing(along(trail[::-1], 10) or trail[0], origin)

    def branch(steps, before):
        """`steps`: los pasos hasta la salida; `before`: metros hasta ahí."""
        first = [streets.point(s, 0) for s in steps]
        points, known = streets.walk(steps[-1], SHAPE[-1] - before + 1)
        points = first[:-1] + points
        start = points[len(steps) - 1]
        ahead = along(points[len(steps) - 1:], 30) or points[-1]
        angle = turn(heading, bearing(start, ahead))
        # Para volver por donde se vino se dobla a la izquierda, aunque esa calzada
        # tuerza un poco hacia el otro lado.
        if angle > 150 and side_of(origin, heading, ahead) < 3:
            angle -= 360
        near = along(points[len(steps) - 1:], 8) or points[-1]
        return {"steps": steps, "before": before, "points": points, "known": known + before, "angle": angle,
                "leaving": turn(arrival, bearing(start, near))}

    # De izquierda a derecha: por el ángulo, y dos ramas casi iguales por el lado
    # hacia el que se van separando.
    def compare(a, b):
        if abs(a["angle"] - b["angle"]) >= 35:
            return a["angle"] - b["angle"]
        # Donde se separan, no más allá: después una puede pasar por debajo.
        for distance in (20, 30, 40, 60, 80, 110, 140, 200):
            one, two = along(a["points"], distance), along(b["points"], distance)
            if one and two:
                gap = side_of(origin, heading, one) - side_of(origin, heading, two)
                if abs(gap) >= 2:
                    return gap
        a["same"] = b["same"] = True
        return 0

    arrows = "".join(x for x in ORDER if any(x in lane for lane in lanes))

    def by_count(branches):
        """Lo que dice la cuenta de los carriles cuando la calle se abre en dos. Si se
        los reparten, los de la izquierda van por la primera: deja en cada rama las
        flechas que pueden ser suyas (`share`) y las que lo son (`own`). Devuelve la
        rama por la que siguen todos, si la hay."""
        pair = fork(branches)
        sizes = [streets.size(b["steps"][-1]) for b in pair]
        if not pair or None in sizes or sum(sizes) < len(lanes):
            return None

        def fits(cut, is_exact=False):
            """¿Caben? Un carril con flechas para las dos puede ir o no por cada una."""
            return all((some if is_exact else only) <= size <= some for (some, only), size in zip(map(taken, cut), sizes))

        in_order = cuts_of(arrows) if len(pair) == 2 else []
        cuts = [cut for cut in in_order if fits(cut) and goes_on(pair, [
            [i for i, lane in enumerate(lanes) if set(some) & set(lane)] for some in cut])]
        exact = [cut for cut in cuts if fits(cut, is_exact=True)]
        if len(exact) != 1 and by_lanes(pair, sizes):
            return None
        if len(cuts) > 1:
            cuts = exact or cuts
        if len(cuts) == 1:
            share(pair, cuts[0])
        whole = [b for b, size in zip(pair, sizes) if size >= len(lanes)]
        if len(pair) == 2 and not cuts:
            # Ninguna flecha separa las dos ramas, o a una le tocan más de los que caben. Si
            # por una caben todos, la otra se lleva el de su orilla si está pintado para eso.
            is_over = all(any(only > size for (_, only), size in zip(map(taken, cut), sizes)) for cut in in_order)
            edge = lanes[-1 if whole == [pair[0]] else 0]
            if is_over and (not in_order or not whole or edge != "s") and by_edges(pair, sizes):
                return None
        return whole[0] if len(whole) == 1 and not cuts else None

    def goes_on(branches, parts):
        """Donde una calle sigue recta y le sale otra que dobla, los de seguir recto no son
        para la que dobla, salvo que se llame igual: la cuenta puede cuadrar por
        casualidad. Uno sin flecha sí, si a la recta le queda otro. `parts`: los carriles
        de cada rama."""
        front = min(range(len(parts)), key=lambda i: abs(branches[i]["angle"]))
        straight = branches[front]["angle"]
        if abs(straight) >= 25 or streets.is_ramp(arriving) and all(map(is_ramp, branches)):
            return True
        is_left = any("s" in lanes[i] for i in parts[front])
        for b, part in zip(branches, parts):
            gap = b["angle"] - straight
            if abs(gap) >= 35 and not streets.name(b["steps"][-1]) == streets.name(arriving) is not None:
                others = [said[places[i]] for i in part if not set("crd" if gap > 0 else "blau") & set(lanes[i])]
                if any(painted(lane) or not is_left for lane in others):
                    return False
        return True

    def by_lanes(branches, sizes):
        """Si entre todas las ramas tienen justo los carriles que llegan, los primeros van
        por la primera, y así: una flecha puede llevar a dos (dos carriles de doblar, y
        uno se va por el ramal). Dice si se pudo."""
        ends = list(itertools.accumulate(sizes))
        if ends[-1] != len(lanes):
            return False
        is_said = all(streets.has_lanes(b["steps"][-1], size) for b, size in zip(branches, sizes))
        return give(branches, [set(range(end - size, end)) for end, size in zip(ends, sizes)], is_said)

    def by_edges(pair, sizes):
        """Los que van seguro por cada rama: los de cada orilla, aunque no se sepa dónde
        se corta. El de al lado, si cabe y tiene pintadas dos flechas, también."""
        count = len(lanes)
        cuts = [(i, j) for i in range(1, count + 1) for j in (i - 1, i) if i <= sizes[0] and 1 <= count - j <= sizes[1]]
        if len(arrows) < 2 or not cuts:
            return False
        end, start = min(i for i, _ in cuts), max(j for _, j in cuts)
        if any(i > end for i, _ in cuts) and len(lanes[end]) > 1:
            end += 1
        if any(j < start for _, j in cuts) and len(lanes[start - 1]) > 1:
            start -= 1
        return give(pair, [set(range(end)), set(range(start, count))], True)

    def give(branches, parts, is_said):
        """Le da a cada rama sus carriles. Una flecha para doblar en dos ramas hace falta
        que la diga también una de las dos calles; si todos los carriles dicen lo mismo,
        basta con la cuenta."""
        letters = [{x for i in part for x in lanes[i]} for part in parts]
        if not goes_on(branches, parts):
            return False
        for one, two in itertools.combinations(range(len(parts)), 2):
            alone = [{lanes[i] for i in parts[k] - parts[m]} for k, m in ((one, two), (two, one))]
            twice = {x for x in letters[one] & letters[two] if x != "s" and x in alone[0] | alone[1]}
            is_painted = all(any(x in streets.arrows_of(branches[k]["steps"][-1]) for k in (one, two)) for x in twice)
            if not (is_painted if len(set(lanes)) > 1 else is_said):
                return False
            is_said = is_said or bool(twice)
        if not is_said:
            return False
        for index, (b, part) in enumerate(zip(branches, parts)):
            # La flecha de la otra rama, en el carril que tiene las dos, no es la de esta;
            # salvo que esta calle la tenga pintada, o sea de doblar: es para más allá.
            others = {x for some in letters[:index] + letters[index + 1:] for x in some if abs(ANGLES.get(x, 180)) < 90}
            others -= set(streets.arrows_of(b["steps"][-1]))
            away = others & set("c" if index == 0 else "b" if index == len(parts) - 1 else "")
            # Y la de seguir recto, solo si a todos les queda la de su lado.
            straight = min(range(len(parts)), key=lambda i: abs(branches[i]["angle"]))
            beside = set("crd" if index > straight else "blau" if index < straight else
                         ("c" if index else "") + ("b" if index < len(parts) - 1 else ""))

            def stays(strange):
                left = letters[index] - strange
                return all(set(lanes[i]) & left & (beside if "s" in strange else left) for i in part)

            some = letters[index] - next((x for x in (others, away) if stays(x)), set())
            b["lanes"] = tuple(sorted(part))
            b["share"] = "".join(x for x in ORDER if x in some)
            b["own"] = "".join(x for x in b["share"] if abs(ANGLES.get(x, 180)) < 90)
        return True

    def share(pair, cut):
        for b, chosen in zip(pair, cut):
            b["share"] = chosen
            # Si por ahí se sigue recto, el de doblar es para más allá.
            b["own"] = "".join(x for x in chosen if abs(ANGLES.get(x, 180)) < 90) or chosen.replace("u", "")

    def fork(branches):
        """Las ramas de una calle que se abre, de izquierda a derecha."""
        leaving = [b["leaving"] for b in branches]
        if len(branches) < 2 or doors or max(map(abs, leaving)) >= 60 or max(leaving) - min(leaving) >= 60:
            return []
        if not all(compare(one, two) for one, two in itertools.combinations(branches, 2)):
            return []
        return sorted(branches, key=functools.cmp_to_key(compare))

    def cuts_of(arrows):
        """Las maneras de repartir las flechas entre dos ramas. Mandan los carriles, que
        van en orden: a la derecha de uno que lleve a la segunda no puede haber otro que
        solo lleve a la primera."""
        order = sorted(arrows, key=lambda x: next(i for i, lane in enumerate(lanes) if x in lane))
        cuts = ["".join(sorted(part, key=ORDER.index)) for i in range(1, len(order)) for part in (order[:i], order[i:])]

        def is_right(cut):
            each = [{x in cut[1] for x in lane} for lane in lanes]
            return cut[0] != "u" and not any(
                True in one and other == {False} for one, other in itertools.combinations(each, 2))

        return [cut for cut in zip(cuts[::2], cuts[1::2]) if is_right(cut)]

    def taken(chosen):
        """Cuántos carriles tienen alguna de esas flechas, y cuántos solo esas."""
        return [sum(how(x in chosen for x in lane) for lane in lanes) for how in (any, all)]

    def by_order(same, other):
        """Cuando la cuenta no lo aclara, puede que mande el orden: hay una flecha «un
        poco a la derecha» (o a la izquierda) para la calle que sigue, porque lo otro
        sale por el otro lado, y cada rama tiene sitio para los suyos (al separarse
        puede ganar uno). Dice si es así, y los reparte si solo hay una manera."""
        pair = fork([same, other])
        if not pair or not (arrows[-1] == "c" and pair[1] is same or arrows[0] == "b" and pair[0] is same):
            return False
        sizes = [streets.size(b["steps"][-1]) or len(lanes) for b in pair]
        cuts = [cut for cut in cuts_of(arrows) if all(taken(part)[1] <= size for part, size in zip(cut, sizes))]
        if len(cuts) == 1:
            share(pair, cuts[0])
        return bool(cuts)

    def same_street(branches):
        """De las que salen de un cruce, la que es la misma calle: la más recta, si
        además tiene pintado por dónde seguir recto, se llama igual o solo se le
        apartan ramales. Nada si no se sabe."""
        best = min(branches, key=lambda b: abs(b["angle"]))
        if abs(best["angle"]) >= 25 or not best["steps"]:
            return None
        step, others = best["steps"][-1], near(best, branches, 45)
        if streets.arrows_of(step):
            is_same = "s" in streets.arrows_of(step) and len(streets.lanes_of(step) or "1") >= count - 1
        else:
            named = [b for b in [best, *others] if streets.name(b["steps"][-1]) == streets.name(arriving) is not None]
            is_same = named == [best] or (
                others and all(map(is_ramp, others)) and not is_ramp(best) and not streets.is_ramp(arriving))
        return best if is_same else None

    def near(best, branches, angle):
        return [b for b in branches if b is not best and abs(b["angle"]) < angle]

    def is_ramp(branch):
        return streets.is_ramp(branch["steps"][-1])

    def split(steps, options, before, aside):
        """Las ramas de un cruce. Si la calle sigue, el carril de seguir recto no es
        para lo que sale de ella, aunque haya una flecha por rama."""
        branches = [branch(steps + [o], before) for o in options]
        whole = None if steps else by_count(branches)
        same = same_street(branches)
        if whole is not min(branches, key=lambda b: abs(b["angle"])) or same not in (None, whole):
            whole = None
        same = whole or same
        equal = near(same, branches, abs(same["angle"]) + 10) if same and not whole else []
        for b in branches:
            b["aside"] = aside
            if not same or b is same or "share" in b:
                continue
            if len(branches) == 2 and by_order(same, b):
                b["aside"] = None if "share" in b else "maybe"
            elif b not in equal:
                b["aside"] = "yes"
            elif is_ramp(b) and not is_ramp(same):
                b["aside"] = "yes" if streets.arrows_of(same["steps"][-1]) else "maybe"
        return branches

    def serve_all(angles, is_last=False):
        """Las flechas de cada salida, y por carriles repartidos, las que no llevan a
        ninguna."""
        served, lost = [""] * len(found), {}
        for chosen in dict.fromkeys(b.get("lanes") for b in found):
            members = [i for i, b in enumerate(found) if b.get("lanes") == chosen]
            if chosen and is_last and len(members) == 1:
                # Los suyos van por ahí. Si se sigue recto, el de doblar es para más allá.
                b = found[members[0]]
                served[members[0]] = b["own"] or b["share"].replace("u", "")
                lost[chosen] = "".join(x for x in b["share"] if x not in served[members[0]])
                continue
            some, lost[chosen] = serve_some(
                {x for i in chosen for x in lanes[i]} if chosen else letters, [found[i] for i in members], [angles[i] for i in members])
            for i, arrow in zip(members, some):
                served[i] = arrow
        return served, lost

    def serve_some(letters, found, angles):
        known = [(arrow, i) for i, b in enumerate(found) for arrow in b.get("own", "")]
        served, lost = serve(letters, angles, *(
            [i for i, b in enumerate(found) if b["aside"] == how] for how in ("yes", "maybe")), known,
            [b.get("share") for b in found] if any("share" in b for b in found) else ())
        # El ramal para doblar y la esquina de después: el mismo carril.
        for arrow, exit in known:
            for i, angle in enumerate(angles):
                if not served[i] and abs(ANGLES[arrow]) >= 90 and angle * ANGLES[arrow] >= 40 * abs(ANGLES[arrow]):
                    served[i] = arrow
        # Si acaban en la misma calle; si no, el que solo dobla ya se fue por el ramal.
        only = {x for lane in lanes if "s" not in lane for x in lane}
        for i, b in enumerate(found):
            for ramp, arrows in zip(found, list(served)):
                if (ramp["steps"] and is_ramp(ramp) and abs(ramp["angle"]) < 130
                        and ramp["before"] < b["before"] and not meet(ramp, b)):
                    served[i] = "".join(x for x in served[i] if x not in only.intersection(arrows))
        return served, lost

    def meet(a, b):
        """¿Acaban las dos en la misma calle?"""
        one, two = a["points"], b["points"]
        while one and two and one[0] == two[0]:
            one, two = one[1:], two[1:]
        return bool(one and two) and (len(set(one) & set(two)) > 1 or one[-1] in two or two[-1] in one)

    found = split([], options, 0.0, None)
    found += [{"steps": [], "before": 0.0, "points": points, "known": SHAPE[0], "angle": angle, "aside": "yes"}
              for angle, points in doors]
    # El cruce entero: la otra calzada de la avenida que se cruza, la esquina que
    # viene después del ramal para doblar.
    tried = set()
    for _ in range(4):
        found.sort(key=lambda b: b["angle"])
        missing = serve_all([b["angle"] for b in found])[1]
        # Por donde puede seguir lo que falta.
        ahead = [b for b in found if set(b.get("share", "s")) & set(missing[b.get("lanes")] + "s") and id(b) not in tried]
        straight = min(ahead, key=lambda b: (
            not missing[b.get("lanes")] if "lanes" in b else 0, "s" not in b.get("own", "s"), abs(b["angle"])), default=None)
        if not straight:
            break
        lost = missing[straight.get("lanes")]
        # Si falta alguna, a 30 m ya puede haber doblado: vale cómo sale.
        if min(abs(straight["angle"]), abs(straight.get("leaving", 180)) if lost else 180) > 30:
            break
        steps, walked, more = list(straight["steps"]), straight["before"], None
        while True:
            walked += meters(streets.point(steps[-1], 0), streets.point(steps[-1]))
            node, previous = streets.ends(steps[-1])
            options = streets.out(node, previous)
            reach = 45
            if lost:
                # Los carriles para doblar en la segunda calle pueden empezar antes
                # de la primera, y siguen pintados entre las dos.
                reach = 200 if all(streets.has_arrows(s, lost) for s in steps) else 80
            if walked > reach or not options or any(streets.ways[o[0]][3] for o in options):
                break
            says = any(streets.says_lanes(s) for s in steps if not (is_before and s[0] == way))
            # Solo se puede doblar: ahí está la esquina de los que falta.
            bend = turn(streets.heading([origin, *(streets.point(s) for s in steps)]), streets.leaving(options[0]))
            if len(options) > 1 or abs(bend) >= 60 and any(ANGLES.get(x, 0) * bend > 0 for x in lost):
                if lost or not says:
                    more = options
                break
            steps.append(options[0])
        if not more and "lanes" in straight:
            tried.add(id(straight))
            continue
        if not more:
            break
        found.remove(straight)
        added = split(steps, more, walked, straight["aside"])
        if "share" in straight:
            # Sus flechas siguen siendo suyas; la de seguir recto, de la que siga recto.
            going_on = [b for b in added if abs(b["angle"]) < 40]
            for b in added:
                b["share"] = straight["share"]
                if "lanes" in straight:
                    b["lanes"] = straight["lanes"]
                b["own"] = "".join(x for x in straight["own"] if abs(ANGLES[x]) < 90) if going_on == [b] else ""
        found += added
        if len(found) > 7:
            return None

    found.sort(key=functools.cmp_to_key(compare))
    if any(b.get("same") for b in found) or (is_backwards(said) and not any("share" in b for b in found)):
        return None
    # Los ángulos, en el mismo orden (dos ramas se pueden cruzar un poco).
    angles, highest = [], -181
    for b in found:
        highest = max(highest, b["angle"])
        angles.append(highest)
    served, missing = serve_all(angles, is_last=True)
    # El ramal para doblar y la esquina de después, si acaban en la misma calle.
    for i, b in enumerate(found):
        for ramp, some in zip(found, list(served)):
            if (not served[i] and "lanes" in b and b["lanes"] != ramp["lanes"] and some and is_ramp(ramp)
                    and abs(b["angle"]) >= 40 and ramp["before"] < b["before"] and meet(ramp, b)
                    and all(ANGLES.get(x, 0) * b["angle"] > 0 for x in some)):
                served[i], b["lanes"] = some, ramp["lanes"]
    # Y el carril para doblar más allá todavía sigue por la misma calle.
    for chosen, lost in missing.items():
        ahead = [b for b in found if b.get("lanes") == chosen and b["steps"] and not b["aside"]
                 and abs(b["angle"]) < (60 if chosen else 25)]
        same = min(ahead, key=lambda b: abs(b["angle"]), default=None)
        if same:
            same["later"] = "".join(x for x in lost if x in streets.arrows_of(same["steps"][0]))

    result = []
    for index, b in enumerate(found):
        beside = any(abs(o["angle"] - b["angle"]) < 35 for o in found if o is not b)
        need = SHAPE[-1] if beside else max(80 if abs(b["angle"]) < 30 else 40, b["before"] + 30)
        shape = []
        for distance in SHAPE:
            point = along(b["points"], distance)
            if shape and (not point or distance > b["known"]):
                break
            # Una calle muy corta: como si siguiera recta.
            point = point or beyond(b["points"], distance)
            shape.append((round((point[1] - origin[1]) * 111320 * math.cos(math.radians(origin[0]))),
                          round((point[0] - origin[0]) * 111320)))
            if distance >= need:
                break
        chosen = {places[i] for i in b["lanes"]} if "lanes" in b else None
        result.append((served[index], b["angle"], shape, b.get("later", ""), b["steps"][:1], chosen))
    return result


def is_backwards(lanes):
    """¿Hay uno para doblar a la derecha y, a su derecha, otro que no; o lo mismo a la
    izquierda? Se escribieron al revés. No cuentan los que no son para todos, ni uno sin
    flecha junto a otro por el que también se sigue recto: puede ser de parquear."""
    lanes = [painted(lane) for lane in lanes if not set(lane) & {CARPOOL, BUS, CLOSED}]

    def is_wrong(lane, other, turns, side):
        return set(turns) & set(lane) and not set(side) & set(other) and (other or "s" not in lane)

    return any(is_wrong(one, two, "rd", "crd") or is_wrong(two, one, "al", "ualb")
               for one, two in itertools.combinations(lanes, 2))


def unserved(letters, found):
    """Las flechas que no llevan a ninguna salida."""
    return "".join(x for x in letters if x in ANGLES and not any(x in arrows for arrows, *_ in found))


def clearest(ways):
    """[(flechas, carriles)] de cada salida, de izquierda a derecha. En una bifurcación, un
    carril con dos flechas va a la rama de la derecha con la de la derecha: la de seguir
    recto es de la otra."""
    found = []
    for index, (arrows, lanes) in enumerate(ways):
        for side, others in (("c", ways[:index]), ("b", ways[index + 1:])):
            if side in arrows and any("s" in some for some, _ in others) and all(side in lane for lane in lanes):
                arrows = arrows.replace("s", "")
        found.append(arrows)
    return found


def is_good(lane, exit):
    """¿Lleva ahí ese carril? El que no tiene flecha sigue recto."""
    return any(x in exit for x in painted(lane) or "s")


def records(streets):
    """(latitud, longitud, rumbo, carriles, salidas) de cada calle con carriles."""
    for way in streets.ways:
        for text, side in streets.ways[way][4]:
            reached = junction(streets, way, side, text)
            found = reached and exits(streets, way, side, reached)
            if not found:
                continue
            letters = streets.arrows_of((way, None, side))
            lost = unserved(letters, found)
            before = just_before(streets, way, side, text, lost) if lost else None
            again = before and exits(streets, way, side, before, is_before=True)
            if again and len(unserved(letters, again)) < len(lost):
                reached, found = before, again
            lanes, ways, says = text.split("|"), [], False
            shown = []
            for arrows, _, _, later, _, chosen in found:
                arrows = "".join(sorted({*arrows, *later}, key=ORDER.index))
                shown.append((arrows, [lane for i, lane in enumerate(lanes)
                                       if arrows and is_good(lane, arrows) and (chosen is None or i in chosen)]))
            for arrows, (_, _, shape, _, _, chosen) in zip(clearest(shown), found):
                good = [i for i, lane in enumerate(lanes) if arrows and is_good(lane, arrows)]
                mine = [i for i in good if chosen is None or i in chosen]
                says = says or 0 < len(mine) < len(lanes)
                which = "".join(chr(ord("A") + i) for i in mine) if mine != good else ""
                ways.append((arrows + which if mine else "", shape))
            # Si para todas da igual el carril, no hay nada que decir.
            if not says:
                continue
            trail = reached[0]
            lat, lon = trail[-1]
            shown = ",".join(a + ":".join(f"{x}:{y}" for x, y in shape) for a, shape in ways)
            yield lat, lon, Streets.heading(trail), text, shown


# ------------------------------------------------------------------ Los archivos

def read(path):
    """Las calles que están cerca de alguna que dice sus carriles."""
    import osmium

    def ways():
        return osmium.FileProcessor(path).with_locations().with_filter(osmium.filter.EntityFilter(osmium.osm.WAY))

    def square(lat, lon):
        return math.floor(lat * 250), math.floor(lon * 200)

    near = set()
    for way in ways():
        if any(tag.k.startswith("turn:lanes") for tag in way.tags):
            for n in way.nodes:
                if n.location.valid():
                    y, x = square(n.location.lat, n.location.lon)
                    near.update((y + i, x + j) for i in (-1, 0, 1) for j in (-1, 0, 1))
    streets = Streets()
    for way in ways():
        tags = dict(way.tags)
        if not is_street(tags):
            continue
        nodes = [(n.ref, n.location.lat, n.location.lon) for n in way.nodes if n.location.valid()]
        if any(square(n[1], n[2]) in near for n in nodes):
            streets.add(way.id, tags, nodes)
    ends = set()
    for nodes, points, _, _, lanes, *_ in streets.ways.values():
        for _, side in lanes:
            end = points[::side][-1]
            ends.update(node for node, point in zip(nodes, points) if meters(point, end) <= CROSSING)
    for way in ways():
        if any(n.ref in ends for n in way.nodes) and is_door(dict(way.tags)):
            streets.add_door(dict(way.tags), [
                (n.ref, n.location.lat, n.location.lon) for n in way.nodes if n.location.valid()])
    return streets


def build_state(output, source):
    streets = read(source)
    count = 0
    with open(output, "w") as file:
        for lat, lon, heading, lanes, shown in records(streets):
            file.write(f"{lat:.5f},{lon:.5f},{heading},{lanes},{shown}\n")
            count += 1
    said = sum(len(w[4]) for w in streets.ways.values())
    print(json.dumps({"calles": len(streets.ways), "con_carriles": said, "registros": count}))
    if not count:
        sys.exit("No salió ningún carril.")


def join(folder, sources):
    # En la frontera el mismo sitio sale en los dos estados, y en uno puede
    # faltar un trozo de alguna calle: el que dice más.
    cells = collections.defaultdict(dict)
    total = 0
    for source in sources:
        with open(source) as file:
            for line in file:
                lat, lon, heading, lanes, shown = line.rstrip("\n").split(",", 4)
                lat, lon = float(lat), float(lon)
                name, south, west = cell(lat, lon)
                key = (round((lat - south) * 1e5), round((lon - west) * 1e5), int(heading), lanes)
                if len(shown) > len(cells[name].get(key, "")):
                    cells[name][key] = shown
                total += 1

    os.makedirs(folder, exist_ok=True)
    sizes = {}
    for name, found in cells.items():
        text = "3\n" + "\n".join(",".join(map(str, k + (v,))) for k, v in sorted(found.items())) + "\n"
        packer = zlib.compressobj(9, zlib.DEFLATED, -15)
        data = packer.compress(text.encode("ascii")) + packer.flush()
        with open(os.path.join(folder, name + ".bin"), "wb") as file:
            file.write(data)
        sizes[name] = (len(found), len(data))
    biggest = sorted(sizes.items(), key=lambda item: -item[1][1])[:5]
    print(json.dumps({
        "registros": total, "trozos": len(cells), "bytes": sum(size for _, size in sizes.values()), "mayores": biggest,
    }, ensure_ascii=False))
    if not cells:
        sys.exit("No salió ningún carril.")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "estado":
        build_state(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 4 and sys.argv[1] == "juntar":
        join(sys.argv[2], sys.argv[3:])
    else:
        sys.exit(__doc__)
