"""Tests of gazewake/gpx.py (synthetic GPX files only).
Run:  python -I -B -X utf8 tests/test_gpx.py"""
import math
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402
from gazewake import gpx  # noqa: E402

NS = 1_000_000_000


def doc(points_xml: str, ns: str = "http://www.topografix.com/GPX/1/1", head: str = '<?xml version="1.0" encoding="UTF-8"?>') -> bytes:
    return f'{head}\n<gpx version="1.1" xmlns="{ns}"><trk><trkseg>{points_xml}</trkseg></trk></gpx>'.encode("utf-8")


class Reading(unittest.TestCase):
    def test_gpx_1_1_with_apple_extensions(self):
        truth = synthetic.gpx_points(seconds=120)
        got = gpx.parse_gpx(synthetic.build_gpx(seconds=120))
        self.assertEqual(len(got), len(truth))
        for g, t in zip(got, truth):
            self.assertEqual((g.t_ns, g.lat, g.lon, g.ele, g.speed, g.course, g.hacc), (t["t_ns"], t["lat"], t["lon"], t["ele"], t["speed"], t["course"], t["hacc"]))
        self.assertIsInstance(got[0].t_ns, int)

    def test_gpx_1_0_has_speed_and_course_in_the_point_itself(self):
        truth = synthetic.gpx_points(seconds=30)
        got = gpx.parse_gpx(synthetic.build_gpx(seconds=30, version="1.0"))
        self.assertEqual([(g.t_ns, g.lat, g.lon, g.speed, g.course) for g in got], [(t["t_ns"], t["lat"], t["lon"], t["speed"], t["course"]) for t in truth])
        self.assertTrue(all(math.isnan(g.hacc) for g in got))

    def test_missing_extensions_are_nan(self):
        got = gpx.parse_gpx(synthetic.build_gpx(seconds=10, extensions=False))
        self.assertEqual(len(got), 11)
        self.assertTrue(all(math.isnan(g.speed) and math.isnan(g.course) and math.isnan(g.hacc) for g in got))
        self.assertTrue(all(not math.isnan(g.ele) for g in got))

    def test_fractional_seconds_and_offsets_are_exact(self):
        truth = synthetic.gpx_points(seconds=5)
        for digits in (1, 3, 6, 9):
            got = gpx.parse_gpx(synthetic.build_gpx(seconds=5, frac_digits=digits))
            self.assertEqual([g.t_ns for g in got], [t["t_ns"] for t in truth], digits)
        for off in (120, -330, 60):
            got = gpx.parse_gpx(synthetic.build_gpx(seconds=5, tz_offset_min=off))
            self.assertEqual([g.t_ns for g in got], [t["t_ns"] for t in truth], off)
        p = gpx.parse_gpx(doc('<trkpt lat="1.5" lon="2.5"><time>2026-08-06T09:10:11.123456789Z</time></trkpt>'))[0]
        self.assertEqual(p.t_ns % NS, 123_456_789)

    def test_time_without_a_zone_is_taken_as_utc(self):
        a = gpx.parse_gpx(doc('<trkpt lat="1" lon="2"><time>2026-08-06T09:10:11</time></trkpt>'))[0]
        b = gpx.parse_gpx(doc('<trkpt lat="1" lon="2"><time>2026-08-06T09:10:11Z</time></trkpt>'))[0]
        self.assertEqual(a.t_ns, b.t_ns)

    def test_other_gpx_things_are_ignored(self):
        xml = ('<wpt lat="3" lon="4"><time>2026-08-06T09:10:11Z</time></wpt><rte><rtept lat="5" lon="6"><time>2026-08-06T09:10:12Z</time></rtept></rte>'
               '<trkpt lat="1" lon="2"><time>2026-08-06T09:10:13Z</time></trkpt>')
        got = gpx.parse_gpx(doc(xml))
        self.assertEqual([(g.lat, g.lon) for g in got], [(1.0, 2.0)])

    def test_several_segments_keep_file_order(self):
        xml = ('<trkpt lat="1" lon="2"><time>2026-08-06T09:10:15Z</time></trkpt></trkseg></trk><trk><trkseg>'
               '<trkpt lat="3" lon="4"><time>2026-08-06T09:10:11Z</time></trkpt>')
        got = gpx.parse_gpx(doc(xml))
        self.assertEqual([g.lat for g in got], [1.0, 3.0])                       # file order; sorting is the caller's business

    def test_extension_elements_are_found_by_local_name_whatever_the_prefix(self):
        xml = ('<trkpt lat="1" lon="2"><time>2026-08-06T09:10:11Z</time><extensions xmlns:x="http://example.invalid/x"><x:speed>2.5</x:speed>'
               '<x:course>90</x:course><x:hAcc>4</x:hAcc><x:note><x:time>not a point time</x:time></x:note></extensions></trkpt>')
        p = gpx.parse_gpx(doc(xml))[0]
        self.assertEqual((p.speed, p.course, p.hacc), (2.5, 90.0, 4.0))
        self.assertEqual(p.t_ns, gpx.timeutil.iso_to_ns("2026-08-06T09:10:11Z"))        # a nested <time> must not replace the point's own time

    def test_utf8_bom_and_other_ascii_compatible_encodings(self):
        body = '<trkpt lat="1" lon="2"><time>2026-08-06T09:10:11Z</time><ele>3</ele></trkpt>'
        self.assertEqual(len(gpx.parse_gpx(b"\xef\xbb\xbf" + doc(body))), 1)
        self.assertEqual(len(gpx.parse_gpx(doc(body, head='<?xml version="1.0" encoding="ISO-8859-1"?>'))), 1)

    def test_bytearray_and_memoryview_are_fine_a_string_is_not(self):
        data = synthetic.build_gpx(seconds=3)
        self.assertEqual(len(gpx.parse_gpx(bytearray(data))), 4)
        self.assertEqual(len(gpx.parse_gpx(memoryview(data))), 4)
        with self.assertRaises(TypeError):
            gpx.parse_gpx(data.decode("utf-8"))

    def test_speed_of_ten_thousand_points(self):
        data = synthetic.build_gpx(seconds=10_800)
        t = time.perf_counter()
        n = len(gpx.parse_gpx(data))
        self.assertEqual(n, 10_801)
        self.assertLess(time.perf_counter() - t, 3.0)


