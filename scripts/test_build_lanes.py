"""python3 -m unittest scripts/test_build_lanes.py"""
import json
import math
import os
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(__file__))
import build_lanes as b


def town(*ways):
    """Un pueblo inventado: ({etiquetas}, [(x, y) en metros]). Dos calles se unen
    donde comparten un punto."""
    streets, numbers, doors = b.Streets(), {}, []
    for index, (tags, points) in enumerate(ways):
        nodes = []
        for x, y in points:
            number = numbers.setdefault((x, y), len(numbers) + 1)
            nodes.append((number, 38.5 + y / 111320, -97.5 + x / (111320 * math.cos(math.radians(38.5)))))
        if b.is_door(tags):
            doors.append((tags, nodes))
        streets.add(index, {"highway": "primary", **tags}, nodes)
    for tags, nodes in doors:
        streets.add_door(tags, nodes)
    return streets


def exits(streets):
    """{carriles: «flechas:ángulo …»} de todo el pueblo, de izquierda a derecha."""
    found = {}
    for _, _, heading, lanes, shown in b.records(streets):
        parts = []
        for exit in shown.split(","):
            arrows = exit.rstrip("-0123456789:")
            x, y = [int(n) for n in exit[len(arrows):].split(":")][-2:]
            turn = b.turn(heading, math.degrees(math.atan2(x, y)))
            parts.append(f"{arrows or '?'}:{round(turn / 5) * 5}")
        found[lanes] = " ".join(parts)
    return found


def only(streets):
    """{carriles: «flechas y carriles de cada salida»}"""
    return {lanes: " ".join(exit.rstrip("-0123456789:") or "?" for exit in shown.split(","))
            for _, _, _, lanes, shown in b.records(streets)}


ONE_WAY = {"oneway": "yes"}


def lanes(text, **tags):
    return {**ONE_WAY, "turn:lanes": text, **tags}


