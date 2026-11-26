"""The scan of a study folder (gazewake_qt/study_scan.py) and its checks (study_checks.py): every finding appears when it should and not otherwise, nothing is
written into the folder, and the reading can be cancelled. All data are made up while the tests run (study_synthetic.py).

    python -I -B -X utf8 tests/test_study_scan.py
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _folder in (str(ROOT), str(ROOT / "tests")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import study_synthetic as ss  # noqa: E402
from gazewake_qt import study_checks as checks  # noqa: E402
from gazewake_qt import study_corrections, study_scan  # noqa: E402
from gazewake_qt.study_model import SOURCES, AirData, Correction, GpsData, Span, StudyError, StudySettings, WristData  # noqa: E402

D1, D2 = "2031-03-04", "2031-03-05"
LAT0, LON0 = ss.synthetic.LAT0, ss.synthetic.LON0
METRES_PER_DEGREE = 111_195.0
READERS = ("read_eye_info", "read_gps", "read_wrist", "read_air", "read_weather")


def at(clock: str, day: str = D1) -> int:
    return ss.local_s(day, clock)


def first_person(options: dict):
    return ss.Person(**{"folder": "P01", "start": "10:00", **options})


def two(**p01) -> list:
    """One day with two participants: P01, who may be broken, and P02, who is always in order."""
    return [ss.Day(ss.DAY1, [first_person(p01), ss.Person("P02", "13:30")])]


def day_of(day_options: dict | None = None, **p01) -> list:
    return [ss.Day(ss.DAY1, [first_person(p01)], **(day_options or {}))]


def findings(info) -> set:
    """{(participant, code, source, suggestion)} of all participants."""
    return {(p.pid, f.code, f.source, f.suggestion_s) for p in info.participants for f in p.findings}


def study_codes(info) -> list:
    return sorted(f.code for f in info.findings)


def not_ok(info) -> dict:
    return {(p.pid, name): s.status for p in info.participants for name, s in p.sources.items() if s.status != "ok"}


def one(info, pid: str, day: str | None = None):
    found = [p for p in info.participants if p.pid == pid and (day is None or p.day == day)]
    assert len(found) == 1, found
    return found[0]


def finding(participant, code: str):
    found = [f for f in participant.findings if f.code == code]
    assert len(found) == 1, (code, participant.findings)
    return found[0]


class StudyCase(unittest.TestCase):
    """A temporary folder with the study some levels down (the search for an older program's files looks a few folders upwards: it stays inside)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gazewake-study-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.root = self.tmp / "x" / "y" / "z" / "study"
        self.root.mkdir(parents=True)

    def fresh(self) -> Path:
        """Another empty study folder in the same temporary folder."""
        self._number = getattr(self, "_number", 0) + 1
        self.root = self.tmp / f"x{self._number}" / "y" / "z" / "study"
        self.root.mkdir(parents=True)
        return self.root

    def build(self, days=None, **options):
        return ss.build_study(self.root, days, **options)

    def scan(self, folder=None, **options):
        """scan_study, with the proof that nothing in the whole temporary folder was created, removed or changed."""
        before = ss.snapshot(self.tmp)
        try:
            return study_scan.scan_study(self.root if folder is None else folder, **options)
        finally:
            after = ss.snapshot(self.tmp)
            self.assertEqual(sorted(after), sorted(before), "files or folders appeared or vanished")
            self.assertEqual(after, before, "a file or folder was changed")

    def write(self, relative: str, data="x\n", base: Path | None = None) -> Path:
        path = (self.root if base is None else base) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path


# ---------------------------------------------------------------------------------------------------------------------------------- the good study
class GoodStudy(StudyCase):
    def test_every_participant_is_in_order_and_nothing_is_reported(self):
        built = self.build()
        info = self.scan()
        self.assertEqual([(p.pid, p.day) for p in info.participants], [("P01", D1), ("P02", D1), ("P03", D2)])
        self.assertEqual(findings(info), set())
        self.assertEqual(info.findings, [])
        self.assertEqual(not_ok(info), {})
        self.assertEqual({p.status for p in info.participants}, {"ok"})
        self.assertEqual((info.root, info.data_folder), (str(self.root), str(built.data)))
        self.assertEqual(info.settings, StudySettings())
        self.assertIsNone(info.database_path)

    def test_spans_walk_files_and_details_are_exact(self):
        built = self.build()
        info = self.scan()
        for participant in info.participants:
            truth = built.person(participant.pid)
            day_start, day_end = at("00:00", truth.day), at("00:00", truth.day) + 86400
            self.assertEqual(tuple(participant.sources), SOURCES)
            self.assertEqual([participant.sources[s].source for s in SOURCES], list(SOURCES))
            self.assertEqual(participant.folder, str(truth.folder))
            self.assertEqual((participant.zip_path, participant.gpx_path), (str(truth.zip_path), str(truth.gpx_path)))
            self.assertEqual(participant.walk, Span(truth.start_s, truth.end_s, "walk"))
            spans = {s: participant.sources[s].spans for s in SOURCES}
            self.assertEqual(spans["eye"], [Span(*truth.eye)])
            self.assertEqual(spans["gps"], [Span(truth.start_s, truth.end_s)])
            self.assertEqual(spans["wrist"], [Span(*truth.wrist, "data"), Span(*truth.wrist, "worn")])
            self.assertEqual(spans["air"], [Span(at("06:00", truth.day), at("18:00", truth.day))])
            self.assertEqual(spans["weather"], [Span(day_start, day_end)])
            files = {s: participant.sources[s].files for s in SOURCES}
            self.assertEqual((files["eye"], files["gps"]), ([str(truth.zip_path)], [str(truth.gpx_path)]))
            self.assertEqual(sorted(files["wrist"]), sorted(str(p) for p in truth.wrist_files))
            self.assertEqual((files["air"], files["weather"]), ([str(built.air[truth.day])], [str(built.weather)]))
        p01 = one(info, "P01")
        self.assertEqual({s: p01.sources[s].detail for s in SOURCES}, {
            "eye": "Recorded 10:00 to 10:13 (13 min).",
            "gps": "Recorded 10:00 to 10:14 (14 min).",
            "wrist": "Heart rate for 75 min and worn on the wrist for 75 min, from 09:30 to 10:45.",
            "air": "Measured 06:00 to 18:00 (12 h).",
            "weather": "Values for 00:00 to 24:00 (24 h)."})

    def test_the_chosen_folder_may_be_the_data_folder_itself(self):
        self.build(data_folder="")
        info = self.scan()
        self.assertEqual(info.data_folder, info.root)
        self.assertEqual((len(info.participants), findings(info), info.findings), (3, set(), []))

    def test_a_made_up_full_export_is_read_like_the_small_one(self):
        built = self.build([ss.Day(ss.DAY1, [ss.Person("P01", walk_min=3)])], full_zip=True)
        info = self.scan()
        self.assertEqual(findings(info), set())
        eye = one(info, "P01").sources["eye"]
        self.assertEqual((eye.status, eye.spans), ("ok", [Span(*built.person("P01").eye)]))

    def test_the_folder_may_be_given_as_text_or_as_a_path(self):
        self.build(day_of())
        self.assertEqual(self.scan(str(self.root)).root, self.scan(self.root).root)


# ---------------------------------------------------------------------------------------------------------------------------------- break it
EYE_OFF = lambda pid, hours: {(pid, "EYE_NO_OVERLAP", "eye", hours * 3600), (pid, "GPS_SHIFT", "gps", -hours * 3600)}  # noqa: E731

# name -> (days, expected participant findings, expected sources that are not "ok")
CASES = {
    "good": (two(), set(), {}),
    "eye 2 h late": (two(eye_shift_s=7200), EYE_OFF("P01", -2), {("P01", "eye"): "problem", ("P01", "gps"): "check"}),
    "eye 1 h early": (two(eye_shift_s=-3600), EYE_OFF("P01", 1), {("P01", "eye"): "problem", ("P01", "gps"): "check"}),
    "eye 14 h late": (two(eye_shift_s=14 * 3600), EYE_OFF("P01", -14), {("P01", "eye"): "problem", ("P01", "gps"): "check"}),
    "eye 15 h late": (two(eye_shift_s=15 * 3600), {("P01", "EYE_NO_OVERLAP", "eye", None)}, {("P01", "eye"): "problem"}),
    "eye a day late": (two(eye_shift_s=86400), {("P01", "EYE_NO_OVERLAP", "eye", None)}, {("P01", "eye"): "problem"}),
    "eye 10 min late": (two(eye_shift_s=600), {("P01", "EYE_LITTLE_OVERLAP", "eye", None)}, {("P01", "eye"): "check"}),
    "eye 5 min late": (two(eye_shift_s=300), set(), {}),
    # the GPS file is the wrong one: what is compared with the walk then looks shifted too, and every suggestion says "may"
    # (the air sensor's clock fits the other walk of the day, so for P01 it is not blamed)
    "gps 2 h late": (two(gps_shift_s=7200), EYE_OFF("P01", 2) | {("P01", "WRIST_LITTLE", "wrist", 7200), ("P01", "AIR_ELSEWHERE", "air", None)},
                     {("P01", "eye"): "problem", ("P01", "gps"): "check", ("P01", "wrist"): "check", ("P01", "air"): "check"}),
    "band 2 h late": (two(wrist_shift_s=7200), {("P01", "WRIST_LITTLE", "wrist", -7200)}, {("P01", "wrist"): "check"}),
    "band 2 h early": (two(wrist_shift_s=-7200), {("P01", "WRIST_LITTLE", "wrist", 7200)}, {("P01", "wrist"): "check"}),
    "band not worn": (two(wrist="not_worn"), {("P01", "WRIST_LITTLE", "wrist", None)}, {("P01", "wrist"): "check"}),
    "band without heart rate": (two(wrist="no_heart"), {("P01", "WRIST_LITTLE", "wrist", None)}, {("P01", "wrist"): "check"}),
    "no band": (two(wrist="none"), {("P01", "WRIST_MISSING", "wrist", None)}, {("P01", "wrist"): "missing"}),
    "no eye": (two(eye=False), {("P01", "EYE_MISSING", "eye", None)}, {("P01", "eye"): "missing"}),
    "no gps": (two(gps=False, wrist_shift_s=7200, eye_shift_s=7200), {("P01", "GPS_MISSING", "gps", None)}, {("P01", "gps"): "missing"}),
    "short gps gap": (two(walk_min=25, gps_gaps=((300, 500),)), {("P01", "GPS_GAP", "gps", None)}, {}),
    "long gps gap": (two(walk_min=25, gps_gaps=((300, 1000),)), {("P01", "GPS_GAP", "gps", None)}, {("P01", "gps"): "problem"}),
    "two exports": (two(two_zips=True), {("P01", "EYE_TWO_FILES", "eye", None)}, {("P01", "eye"): "problem"}),
    "two tracks": (two(two_gpx=True, wrist_shift_s=7200), {("P01", "GPS_TWO_FILES", "gps", None)}, {("P01", "gps"): "problem"}),
    "two heart rate files": (two(two_streams=True), {("P01", "WRIST_TWO_FILES", "wrist", None)}, {("P01", "wrist"): "problem"}),
    "other folder names": (two(folder="p1", eye_folder="Eye_Tracker", gps_folder="gps data", wrist_folder="Embrace-Plus"),
                           {("P01", "NAME_CHANGED", None, None)}, {}),
    "yet other folder names": (two(eye_folder="Neon export", gps_folder="G_P-S", wrist_folder="EMPATICA avro"), set(), {}),
    "files in the participant folder": (two(eye_folder=None, gps_folder=None, wrist_folder=None), set(), {}),
    "band folder with an unknown name": (two(wrist_folder="Wristband"), {("P01", "WRIST_MISSING", "wrist", None)}, {("P01", "wrist"): "missing"}),
    "no air file": (day_of({"air": None}), {("P01", "AIR_MISSING", "air", None)}, {("P01", "air"): "missing"}),
    "two air files": (day_of({"two_air": True}), {("P01", "AIR_TWO_FILES", "air", None)}, {("P01", "air"): "problem"}),
    "air file in the day folder": (day_of({"air_folder": None}), set(), {}),
    "air folder with another name": (day_of({"air_folder": "Atmo tube PRO"}), set(), {}),
    "air file one folder deeper": (day_of({"air_folder": "Atmotube/export"}), set(), {}),
    "air clock 2 h late": (day_of({"air_clock_error_s": 7200}), {("P01", "AIR_CLOCK", "air", -7200)}, {("P01", "air"): "check"}),
    "air clock 1 h early": (day_of({"air_clock_error_s": -3600}), {("P01", "AIR_CLOCK", "air", 3600)}, {("P01", "air"): "check"}),
    "air clock wrong but no positions": (day_of({"air_clock_error_s": 7200, "air_positions": False}), set(), {}),
    "air without positions": (day_of({"air_positions": False}), set(), {}),
    "air clock 2 h late, two walks": ([ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30")], air_clock_error_s=7200)],
                                      {("P01", "AIR_CLOCK", "air", -7200), ("P02", "AIR_CLOCK", "air", -7200)},
                                      {("P01", "air"): "check", ("P02", "air"): "check"}),
    # only rows around the walk: the coverage shows that something is wrong, the positions say by how much
    "short air file with a wrong clock": (day_of({"air_hours": ("09:30", "10:30"), "air_clock_error_s": 7200}),
                                          {("P01", "AIR_LITTLE", "air", None), ("P01", "AIR_CLOCK", "air", -7200)}, {("P01", "air"): "check"}),
    "short air file with a wrong clock, no positions": (day_of({"air_hours": ("09:30", "10:30"), "air_clock_error_s": 7200, "air_positions": False}),
                                                        {("P01", "AIR_LITTLE", "air", -7200)}, {("P01", "air"): "check"}),
    "air file of the afternoon": (day_of({"air_hours": ("10:05", "10:09")}), {("P01", "AIR_LITTLE", "air", None)}, {("P01", "air"): "check"}),
    # a hole in a whole-day file: rows an hour away are no reason to suggest a shift, because their positions do not fit
    "air rows left out around the walk": (day_of({"air_without": (("09:50", "10:20"),)}), {("P01", "AIR_LITTLE", "air", None)}, {("P01", "air"): "check"}),
    "eye wrong, band wrong": (two(eye_shift_s=3600, wrist_shift_s=-7200), EYE_OFF("P01", -1) | {("P01", "WRIST_LITTLE", "wrist", 7200)},
                              {("P01", "eye"): "problem", ("P01", "gps"): "check", ("P01", "wrist"): "check"}),
}


class BrokenStudies(StudyCase):
    maxDiff = None

    def test_each_fault_gives_exactly_its_findings(self):
        for name, (days, expected, states) in CASES.items():
            with self.subTest(name):
                self.fresh()
                self.build(days)
                info = self.scan()
                self.assertEqual(findings(info), expected)
                self.assertEqual(not_ok(info), states)
                self.assertEqual(info.findings, [])
                for p in info.participants:
                    severities = {f.severity for f in p.findings}
                    wanted = "problem" if "problem" in severities or "problem" in {s.status for s in p.sources.values()} else (
                        "check" if "check" in severities or "missing" in {s.status for s in p.sources.values()} else "ok")
                    self.assertEqual(p.status, wanted)
                    self.assertEqual(len(p.findings), len({(f.code, f.source, f.severity, f.text) for f in p.findings}), "a finding is there twice")

    def test_severities_are_the_specified_ones(self):
        expected = {"EYE_MISSING": "check", "GPS_MISSING": "problem", "WRIST_MISSING": "check", "AIR_MISSING": "check", "WEATHER_MISSING": "check",
                    "EYE_NO_OVERLAP": "problem", "EYE_LITTLE_OVERLAP": "check", "GPS_SHIFT": "check", "WRIST_LITTLE": "check", "AIR_LITTLE": "check",
                    "AIR_CLOCK": "check", "AIR_ELSEWHERE": "check", "EYE_TWO_FILES": "problem", "GPS_TWO_FILES": "problem", "WRIST_TWO_FILES": "problem", "AIR_TWO_FILES": "problem",
                    "NAME_CHANGED": "note"}
        seen = {}
        for name, (days, _expected, _states) in CASES.items():
            self.fresh()
            self.build(days, weather=name != "good")
            for p in self.scan().participants:
                for f in p.findings:
                    seen.setdefault(f.code, set()).add(f.severity)
        gaps = seen.pop("GPS_GAP")
        self.assertEqual(gaps, {"note", "problem"})
        self.fresh()
        self.build(two(), weather=False)
        seen.setdefault("WEATHER_MISSING", set()).update(f.severity for p in self.scan().participants for f in p.findings)
        self.assertEqual(seen, {code: {severity} for code, severity in expected.items()})

    def test_the_words_about_the_band(self):
        for options, worn_words in (({"wrist": "not_worn"}, True), ({"wrist": "no_heart"}, False)):
            self.fresh()
            self.build(day_of(**options))
            p = one(self.scan(), "P01")
            text = finding(p, "WRIST_LITTLE").text
            self.assertIn("only 0 of the 15 minutes", text)
            self.assertEqual("may not have been worn" in text, worn_words, text)
            self.assertNotIn("shifted", text)
        self.fresh()
        self.build(day_of(wrist="not_worn"))
        p = one(self.scan(), "P01")
        self.assertEqual(p.sources["wrist"].spans, [])
        self.assertEqual(p.sources["wrist"].detail, "The wristband tables hold no heart rate and no time worn on the wrist.")

    def test_a_shift_is_a_suggestion_and_nothing_else_changes(self):
        built = self.build(day_of(wrist_shift_s=7200, eye_shift_s=3600))
        p = one(self.scan(), "P01")
        truth = built.person("P01")
        self.assertEqual(p.sources["wrist"].spans, [Span(*truth.wrist, "data"), Span(*truth.wrist, "worn")])
        self.assertEqual(p.sources["eye"].spans, [Span(*truth.eye)])
        self.assertIn("may be shifted by about 1 hour: moved 1 hour earlier", finding(p, "EYE_NO_OVERLAP").text)
        self.assertIn("only you can tell", finding(p, "EYE_NO_OVERLAP").text)
        self.assertIn("only you can tell", finding(p, "GPS_SHIFT").text)
        self.assertIn("may be shifted by about 2 hours: moved 2 hours earlier", finding(p, "WRIST_LITTLE").text)

    def test_gps_gaps_say_how_long_and_when(self):
        self.build(day_of(walk_min=25, gps_gaps=((300, 1000),)))
        p = one(self.scan(), "P01")
        gap = finding(p, "GPS_GAP")
        self.assertEqual((gap.severity, gap.text), ("problem", "The GPS track has a gap without any position: 12 min, from 10:04 to 10:16."))
        self.assertEqual(p.sources["gps"].spans, [Span(at("10:00"), at("10:05")), Span(at("10:16:40"), at("10:25") + 1)])
        self.assertEqual(p.sources["gps"].detail, "Recorded 10:00 to 10:25 (25 min), with 1 break of more than 2 minutes.")
        self.assertEqual(p.walk, Span(at("10:00"), at("10:25") + 1, "walk"))

    def test_two_files_or_folders_of_one_kind_are_not_used(self):
        built = self.build(two(two_zips=True, two_gpx=True))
        info = self.scan()
        p = one(info, "P01")
        self.assertEqual((p.zip_path, p.gpx_path, p.walk), (None, None, None))
        self.assertEqual([p.sources[s].files for s in ("eye", "gps")], [[], []])
        self.assertIn("second_310304_P01.zip", finding(p, "EYE_TWO_FILES").text)
        self.assertEqual(p.sources["eye"].detail, finding(p, "EYE_TWO_FILES").text)
        self.assertIsNotNone(one(info, "P02").zip_path)
        for kind, other in (("eye", "Neon"), ("gps", "GPS old"), ("wrist", "Embrace")):
            with self.subTest(kind):
                self.fresh()
                built = self.build(day_of())
                (built.person("P01").folder / other).mkdir()
                suffix = {"eye": "zip", "gps": "gpx"}.get(kind)
                if suffix:                                            # a file directly in the participant folder does not decide it either
                    self.write(f"loose.{suffix}", base=built.person("P01").folder)
                p = one(self.scan(), "P01")
                code = f"{kind.upper()}_TWO_FOLDERS"
                self.assertEqual([(f.code, f.severity, f.source) for f in p.findings], [(code, "problem", kind)])
                self.assertEqual((p.sources[kind].status, p.sources[kind].files, p.sources[kind].spans), ("problem", [], []))
                self.assertIn(other, p.findings[0].text)
                if kind == "eye":
                    self.assertIsNone(p.zip_path)
                if kind == "gps":
                    self.assertEqual((p.gpx_path, p.walk), (None, None))

    def test_a_file_in_the_source_folder_and_one_beside_it_are_two(self):
        built = self.build(day_of())
        folder = built.person("P01").folder
        self.write("another.gpx", base=folder)
        self.assertEqual(findings(self.scan()), {("P01", "GPS_TWO_FILES", "gps", None)})

    def test_how_deep_files_are_looked_for(self):
        for source, suffix, folder in (("eye", "zip", "Eyetracker"), ("gps", "gpx", "GPS")):
            for depth, found in (("a", True), ("a/b", False)):
                with self.subTest(source=source, depth=depth):
                    self.fresh()
                    truth = self.build(day_of()).person("P01")
                    path = truth.zip_path if source == "eye" else truth.gpx_path
                    target = truth.folder / folder / depth / path.name
                    target.parent.mkdir(parents=True)
                    path.rename(target)
                    p = one(self.scan(), "P01")
                    self.assertEqual(p.sources[source].status, "ok" if found else "missing")
                    self.assertEqual(getattr(p, "zip_path" if source == "eye" else "gpx_path"), str(target) if found else None)

    def test_files_that_are_left_out_do_not_count(self):
        truth = self.build(day_of()).person("P01")
        folder = truth.folder
        for name in ("GPS/~$walk.gpx", "GPS/._walk.gpx", "GPS/_old.gpx", "_before/walk.gpx", "Eyetracker/.copy.zip", "_notes.zip",
                     "Empatica/_old/synthetic_2031-03-04_pulse-rate.csv", "GPS/Thumbs.db", "Eyetracker/desktop.ini", "GPS/.DS_Store",
                     "_Eyetracker/other.zip", "GPS/notes.txt", "Empatica/readme.csv"):
            self.write(name, base=folder)
        info = self.scan()
        self.assertEqual((findings(info), info.findings, not_ok(info)), (set(), [], {}))

    def test_a_loose_table_in_the_day_folder_is_the_air_file_only_with_a_date_column(self):
        built = self.build(day_of())
        self.write("310304/notes.csv", "name,value\na,1\n", base=built.data)
        info = self.scan()
        self.assertEqual((findings(info), info.findings, not_ok(info)), (set(), [], {}))
        self.write("310304/extra.csv", '\ufeff"Date (UTC+01:00)",AQS\n', base=built.data)
        info = self.scan()
        self.assertEqual(findings(info), {("P01", "AIR_TWO_FILES", "air", None)})
        self.assertIn("extra.csv", info.participants[0].findings[0].text)

    def test_two_atmotube_folders_with_one_file_each_are_two_files(self):
        built = self.build(day_of())
        data = built.air[D1].read_bytes()
        self.write("310304/atmo/again.csv", data, base=built.data)
        self.assertEqual(findings(self.scan()), {("P01", "AIR_TWO_FILES", "air", None)})

    def test_the_air_spans_are_cut_to_the_day_of_the_participant(self):
        built = self.build(day_of())
        rows = ["Date (UTC+01:00),AQS,PM2.5,Temperature,CO2,Charging,Status Flags"]
        rows += [f"2031-03-03 23:{m:02d}:00,90,5,8,450,no,0" for m in range(58, 60)] + [f"2031-03-04 00:{m:02d}:00,90,5,8,450,no,0" for m in range(0, 2)]
        rows += ["2031-03-04 00:04:00,90,5,8,450,no,0", "2031-03-04 00:07:00,100,,,,no,0", "2031-03-04 00:08:00,90,5,8,450,no,0"]
        built.air[D1].write_text("\n".join(rows) + "\n", encoding="utf-8")
        air = one(self.scan(), "P01").sources["air"]
        # 00:01 -> 00:04 is a step of 180 s (split); the placeholder at 00:07 counts for nothing, so 00:04 -> 00:08 is a split too
        self.assertEqual(air.spans, [Span(at("00:00"), at("00:02")), Span(at("00:04"), at("00:05")), Span(at("00:08"), at("00:09"))])


# ---------------------------------------------------------------------------------------------------------------------------------- numbers and ids
class NumbersAndIds(StudyCase):
    def test_a_renamed_number_gets_a_note(self):
        for name, pid in (("p005", "P05"), ("P5", "P05"), ("p05", "P05"), ("P005", "P05"), ("P0123", "P123")):
            with self.subTest(name):
                self.fresh()
                self.build(day_of(folder=name))
                info = self.scan()
                self.assertEqual(findings(info), {(pid, "NAME_CHANGED", None, None)})
                self.assertEqual(info.participants[0].status, "ok")
                self.assertIn(f'"{name}"', info.participants[0].findings[0].text)

    def test_two_folders_for_one_number_on_one_day(self):
        self.build([ss.Day(ss.DAY1, [ss.Person("P05", "10:00"), ss.Person("P5", "13:30")])])
        info = self.scan()
        self.assertEqual([(p.pid, os.path.basename(p.folder)) for p in info.participants], [("P05", "P05"), ("P05", "P5")])
        self.assertEqual(findings(info), {("P05", "SAME_NUMBER_ONE_DAY", None, None), ("P05", "NAME_CHANGED", None, None)})
        self.assertEqual([p.status for p in info.participants], ["problem", "problem"])
        for p in info.participants:
            self.assertIn("P05, P5", finding(p, "SAME_NUMBER_ONE_DAY").text)
            self.assertIsNotNone(p.walk)

    def test_one_number_on_two_days(self):
        self.build([ss.Day(ss.DAY1, [ss.Person("P01"), ss.Person("P02", "13:30")]), ss.Day(ss.DAY2, [ss.Person("P01")])])
        info = self.scan()
        self.assertEqual([(p.pid, p.day) for p in info.participants], [("P01", D1), ("P01", D2), ("P02", D1)])
        self.assertEqual({(p.pid, p.day, f.code) for p in info.participants for f in p.findings},
                         {("P01", D1, "SAME_NUMBER_TWO_DAYS"), ("P01", D2, "SAME_NUMBER_TWO_DAYS")})
        for p in info.participants[:2]:
            self.assertEqual(p.status, "problem")
            self.assertIn("4 Mar 2031, 5 Mar 2031", p.findings[0].text)

    def test_participants_are_ordered_by_number_then_day(self):
        self.build([ss.Day(ss.DAY1, [ss.Person("P10", "09:00"), ss.Person("P2", "12:00")]), ss.Day(ss.DAY2, [ss.Person("P1", "09:00")])])
        self.assertEqual([(p.pid, p.day) for p in self.scan().participants], [("P01", D2), ("P02", D1), ("P10", D1)])

    def test_the_same_recording_or_band_in_two_participants(self):
        for option, source in (("recording_id", "eye"), ("wrist_id", "wrist")):
            with self.subTest(source):
                self.fresh()
                self.build([ss.Day(ss.DAY1, [ss.Person("P01", **{option: "synthetic-shared"}), ss.Person("P02", "13:30")]),
                            ss.Day(ss.DAY2, [ss.Person("P03", "09:00", **{option: "synthetic-shared"})])])
                info = self.scan()
                self.assertEqual(findings(info), {("P01", "DUPLICATE", source, None), ("P03", "DUPLICATE", source, None)})
                self.assertEqual(not_ok(info), {("P01", source): "problem", ("P03", source): "problem"})
                self.assertIn("P03 (5 Mar 2031)", finding(one(info, "P01"), "DUPLICATE").text)
                self.assertIn("P01 (4 Mar 2031)", finding(one(info, "P03"), "DUPLICATE").text)
                self.assertEqual(finding(one(info, "P01"), "DUPLICATE").severity, "problem")

    def test_missing_ids_are_never_the_same(self):
        self.build([ss.Day(ss.DAY1, [ss.Person("P01", recording_id="", wrist_id=""), ss.Person("P02", "13:30", recording_id="", wrist_id="")])])
        info = self.scan()
        self.assertEqual((findings(info), not_ok(info)), (set(), {}))


# ---------------------------------------------------------------------------------------------------------------------------------- bad files
class BadFiles(StudyCase):
    def assert_unreadable(self, info, pid: str, source: str, name: str, status_of_others: bool = True):
        p = one(info, pid)
        found = finding(p, f"{source.upper()}_UNREADABLE")
        self.assertEqual((found.severity, found.source), ("problem", source))
        self.assertIn(name, found.text)
        self.assertNotIn(str(self.tmp), found.text)
        self.assertEqual((p.sources[source].status, p.sources[source].spans, p.sources[source].detail), ("problem", [], found.text))
        self.assertEqual(p.status, "problem")
        return p

    def test_a_broken_export_track_or_band_table(self):
        built = self.build(two())
        truth = built.person("P01")
        truth.zip_path.write_bytes(b"not a zip at all")
        truth.gpx_path.write_bytes(b"<gpx")
        truth.wrist_files[0].write_bytes(b"timestamp_unix;participant_full_id\n")
        info = self.scan()
        p = self.assert_unreadable(info, "P01", "eye", truth.zip_path.name)
        self.assert_unreadable(info, "P01", "gps", truth.gpx_path.name)
        self.assert_unreadable(info, "P01", "wrist", truth.wrist_files[0].name)
        self.assertEqual(sorted(f.code for f in p.findings), ["EYE_UNREADABLE", "GPS_UNREADABLE", "WRIST_UNREADABLE"])
        self.assertEqual((p.zip_path, p.gpx_path, p.walk), (str(truth.zip_path), str(truth.gpx_path), None))
        self.assertEqual(p.sources["eye"].files, [str(truth.zip_path)])
        self.assertEqual(one(info, "P02").findings, [])

    def test_a_broken_air_file_concerns_every_participant_of_its_day_only(self):
        built = self.build()
        text = built.air[D1].read_text(encoding="utf-8")
        built.air[D1].write_text(text.replace(",", ";"), encoding="utf-8")
        info = self.scan()
        for pid in ("P01", "P02"):
            self.assert_unreadable(info, pid, "air", "air_310304.csv")
        self.assertEqual(findings(info), {("P01", "AIR_UNREADABLE", "air", None), ("P02", "AIR_UNREADABLE", "air", None)})

    def test_a_bad_time_zone_for_the_air_sensor_is_a_finding(self):
        self.build(day_of(), settings={"air_tz": "UTC"})                     # the file says one hour ahead of UTC
        info = self.scan()
        self.assert_unreadable(info, "P01", "air", "air_310304.csv")

    def test_an_unforeseen_error_in_a_reader_is_a_finding(self):
        built = self.build(two())
        good = study_scan.study_readers.read_gps

        def explode(path, *args):
            if "P01" in os.path.basename(path):
                raise RuntimeError("secret " + str(path))
            return good(path, *args)

        with mock.patch.object(study_scan.study_readers, "read_gps", explode):
            info = self.scan()
        p = self.assert_unreadable(info, "P01", "gps", built.person("P01").gpx_path.name)
        text = finding(p, "GPS_UNREADABLE").text
        self.assertIn("RuntimeError", text)
        self.assertNotIn("secret", text)
        self.assertEqual(one(info, "P02").findings, [])

    def test_a_comparison_that_fails_is_a_finding(self):
        self.build(day_of(wrist_shift_s=7200))
        with mock.patch.object(study_scan.checks, "check_walk_sources", side_effect=ZeroDivisionError):
            info = self.scan()
        self.assertEqual(findings(info), {("P01", "CHECK_FAILED", None, None)})
        self.assertEqual(info.participants[0].status, "problem")
        self.assertIn("ZeroDivisionError", info.participants[0].findings[0].text)

    def test_too_little_memory_is_not_hidden(self):
        self.build(day_of())
        with mock.patch.object(study_scan.study_readers, "read_gps", side_effect=MemoryError):
            with self.assertRaises(MemoryError):
                self.scan()

    def test_a_track_without_positions_or_too_short(self):
        for points, words in ((0, "no position at all"), (5, "5 positions over 4 s")):
            with self.subTest(points):
                self.fresh()
                truth = self.build(day_of()).person("P01")
                truth.gpx_path.write_text(ss.gpx_text(truth.points[:points]), encoding="utf-8")
                p = one(self.scan(), "P01")
                self.assertEqual([(f.code, f.severity) for f in p.findings], [("GPS_TOO_SHORT", "problem")])
                self.assertIn(words, p.findings[0].text)
                self.assertEqual((p.walk, p.sources["gps"].status), (None, "problem"))

    def test_one_wrong_time_stamp_in_a_track_does_not_stall_the_reading(self):
        truth = self.build(day_of()).person("P01")
        old = dict(truth.points[0], t_ns=0)
        truth.gpx_path.write_text(ss.gpx_text([old] + truth.points), encoding="utf-8")
        info = self.scan()
        p = one(info, "P01")
        self.assertIn(("GPS_GAP", "problem"), [(f.code, f.severity) for f in p.findings])
        self.assertEqual(p.walk.start_s, 0)


# ---------------------------------------------------------------------------------------------------------------------------------- weather
class Weather(StudyCase):
    def test_no_weather_file(self):
        self.build(two(), weather=False)
        info = self.scan()
        self.assertEqual(findings(info), {("P01", "WEATHER_MISSING", "weather", None), ("P02", "WEATHER_MISSING", "weather", None)})
        self.assertEqual(not_ok(info), {("P01", "weather"): "missing", ("P02", "weather"): "missing"})
        self.assertEqual(info.participants[0].sources["weather"].detail, "No weather file was found.")
        self.assertEqual((info.participants[0].status, info.findings), ("check", []))

    def test_a_file_that_does_not_cover_a_day(self):
        built = self.build()
        built.weather.write_text(ss.weather_csv([ss.DAY1]), encoding="utf-8")
        info = self.scan()
        self.assertEqual(findings(info), {("P03", "WEATHER_MISSING", "weather", None)})
        self.assertEqual(one(info, "P03").sources["weather"].detail, "The weather files hold no values for this day.")
        self.assertEqual(one(info, "P03").sources["weather"].files, [])

    def test_a_value_covers_ten_minutes_and_an_empty_temperature_none(self):
        built = self.build(day_of())
        lines = ["time,station,tl", f"{ss.utc_text(at('10:00'))},1,5.0", f"{ss.utc_text(at('10:10'))},1,", f"{ss.utc_text(at('10:20'))},2,6.0",
                 f"{ss.utc_text(at('10:30'))},1,6.0"]
        built.weather.write_text("\n".join(lines) + "\n", encoding="utf-8")
        weather = one(self.scan(), "P01").sources["weather"]
        self.assertEqual((weather.status, weather.spans), ("ok", [Span(at("10:00"), at("10:10")), Span(at("10:20"), at("10:40"))]))

    def test_the_reference_files_of_the_older_program_are_found(self):
        for place in ("study", "parent"):
            with self.subTest(place):
                self.fresh()
                self.build(day_of(), weather=False, data_folder="")
                base = self.root if place == "study" else self.root.parent
                path = self.write("database/work/reference/klima_a.csv", ss.weather_csv([ss.DAY1]), base=base)
                self.write("database/work/reference/other.csv", "nonsense\n", base=base)
                info = self.scan()
                self.assertEqual((findings(info), info.findings), (set(), []))
                self.assertEqual(info.participants[0].sources["weather"].files, [str(path)])

    def test_the_study_s_own_weather_files_come_first(self):
        built = self.build(day_of(), data_folder="")
        reference = self.write("database/work/reference/klima_a.csv", ss.weather_csv([ss.DAY1]))
        self.assertEqual(one(self.scan(), "P01").sources["weather"].files, [str(built.weather), str(reference)])

    def test_a_broken_file_beside_a_good_one_is_said_for_the_study_only(self):
        self.build(day_of())
        self.write("_gazewake/weather/broken.csv", "a,b\n1,2\n")
        info = self.scan()
        self.assertEqual(findings(info), set())
        self.assertEqual([(f.code, f.severity, f.source) for f in info.findings], [("WEATHER_UNREADABLE", "problem", "weather")])
        self.assertIn("broken.csv", info.findings[0].text)

    def test_only_a_broken_file(self):
        built = self.build(day_of())
        built.weather.write_text("a,b\n1,2\n", encoding="utf-8")
        info = self.scan()
        self.assertEqual(findings(info), {("P01", "WEATHER_UNREADABLE", "weather", None)})
        self.assertEqual(not_ok(info), {("P01", "weather"): "problem"})
        self.assertEqual(study_codes(info), ["WEATHER_UNREADABLE"])


# ---------------------------------------------------------------------------------------------------------------------------------- the layout
class Layout(StudyCase):
    def day_folders(self, *places):
        for place in places:
            (self.root / place / ss.DAY1 / "P01").mkdir(parents=True)

    def test_the_data_folder_may_lie_up_to_two_levels_below(self):
        for place in ("", "data", "a/data"):
            with self.subTest(place):
                self.fresh()
                self.day_folders(place)
                self.assertEqual(study_scan.find_data_folder(self.root), str(self.root / place) if place else str(self.root))

    def test_three_levels_below_is_too_deep(self):
        self.day_folders("a/b/c")
        with self.assertRaises(StudyError) as caught:
            self.scan()
        self.assertIn("six digits", str(caught.exception))
        self.assertIn("two folders below", str(caught.exception))

    def test_the_chosen_folder_wins_over_folders_below_it(self):
        self.day_folders("", "Study_Data")
        self.assertEqual(study_scan.find_data_folder(self.root), str(self.root))

    def test_a_name_that_ends_in_data_decides(self):
        for name in ("Study_Data", "walk data", "DATA", "SecondRound-Data"):
            with self.subTest(name):
                self.fresh()
                self.day_folders("Archive", "database", f"x/{name}")
                self.assertEqual(self.scan().data_folder, str(self.root / "x" / name))

    def test_several_candidates_are_named(self):
        for places in (("Alpha", "x/Beta"), ("one/Study_Data", "two/Other_Data"), ("Alpha", "Beta", "one/Data", "two/Data")):
            with self.subTest(places):
                self.fresh()
                self.day_folders(*places)
                with self.assertRaises(StudyError) as caught:
                    self.scan()
                for place in places:
                    self.assertIn(os.path.normpath(place), str(caught.exception))
                self.assertNotIn(str(self.tmp), str(caught.exception))

    def test_nothing_to_find(self):
        with self.assertRaises(StudyError):
            self.scan()
        self.day_folders("_old", ".hidden", "~$x", "a/_b")
        (self.root / "_310304").mkdir()
        (self.root / "31030").mkdir()
        (self.root / "3103040").mkdir()
        with self.assertRaises(StudyError):
            self.scan()

    def test_a_folder_that_cannot_be_used(self):
        self.write("file.txt")
        for bad in (self.root / "nothing", self.root / "file.txt", "", "   ", None, 5, "bad\0name"):
            with self.subTest(bad=bad), self.assertRaises(StudyError):
                study_scan.scan_study(bad)

    def test_a_network_folder_is_refused_before_the_file_system_is_asked(self):
        for path in (r"\\server\share\study", "//server/share/study", "\\\\?\\UNC\\server\\share"):
            with self.subTest(path), mock.patch("os.path.isdir", side_effect=AssertionError), mock.patch("os.scandir", side_effect=AssertionError), \
                    mock.patch("os.stat", side_effect=AssertionError), mock.patch("os.lstat", side_effect=AssertionError):
                with self.assertRaises(StudyError) as caught:
                    study_scan.scan_study(path)
                self.assertIn("network", str(caught.exception))
                self.assertNotIn("server", str(caught.exception))

    def test_name_rules(self):
        for name, day in {"310304": "2031-03-04", "200101": "2020-01-01", "351231": "2035-12-31", "280229": "2028-02-29", "191231": None, "360101": None,
                          "310230": None, "311301": None, "310000": None, "31030": None, "3103040": None, "31030a": None, "31-03-04": None,
                          "\uff13\uff11\uff10\uff13\uff10\uff14": None}.items():
            self.assertEqual(study_scan.day_of_folder(name), day, name)
        for name, pid in {"P1": "P01", "p01": "P01", "P001": "P01", "P12": "P12", "P123": "P123", "P0": "P00", "P": None, "P 1": None, "P1a": None,
                          "Q1": None, "P-1": None, "participant1": None}.items():
            self.assertEqual(study_scan.participant_of_folder(name), pid, name)
        for name, source in {"GPS": "gps", "gps_old": "gps", "G P S": "gps", "Empatica": "wrist", "embrace plus": "wrist", "E-mbrace": "wrist",
                             "Eyetracker": "eye", "Eye Tracker": "eye", "eye": "eye", "Neon": "eye", "NEON_export": "eye", "Wristband": None,
                             "My GPS": None, "Atmotube": None, "P01": None}.items():
            self.assertEqual(study_scan.source_of_folder(name), source, name)
        for name, air in {"Atmotube": True, "atmo": True, "ATMO_TUBE 2": True, "At-mo": True, "Air": False, "my atmo": False}.items():
            self.assertEqual(study_scan.is_air_folder(name), air, name)
        for name, out in {"_x": True, ".x": True, "~$x.csv": True, "Thumbs.db": True, "DESKTOP.INI": True, ".DS_Store": True, "x_": False,
                          "thumbs.dbx": False, "a.csv": False}.items():
            self.assertEqual(study_scan.is_left_out(name), out, name)

    def test_folders_with_data_that_are_not_used_are_named(self):
        built = self.build(day_of())
        self.write("notes/table.csv", base=built.data)
        self.write("310230/walk.gpx", base=built.data)
        self.write("310304/extra/a/b/export.ZIP", base=built.data)
        info = self.scan()
        self.assertEqual(findings(info), set())
        self.assertEqual(study_codes(info), ["FOLDER_LEFT_OUT"] * 3)
        self.assertEqual({f.severity for f in info.findings}, {"check"})
        texts = " | ".join(f.text for f in info.findings)
        for words in ('"notes"', '"310230"', '"extra" in the day folder 310304'):
            self.assertIn(words, texts)

    def test_folders_without_data_and_left_out_folders_say_nothing(self):
        built = self.build(day_of(), data_folder="")
        for name in ("empty/readme.txt", "_trash/a.gpx", "310304/notes/note.txt", "310304/_old/a.zip", "310304/.cache/a.csv",
                     "database/work/reference/klima_a.csv", "database/work/other.csv", "_gazewake/export/table.csv"):
            self.write(name, ss.weather_csv([ss.DAY1]) if "klima" in name else "x\n", base=built.data)
        (built.data / "310305").mkdir()
        info = self.scan()
        self.assertEqual((findings(info), info.findings, not_ok(info)), (set(), [], {}))

    def test_a_folder_called_database_that_is_not_one_is_named(self):
        built = self.build(day_of())
        self.write("database/table.csv", base=built.data)
        self.assertEqual(study_codes(self.scan()), ["FOLDER_LEFT_OUT"])

    def test_a_study_with_day_folders_but_no_participants(self):
        self.day_folders("")
        (self.root / ss.DAY1 / "P01").rmdir()
        info = self.scan()
        self.assertEqual((info.participants, info.findings), ([], []))

    def test_an_empty_participant_folder(self):
        self.day_folders("")
        info = self.scan()
        self.assertEqual(findings(info), {("P01", f"{s.upper()}_MISSING", s, None) for s in SOURCES})
        p = info.participants[0]
        self.assertEqual({s.status for s in p.sources.values()}, {"missing"})
        self.assertEqual((p.status, p.walk, p.zip_path, p.gpx_path), ("problem", None, None, None))
        self.assertTrue(all(s.detail and not s.files and not s.spans for s in p.sources.values()))

    def test_a_participant_folder_that_cannot_be_read(self):
        built = self.build(two())
        locked = str(built.person("P01").folder)
        good = os.scandir

        def scandir(path):
            if os.fspath(path) == locked:
                raise PermissionError("no")
            return good(path)

        with mock.patch.object(study_scan.os, "scandir", scandir):
            before = study_scan.scan_study(self.root)
        p = one(before, "P01")
        self.assertEqual({s: p.sources[s].status for s in ("eye", "gps", "wrist")}, {"eye": "problem", "gps": "problem", "wrist": "problem"})
        self.assertEqual(sorted(f.code for f in p.findings), ["EYE_UNREADABLE", "GPS_UNREADABLE", "WRIST_UNREADABLE"])
        self.assertEqual(study_codes(before), ["FOLDER_UNREADABLE"])
        self.assertEqual(one(before, "P02").findings, [])


class Links(StudyCase):
    def junction(self, target: Path, link: Path) -> None:
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, AttributeError, OSError) as e:
            self.skipTest(f"junctions cannot be made here ({type(e).__name__})")
        self.addCleanup(os.rmdir, link)                      # removes the junction only, before the temporary folder is cleared

    def test_junctions_are_not_followed(self):
        built = self.build(day_of(gps=False))
        outside = self.tmp / "outside"
        elsewhere = ss.build_study(outside, [ss.Day(ss.DAY1, [ss.Person("P09")])], data_folder="", weather=False)
        self.junction(elsewhere.person("P09").folder, built.data / ss.DAY1 / "P09")           # a participant
        self.junction(elsewhere.person("P09").gpx_path.parent, built.person("P01").folder / "GPS")   # a source folder
        self.junction(outside / ss.DAY1, built.data / "310305")                               # a day
        info = self.scan()
        self.assertEqual([(p.pid, p.day) for p in info.participants], [("P01", D1)])
        self.assertEqual(findings(info), {("P01", "GPS_MISSING", "gps", None)})
        self.assertEqual([(f.code, f.severity) for f in info.findings], [("LINK_LEFT_OUT", "note")])
        for name in ("310305", "GPS", "P09"):
            self.assertIn(name, info.findings[0].text)

    def test_a_linked_settings_folder_is_refused(self):
        self.build(day_of(), weather=False)
        outside = self.tmp / "outside"
        self.write("settings.json", "{}", base=outside)
        self.junction(outside, self.root / "_gazewake")
        with self.assertRaises(StudyError) as caught:
            self.scan()
        self.assertIn("link", str(caught.exception))

    def test_file_links_are_not_followed(self):
        built = self.build(day_of())
        truth = built.person("P01")
        outside = self.tmp / "outside.gpx"
        truth.gpx_path.rename(outside)
        try:
            os.symlink(outside, truth.gpx_path)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"symbolic links cannot be made here ({type(e).__name__})")
        info = self.scan()
        self.assertEqual(findings(info), {("P01", "GPS_MISSING", "gps", None)})
        self.assertEqual(study_codes(info), ["LINK_LEFT_OUT"])


