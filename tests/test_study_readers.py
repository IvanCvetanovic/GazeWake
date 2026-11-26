"""Tests of gazewake_qt/study_readers.py: every reading rule of the study import, with made-up data written into a temporary folder while the test runs.
The expected values are written down or worked out here by hand (calendar.timegm, plain trigonometry), never by calling the code under test.

    python -I -B -X utf8 tests/test_study_readers.py
"""
from __future__ import annotations

import ast
import calendar
import json
import math
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for entry in (str(ROOT), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import synthetic  # noqa: E402

from gazewake_qt import study_readers as readers  # noqa: E402
from gazewake_qt.study_model import AirData, EyeInfo, GpsData, ReaderError, WeatherData, WristData  # noqa: E402

NS = 1_000_000_000
EARTH_M = 6371000.0                                       # the radius the rules name
ZONE = "Europe/Vienna"


def utc(year, month, day, hour=0, minute=0, second=0) -> int:
    """Seconds since 1970 of a UTC date and time, from the standard library alone."""
    return calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0))


BASE = utc(2031, 6, 3, 8, 0)                              # a made-up summer morning
MINUTE_0 = "2031-06-03T08:00:"                            # the same, as the start of a GPX time


def arc_m(degrees: float) -> float:
    """The length of a piece of a great circle."""
    return EARTH_M * degrees * math.pi / 180


def turn(a: float, b: float) -> float:
    """The smallest angle between two directions in degrees (350 and 10 are 20 apart)."""
    return abs((a - b + 180) % 360 - 180)


