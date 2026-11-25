"""The map maths of the street map (gazewake_qt/tile_math.py): tile numbers, corners, zoom level, the tiles that cover a box. Standard library only; runs on every Python.

    python -I -B -X utf8 tests/test_tile_math.py
"""
from __future__ import annotations

import ast
import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gazewake_qt import tile_math as tm  # noqa: E402


class TileMathTests(unittest.TestCase):
    def test_the_world_is_one_tile_at_zoom_zero_and_the_corner_is_where_openstreetmap_puts_it(self):
        lat, lon = tm.tile_nw(0, 0, 0)
        self.assertAlmostEqual(lat, 85.0511287798, places=6)
        self.assertAlmostEqual(lon, -180.0, places=9)
        self.assertEqual(tm.tile_at(0.0, 0.0, 0), (0.5, 0.5))
        self.assertEqual(tm.tile_at(0.0, 0.0, 3), (4.0, 4.0))

    def test_a_place_and_its_tile_corner_are_each_others_inverse_at_every_zoom(self):
        rng = random.Random(5)
        for _ in range(500):
            lat, lon, z = rng.uniform(-84, 84), rng.uniform(-179.9, 179.9), rng.randint(0, 19)
            x, y = tm.tile_at(lat, lon, z)
            lat2, lon2 = tm.tile_nw(x, y, z)
            self.assertAlmostEqual(lat, lat2, places=7)
            self.assertAlmostEqual(lon, lon2, places=7)

    def test_one_zoom_deeper_doubles_the_tile_numbers(self):
        for lat, lon in ((35.68, 139.69), (-33.9, 151.2), (64.1, -21.9)):
            for z in range(0, 18):
                x0, y0 = tm.tile_at(lat, lon, z)
                x1, y1 = tm.tile_at(lat, lon, z + 1)
                self.assertAlmostEqual(x1, 2 * x0, places=6)
                self.assertAlmostEqual(y1, 2 * y0, places=6)

    def test_the_poles_are_clipped_to_the_map_and_never_raise(self):
        x, y = tm.tile_at(90.0, 10.0, 5)
        self.assertGreaterEqual(y, 0.0)
        x, y = tm.tile_at(-90.0, 10.0, 5)
        self.assertLessEqual(y, 32.0)

    def test_the_zoom_for_a_view_follows_the_metres_per_pixel(self):
        # 156543 m per pixel at zoom 0 on the equator, half of it for every zoom, and the cosine of the latitude on top
        self.assertEqual(tm.zoom_for(1.0 / 156543.03392804097, 0.0), 0)
        self.assertEqual(tm.zoom_for(1.0, 0.0), 17)
        self.assertEqual(tm.zoom_for(1.0, 48.2), 17)                        # 16.7 rounds to 17
        self.assertEqual(tm.zoom_for(0.1, 48.2), 13)
        self.assertEqual(tm.zoom_for(1e-9, 48.2), tm.MIN_ZOOM)
        self.assertEqual(tm.zoom_for(1e9, 48.2), tm.MAX_ZOOM)
        for bad in (0.0, -1.0, math.nan, math.inf):
            self.assertEqual(tm.zoom_for(bad, 48.2), tm.MIN_ZOOM)
        self.assertEqual(tm.zoom_for(1.0, 89.9), tm.zoom_for(1.0, 85.0))    # the cosine never reaches zero

    def test_the_tiles_of_a_box_cover_it_nearest_the_middle_first(self):
        lat, lon, z = -33.8688, 151.2093, 16
        tx, ty = tm.tile_at(lat, lon, z)
        keys = tm.visible_tiles(lat - 0.0005, lat + 0.0005, lon - 0.0008, lon + 0.0008, z)
        self.assertTrue(keys)
        self.assertEqual(keys[0][0], z)
        self.assertIn((z, int(tx), int(ty)), keys[:4])
        for key in keys:                                                     # every tile touches the box
            self.assertLessEqual(abs(key[1] - tx), 2)
            self.assertLessEqual(abs(key[2] - ty), 2)
        self.assertEqual(len(keys), len(set(keys)))

    def test_a_box_that_would_need_too_many_tiles_gives_none(self):
        self.assertEqual(tm.visible_tiles(40.0, 50.0, 0.0, 30.0, 14), [])
        self.assertEqual(tm.visible_tiles(40.0, 50.0, 0.0, 30.0, 14, limit=10 ** 9) != [], True)

    def test_the_columns_wrap_round_the_date_line_and_the_rows_stop_at_the_poles(self):
        keys = tm.visible_tiles(10.0, 10.1, 179.95, 180.05, 12)
        cols = {k[1] for k in keys}
        self.assertIn(4095, cols)
        self.assertIn(0, cols)
        for k in tm.visible_tiles(84.9, 90.0, 0.0, 0.1, 6):
            self.assertGreaterEqual(k[2], 0)

    def test_the_url_names_the_zoom_the_column_and_the_row_and_asks_for_no_more(self):
        self.assertEqual(tm.tile_url(16, 35748, 22716), "https://tile.openstreetmap.org/16/35748/22716.png")
        self.assertTrue(tm.USER_AGENT.startswith("GazeWake"))
        self.assertIn("OpenStreetMap contributors", tm.ATTRIBUTION)

    def test_the_module_needs_no_qt_and_no_network_library(self):
        tree = ast.parse((ROOT / "gazewake_qt" / "tile_math.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        self.assertLessEqual(names, {"__future__", "math"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