# ---------------------------------------------------------------------------------------------------------------------------------- settings and database
class Settings(StudyCase):
    FULL = {"local_tz": "Europe/Berlin", "air_tz": "UTC", "pad_min": 9, "wrist_label_offset_s": -30, "air_warmup_min": 7, "weather_stations": [3, 4],
            "weather_primary": 4}
    OLDER = {"local_tz": "Europe/Berlin", "atmotube_tz": "UTC", "pad_min": 9, "empatica_label_offset_s": -30, "atmotube_warmup_min": 7,
             "reference_stations": [3, "4"], "reference_primary_station": 4}
    READ = StudySettings("Europe/Berlin", "UTC", 9, -30, 7, (3, 4), 4)

    def setUp(self):
        super().setUp()
        self.data = self.root / ss.DATA_NAME
        self.data.mkdir()

    def load(self):
        return study_scan.load_settings(self.root, self.data)

    def own(self, value):
        self.write("_gazewake/settings.json", value if isinstance(value, (str, bytes)) else json.dumps(value))

    def older(self, value, base=None):
        return self.write("database/config/settings.json", value if isinstance(value, str) else json.dumps(value), base=base)

    def test_the_defaults(self):
        self.assertEqual(self.load(), StudySettings())

    def test_the_study_s_own_file(self):
        self.own(dict(self.FULL, unknown_key=[1], database="x"))
        self.assertEqual(self.load(), self.READ)
        self.own("\ufeff" + json.dumps({"pad_min": 2, "weather_primary": None}))
        self.assertEqual(self.load(), StudySettings(pad_min=2))

    def test_wrong_types_are_refused(self):
        for key, values in {"local_tz": [1, None, ["UTC"]], "air_tz": [True, None], "pad_min": ["5", 5.0, True, None], "wrist_label_offset_s": ["-60", -60.5],
                            "air_warmup_min": [False, {}], "weather_stations": [5, "3", ["3"], [3.5], [True], None], "weather_primary": ["3", 3.0, True, []]}.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    self.own({key: value})
                    with self.assertRaises(StudyError) as caught:
                        self.load()
                    self.assertIn(f'"{key}" must be', str(caught.exception))

    def test_a_file_that_is_no_settings_file(self):
        for text in ("", "{", "[1, 2]", "null", b"\xff\xfe\x00", '{"pad_min": 1' + " " * (1 << 20) + "}", "[" * 100000):
            with self.subTest(text=text[:12]):
                self.own(text)
                with self.assertRaises(StudyError) as caught:
                    self.load()
                self.assertNotIn(str(self.tmp), str(caught.exception))

    def test_time_zones_must_be_known(self):
        for key in ("local_tz", "air_tz"):
            self.own({key: "Europe/Nowhere"})
            with self.assertRaises(StudyError) as caught:
                self.load()
            self.assertIn("Europe/Nowhere", str(caught.exception))
            self.assertIn(key, str(caught.exception))

    def test_the_older_program_s_file(self):
        for base in (self.root, self.data, self.root.parent, self.root.parent.parent):
            with self.subTest(base=base.name):
                path = self.older(dict(self.OLDER, something_else=1), base=base)
                self.assertEqual(self.load(), self.READ)
                path.unlink()
        self.assertEqual(self.load(), StudySettings())

    def test_four_folders_above_the_data_folder_is_too_far(self):
        self.older(self.OLDER, base=self.root.parent.parent.parent)
        self.assertEqual(self.load(), StudySettings())

    def test_the_older_file_nearest_the_study_wins(self):
        self.older({"pad_min": 1}, base=self.root.parent)
        self.older({"pad_min": 2}, base=self.data)
        self.assertEqual(self.load().pad_min, 2)
        self.older({"pad_min": 3})
        self.assertEqual(self.load().pad_min, 3)

    def test_the_own_file_replaces_the_older_one_completely(self):
        self.older(self.OLDER)
        self.own({})
        self.assertEqual(self.load(), StudySettings())

    def test_the_older_file_may_leave_values_empty_but_not_wrong(self):
        self.older({"reference_primary_station": None, "reference_stations": None, "pad_min": 3, "local_tz": None})
        self.assertEqual(self.load(), StudySettings(pad_min=3))
        for value in ({"pad_min": "soon"}, {"reference_stations": ["x"]}, {"atmotube_tz": "Nowhere/Here"}):
            self.older(value)
            with self.assertRaises(StudyError):
                self.load()

    def test_the_scan_uses_the_settings(self):
        built = self.build(day_of(), settings={"wrist_label_offset_s": 0, "local_tz": "UTC", "pad_min": 11})
        info = self.scan()
        truth = built.person("P01")
        self.assertEqual((info.settings.local_tz, info.settings.pad_min), ("UTC", 11))
        p = info.participants[0]
        self.assertEqual(p.sources["wrist"].spans[0], Span(truth.wrist[0] + 60, truth.wrist[1] + 60, "data"))
        self.assertEqual(p.sources["eye"].detail, "Recorded 09:00 to 09:13 (13 min).")
        self.assertEqual(p.sources["weather"].spans, [Span(at("01:00"), at("00:00", D2))])      # the day is now the day of UTC

    def test_a_study_with_bad_settings_is_not_read(self):
        self.build(day_of(), settings={"pad_min": "five"})
        with self.assertRaises(StudyError):
            self.scan()