class Letters(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(b.encode("left|through|through;right"), "l|s|sr")
        self.assertEqual(b.encode("reverse;left|none||slight_right"), "ul|||c")
        self.assertIsNone(b.encode("none|none"))
        self.assertIsNone(b.encode("left"))
        # Un carril que se acaba no se recomienda.
        self.assertEqual(b.encode("merge_to_right|through"), "n|s")

    def test_direction(self):
        way = {"highway": "primary", "turn:lanes": "left|through"}
        self.assertEqual(b.approaches(way), [])
        self.assertEqual(b.approaches({**way, "oneway": "yes"}), [("l|s", 1)])
        self.assertEqual(b.approaches({**way, "oneway": "-1"}), [("l|s", -1)])
        self.assertEqual(b.approaches({"highway": "motorway", "turn:lanes": "through|slight_right"}), [("s|c", 1)])
        both = {"highway": "secondary", "turn:lanes:forward": "left|right", "turn:lanes:backward": "left|through"}
        self.assertEqual(b.approaches(both), [("l|r", 1), ("l|s", -1)])
        self.assertEqual(b.approaches({**both, "highway": "construction"}), [])

    def test_lanes_that_are_not_for_every_car(self):
        way = {"highway": "primary", "oneway": "yes", "turn:lanes": "left|through|through|right"}
        self.assertEqual(b.approaches({**way, "bus:lanes": "yes|yes|yes|designated"}), [("l|s|s|rg", 1)])
        self.assertEqual(b.approaches({**way, "hov:lanes": "designated|||"}), [("lh|s|s|r", 1)])
        self.assertEqual(b.approaches({**way, "access:lanes": "|no||"}), [("l|sn|s|r", 1)])
        # Lo que se dice de más es lo que se ve pintado: el rombo, o la guagua.
        both = {"bus:lanes": "designated|||designated", "hov:lanes": "designated|||", "access:lanes": "no|||no"}
        self.assertEqual(b.approaches({**way, **both}), [("lh|s|s|rg", 1)])
        # Los de bicicleta no se cuentan.
        bikes = {"bicycle:lanes": "|||designated", "vehicle:lanes": "yes|yes|yes|no"}
        self.assertEqual(b.approaches({**way, "turn:lanes": "left|through|right|through", **bikes}), [("l|s|r", 1)])

    def test_the_street_says_another_number_of_lanes(self):
        way = {"highway": "primary", "oneway": "yes", "turn:lanes": "left|through|right"}
        self.assertEqual(b.approaches({**way, "lanes": "3"}), [("l|s|r", 1)])
        self.assertEqual(b.approaches({**way, "lanes": "2"}), [])

    def test_cell(self):
        self.assertEqual(b.cell(37.33, -121.89), ("N37W122", 37, -122))
        self.assertEqual(b.cell(25.76, -80.19), ("N25W082", 25, -82))
        self.assertEqual(b.cell(52.0, 173.2), ("N52E172", 52, 172))


class Arrows(unittest.TestCase):
    def check(self, letters, angles, expected):
        found, _ = b.serve(letters, angles)
        self.assertEqual([x or "?" for x in found], expected.split())

    def test_a_crossing(self):
        self.check("lsr", [-90, 0, 90], "l s r")
        self.check("ls", [-90, 0, 90], "l s ?")
        self.check("scr", [0, 40, 95], "s c r")

    def test_a_fork_goes_by_order(self):
        self.check("sc", [0, 6], "s c")
        self.check("bc", [-3, 3], "b c")
        self.check("bs", [-6, 0], "b s")
        self.check("bs", [0, 7], "b s")
        self.check("sr", [0, 6], "s r")
        self.check("lr", [-34, 1], "l r")
        self.check("lr", [0, 90], "? r")
        self.check("lsr", [-12, 0, 9], "l s r")

    def test_what_is_not_sure_is_not_said(self):
        # Tres flechas y dos ramas: la del medio puede ser de las dos.
        self.check("bsc", [-4, 5], "b c")
        self.check("bsc", [-5, 15], "b c")
        # Más ramas que flechas.
        self.check("bs", [-3, 2, 8], "? ? ?")
        # Dos ramas iguales y una sola flecha.
        self.check("s", [0, 6], "? ?")

    def test_an_arrow_to_a_place_that_is_not_a_street(self):
        self.assertEqual(b.serve("sr", [0]), (["s"], "r"))
        self.check("lr", [90], "r")

    def test_two_streets_to_the_same_side_share_the_arrow(self):
        self.check("sr", [0, 35, 90], "s r r")

    def test_the_street_that_goes_on_bends(self):
        # Seguir derecho es la que dobla menos (Boston, Houston y Tampa).
        self.check("lsr", [-144, 38, 85], "l s r")
        self.check("ls", [-78, -35], "l s")
        self.check("bc", [-52, -22], "b c")
        # Y no va con las esquinas de su lado (Washington y Dallas).
        self.assertEqual(b.serve("sr", [-78, 25, 103])[0], ["", "s", "r"])
        self.assertEqual(b.serve("ls", [-118, -27, 63, 143])[0], ["l", "s", "", ""])
        # Dos esquinas iguales a la derecha (Filadelfia).
        self.assertEqual(b.serve("lsr", [-112, -62, 79, 79])[0], ["l", "s", "r", "r"])


class Junctions(unittest.TestCase):
    def test_a_crossing(self):
        streets = town(
            (lanes("left|through|through;right"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(0, 0), (0, 300)]),
            ({}, [(-300, 0), (0, 0), (300, 0)]),
        )
        self.assertEqual(exits(streets), {"l|s|sr": "l:-90 s:0 r:90"})

    def test_an_avenue_with_two_roads(self):
        # Se dobla a la izquierda en la segunda calzada.
        streets = town(
            (lanes("left|through|right"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(0, 0), (0, 20), (0, 300)]),
            (ONE_WAY, [(-300, 0), (0, 0), (300, 0)]),
            (ONE_WAY, [(300, 20), (0, 20), (-300, 20)]),
        )
        self.assertEqual(exits(streets), {"l|s|r": "l:-70 s:0 r:90"})

    def test_the_street_before_is_another_place(self):
        # El carril de la izquierda es para la primera calle, no para la otra.
        streets = town(
            (lanes("left|through|through"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(0, 0), (0, 80), (0, 300)]),
            (ONE_WAY, [(0, 0), (-300, 0)]),
            (ONE_WAY, [(0, 80), (-300, 80)]),
        )
        self.assertEqual(exits(streets), {"l|s|s": "l:-90 s:0"})

    def test_an_exit_of_a_freeway(self):
        streets = town(
            ({"highway": "motorway", "turn:lanes": "through|through|through;slight_right|slight_right"}, [(0, -500), (0, 0)]),
            ({"highway": "motorway"}, [(0, 0), (0, 600)]),
            ({"highway": "motorway_link", **ONE_WAY}, [(0, 0), (4, 60), (20, 160), (60, 300)]),
        )
        self.assertEqual(exits(streets), {"s|s|sc|c": "s:0 c:10"})

    def test_a_ramp_beside_the_same_street(self):
        # Una flecha por rama no quiere decir que la calle recta sea la de doblar:
        # sigue con los mismos carriles y se dobla en la esquina de después.
        ramp = ({"highway": "primary_link", **ONE_WAY}, [(0, 0), (22, 30), (90, 80)])
        corner = [(ONE_WAY, [(0, 45), (0, 400)]), ({}, [(-300, 45), (0, 45)])]
        same = (lanes("left|||"), [(0, 0), (0, 45)])
        found = exits(town((lanes("left||"), [(0, -300), (0, 0)]), same, ramp, *corner))
        self.assertEqual(found["l||"], "l:-40 s:0 ?:35")
        # Sin saber los carriles de la que sigue, tampoco.
        found = exits(town((lanes("left||"), [(0, -300), (0, 0)]), (ONE_WAY, [(0, 0), (0, 45)]), ramp, *corner))
        self.assertEqual(found["l||"], "l:-40 s:0 ?:35")

    def test_a_ramp_long_before_the_corner(self):
        # La esquina de doblar está lejos: hasta ahí sirven todos y no hay nada que decir.
        found = exits(town(
            (lanes("left|left||||"), [(0, -300), (0, 0)]), (lanes("left|left|||"), [(0, 0), (0, 700)]),
            ({"highway": "trunk_link", **ONE_WAY}, [(0, 0), (8, 40), (60, 120), (300, 300)])))
        self.assertNotIn("l|l||||", found)

    def test_a_ramp_almost_as_straight_as_the_street(self):
        ramp = ({"highway": "trunk_link", **ONE_WAY}, [(0, 0), (-5, 40), (-60, 300)])
        street = [(0, 0), (1, 40), (40, 700)]
        arriving = (lanes("through;right|right", name="Parkway"), [(0, -300), (0, 0)])
        # El orden dice una cosa y los nombres, otra: no se dice nada.
        self.assertEqual(exits(town(arriving, ramp, ({**ONE_WAY, "name": "Parkway"}, street))), {})
        # Con los carriles de la que sigue, está claro.
        found = exits(town((lanes("left||"), [(0, -300), (0, 0)]), (lanes("left||"), street),
                           ({"highway": "trunk_link", **ONE_WAY}, [(0, 0), (9, 40), (120, 300)]),
                           ({}, [(40, 700), (-300, 700)]), (ONE_WAY, [(40, 700), (40, 900)])))
        self.assertNotIn("s:25", found.get("l||", ""))

    def test_the_street_ahead_is_only_to_turn(self):
        # La calle H de Washington: la que se llama igual es de un carril, y dobla.
        found = exits(town(
            (lanes("left|none", name="H"), [(0, -300), (0, 0)]),
            ({**ONE_WAY, "name": "H", "turn:lanes": "left"}, [(0, 0), (0, 50), (0, 300)]),
            ({**ONE_WAY, "name": "Benning"}, [(0, 0), (12, 40), (90, 300)])))
        self.assertEqual(found["l|"], "l:0 s:15")

    def test_a_circle_where_every_street_has_the_same_name(self):
        name = {**ONE_WAY, "name": "Circle"}
        found = exits(town((lanes("|through;slight_right", name="Circle"), [(0, -300), (0, 0)]),
                           (name, [(0, 0), (-30, 33), (-60, 200)]), (name, [(0, 0), (4, 40), (60, 200)])))
        self.assertEqual(found["|sc"], "s:-40 c:10")

    def test_the_lane_to_turn_apart_from_the_street(self):
        # Aquí sí: el carril de doblar va por su lado desde antes de la esquina.
        found = exits(town(
            (lanes("left|||"), [(0, -300), (0, 0)]),
            ({"highway": "primary_link", **lanes("left|left")}, [(0, 0), (-3, 40), (-4, 150), (-60, 200), (-400, 210)]),
            (lanes("||"), [(0, 0), (6, 40), (7, 150), (7, 700)])))
        self.assertEqual(found["l|||"], "l:-55 s:0")

    def test_the_lanes_that_come_and_the_ones_that_leave(self):
        """Lugares de verdad: la cuenta de los carriles dice si la calle se abre en
        dos (cada uno por su lado) o si sigue entera y le sale un ramal."""
        def fork(text, left, right, **tags):
            """Cada rama: (ángulo, carriles, más etiquetas)."""
            ways = [(lanes(text, lanes=str(text.count("|") + 1), **tags), [(0, -300), (0, 0)])]
            for angle, count, more in (left, right):
                a = math.radians(angle)
                ways.append(({**ONE_WAY, "lanes": str(count), **more},
                             [(0, 0)] + [(round(d * math.sin(a), 1), round(d * math.cos(a), 1)) for d in (50, 500)]))
            return exits(town(*ways)).get(b.encode(text))

        ramp = {"highway": "motorway_link"}
        # Austin: dos ramales de un carril, aunque uno se llame igual.
        self.assertEqual(fork("none|slight_right", (-12, 1, ramp), (2, 1, {**ramp, "name": "US 290"}),
                              name="US 290", highway="motorway_link"), "s:-10 c:0")
        # San Juan: la que se llama igual se queda con uno de los tres.
        self.assertEqual(fork("|through;slight_right|slight_right", (-13, 2, {"name": "PR-26"}), (4, 1, {"name": "PR-1"}),
                              name="PR-1"), "s:-15 c:5")
        # Denver: el del medio vale para las dos.
        self.assertEqual(fork("none|through;slight_right|slight_right", (-5, 2, ramp), (2, 2, {"name": "46th"}),
                              name="46th"), "s:-5 c:0")
        # Sacramento: el carril sin flecha es el del ramal.
        self.assertEqual(fork("left|left|", (1, 2, {"name": "Airport"}), (27, 1, {"highway": "secondary_link"}),
                              name="Airport"), "l:0 s:25")
        # Wilmington: el de doblar es el de la calle que tuerce después.
        self.assertEqual(fork("left||slight_right", (-8, 1, {"name": "Rogers"}), (5, 2, {"name": "Market"}),
                              name="Market"), "l:-10 sc:5")
        # Washington: tres por la izquierda y dos por la derecha, y uno vale para las dos.
        self.assertEqual(fork("left;through|through|through;right|right", (-24, 3, {"name": "Suitland"}),
                              (0, 2, {"name": "Capitol"}), name="Capitol"), "s:-25 r:0")
        # Pensilvania: una calle de dos sentidos, con un carril en cada uno.
        self.assertEqual(fork("left;through|right", (-21, 2, {"oneway": "no", "ref": "PA 926"}), (-2, 1, ramp),
                              name="Street Road"), "s:-20 r:0")
        # Salt Lake City: siguen los cuatro y sale un ramal, del que no se dice nada.
        self.assertEqual(fork("left|||", (-2, 4, {"name": "400 South"}), (11, 1, ramp), name="400 South"), "s:0 ?:10")
        # Delaware: la autopista se queda con uno y el ramal se abre en dos.
        self.assertEqual(fork("none|right", (0, 1, {"name": "DE 1"}), (10, 2, ramp), name="DE 1"), "s:0 r:10")
        # Laguna Niguel: el ramal de la derecha se ensancha al separarse.
        self.assertEqual(fork("none|slight_right", (-4, 1, ramp), (1, 2, ramp)), "s:-5 c:0")
        # Y si no cabe por orden (dos carriles para un ramal de uno), sigue la calle.
        self.assertEqual(fork("none|none|slight_right", (-12, 1, ramp), (2, 3, {"name": "I 5"}), name="I 5"), "?:-10 s:0")

    def test_the_street_opens_again_after_the_ramp(self):
        # Fairfield: el de la derecha se va por el ramal; los otros dos siguen hasta el
        # cruce, y ahí uno dobla y el otro puede seguir.
        found = exits(town(
            (lanes("left|left;through|right", lanes="3"), [(0, -300), (0, 0)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (20, 40), (200, 80)]),
            (lanes("left|left;through", lanes="2"), [(0, 0), (-8, 40)]),
            ({}, [(-300, 40), (-8, 40)]), (ONE_WAY, [(-8, 40), (40, 90), (40, 400)])))
        self.assertEqual(found["l|ls|r"], "l:-50 s:10 r:65")

    def test_a_fork_after_a_bend(self):
        # San Diego: el ramal llega en curva, y las dos ramas quedan a la derecha de
        # como se venía; la primera es la de la izquierda.
        found = exits(town(
            (lanes("left|right", lanes="2"), [(-300, 0), (-30, 0), (-10, 6), (0, 20)]),
            (lanes("left", lanes="1"), [(0, 20), (2, 32), (0, 200)]),
            (lanes("right", lanes="1"), [(0, 20), (8, 30), (40, 34), (300, 34)])))
        self.assertEqual(found["l|r"].split()[0][0] + found["l|r"].split()[1][0], "lr")

    def test_the_ramp_goes_to_another_place_than_the_corner(self):
        # Garden State Parkway con la NJ 72: el de la derecha se va por el ramal; a la
        # vuelta de después, que lleva a otra carretera, van los que siguen.
        found = exits(town(
            (lanes("left|left|through|right", lanes="4"), [(0, -300), (0, 0)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (18, 36), (30, 90), (30, 500)]),
            (lanes("left|left|through", lanes="3"), [(0, 0), (0, 40)]),
            (ONE_WAY, [(0, 40), (0, 500)]), (ONE_WAY, [(0, 40), (40, 20), (500, 20)]),
            (ONE_WAY, [(0, 40), (-40, 40), (-500, 40)])))
        self.assertEqual(found["l|l|s|r"], "l:-45 s:0 r:5 ?:60")
        # Pero si el ramal acaba en la misma calle, es el carril para doblar.
        found = exits(town(
            (lanes("left|through|right", lanes="3"), [(0, -300), (0, 0)]),
            ({"highway": "primary_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (12, 20), (40, 40)]),
            (lanes("left|through", lanes="2"), [(0, 0), (0, 40)]),
            ({}, [(0, 40), (0, 500)]), ({}, [(-500, 40), (0, 40), (40, 40), (500, 40)])))
        self.assertEqual(found["l|s|r"], "l:-45 s:0 r:40 r:45")

    def test_the_lanes_go_in_order_and_not_the_arrows(self):
        # Hattiesburg: el último, «un poco a la derecha», es el del ramal; el de
        # «derecha» que va a su lado sigue hasta el cruce.
        found = exits(town(
            (lanes("left|left|through;right|right|slight_right", lanes="5"), [(0, -300), (0, 0)]),
            (lanes("left|left|through|right", lanes="4"), [(0, 0), (-5, 40)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (12, 40), (60, 120), (60, 500)]),
            ({}, [(-300, 40), (-5, 40), (300, 40)]), (ONE_WAY, [(-5, 40), (-8, 100), (-8, 500)])))
        self.assertEqual(found["l|l|sr|r|c"], "l:-50 s:0 c:10 r:40")

    def test_the_lanes_say_one_thing_and_the_arrows_another(self):
        # Elizabeth: por la derecha se sale para dar la vuelta. No es seguir recto.
        found = exits(town(
            (lanes("left;through|reverse", lanes="2"), [(0, -300), (0, 0)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "1", "turn": "left;through"}, [(0, 0), (-4, 15), (6, 40), (6, 400)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (4, 10), (24, 20), (300, 20)])))
        self.assertEqual(found["ls|u"].split()[1][0], "?")
        # Louisville: el de la derecha no dice nada, y el otro dice «un poco a la
        # derecha». A la rama de la izquierda solo llega el primero.
        streets = town(
            (lanes("through;slight_right|", lanes="2"), [(0, -300), (0, 0)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (-10, 40), (-40, 140), (-40, 500)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "2"}, [(0, 0), (0, 500)]))
        self.assertEqual(only(streets), {"sc|": "sA sc"})

    def test_the_same_arrow_goes_to_two_streets(self):
        # Colorado Springs: dos carriles de doblar a la derecha. Uno sigue hasta el
        # cruce y el otro se va por el ramal: la flecha no lo dice, la cuenta sí.
        ramp = {"highway": "motorway_link", **ONE_WAY}
        streets = town(
            (lanes("left|left|right|right", lanes="4", highway="motorway_link"), [(0, -300), (0, 0)]),
            (lanes("left|left|right", lanes="3", highway="motorway_link"), [(0, 0), (-3, 40), (-3, 500)]),
            ({**ramp, "lanes": "1"}, [(0, 0), (15, 36), (60, 90), (500, 90)]))
        self.assertEqual(only(streets), {"l|l|r|r": "lrABC rD"})
        # Columbus: los dos dicen lo mismo, y cada uno va a una calle.
        streets = town(
            (lanes("slight_right|slight_right", lanes="2", highway="motorway_link"), [(0, -300), (0, 0)]),
            ({**ramp, "lanes": "1"}, [(0, 0), (-2, 40), (-60, 200)]), ({**ramp, "lanes": "1"}, [(0, 0), (8, 40), (90, 200)]))
        self.assertEqual(only(streets), {"c|c": "cA cB"})
        # Cincinnati: tres calles, y cada carril a la suya.
        streets = town(
            (lanes("left|||through|through;right", lanes="5"), [(0, -300), (0, 0)]),
            ({"highway": "residential", **ONE_WAY, "lanes": "1"}, [(0, 0), (-22, 30), (-60, 60)]),
            ({**ramp, "lanes": "1"}, [(0, 0), (-10, 38), (-60, 160)]),
            (lanes("|through|through;right", lanes="3"), [(0, 0), (4, 40), (4, 400)]))
        self.assertEqual(only(streets), {"l|||s|sr": "l sB srCDE"})

    def test_the_same_arrow_and_the_corner_after_the_ramp(self):
        # Golden: el tercero llega hasta el cruce, y desde ahí puede doblar; el último
        # ya se fue por el ramal.
        streets = town(
            (lanes("left|left|left;through;right|right", lanes="4", highway="motorway_link"), [(0, -300), (0, 0)]),
            (lanes("left|left|left;through;right", lanes="3", highway="motorway_link"), [(0, 0), (0, 40)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (12, 38), (60, 120), (60, 500)]),
            ({}, [(-400, 40), (0, 40), (400, 40)]), (ONE_WAY, [(0, 40), (0, 500)]))
        self.assertEqual(only(streets)["l|l|lsr|r"], "l s rD rC")
        # Mill Creek: lo mismo si la que sigue no tiene pintadas las suyas.
        streets = town(
            (lanes("left|left;through;right|right", lanes="3", highway="motorway_link"), [(0, -300), (0, 0)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "2"}, [(0, 0), (0, 40)]),
            (lanes("right", lanes="1", highway="motorway_link"), [(0, 0), (12, 38), (60, 120), (60, 500)]),
            ({}, [(-400, 40), (0, 40), (400, 40)]), (ONE_WAY, [(0, 40), (0, 500)]))
        self.assertEqual(only(streets)["l|lsr|r"], "l s rC rB")

    def test_a_lane_without_arrow_beside_the_one_that_opens(self):
        # Las Vegas: el del medio vale para las dos; el último, que no dice nada, no
        # sigue recto: va a la derecha del que se aparta.
        streets = town(
            (lanes("|through;slight_right|", lanes="3", highway="motorway_link"), [(0, -300), (0, 0)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "2"}, [(0, 0), (0, 500)]),
            ({"highway": "motorway_link", **ONE_WAY, "lanes": "4"}, [(0, 0), (16, 37), (90, 200)]))
        self.assertEqual(only(streets), {"|sc|": "sAB scBC"})

    def test_the_count_alone_is_not_enough(self):
        # Dos carriles para doblar y un ramal que dice tener uno: si la otra calle no
        # tiene pintado que por ella también se dobla, puede estar mal contado.
        streets = town(
            (lanes("through|through|right|right", lanes="4"), [(0, -300), (0, 0)]),
            ({**ONE_WAY, "lanes": "3"}, [(0, 0), (0, 500)]),
            ({"highway": "primary_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (15, 36), (60, 90), (500, 90)]))
        self.assertEqual(only(streets), {"s|s|r|r": "s r"})

    def test_the_ramp_to_turn_and_the_corner_after_it(self):
        # El carril de doblar se va por el ramal; los demás siguen hasta la esquina.
        found = exits(town(
            (lanes("left|||right", lanes="4"), [(0, -300), (0, 0)]),
            ({"highway": "primary_link", **ONE_WAY}, [(0, 0), (9, 18), (40, 30)]),
            ({**ONE_WAY, "lanes": "3"}, [(0, 0), (0, 30)]), ({**ONE_WAY, "lanes": "3"}, [(0, 30), (0, 400)]),
            ({}, [(-300, 30), (0, 30), (40, 30), (300, 30)])))
        self.assertEqual(found["l|||r"], "l:-60 s:0 r:50 r:60")

    def test_two_branches_that_cross_later(self):
        # La de la izquierda pasa después por debajo de la otra.
        streets = town(
            (lanes("slight_left|through"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(0, 0), (-8, 40), (-6, 80), (60, 200)]),
            (ONE_WAY, [(0, 0), (4, 40), (4, 80), (-60, 200)]),
        )
        found = next(iter(b.records(streets)))[4].split(",")
        self.assertTrue(found[0].startswith("b-8:"), found)
        self.assertTrue(found[1].startswith("s4:"), found)

    def test_the_count_is_for_a_fork_and_not_for_a_crossing(self):
        # Charlotte y Chicago: la calle sigue con un carril, y la de doblar tiene dos. El
        # de la izquierda es para un parqueo que no está en el mapa.
        def crossing(ahead, right, text="left|through|right"):
            return exits(town(
                (lanes(text, lanes=str(text.count("|") + 1), name="West"), [(0, -300), (0, 0)]),
                ({**ONE_WAY, "lanes": "1", **ahead}, [(0, 0), (0, 300)]),
                ({**ONE_WAY, "lanes": "2", **right}, [(0, 0), (30, 22), (200, 120)])))
        self.assertEqual(crossing({"name": "West"}, {"name": "Yorkmont"}), {"l|s|r": "s:0 r:55"})
        self.assertEqual(crossing({}, {}), {"l|s|r": "s:0 r:55"})
        # La avenida es la que dobla.
        self.assertEqual(crossing({"name": "Side"}, {"name": "West"}), {"l|s|r": "l:0 s:55"})
        # El último, sin flecha, se va por el ramal; los otros siguen.
        self.assertEqual(only(town(
            (lanes("left|||", lanes="4", name="West"), [(0, -300), (0, 0)]),
            (lanes("left||", lanes="3", name="West"), [(0, 0), (0, 300)]),
            ({"highway": "primary_link", **ONE_WAY, "lanes": "1"}, [(0, 0), (30, 22), (200, 120)]),
            ({}, [(0, 300), (-300, 300)]), ({}, [(0, 300), (0, 600)])))["l|||"], "lsABC sD")
        # Un ramal a la derecha no es seguir recto.
        self.assertEqual(crossing({"name": "West"}, {"lanes": "1"}, "left|none"), {"l|": "s:0 ?:55"})
        # Houston: el de la izquierda es solo para dar la vuelta por debajo de la autopista.
        self.assertEqual(only(town(
            (lanes("reverse||", lanes="3", name="Loop"), [(0, -300), (0, 0)]),
            ({**ONE_WAY, "lanes": "2", "name": "Loop"}, [(0, 0), (2, 300)]),
            (lanes("reverse", lanes="1", highway="secondary_link"), [(0, 0), (-18, 26), (-60, 20), (-60, -200)]))),
            {"u||": "u s"})

    def test_past_the_first_road_there_is_only_a_corner(self):
        # Virginia: en la segunda calzada solo se puede doblar a la izquierda.
        found = exits(town(
            (lanes("left|left;through|right"), [(0, -300), (0, 0)]), ({}, [(0, 0), (0, 18)]),
            (ONE_WAY, [(-300, 0), (0, 0), (300, 0)]), (ONE_WAY, [(300, 18), (0, 18), (-300, 18)])))
        self.assertEqual(found, {"l|ls|r": "l:-75 r:90"})
        # Pittsburgh: ahí se dobla, pero lo pintado es seguir recto.
        found = exits(town(
            (lanes("through|slight_right;right"), [(0, -300), (0, 0)]), (ONE_WAY, [(0, 0), (0, 12), (-3, 18), (-90, 24)]),
            ({"highway": "motorway_link", **ONE_WAY}, [(0, 0), (30, 26), (200, 200)]), (ONE_WAY, [(0, 0), (300, 0)])))
        self.assertEqual([x.split(":")[0] for x in found["s|cr"].split()], ["s", "c", "r"])

    def test_the_arrow_that_lights_up_is_the_one_of_its_branch(self):
        # Los Ángeles: el tercero tiene dos flechas y se va por la derecha; más allá se sigue recto.
        streets = town(
            (lanes("||through;slight_right|slight_right|slight_right", lanes="5", highway="motorway"), [(0, -300), (0, 0)]),
            ({"highway": "motorway", **ONE_WAY, "lanes": "2"}, [(0, 0), (-3, 40), (-20, 500)]),
            (lanes("through|through|slight_right", lanes="3", highway="motorway_link"), [(0, 0), (10, 38), (120, 400)]))
        self.assertEqual(only(streets), {"||sc|c|c": "sAB c"})
        # Fort Lauderdale: la calle sigue recta, y la que sale a la derecha se lleva el último.
        streets = town(
            (lanes("left|left;through|none|none", lanes="4", name="Oakland"), [(0, -300), (0, 0)]),
            ({**ONE_WAY, "name": "Oakland", "lanes": "3"}, [(0, 0), (0, 500)]),
            ({**ONE_WAY, "name": "Federal", "lanes": "3"}, [(0, 0), (22, 14), (300, 200)]))
        self.assertNotIn("l", only(streets)["l|ls||"].split()[0].rstrip("ABCD"))

    def test_the_lanes_are_written_backwards(self):
        def crossing(text, **tags):
            return exits(town(
                (lanes(text, **tags), [(0, -300), (0, 0)]), (ONE_WAY, [(0, 0), (0, 300)]),
                ({}, [(-300, 0), (0, 0), (300, 0)])))
        for text in ("right|left", "right|through", "through|through|left", "right|through;left", "right|none"):
            self.assertEqual(crossing(text), {}, text)
        # Un carril sin flecha a la orilla puede ser de parquear: se sigue por todos.
        self.assertEqual(crossing("through|through;right|none"), {"s|sr|": "?:-90 s:0 r:90"})
        # El de la guagua sí puede seguir a la derecha de los que doblan.
        self.assertEqual(crossing("through|right|through", **{"bus:lanes": "||designated"}), {"s|r|sg": "?:-90 s:0 r:90"})

    def test_the_only_way_is_to_turn(self):
        # A la izquierda se entra a un parqueo, que no está en el mapa.
        streets = town(
            (lanes("left|right|right"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(0, 0), (300, 0)]),
        )
        self.assertEqual(exits(streets), {"l|r|r": "r:90"})

    def test_a_ramp_to_turn_and_the_corner(self):
        streets = town(
            (lanes("through|through|right"), [(0, -300), (0, 0)]),
            ({}, [(0, 0), (0, 40), (0, 300)]),
            (ONE_WAY, [(0, 0), (10, 25), (40, 40)]),
            ({}, [(-300, 40), (0, 40), (40, 40), (300, 40)]),
        )
        self.assertEqual([exit.split(":")[0] for exit in exits(streets)["s|s|r"].split()], ["?", "s", "r", "r"])

    def test_nothing_in_a_circle(self):
        streets = town(
            (lanes("left;through|through;right"), [(0, -300), (0, 0)]),
            ({"junction": "roundabout"}, [(0, 0), (20, 20), (0, 40), (-20, 20), (0, 0)]),
            ({}, [(0, 40), (0, 300)]),
        )
        self.assertEqual(exits(streets), {})

    def test_the_last_lanes_before_the_crossing_count(self):
        streets = town(
            (lanes("|through|right"), [(0, -300), (0, -40)]),
            (lanes("left|through|through|right"), [(0, -40), (0, 0)]),
            ({}, [(0, 0), (0, 300)]),
            ({}, [(-300, 0), (0, 0), (300, 0)]),
        )
        self.assertEqual(exits(streets), {"l|s|s|r": "l:-90 s:0 r:90"})

    def test_the_lanes_ended_before_the_crossing(self):
        # El carril de la izquierda era para un parqueo, que no está en el mapa.
        def street(after):
            return town(
                (lanes("left|through|through", lanes="3"), [(0, -300), (0, -90)]),
                ({**ONE_WAY, **after}, [(0, -90), (0, 0)]),
                ({}, [(0, 0), (0, 300)]),
                ({}, [(-300, 0), (0, 0), (300, 0)]),
            )
        self.assertEqual(exits(street({"lanes": "2"})), {})
        self.assertEqual(exits(street({})), {})
        self.assertEqual(exits(street({"lanes": "3"})), {"l|s|s": "l:-90 s:0 ?:90"})

    def test_the_lane_of_a_parking_lot(self):
        door = {"highway": "service"}
        avenue = [
            (lanes("left|through|through"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(0, 0), (0, 300)]),
        ]
        self.assertEqual(exits(town(*avenue, (door, [(0, 0), (-60, 0)]))), {"l|s|s": "l:-90 s:0"})
        # Ese carril es para el parqueo y no para la calle de después.
        after = (ONE_WAY, [(0, 60), (-300, 60)])
        self.assertEqual(exits(town(
            avenue[0], (ONE_WAY, [(0, 0), (0, 60), (0, 300)]), after, (door, [(0, 0), (-60, 0)]))),
            {"l|s|s": "l:-90 s:0"})
        # Solo se sale por ahí, o queda del otro lado, o ese carril es de una calle.
        self.assertEqual(exits(town(*avenue, ({**door, **ONE_WAY}, [(-60, 0), (0, 0)]))), {})
        self.assertEqual(exits(town(*avenue, (door, [(0, 0), (60, 0)]))), {})
        self.assertEqual(exits(town(*avenue, (door, [(0, 0), (-60, 10)]), (ONE_WAY, [(0, 0), (-300, 0)]))),
                         {"l|s|s": "l:-90 s:0"})

    def test_a_street_that_leaves_just_before_the_end(self):
        # La salida de una autopista llega a una avenida, y su tramo no se corta en
        # la primera calzada: la calle de la derecha queda 20 m antes.
        def ramp(*more):
            return exits(town(
                (lanes("left|left;through|right"), [(0, -300), (0, -20), (0, 0)]),
                (ONE_WAY, [(0, 0), (0, 300)]),
                (ONE_WAY, [(300, 0), (0, 0), (-300, 0)]),
                *more))["l|ls|r"]
        self.assertEqual(ramp(), "l:-90 s:0")
        self.assertEqual(ramp((ONE_WAY, [(-300, -20), (0, -20), (300, -20)])), "l:-70 s:0 r:90")
        # Lo mismo con la entrada de un parqueo.
        self.assertEqual(ramp(({"highway": "service"}, [(0, -20), (60, -20)])), "l:-70 s:0 r:90")
        # Si no es hacia ese lado, o al final ya hay una, no.
        self.assertEqual(ramp((ONE_WAY, [(0, -20), (-300, -20)])), "l:-90 s:0")
        self.assertEqual(ramp((ONE_WAY, [(0, -20), (300, -20)]), (ONE_WAY, [(0, 0), (300, 10)])), "l:-90 s:0 r:90")

    def test_two_branches_are_drawn_until_far_away(self):
        # Una salida va pegada a la autopista 200 m: Apple la separa ahí.
        streets = town(
            (lanes("through|through|slight_right"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(0, 0), (0, 600)]),
            (ONE_WAY, [(0, 0), (10, 200), (110, 600)]),
        )
        ahead, ramp = list(b.records(streets))[0][4].split(",")
        self.assertEqual(ahead, "s0:40:0:80:0:140:0:200:0:300:0:450")
        self.assertEqual(ramp.split(":")[-4:], ["34", "297", "71", "442"])

    def test_going_back_is_always_to_the_left(self):
        # Se cruza una calzada de la avenida y en la otra se da la vuelta, por una
        # calle que tuerce un poco hacia aquí.
        streets = town(
            (lanes("left|left;through|right"), [(0, -300), (0, 0)]),
            (ONE_WAY, [(-300, 0), (0, 0), (300, 0)]),
            (ONE_WAY, [(0, 0), (-4, 26)]),
            (ONE_WAY, [(300, 26), (-4, 26), (-300, 26)]),
            (ONE_WAY, [(-4, 26), (3, -250)]),
        )
        self.assertEqual(exits(streets), {"l|ls|r": "l:-175 l:-65 r:90"})

    def test_the_lanes_to_turn_begin_before_the_bridge(self):
        # En Texas: se cruza la calle de servicio, se pasa por debajo de la
        # autopista y se dobla en la otra.
        def bridge(between):
            return exits(town(
                (lanes("left|left|through|through"), [(0, -300), (0, 0)]),
                (ONE_WAY, [(-300, 0), (0, 0), (300, 0)]),
                (between, [(0, 0), (0, 120)]),
                (ONE_WAY, [(0, 120), (0, 400)]),
                (ONE_WAY, [(300, 120), (0, 120), (-300, 120)]),
            ))["l|l|s|s"]
        self.assertEqual(bridge(lanes("left|left|through")), "l:-35 s:0 ?:90")
        # Si no se sabe que sean los mismos carriles, no se dice.
        self.assertEqual(bridge(ONE_WAY), "s:0 ?:90")

    def test_the_crossing_itself_is_another_piece(self):
        streets = town(
            (lanes("left|through|through", lanes="3"), [(0, -300), (0, -15)]),
            ({**ONE_WAY, "lanes": "2"}, [(0, -15), (0, 0)]),
            ({}, [(0, 0), (0, 300)]),
            ({}, [(-300, 0), (0, 0), (300, 0)]),
        )
        self.assertEqual(exits(streets), {"l|s|s": "l:-90 s:0 ?:90"})

    def test_when_every_lane_goes_there_is_nothing_to_say(self):
        streets = town(
            (lanes("through|through"), [(0, -300), (0, 0)]),
            ({}, [(0, 0), (0, 300)]),
            (ONE_WAY, [(-300, 0), (0, 0)]),
        )
        self.assertEqual(exits(streets), {})


class Files(unittest.TestCase):
    def test_two_states_say_the_same_place_once(self):
        with tempfile.TemporaryDirectory() as folder:
            one, two = os.path.join(folder, "a.txt"), os.path.join(folder, "b.txt")
            with open(one, "w") as file:
                file.write("38.52000,-97.50000,0,l|s,l-40:0,s0:40\n")
            with open(two, "w") as file:
                file.write("38.52000,-97.50000,0,l|s,l-40:0,s0:40:0:80\n39.10000,-97.40000,90,s|r,s40:0:80:0,r0:-40\n")
            output = os.path.join(folder, "trozos")
            b.join(output, [one, two])
            self.assertEqual(sorted(os.listdir(output)), ["N38W098.bin", "N39W098.bin"])
            with open(os.path.join(output, "N38W098.bin"), "rb") as file:
                text = zlib.decompress(file.read(), -15).decode()
            self.assertEqual(text, "3\n52000,50000,0,l|s,l-40:0,s0:40:0:80\n")


if __name__ == "__main__":
    unittest.main()