class Folder(unittest.TestCase):
    """A temporary folder per test, and the check of a refusal: a plain sentence that names the file and never a folder."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def write(self, name: str, content, folder: Path | None = None) -> Path:
        path = (folder or self.dir) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    def refused(self, call, name: str, *words: str) -> str:
        with self.assertRaises(ReaderError) as caught:
            call()
        text = str(caught.exception)
        self.assertIn(name, text)
        self.assertNotIn(str(self.dir), text)
        self.assertNotIn(self.dir.name, text)
        self.assertNotIn("\\", text)
        self.assertTrue(text.endswith("."), text)
        for word in words:
            self.assertIn(word, text)
        return text


# ------------------------------------------------------------------------------------------------------------------ eye tracker
class EyeInfoTests(Folder):
    START = BASE * NS + 123_456_789

    def zip(self, members: dict, name: str = "export.zip") -> Path:
        path = self.dir / name
        with zipfile.ZipFile(path, "w") as zf:
            for member, content in members.items():
                zf.writestr(member, content)
        return path

    def info(self, **changes) -> str:
        values = {"recording_id": "made-up-recording", "start_time": self.START, "duration": 90 * NS + 7, **changes}
        return json.dumps({k: v for k, v in values.items() if v is not ...})

    def test_the_values_of_info_json_to_the_nanosecond(self):
        path = self.zip({"info.json": self.info()})
        self.assertEqual(readers.read_eye_info(path), EyeInfo("made-up-recording", BASE * NS + 123_456_789, 90_000_000_007))
        self.assertEqual(readers.read_eye_info(str(path)).start_ns, self.START)

    def test_an_export_of_the_synthetic_builder(self):
        made = synthetic.build_export_zip(self.dir / "full.zip", seconds=2)
        found = readers.read_eye_info(made["path"])
        self.assertEqual((found.recording_id, found.start_ns, found.duration_ns), (made["recording_id"], made["start_ns"], made["duration_ns"]))

    def test_the_member_is_found_by_its_name_and_the_mac_junk_is_ignored(self):
        path = self.zip({"__MACOSX/walk/._info.json": b"\x00junk", "walk/._info.json": b"\x00junk", "__MACOSX/info.json": "{}",
                         "walk/inner/info.json": self.info()})
        self.assertEqual(readers.read_eye_info(path).recording_id, "made-up-recording")

    def test_only_info_json_is_read_and_never_the_video(self):
        path = self.zip({"walk/scene.mp4": b"v" * 5000, "walk/gaze.csv": "a,b\n", "walk/info.json": self.info()})
        opened = []
        original = zipfile.ZipFile.open

        def spy(zf, member, *args, **kwargs):
            opened.append(getattr(member, "filename", member))
            return original(zf, member, *args, **kwargs)
        with mock.patch.object(zipfile.ZipFile, "open", spy):
            readers.read_eye_info(path)
        self.assertEqual(opened, ["walk/info.json"])

    def test_a_missing_recording_id_is_an_empty_text(self):
        for value in (..., None, "", "   "):
            with self.subTest(value=value):
                self.assertEqual(readers.read_eye_info(self.zip({"info.json": self.info(recording_id=value)})).recording_id, "")

    def test_a_start_or_length_that_cannot_be_used_is_refused_when_nothing_else_tells_it(self):
        # changed on purpose (study folder stage A): a start with a decimal point and a length of 2.5 are read as the viewer reads them (see below), and a
        # length that cannot be used is only refused when the export has no frame times that give it
        for changes in ({"start_time": ...}, {"start_time": None}, {"start_time": "123"}, {"start_time": True}, {"start_time": 0}, {"start_time": -5},
                        {"start_time": -1.5}, {"start_time": float("nan")}, {"start_time": float("inf")}, {"start_time": 10 ** 30},
                        {"start_time": 4_102_444_800 * NS}, {"start_time": 4.2e18}, {"duration": ...}, {"duration": None}, {"duration": -1},
                        {"duration": 0}, {"duration": "9"}, {"duration": True}, {"duration": float("nan")}, {"duration": float("inf")},
                        {"duration": 25 * 3600 * NS}, {"duration": 24 * 3600 * NS + 1}):
            with self.subTest(changes=changes):
                path = self.zip({"info.json": self.info(**changes)})
                self.refused(lambda: readers.read_eye_info(path), "export.zip", "info.json")

    def test_numbers_with_a_decimal_point_are_cut_to_whole_numbers_as_the_viewer_does(self):
        found = readers.read_eye_info(self.zip({"info.json": self.info(start_time=1.5e18, duration=2.5)}))
        self.assertEqual((found.start_ns, found.duration_ns), (1_500_000_000_000_000_000, 2))
        self.assertIs(type(found.start_ns), int)
        self.assertIs(type(found.duration_ns), int)
        day = 24 * 3600 * NS
        self.assertEqual(readers.read_eye_info(self.zip({"info.json": self.info(duration=day)})).duration_ns, day)

    def frames(self, *times, header="section id,recording id,timestamp [ns]") -> str:
        return header + "\n" + "".join(f"s,r,{t}\n" for t in times)

    def test_without_a_usable_length_the_last_video_frame_gives_it(self):
        table = self.frames(self.START, self.START + 40_000_001, self.START + 12 * NS + 3)
        for duration in (..., None, -1, 0, "9", True, float("nan"), 25 * 3600 * NS):
            with self.subTest(duration=duration):
                path = self.zip({"walk/info.json": self.info(duration=duration), "walk/World_Timestamps.CSV": table})
                found = readers.read_eye_info(path)
                self.assertEqual((found.start_ns, found.duration_ns), (self.START, 12 * NS + 3))
        # a length of info.json that can be used wins over the frames
        self.assertEqual(readers.read_eye_info(self.zip({"info.json": self.info(), "world_timestamps.csv": table})).duration_ns, 90 * NS + 7)

    def test_the_frame_table_may_have_a_mark_at_its_start_rows_without_a_time_and_mac_junk_beside_it(self):
        table = "\ufeff" + self.frames(self.START + NS, self.START + 2 * NS, "", "not a time") + "\n"
        path = self.zip({"walk/info.json": self.info(duration=...), "walk/world_timestamps.csv": table,
                         "__MACOSX/walk/._world_timestamps.csv": "junk", "walk/._world_timestamps.csv": "junk"})
        self.assertEqual(readers.read_eye_info(path).duration_ns, 2 * NS)

    def test_a_length_from_the_frames_from_nothing_to_one_day(self):
        for length in (0, 24 * 3600 * NS):
            path = self.zip({"info.json": self.info(duration=...), "world_timestamps.csv": self.frames(self.START + length)})
            self.assertEqual(readers.read_eye_info(path).duration_ns, length)

    def test_frame_times_that_cannot_give_a_length_leave_the_same_sentence(self):
        expected = self.refused(lambda: readers.read_eye_info(self.zip({"info.json": self.info(duration=...)})), "export.zip", "info.json",
                                "no usable length")
        late = self.START + 24 * 3600 * NS + 1
        cases = {"before the start": {"world_timestamps.csv": self.frames(self.START - 1)},
                 "more than a day": {"world_timestamps.csv": self.frames(late)},
                 "only a heading": {"world_timestamps.csv": self.frames()},
                 "empty": {"world_timestamps.csv": ""},
                 "no time column": {"world_timestamps.csv": self.frames(self.START + NS, header="a,b,time")},
                 "not text": {"world_timestamps.csv": b"\xff\xfe\x00junk"},
                 "two tables": {"a/world_timestamps.csv": self.frames(self.START + NS), "b/world_timestamps.csv": self.frames(self.START + NS)}}
        for case, members in cases.items():
            with self.subTest(case=case):
                path = self.zip({"info.json": self.info(duration=...), **members})
                self.assertEqual(self.refused(lambda: readers.read_eye_info(path), "export.zip"), expected)

    def test_a_damaged_or_far_too_large_frame_table_gives_no_length(self):
        table = self.frames(*(self.START + i * NS for i in range(1, 50)))
        path = self.zip({"info.json": self.info(duration=...), "world_timestamps.csv": table})
        self.assertEqual(readers.read_eye_info(path).duration_ns, 49 * NS)
        with mock.patch.object(readers, "MAX_FRAMES_BYTES", 100):
            self.refused(lambda: readers.read_eye_info(path), "export.zip", "no usable length")
        data = bytearray(path.read_bytes())
        data[data.index(b"section id") + 3] ^= 0x01                      # the stored bytes no longer match their check sum
        path.write_bytes(bytes(data))
        self.refused(lambda: readers.read_eye_info(path), "export.zip", "no usable length")

    def test_the_viewers_own_export_without_a_length_is_accepted(self):
        made = synthetic.build_export_zip(self.dir / "full.zip", seconds=3, fps=5.0, info_overrides={"duration": None})
        self.assertEqual(readers.read_eye_info(made["path"]).duration_ns, made["frame_ns"][-1] - made["start_ns"])

    def test_broken_exports_give_plain_sentences(self):
        cases = {"not_a_zip.zip": (b"this is not a zip", "zip"), "empty.zip": (b"", "zip")}
        for name, (content, word) in cases.items():
            path = self.write(name, content)
            self.refused(lambda: readers.read_eye_info(path), name, word)
        self.refused(lambda: readers.read_eye_info(self.zip({"gaze.csv": "x"}, "no_info.zip")), "no_info.zip", "info.json")
        two = self.zip({"a/info.json": self.info(), "b/info.json": self.info()}, "two.zip")
        self.refused(lambda: readers.read_eye_info(two), "two.zip", "more than one")
        for i, content in enumerate(("{not json", "[1, 2]", "\xff\xfe", " " * (readers.MAX_INFO_BYTES + 5))):
            path = self.zip({"info.json": content}, f"bad{i}.zip")
            self.refused(lambda: readers.read_eye_info(path), f"bad{i}.zip", "info.json")
        self.refused(lambda: readers.read_eye_info(self.dir / "absent.zip"), "absent.zip")
        (self.dir / "folder.zip").mkdir()
        self.refused(lambda: readers.read_eye_info(self.dir / "folder.zip"), "folder.zip")

    def test_a_damaged_member_is_refused(self):
        path = self.zip({"info.json": self.info()}, "damaged.zip")
        data = bytearray(path.read_bytes())
        at = data.index(b"made-up-recording")
        data[at] ^= 0x55                                    # the stored bytes no longer match their check sum
        path.write_bytes(bytes(data))
        self.refused(lambda: readers.read_eye_info(path), "damaged.zip")


# ------------------------------------------------------------------------------------------------------------------ phone GPS
def point(time, lat=10.0, lon=20.0, ele=None, speed=None, course=None, hacc=None, vacc=None) -> str:
    attributes = "".join(f' {k}="{v}"' for k, v in (("lat", lat), ("lon", lon)) if v is not None)
    inner = "" if ele is None else f"<ele>{ele}</ele>"
    inner += "" if time is None else f"<time>{time}</time>"
    extensions = "".join(f"<{k}>{v}</{k}>" for k, v in (("speed", speed), ("course", course), ("hAcc", hacc), ("vAcc", vacc)) if v is not None)
    return f"<trkpt{attributes}>{inner}<extensions>{extensions}</extensions></trkpt>"


def gpx(points, namespace="http://www.topografix.com/GPX/1/1", root="gpx", before="") -> str:
    xmlns = f' xmlns="{namespace}"' if namespace else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?>{before}<{root} version="1.1"{xmlns}><metadata><time>2000-01-01T00:00:00Z</time></metadata>'
            f'<trk><trkseg>{"".join(points)}</trkseg></trk></{root}>')


class GpsTests(Folder):
    def read(self, points, offset_s=0, **kwargs) -> GpsData:
        return readers.read_gps(self.write("track.gpx", gpx(points, **kwargs)), offset_s)

    def test_points_of_one_second_are_averaged_and_the_time_is_floored(self):
        data = self.read([point(MINUTE_0 + "00.100Z", 10.0, 20.0, ele=100, speed=1.0, course=350, hacc=3, vacc=None),
                          point(MINUTE_0 + "00.999Z", 10.0002, 20.0004, ele=103, speed=2.0, course=20, hacc=None, vacc=None),     # synthetic-ok
                          point(MINUTE_0 + "01.500Z", 10.5, 20.5, course=123.456)])
        self.assertEqual([s["t_s"] for s in data.seconds], [BASE, BASE + 1])
        first, second = data.seconds
        self.assertEqual(set(first), {"t_s", "lat", "lon", "ele_m", "speed_ms", "course_deg", "hacc_m", "vacc_m", "n_raw"})
        self.assertAlmostEqual(first["lat"], 10.0001, places=9)     # synthetic-ok
        self.assertAlmostEqual(first["lon"], 20.0002, places=9)     # synthetic-ok
        self.assertEqual((first["ele_m"], first["speed_ms"], first["hacc_m"], first["vacc_m"], first["n_raw"]), (101.5, 1.5, 3.0, None, 2))
        self.assertAlmostEqual(first["course_deg"], 5.0, places=9)          # halfway between 350 and 20 across north, not 185
        self.assertEqual((second["course_deg"], second["n_raw"], second["ele_m"], second["speed_ms"]), (123.456, 1, None, None))
        self.assertEqual((data.first_s, data.last_s), (BASE, BASE + 1))

    def test_the_circular_mean_wraps_at_north_and_never_gives_360(self):
        points = []
        for k in range(1, 90):                                              # pairs left and right of north, one second each
            time = f"2031-06-03T08:{k // 60:02d}:{k % 60:02d}"
            points += [point(time + ".1Z", course=360 - k), point(time + ".2Z", course=k)]
        data = self.read(points)
        self.assertEqual(len(data.seconds), 89)
        for second in data.seconds:
            self.assertTrue(0.0 <= second["course_deg"] < 360.0, second["course_deg"])
            self.assertLess(turn(second["course_deg"], 0.0), 1e-9)
        for value in data.minutes.values():
            self.assertTrue(0.0 <= value["course_mean_deg"] < 360.0)
        with mock.patch.object(readers.math, "atan2", return_value=-1e-18):      # the case in which "% 360" itself returns 360.0
            self.assertEqual(self.read([point(MINUTE_0 + "00.1Z", course=1), point(MINUTE_0 + "00.2Z", course=2)]).seconds[0]["course_deg"], 0.0)

    def test_a_single_course_stays_as_written_and_no_course_is_none(self):
        data = self.read([point(MINUTE_0 + "00Z", course=359.999), point(MINUTE_0 + "01Z")])         # synthetic-ok
        self.assertEqual([s["course_deg"] for s in data.seconds], [359.999, None])                    # synthetic-ok

    def test_the_minute_columns_by_hand(self):
        minute = [
            point(MINUTE_0 + "00Z", 10.0, 20.0, ele=100, course=350, hacc=5, vacc=4),
            point(MINUTE_0 + "30Z", 10.001, 20.0, ele=104, speed=0.5, course=10, hacc=9, vacc=2),    # 111 m in 30 s = 3.7 m/s: counts
            point(MINUTE_0 + "31Z", 10.0012, 20.0, speed=0.6),                                        # synthetic-ok (22 m in 1 s: does not count)
            point(MINUTE_0 + "40Z", 10.0014, 20.0, speed=1.9),                                        # synthetic-ok (22 m in 9 s: counts)
            point("2031-06-03T08:01:10Z", 10.0023, 20.0),                                             # synthetic-ok (100 m in 30 s, into the next minute)
            point("2031-06-03T08:02:00Z", None, None, speed=1.0),                                     # a minute without any position
            point("2031-06-03T08:03:00Z", 10.003, 20.0, speed=1.0)]                                   # the second before has no position: no step
        data = self.read(minute)
        self.assertEqual(sorted(data.minutes), [BASE, BASE + 60, BASE + 180])
        first = data.minutes[BASE]
        self.assertEqual(set(first), {"lat_median", "lon_median", "speed_mean_ms", "dist_m", "n_fix", "moving_frac", "hacc_max_m", "ele_mean_m",
                                      "vacc_max_m", "course_mean_deg"})
        self.assertAlmostEqual(first["lat_median"], (10.001 + 10.0012) / 2, places=10)                # synthetic-ok (the two middle values of four)
        self.assertEqual(first["lon_median"], 20.0)
        self.assertAlmostEqual(first["speed_mean_ms"], (0.5 + 0.6 + 1.9) / 3, places=12)
        self.assertAlmostEqual(first["dist_m"], arc_m(0.001) + arc_m(0.0002), places=6)               # synthetic-ok
        self.assertEqual((first["n_fix"], first["hacc_max_m"], first["ele_mean_m"], first["vacc_max_m"]), (4, 9.0, 102.0, 4.0))
        self.assertAlmostEqual(first["moving_frac"], 2 / 3, places=12)                                # 0.5 m/s is not moving, no speed is left out
        self.assertLess(turn(first["course_mean_deg"], 0.0), 1e-9)
        second = data.minutes[BASE + 60]
        self.assertAlmostEqual(second["dist_m"], arc_m(0.0009), places=6)                             # synthetic-ok
        self.assertEqual((second["n_fix"], second["speed_mean_ms"], second["moving_frac"], second["hacc_max_m"], second["ele_mean_m"],
                          second["vacc_max_m"], second["course_mean_deg"]), (1, None, None, None, None, None, None))
        last = data.minutes[BASE + 180]
        self.assertEqual((last["dist_m"], last["moving_frac"], last["lat_median"]), (None, 1.0, 10.003))
        self.assertEqual((data.first_s, data.last_s), (BASE, BASE + 180))
        self.assertEqual(len(data.seconds), 7)

    def test_zero_zero_is_no_position_in_the_minutes(self):
        data = self.read([point(MINUTE_0 + "00Z", 10.0, 20.0), point(MINUTE_0 + "01Z", 10.00001, 20.0), point(MINUTE_0 + "02Z", 0, 0),   # synthetic-ok
                          point(MINUTE_0 + "03Z", 0, 0), point(MINUTE_0 + "04Z", 10.00002, 20.0),                                        # synthetic-ok
                          point("2031-06-03T08:01:00Z", 0, 0), point("2031-06-03T08:01:01Z", 0, 0),
                          point("2031-06-03T08:02:00Z", 0.0, 20.0)])                                  # on the equator, but not "no position"
        self.assertEqual(sorted(data.minutes), [BASE, BASE + 120])                                    # a minute of 0, 0 alone has no position at all
        first = data.minutes[BASE]
        self.assertEqual((first["n_fix"], first["lat_median"], first["lon_median"]), (3, 10.00001, 20.0))                         # synthetic-ok
        self.assertAlmostEqual(first["dist_m"], arc_m(0.00001), places=6)                             # no step to, from or between 0, 0
        self.assertEqual((data.minutes[BASE + 120]["n_fix"], data.minutes[BASE + 120]["lat_median"]), (1, 0.0))
        self.assertEqual([s["lat"] for s in data.seconds][2:4], [0.0, 0.0])                           # the seconds keep what the file says

    def test_zero_zero_beside_a_real_position_in_the_same_second_is_left_out(self):
        """Averaged together they would give a place half-way to 0, 0 where nobody was."""
        junk = {"ele": 0, "speed": -1.0, "course": 270, "hacc": 9999, "vacc": 8888}
        data = self.read([point(MINUTE_0 + "00.100Z", 0, 0, **junk), point(MINUTE_0 + "00.900Z", 10.0, 20.0, ele=100, speed=1.0, course=10, hacc=3, vacc=2),
                          point(MINUTE_0 + "01.100Z", 10.00001, 20.0, speed=1.0), point(MINUTE_0 + "01.900Z", 0.0, 0.0, **junk),          # synthetic-ok
                          point(MINUTE_0 + "02.100Z", 0, 0, ele=7, speed=-1.0), point(MINUTE_0 + "02.900Z", 0, 0, ele=9)])          # nothing but 0, 0
        first, second, third = data.seconds
        self.assertEqual({k: v for k, v in first.items() if k != "course_deg"},
                         {"t_s": BASE, "lat": 10.0, "lon": 20.0, "ele_m": 100.0, "speed_ms": 1.0, "hacc_m": 3.0, "vacc_m": 2.0, "n_raw": 2})
        self.assertEqual(first["course_deg"], 10.0)
        self.assertEqual(second, {"t_s": BASE + 1, "lat": 10.00001, "lon": 20.0, "ele_m": None, "speed_ms": 1.0, "course_deg": None, "hacc_m": None,  # synthetic-ok
                                  "vacc_m": None, "n_raw": 2})
        self.assertEqual((third["lat"], third["lon"], third["ele_m"], third["speed_ms"], third["n_raw"]), (0.0, 0.0, 8.0, -1.0, 2))     # as the file says
        value = data.minutes[BASE]
        self.assertEqual((value["n_fix"], value["speed_mean_ms"], value["hacc_max_m"]), (2, 1.0, 3.0))
        self.assertAlmostEqual(value["lat_median"], 10.000005, places=9)                                                          # synthetic-ok
        self.assertAlmostEqual(value["dist_m"], arc_m(0.00001), places=6)

    def test_every_value_of_a_minute_comes_from_its_seconds_with_a_position(self):
        """What a phone writes beside "no position" (0, 0) or beside half a position (a speed of -1, a huge uncertainty) belongs to no place."""
        junk = {"ele": 0, "speed": -1.0, "course": 270, "hacc": 9999, "vacc": 8888}
        data = self.read([point(MINUTE_0 + "00Z", 10.0, 20.0, ele=100, speed=1.0, course=10, hacc=3, vacc=2),
                          point(MINUTE_0 + "01Z", 0, 0, **junk), point(MINUTE_0 + "02Z", None, None, **junk),
                          point(MINUTE_0 + "03Z", 10.00001, 20.0, ele=104, speed=0.25, course=30, hacc=5, vacc=4)])          # synthetic-ok
        value = data.minutes[BASE]
        self.assertEqual((value["n_fix"], value["speed_mean_ms"], value["moving_frac"], value["hacc_max_m"], value["vacc_max_m"], value["ele_mean_m"]),
                         (2, 0.625, 0.5, 5.0, 4.0, 102.0))
        self.assertAlmostEqual(value["course_mean_deg"], 20.0, places=9)
        self.assertEqual([s["speed_ms"] for s in data.seconds], [1.0, -1.0, -1.0, 0.25])                  # the seconds keep what the file says

    def test_an_odd_count_takes_the_middle_value_and_the_course_of_a_minute_is_circular(self):
        data = self.read([point(MINUTE_0 + "00Z", 10.3, 20.1, course=300), point(MINUTE_0 + "01Z", 10.1, 20.3, course=20),
                          point(MINUTE_0 + "02Z", 10.2, 20.2)])
        value = data.minutes[BASE]
        self.assertEqual((value["lat_median"], value["lon_median"]), (10.2, 20.2))
        self.assertAlmostEqual(value["course_mean_deg"], 340.0, places=9)

    def test_the_speed_limit_of_a_step_is_four_metres_per_second(self):
        step = lambda speed: speed / EARTH_M * 180 / math.pi          # noqa: E731 - the degrees of latitude walked in one second
        a = 10.0
        b = a + step(3.999)
        c = b + step(4.001)
        data = self.read([point(MINUTE_0 + "00Z", a), point(MINUTE_0 + "01Z", f"{b:.12f}"), point(MINUTE_0 + "02Z", f"{c:.12f}")])
        self.assertAlmostEqual(data.minutes[BASE]["dist_m"], 3.999, places=5)

    def test_a_step_along_a_parallel_uses_the_cosine_of_the_latitude(self):
        data = self.read([point(MINUTE_0 + "00Z", 60.0, 20.0), point(MINUTE_0 + "59Z", 60.0, 20.002)])
        self.assertAlmostEqual(data.minutes[BASE]["dist_m"], arc_m(0.002) * 0.5, places=3)

    def test_a_time_correction_is_added_before_everything_else(self):
        points = [point(MINUTE_0 + "59.900Z", speed=1.0), point("2031-06-03T08:01:00Z", speed=1.0)]
        data = self.read(points, offset_s=-3600 + 30)
        self.assertEqual([s["t_s"] for s in data.seconds], [BASE - 3511, BASE - 3510])
        self.assertEqual(sorted(data.minutes), [BASE - 3540])
        self.assertEqual((data.first_s, data.last_s), (BASE - 3511, BASE - 3510))

    def test_times_with_an_offset_and_unordered_points(self):
        data = self.read([point("2031-06-03T10:00:05+02:00"), point(MINUTE_0 + "01Z"), point("2031-06-03T08:00:03")])
        self.assertEqual([s["t_s"] - BASE for s in data.seconds], [1, 3, 5])

    def test_only_the_values_of_the_rules_are_read(self):
        other = ('<trkpt lat="10.5" lon="20.5"><speed>9</speed><time>2031-06-03T08:00:00Z</time><extensions>'
                 '<x:speed xmlns:x="urn:example:other">8</x:speed><wrap><course>45</course><hAcc>nonsense</hAcc></wrap></extensions></trkpt>')
        second = self.read([other]).seconds[0]
        self.assertEqual((second["speed_ms"], second["course_deg"], second["hacc_m"]), (None, 45.0, None))

    def test_a_position_that_cannot_be_is_missing(self):
        data = self.read([point(MINUTE_0 + "00Z", 91, 20), point(MINUTE_0 + "01Z", "x", 20), point(MINUTE_0 + "02Z", 10, None),
                          point(MINUTE_0 + "03Z", 10, 181), point(MINUTE_0 + "04Z", "nan", 20)])
        self.assertEqual([(s["lat"], s["lon"]) for s in data.seconds], [(None, None)] * 5)
        self.assertEqual(data.minutes, {})

    def test_a_track_without_points_is_empty(self):
        self.assertEqual(self.read([]), GpsData())
        self.assertEqual(self.read([]).zoneless, 0)

    def test_points_without_a_time_zone_are_counted_and_still_read_as_world_time(self):
        written = ["2031-06-03T08:00:00Z", "2031-06-03T08:00:01z", "2031-06-03T10:00:02+02:00", "2031-06-03T02:30:03-05:30", "2031-06-03T10:00:04+0200",
                   "2031-06-03T09:00:05+01", "2031-06-03T08:00:06", "2031-06-03T08:00:07.250", " 2031-06-03T08:00:08 ", "2031-06-03 08:00:09"]
        data = self.read([point(time) for time in written])
        self.assertEqual([s["t_s"] for s in data.seconds], [BASE + i for i in range(10)])      # the four without a zone are taken as UTC
        self.assertEqual(data.zoneless, 4)

    def test_every_point_without_a_zone_counts_also_in_one_second_and_without_a_position(self):
        data = self.read([point(MINUTE_0 + "00.100"), point(MINUTE_0 + "00.900"), point(MINUTE_0 + "01", None, None), point(MINUTE_0 + "02Z")], offset_s=-60)
        self.assertEqual((data.zoneless, [s["t_s"] for s in data.seconds]), (3, [BASE - 60, BASE - 59, BASE - 58]))

    def test_a_track_of_the_synthetic_builder_names_its_zone(self):
        for offset_min in (0, 120, -90):
            with self.subTest(offset_min=offset_min):
                data = readers.read_gps(self.write("walk.gpx", synthetic.build_gpx(seconds=70, tz_offset_min=offset_min)))
                self.assertEqual((data.zoneless, len(data.seconds)), (0, 71))

    def test_a_prefixed_namespace_is_the_same_file(self):
        text = ('<g:gpx xmlns:g="http://www.topografix.com/GPX/1/1"><g:trk><g:trkseg><g:trkpt lat="10.5" lon="20.5"><g:time>2031-06-03T08:00:00Z</g:time>'
                "<g:extensions><g:speed>1.25</g:speed></g:extensions></g:trkpt></g:trkseg></g:trk></g:gpx>")
        self.assertEqual(readers.read_gps(self.write("p.gpx", text)).seconds[0]["speed_ms"], 1.25)

    def test_a_walk_of_the_synthetic_builder_against_its_points(self):
        truth = synthetic.gpx_points(seconds=150)
        data = readers.read_gps(self.write("walk.gpx", synthetic.build_gpx(seconds=150)))
        self.assertEqual([s["t_s"] for s in data.seconds], [p["t_ns"] // NS for p in truth])
        self.assertEqual([(s["lat"], s["lon"], s["speed_ms"], s["course_deg"], s["vacc_m"]) for s in data.seconds],
                         [(p["lat"], p["lon"], p["speed"], p["course"], p["vacc"]) for p in truth])
        for minute, value in data.minutes.items():
            mine = [p for p in truth if p["t_ns"] // NS // 60 * 60 == minute]
            self.assertEqual(value["n_fix"], len(mine))
            self.assertAlmostEqual(value["speed_mean_ms"], sum(p["speed"] for p in mine) / len(mine), places=9)
            self.assertEqual(value["moving_frac"], 1.0)
        whole = sum(v["dist_m"] for v in data.minutes.values())
        self.assertAlmostEqual(whole, sum(p["speed"] for p in truth[1:]), delta=0.02 * whole)

    def test_files_that_are_not_a_usable_track(self):
        bad = {"one_point_without_time.gpx": (gpx([point(MINUTE_0 + "00Z"), point(None)]), "without a time"),
               "bad_time.gpx": (gpx([point("yesterday")]), "cannot be read"),
               "old_version.gpx": (gpx([point(MINUTE_0 + "00Z")], namespace="http://www.topografix.com/GPX/1/0"), "GPX 1.1"),
               "no_namespace.gpx": (gpx([], namespace=""), "GPX 1.1"),
               "other_root.gpx": (gpx([], root="kml"), "GPX 1.1"),
               "cut_off.gpx": (gpx([point(MINUTE_0 + "00Z")])[:-30], "broken"),
               "empty.gpx": ("", "broken"),
               "text.gpx": ("just text", "broken")}
        for name, (content, word) in bad.items():
            with self.subTest(name=name):
                path = self.write(name, content)
                self.refused(lambda: readers.read_gps(path), name, word)
        self.refused(lambda: readers.read_gps(self.dir / "absent.gpx"), "absent.gpx")

    def test_a_doctype_is_refused_before_anything_is_expanded(self):
        bomb = ('<!DOCTYPE gpx [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
                '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>')
        path = self.write("bomb.gpx", gpx([point("&c;")], before=bomb))
        self.refused(lambda: readers.read_gps(path), "bomb.gpx", "special instructions")
        plain = self.write("dtd.gpx", gpx([], before="<!DOCTYPE gpx>"))
        self.refused(lambda: readers.read_gps(plain), "dtd.gpx", "special instructions")
        with mock.patch.object(readers, "_UNSAFE", readers.re.compile(rb"never in a file")):      # the parser refuses it on its own too
            self.refused(lambda: readers.read_gps(path), "bomb.gpx", "special instructions")
        wide = self.write("wide.gpx", gpx([point("&c;")], before=bomb).replace("UTF-8", "UTF-16").encode("utf-16"))
        self.refused(lambda: readers.read_gps(wide), "wide.gpx", "usual format (UTF-8)")

    def test_the_refusal_of_a_doctype_is_said_in_plain_words(self):
        path = self.write("odd.gpx", gpx([], before="<!DOCTYPE gpx>"))
        with self.assertRaises(ReaderError) as caught:
            readers.read_gps(path)
        sentence = str(caught.exception)
        for jargon in ("DOCTYPE", "ENTITY", "XML", "attack"):
            self.assertNotIn(jargon, sentence)
        for part in ("odd.gpx", "not opened", "Export the track again"):
            self.assertIn(part, sentence)

    def test_a_file_over_50_mb_is_refused_without_reading_it(self):
        self.assertEqual(readers.MAX_GPX_BYTES, 50 * 1024 * 1024)
        path = self.dir / "huge.gpx"
        with open(path, "wb") as f:
            f.truncate(readers.MAX_GPX_BYTES + 1)
        with mock.patch("builtins.open", side_effect=AssertionError("the file must not be read")):
            self.refused(lambda: readers.read_gps(path), "huge.gpx", "50 MB")

    def test_a_network_path_is_refused_by_its_text(self):
        for call in (lambda p: readers.read_gps(p), lambda p: readers.read_eye_info(p), lambda p: readers.read_weather(p),
                     lambda p: readers.read_air(p, ZONE, 90), lambda p: readers.read_wrist([p + "_2031-06-03_met.csv"], -60)):
            self.refused(lambda: call("\\\\made-up-host\\share\\file"), "file", "network")
        self.refused(lambda: readers.read_wrist("\\\\made-up-host\\share\\band", -60), "band", "network")


# ------------------------------------------------------------------------------------------------------------------ wristband
BAND = "-".join(("made", "up", "band"))
WRIST_KEYS = {"hr_bpm", "skin_temp_c", "steps", "acc_std_g", "activity_counts", "activity_class", "intensity", "met", "wear_pct", "eda_scl_us",
              "prv_rmssd_ms", "resp_brpm", "actigraphy_x", "actigraphy_y", "actigraphy_z", "actigraphy_vm", "acticounts_x", "acticounts_y", "acticounts_z",
              "bodypos_left", "bodypos_right", "hr_reason", "state_reason", "label_s", "worn", "min_worn", "hr_flag", "hr_clean"}


def stamp(minute: float) -> str:
    return str(int((BASE + minute * 60) * 1000))


class WristBase(Folder):
    def table(self, stream: str, columns, rows, folder=None, name=None, band=BAND, bom=False, reason=True) -> Path:
        """rows: (minute number or the text of the time stamp, value..., [missing value reason])."""
        header = ["timestamp_unix", "timestamp_iso", "participant_full_id", *columns] + (["missing_value_reason"] if reason else [])
        lines = [",".join(header)]
        for row in rows:
            when = row[0] if isinstance(row[0], str) else stamp(row[0])
            values = ["" if v is None else str(v) for v in row[1:1 + len(columns)]]
            why = [row[1 + len(columns)] if len(row) > 1 + len(columns) else ""] if reason else []
            lines.append(",".join([when, "2031-06-03T00:00:00Z", band, *values, *why]))
        text = "\r\n".join(lines) + "\r\n"
        return self.write(name or f"{BAND}_2031-06-03_{stream}.csv", ("\ufeff" if bom else "") + text, folder)

    def heart(self, rows, folder=None):
        """rows of (minute, heart rate, steps, wearing percentage[, reason]) split into the three streams the band writes."""
        self.table("pulse-rate", ["pulse_rate_bpm"], [(r[0], r[1], r[4] if len(r) > 4 else "") for r in rows], folder)
        self.table("step-counts", ["step_counts"], [(r[0], r[2]) for r in rows], folder)
        self.table("wearing-detection", ["wearing_detection_percentage"], [(r[0], r[3]) for r in rows], folder)


class WristTests(WristBase):
    def test_every_column_is_mapped_and_every_minute_has_every_name(self):
        columns = {"pulse-rate": ["pulse_rate_bpm"], "temperature": ["temperature_celsius"], "step-counts": ["step_counts"],
                   "accelerometers-std": ["accelerometers_std_g"], "activity-counts": ["activity_counts"], "activity-classification": ["activity_class"],
                   "activity-intensity": ["activity_intensity"], "met": ["met"], "wearing-detection": ["wearing_detection_percentage"],
                   "eda": ["eda_scl_usiemens"], "prv": ["prv_rmssd_ms"], "respiratory-rate": ["respiratory_rate_brpm"],
                   "actigraphy-counts": ["counts_x_axis", "counts_y_axis", "counts_z_axis", "vector_magnitude"],
                   "acticounts": ["acticounts_x_axis", "acticounts_y_axis", "acticounts_z_axis"],
                   "body-position": ["body_position_left", "body_position_right"]}
        text = {"activity_class": "walking", "activity_intensity": "light", "body_position_left": "upright", "body_position_right": "lying"}
        written, number = {}, 0
        for stream, names in columns.items():
            values = []
            for name in names:
                number += 1
                written[name] = text.get(name, number + 0.5)
                values.append(written[name])
            self.table(stream, names, [(0, *values)])
        data = readers.read_wrist(self.dir, -60)
        self.assertIsInstance(data, WristData)
        self.assertEqual(data.streams, set(columns))
        self.assertEqual(data.wrist_id, BAND)
        self.assertEqual(list(data.minutes), [BASE - 60])
        minute = data.minutes[BASE - 60]
        self.assertEqual(set(minute), WRIST_KEYS)
        mapping = {"pulse_rate_bpm": "hr_bpm", "temperature_celsius": "skin_temp_c", "step_counts": "steps", "accelerometers_std_g": "acc_std_g",
                   "activity_counts": "activity_counts", "activity_class": "activity_class", "activity_intensity": "intensity", "met": "met",
                   "wearing_detection_percentage": "wear_pct", "eda_scl_usiemens": "eda_scl_us", "prv_rmssd_ms": "prv_rmssd_ms",
                   "respiratory_rate_brpm": "resp_brpm", "counts_x_axis": "actigraphy_x", "counts_y_axis": "actigraphy_y",
                   "counts_z_axis": "actigraphy_z", "vector_magnitude": "actigraphy_vm", "acticounts_x_axis": "acticounts_x",
                   "acticounts_y_axis": "acticounts_y", "acticounts_z_axis": "acticounts_z", "body_position_left": "bodypos_left",
                   "body_position_right": "bodypos_right"}
        for column, key in mapping.items():
            self.assertEqual(minute[key], written[column], key)
        self.assertEqual((minute["label_s"], minute["hr_reason"], minute["state_reason"]), (BASE, None, None))

    def test_the_streams_are_joined_on_the_time_and_sorted(self):
        self.table("pulse-rate", ["pulse_rate_bpm"], [(5, 70), (1, 71)])
        self.table("met", ["met"], [(3, 1.5), (1, "")])
        data = readers.read_wrist(self.dir, -60)
        self.assertEqual([k - BASE for k in data.minutes], [0, 120, 240])
        self.assertEqual([(m["hr_bpm"], m["met"]) for m in data.minutes.values()], [(71.0, None), (None, 1.5), (70.0, None)])
        self.assertEqual(set(data.minutes[BASE + 120]), WRIST_KEYS)
        self.assertEqual(data.minutes[BASE + 120]["hr_flag"], "missing:unknown")
        self.assertIsNone(data.minutes[BASE]["met"])                                     # a blank cell is None, not 0 and not ""

    def test_the_label_offset_and_a_correction_move_the_key_but_not_the_label(self):
        self.table("met", ["met"], [(0, 1)])
        for label_offset, offset, key in ((-60, 0, BASE - 60), (0, 0, BASE), (-60, 7200, BASE + 7140), (-60, -3600, BASE - 3660)):
            data = readers.read_wrist(self.dir, label_offset, offset)
            self.assertEqual(list(data.minutes), [key])
            self.assertEqual(data.minutes[key]["label_s"], BASE)

    def test_the_two_reasons_come_from_their_own_streams_only(self):
        self.table("pulse-rate", ["pulse_rate_bpm"], [(0, None, "low_signal")])
        self.table("accelerometers-std", ["accelerometers_std_g"], [(0, None, "device_not_recording")])
        self.table("wearing-detection", ["wearing_detection_percentage"], [(0, 40, "another_reason")])
        minute = readers.read_wrist(self.dir, -60).minutes[BASE - 60]
        self.assertEqual((minute["hr_reason"], minute["state_reason"], minute["acc_std_g"]), ("low_signal", "device_not_recording", None))
        self.assertEqual(minute["hr_flag"], "missing:low_signal")

    def test_worn_stretches(self):
        wear = {0: 100, 1: 100, 2: 100, 3: 50, 4: None, 5: 100, 9: 100, 10: 100, 11: 99.9}
        self.table("wearing-detection", ["wearing_detection_percentage"], [(m, w) for m, w in wear.items()])
        data = readers.read_wrist(self.dir, -60)
        got = {(k - BASE + 60) // 60: (v["worn"], v["min_worn"]) for k, v in data.minutes.items()}
        # minute 5 is 180 s after the last worn row (not MORE than 180): the stretch goes on; minute 9 is 240 s after minute 5: a new one
        self.assertEqual(got, {0: (1, 0.0), 1: (1, 1.0), 2: (1, 2.0), 3: (0, None), 4: (0, None), 5: (1, 5.0), 9: (1, 0.0), 10: (1, 1.0), 11: (0, None)})
        self.assertIsInstance(data.minutes[BASE]["min_worn"], float)

    def test_the_stretch_limit_to_the_second(self):
        self.table("wearing-detection", ["wearing_detection_percentage"], [(0, 100), (3, 100), (f"{(BASE + 360 + 1) * 1000}", 100)])
        minutes = readers.read_wrist(self.dir, -60).minutes.values()
        self.assertEqual([m["min_worn"] for m in minutes], [0.0, 3.0, 0.0])

    def test_every_heart_rate_flag_and_the_clean_value(self):
        #     minute, heart rate, steps, wearing %, reason
        rows = [(0, 80, 10, 100), (1, 80, 10, 100), (2, 80, 10, 100), (3, 105, 10, 100), (4, 129, 10, 100), (5, None, 10, 100, "device_not_worn_correctly"),
                (6, None, 10, 100), (7, 90, 10, 100), (9, 150, 0, 100), (10, 74, 90, 100), (11, 75, 90, 100), (12, 74, 89, 100), (13, 120, 0, 100),
                (14, 120, 1, 100), (15, 119, 0, 100), (16, 74, None, 100), (17, 121, None, 100)]
        self.heart(rows)
        data = readers.read_wrist(self.dir, -60)
        got = {(k - BASE + 60) // 60: (v["hr_flag"], v["hr_clean"]) for k, v in data.minutes.items()}
        self.assertEqual(got, {
            0: ("warmup", None), 1: ("warmup", None), 2: ("", 80.0),
            3: ("jump", 105.0),                                              # exactly 25 is a jump; the value is kept
            4: ("", 129.0),                                                  # 24 is not
            5: ("missing:device_not_worn_correctly", None), 6: ("missing:unknown", None),
            7: ("", 90.0),                                                   # no value before: no jump
            9: ("check:high_hr_rest", 150.0),                                # two minutes after the row before: no jump; the value is kept
            10: ("jump;check:low_hr_walking", None),
            11: ("", 75.0), 12: ("", 74.0),
            13: ("jump;check:high_hr_rest", 120.0),
            14: ("", 120.0), 15: ("", 119.0),
            16: ("jump", 74.0), 17: ("jump", 121.0)})

    def test_all_flags_at_once_and_their_order_and_no_warmup_without_a_value_or_wear(self):
        self.heart([(0, 100, 0, 100), (1, 70, 100, 100), (2, None, 100, 100), (10, 80, 0, 0), (11, None, 0, 100)])
        flags = [(m["hr_flag"], m["hr_clean"]) for m in readers.read_wrist(self.dir, -60).minutes.values()]
        self.assertEqual(flags, [("warmup", None), ("warmup;jump;check:low_hr_walking", None), ("missing:unknown", None), ("", 80.0),
                                 ("missing:unknown", None)])

    def test_the_files_are_found_at_any_depth_and_the_left_out_names_are_not(self):
        top = self.dir / "_the folder that was given"                       # the rule is about names below the given folder
        self.table("pulse-rate", ["pulse_rate_bpm"], [(0, 70)], top / "a" / "b" / "c")
        self.table("met", ["met"], [(0, 2)], top, name="x_2031-06-03_MET.CSV")
        junk = {"_old": "temperature", ".hidden": "eda", "~$lock": "prv"}
        for folder, stream in junk.items():
            self.table(stream, ["met"], [(0, 9)], top / folder)
            self.table(stream, ["met"], [(0, 9)], top, name=f"{folder}_2031-06-03_{stream}.csv")
        self.write("notes.csv", "not,a,wristband table\n", top)
        self.write("Thumbs.db", b"\x00\x01", top)
        data = readers.read_wrist(top, -60)
        self.assertEqual(data.streams, {"pulse-rate", "met"})
        self.assertEqual((data.minutes[BASE - 60]["hr_bpm"], data.minutes[BASE - 60]["met"]), (70.0, 2.0))
        self.assertEqual(readers.read_wrist(str(top), -60).streams, data.streams)

    def test_the_caller_may_pass_the_files(self):
        one = self.table("pulse-rate", ["pulse_rate_bpm"], [(0, 70)])
        two = self.table("met", ["met"], [(1, 2)])
        data = readers.read_wrist([one, str(two)], -60)
        self.assertEqual((data.streams, len(data.minutes)), ({"pulse-rate", "met"}, 2))
        self.assertEqual(readers.read_wrist(one, -60).streams, {"pulse-rate"})
        other = self.write("export.csv", "timestamp_unix,participant_full_id\n")
        self.refused(lambda: readers.read_wrist([other], -60), "export.csv", "not named")

    def test_a_junction_out_of_the_folder_is_not_followed(self):
        try:
            from _winapi import CreateJunction
        except ImportError:
            self.skipTest("junctions exist on Windows only")
        outside, inside = self.dir / "outside", self.dir / "inside"
        self.table("met", ["met"], [(0, 2)], outside)
        inside.mkdir()
        CreateJunction(str(outside), str(inside / "link"))
        self.addCleanup(lambda: (inside / "link").rmdir())
        self.assertEqual(readers.read_wrist(inside, -60).streams, set())

    def test_nothing_to_read_gives_empty_data(self):
        self.assertEqual(readers.read_wrist(self.dir, -60), WristData())
        self.assertEqual(readers.read_wrist([], -60), WristData())
        self.table("met", ["met"], [])
        data = readers.read_wrist(self.dir, -60)
        self.assertEqual((data.wrist_id, data.minutes, data.streams), ("", {}, {"met"}))

    def test_files_without_an_id_and_with_a_byte_order_mark(self):
        self.table("met", ["met"], [(0, 2)], band="", bom=True)
        self.table("eda", ["eda_scl_usiemens"], [(0, 3)], band="", reason=False)
        data = readers.read_wrist(self.dir, -60)
        self.assertEqual((data.wrist_id, data.minutes[BASE - 60]["met"], data.minutes[BASE - 60]["eda_scl_us"]), ("", 2.0, 3.0))

    def test_a_time_with_a_point_zero_is_whole(self):
        path = self.table("met", ["met"], [(f"{BASE * 1000}.0", 2)])
        self.assertEqual(list(readers.read_wrist([path], -60).minutes), [BASE - 60])

    def test_times_that_are_not_whole_milliseconds(self):
        for i, when in enumerate(("1.79E+12", f"{BASE * 1000}.5", f"{BASE}", "", "-5", "soon", f"{BASE * 1000000}", "1_938_000_000_000")):
            with self.subTest(when=when):
                path = self.table("met", ["met"], [(when, 2)])
                self.refused(lambda: readers.read_wrist([path], -60), path.name, "milliseconds", "line 2")

    def test_a_minute_may_appear_once_in_a_file(self):
        for second in (f"{(BASE + 0) * 1000}", f"{(BASE + 30) * 1000}"):
            path = self.table("met", ["met"], [(0, 1), (second, 2)])
            self.refused(lambda: readers.read_wrist([path], -60), path.name, "same minute", "line 3")

    def test_two_different_wristband_ids(self):
        one = self.table("met", ["met"], [(0, 1)])
        two = self.table("eda", ["eda_scl_usiemens"], [(0, 1)], band=BAND + "-other")
        self.refused(lambda: readers.read_wrist([one, two], -60), "csv", "two different")
        text = f"timestamp_unix,participant_full_id,met\n{stamp(0)},{BAND},1\n{stamp(1)},{BAND}x,1\n"
        mixed = self.write("m_2031-06-03_met.csv", text, self.dir / "mixed")
        self.refused(lambda: readers.read_wrist([mixed], -60), mixed.name, "two different")

    def test_two_files_for_one_stream(self):
        self.table("met", ["met"], [(0, 1)], self.dir / "a")
        self.table("met", ["met"], [(1, 1)], self.dir / "b", name="y_2031-06-04_Met.csv")
        text = self.refused(lambda: readers.read_wrist(self.dir, -60), "y_2031-06-04_Met.csv", "two wristband files", "met")
        self.assertIn(f"{BAND}_2031-06-03_met.csv", text)

    def test_broken_wristband_files(self):
        name = "b_2031-06-03_pulse-rate.csv"
        good = f"{stamp(0)},{BAND},70"
        head = "timestamp_unix,participant_full_id,pulse_rate_bpm"
        cases = {"semicolons": ((head + "\n" + good).replace(",", ";"), "semicolons"),
                 "no time column": (f"timestamp_iso,participant_full_id,pulse_rate_bpm\n{good}", "timestamp_unix"),
                 "no id column": (f"timestamp_unix,pulse_rate_bpm\n{stamp(0)},70", "participant_full_id"),
                 "not a number": (f"{head}\n{stamp(0)},{BAND},fast", "not a number"),
                 "cut off": (f"{head}\n{good}\n{stamp(1)},{BAND[:3]}", "line 3"),
                 "empty": ("", "empty"),
                 "open quote": (f'{head}\n{stamp(0)},"{BAND},70', "damaged"),
                 "twice the same column": (f"{head},pulse_rate_bpm\n{good},71", "twice"),
                 "latin-1": ((head + "\n" + good + "\xe9").encode("latin-1"), "UTF-8"),
                 "zero bytes": (head.encode() + b"\n\x00\x00\x00", "empty bytes")}
        for label, (content, word) in cases.items():
            with self.subTest(label=label):
                path = self.write(name, content)
                self.refused(lambda: readers.read_wrist([path], -60), name, word)
        self.refused(lambda: readers.read_wrist([self.dir / "gone_2031-06-03_met.csv"], -60), "gone_2031-06-03_met.csv")
        self.refused(lambda: readers.read_wrist(self.dir / "no such folder", -60), "no such folder")

    def test_not_a_number_and_infinity_are_missing(self):
        self.table("pulse-rate", ["pulse_rate_bpm"], [(0, "NaN"), (1, "inf")])
        self.assertEqual([m["hr_bpm"] for m in readers.read_wrist(self.dir, -60).minutes.values()], [None, None])


# ------------------------------------------------------------------------------------------------------------------ air sensor
DEGREE = "\u00b0"
AIR_HEAD = {"date": "Date (UTC+02:00)", "aqs": "AQS", "pm1": "PM1.0 (ug/m3)", "pm25": "PM2.5 (ug/m3)", "pm10": "PM10 (ug/m3)",
            "temp": f"Temperature ({DEGREE}C)", "rh": "Humidity (%)", "pressure": "Pressure (hPa)", "co2": "CO\u2082 (ppm)", "tvoc_index": "TVOC Index",
            "tvoc": "TVOC (ppm)", "nox": "NOx Index", "lat": "Latitude", "lon": "Longitude", "alt": "Altitude (m)", "error": "Position Error (m)",
            "battery": "Battery (%)", "charging": "Charging", "motion": "Motion", "phone": "Phone GPS", "flags": "Status Flags"}
AIR_KEYS = {"row_start_s", "date_local_raw", "is_placeholder", "co2_ppm", "aqs", "pm1", "pm25", "pm10", "temp_c", "rh_pct", "pressure_hpa", "tvoc_index",
            "tvoc_ppm", "nox_index", "lat", "lon", "alt_m", "pos_err_m", "battery_pct", "charging", "motion", "phone_gps", "status_flags", "f_motion",
            "f_pm_on", "f_charging", "f_recently_charged", "valid", "min_valid", "warmup"}
AIR_USUAL = {"aqs": 90, "pm25": 4, "temp": 21.5, "co2": 600, "charging": "no", "flags": 0}


class AirTests(Folder):
    def table(self, rows, offset="+02:00", columns=None, head=None, bom=True, name="air.csv") -> Path:
        """rows: (local time text, {column key: value}); the usual values fill what a row does not say."""
        columns = columns or ["date", *AIR_USUAL]
        names = {**AIR_HEAD, "date": f"Date (UTC{offset})", **(head or {})}
        lines = [",".join(names[c] for c in columns)]
        for when, values in rows:
            full = {**AIR_USUAL, **values, "date": when}
            lines.append(",".join("" if full.get(c) is None else str(full[c]) for c in columns))
        return self.write(name, ("\ufeff" if bom else "") + "\n".join(lines) + "\n")

    def read(self, rows, tz=ZONE, warmup_min=90, offset_s=0, **kwargs) -> AirData:
        return readers.read_air(self.table(rows, **kwargs), tz, warmup_min, offset_s)

    def test_every_column_its_type_and_the_time(self):
        values = {"aqs": 77, "pm1": 1.5, "pm25": 2.5, "pm10": 10.5, "temp": 23.25, "rh": 40.5, "pressure": 1001.5, "co2": 700, "tvoc_index": 101,
                  "tvoc": 0.25, "nox": 2, "lat": 10.5, "lon": 20.5, "alt": 300.5, "error": 12.5, "battery": 88, "charging": "no", "motion": "walk",
                  "phone": "on", "flags": 4096}
        data = self.read([("2031-06-03 10:00:05", values)], columns=list(AIR_HEAD))
        self.assertIsInstance(data, AirData)
        row = data.rows[0]
        self.assertEqual(set(row), AIR_KEYS)
        self.assertEqual(row["row_start_s"], utc(2031, 6, 3, 8, 0, 5))
        self.assertEqual(row["date_local_raw"], "2031-06-03 10:00:05")
        self.assertEqual([row[k] for k in ("aqs", "pm1", "pm25", "pm10", "temp_c", "rh_pct", "pressure_hpa", "co2_ppm", "tvoc_index", "tvoc_ppm",
                                           "nox_index", "lat", "lon", "alt_m", "pos_err_m", "battery_pct")],
                         [77.0, 1.5, 2.5, 10.5, 23.25, 40.5, 1001.5, 700.0, 101.0, 0.25, 2.0, 10.5, 20.5, 300.5, 12.5, 88.0])
        self.assertEqual((row["charging"], row["motion"], row["phone_gps"], row["status_flags"]), ("no", "walk", "on", 4096))
        self.assertIs(type(row["status_flags"]), int)
        self.assertIs(type(row["aqs"]), float)

    def test_times_without_seconds_a_correction_and_a_file_without_byte_order_mark(self):
        data = self.read([("2031-06-03 10:00", {}), ("2031-06-03 10:01", {})], offset_s=-3600, bom=False)
        self.assertEqual([r["row_start_s"] for r in data.rows], [utc(2031, 6, 3, 7, 0), utc(2031, 6, 3, 7, 1)])
        self.assertEqual([r["min_valid"] for r in data.rows], [0, 1])

    def test_missing_columns_and_blank_cells(self):
        data = self.read([("2031-06-03 10:00", {"charging": None, "motion": None, "co2": None, "flags": None})], columns=["date", *AIR_USUAL, "motion"])
        row = data.rows[0]
        self.assertEqual(set(row), AIR_KEYS)
        self.assertEqual((row["charging"], row["motion"], row["phone_gps"], row["co2_ppm"], row["status_flags"]), ("", None, None, None, None))
        self.assertEqual([row[k] for k in ("pm1", "pm10", "rh_pct", "pressure_hpa", "tvoc_index", "tvoc_ppm", "nox_index", "lat", "lon", "alt_m",
                                           "pos_err_m", "battery_pct")], [None] * 12)
        self.assertEqual([row[k] for k in ("f_motion", "f_pm_on", "f_charging", "f_recently_charged")], [None] * 4)
        self.assertEqual(row["valid"], 1)

    def test_the_status_bits(self):
        flags = (0x9000, 0x6000, 0x0FFF, 0x10000, 0xF000)
        data = self.read([(f"2031-06-03 10:0{i}", {"flags": f}) for i, f in enumerate(flags)])
        got = [(r["f_motion"], r["f_pm_on"], r["f_charging"], r["f_recently_charged"]) for r in data.rows]
        self.assertEqual(got, [(1, 0, 0, 1), (0, 1, 1, 0), (0, 0, 0, 0), (0, 0, 0, 0), (1, 1, 1, 1)])

    def test_placeholder_rows(self):
        empty = {"pm25": None, "temp": None, "co2": None, "aqs": 100}
        rows = [empty, {**empty, "pm25": 1}, {**empty, "temp": 20}, {**empty, "co2": 500}, {**empty, "aqs": 99}, {**empty, "aqs": None}]
        data = self.read([(f"2031-06-03 10:0{i}", values) for i, values in enumerate(rows)])
        self.assertEqual([r["is_placeholder"] for r in data.rows], [1, 0, 0, 0, 0, 0])
        self.assertEqual([r["valid"] for r in data.rows], [0, 0, 1, 0, 0, 0])
        self.assertEqual((data.rows[0]["min_valid"], data.rows[0]["warmup"]), (None, None))

    def test_valid_stretches_and_the_warm_up(self):
        rows = [("10:00", {}), ("10:01", {"charging": None}), ("10:02", {}), ("10:03", {"charging": "yes"}), ("10:04", {}), ("10:05", {"charging": "cd"}),
                ("10:06", {"temp": None}), ("10:07", {"pm25": None, "temp": None, "co2": None, "aqs": 100}), ("10:08", {}), ("10:10", {}), ("10:11", {}),
                ("10:11:30", {}), ("10:12:30", {})]
        data = self.read([(f"2031-06-03 {t}", v) for t, v in rows], warmup_min=2)
        got = [(r["valid"], r["min_valid"], r["warmup"]) for r in data.rows]
        out = (0, None, None)
        self.assertEqual(got, [(1, 0, 1), (1, 1, 1), (1, 2, 0), out, (1, 0, 1), out, out, out, (1, 0, 1),
                               (1, 0, 1), (1, 1, 1),                         # two minutes without a row: a new stretch
                               (1, 0, 1), (1, 1, 1)])                        # 30 s after the row before: a new stretch, then 60 s again
        self.assertEqual([r["warmup"] for r in self.read([("2031-06-03 10:00", {})], warmup_min=0).rows], [0])

    # ---- the night the clocks go back: 25 October 2020, 03:00 summer time (UTC+2) becomes 02:00 (UTC+1) at 01:00 UTC
    def autumn(self, times, offset):
        return [r["row_start_s"] for r in self.read([(f"2020-10-25 {t}", {}) for t in times], offset=offset).rows]

    def test_the_repeated_hour_with_one_jump_back(self):
        expected = [utc(2020, 10, 24, 23, 59), utc(2020, 10, 25, 0, 30), utc(2020, 10, 25, 0, 59), utc(2020, 10, 25, 1, 0), utc(2020, 10, 25, 1, 30),
                    utc(2020, 10, 25, 2, 0)]
        for offset in ("+02:00", "+01:00"):                                   # the heading fits the first or the last row
            self.assertEqual(self.autumn(["01:59", "02:30", "02:59", "02:00", "02:30", "03:00"], offset), expected)

    def test_the_jump_back_may_be_the_only_two_rows(self):
        self.assertEqual(self.autumn(["02:30", "02:29"], "+02:00"), [utc(2020, 10, 25, 0, 30), utc(2020, 10, 25, 1, 29)])

    def test_a_stretch_goes_on_over_the_jump(self):
        data = self.read([(f"2020-10-25 {t}", {}) for t in ("02:58", "02:59", "02:00", "02:01")])
        self.assertEqual([r["min_valid"] for r in data.rows], [0, 1, 2, 3])

    def test_the_repeated_hour_without_a_jump_follows_the_heading(self):
        self.assertEqual(self.autumn(["02:10", "02:20"], "+02:00"), [utc(2020, 10, 25, 0, 10), utc(2020, 10, 25, 0, 20)])
        self.assertEqual(self.autumn(["02:10", "02:20"], "+01:00"), [utc(2020, 10, 25, 1, 10), utc(2020, 10, 25, 1, 20)])
        self.assertEqual(self.autumn(["01:50", "02:10", "03:10"], "+01:00"),
                         [utc(2020, 10, 24, 23, 50), utc(2020, 10, 25, 1, 10), utc(2020, 10, 25, 2, 10)])

    def test_the_repeated_hour_that_cannot_be_decided(self):
        cases = ((["02:10", "02:20"], "+03:00", "neither"), (["02:50", "02:10", "02:50", "02:10"], "+02:00", "more than once"),
                 (["02:30", "02:30"], "+02:00", "not later"))
        for times, offset, word in cases:
            with self.subTest(times=times, offset=offset):
                self.refused(lambda: self.autumn(times, offset), "air.csv", word)

    # ---- the night the clocks jump forward: 29 March 2020, 02:00 (UTC+1) becomes 03:00 (UTC+2) at 01:00 UTC
    def test_the_missing_hour(self):
        for time in ("02:00", "02:30", "02:59:59"):
            self.refused(lambda: self.read([("2020-03-29 01:59", {}), (f"2020-03-29 {time}", {})], offset="+01:00"), "air.csv", "did not exist", "line 3")
        data = self.read([("2020-03-29 01:59", {}), ("2020-03-29 03:00", {})], offset="+01:00")
        self.assertEqual([r["row_start_s"] for r in data.rows], [utc(2020, 3, 29, 0, 59), utc(2020, 3, 29, 1, 0)])
        self.assertEqual([r["min_valid"] for r in data.rows], [0, 1])

    def test_the_heading_must_fit_the_first_or_the_last_row(self):
        for offset in ("+01:00", "+00:00", "-02:00", "+02:30"):
            self.refused(lambda: self.read([("2031-06-03 10:00", {})], offset=offset), "air.csv", "does not fit", ZONE)
        data = self.read([("2020-10-24 12:00", {}), ("2020-10-26 12:00", {})], offset="+01:00")
        self.assertEqual([r["row_start_s"] for r in data.rows], [utc(2020, 10, 24, 10, 0), utc(2020, 10, 26, 11, 0)])

    def test_other_zones(self):
        west = self.read([("2031-06-03 10:00", {})], tz="America/New_York", offset="-04:00")
        self.assertEqual(west.rows[0]["row_start_s"], utc(2031, 6, 3, 14, 0))
        zero = self.read([("2031-06-03 10:00", {})], tz="UTC", offset="+00:00")
        self.assertEqual(zero.rows[0]["row_start_s"], utc(2031, 6, 3, 10, 0))
        self.refused(lambda: self.read([("2031-06-03 10:00", {})], tz="Nowhere/Nothing"), "air.csv", "Nowhere/Nothing")

    def test_times_must_go_forward(self):
        for times in (["10:01", "10:00"], ["10:00", "10:00"], ["10:00", "10:02", "10:01"], ["10:03", "10:02", "10:01"]):
            with self.subTest(times=times):
                self.refused(lambda: self.read([(f"2031-06-03 {t}", {}) for t in times]), "air.csv", "not later")

    def test_headings_that_cannot_be_used(self):
        row = [("2031-06-03 10:00", {})]
        usual = ["date", *AIR_USUAL]
        self.refused(lambda: self.read(row, head={"date": "Date"}), "air.csv", "UTC")
        self.assertEqual(len(self.read(row, offset="+02:00").rows), 1)
        for bad in ("Date (UTC)", "Date (UTC+2)", "Date (local)"):
            self.refused(lambda: readers.read_air(self.write("air.csv", f"{bad},AQS,PM2.5,Temperature,CO2,Charging,Status Flags\n"), ZONE, 90), "air.csv",
                         "Date (UTC+02:00)")
        for key in AIR_USUAL:
            with self.subTest(missing=key):
                label = "CO2" if key == "co2" else AIR_HEAD[key].split(" (")[0]
                self.refused(lambda: self.read(row, columns=[c for c in usual if c != key]), "air.csv", "no column", label)
        self.refused(lambda: self.read(row, columns=[*usual, "rh"], head={"rh": "Noise (dB)"}), "air.csv", "not known", "Noise")
        self.refused(lambda: self.read(row, columns=[*usual, "rh"], head={"rh": "Temperature (F)"}), "air.csv", "two columns")
        self.refused(lambda: readers.read_air(self.write("air.csv", "AQS,PM2.5,Temperature,CO2,Charging,Status Flags\n"), ZONE, 90), "air.csv", "date")

    def test_rows_that_cannot_be_used(self):
        self.refused(lambda: self.read([]), "air.csv", "no rows")
        self.refused(lambda: self.read([("03.06.2031 10:00", {})]), "air.csv", "date and time", "line 2")
        self.refused(lambda: self.read([("", {})]), "air.csv", "date and time")
        self.refused(lambda: self.read([("2031-06-31 10:00", {})]), "air.csv", "date and time")
        self.refused(lambda: self.read([("2031-06-03 10:00", {"temp": "warm"})]), "air.csv", "not a number", "Temperature")
        self.refused(lambda: self.read([("2031-06-03 10:00", {"flags": "1.5"})]), "air.csv", "whole number")
        self.refused(lambda: readers.read_air(self.write("air.csv", ""), ZONE, 90), "air.csv", "empty")
        semicolons = self.write("air.csv", "Date (UTC+02:00);AQS\n2031-06-03 10:00;1\n")
        self.refused(lambda: readers.read_air(semicolons, ZONE, 90), "air.csv", "semicolons")
        self.refused(lambda: readers.read_air(self.dir / "absent.csv", ZONE, 90), "absent.csv")


# ------------------------------------------------------------------------------------------------------------------ weather station
WEATHER_HEAD = "time,station,tl,tl_flag,rf,cglo,so,ffam,ff,p"
WEATHER_KEYS = {"tl_c", "tl_flag", "rf_pct", "cglo_wm2", "so_s", "ffam_ms", "ff_ms", "p_hpa"}


class WeatherTests(Folder):
    def test_the_columns_blank_cells_and_the_time_without_seconds(self):
        path = self.write("station.csv", "\ufeff" + WEATHER_HEAD + "\n"
                          "2031-06-03T08:00+00:00,7,21.5,20,55,500,600,1.5,3.5,990.5\n"
                          "2031-06-03T10:10+02:00,7,,,,,,,,\n"
                          "2031-06-03T08:20:00Z,7.0,-3.5,12.0,,,,,,\n")
        data = readers.read_weather([path])
        self.assertIsInstance(data, WeatherData)
        self.assertEqual(list(data.stations), [7])
        labels = data.stations[7]
        self.assertEqual(list(labels), [utc(2031, 6, 3, 8, 0), utc(2031, 6, 3, 8, 10), utc(2031, 6, 3, 8, 20)])
        first, blank, third = labels.values()
        self.assertEqual(first, {"tl_c": 21.5, "tl_flag": 20, "rf_pct": 55.0, "cglo_wm2": 500.0, "so_s": 600.0, "ffam_ms": 1.5, "ff_ms": 3.5,
                                 "p_hpa": 990.5})
        self.assertIs(type(first["tl_flag"]), int)
        self.assertEqual(blank, dict.fromkeys(WEATHER_KEYS))
        self.assertEqual((third["tl_c"], third["tl_flag"], third["rf_pct"]), (-3.5, 12, None))

    def test_missing_columns_are_none(self):
        path = self.write("small.csv", "station,tl,time,other\n7,20,2031-06-03T08:00+00:00,x\n")
        values = readers.read_weather(path).stations[7][utc(2031, 6, 3, 8, 0)]
        self.assertEqual(values, {**dict.fromkeys(WEATHER_KEYS), "tl_c": 20.0})

    def test_a_repeated_station_and_time_keeps_the_first(self):
        one = self.write("one.csv", "time,station,tl\n2031-06-03T08:00+00:00,7,1\n2031-06-03T08:00+00:00,7,2\n2031-06-03T10:00+02:00,7,3\n"
                                    "2031-06-03T08:00+00:00,9,4\n")
        two = self.write("two.csv", "time,station,tl\n2031-06-03T08:00+00:00,7,5\n2031-06-03T07:50+00:00,7,6\n")
        data = readers.read_weather([one, two])
        eight = utc(2031, 6, 3, 8, 0)
        self.assertEqual(list(data.stations), [7, 9])
        self.assertEqual([(t, v["tl_c"]) for t, v in data.stations[7].items()], [(eight - 600, 6.0), (eight, 1.0)])
        self.assertEqual(data.stations[9][eight]["tl_c"], 4.0)
        self.assertEqual(readers.read_weather([two, one]).stations[7][eight]["tl_c"], 5.0)

    def test_no_files_is_empty(self):
        self.assertEqual(readers.read_weather([]), WeatherData())

    def test_files_that_are_not_usable(self):
        good = self.write("good.csv", "time,station,tl\n2031-06-03T08:00+00:00,7,1\n")
        row = "2031-06-03T08:00+00:00"
        cases = {"no time": (f"when,station,tl\n{row},7,1\n", "time"), "no temperature column": (f"time,station,rf\n{row},7,1\n", "tl"),
                 "no station": (f"time,tl\n{row},1\n", "station"), "no temperature at all": (f"time,station,tl,rf\n{row},7,,50\n", "air temperature"),
                 "heading only": ("time,station,tl\n", "air temperature"), "blank station": (f"time,station,tl\n{row},,1\n", "station number"),
                 "half station": (f"time,station,tl\n{row},7.5,1\n", "whole number"),
                 "no zone": ("time,station,tl\n2031-06-03T08:00,7,1\n", "time"), "bad time": ("time,station,tl\nnoon,7,1\n", "line 2"),
                 "bad value": (f"time,station,tl\n{row},7,warm\n", "not a number"), "bad flag": (f"time,station,tl,tl_flag\n{row},7,1,2.5\n", "whole"),
                 "short row": (f"time,station,tl\n{row},7\n", "line 2"), "empty": ("", "empty")}
        for label, (content, word) in cases.items():
            with self.subTest(label=label):
                path = self.write("klima.csv", content)
                self.refused(lambda: readers.read_weather([good, path]), "klima.csv", word)
        self.refused(lambda: readers.read_weather([self.dir / "absent.csv"]), "absent.csv")

    def test_a_table_that_is_far_too_large(self):
        path = self.dir / "large.csv"
        with open(path, "wb") as f:
            f.truncate(readers.MAX_TABLE_BYTES + 1)
        self.refused(lambda: readers.read_weather(path), "large.csv", "100 MB")


# ------------------------------------------------------------------------------------------------------------------ rules of the module
class ModuleRules(WristBase):
    def test_no_qt_no_numpy_and_plain_text(self):
        source = (ROOT / "gazewake_qt" / "study_readers.py").read_bytes()
        self.assertTrue(source.isascii())
        self.assertNotIn(b"\r", source)
        self.assertNotIn(b"QtNetwork", source)
        names = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names.add(node.module.split(".")[0])
        self.assertEqual({n for n in names if n not in sys.stdlib_module_names}, {"gazewake"})

    def test_reading_writes_nothing(self):
        self.heart([(0, 70, 0, 100)])
        self.write("t.gpx", gpx([point(MINUTE_0 + "00Z")]))
        with zipfile.ZipFile(self.dir / "e.zip", "w") as zf:
            zf.writestr("info.json", json.dumps({"start_time": BASE * NS, "duration": NS, "recording_id": str(uuid.UUID(int=5))}))
        self.write("a.csv", "Date (UTC+02:00),AQS,PM2.5,Temperature,CO2,Charging,Status Flags\n2031-06-03 10:00,1,1,1,1,no,0\n")
        self.write("w.csv", "time,station,tl\n2031-06-03T08:00+00:00,7,1\n")
        before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.dir.iterdir()}
        readers.read_wrist(self.dir, -60)
        readers.read_gps(self.dir / "t.gpx")
        self.assertEqual(readers.read_eye_info(self.dir / "e.zip").recording_id, str(uuid.UUID(int=5)))
        readers.read_air(self.dir / "a.csv", ZONE, 90)
        readers.read_weather(self.dir / "w.csv")
        self.assertEqual({p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.dir.iterdir()}, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