class Database(StudyCase):
    NAME = "database/build/urban_heat.sqlite"

    def test_a_database_next_to_the_study_is_only_noted(self):
        for place in ("chosen", "data", "parent"):
            with self.subTest(place):
                self.fresh()
                built = self.build(day_of())
                base = {"chosen": self.root, "data": built.data, "parent": self.root.parent}[place]
                path = self.write(self.NAME, b"not even a database", base=base)
                info = self.scan()
                self.assertEqual(os.path.normcase(info.database_path), os.path.normcase(str(path)))
                self.assertEqual((findings(info), info.findings), (set(), []))

    def test_a_database_is_found_without_any_export(self):
        self.build(day_of(eye=False))
        path = self.write(self.NAME, b"x")
        self.assertEqual(self.scan().database_path, str(path))

    def test_without_one(self):
        self.build(day_of())
        self.assertIsNone(self.scan().database_path)


# ---------------------------------------------------------------------------------------------------------------------------------- cancel and progress
class CancelAndProgress(StudyCase):
    def counted(self) -> list:
        calls: list = []
        for name in READERS:
            original = getattr(study_scan.study_readers, name)

            def reader(*args, _name=name, _original=original):
                calls.append(_name)
                return _original(*args)

            patch = mock.patch.object(study_scan.study_readers, name, reader)
            patch.start()
            self.addCleanup(patch.stop)
        return calls

    def test_every_file_is_read_once_and_the_air_file_once_a_day(self):
        self.build()
        calls = self.counted()
        self.scan()
        self.assertEqual({name: calls.count(name) for name in READERS},
                         {"read_eye_info": 3, "read_gps": 3, "read_wrist": 3, "read_air": 2, "read_weather": 1})

    def test_progress_goes_from_nothing_to_everything(self):
        self.build()
        told: list = []
        self.scan(progress=lambda fraction, sentence: told.append((fraction, sentence)))
        fractions = [f for f, _ in told]
        self.assertEqual(fractions, sorted(fractions))
        self.assertEqual((fractions[0], fractions[-1]), (0.0, 1.0))
        self.assertTrue(all(0.0 <= f <= 1.0 for f in fractions))
        self.assertEqual([f for f in fractions if f == 1.0], [1.0])
        self.assertGreaterEqual(len(told), 14)                       # the folders, 12 files, the end
        self.assertTrue(all(s and s.isascii() and str(self.tmp) not in s for _, s in told))
        self.assertTrue(any("P02" in s for _, s in told))

    def test_cancel_before_anything_is_read(self):
        self.build()
        calls = self.counted()
        with self.assertRaises(study_scan.StudyCancelled):
            self.scan(cancelled=lambda: True)
        self.assertEqual(calls, [])

    def test_cancel_between_files_reads_no_further_one(self):
        self.build()
        calls = self.counted()
        for limit in range(1, 13):
            with self.subTest(limit=limit):
                calls.clear()
                with self.assertRaises(study_scan.StudyCancelled):
                    self.scan(cancelled=lambda: len(calls) >= limit)
                self.assertEqual(len(calls), limit)

    def test_cancel_at_any_question_stops_the_reading(self):
        self.build(two())
        asked = [0]

        def count():
            asked[0] += 1
            return False

        self.scan(cancelled=count)
        total = asked[0]
        self.assertGreater(total, 15)
        for stop_at in range(1, total + 1):
            asked[0] = 0
            told: list = []

            def stop():
                asked[0] += 1
                return asked[0] >= stop_at

            with self.assertRaises(study_scan.StudyCancelled, msg=stop_at):
                self.scan(cancelled=stop, progress=lambda fraction, sentence: told.append(fraction))
            self.assertEqual(asked[0], stop_at, "it went on asking after the answer was yes")
            self.assertNotIn(1.0, told)

    def test_cancel_is_not_a_study_error(self):
        self.assertTrue(issubclass(study_scan.StudyCancelled, Exception))
        self.assertFalse(issubclass(study_scan.StudyCancelled, StudyError))