class Skipping(unittest.TestCase):
    def test_points_without_time_or_position_are_skipped_and_counted(self):
        points, warnings = gpx.parse_gpx_with_warnings(synthetic.build_gpx(seconds=10, bad_points=3))
        self.assertEqual(len(points), 11)
        self.assertEqual(warnings, ["6 GPS points had no usable time or position and were skipped."])

    def test_each_kind_of_bad_point(self):
        bad = ['<trkpt lat="1" lon="2"></trkpt>', '<trkpt lat="1" lon="2"><time>yesterday</time></trkpt>', '<trkpt lon="2"><time>2026-08-06T09:10:11Z</time></trkpt>',
               '<trkpt lat="91" lon="2"><time>2026-08-06T09:10:11Z</time></trkpt>', '<trkpt lat="1" lon="181"><time>2026-08-06T09:10:11Z</time></trkpt>',
               '<trkpt lat="nan" lon="2"><time>2026-08-06T09:10:11Z</time></trkpt>', '<trkpt lat="1" lon="inf"><time>2026-08-06T09:10:11Z</time></trkpt>',
               '<trkpt lat="abc" lon="2"><time>2026-08-06T09:10:11Z</time></trkpt>', '<trkpt lat="1" lon="2"><time>2026-13-40T09:10:11Z</time></trkpt>']
        good = '<trkpt lat="1" lon="2"><time>2026-08-06T09:10:11Z</time></trkpt>'
        points, warnings = gpx.parse_gpx_with_warnings(doc("".join(bad) + good))
        self.assertEqual(len(points), 1)
        self.assertEqual(warnings, [f"{len(bad)} GPS points had no usable time or position and were skipped."])

    def test_one_bad_point_is_singular(self):
        _, warnings = gpx.parse_gpx_with_warnings(doc('<trkpt lat="1" lon="2"/>'))
        self.assertEqual(warnings, ["1 GPS point had no usable time or position and was skipped."])

    def test_non_finite_numbers_in_extensions_become_nan(self):
        xml = '<trkpt lat="1" lon="2"><time>2026-08-06T09:10:11Z</time><ele>inf</ele><extensions><speed>nan</speed><course>x</course></extensions></trkpt>'
        p = gpx.parse_gpx(doc(xml))[0]
        self.assertTrue(math.isnan(p.ele) and math.isnan(p.speed) and math.isnan(p.course))

    def test_warnings_never_contain_values(self):
        _, warnings = gpx.parse_gpx_with_warnings(synthetic.build_gpx(seconds=10, bad_points=2))
        text = " ".join(warnings)
        self.assertNotIn("47.", text)
        self.assertNotIn("8.76", text)
        self.assertNotIn("2026", text)

    def test_a_file_without_points_says_so(self):
        points, warnings = gpx.parse_gpx_with_warnings(doc(""))
        self.assertEqual((points, warnings), ([], ["The GPS file contains no track points."]))


