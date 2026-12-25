"""python3 -m unittest scripts/test_build_lanes.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import build_lanes as b


class Lanes(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(b.encode("left|through|through;right"), "l|s|sr")
        self.assertEqual(b.encode("reverse;left|none||slight_right"), "ul|||c")
        self.assertIsNone(b.encode("none|none"))
        self.assertIsNone(b.encode("left"))
        self.assertEqual(b.encode("merge_to_right|through"), "|s")

    def test_direction(self):
        way = {"highway": "primary", "turn:lanes": "left|through"}
        self.assertEqual(b.approaches(way), [])
        self.assertEqual(b.approaches({**way, "oneway": "yes"}), [("left|through", 1)])
        self.assertEqual(b.approaches({**way, "oneway": "-1"}), [("left|through", -1)])
        self.assertEqual(b.approaches({"highway": "motorway", "turn:lanes": "through|slight_right"}),
                         [("through|slight_right", 1)])
        self.assertEqual(
            b.approaches({"highway": "secondary", "turn:lanes:forward": "left|right", "turn:lanes:backward": "left|through"}),
            [("left|right", 1), ("left|through", -1)])
        self.assertEqual(b.approaches({"highway": "construction", "turn:lanes:forward": "left|right"}), [])

    def test_arrival(self):
        # Llega hacia el este; la curva de antes no cuenta.
        points = [(37.0, -122.001), (37.001, -122.001), (37.001, -122.0)]
        end, heading = b.arrival(points)
        self.assertEqual(end, (37.001, -122.0))
        self.assertEqual(heading, 90)
        self.assertEqual(b.arrival(points[::-1])[1], 180)

    def test_cell(self):
        self.assertEqual(b.cell(37.33, -121.89), ("N37W122", 37, -122))
        self.assertEqual(b.cell(25.76, -80.19), ("N25W082", 25, -82))
        self.assertEqual(b.cell(52.0, 173.2), ("N52E172", 52, 172))


if __name__ == "__main__":
    unittest.main()