# ---------------------------------------------------------------------------------------------------------------------------------- the words
class Words(StudyCase):
    def test_every_sentence_is_plain(self):
        texts = []
        extra = {"numbers": [ss.Day(ss.DAY1, [ss.Person("P01", recording_id="a", wrist_id="b"), ss.Person("p001", "13:30", recording_id="a", wrist_id="b")]),
                             ss.Day(ss.DAY2, [ss.Person("P01")])],
                 "nothing there": two(eye=False, gps=False, wrist="none")}
        for name, days in [(n, c[0]) for n, c in CASES.items()] + list(extra.items()):
            self.fresh()
            built = self.build(days, weather=name != "nothing there")
            self.write("notes/a.csv", base=built.data)
            info = self.scan()
            for f in list(info.findings) + [f for p in info.participants for f in p.findings]:
                texts.append((f.code, f.text, f.suggestion_s))
            texts += [("detail", s.detail, None) for p in info.participants for s in p.sources.values()]
        self.assertGreater(len({code for code, _, _ in texts}), 20)
        for code, text, suggestion in texts:
            with self.subTest(code=code, text=text):
                self.assertTrue(text and text.isascii() and text.endswith("."))
                self.assertNotIn(str(self.tmp), text)
                self.assertNotIn("\\", text)
                for jargon in ("UTC", "offset", "ICU", "Traceback", "timestamp", "epoch", "None", "Error"):
                    self.assertNotIn(jargon, text)
                if suggestion is not None:
                    self.assertIn("may be shifted by about", text)
                    self.assertEqual(suggestion % 3600, 0)
                    self.assertIn(f"{abs(suggestion) // 3600} hour", text)
                    self.assertIn("later" if suggestion > 0 else "earlier", text)