class NotGpx(unittest.TestCase):
    def assertRefused(self, data, *needles):
        with self.assertRaises(gpx.GpxError) as cm:
            gpx.parse_gpx(data)
        text = str(cm.exception)
        self.assertNotIn("Traceback", text)
        for n in needles:
            self.assertIn(n, text)
        return text

    def test_empty_text_and_other_xml(self):
        self.assertRefused(b"", "empty")
        self.assertRefused(b"just some text", "not a valid GPX")
        self.assertRefused(b'<?xml version="1.0"?><kml><Document/></kml>', "not a GPX track")
        self.assertRefused(b"<gpx><trk>", "not a valid GPX", "line")
        self.assertRefused(doc('<trkpt lat="1" lon="2">&nothing;</trkpt>'), "not a valid GPX")

    def test_too_large(self):
        with mock.patch.object(gpx, "MAX_BYTES", 100):
            self.assertRefused(b"<gpx>" + b" " * 200 + b"</gpx>", "very large")


BILLION_LAUGHS = b"""<?xml version="1.0"?>
<!DOCTYPE gpx [
 <!ENTITY a "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa">
 <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">
 <!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">
 <!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">
 <!ENTITY e "&d;&d;&d;&d;&d;&d;&d;&d;&d;&d;">
 <!ENTITY f "&e;&e;&e;&e;&e;&e;&e;&e;&e;&e;">
 <!ENTITY g "&f;&f;&f;&f;&f;&f;&f;&f;&f;&f;">
 <!ENTITY h "&g;&g;&g;&g;&g;&g;&g;&g;&g;&g;">
]>
<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg><trkpt lat="1" lon="2"><ele>&h;</ele><time>2026-08-06T09:10:11Z</time></trkpt></trkseg></trk></gpx>"""


class Untrusted(unittest.TestCase):
    def refused(self, data):
        with mock.patch.object(gpx.expat, "ParserCreate", side_effect=AssertionError("the parser must not be reached")):
            with self.assertRaises(gpx.GpxError) as cm:
                gpx.parse_gpx(data)
        self.assertIn("DOCTYPE or ENTITY", str(cm.exception))

    def test_billion_laughs_is_refused_before_parsing(self):
        started = time.perf_counter()
        self.refused(BILLION_LAUGHS)
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_doctype_in_any_spelling_and_position(self):
        self.refused(b'<?xml version="1.0"?><!DOCTYPE gpx><gpx/>')
        self.refused(b'<!doctype gpx><gpx/>')
        self.refused(b'<?xml version="1.0"?>\n<!DOCTYPE gpx SYSTEM "http://example.invalid/x.dtd"><gpx/>')
        self.refused(b'<gpx><!ENTITY x "y"></gpx>')
        self.refused(b"\xef\xbb\xbf" + BILLION_LAUGHS)

    def test_a_big_hostile_file_is_refused_quickly(self):
        started = time.perf_counter()
        self.refused(BILLION_LAUGHS + b" " * 5_000_000)
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_utf16_and_utf32_hide_the_words_so_they_are_refused_too(self):
        text = BILLION_LAUGHS.decode("utf-8").replace('<?xml version="1.0"?>', '<?xml version="1.0" encoding="UTF-16"?>')
        for enc in ("utf-16", "utf-16-le", "utf-16-be", "utf-32"):
            with self.assertRaises(gpx.GpxError, msg=enc) as cm:
                gpx.parse_gpx(text.encode(enc))
            self.assertIn("UTF-16", str(cm.exception))

    def test_an_exotic_declared_encoding_cannot_hide_the_words(self):
        head = b'<?xml version="1.0" encoding="cp037"?>'
        data = head + "<!DOCTYPE gpx [<!ENTITY a 'x'>]><gpx/>".encode("cp037")
        with self.assertRaises(gpx.GpxError) as cm:
            gpx.parse_gpx(data)
        self.assertIn("encoding", str(cm.exception))

    def test_the_parser_itself_refuses_a_dtd_should_the_first_check_miss_it(self):
        started = time.perf_counter()
        with mock.patch.object(gpx, "_refuse_unsafe"):
            with self.assertRaises(gpx.GpxError) as cm:
                gpx.parse_gpx(BILLION_LAUGHS)
        self.assertIn("DOCTYPE or ENTITY", str(cm.exception))
        self.assertLess(time.perf_counter() - started, 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