# ---------------------------------------------------------------------------------------------------------------------------------- time corrections
class Corrections(StudyCase):
    NOW = at("12:00", "2031-03-06")

    def add(self, source: str, pid: str | None, shift_s: int, day: str = D1, reason: str = "The clock was wrong"):
        return study_corrections.add(self.root, source, day, pid, shift_s, reason, now=self.NOW)

    def corrected(self, info) -> dict:
        """(participant, source) -> the texts of its CORRECTED notes."""
        out: dict = {}
        for p in info.participants:
            for f in p.findings:
                if f.code == "CORRECTED":
                    self.assertEqual((f.severity, f.suggestion_s), ("note", None))
                    out.setdefault((p.pid, f.source), []).append(f.text)
        return out

    def test_a_gps_track_moved_back_to_its_true_time(self):
        built = self.build(two(gps_shift_s=7200))
        before = self.scan()
        self.assertEqual({f.code for f in one(before, "P01").findings}, {"EYE_NO_OVERLAP", "GPS_SHIFT", "WRIST_LITTLE", "AIR_ELSEWHERE"})
        self.assertEqual((before.corrections, one(before, "P01").walk.start_s), ([], at("12:00")))
        made = self.add("gps", "P01", -7200, reason="The phone was set to the wrong zone")
        info = self.scan()
        truth = built.person("P01")
        self.assertEqual(info.corrections, [made])
        self.assertEqual(findings(info), {("P01", "CORRECTED", "gps", None)})
        self.assertEqual((info.findings, not_ok(info), {p.status for p in info.participants}), ([], {}, {"ok"}))
        p = one(info, "P01")
        self.assertEqual(p.walk, Span(truth.start_s, truth.end_s, "walk"))
        self.assertEqual(p.sources["gps"].spans, [Span(truth.start_s, truth.end_s)])
        self.assertEqual(p.sources["gps"].detail, "Recorded 10:00 to 10:14 (14 min).")
        self.assertEqual(finding(p, "CORRECTED").text, "The times of the phone GPS are corrected: moved 2 hours earlier (reason given: The phone was set to "
                         "the wrong zone). The files are not changed.")

    def test_the_eye_tracker_is_never_moved(self):
        built = self.build(day_of(eye_shift_s=3600))
        eye = one(self.scan(), "P01").sources["eye"]
        for source, pid in (("gps", "P01"), ("wrist", "P01"), ("air", None)):
            self.add(source, pid, 3600)
        after = one(self.scan(), "P01").sources["eye"]
        self.assertEqual((after.spans, eye.spans), ([Span(*built.person("P01").eye)], [Span(*built.person("P01").eye)]))

    def test_a_wristband_moved_back(self):
        built = self.build(two(wrist_shift_s=7200))
        self.add("wrist", "P01", -7200)
        info = self.scan()
        truth = built.person("P01")
        self.assertEqual(findings(info), {("P01", "CORRECTED", "wrist", None)})
        self.assertEqual(not_ok(info), {})
        first, end = truth.wrist[0] - 7200, truth.wrist[1] - 7200
        self.assertEqual(one(info, "P01").sources["wrist"].spans, [Span(first, end, "data"), Span(first, end, "worn")])
        self.assertEqual(self.corrected(info)[("P01", "wrist")], ["The times of the wristband are corrected: moved 2 hours earlier (reason given: The clock "
                                                                  "was wrong). The files are not changed."])
        self.assertEqual(one(info, "P02").sources["wrist"].spans[0], Span(*built.person("P02").wrist, "data"))

    def test_the_air_sensor_of_a_day_is_corrected_for_everyone_of_that_day(self):
        days = [ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30")], air_clock_error_s=7200), ss.Day(ss.DAY2, [ss.Person("P03", "09:00")])]
        self.build(days)
        self.assertEqual({f.code for p in self.scan().participants for f in p.findings}, {"AIR_CLOCK"})
        self.add("air", None, -7200, reason="Set to summer time")
        info = self.scan()
        self.assertEqual(findings(info), {("P01", "CORRECTED", "air", None), ("P02", "CORRECTED", "air", None)})
        self.assertEqual((info.findings, not_ok(info)), ([], {}))
        text = ("The times of the air sensor file of 4 Mar 2031 are corrected: moved 2 hours earlier (reason given: Set to summer time). The files are not "
                "changed.")
        self.assertEqual(self.corrected(info), {("P01", "air"): [text], ("P02", "air"): [text]})
        for pid in ("P01", "P02"):
            self.assertEqual(one(info, pid).sources["air"].spans, [Span(at("06:00"), at("18:00"))])
        self.assertEqual(one(info, "P03").sources["air"].spans, [Span(at("06:00", D2), at("18:00", D2))])

    def test_corrections_add_up_and_each_is_named(self):
        built = self.build(two(gps_shift_s=5400))
        self.add("gps", "P01", -3600, reason="first")
        self.add("gps", "P01", -1800, reason="second")
        info = self.scan()
        self.assertEqual(one(info, "P01").walk.start_s, built.person("P01").start_s)
        self.assertEqual([f.code for f in one(info, "P01").findings], ["CORRECTED", "CORRECTED"])
        first, second = self.corrected(info)[("P01", "gps")]
        self.assertIn("moved 1 hour earlier (reason given: first)", first)
        self.assertIn("moved 30 minutes earlier (reason given: second)", second)

    def test_a_correction_that_was_taken_back_counts_for_nothing(self):
        self.build(two())
        gone = self.add("gps", "P01", -7200)
        kept = self.add("wrist", "P02", 45)
        study_corrections.remove(self.root, gone.id, now=self.NOW)
        info = self.scan()
        self.assertEqual(info.corrections, [kept])
        self.assertEqual(findings(info), {("P02", "CORRECTED", "wrist", None)})
        self.assertIn("moved 45 seconds later", self.corrected(info)[("P02", "wrist")][0])
        self.assertEqual(one(info, "P01").walk.start_s, at("10:00"))

    def test_a_correction_without_a_file_to_move_is_still_noted(self):
        self.build(day_of({"air": None}, wrist="none"))
        self.add("wrist", "P01", 5400)
        self.add("air", None, -90)
        info = self.scan()
        self.assertEqual(findings(info), {("P01", "WRIST_MISSING", "wrist", None), ("P01", "AIR_MISSING", "air", None),
                                          ("P01", "CORRECTED", "wrist", None), ("P01", "CORRECTED", "air", None)})
        self.assertEqual(info.findings, [])
        self.assertEqual(not_ok(info), {("P01", "wrist"): "missing", ("P01", "air"): "missing"})
        self.assertIn("moved 1 hour 30 minutes later", self.corrected(info)[("P01", "wrist")][0])
        self.assertIn("moved 1 minute 30 seconds earlier", self.corrected(info)[("P01", "air")][0])

    def test_a_correction_that_concerns_nobody_is_named_for_the_study(self):
        built = self.build()                                                    # P01 and P02 on 4 March, P03 on 5 March
        (built.data / "310306").mkdir()                                         # a day without participants
        self.add("gps", "P09", 60)
        self.add("wrist", "P03", -60)                                           # P03 walked on the other day
        self.add("air", None, 3600, day="2031-03-06")
        self.add("air", None, 3600, day="2031-04-01")
        info = self.scan()
        self.assertEqual(findings(info), set())
        self.assertEqual(not_ok(info), {})
        self.assertEqual([(f.code, f.severity, f.source, f.suggestion_s) for f in info.findings],
                         [("CORRECTION_UNUSED", "check", source, None) for source in ("gps", "wrist", "air", "air")])
        texts = [f.text for f in info.findings]
        for text, words in zip(texts, (("phone GPS of P09 on 4 Mar 2031", "1 minute later"), ("wristband of P03 on 4 Mar 2031", "1 minute earlier"),
                                       ("air sensor file of 6 Mar 2031", "1 hour later"), ("air sensor file of 1 Apr 2031", "1 hour later"))):
            for word in (*words, "changes nothing", "take the correction back"):
                self.assertIn(word, text)

    def test_every_reader_gets_the_shift_of_its_source(self):
        self.build()
        self.add("gps", "P01", 11)
        self.add("wrist", "P02", 22)
        self.add("air", None, 33, day=D2)
        asked: dict = {}
        for name in READERS:
            original = getattr(study_scan.study_readers, name)

            def reader(*args, _name=name, _original=original):
                asked.setdefault(_name, []).append(args[1:])
                return _original(*args)

            patch = mock.patch.object(study_scan.study_readers, name, reader)
            patch.start()
            self.addCleanup(patch.stop)
        self.scan()
        self.assertEqual(asked["read_gps"], [(11,), (0,), (0,)])
        self.assertEqual(asked["read_wrist"], [(-60, 0), (-60, 22), (-60, 0)])
        self.assertEqual(asked["read_air"], [("Europe/Vienna", 90, 0), ("Europe/Vienna", 90, 33)])
        self.assertEqual(asked["read_eye_info"], [(), (), ()])

    def test_a_broken_file_of_corrections_stops_the_reading(self):
        self.build(day_of())
        for text in ("{", '{"version": 2, "corrections": []}', '{"version": 1, "corrections": [{}]}'):
            with self.subTest(text):
                self.write("_gazewake/corrections.json", text)
                with self.assertRaises(StudyError) as caught:
                    self.scan()
                self.assertIn("left untouched", str(caught.exception))
                self.assertNotIn(str(self.tmp), str(caught.exception))

    def test_the_sentences_about_corrections_are_plain(self):
        self.build(two())
        self.add("gps", "P01", -3600)
        self.add("air", None, 61)
        self.add("wrist", "P07", 3600)
        self.add("air", None, -3600, day=D2)
        info = self.scan()
        texts = [f.text for f in info.findings] + [f.text for p in info.participants for f in p.findings if f.code == "CORRECTED"]
        self.assertEqual(len(texts), 5)
        for text in texts:
            self.assertTrue(text.isascii() and text.endswith("."), text)
            for jargon in ("UTC", "offset", "JSON", "timestamp", "None", "Error", "\\"):
                self.assertNotIn(jargon, text)


# ---------------------------------------------------------------------------------------------------------------------------------- a preview
class Preview(StudyCase):
    """scan_study(..., preview=...): the study as it would be with changes that nobody saved. `self.scan` proves each time that nothing was written."""
    MARK = " (preview, not saved)"

    def change(self, source: str, pid: str | None, shift_s: int, day: str = D1, reason: str = "Looking first", removed: str | None = None) -> Correction:
        self._made = getattr(self, "_made", 0) + 1
        return Correction(f"{self._made:016x}", source, day, pid, shift_s, reason, "2031-03-06T11:00:00Z", removed)

    def save(self, source: str, pid: str | None, shift_s: int, day: str = D1, reason: str = "Saved") -> Correction:
        return study_corrections.add(self.root, source, day, pid, shift_s, reason, now=at("12:00", "2031-03-06"))

    def test_a_preview_reads_the_study_as_if_it_were_saved_and_writes_nothing(self):
        truth = self.build(two(gps_shift_s=7200)).person("P01")
        plain = self.scan()
        info = self.scan(preview=[self.change("gps", "P01", -7200)])
        p = one(info, "P01")
        self.assertEqual(p.walk, Span(truth.start_s, truth.end_s, "walk"))
        self.assertEqual(p.sources["gps"].spans, [Span(truth.start_s, truth.end_s)])
        self.assertEqual(findings(info), {("P01", "CORRECTED", "gps", None)})
        self.assertEqual((info.findings, not_ok(info)), ([], {}))
        self.assertEqual(finding(p, "CORRECTED").text, "The times of the phone GPS are corrected: moved 2 hours earlier (reason given: Looking first) "
                         "(preview, not saved). The files are not changed.")
        self.assertEqual(info.corrections, [], "only what is saved is ever listed: a study is never prepared from a preview")
        self.assertFalse((self.root / "_gazewake" / "corrections.json").exists())
        self.assertEqual(findings(self.scan()), findings(plain))

    def test_but_for_the_words_it_is_what_the_study_is_after_saving(self):
        self.build(two(gps_shift_s=7200, wrist_shift_s=3600))
        looked = self.scan(preview=(self.change("gps", "P01", -7200, reason="Saved"), self.change("wrist", "P01", -3600, reason="Saved")))
        self.save("gps", "P01", -7200)
        self.save("wrist", "P01", -3600)
        saved = self.scan()
        self.assertEqual(len(saved.corrections), 2)
        for a, b in zip(looked.participants, saved.participants):
            self.assertEqual((a.walk, a.sources), (b.walk, b.sources))
            self.assertEqual([(f.severity, f.code, f.source, f.text.replace(self.MARK, ""), f.suggestion_s) for f in a.findings],
                             [(f.severity, f.code, f.source, f.text, f.suggestion_s) for f in b.findings])
        self.assertEqual(sum(self.MARK in f.text for p in looked.participants for f in p.findings), 2)
        self.assertEqual(looked.findings, saved.findings)

    def test_a_preview_comes_on_top_of_the_saved_changes(self):
        truth = self.build(two(gps_shift_s=5400)).person("P01")
        saved = self.save("gps", "P01", -3600)
        info = self.scan(preview=[self.change("gps", "P01", -1800)])
        p = one(info, "P01")
        self.assertEqual(p.walk.start_s, truth.start_s)
        first, second = [f.text for f in p.findings if f.code == "CORRECTED"]
        self.assertIn("moved 1 hour earlier (reason given: Saved).", first)
        self.assertNotIn("preview", first)
        self.assertIn("moved 30 minutes earlier (reason given: Looking first) (preview, not saved).", second)
        self.assertEqual(info.corrections, [saved])
        self.assertEqual(one(self.scan(), "P01").walk.start_s, truth.start_s + 1800)

    def test_a_preview_of_the_air_sensor_concerns_everyone_of_its_day_only(self):
        self.build([ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30")], air_clock_error_s=7200), ss.Day(ss.DAY2, [ss.Person("P03", "09:00")])])
        info = self.scan(preview=[self.change("air", None, -7200)])
        self.assertEqual(findings(info), {("P01", "CORRECTED", "air", None), ("P02", "CORRECTED", "air", None)})
        for pid in ("P01", "P02"):
            self.assertEqual(one(info, pid).sources["air"].spans, [Span(at("06:00"), at("18:00"))])
            self.assertIn(self.MARK, finding(one(info, pid), "CORRECTED").text)
        self.assertEqual(one(info, "P03").sources["air"].spans, [Span(at("06:00", D2), at("18:00", D2))])

    def test_the_readers_get_the_saved_and_the_previewed_shifts_together(self):
        self.build()
        self.save("gps", "P01", 11)
        self.save("air", None, 33, day=D2)
        asked: dict = {}
        for name in READERS:
            original = getattr(study_scan.study_readers, name)

            def reader(*args, _name=name, _original=original):
                asked.setdefault(_name, []).append(args[1:])
                return _original(*args)

            patch = mock.patch.object(study_scan.study_readers, name, reader)
            patch.start()
            self.addCleanup(patch.stop)
        preview = (c for c in [self.change("gps", "P01", 100), self.change("wrist", "P02", 22), self.change("air", None, 1000, day=D2)])
        self.scan(preview=preview)                                              # any iterable, also one that can be gone through once only
        self.assertEqual(asked["read_gps"], [(111,), (0,), (0,)])
        self.assertEqual(asked["read_wrist"], [(-60, 0), (-60, 22), (-60, 0)])
        self.assertEqual(asked["read_air"], [("Europe/Vienna", 90, 0), ("Europe/Vienna", 90, 1033)])
        self.assertEqual(asked["read_eye_info"], [(), (), ()])

    def test_no_preview_and_a_record_that_was_taken_back_change_nothing(self):
        self.build(two())
        plain = self.scan()
        for preview in ((), [], None, [self.change("gps", "P01", -7200, removed="2031-03-07T10:00:00Z")]):
            with self.subTest(preview=preview):
                info = self.scan(preview=preview)
                self.assertEqual((info.participants, info.findings, info.corrections), (plain.participants, plain.findings, []))

    def test_a_record_that_looks_like_a_saved_one_is_still_a_preview(self):
        self.build(two())
        saved = self.save("gps", "P01", 60)
        info = self.scan(preview=[Correction(**vars(saved))])
        self.assertEqual(one(info, "P01").walk.start_s, at("10:02"))
        self.assertEqual([self.MARK in f.text for f in one(info, "P01").findings if f.code == "CORRECTED"], [False, True])

    def test_a_preview_that_concerns_nobody_says_that_it_is_one(self):
        self.build(two())
        self.save("gps", "P09", 60)
        info = self.scan(preview=[self.change("wrist", "P08", 60)])
        self.assertEqual([(f.code, self.MARK in f.text) for f in info.findings], [("CORRECTION_UNUSED", False), ("CORRECTION_UNUSED", True)])
        self.assertTrue(all(f.text.endswith(".") and f.text.isascii() for f in info.findings))

    def test_a_broken_file_of_changes_stops_a_preview_too_and_cancel_works(self):
        self.build(day_of())
        with self.assertRaises(study_scan.StudyCancelled):
            self.scan(cancelled=lambda: True, preview=[self.change("gps", "P01", 60)])
        self.write("_gazewake/corrections.json", "{")
        with self.assertRaises(StudyError):
            self.scan(preview=[self.change("gps", "P01", 60)])


class GpsWithoutAZone(StudyCase):
    TEXT = ("The times in this GPS file carry no time zone, so they were read as world time (UTC). If the phone wrote local time, the track may be shifted by "
            "a few hours.")

    def strip_zone(self, path: Path, how_many: int = -1) -> None:
        text = path.read_text(encoding="utf-8")
        self.assertIn("Z</time>", text)
        path.write_text(text.replace("Z</time>", "</time>", how_many), encoding="utf-8")

    def test_a_note_and_the_times_are_read_as_world_time(self):
        for how_many in (-1, 1):                                                 # every point, or only one
            with self.subTest(how_many=how_many):
                self.fresh()
                truth = self.build(two()).person("P01")
                self.strip_zone(truth.gpx_path, how_many)
                info = self.scan()
                self.assertEqual(findings(info), {("P01", "GPS_NO_ZONE", "gps", None)})
                p = one(info, "P01")
                self.assertEqual((finding(p, "GPS_NO_ZONE").severity, finding(p, "GPS_NO_ZONE").text), ("note", self.TEXT))
                self.assertEqual((p.status, p.sources["gps"].status, p.walk), ("ok", "ok", Span(truth.start_s, truth.end_s, "walk")))

    def test_local_times_without_a_zone_show_up_as_a_shift_that_can_be_corrected(self):
        truth = self.build(two(gps_shift_s=3600)).person("P01")                 # the phone wrote Vienna time, one hour ahead
        self.strip_zone(truth.gpx_path)
        codes = {f.code for f in one(self.scan(), "P01").findings}
        self.assertLessEqual({"GPS_NO_ZONE", "GPS_SHIFT"}, codes)
        study_corrections.add(self.root, "gps", D1, "P01", -3600, "local time", now=0)
        p = one(self.scan(), "P01")
        self.assertEqual(sorted(f.code for f in p.findings), ["CORRECTED", "GPS_NO_ZONE"])
        self.assertEqual(p.walk, Span(truth.start_s, truth.end_s, "walk"))


# ---------------------------------------------------------------------------------------------------------------------------------- the rules, alone
def track(*seconds) -> list:
    return [(t, LAT0, LON0) for t in seconds]


class Rules(unittest.TestCase):
    def test_gap_boundaries(self):
        for gap, severity, runs in ((119, None, 1), (120, None, 1), (121, "note", 2), (600, "note", 2), (601, "problem", 2)):
            with self.subTest(gap=gap):
                fixes = track(*range(0, 100), *range(99 + gap, 199 + gap))
                found = checks.check_gps(fixes, "UTC", "1970-01-01")
                self.assertEqual([(f.code, f.severity) for f in found], [] if severity is None else [("GPS_GAP", severity)])
                self.assertEqual(len(checks.gps_spans(fixes)), runs)

    def test_several_gaps_are_summed_up_by_kind(self):
        fixes = track(0, 1, 2, 3, 4, 5, 6, 7, 8, 100, 400, 600, 1300, 2600)
        found = checks.check_gps(fixes, "UTC", "1970-01-01")
        self.assertEqual([f.severity for f in found], ["problem", "note"])
        self.assertIn("2 gaps of more than 10 minutes", found[0].text)
        self.assertIn("22 min", found[0].text)
        self.assertIn("2 gaps of more than 2 minutes", found[1].text)

    def test_the_shortest_usable_track(self):
        for seconds, usable in (([0, 8, 16, 24, 32, 40, 48, 56, 64], False), ([0, 7, 14, 21, 28, 35, 42, 49, 56, 63], True),
                                ([0, 6, 12, 18, 24, 30, 36, 42, 48, 59], False), ([0, 6, 12, 18, 24, 30, 36, 42, 48, 60], True), ([], False)):
            with self.subTest(seconds=seconds):
                fixes = track(*seconds)
                self.assertEqual(checks.walk_of(fixes), Span(0, seconds[-1] + 1, "walk") if usable else None)
                self.assertEqual([f.code for f in checks.check_gps(fixes, "UTC", "1970-01-01")], [] if usable else ["GPS_TOO_SHORT"])

    def test_seconds_without_a_position_are_no_fixes(self):
        rows = [{"t_s": 1, "lat": None, "lon": None}, {"t_s": 2, "lat": 0.0, "lon": 0.0}, {"t_s": 3, "lat": LAT0, "lon": LON0},
                {"t_s": 4, "lat": 0.0, "lon": LON0}, {"t_s": 5, "lat": None, "lon": LON0}]
        self.assertEqual([f[0] for f in checks.gps_fixes(GpsData(seconds=rows, first_s=1, last_s=5))], [3, 4])

    def eye(self, start, end):
        return checks.check_eye(Span(start, end), Span(1000, 2000, "walk"), "UTC", "1970-01-01")

    def test_eye_overlap_boundaries(self):
        self.assertEqual([f.code for f in self.eye(959, 1059) if f.source == "eye"], ["EYE_NO_OVERLAP"])        # 59 s shared
        self.assertEqual(self.eye(960, 1060), [])                                                                 # 60 s of 100
        self.assertEqual([f.code for f in self.eye(860, 1060)], ["EYE_LITTLE_OVERLAP"])                           # 60 s of 200
        self.assertEqual(self.eye(900, 1100), [])                                                                 # exactly half
        self.assertEqual([f.code for f in self.eye(899, 1099)], ["EYE_LITTLE_OVERLAP"])
        self.assertEqual(self.eye(1100, 1900), [])

    def test_whole_hours(self):
        def table(values):
            return lambda hours: values.get(hours, 0.0)

        self.assertEqual(checks.suggest_hours(table({2: 0.8})), 2)
        self.assertIsNone(checks.suggest_hours(table({2: 0.79})))
        self.assertEqual(checks.suggest_hours(table({0: 0.5, 3: 0.8})), 3)
        self.assertIsNone(checks.suggest_hours(table({0: 0.51, 3: 0.8})))
        self.assertEqual(checks.suggest_hours(table({0: 0.55, 3: 0.85})), 3)                  # exactly 0.3 more, whatever the rounding says
        self.assertEqual(checks.suggest_hours(table({1: 0.9, -1: 0.9})), 1)
        self.assertEqual(checks.suggest_hours(table({-2: 0.9, 3: 0.9, 2: 0.0})), -2)
        self.assertEqual(checks.suggest_hours(table({1: 0.85, -9: 0.95})), -9)
        self.assertEqual(checks.suggest_hours(table({14: 1.0})), 14)
        self.assertEqual(checks.suggest_hours(table({-14: 1.0})), -14)
        self.assertIsNone(checks.suggest_hours(table({15: 1.0, -15: 1.0, 0: 1.0})))
        self.assertEqual(len(checks.HOUR_SHIFTS), 28)
        self.assertEqual(checks.HOUR_SHIFTS[:4], (1, -1, 2, -2))

    WALK = Span(0, 600, "walk")                                                                # ten minutes of the clock

    def band(self, heart, worn, streams=("pulse-rate",), wearing=True):
        minutes = {m * 60: {"hr_bpm": 80.0 if m < heart else None, "wear_pct": (100.0 if m < worn else 0.0) if wearing else None} for m in range(10)}
        return checks.check_wrist(WristData(minutes=minutes, streams=set(streams)), self.WALK)

    def test_band_shares(self):
        self.assertEqual(self.band(5, 0), [])                                                  # exactly half of the walk
        self.assertEqual([f.code for f in self.band(4, 10)], ["WRIST_LITTLE"])
        self.assertNotIn("worn", self.band(4, 5)[0].text)
        self.assertIn("may not have been worn", self.band(4, 4)[0].text)
        self.assertNotIn("worn", self.band(0, 0, wearing=False)[0].text)
        self.assertIn("No heart rate file", self.band(0, 10, streams=("temperature",))[0].text)
        self.assertNotIn("No heart rate file", self.band(0, 10)[0].text)

    def air(self, rows):
        return AirData(rows=[{"row_start_s": t, "is_placeholder": placeholder, "lat": lat, "lon": lon} for t, placeholder, lat, lon in rows])

    def test_air_shares(self):
        self.assertEqual(checks.check_air(self.air([(m * 60, 0, None, None) for m in range(5)]), self.WALK), [])
        self.assertEqual([f.code for f in checks.check_air(self.air([(m * 60, 0, None, None) for m in range(4)]), self.WALK)], ["AIR_LITTLE"])
        placeholders = self.air([(m * 60, int(m >= 4), None, None) for m in range(10)])
        self.assertEqual([f.code for f in checks.check_air(placeholders, self.WALK)], ["AIR_LITTLE"])

    # ---- the air sensor's clock, judged from the places it wrote down
    START = 36000                                                                              # a walk of ten minutes, going north at 1.4 m/s

    def walk_at(self, start):
        fixes = [(t, LAT0 + (t - start) * 1.4 / METRES_PER_DEGREE, LON0) for t in range(start, start + 600)]
        return fixes, Span(start, start + 600, "walk")

    def along(self, written, aside_m=0.0, count=10):
        """`count` rows, one a minute from `written` on: the places of a walk, `aside_m` metres further north than the walker was."""
        return [(written + m * 60, 0, LAT0 + (m * 60 * 1.4 + aside_m) / METRES_PER_DEGREE, LON0) for m in range(count)]

    def clock(self, rows, *starts):
        """The findings of each walk (given by its start), as (code, severity, source, suggestion)."""
        found = checks.check_air_clock(self.air(sorted(rows)), [self.walk_at(s) for s in starts])
        return [[(f.code, f.severity, f.source, f.suggestion_s) for f in one_walk] for one_walk in found]

    LATE = [("AIR_CLOCK", "check", "air", -7200)]                                              # the sensor wrote times two hours too late
    ELSEWHERE = [("AIR_ELSEWHERE", "check", "air", None)]

    def test_air_clock_in_order(self):
        self.assertEqual(self.clock(self.along(self.START), self.START), [[]])
        self.assertEqual(self.clock([], self.START), [[]])
        self.assertEqual(checks.check_air_clock(self.air(self.along(self.START)), []), [])

    def test_air_clock_off_with_the_sensor_somewhere_else_at_walk_time(self):
        rows = self.along(self.START + 7200) + self.along(self.START, aside_m=5000)
        self.assertEqual(self.clock(rows, self.START), [self.LATE])
        self.assertEqual(self.clock(self.along(self.START - 3600), self.START), [[("AIR_CLOCK", "check", "air", 3600)]])

    def test_air_clock_off_with_no_row_at_walk_time(self):
        self.assertEqual(self.clock(self.along(self.START + 7200), self.START), [self.LATE])

    def test_air_clock_off_while_the_sensor_waited_near_the_start(self):
        waiting = [(self.START + m * 60, 0, LAT0 + 300 / METRES_PER_DEGREE, LON0) for m in range(10)]     # median distance below 500 m, but it does not fit
        self.assertEqual(self.clock(self.along(self.START + 7200) + waiting, self.START), [self.LATE])

    def test_air_clock_boundaries(self):
        self.assertEqual(self.clock(self.along(self.START + 7200, aside_m=99), self.START), [self.LATE])
        self.assertEqual(self.clock(self.along(self.START + 7200, aside_m=101), self.START), [[]])
        seven = self.along(self.START + 7200, count=7) + [(self.START + 7200 + m * 60, 0, LAT0 + 0.05, LON0) for m in range(7, 10)]
        six = self.along(self.START + 7200, count=6) + [(self.START + 7200 + m * 60, 0, LAT0 + 0.05, LON0) for m in range(6, 10)]
        self.assertEqual(self.clock(seven, self.START), [self.LATE])                            # 7 of 10 places fit
        self.assertEqual(self.clock(six, self.START), [[]])
        self.assertEqual(self.clock(self.along(self.START + 7200, count=5), self.START), [self.LATE])
        self.assertEqual(self.clock(self.along(self.START + 7200, count=4), self.START), [[]])

    def test_walks_that_share_a_file_decide_together(self):
        """Two walks on the same way, two hours apart, and a clock two hours late: what the sensor wrote during the first walk looks right for the second."""
        first, second = self.START, self.START + 7200
        rows = self.along(first + 7200) + self.along(second + 7200)
        self.assertEqual(self.clock(rows, second), [[]])                                       # seen alone, the second walk looks in order
        self.assertEqual(self.clock(rows, first, second), [self.LATE, self.LATE])

    def test_no_shift_wins_a_tie(self):
        first, second = self.START, self.START + 14400
        rows = self.along(first) + self.along(second + 7200) + self.along(second, aside_m=5000)
        self.assertEqual(self.clock(rows, first, second), [[], self.ELSEWHERE])

    def test_of_two_equal_shifts_the_later_one(self):
        rows = self.along(self.START - 7200) + self.along(self.START + 7200)
        self.assertEqual(self.clock(rows, self.START), [[("AIR_CLOCK", "check", "air", 7200)]])

    def test_the_sensor_was_somewhere_else(self):
        self.assertEqual(self.clock(self.along(self.START, aside_m=499), self.START), [[]])
        self.assertEqual(self.clock(self.along(self.START, aside_m=501), self.START), [self.ELSEWHERE])
        self.assertEqual(self.clock(self.along(self.START, aside_m=5000, count=4), self.START), [[]])
        text = checks.check_air_clock(self.air(self.along(self.START, aside_m=5000)), [self.walk_at(self.START)])[0][0].text
        self.assertIn("5.0 km", text)

    def test_air_positions_that_say_nothing(self):
        zero = [(self.START + 7200 + m * 60, 0, 0.0, 0.0) for m in range(10)]
        self.assertEqual(self.clock(zero, self.START), [[]])
        rows = self.along(self.START + 7200)
        self.assertEqual(checks.check_air_clock(self.air(rows), [([], Span(self.START, self.START + 600, "walk"))]), [[]])

    def test_air_positions_need_a_fix_near_in_time(self):
        walk = Span(36000, 36601, "walk")
        fixes = [(36000, LAT0, LON0), (36600, LAT0, LON0)]                      # a long gap: only rows within 90 s of an end count
        rows = [(36000 + m * 60, 0, LAT0 + 0.05, LON0) for m in range(10)] + [(28800 + m * 60, 0, LAT0, LON0) for m in range(10)]
        self.assertEqual(checks.check_air_clock(self.air(sorted(rows)), [(fixes, walk)]), [[]])         # minutes 0, 1, 9: three positions

    def test_the_words_about_the_air_clock(self):
        walks = [self.walk_at(self.START), self.walk_at(self.START + 14400)]
        rows = self.along(self.START + 7200) + self.along(self.START + 21600)
        alone = checks.check_air_clock(self.air(sorted(rows[:10])), walks[:1])[0][0].text
        self.assertIn("moved 2 hours earlier", alone)
        self.assertIn("GPS file", alone)
        together = checks.check_air_clock(self.air(sorted(rows)), walks)[1][0].text
        self.assertIn("moved 2 hours earlier", together)
        self.assertIn("all 2 walks", together)

    def test_hours_from_coverage_only_without_positions(self):
        late = [(m * 60 + 7200, 0, None, None) for m in range(10)]
        self.assertEqual([f.suggestion_s for f in checks.check_air(self.air(late), self.WALK)], [-7200])
        placed = [(m * 60 + 7200, 0, LAT0, LON0) for m in range(10)]
        found = checks.check_air(self.air(placed), self.WALK)
        self.assertEqual([(f.code, f.suggestion_s) for f in found], [("AIR_LITTLE", None)])
        self.assertNotIn("shifted", found[0].text)

    def test_times_of_another_year_carry_their_year(self):
        zone = "Europe/Vienna"                                                   # one hour ahead of UTC in January 1970 and early March 2031
        now = (checks.dt.date(2031, 3, 4).toordinal() - checks.dt.date(1970, 1, 1).toordinal()) * 86400 + 9 * 3600
        self.assertEqual(checks.range_text(0, now, zone, "2031-03-04"), "1 Jan 1970 01:00 to 4 Mar 2031 10:00")
        self.assertEqual(checks.range_text(now - 86400, now, zone, "2031-03-04"), "3 Mar 10:00 to 10:00")      # the same year: as before
        later = now + 366 * 86400
        self.assertEqual(checks.range_text(now, later, zone, "2031-03-04"), "4 Mar 2031 10:00 to 4 Mar 2032 10:00")
        gap = checks.check_gps([(0, 10.0, 20.0), (now, 10.0, 20.0)], zone, "2031-03-04")
        self.assertIn("from 1 Jan 1970 01:00 to 4 Mar 2031 10:00", " ".join(f.text for f in gap))

    def test_status_of_a_source(self):
        make = lambda severity, source="eye": checks.Finding(severity, "X", "x", source)  # noqa: E731
        self.assertEqual(checks.source_status("eye", True, False, []), "ok")
        self.assertEqual(checks.source_status("eye", True, False, [make("note"), make("problem", "gps")]), "ok")
        self.assertEqual(checks.source_status("eye", True, False, [make("check")]), "check")
        self.assertEqual(checks.source_status("eye", True, False, [make("check"), make("problem")]), "problem")
        self.assertEqual(checks.source_status("eye", False, False, [make("check")]), "missing")
        self.assertEqual(checks.source_status("eye", False, True, []), "problem")
        with self.assertRaises(ValueError):
            checks.source_status("camera", True, False, [])

    def test_clock_times_around_the_change_of_the_clocks(self):
        zone = "Europe/Vienna"
        spring, autumn = checks.day_bounds("2031-03-30", zone), checks.day_bounds("2031-10-26", zone)
        self.assertEqual((spring[1] - spring[0], autumn[1] - autumn[0]), (23 * 3600, 25 * 3600))
        wall = lambda day, hours: (checks.dt.date.fromisoformat(day).toordinal() - checks.dt.date(1970, 1, 1).toordinal()) * 86400 + int(hours * 3600)  # noqa: E731
        twice = checks.wall_to_utc(wall("2031-10-26", 2.5), zone)
        self.assertEqual(twice, wall("2031-10-26", 0.5))                         # the first of the two (summer time)
        skipped = checks.wall_to_utc(wall("2031-03-30", 2.5), zone)
        self.assertEqual(checks.clock_text(skipped, zone), "03:30")
        self.assertEqual(checks.range_text(autumn[0], autumn[1], zone, "2031-10-26"), "00:00 to 24:00")
        self.assertEqual(checks.range_text(autumn[0] - 3600, autumn[0] + 60, zone, "2031-10-26"), "25 Oct 23:00 to 00:01")
        self.assertEqual([checks.length_text(s) for s in (0, 59, 60, 840, 7140, 7200, 43200, 29100)],
                         ["0 s", "59 s", "1 min", "14 min", "119 min", "2 h", "12 h", "8 h 5 min"])


class Modules(unittest.TestCase):
    FILES = ("gazewake_qt/study_scan.py", "gazewake_qt/study_checks.py", "tests/study_synthetic.py", "tests/test_study_scan.py")

    def test_the_scan_and_the_checks_do_not_need_qt(self):
        for name in self.FILES[:2]:
            names = set()
            for node in ast.walk(ast.parse((ROOT / name).read_bytes())):
                if isinstance(node, ast.Import):
                    names |= {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names.add((node.module or "").split(".")[0])
            self.assertLessEqual(names - set(sys.stdlib_module_names), {"gazewake"}, name)

    def test_plain_text_files(self):
        for name in self.FILES:
            data = (ROOT / name).read_bytes()
            self.assertTrue(data.isascii(), name)
            self.assertNotIn(b"\r", data, name)
            self.assertLess(len(data), 200_000, name)
            self.assertNotIn(("Qt" + "Network").encode(), data, name)


if __name__ == "__main__":
    unittest.main()
