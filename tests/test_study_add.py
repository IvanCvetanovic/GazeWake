"""Bringing downloads into a study folder (gazewake_qt/study_add.py): what each file is recognised as, which day and participant are suggested (and when none
is), why a file is blocked or already there, and the copying, which must never change anything that exists. The study scan (study_scan) is the judge of the
result: what the plan says is what the scan reads afterwards. All data are made up while the tests run (study_synthetic.py, synthetic.py).

    python -I -B -X utf8 tests/test_study_add.py
"""
from __future__ import annotations

import ast
import errno
import io
import json
import os
import random
import sys
import tempfile
import unittest
import zipfile
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _folder in (str(ROOT), str(ROOT / "tests")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import study_synthetic as ss  # noqa: E402
import synthetic  # noqa: E402
from gazewake_qt import study_add as sa  # noqa: E402
from gazewake_qt import study_corrections, study_readers, study_scan  # noqa: E402
from gazewake_qt.study_model import ReaderError, StudyError, StudyInfo, StudySettings  # noqa: E402

NS = 1_000_000_000
D1, D2, D3 = "2031-03-04", "2031-03-05", "2031-03-06"
DAY3 = "310306"
READY, NEEDS, THERE, BLOCKED, CANNOT = sa.READY, sa.NEEDS_PARTICIPANT, sa.ALREADY_THERE, sa.BLOCKED, sa.CANNOT_BE_ADDED
Usage = namedtuple("Usage", "total used free")


def at(clock: str, day: str = D1) -> int:
    return ss.local_s(day, clock)


def zip_bytes(members: dict) -> bytes:
    """A zip with these members (name -> text or bytes); the same input always gives the same bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in members.items():
            zf.writestr(zipfile.ZipInfo(name, (2031, 3, 4, 12, 0, 0)), data)
    return buffer.getvalue()


def export_members(recording_id: str, start_s: int, seconds: int = 780) -> dict:
    info = {"start_time": start_s * NS, "duration": seconds * NS}
    if recording_id:
        info["recording_id"] = recording_id
    return {"rec/info.json": json.dumps(info), "rec/gaze.csv": f"timestamp [ns],worn\n{(start_s + 1) * NS},1\n",
            "rec/events.csv": "recording id,timestamp [ns],name,type\n"}


def export_bytes(recording_id: str, start_s: int, seconds: int = 780, video: int = 0) -> bytes:
    """The smallest eye export that can be added: info.json and gaze.csv (and a "video" of `video` bytes)."""
    members = export_members(recording_id, start_s, seconds)
    if video:
        members["rec/scene.mp4"] = random.Random(video).randbytes(video)
    return zip_bytes(members)


def points_of(start_s: int, minutes: int = 14, seed: int = 1) -> list:
    return synthetic.gpx_points(start_ns=start_s * NS, seconds=minutes * 60, seed=seed)


def gpx_bytes(points: list) -> bytes:
    return ss.gpx_text(points).encode("utf-8")


def wrist_tables(band: str, start_s: int, minutes: int = 14, *, day: str = D1, worn=True, pad_min: int = 30, streams=None, prefix: str | None = None) -> dict:
    """{file name: bytes} of wristband tables that run from `pad_min` before the walk to `pad_min` after it. `worn` None: nothing says whether it was worn."""
    first = start_s - start_s % 60 - pad_min * 60
    last = start_s - start_s % 60 + (minutes + pad_min) * 60
    out = {}
    for stream, column in (ss.WRIST_STREAMS if streams is None else streams):
        value = {"pulse-rate": 80, "wearing-detection": 100 if worn else 0, "step-counts": 40}.get(stream, 1)
        rows = [(minute + 60, value, "") for minute in range(first, last + 60, 60)]
        if worn is None and stream == "wearing-detection":
            continue
        name = f"{prefix or band or 'nobody'}_{day}_{stream}.csv"
        out[name] = ss.wrist_csv(column, band, rows).encode("utf-8")
    return out


def air_bytes(day_folder: str = ss.DAY1, walks: tuple = (), hours: tuple = ("06:00", "18:00")) -> bytes:
    """An air-sensor table of a day; during a walk (a list of points) the sensor is where the walker is."""
    day = ss.Day(day_folder, air_hours=hours)
    return ss.air_csv(day, [SimpleNamespace(points=points) for points in walks]).encode("utf-8")


def weather_bytes(*day_folders: str) -> bytes:
    return ss.weather_csv(list(day_folders or [ss.DAY1])).encode("utf-8")


class AddCase(unittest.TestCase):
    """A temporary folder with an empty study folder (some levels down, as the scan looks a few folders upwards) and a folder of downloads."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gazewake-addtest-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.root = self.tmp / "x" / "y" / "z" / "study"
        self.downloads = self.tmp / "downloads"
        self.root.mkdir(parents=True)
        self.downloads.mkdir()
        sa._CACHE.clear()
        self.addCleanup(sa._CACHE.clear)

    # ------------------------------------------------------------------------------------------------ files
    def write(self, relative: str, data=b"x\n", base: Path | None = None) -> Path:
        path = (self.downloads if base is None else base) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def write_all(self, folder: str, files: dict, base: Path | None = None) -> list:
        return [self.write(f"{folder}/{name}" if folder else name, data, base) for name, data in files.items()]

    def eye(self, name: str = "export.zip", clock: str = "10:00", day: str = D1, recording_id: str | None = None, **options) -> Path:
        rid = f"synthetic-recording-{name}" if recording_id is None else recording_id
        return self.write(name, export_bytes(rid, at(clock, day) + 30, **options))

    def gps(self, name: str = "walk.gpx", clock: str = "10:00", day: str = D1, seed: int = 1, minutes: int = 14) -> Path:
        return self.write(name, gpx_bytes(points_of(at(clock, day), minutes, seed)))

    def band(self, folder: str, band: str, clock: str = "10:00", day: str = D1, **options) -> list:
        return self.write_all(folder, wrist_tables(band, at(clock, day), day=day, **options))

    def junction(self, target: Path, link: Path) -> None:
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, AttributeError, OSError):
            try:
                os.symlink(target, link, target_is_directory=True)
            except (OSError, NotImplementedError) as e:
                self.skipTest(f"links cannot be made here ({type(e).__name__})")
            self.addCleanup(os.remove, link)
            return
        self.addCleanup(os.rmdir, link)                      # removes the junction only, before the temporary folder is cleared

    # ------------------------------------------------------------------------------------------------ the three steps
    def recognise(self, *paths, **options) -> list:
        before = ss.snapshot(self.tmp)
        items = sa.recognise([str(p) for p in paths] or [str(self.downloads)], StudySettings(), **options)
        self.assertEqual(ss.snapshot(self.tmp), before, "recognise changed something")
        return items

    def plan(self, items=None, choices=None, folder=None, **options) -> list:
        items = self.recognise() if items is None else items
        before = ss.snapshot(self.tmp)
        rows = sa.plan(self.root if folder is None else folder, items, choices, **options)
        self.assertEqual(ss.snapshot(self.tmp), before, "plan changed something")
        self.assertEqual([r.index for r in rows], list(range(len(items))))
        self.assertTrue(all(r.status in sa.STATUSES for r in rows))
        self.assertTrue(all((r.status == READY) == (not r.reason) for r in rows), [(r.status, r.reason) for r in rows])
        return rows

    def copy(self, rows, **options) -> sa.Report:
        """sa.copy with the proof that it only added the files it reports: nothing that existed was changed, no temporary file and no empty folder stays."""
        before = ss.snapshot(self.tmp)
        report = sa.copy(rows, **options)
        self.assert_only_added(before, report)
        return report

    def assert_only_added(self, before: dict, report: sa.Report) -> None:
        after = ss.snapshot(self.tmp)
        added = {os.path.relpath(path, self.tmp) for entry in report.added for path in entry.files}
        for name, entry in before.items():
            self.assertIn(name, after, f"{name} vanished")
            if entry[0] == "folder":
                self.assertEqual(after[name][0], "folder", name)
            else:
                self.assertEqual(after[name], entry, f"{name} was changed")
        new = set(after) - set(before)
        self.assertEqual({n for n in new if after[n][0] == "file"}, added)
        for folder in (n for n in new if after[n][0] != "file"):
            self.assertTrue(any(path.startswith(folder + os.sep) for path in added), f"an empty folder stayed: {folder}")

    def assert_copies(self, report: sa.Report, rows: list) -> None:
        """Every added file holds exactly the bytes of its source."""
        by_index = {r.index: r for r in rows}
        for entry in report.added:
            targets = by_index[entry.index].to_copy
            self.assertEqual([t.destination for t in targets], entry.files)
            for target in targets:
                self.assertEqual(Path(target.destination).read_bytes(), self.source_bytes(target.source), target.destination)

    @staticmethod
    def source_bytes(ref) -> bytes:
        if isinstance(ref, tuple):
            with zipfile.ZipFile(ref[0]) as zf:
                return zf.read(ref[1])
        return Path(ref).read_bytes()

    # ------------------------------------------------------------------------------------------------ looking at rows
    def row(self, rows, kind: str, name: str | None = None) -> sa.Planned:
        found = [r for r in rows if r.item.kind == kind and (name is None or name in r.item.name)]
        self.assertEqual(len(found), 1, f"{kind} {name}: {[(r.item.kind, r.item.name) for r in rows]}")
        return found[0]

    def under_root(self, path: str) -> str:
        return Path(path).relative_to(self.root).as_posix()

    def destinations(self, row) -> list:
        return [self.under_root(t.destination) for t in row.files]

    def parts_left(self) -> list:
        return [str(p) for p in self.tmp.rglob("~$*")]

    def system_temp(self) -> str:
        """A folder of its own that stands for the temporary folder of the PC while a test runs."""
        folder = tempfile.TemporaryDirectory(prefix="gazewake-addtemp-")
        self.addCleanup(folder.cleanup)
        return folder.name


# ---------------------------------------------------------------------------------------------------------------------------------- what is what
class Recognise(AddCase):
    def test_every_kind_is_recognised_by_its_content(self):
        start = at("10:00")
        export = self.write("a/export.zip", export_bytes("synthetic-recording-a", start + 30))
        track = self.write("a/walk.gpx", gpx_bytes(points_of(start)))
        tables = self.write_all("a/band", wrist_tables("band-a-P01", start))
        air = self.write("a/day.csv", air_bytes())
        weather = self.write("a/station.csv", weather_bytes())
        items = {item.kind: item for item in self.recognise()}
        self.assertEqual(sorted(items), ["air", "eye", "gps", "weather", "wrist"])
        self.assertEqual([i.problem for i in items.values()], [""] * 5)

        eye = items["eye"]
        self.assertEqual((eye.files, eye.name, eye.size, eye.recording_id), ([str(export)], "export.zip", export.stat().st_size, "synthetic-recording-a"))
        self.assertEqual((eye.start_s, eye.end_s), (start + 30, start + 810))
        self.assertEqual(eye.detail, "Recorded 10:00 to 10:13 on 4 Mar 2031 (13 min).")
        gps = items["gps"]
        self.assertEqual((gps.files, gps.size, gps.start_s, gps.end_s), ([str(track)], track.stat().st_size, start, start + 841))
        self.assertEqual(gps.detail, "Recorded 10:00 to 10:14 on 4 Mar 2031 (14 min).")
        wrist = items["wrist"]
        self.assertEqual(wrist.files, sorted(str(p) for p in tables))
        self.assertEqual((wrist.name, wrist.wrist_id, wrist.date), ("Wristband band-a-P01, 4 Mar 2031 (3 tables)", "band-a-P01", D1))
        self.assertEqual(wrist.size, sum(p.stat().st_size for p in tables))
        self.assertEqual((wrist.start_s, wrist.end_s), (at("09:30"), at("10:45")))
        self.assertEqual(wrist.detail, "Worn on the wrist from 09:30 to 10:45 on 4 Mar 2031. Data: pulse-rate, step-counts, wearing-detection.")
        self.assertEqual((items["air"].files, items["air"].start_s, items["air"].end_s), ([str(air)], at("06:00"), at("18:00")))
        self.assertEqual(items["air"].detail, "Measured 06:00 to 18:00 on 4 Mar 2031.")
        self.assertEqual((items["weather"].files, items["weather"].start_s, items["weather"].end_s), ([str(weather)], at("00:00"), at("00:00") + 86400))
        self.assertEqual(items["weather"].detail, "Values of station 99999, 00:00 to 24:00 on 4 Mar 2031.")
        for item in items.values():
            self.assertEqual(item.sizes, [os.path.getsize(f) for f in item.files])

    def test_names_of_files_and_folders_say_nothing(self):
        self.write("gps/really_air.csv", air_bytes())
        self.write("Atmotube/really_weather.csv", weather_bytes())
        self.write("Empatica/events.csv", air_bytes(hours=("07:00", "08:00")))
        self.assertEqual(sorted((i.kind, i.name) for i in self.recognise()),
                         [("air", "events.csv"), ("air", "really_air.csv"), ("weather", "really_weather.csv")])

    def test_a_zip_of_wristband_tables_is_taken_apart_only_for_those_tables(self):
        tables = wrist_tables("band-a-P01", at("10:00"))
        members = {f"export/{D1}/digital_biomarkers/{name}": data for name, data in tables.items()}
        first = next(iter(tables))
        members[f"__MACOSX/export/{first}"] = b"junk"
        members[f"export/_old/band-a-P01_{D1}_eda.csv"] = b"left out"
        members["export/readme.txt"] = b"hello"
        archive = self.write("wrist.zip", zip_bytes(members))
        scratch = self.system_temp()
        with mock.patch.object(tempfile, "tempdir", scratch):
            items = self.recognise(archive)
        self.assertEqual(os.listdir(scratch), [], "the unpacked tables stayed")
        self.assertEqual([(i.kind, i.problem) for i in items], [("wrist", "")])
        self.assertEqual(items[0].files, [(str(archive), f"export/{D1}/digital_biomarkers/{name}") for name in sorted(tables)])
        self.assertEqual(items[0].sizes, [len(tables[name]) for name in sorted(tables)])
        self.assertEqual(items[0].wrist_id, "band-a-P01")

    def test_the_same_tables_twice_are_taken_once_and_different_ones_are_a_problem(self):
        tables = wrist_tables("band-a", at("10:00"))
        self.write_all("one", tables)
        self.write("two.zip", zip_bytes(tables))
        items = self.recognise()
        self.assertEqual([(i.kind, i.problem, len(i.files)) for i in items], [("wrist", "", 3)])
        self.assertIn("3 further copies of the same tables are left aside", items[0].detail)
        other = wrist_tables("band-a", at("10:05"), streams=[("pulse-rate", "pulse_rate_bpm")])
        self.write_all("three", other)
        items = self.recognise()
        self.assertEqual([i.kind for i in items], ["wrist"])
        self.assertIn("two wristband files for the data stream pulse-rate", items[0].problem)

    def test_each_band_and_each_date_is_an_item_of_its_own(self):
        self.band("a", "band-a")
        self.band("b", "band-b", "13:30")
        self.band("c", "band-a", day=D2)
        items = self.recognise()
        self.assertEqual(sorted((i.wrist_id, i.date, len(i.files)) for i in items), [("band-a", D1, 3), ("band-a", D2, 3), ("band-b", D1, 3)])

    def test_a_table_that_names_no_band_joins_the_one_whose_files_are_named_like_it(self):
        start = at("10:00")
        named = wrist_tables("band-a", start, streams=ss.WRIST_STREAMS[:2])
        unnamed = wrist_tables("", start, streams=ss.WRIST_STREAMS[2:], prefix="band-a")
        stranger = wrist_tables("", start, streams=[("met", "met")], prefix="somebody")
        self.write_all("", {**named, **unnamed, **stranger})
        items = self.recognise()
        self.assertEqual(sorted((i.wrist_id, len(i.files)) for i in items), [("", 1), ("band-a", 3)])
        self.assertEqual(sorted(i.problem for i in items), ["", ""])

    def test_what_the_tables_say_about_wearing(self):
        self.band("a", "band-a", worn=False)
        self.band("b", "band-b", worn=None, streams=ss.WRIST_STREAMS[:1])
        self.write("c/band-c_2031-03-04_pulse-rate.csv", ss.wrist_csv("pulse_rate_bpm", "band-c", []))
        details = {i.wrist_id or i.name: i for i in self.recognise()}
        self.assertIn("Never worn on the wrist; its values run from 09:30 to 10:45 on 4 Mar 2031.", details["band-a"].detail)
        self.assertTrue(details["band-b"].detail.startswith("Values from 09:30 to 10:45 on 4 Mar 2031."), details["band-b"].detail)
        empty = details["band-c_2031-03-04_pulse-rate.csv"]
        self.assertEqual((empty.problem, empty.start_s, empty.date, empty.spans), ("", None, D1, []))
        self.assertIn("hold no rows", empty.detail)

    def test_folders_are_walked_and_left_out_names_are_passed_over(self):
        track = self.gps("deep/er/still/walk.gpx")
        for name in ("~$walk.gpx", "_walk.gpx", ".walk.gpx", "_old/walk.gpx", ".hidden/walk.gpx", "Thumbs.db", "deep/desktop.ini"):
            self.write(name, gpx_bytes(points_of(at("11:00"))))
        items = self.recognise(self.downloads, track, self.downloads / "deep", self.downloads)
        self.assertEqual([(i.kind, i.files) for i in items], [("gps", [str(track)])])
        self.assertEqual(self.recognise(track)[0].kind, "gps")
        self.assertEqual(sa.recognise(str(track))[0].kind, "gps")           # one path may be given as it is

    def test_an_unpacked_eye_export_is_said_once_and_never_offered(self):
        archive = self.tmp / "made.zip"
        synthetic.build_export_zip(archive, seconds=20, fps=5.0, start_ns=at("10:00") * NS, deflate=False)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(self.downloads / "unpacked")
        track = self.gps("unpacked/walk.gpx")
        items = self.recognise()
        self.assertEqual(sorted((i.kind, i.name) for i in items), [("gps", "walk.gpx"), ("unknown", "unpacked")])
        folder = next(i for i in items if i.kind == "unknown")
        self.assertIn("Add the .zip file as it was downloaded", folder.problem)
        inner = next(p for p in (self.downloads / "unpacked").iterdir() if p.is_dir())
        items = self.recognise(inner)
        self.assertEqual([(i.kind, i.name) for i in items], [("unknown", inner.name)])
        self.assertIn(".zip file", items[0].problem)
        loose = self.recognise(*(p for p in inner.iterdir()))
        self.assertTrue(loose)
        self.assertTrue(all(i.kind == "unknown" and "unpacked eye-tracker export" in i.problem for i in loose), [(i.name, i.problem) for i in loose])
        rows = self.plan(items + loose)
        self.assertEqual({r.status for r in rows}, {CANNOT})
        self.assertTrue(track.exists())

    def test_unknown_files_say_why(self):
        notes = self.write("notes.txt", "hello")
        table = self.write("table.csv", "a,b\n1,2\n")
        video = self.write("clip.mp4", b"\0\0")
        other = self.write("other.zip", zip_bytes({"readme.txt": "x"}))
        broken = self.write("broken.zip", b"this is no zip")
        paths = [notes, table, video, other, broken, self.downloads / "gone.gpx", "https://example.invalid/walk.gpx", "  "]
        items = self.recognise(*paths)
        self.assertEqual([i.kind for i in items], ["unknown"] * len(paths))
        self.assertTrue(all(i.problem and i.problem == i.detail for i in items))
        words = ("has no place in a study", "not a wristband, air-sensor or weather-station table", "unpacked eye-tracker export",
                 "neither an eye-tracker export nor wristband tables", "cannot be opened as a zip file", "was not found", "web address", "not the name")
        for item, expected in zip(items, words):
            self.assertIn(expected, item.problem, item.name)

    def test_a_network_path_is_refused_before_the_file_system_is_asked(self):
        def guard(real):
            def asked(path, *args, **kwargs):
                if "server" in str(path):
                    raise AssertionError(f"the file system was asked about {path}")
                return real(path, *args, **kwargs)
            return asked

        paths = [r"\\server\share\walk.gpx", "//server/share/study", "\\\\?\\UNC\\server\\share\\a.zip"]
        with mock.patch("os.stat", guard(os.stat)), mock.patch("os.lstat", guard(os.lstat)), mock.patch("os.scandir", guard(os.scandir)), \
                mock.patch.object(sa, "open", guard(open), create=True):
            items = sa.recognise(paths)
        self.assertEqual([i.kind for i in items], ["unknown"] * 3)
        self.assertTrue(all("network" in i.problem for i in items))
        with self.assertRaises(StudyError) as caught:
            sa.plan(r"\\server\share\study", items)
        self.assertIn("network", str(caught.exception))

    def test_links_are_never_followed(self):
        elsewhere = self.tmp / "elsewhere"
        self.write("walk.gpx", gpx_bytes(points_of(at("10:00"))), base=elsewhere)
        self.junction(elsewhere, self.downloads / "linked")
        inside = self.recognise(self.downloads)
        itself = self.recognise(self.downloads / "linked")
        for items in (inside, itself):
            self.assertEqual([(i.kind, i.name) for i in items], [("unknown", "linked")])
            self.assertIn("link", items[0].problem)

    def test_a_table_that_cannot_be_opened_is_not_called_anything(self):
        table = self.write("day.csv", air_bytes())

        def opened(path, *args, **kwargs):
            if str(path) == str(table):
                raise PermissionError("no")
            return open(path, *args, **kwargs)

        with mock.patch.object(sa, "open", opened, create=True):
            items = self.recognise(table)
        self.assertEqual([i.kind for i in items], ["unknown"])
        self.assertIn("could not be opened", items[0].problem)

    def test_only_so_many_entries_are_looked_at(self):
        for n in range(7):
            self.gps(f"walk{n}.gpx", seed=n)
        with mock.patch.object(sa, "MAX_ENTRIES", 4):
            items = self.recognise()
        self.assertEqual([i.kind for i in items].count("gps"), 4)
        last = [i for i in items if i.kind == "unknown"]
        self.assertEqual(len(last), 1)
        self.assertIn("only the first 4 files and folders", last[0].problem)

    def test_the_reading_can_be_stopped_and_leaves_nothing(self):
        self.write("wrist.zip", zip_bytes(wrist_tables("band-a", at("10:00"))))
        self.gps()
        scratch = self.system_temp()
        questions = []
        with mock.patch.object(tempfile, "tempdir", scratch):
            self.assertEqual(len(sa.recognise([str(self.downloads)], cancelled=lambda: questions.append(1) and False)), 2)
            for stop_at in range(1, len(questions) + 1):
                count = []
                with self.assertRaises(study_scan.StudyCancelled):
                    sa.recognise([str(self.downloads)], cancelled=lambda: count.append(1) or len(count) >= stop_at)
                self.assertEqual(os.listdir(scratch), [], stop_at)
        told = []
        sa.recognise([str(self.downloads)], progress=lambda share, sentence: told.append((share, sentence)))
        self.assertEqual([t[0] for t in told], sorted(t[0] for t in told))
        self.assertEqual(told[-1][0], 1.0)
        self.assertTrue(all(sentence for _, sentence in told))

    def test_broken_files_carry_the_readers_sentence_and_can_never_be_added(self):
        track = self.write("bad.gpx", b"<gpx")
        empty = self.write("empty.gpx", ss.gpx_text([]))
        air = self.write("air.csv", "Date (UTC+01:00),AQS\n2031-03-04 10:00:00,90\n")
        weather = self.write("weather.csv", "time,station,tl\n2031-03-04T10:00+00:00,99999,\n")
        wrist = self.write("band_2031-03-04_pulse-rate.csv", "timestamp_unix,participant_full_id,pulse_rate_bpm\nsoon,band,80\n")
        no_gaze = self.write("no_gaze.zip", zip_bytes({"rec/info.json": json.dumps({"start_time": at("10:00") * NS, "duration": NS})}))
        no_info = self.write("no_info.zip", zip_bytes({"rec/gaze.csv": "timestamp [ns],worn\n"}))
        twice = self.write("twice.zip", zip_bytes({**export_members("r", at("10:00")), "copy/gaze.csv": "timestamp [ns],worn\n"}))
        items = {i.name: i for i in self.recognise()}
        self.assertEqual({name: i.kind for name, i in items.items()},
                         {track.name: "gps", empty.name: "gps", air.name: "air", weather.name: "weather", wrist.name: "wrist", no_gaze.name: "eye",
                          no_info.name: "eye", twice.name: "eye"})
        for path, read in ((track, lambda p: study_readers.read_gps(p)), (air, lambda p: study_readers.read_air(p, "Europe/Vienna", 90)),
                           (weather, lambda p: study_readers.read_weather([p])), (wrist, lambda p: study_readers.read_wrist([str(p)], -60)),
                           (no_info, study_readers.read_eye_info)):
            with self.assertRaises(ReaderError) as caught:
                read(str(path))
            self.assertEqual(items[path.name].problem, str(caught.exception), path.name)
        self.assertIn("holds no position", items["empty.gpx"].problem)
        self.assertIn("holds no gaze.csv", items["no_gaze.zip"].problem)
        self.assertIn("twice", items["twice.zip"].problem)
        self.assertNotIn(str(self.downloads), " ".join(i.problem for i in items.values()))
        rows = self.plan(list(items.values()))
        self.assertEqual([(r.status, r.reason == r.item.problem, r.files, r.where) for r in rows], [(CANNOT, True, [], "")] * len(rows))
        report = self.copy(rows)
        self.assertEqual((report.added, len(report.not_added), report.files_added), ([], len(rows), 0))
        self.assertEqual(report.summary, f"Nothing was added to the study. {len(rows)} items were not added.")


# ---------------------------------------------------------------------------------------------------------------------------------- a new study
class NewStudy(AddCase):
    def downloads_of_two_walks(self):
        self.walks = {}
        for tag, clock, seed in (("late", "13:30", 2), ("early", "10:00", 1)):
            start = at(clock)
            self.walks[tag] = points_of(start, seed=seed)
            self.write(f"{tag}/export_{tag}.zip", export_bytes(f"synthetic-recording-{tag}", start + 30))
            self.write(f"{tag}/walk_{tag}.gpx", gpx_bytes(self.walks[tag]))
            self.write(f"{tag}/band.zip", zip_bytes({f"d/{n}": d for n, d in wrist_tables(f"synthetic-band-{tag}", start).items()}))
        self.write("day.csv", air_bytes(walks=(self.walks["early"], self.walks["late"])))
        self.write("station.csv", weather_bytes())

    def test_a_study_is_started_from_downloads_and_scans_without_findings(self):
        self.downloads_of_two_walks()
        (self.root / "_gazewake").mkdir()
        self.write("desktop.ini", "x", base=self.root)
        self.assertEqual(sa.settings_for(self.root), StudySettings())
        rows = self.plan()
        self.assertEqual([r.status for r in rows], [READY] * len(rows))
        got = {(r.item.kind, r.pid, r.day, r.where) for r in rows}
        expected = {("air", None, D1, "310304/atmotube"), ("weather", None, None, "_gazewake/weather")}
        for pid in ("P01", "P02"):
            expected |= {("eye", pid, D1, f"310304/{pid}/eyetracker"), ("gps", pid, D1, f"310304/{pid}/gps"), ("wrist", pid, D1, f"310304/{pid}/empatica")}
        self.assertEqual(got, expected)
        self.assertEqual(self.row(rows, "gps", "early").pid, "P01")           # numbers in the order of the walks
        self.assertEqual(self.row(rows, "eye", "late").pid, "P02")
        self.assertIn("share the new number P01", self.row(rows, "eye", "early").why)
        person = self.row(rows, "gps", "early")
        self.assertEqual((person.people, person.new_people, person.days), ([], ["P01", "P02", "P03"], [D1]))
        self.assertEqual((person.root, person.data_folder, person.chosen), (str(self.root), str(self.root), False))
        self.assertEqual(self.destinations(person), ["310304/P01/gps/walk_early.gpx"])
        wrist = next(r for r in rows if r.item.kind == "wrist" and r.pid == "P01")
        self.assertEqual(self.destinations(wrist), [f"310304/P01/empatica/synthetic-band-early_{D1}_{s}.csv"
                                                    for s in ("pulse-rate", "step-counts", "wearing-detection")])
        self.assertEqual(self.destinations(self.row(rows, "air")), ["310304/atmotube/day.csv"])
        self.assertEqual(self.destinations(self.row(rows, "weather")), ["_gazewake/weather/station.csv"])
        self.assertEqual(sum(r.bytes_to_copy for r in rows), sum(sum(r.item.sizes) for r in rows))

        report = self.copy(rows)
        self.assertEqual((report.not_added, report.cancelled, report.files_added), ([], False, 12))
        self.assertEqual(report.bytes_copied, sum(r.item.size for r in rows))
        self.assertEqual(sorted(report.participants), [("P01", D1), ("P02", D1)])
        self.assertEqual(report.summary, "12 files were added to the study.")
        self.assert_copies(report, rows)
        self.assertEqual(self.parts_left(), [])

        info = study_scan.scan_study(self.root)
        self.assertEqual((info.data_folder, info.findings), (str(self.root), []))
        self.assertEqual([(p.pid, p.day, p.findings, p.status) for p in info.participants], [("P01", D1, [], "ok"), ("P02", D1, [], "ok")])
        read = {f for p in info.participants for s in p.sources.values() for f in s.files}
        self.assertEqual(read, {t.destination for r in rows for t in r.files}, "the scan reads other files than the plan said")
        for participant in info.participants:
            for source in ("eye", "gps", "wrist", "air", "weather"):
                planned = {t.destination for r in rows if r.item.kind == source and r.pid in (None, participant.pid) for t in r.files}
                self.assertEqual(set(participant.sources[source].files), planned, (participant.pid, source))

        for folder in (self.root, info):                     # asked again: everything is there, and nothing is added twice
            again = self.plan(folder=folder.root if isinstance(folder, StudyInfo) else folder)
            self.assertEqual([r.status for r in again], [THERE] * len(again), [r.reason for r in again])
        again = self.plan(folder=self.root)
        with_info = sa.plan(info, [r.item for r in again])
        self.assertEqual([(r.status, r.pid, r.day, r.where) for r in with_info], [(r.status, r.pid, r.day, r.where) for r in again])
        self.assertEqual([(r.pid, r.day, r.where) for r in again], [(r.pid, r.day, r.where) for r in rows])
        self.assertEqual(self.copy(again).files_added, 0)

    def test_a_study_may_be_started_in_a_folder_with_only_empty_folders(self):
        (self.root / "Study_Data" / "later").mkdir(parents=True)
        self.gps()
        rows = self.plan(choices={0: ("P01", None)})
        self.assertEqual((rows[0].status, rows[0].where, rows[0].data_folder), (READY, "310304/P01/gps", str(self.root)))
        self.assertEqual(self.copy(rows).files_added, 1)

    def test_a_folder_that_is_neither_a_study_nor_empty_receives_nothing(self):
        self.write("notes.txt", "mine", base=self.root)
        with self.assertRaises(StudyError) as caught:
            sa.settings_for(self.root)
        self.assertIn("No study data was found", str(caught.exception))
        with self.assertRaises(StudyError):
            sa.plan(self.root, [])
        with self.assertRaises(StudyError):
            sa.plan(self.root / "nothing", [])
        with self.assertRaises(StudyError):
            sa.settings_for("")
        self.assertEqual(os.listdir(self.root), ["notes.txt"])

    def test_the_settings_and_a_broken_corrections_file(self):
        self.write("_gazewake/settings.json", json.dumps({"local_tz": "UTC", "air_warmup_min": 5}), base=self.root)
        self.assertEqual(sa.settings_for(self.root), StudySettings(local_tz="UTC", air_warmup_min=5))
        self.gps(clock="23:55", minutes=3)
        self.assertEqual(self.plan()[0].day, D1)
        self.write("_gazewake/corrections.json", "{", base=self.root)
        with self.assertRaises(StudyError) as caught:
            sa.plan(self.root, [])
        self.assertIn("corrections.json", str(caught.exception))

    def test_the_weather_table_alone(self):
        self.write("station.csv", weather_bytes())
        rows = self.plan()
        self.assertEqual((rows[0].status, rows[0].day, rows[0].pid, rows[0].days, rows[0].people), (READY, None, None, [], []))
        self.assertIn("whole study", rows[0].why)
        self.assertEqual(self.copy(rows).summary, "1 file was added to the study.")
        self.assertEqual(self.plan()[0].status, THERE)

    def test_planning_can_be_stopped(self):
        self.downloads_of_two_walks()
        items = self.recognise()
        count = []
        sa.plan(self.root, items, cancelled=lambda: count.append(1) and False)
        for stop_at in (1, 2, len(count) // 2, len(count)):
            seen = []
            sa._CACHE.clear()
            with self.assertRaises(study_scan.StudyCancelled):
                sa.plan(self.root, items, cancelled=lambda: seen.append(1) or len(seen) >= stop_at)
        told = []
        sa.plan(self.root, items, progress=lambda share, sentence: told.append(share))
        self.assertEqual((told, told[-1]), (sorted(told), 1.0))


# ---------------------------------------------------------------------------------------------------------------------------------- the plan is what is read
class LayoutOfTheScan(AddCase):
    def test_the_folder_names_of_new_folders_are_read_by_the_scan(self):
        self.assertEqual({source: study_scan.source_of_folder(sa._FOLDER_NAMES[source]) for source in sa.PERSON_KINDS},
                         {"eye": "eye", "gps": "gps", "wrist": "wrist"})
        self.assertTrue(study_scan.is_air_folder(sa._FOLDER_NAMES["air"]))
        self.assertTrue(study_scan.is_left_out(sa.TEMP_PREFIX + "0.part"))
        self.assertIsNone(study_scan.source_of_folder(sa._FOLDER_NAMES["air"]))

    def test_the_plan_names_exactly_the_places_that_the_scan_reads_afterwards(self):
        days = [ss.Day(ss.DAY1, [ss.Person("p5", "10:00", eye=False, wrist="none", gps_folder="gps data"),
                                 ss.Person("P02", "12:00", gps=False, wrist="none", eye_folder="Eye_Tracker"),
                                 ss.Person("P03", "14:00", eye_folder=None, gps_folder=None, wrist="none"),
                                 ss.Person("P04", "16:00", eye=False)], air_folder=None),
                ss.Day(ss.DAY2, [ss.Person("P06", "09:00")], air=None)]
        built = ss.build_study(self.root, days)
        (built.person("p5").folder / "Eye_Tracker").mkdir()
        (built.data / ss.DAY2 / "Atmo sensor").mkdir()
        before = study_scan.scan_study(self.root)

        self.write("p5.zip", export_bytes("rec-p5", at("10:00") + 30))
        self.band("p5band", "synthetic-band-P05", "10:00")
        self.write("p02.gpx", gpx_bytes(points_of(at("12:00"), seed=2)))
        self.band("p02band", "synthetic-band-two", "12:00")
        self.band("p03band", "synthetic-band-P03", "14:00")
        self.write("p04.zip", export_bytes("rec-p04", at("16:00") + 30))
        self.band("p04more", "synthetic-band-2031-03-04-P04", "16:00", streams=[("met", "met")])
        self.write("air2.csv", air_bytes(ss.DAY2, walks=(built.person("P06").points,)))
        rows = self.plan()
        self.assertEqual([r.status for r in rows], [READY] * len(rows), [(r.item.name, r.pid, r.reason or r.why) for r in rows])
        base = "Study_Data/310304"
        where = sorted((r.item.kind, r.pid or "", r.where) for r in rows)
        self.assertEqual(where, sorted([
            ("eye", "P05", f"{base}/p5/Eye_Tracker"), ("wrist", "P05", f"{base}/p5/empatica"),
            ("gps", "P02", f"{base}/P02/gps"), ("wrist", "P02", f"{base}/P02/empatica"),
            ("wrist", "P03", f"{base}/P03/empatica"),
            ("eye", "P04", f"{base}/P04/eyetracker"), ("wrist", "P04", f"{base}/P04/Empatica"),
            ("air", "", "Study_Data/310305/Atmo sensor")]))
        for r in rows:
            self.assertEqual([os.path.dirname(t.destination) for t in r.files], [str(self.root / r.where)] * len(r.files))

        report = self.copy(rows)
        self.assertEqual((report.not_added, report.files_added), ([], sum(len(r.files) for r in rows)))
        self.assert_copies(report, rows)
        after = study_scan.scan_study(self.root)
        old = {(p.pid, f.code, f.text) for p in before.participants for f in p.findings}
        new = {(p.pid, f.code, f.text) for p in after.participants for f in p.findings}
        self.assertEqual(new - old, set(), "the added files bring new findings")
        self.assertEqual({(p.pid, f.code) for p in after.participants for f in p.findings if f.code != "NAME_CHANGED"}, set())
        self.assertEqual(after.findings, before.findings)
        for participant in after.participants:
            for source, state in participant.sources.items():
                if source == "weather":
                    continue
                planned = {t.destination for r in rows if r.item.kind == source and r.day == participant.day and r.pid in (None, participant.pid)
                           for t in r.files}
                self.assertLessEqual(planned, set(state.files), (participant.pid, source))
                old_files = set(next(p for p in before.participants if p.pid == participant.pid).sources[source].files)
                self.assertEqual(set(state.files), planned | old_files, (participant.pid, source))
        self.assertEqual({s.status for p in after.participants for s in p.sources.values()}, {"ok"})

    def test_files_directly_in_a_participant_folder_take_their_place(self):
        built = ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", eye_folder=None, gps_folder=None, wrist_folder=None)], air_folder=None)])
        truth = built.person("P01")
        self.gps("other.gpx", seed=9)
        self.eye("other.zip")
        self.band("band", f"synthetic-band-{D1}-P01", streams=ss.WRIST_STREAMS[:1])
        self.write("day.csv", air_bytes(hours=("07:00", "09:00")))
        items = self.recognise()
        suggested = self.plan(items)                          # P01 has files already, so nothing of this is suggested to P01 by its time
        self.assertEqual({(r.item.kind, r.pid) for r in suggested if r.item.kind in ("eye", "gps")}, {("eye", "P02"), ("gps", "P02")})
        rows = self.plan(items, {i: ("P01", None) for i, item in enumerate(items) if item.kind in ("eye", "gps")})
        self.assertEqual([r.status for r in rows], [BLOCKED] * 4, [r.reason for r in rows])
        self.assertIn(truth.gpx_path.name, self.row(rows, "gps").reason)
        self.assertIn(truth.zip_path.name, self.row(rows, "eye").reason)
        self.assertIn("pulse-rate", self.row(rows, "wrist").reason)
        self.assertIn(truth.wrist_files[0].name, self.row(rows, "wrist").reason)
        self.assertIn(built.air[D1].name, self.row(rows, "air").reason)
        for r in rows:
            self.assertIn("move the old file out of the study folder yourself", r.reason)
        self.assertEqual(self.copy(rows).files_added, 0)

    def test_a_data_folder_two_levels_down_receives_the_files(self):
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01")])], data_folder="project/Study_Data")
        self.gps("new.gpx", "10:00", D2)
        self.eye("new.zip", "10:00", D2)
        rows = self.plan()
        self.assertEqual({(r.status, r.pid, r.where.rsplit("/", 1)[0]) for r in rows}, {(READY, "P02", "project/Study_Data/310305/P02")})
        self.assertEqual(self.copy(rows).files_added, 2)
        self.assertIn(("P02", D2), [(p.pid, p.day) for p in study_scan.scan_study(self.root).participants])


# ---------------------------------------------------------------------------------------------------------------------------------- suggestions
class Suggestions(AddCase):
    def study(self, *people, **day):
        return ss.build_study(self.root, [ss.Day(ss.DAY1, list(people), **day)])

    def test_an_eye_export_goes_to_the_one_without_one_whose_walk_it_covers(self):
        self.study(ss.Person("P01", "10:00", eye=False, wrist="none"), ss.Person("P02", "13:30", eye=False))
        self.eye()
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid, row.day, row.people), (READY, "P01", D1, ["P01", "P02"]))
        self.assertIn("without an eye-tracker export", row.why)

    def test_an_eye_export_goes_by_the_worn_wristband_when_there_is_no_walk(self):
        self.study(ss.Person("P01", "10:00", eye=False, gps=False), ss.Person("P02", "13:30", eye=False, gps=False, wrist="not_worn"))
        self.eye("a.zip", "10:00")
        self.eye("b.zip", "13:30")
        rows = self.plan()
        self.assertEqual([(r.status, r.pid) for r in rows], [(READY, "P01"), (NEEDS, None)])

    def test_two_who_walked_together_are_not_guessed(self):
        self.study(ss.Person("P01", "10:00", eye=False), ss.Person("P02", "10:02", eye=False))
        self.eye()
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid, row.people, row.where, row.files), (NEEDS, None, ["P01", "P02"], "", []))
        self.assertEqual(row.why, "More than one participant fits (P01, P02), so none is chosen.")
        self.assertIn("Choose the participant", row.reason)

    def test_two_new_files_for_one_empty_place_are_not_guessed(self):
        self.study(ss.Person("P01", "10:00", eye=False))
        self.eye("a.zip")
        self.eye("b.zip", "10:02")
        rows = self.plan()
        self.assertEqual([(r.status, r.pid) for r in rows], [(NEEDS, None)] * 2)
        self.assertIn("More than one new file would fit P01", rows[0].why)

    def test_the_same_file_twice_is_one_file(self):
        self.study(ss.Person("P01", "10:00", eye=False))
        data = self.eye("a.zip").read_bytes()
        self.write("a (1).zip", data)
        rows = self.plan()
        self.assertEqual([(r.status, r.pid) for r in rows], [(READY, "P01"), (THERE, "P01")], [r.reason for r in rows])
        self.assertIn("Another item of this list", rows[1].reason)
        self.assertEqual(self.copy(rows).files_added, 1)

    def test_a_recording_that_the_study_holds_names_its_participant(self):
        built = self.study(ss.Person("P01", "10:00"), ss.Person("P02", "13:30", eye=False))
        self.eye("again.zip", "13:30", recording_id=f"synthetic-recording-{ss.DAY1}_P01")
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid), (BLOCKED, "P01"))
        self.assertIn("the same recording id", row.why)
        self.assertIn(built.person("P01").zip_path.name, row.reason)
        row = self.plan(choices={0: ("P02", None)})[0]
        self.assertEqual((row.status, row.pid, row.chosen), (READY, "P02", True))
        self.assertIn("same recording id with P01", row.why)

    def test_a_gps_track_goes_to_the_one_whose_eye_recording_it_covers(self):
        self.study(ss.Person("P01", "10:00", gps=False), ss.Person("P02", "13:30", eye=False, gps=False))
        self.gps("a.gpx", "10:00", seed=5)
        self.gps("b.gpx", "13:30", seed=6)                   # only a wristband there: not enough for a track
        rows = self.plan()
        self.assertEqual([(r.status, r.pid) for r in rows], [(READY, "P01"), (NEEDS, None)])
        self.assertIn("whose eye recording", rows[0].why)

    def test_a_participant_who_has_the_file_already_is_not_suggested(self):
        self.study(ss.Person("P01", "10:00"))
        self.gps("a.gpx", seed=5)
        self.eye("a.zip")
        rows = self.plan()
        self.assertEqual(sorted((r.item.kind, r.pid) for r in rows), [("eye", "P02"), ("gps", "P02")])      # new files of one time: a new number

    def test_wristband_tables_follow_the_band_id_then_the_number_at_its_end(self):
        self.study(ss.Person("P01", "10:00", wrist_id="band-of-one"), ss.Person("P02", "13:30", wrist="none"))
        self.band("a", "band-of-one", "13:30", streams=[("met", "met")])                  # the id wins over the time
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid), (READY, "P01"))
        self.assertIn("same wristband id", row.why)
        (self.downloads / "a" / f"band-of-one_{D1}_met.csv").unlink()
        for band in ("x-P02", "x_p2", "P002", "site 1 p02"):
            with self.subTest(band):
                files = self.band("b", band, "10:00", streams=[("met", "met")])           # the number wins over the time
                row = self.plan()[0]
                self.assertEqual((row.status, row.pid), (READY, "P02"), row.reason)
                self.assertIn("ends in P02", row.why)
                files[0].unlink()
        self.assertEqual([sa._code(x) for x in ("xp02", "P02x", "band", "")], [None] * 4)

    def test_a_band_id_and_a_number_that_disagree_are_not_guessed(self):
        self.study(ss.Person("P01", "10:00", wrist_id="band-P02"), ss.Person("P02", "13:30", wrist="none"))
        self.band("a", "band-P02", streams=[("met", "met")])
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid), (NEEDS, None))
        self.assertIn("(P01, P02)", row.why)

    def test_wristband_tables_without_a_known_number_go_by_the_time(self):
        self.study(ss.Person("P01", "10:00", wrist="none"), ss.Person("P02", "13:30"))
        self.band("a", "stranger", "10:00")
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid), (READY, "P01"))
        self.assertIn("without wristband files", row.why)

    def test_a_band_worn_through_two_walks_is_not_guessed(self):
        self.study(ss.Person("P01", "10:00", wrist="none"), ss.Person("P02", "11:00", wrist="none"))
        self.band("a", "stranger", "10:00", pad_min=70)
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid), (NEEDS, None))
        self.assertIn("(P01, P02)", row.why)

    def test_tables_named_by_their_number_keep_the_place_before_others(self):
        self.study(ss.Person("P01", "10:00", wrist="none"))
        self.band("a", "band-P01", streams=ss.WRIST_STREAMS[:1])
        self.band("b", "stranger")
        rows = self.plan()
        named, other = (next(r for r in rows if r.item.wrist_id == band) for band in ("band-P01", "stranger"))
        self.assertEqual((named.status, named.pid), (READY, "P01"), named.reason)
        self.assertEqual((other.status, other.pid), (NEEDS, None))

    def test_a_file_that_may_belong_to_a_new_participant_is_not_guessed(self):
        self.study(ss.Person("P01", "10:00", eye=False))
        self.eye("a.zip")                                    # fits P01 ...
        self.gps("b.gpx", seed=7)                            # ... but this second track of the same time is somebody else's
        rows = self.plan()
        self.assertEqual([(r.status, r.pid) for r in rows], [(NEEDS, None)] * 2)
        self.assertIn("or to a new participant", self.row(rows, "eye").why)

    def test_no_suggestion_goes_against_a_choice_of_the_person(self):
        self.study(ss.Person("P01", "10:00", eye=False), ss.Person("P02", "13:30", eye=False))
        self.eye("fits-p01.zip")
        self.eye("fits-nobody.zip", "16:00")
        items = self.recognise()
        index = {item.name: i for i, item in enumerate(items)}
        rows = self.plan(items, {index["fits-nobody.zip"]: ("P01", None)})
        self.assertEqual((rows[index["fits-nobody.zip"]].status, rows[index["fits-nobody.zip"]].pid), (READY, "P01"))
        other = rows[index["fits-p01.zip"]]
        self.assertEqual((other.status, other.pid), (NEEDS, None))
        rows = self.plan(items, {index["fits-nobody.zip"]: ("P02", None)})
        self.assertEqual({r.item.name: (r.status, r.pid) for r in rows}, {"fits-p01.zip": (READY, "P01"), "fits-nobody.zip": (READY, "P02")})

    def test_a_choice_settles_what_another_file_may_be(self):
        self.study(ss.Person("P01", "10:00", eye=False))
        self.eye("a.zip")
        self.gps("b.gpx", seed=7)
        items = self.recognise()
        index = {item.name: i for i, item in enumerate(items)}
        rows = self.plan(items, {index["b.gpx"]: ("P02", None)})
        self.assertEqual((rows[index["a.zip"]].status, rows[index["a.zip"]].pid), (NEEDS, None))      # it may be P02's too
        rows = self.plan(items, {index["b.gpx"]: ("P01", None)})
        self.assertEqual((rows[index["a.zip"]].status, rows[index["a.zip"]].pid), (READY, "P01"))

    def test_files_of_another_day_fit_nobody_of_this_one(self):
        self.study(ss.Person("P01", "10:00", eye=False, wrist="none"))
        self.eye("a.zip", day=D2)
        row = self.plan()[0]
        self.assertEqual((row.status, row.day, row.pid, row.people, row.new_people, row.days), (NEEDS, D2, None, [], ["P02"], [D1, D2]))

    def test_a_file_over_two_days_goes_to_the_day_it_starts(self):
        self.gps("night.gpx", "23:50", D1, minutes=20)
        self.write("air.csv", air_bytes(hours=("23:00", "23:59")))
        rows = self.plan()
        track = self.row(rows, "gps")
        self.assertEqual((track.day, track.days), (D1, [D1, D2]))
        self.assertIn("It starts on 4 Mar 2031 and ends on 5 Mar 2031; it is filed under the day it starts.", track.why)
        self.assertIn("on 4 Mar 2031 to 00:10 on 5 Mar 2031", track.item.detail)
        air = self.row(rows, "air")
        self.assertEqual((air.day, air.pid, air.why), (D1, None, "The day on which its measurements start."))

    def test_air_and_weather_never_have_a_participant(self):
        self.study(ss.Person("P01"), air=None, air_folder=None)
        self.write("air.csv", air_bytes())
        self.write("w.csv", weather_bytes(ss.DAY2))
        rows = self.plan(choices={0: ("P01", None), 1: ("P01", D2)})
        self.assertEqual([(r.status, r.pid, r.people, r.new_people) for r in rows], [(READY, None, [], [])] * 2)
        self.assertEqual(self.row(rows, "weather").day, None)


class NewNumbers(AddCase):
    def two_files(self, tag: str, clock: str, day: str = D3, seed: int = 1):
        self.eye(f"{tag}.zip", clock, day)
        self.gps(f"{tag}.gpx", clock, day, seed)

    def numbers(self, rows) -> dict:
        return {r.item.name: r.pid for r in rows}

    def test_the_next_number_of_the_whole_study(self):
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01")]), ss.Day(ss.DAY2, [ss.Person("P07")])])
        self.two_files("b", "13:00", seed=2)
        self.two_files("a", "09:00")
        rows = self.plan()
        self.assertEqual(self.numbers(rows), {"a.zip": "P08", "a.gpx": "P08", "b.zip": "P09", "b.gpx": "P09"})
        self.assertEqual(rows[0].new_people, ["P08", "P09", "P10"])
        self.assertEqual({r.status for r in rows}, {READY})

    def test_the_number_at_the_end_of_the_band_id_when_nobody_has_it(self):
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P02")])])
        self.two_files("a", "09:00")
        self.band("a", "band-P05", "09:00", D3)
        self.two_files("b", "13:00", seed=2)
        self.band("b", "band-P02", "13:00", D3)              # P02 walked on another day
        rows = self.plan()
        self.assertEqual({(r.item.kind, r.item.name[0] if r.item.kind != "wrist" else r.item.wrist_id, r.pid) for r in rows},
                         {("eye", "a", "P05"), ("gps", "a", "P05"), ("wrist", "band-P05", "P05"),
                          ("eye", "b", "P06"), ("gps", "b", "P06"), ("wrist", "band-P02", "P06")})

    def test_one_file_alone_gets_no_number_but_is_offered_the_band_s(self):
        self.band("a", "band-P05")
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid, row.new_people), (NEEDS, None, ["P05", "P01"]))     # the band's number, then the next free one

    def test_two_who_walk_at_the_same_time_are_not_sorted(self):
        self.two_files("a", "09:00")
        self.two_files("b", "09:01", seed=2)
        rows = self.plan()
        self.assertEqual({(r.status, r.pid) for r in rows}, {(NEEDS, None)})

    def test_a_band_worn_all_day_joins_nobody_and_keeps_two_walks_apart(self):
        self.two_files("a", "09:00")
        self.two_files("b", "13:00", seed=2)
        self.band("long", "stranger", "09:00", D3, minutes=260)
        rows = self.plan()
        self.assertEqual(self.numbers(rows), {"a.zip": "P01", "a.gpx": "P01", "b.zip": "P02", "b.gpx": "P02",
                                              f"Wristband stranger, 6 Mar 2031 (3 tables)": None})

    def test_a_chosen_number_is_not_given_to_files_of_another_day(self):
        self.two_files("a", "09:00")
        self.gps("other.gpx", day=D1, seed=3)
        rows = self.plan()
        other = self.row(rows, "gps", "other").index
        rows = self.plan([r.item for r in rows], choices={other: ("P01", None)})
        self.assertEqual(self.numbers(rows), {"a.zip": "P02", "a.gpx": "P02", "other.gpx": "P01"})
        self.assertEqual({r.status for r in rows}, {READY})


class Choices(AddCase):
    def setUp(self):
        super().setUp()
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", gps=False), ss.Person("P02", "13:30", gps=False)]),
                                   ss.Day(ss.DAY2, [ss.Person("P03", "09:00")])])
        self.track = self.gps("new.gpx", "16:00")
        self.items = self.recognise()

    def one(self, pid, day=None):
        return self.plan(self.items, choices={0: (pid, day)})[0]

    def test_a_choice_replaces_the_suggestion_and_the_status_is_worked_out_again(self):
        row = self.plan(self.items)[0]
        self.assertEqual((row.status, row.pid, row.chosen, row.new_people, row.people), (NEEDS, None, False, ["P04"], ["P01", "P02"]))
        row = self.one("P02")
        self.assertEqual((row.status, row.pid, row.day, row.chosen, row.why), (READY, "P02", D1, True, "Chosen by you."))
        self.assertEqual(self.destinations(row), ["Study_Data/310304/P02/gps/new.gpx"])
        row = self.one("p4")
        self.assertEqual((row.status, row.pid, row.where, row.new_people), (READY, "P04", "Study_Data/310304/P04/gps", ["P04", "P05"]))
        row = self.one(None)
        self.assertEqual((row.status, row.pid, row.chosen), (NEEDS, None, True))

    def test_choices_that_cannot_be(self):
        for pid, day, words in (("abc", None, "not a participant number"), ("P03", None, "already used on 5 Mar 2031"),
                                ("P02", D2, "already used on 4 Mar 2031"), ("P02", "2019-01-01", "No day folder can be made"),
                                ("P02", "tomorrow", "No day folder can be made")):
            with self.subTest(pid=pid, day=day):
                row = self.one(pid, day)
                self.assertEqual((row.status, row.files), (BLOCKED, []))
                self.assertIn(words, row.reason)

    def test_another_day_may_be_chosen(self):
        row = self.one("P03", D2)
        self.assertEqual((row.status, row.day), (BLOCKED, D2))        # P03 has a track already
        row = self.one("P04", D3)
        self.assertEqual((row.status, row.where, row.days), (READY, "Study_Data/310306/P04/gps", [D1, D2, D3]))
        self.assertEqual(self.copy([row]).files_added, 1)
        self.assertIn(("P04", D3), [(p.pid, p.day) for p in study_scan.scan_study(self.root).participants])

    def test_a_clock_that_was_wrong_can_be_put_right_by_choosing_the_day(self):
        self.gps("old.gpx", "10:00", "2019-06-01")
        rows = self.plan()
        old = self.row(rows, "gps", "old")
        self.assertEqual(old.status, BLOCKED)
        self.assertIn("The clock of the device was probably wrong", old.reason)
        self.assertEqual(old.days, [D1, D2])
        old = self.row(self.plan([r.item for r in rows], {old.index: ("P01", D1)}), "gps", "old")
        self.assertEqual(old.status, READY)


# ---------------------------------------------------------------------------------------------------------------------------------- blocked
class Blocked(AddCase):
    def study(self, *people, **day):
        return ss.build_study(self.root, [ss.Day(ss.DAY1, list(people) or [ss.Person("P01", gps=False)], **day)])

    def blocked(self, rows, *words):
        for r in rows:
            self.assertEqual(r.status, BLOCKED, (r.item.name, r.status, r.reason))
            for word in words:
                self.assertIn(word, r.reason)
        report = self.copy(rows)
        self.assertEqual((report.files_added, [n.reason for n in report.not_added]), (0, [r.reason for r in rows]))

    def test_two_items_of_one_list_for_one_place(self):
        self.study(ss.Person("P01", gps=False, eye=False, wrist="none"), air=None, air_folder=None)
        self.gps("a.gpx", seed=1)
        self.gps("b.gpx", seed=2)
        self.write("d1.csv", air_bytes())
        self.write("d2.csv", air_bytes(hours=("07:00", "08:00")))
        self.band("w1", "band-a", streams=ss.WRIST_STREAMS[:1])
        self.band("w2", "band-a", day=D2, streams=ss.WRIST_STREAMS[:1])
        items = self.recognise()
        choices = {i: ("P01", D1) for i, item in enumerate(items) if item.kind in ("gps", "wrist")}
        rows = self.plan(items, choices)
        self.assertEqual({r.status for r in rows}, {BLOCKED}, [(r.item.name, r.status) for r in rows])
        first, second = (r for r in rows if r.item.kind == "gps")
        self.assertIn(second.item.name, first.reason)
        self.assertIn(first.item.name, second.reason)
        self.assertIn("Another item of this list wants the same place", first.reason)
        leave = {second.index} | {r.index for r in rows if r.item.kind != "gps"}
        rows = self.plan(items, choices, leave_out=leave)
        self.assertEqual({r.index: r.status for r in rows if r.item.kind == "gps"}, {first.index: READY, second.index: READY})
        self.assertEqual(self.copy([r for r in rows if r.index not in leave]).files_added, 1)

    def test_two_weather_tables_of_one_name(self):
        self.write("a/station.csv", weather_bytes())
        self.write("b/station.csv", weather_bytes(ss.DAY2))
        rows = self.plan()
        self.blocked(rows, "Another item of this list wants the same place")

    def test_one_number_for_two_days_in_one_list(self):
        self.gps("a.gpx", day=D1)
        self.gps("b.gpx", day=D2)
        rows = self.plan(choices={0: ("P01", None), 1: ("P01", None)})
        self.blocked(rows, "meant for more than one day (4 Mar 2031, 5 Mar 2031)")
        rows = self.plan(choices={0: ("P01", None), 1: ("P01", None)}, leave_out=[1])
        self.assertEqual(rows[0].status, READY)

    def test_a_number_of_another_day(self):
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01")])])
        self.gps("a.gpx", day=D2)
        self.blocked(self.plan(choices={0: ("P01", None)}), "The number P01 is already used on 4 Mar 2031")

    def test_tables_of_a_second_wristband(self):
        built = self.study(ss.Person("P01"), ss.Person("P02", "13:30", wrist="none"))
        self.band("a", "another-band", streams=[("met", "met")])
        rows = self.plan(choices={0: ("P01", None)})
        self.blocked(rows, "another wristband", built.person("P01").wrist_files[0].name.split("_")[0], "another-band")
        self.band("b", "third-band", "13:30", streams=[("eda", "eda_scl_usiemens")])
        items = self.recognise()
        self.blocked(self.plan(items, {0: ("P02", None), 1: ("P02", None)}), "tables of different wristbands (another-band, third-band)")
        rows = self.plan(items, {0: ("P02", None), 1: ("P02", None)}, leave_out=[0])
        self.assertEqual(rows[1].status, READY)

    def test_two_folders_for_one_device_and_two_files_there_already(self):
        built = self.study(ss.Person("P01", two_gpx=True))
        (built.person("P01").folder / "Eye Tracker 2").mkdir()
        self.gps("a.gpx", seed=5)
        self.eye("a.zip")
        rows = self.plan(choices={0: ("P01", None), 1: ("P01", None)})
        self.assertIn("2 folders for the eye tracker (Eye Tracker 2, Eyetracker)", self.row(rows, "eye").reason)
        self.assertIn("already has a GPS file: second_", self.row(rows, "gps").reason)
        self.blocked(rows)

    def test_two_folders_for_one_number_on_one_day(self):
        self.study(ss.Person("P01", gps=False), ss.Person("p1", "13:30", gps=False))
        self.gps("a.gpx", seed=5)
        self.blocked(self.plan(choices={0: ("P01", None)}), "More than one folder stands for P01")

    def test_a_file_where_a_folder_is_needed_and_a_folder_where_the_file_goes(self):
        built = self.study(ss.Person("P01", gps=False))
        self.write("gps", "not a folder", base=built.person("P01").folder)
        self.gps("a.gpx", seed=5)
        self.blocked(self.plan(choices={0: ("P01", None)}), "A file named gps is where the study needs a folder")
        (built.person("P01").folder / "gps").unlink()
        (built.person("P01").folder / "GPS" / "a.gpx").mkdir(parents=True)
        rows = self.plan(choices={0: ("P01", None)})
        self.assertEqual(rows[0].status, BLOCKED, rows[0].reason)
        self.assertIn("a.gpx already lies in that folder", rows[0].reason)
        self.assertEqual(self.copy(rows).files_added, 0)

    def test_a_file_of_that_name_that_the_scan_does_not_count(self):
        self.write("_gazewake/weather/station.csv", weather_bytes(ss.DAY2), base=self.root)
        self.write("station.csv", weather_bytes())
        self.blocked(self.plan(), "station.csv already lies in that folder and holds something else", "Nothing is ever replaced")

    def test_a_linked_destination(self):
        built = self.study(ss.Person("P01", gps=False))
        outside = self.tmp / "outside"
        outside.mkdir()
        self.junction(outside, built.person("P01").folder / "gps")
        self.junction(outside, built.data / ss.DAY1 / "P02")
        self.junction(outside, built.data / DAY3)
        self.gps("a.gpx", seed=5)
        self.gps("b.gpx", seed=6)
        self.gps("c.gpx", "10:00", D3)
        rows = self.plan(choices={0: ("P01", None), 1: ("P02", None), 2: ("P04", None)})
        self.assertEqual([r.status for r in rows], [BLOCKED] * 3, [r.reason for r in rows])
        self.assertTrue(all("is a link to another place" in r.reason for r in rows), [r.reason for r in rows])
        self.assertEqual(self.copy(rows).files_added, 0)
        self.assertEqual(os.listdir(outside), [])

    def test_a_linked_own_folder(self):
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01")])], weather=False)
        outside = self.tmp / "outside"
        outside.mkdir()
        self.write("station.csv", weather_bytes())
        items = self.recognise()
        (self.root / "_gazewake").mkdir()
        self.junction(outside, self.root / "_gazewake" / "weather")
        self.blocked(self.plan(items), "link to another place")
        self.assertEqual(os.listdir(outside), [])

    def test_a_place_outside_the_study_folder(self):
        self.study()
        info = study_scan.scan_study(self.root)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        forged = StudyInfo(info.root, str(elsewhere), info.settings)
        self.gps("a.gpx", seed=5)
        row = sa.plan(forged, self.recognise(), {0: ("P01", None)})[0]
        self.assertEqual(row.status, BLOCKED)
        self.assertIn("outside the study folder", row.reason)
        self.assertEqual(sa.copy([row]).files_added, 0)
        self.assertEqual(os.listdir(elsewhere), [])
        gone = StudyInfo(info.root, str(self.tmp / "gone"), info.settings)
        with self.assertRaises(StudyError):
            sa.plan(gone, [])

    def test_names_that_cannot_be_used(self):
        self.study()
        start = at("10:00")
        data = next(iter(wrist_tables("band-b", start, streams=ss.WRIST_STREAMS[:1]).values()))
        self.write("names.zip", zip_bytes({f"d/a:b_{D1}_pulse-rate.csv": data}))
        hidden = self.write("~$walk.gpx", gpx_bytes(points_of(start)))
        underscore = self.write("_walk.gpx", gpx_bytes(points_of(start, seed=2)))
        items = self.recognise(self.downloads / "names.zip", hidden, underscore)
        self.assertEqual([i.problem for i in items], ["", "", ""])
        rows = self.plan(items, {i: (f"P0{i + 2}", None) for i in range(3)})
        self.assertIn("Windows cannot use this file name", rows[0].reason)
        for row in rows[1:]:
            self.assertIn("The study never reads files whose names begin with", row.reason)
        self.blocked(rows, "cannot be added")
        for name in ("CON", "nul.gpx", "com1.zip", "LPT9 .csv", "com\u00b9.csv", "a?.gpx", "a*.gpx", "a|b", 'a"b', "<a>", "a.", "a ", "..", ".", "",
                     "x" * 256 + ".gpx", "~$a.gpx", ".a", "_a", "desktop.ini", "a\x01b", "bad\udc80name.gpx"):
            self.assertTrue(sa._name_problem(name), repr(name))
        for name in ("walk.gpx", "console.gpx", "com10.zip", "a b (1).csv", "x" * 200 + ".gpx", "caf\u00e9.gpx"):
            self.assertEqual(sa._name_problem(name), "", name)

    def test_a_file_that_changed_or_went_away_after_it_was_looked_at(self):
        self.study()
        track = self.gps("a.gpx", seed=5)
        items = self.recognise()
        track.write_bytes(track.read_bytes() + b"\n")
        self.blocked(self.plan(items, {0: ("P01", None)}), "has changed since it was looked at")
        track.unlink()
        self.blocked(self.plan(items, {0: ("P01", None)}), "is no longer there")

    def test_folders_that_cannot_be_read(self):
        built = self.study()
        self.gps("a.gpx", seed=5)
        self.write("air.csv", air_bytes(hours=("07:00", "08:00")))
        items = self.recognise()
        real = os.scandir
        for locked, words in ((str(built.person("P01").folder), "The folder P01 cannot be read"),
                              (str(built.data / ss.DAY1), "The day folder 310304 cannot be read"),
                              (str(built.data / ss.DAY1 / "Atmotube"), "could not be read")):
            with self.subTest(words):
                def scandir(path, locked=locked):
                    if os.fspath(path) == locked:
                        raise PermissionError("no")
                    return real(path)
                with mock.patch.object(study_scan.os, "scandir", scandir):
                    rows = sa.plan(self.root, items, {0: ("P01", D1)})
                bad = [r for r in rows if words in r.reason]
                self.assertTrue(bad, [r.reason for r in rows])
                self.assertEqual({r.status for r in bad}, {BLOCKED})

    def test_a_file_without_a_day(self):
        self.study()
        self.write("band_2031-02-30_pulse-rate.csv", ss.wrist_csv("pulse_rate_bpm", "band", []))
        row = self.plan()[0]
        self.assertEqual((row.item.problem, row.day, row.status), ("", None, BLOCKED))
        self.assertIn("The day of this file is not known", row.reason)
        row = self.plan([row.item], {0: ("P01", D1)})[0]
        self.assertEqual(row.status, BLOCKED)                 # P01 has a pulse table already
        row = self.plan([row.item], {0: ("P02", D1)})[0]
        self.assertEqual(row.status, READY)


# ---------------------------------------------------------------------------------------------------------------------------------- already there
class AlreadyThere(AddCase):
    def setUp(self):
        super().setUp()
        start = at("10:00")
        self.export = export_bytes("synthetic-recording-held", start + 30)
        self.built = ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", eye=False), ss.Person("P02", "13:30", eye=False)])])
        self.held = self.write("Eyetracker/kept.zip", self.export, base=self.built.person("P01").folder)

    def test_the_same_content_under_another_name(self):
        self.write("again.zip", self.export)
        self.write("track again.gpx", self.built.person("P01").gpx_path.read_bytes())
        self.write("air again.csv", self.built.air[D1].read_bytes())
        self.write("weather again.csv", self.built.weather.read_bytes())
        self.write_all("band", {p.name: p.read_bytes() for p in self.built.person("P01").wrist_files})
        rows = self.plan()
        self.assertEqual([r.status for r in rows], [THERE] * 5, [(r.item.name, r.reason) for r in rows])
        eye = self.row(rows, "eye")
        self.assertEqual((eye.pid, eye.day, eye.where, eye.to_copy, eye.bytes_to_copy), ("P01", D1, "Study_Data/310304/P01/Eyetracker", [], 0))
        self.assertEqual([(t.destination, t.present) for t in eye.files], [(str(self.held), True)])
        self.assertIn("already in the study, with P01 on 4 Mar 2031", eye.reason)
        self.assertEqual((self.row(rows, "air").day, self.row(rows, "air").where), (D1, "Study_Data/310304/Atmotube"))
        self.assertEqual(self.row(rows, "weather").where, "_gazewake/weather")
        self.assertEqual([t.present for t in self.row(rows, "wrist").files], [True] * 3)
        report = self.copy(rows)
        self.assertEqual((report.files_added, len(report.not_added)), (0, 5))

    def test_the_person_s_choice_of_another_participant_counts(self):
        self.write("track again.gpx", self.built.person("P01").gpx_path.read_bytes())
        self.built.person("P02").gpx_path.unlink()
        self.write("again.zip", self.export)
        items = self.recognise()
        index = {item.kind: i for i, item in enumerate(items)}
        rows = self.plan(items, {index["gps"]: ("P02", None), index["eye"]: ("P02", None)})
        self.assertEqual([r.status for r in rows], [READY, READY], [r.reason for r in rows])
        self.assertIn("The same data are already in the study with P01", self.row(rows, "gps").why)
        self.assertNotIn("report", self.row(rows, "gps").why)                       # two who walked together may share a track
        self.assertIn("the study check will report it", self.row(rows, "eye").why)
        self.assertEqual(self.copy(rows).files_added, 2)
        info = study_scan.scan_study(self.root)
        self.assertEqual(sorted((p.pid, f.code) for p in info.participants for f in p.findings if f.code == "DUPLICATE"),
                         [("P01", "DUPLICATE"), ("P02", "DUPLICATE")])
        rows = self.plan(items, {index["gps"]: ("P01", None), index["eye"]: ("P01", None)})
        self.assertEqual([r.status for r in rows], [THERE] * 2)
        self.assertTrue(all(r.why == "Chosen by you." for r in rows))

    def test_a_choice_without_a_day_means_the_day_of_the_file(self):
        track = gpx_bytes(points_of(at("16:00"), seed=8))
        self.write(f"Study_Data/{ss.DAY2}/P09/gps/put_here_by_mistake.gpx", track, base=self.root)
        self.write("track.gpx", track)
        self.built.person("P02").gpx_path.unlink()
        items = self.recognise()
        row = self.plan(items)[0]
        self.assertEqual((row.status, row.pid, row.day, row.days), (THERE, "P09", D2, [D1, D2]))
        row = self.plan(items, {0: ("P02", None)})[0]
        self.assertEqual((row.status, row.pid, row.day, row.where), (READY, "P02", D1, "Study_Data/310304/P02/GPS"), row.reason)    # its own folder
        self.assertIn("already in the study with P09 on 5 Mar 2031", row.why)

    def test_weather_held_by_the_older_program_and_air_of_another_day(self):
        older = self.write("database/work/reference/klima_x.csv", weather_bytes(ss.DAY2), base=self.root)
        self.write("same.csv", older.read_bytes())
        self.write("air.csv", self.built.air[D1].read_bytes())
        rows = self.plan()
        self.assertEqual([r.status for r in rows], [THERE] * 2, [r.reason for r in rows])
        self.assertEqual(self.row(rows, "weather").where, "database/work/reference")
        moved = self.plan([r.item for r in rows], {self.row(rows, "air").index: (None, D2)})
        self.assertEqual(self.row(moved, "air").status, READY)

    def test_twins_in_one_list(self):
        self.write("a/w.csv", weather_bytes(ss.DAY2))
        self.write("b/other name.csv", weather_bytes(ss.DAY2))
        self.write("a/day.csv", air_bytes(ss.DAY2))
        self.write("b/day copy.csv", air_bytes(ss.DAY2))
        rows = self.plan()
        self.assertEqual(sorted((r.item.kind, r.status) for r in rows), [("air", THERE), ("air", READY), ("weather", THERE), ("weather", READY)])
        for kind in ("air", "weather"):
            first = next(r for r in rows if r.item.kind == kind and r.status == READY)
            again = self.plan([r.item for r in rows], leave_out=[first.index])
            self.assertEqual([r.status for r in again if r.item.kind == kind], [READY, READY])
        self.assertEqual(self.copy(rows).files_added, 2)

    def test_only_the_missing_tables_of_a_wristband_are_added(self):
        truth = self.built.person("P01")
        files = {p.name: p.read_bytes() for p in truth.wrist_files}
        more = wrist_tables(f"synthetic-band-{D1}-P01", at("10:00"), streams=[("met", "met")])
        self.write_all("band", {**files, **more})
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid, len(row.files), len(row.to_copy)), (READY, "P01", 4, 1), row.reason)
        self.assertEqual(row.bytes_to_copy, len(next(iter(more.values()))))
        report = self.copy([row])
        self.assertEqual((report.files_added, report.bytes_copied), (1, row.bytes_to_copy))
        self.assertEqual(study_scan.scan_study(self.root).participants[0].sources["wrist"].status, "ok")
        self.assertEqual(self.plan()[0].status, THERE)


# ---------------------------------------------------------------------------------------------------------------------------------- copying
class CopyCase(AddCase):
    """A study with P01 and P02, who lack their eye exports and P02 the wristband; new files for both."""

    def setUp(self):
        super().setUp()
        self.built = ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", eye=False),
                                                                 ss.Person("P02", "13:30", eye=False, wrist="none")])])
        self.first = self.write("one.zip", export_bytes("rec-one", at("10:00") + 30, video=300_000))
        self.band("band", "band-P02", "13:30")
        self.items = self.recognise()
        self.rows = self.plan(self.items)
        self.assertEqual([(r.item.kind, r.status) for r in self.rows], [("eye", READY), ("wrist", READY)])
        self.eye_row, self.wrist_row = self.rows
        self.eye_target = Path(self.eye_row.files[0].destination)
        chunk = mock.patch.object(sa, "CHUNK", 8192)
        chunk.start()
        self.addCleanup(chunk.stop)

    def reason(self, report: sa.Report, row) -> str:
        return next(n.reason for n in report.not_added if n.index == row.index)


class Copying(CopyCase):
    def test_the_bytes_the_report_and_the_progress(self):
        told = []
        report = self.copy(self.rows, progress=lambda share, sentence: told.append((share, sentence)))
        self.assert_copies(report, self.rows)
        self.assertEqual([(a.kind, a.pid, a.day, len(a.files), a.name) for a in report.added],
                         [("eye", "P01", D1, 1, "one.zip"), ("wrist", "P02", D1, 3, self.wrist_row.item.name)])
        self.assertEqual((report.participants, report.files_added, report.not_added), ([("P01", D1), ("P02", D1)], 4, []))
        shares = [share for share, _ in told]
        self.assertEqual(shares, sorted(shares))
        self.assertAlmostEqual(shares[-1], 1.0)
        self.assertGreater(len(shares), 70)                                  # told while the large file is copied
        self.assertIn("Copying one.zip", {s for _, s in told})
        self.assertIn("Checking the copy of one.zip", {s for _, s in told})

    def test_the_downloads_are_only_opened_for_reading(self):
        modes = []

        def opened(path, mode="r", *args, **kwargs):
            modes.append((str(path), mode))
            return open(path, mode, *args, **kwargs)

        with mock.patch.object(sa, "open", opened, create=True):
            self.assertEqual(self.copy(self.rows).files_added, 4)
        sources = [m for path, m in modes if path.startswith(str(self.downloads))]
        self.assertTrue(sources)
        self.assertEqual(set(sources), {"rb"})
        written = {(path.startswith(str(self.root)), os.path.basename(path).startswith("~$"), m) for path, m in modes if m not in ("r", "rb")}
        self.assertEqual(written, {(True, True, "xb")})

    def test_the_temporary_file_is_invisible_to_a_scan_that_runs_meanwhile(self):
        before = study_scan.scan_study(self.root)
        seen = []

        def progress(_share, _sentence):
            if self.parts_left() and len(seen) < 3:
                seen.append((self.parts_left(), study_scan.scan_study(self.root)))

        self.assertEqual(self.copy(self.rows, progress=progress).files_added, 4)
        self.assertEqual(len(seen), 3)
        for parts, during in seen:
            self.assertEqual(len(parts), 1)
            self.assertTrue(os.path.basename(parts[0]).startswith(sa.TEMP_PREFIX))
            self.assertEqual(during.findings, before.findings)
            self.assertEqual(during.participants[0].sources["eye"].files, [])

    def test_only_the_ready_rows_are_copied(self):
        blocked = sa.Planned(7, self.eye_row.item, status=BLOCKED, reason="because")
        waiting = sa.Planned(8, self.eye_row.item, status=NEEDS, reason="choose")
        report = self.copy([blocked, self.wrist_row, waiting])
        self.assertEqual([a.index for a in report.added], [self.wrist_row.index])
        self.assertEqual([(n.index, n.reason) for n in report.not_added], [(7, "because"), (8, "choose")])
        self.assertEqual(report.summary, "3 files were added to the study. 2 items were not added.")
        self.assertFalse(self.eye_target.exists())
        self.assertEqual(self.copy([]).files_added, 0)

    def test_a_file_that_appeared_after_the_plan_is_never_replaced(self):
        self.write("surprise", b"someone else's", base=self.root)
        self.eye_target.parent.mkdir(parents=True)
        self.eye_target.write_bytes(b"someone else's")
        report = self.copy(self.rows)
        self.assertEqual(self.eye_target.read_bytes(), b"someone else's")
        self.assertEqual(report.files_added, 3)
        self.assertIn("one.zip", self.reason(report, self.eye_row))
        self.assertIn("move the old file out", self.reason(report, self.eye_row))

    def test_the_same_file_that_appeared_after_the_plan(self):
        self.eye_target.parent.mkdir(parents=True)
        self.eye_target.write_bytes(self.first.read_bytes())
        report = self.copy(self.rows)
        self.assertEqual(report.files_added, 3)
        self.assertIn("already holds this", self.reason(report, self.eye_row))

    def test_another_file_that_took_the_place_after_the_plan(self):
        other = self.write("Eyetracker/theirs.zip", b"PK-other", base=self.built.person("P01").folder)
        report = self.copy(self.rows)
        self.assertEqual((report.files_added, other.read_bytes()), (3, b"PK-other"))
        self.assertIn("theirs.zip", self.reason(report, self.eye_row))
        self.assertFalse(self.eye_target.exists())

    def branches(self):
        """The three ways of giving the finished copy its name: Windows; a second name for the file; a new file where there are no second names."""
        def no_links(*_args):
            raise OSError(errno.EPERM, "this drive knows no second names")
        yield "rename", [mock.patch.object(sa, "_WINDOWS", True)] if os.name == "nt" else []
        yield "link", [mock.patch.object(sa, "_WINDOWS", False)]
        yield "exclusive", [mock.patch.object(sa, "_WINDOWS", False), mock.patch.object(sa.os, "link", no_links)]

    def test_every_way_of_naming_the_copy_adds_it(self):
        for name, patches in self.branches():
            with self.subTest(name):
                for patch in patches:
                    patch.start()
                try:
                    report = self.copy([self.eye_row])
                    self.assertEqual(report.files_added, 1, [n.reason for n in report.not_added])
                    self.assert_copies(report, self.rows)
                    self.assertEqual(self.parts_left(), [])
                finally:
                    for patch in reversed(patches):
                        patch.stop()
                self.eye_target.unlink()                     # made by this test: taken away for the next way
                self.eye_target.parent.rmdir()

    def test_no_way_of_naming_ever_replaces_a_file_that_appears_at_the_last_moment(self):
        real = sa._Writer.read_back

        def read_back(writer, path, sentence):
            result = real(writer, path, sentence)
            self.eye_target.write_bytes(b"came at the last moment")
            return result

        for name, patches in self.branches():
            with self.subTest(name):
                for patch in patches:
                    patch.start()
                try:
                    with mock.patch.object(sa._Writer, "read_back", read_back):
                        report = sa.copy([self.eye_row])
                finally:
                    for patch in reversed(patches):
                        patch.stop()
                self.assertEqual((report.files_added, self.eye_target.read_bytes()), (0, b"came at the last moment"))
                self.assertIn("appeared in the study folder meanwhile", report.not_added[0].reason)
                self.assertIn("nothing was replaced", report.not_added[0].reason)
                self.assertEqual(self.parts_left(), [])
                self.eye_target.unlink()

    def test_a_held_file_is_tried_again(self):
        if os.name != "nt":
            self.skipTest("the rename of Windows")
        real, calls = os.rename, []

        def rename(source, target):
            calls.append(target)
            if len(calls) < 3:
                raise PermissionError("held by a scanner")
            real(source, target)

        with mock.patch.object(sa.os, "rename", rename), mock.patch.object(sa.time, "sleep"):
            self.assertEqual(self.copy([self.eye_row]).files_added, 1)
        self.assertEqual(len(calls), 3)


class Stopping(CopyCase):
    def stop_when(self, rows, condition) -> sa.Report:
        stop = []

        def progress(share, sentence):
            if condition(share, sentence):
                stop.append(1)

        return self.copy(rows, progress=progress, cancelled=lambda: bool(stop))

    def test_in_the_middle_of_a_large_file(self):
        shares = []
        report = self.stop_when(self.rows, lambda share, sentence: shares.append(share) or len(shares) == 10)
        self.assertEqual((report.cancelled, report.files_added), (True, 0))
        self.assertEqual([n.reason for n in report.not_added], ["Stopped before it was added."] * 2)
        self.assertEqual(report.summary, "Stopped. Nothing was added to the study. 2 items were not added.")
        self.assertEqual(self.parts_left(), [])
        self.assertFalse(self.eye_target.parent.exists())
        self.assertLess(len(shares), 14)

    def test_while_the_copy_is_read_back(self):
        report = self.stop_when(self.rows, lambda share, sentence: sentence.startswith("Checking"))
        self.assertEqual((report.cancelled, report.files_added, self.parts_left()), (True, 0, []))
        self.assertFalse(self.eye_target.parent.exists())

    def test_what_is_finished_stays(self):
        report = self.stop_when(self.rows, lambda share, sentence: "step-counts" in sentence)
        self.assertEqual((report.cancelled, [a.kind for a in report.added]), (True, ["eye"]))
        self.assertTrue(self.eye_target.exists())
        self.assertFalse((self.built.person("P02").folder / "empatica").exists(), "a part of the wristband item stayed")
        self.assertEqual(self.reason(report, self.wrist_row), "Stopped before it was added.")
        self.assertEqual(report.summary, "Stopped. 1 file was added to the study. 1 item was not added.")

    def test_before_anything_starts(self):
        report = self.copy(self.rows, cancelled=lambda: True)
        self.assertEqual((report.cancelled, report.files_added, len(report.not_added)), (True, 0, 2))

    def test_a_stop_that_is_asked_only_once_stops_the_rest_too(self):
        asked = []
        report = self.copy(self.rows, cancelled=lambda: asked.append(1) or len(asked) == 1)
        self.assertEqual((report.cancelled, report.files_added, len(report.not_added)), (True, 0, 2))


class Failures(CopyCase):
    def nothing_added(self, report: sa.Report, *words):
        self.assertEqual((report.files_added, report.cancelled), (0, False), [a.files for a in report.added])
        for entry in report.not_added:
            for word in words:
                self.assertIn(word, entry.reason)
        self.assertEqual(self.parts_left(), [])
        self.assertFalse(self.eye_target.parent.exists())
        self.assertFalse((self.built.person("P02").folder / "empatica").exists())

    def test_not_enough_room(self):
        needed = sum(r.bytes_to_copy for r in self.rows) + sa.SPARE_BYTES
        with mock.patch.object(sa.shutil, "disk_usage", lambda path: Usage(10 * needed, 0, needed - 1)):
            self.nothing_added(self.copy(self.rows), "not enough free space", "Nothing was added")
        with mock.patch.object(sa.shutil, "disk_usage", side_effect=OSError("no answer")):
            self.nothing_added(self.copy(self.rows), "could not be found out")
        with mock.patch.object(sa.shutil, "disk_usage", lambda path: Usage(10 * needed, 0, needed)):
            self.assertEqual(self.copy(self.rows).files_added, 4)

    def test_the_drive_fills_while_writing(self):
        with mock.patch.object(sa.os, "fsync", side_effect=OSError(errno.ENOSPC, "full")):
            self.nothing_added(self.copy(self.rows), "The drive is full")

    def test_no_permission_to_write_the_file_or_make_the_folder(self):
        def opened(path, mode="r", *args, **kwargs):
            if mode == "xb":
                raise PermissionError(errno.EACCES, "no")
            return open(path, mode, *args, **kwargs)

        with mock.patch.object(sa, "open", opened, create=True):
            self.nothing_added(self.copy(self.rows), "Check that you may write there")
        real = os.mkdir

        def mkdir(path, *args, **kwargs):
            if str(path).startswith(str(self.root)):
                raise PermissionError(errno.EACCES, "no")
            return real(path, *args, **kwargs)

        with mock.patch.object(sa.os, "mkdir", mkdir):
            self.nothing_added(self.copy(self.rows), "could not be written into the study folder")

    def test_naming_the_copy_fails(self):
        with mock.patch.object(sa, "_publish", side_effect=OSError(errno.EIO, "drive")):
            self.nothing_added(self.copy(self.rows), "could not be written into the study folder")

    def test_a_copy_that_reads_back_differently_is_removed(self):
        real = sa._Writer.read_back

        def wrong(writer, path, sentence):
            count, _ = real(writer, path, sentence)
            return count, "0" * 64

        with mock.patch.object(sa._Writer, "read_back", wrong):
            self.nothing_added(self.copy(self.rows), "did not come out the same", "removed")

        def changed(writer, path, sentence):                   # the file on the drive really holds something else
            data = bytearray(Path(path).read_bytes())
            data[len(data) // 2] ^= 1
            Path(path).write_bytes(bytes(data))
            return real(writer, path, sentence)

        with mock.patch.object(sa._Writer, "read_back", changed):
            self.nothing_added(self.copy(self.rows), "did not come out the same")
        with mock.patch.object(sa._Writer, "read_back", side_effect=OSError("gone")):
            self.nothing_added(self.copy(self.rows), "could not be read back")

    def test_a_download_that_changes_or_goes_away(self):
        original = self.first.read_bytes()
        self.first.write_bytes(original + b"more")
        report = self.copy(self.rows)
        self.assertEqual(report.files_added, 3)
        self.assertIn("has changed since it was looked at", self.reason(report, self.eye_row))
        self.first.unlink()
        report = self.copy([self.eye_row])
        self.assertIn("is no longer there", report.not_added[0].reason)
        self.assertFalse(self.eye_target.parent.exists())

    def test_a_download_that_shrinks_while_it_is_copied(self):
        def progress(_share, sentence, done=[]):
            if sentence == "Copying one.zip" and self.parts_left() and not done:
                done.append(1)
                with open(self.first, "r+b") as f:
                    f.truncate(20_000)

        before = ss.snapshot(self.root)
        report = sa.copy([self.eye_row], progress=progress)
        self.assertEqual(report.files_added, 0)
        self.assertIn("has changed since it was looked at", report.not_added[0].reason)
        self.assertEqual(ss.snapshot(self.root).keys(), before.keys())

    def test_a_damaged_table_in_a_zip_is_noticed_while_it_is_copied(self):
        tables = wrist_tables("band-P02", at("13:30"))
        archive = self.write("damaged.zip", zip_bytes(tables))
        rows = self.plan(self.recognise(archive))
        data = bytearray(archive.read_bytes())
        last = sorted(tables)[-1]
        data[data.index(tables[last]) + len(tables[last]) // 2] ^= 1          # the same size, another content: the check of the zip fails
        before = os.stat(archive)
        archive.write_bytes(bytes(data))
        os.utime(archive, ns=(before.st_atime_ns, before.st_mtime_ns))       # as a drive that damages a file: its time of change stays
        report = self.copy(rows)
        self.assertEqual(report.files_added, 0)
        self.assertIn("could not be read", report.not_added[0].reason)
        self.assertFalse((self.built.person("P02").folder / "empatica").exists())

    def test_a_download_that_cannot_be_read(self):
        def opened(path, mode="r", *args, **kwargs):
            if str(path) == str(self.first):
                raise PermissionError(errno.EACCES, "in use")
            return open(path, mode, *args, **kwargs)

        with mock.patch.object(sa, "open", opened, create=True):
            report = self.copy([self.eye_row])
        self.assertIn("could not be read", report.not_added[0].reason)
        self.assertFalse(self.eye_target.parent.exists())

    def second_file_fails(self, meanwhile=None):
        real, calls = sa._publish, []

        def publish(temporary, target, sha, job):
            calls.append(target)
            if len(calls) == 2:
                if meanwhile is not None:
                    meanwhile(calls[0])
                raise OSError(errno.EIO, "drive")
            real(temporary, target, sha, job)

        with mock.patch.object(sa, "_publish", publish):
            report = sa.copy([self.wrist_row])
        return report, calls

    def test_an_item_of_several_files_is_added_completely_or_not_at_all(self):
        before = ss.snapshot(self.tmp)
        report, calls = self.second_file_fails()
        self.assertEqual((len(calls), report.files_added), (2, 0))
        self.assertNotIn("could not be taken back", report.not_added[0].reason)
        self.assert_only_added(before, report)

    def test_a_finished_file_that_was_changed_meanwhile_is_not_removed(self):
        report, calls = self.second_file_fails(lambda path: Path(path).write_bytes(b"changed by someone"))
        self.assertEqual(report.files_added, 0)
        self.assertEqual(Path(calls[0]).read_bytes(), b"changed by someone")
        self.assertIn("could not be taken back", report.not_added[0].reason)
        self.assertIn(os.path.basename(calls[0]), report.not_added[0].reason)
        self.assertEqual(os.listdir(os.path.dirname(calls[0])), [os.path.basename(calls[0])])
        self.assertEqual(self.parts_left(), [])

    def test_an_unforeseen_error_stops_only_its_item(self):
        real = sa._verdict

        def verdict(study, disk, item, *args, **kwargs):
            if item.kind == "eye":
                raise RuntimeError("surprise")
            return real(study, disk, item, *args, **kwargs)

        with mock.patch.object(sa, "_verdict", verdict):
            report = self.copy(self.rows)
        self.assertEqual(report.files_added, 3)
        self.assertIn("unexpected error (RuntimeError)", self.reason(report, self.eye_row))

    def test_a_study_that_changed_since_the_list_was_made(self):
        self.root = self.tmp / "x" / "y" / "z" / "fresh"
        self.root.mkdir()
        rows = self.plan(self.items, {0: ("P01", None), 1: ("P02", None)})
        self.assertEqual({r.status for r in rows}, {READY})
        (self.root / "Study_Data" / "310101").mkdir(parents=True)
        report = self.copy(rows)
        self.assertEqual(report.files_added, 0)
        self.assertTrue(all("has changed since this list was made" in n.reason for n in report.not_added), report.not_added)


# ---------------------------------------------------------------------------------------------------------------------------------- found in the review
def stated_size(data: bytes, size: int) -> bytes:
    """A zip of one stored member whose lists say that it holds `size` bytes."""
    raw = bytearray(data)
    directory = raw.find(b"PK\x01\x02")
    for place in (22, directory + 24):                       # the size in front of the member and in the list at the end
        raw[place:place + 4] = size.to_bytes(4, "little")
    return bytes(raw)


def touch(path: Path, seconds: int = 5) -> None:
    """Give a file a later time of change, as writing it again does (a test must not depend on how fine the clock of the drive is)."""
    info = os.stat(path)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + seconds * NS))


class ZipsAndTables(AddCase):
    def tables_zip(self, members: int = 6, size: int = 40_000) -> Path:
        text = ss.wrist_csv("pulse_rate_bpm", "band-a", [(at("10:00") + 60 * n, 80, "") for n in range(size // 40)])
        return self.write("many.zip", zip_bytes({f"d{n}/band-a_2031-03-0{n + 1}_pulse-rate.csv": text for n in range(members)}))

    def unpacked_while_looking(self, archive: Path) -> tuple:
        """(items, the most bytes that lay in the temporary folder of the PC at one time)."""
        scratch, most = self.system_temp(), [0]

        def watch(_share, _sentence):
            most[0] = max(most[0], sum(os.path.getsize(os.path.join(folder, name)) for folder, _, names in os.walk(scratch) for name in names))

        with mock.patch.object(tempfile, "tempdir", scratch):
            items = sa.recognise([str(archive)], StudySettings(), progress=watch)
        self.assertEqual(os.listdir(scratch), [])
        return items, most[0]

    def test_zips_cannot_fill_the_temporary_folder_of_the_pc(self):
        archive = self.tables_zip()
        with zipfile.ZipFile(archive) as zf:
            one = zf.infolist()[0].file_size
        with mock.patch.object(sa, "MAX_UNPACK_BYTES", 2 * one + 10, create=True):
            items, most = self.unpacked_while_looking(archive)
        self.assertLessEqual(most, 2 * one + 10)
        self.assertEqual(sum(not i.problem for i in items), 2)
        refused = [i for i in items if i.problem]
        self.assertEqual(len(refused), 4)
        self.assertTrue(all("than can be looked at in one go" in i.problem for i in refused), refused[0].problem)

    def test_a_pc_with_little_room_is_not_filled_by_a_zip(self):
        archive = self.tables_zip()
        with mock.patch.object(sa.shutil, "disk_usage", lambda path: Usage(10 ** 12, 0, sa.SPARE_BYTES + 100)):
            items, most = self.unpacked_while_looking(archive)
        self.assertEqual(most, 0)
        self.assertTrue(items and all("not enough free space on this PC" in i.problem for i in items), [i.problem for i in items][:1])

    def test_a_drive_that_fills_while_unpacking_is_not_called_a_damaged_zip(self):
        archive = self.tables_zip(1)

        def opened(path, mode="r", *args, **kwargs):
            if mode == "xb":
                raise OSError(errno.ENOSPC, "full")
            return open(path, mode, *args, **kwargs)

        with mock.patch.object(sa, "open", opened, create=True):
            item = self.recognise(archive)[0]
        self.assertIn("not enough free space on this PC", item.problem)

    def test_a_table_that_holds_less_than_the_zip_says_is_refused_at_once(self):
        name, data = next(iter(wrist_tables("band-a-P01", at("10:00"), streams=ss.WRIST_STREAMS[:1]).items()))
        archive = self.write("short.zip", stated_size(zip_bytes({name: data}), len(data) + 500))
        item = self.recognise(archive)[0]
        self.assertIn("cannot be read. The zip may be damaged", item.problem)

    def test_a_reserved_name_in_a_zip_is_never_made_on_this_pc(self):
        """Windows may take such a name for a device (a port, the console), so the table is unpacked under another one; it still cannot be added."""
        data = next(iter(wrist_tables("band-a", at("10:00"), streams=ss.WRIST_STREAMS[:1]).values()))
        archive = self.write("names.zip", zip_bytes({f"d/con.x_{D1}_pulse-rate.csv": data}))
        made = []

        def opened(path, mode="r", *args, **kwargs):
            if mode == "xb":
                made.append(os.path.basename(path))
            return open(path, mode, *args, **kwargs)

        with mock.patch.object(sa, "open", opened, create=True):
            items = self.recognise(archive)
        self.assertEqual(made, [f"t-con.x_{D1}_pulse-rate.csv"])
        row = self.plan(items, {0: ("P01", None)})[0]
        self.assertEqual(row.status, BLOCKED)
        self.assertIn("Windows keeps this file name for itself", row.reason)

    def test_air_and_weather_tables_named_like_wristband_tables_are_what_they_hold(self):
        self.write(f"sensor_{D1}_air.csv", air_bytes())
        self.write(f"station_{D1}_values.csv", weather_bytes())
        self.write(f"band_{D1}_notes.csv", b"a,b\n1,2\n")
        found = {item.name: (item.kind, bool(item.problem)) for item in self.recognise()}
        self.assertEqual(found, {f"sensor_{D1}_air.csv": ("air", False), f"station_{D1}_values.csv": ("weather", False),
                                 f"band_{D1}_notes.csv": ("wrist", True)})
        rows = self.plan()
        self.assertEqual(self.copy(rows).files_added, 2)

    def test_other_study_files_inside_a_zip_of_tables_are_named(self):
        members = dict(wrist_tables("band-a-P01", at("10:00")))
        members.update({"x/walk.gpx": gpx_bytes(points_of(at("10:00"))), "x/day.csv": air_bytes(), "x/readme.txt": b"hello",
                        "__MACOSX/walk.gpx": b"junk", "_old/old.gpx": b"left out"})
        archive = self.write("all.zip", zip_bytes(members))
        items = self.recognise(archive)
        self.assertEqual([i.kind for i in items], ["wrist", "unknown"])
        rest = items[1]
        self.assertEqual((rest.name, rest.files), ("Other files in all.zip", [str(archive)]))
        self.assertIn("also holds other files that are not added from it (day.csv, walk.gpx)", rest.problem)
        self.assertEqual([r.status for r in self.plan(items, {0: ("P01", None)})], [READY, CANNOT])

    def test_a_large_zip_is_not_opened_again_for_every_table_in_it(self):
        """A download of many days holds thousands of tables: planning (asked again after every choice) must not read the list of the zip for each."""
        members = {}
        for number in range(1, 7):
            tables = wrist_tables(f"band-{number}", at("10:00") + 60 * number, streams=ss.WRIST_STREAMS)
            members.update({f"{number}/{name}": data for name, data in tables.items()})
        items = self.recognise(self.write("all.zip", zip_bytes(members)))
        self.assertEqual((len(items), len(members)), (6, 18))
        choices = {number: (f"P0{number + 1}", None) for number in range(6)}
        self.plan(items, choices)
        real, opened = zipfile.ZipFile, []

        def counting(*args, **kwargs):
            opened.append(args[0])
            return real(*args, **kwargs)

        with mock.patch.object(sa.zipfile, "ZipFile", counting):
            rows = sa.plan(self.root, items, choices)
        self.assertEqual({r.status for r in rows}, {READY})
        self.assertLessEqual(len(opened), 2)

    def test_study_files_inside_an_eye_export_are_said(self):
        members = export_members("rec-a", at("10:00") + 30)
        members["more/walk.gpx"] = gpx_bytes(points_of(at("10:00")))
        members.update({f"more/{name}": data for name, data in wrist_tables("band-a", at("10:00"), streams=ss.WRIST_STREAMS[:1]).items()})
        self.write("both.zip", zip_bytes(members))
        item = self.recognise()[0]
        self.assertEqual((item.kind, item.problem), ("eye", ""))
        self.assertIn(f"The zip also holds other files (band-a_{D1}_pulse-rate.csv, walk.gpx). They are not added separately", item.detail)


class ChangedMeanwhile(CopyCase):
    def test_a_download_replaced_by_one_of_the_same_size_is_not_added(self):
        data = bytearray(self.first.read_bytes())
        data[-1000] ^= 1
        self.first.write_bytes(bytes(data))
        touch(self.first)
        again = self.plan(self.items)
        self.assertEqual(again[0].status, BLOCKED)
        self.assertIn("has changed since it was looked at", again[0].reason)
        report = self.copy(self.rows)                         # the plan from before the file was replaced
        self.assertEqual(report.files_added, 3)
        self.assertIn("has changed since it was looked at", self.reason(report, self.eye_row))
        self.assertEqual(self.plan(self.recognise())[0].status, READY)                       # looked at again, it can be added

    def test_a_replaced_zip_of_wristband_tables_is_noticed(self):
        tables = wrist_tables("band-P02", at("13:30"))
        archive = self.write("again.zip", zip_bytes(tables))
        rows = self.plan(self.recognise(archive))
        archive.write_bytes(zip_bytes({name: data.replace(b",80,", b",81,") for name, data in tables.items()}))
        touch(archive)
        report = self.copy(rows)
        self.assertEqual(report.files_added, 0)
        self.assertIn("has changed since it was looked at", report.not_added[0].reason)

    def test_a_download_that_is_written_to_while_it_is_copied_is_not_added(self):
        done = []

        def progress(_share, sentence):
            if sentence == "Copying one.zip" and not done:
                done.append(1)
                touch(self.first)                             # the same size, written again

        report = sa.copy([self.eye_row], progress=progress)    # not self.copy: the test itself writes to the download
        self.assertEqual((report.files_added, done, self.parts_left()), (0, [1], []))
        self.assertIn("has changed since it was looked at", report.not_added[0].reason)
        self.assertFalse(self.eye_target.parent.exists())

    def test_a_new_number_that_someone_else_took_meanwhile_gets_nothing(self):
        self.gps("late.gpx", "17:00", seed=7)
        item = [i for i in self.recognise() if i.kind == "gps"]
        row = self.plan(item, {0: ("P03", None)})[0]
        self.assertEqual((row.status, row.pid), (READY, "P03"))
        self.write(f"Study_Data/{ss.DAY1}/P03/eyetracker/someone.zip", export_bytes("rec-someone", at("08:00")), base=self.root)
        report = self.copy([row])
        self.assertEqual(report.files_added, 0)
        self.assertIn("P03 has appeared in the study folder since this list was made", report.not_added[0].reason)
        row = self.plan(item, {0: ("P03", None)})[0]          # looked at again, the person sees that P03 is there
        self.assertEqual((row.status, row.people), (READY, ["P01", "P02", "P03"]))
        self.assertEqual(self.copy([row]).files_added, 1)

    def test_one_new_participant_still_gets_all_files_of_one_list(self):
        self.eye("late.zip", "17:00")
        self.gps("late.gpx", "17:00", seed=7)
        self.band("late", "band-late", "17:00")
        rows = [r for r in self.plan(self.recognise(self.downloads / "late.zip", self.downloads / "late.gpx", self.downloads / "late"))]
        self.assertEqual({(r.status, r.pid) for r in rows}, {(READY, "P03")})
        self.assertEqual(self.copy(rows).files_added, 5)

    def test_each_new_file_is_counted_once(self):
        full = wrist_tables("", at("13:30"), streams=ss.WRIST_STREAMS[:2], prefix="one")
        other = wrist_tables("", at("13:30"), streams=[ss.WRIST_STREAMS[0], ("met", "met")], prefix="two")
        self.write_all("a", full)
        self.write_all("b", other)
        items = self.recognise(self.downloads / "a", self.downloads / "b")
        rows = self.plan(items, {0: ("P02", None), 1: ("P02", None)})
        self.assertEqual([r.status for r in rows], [READY, READY], [r.reason for r in rows])
        self.assertEqual(sum(len(r.new_files) for r in rows), 3)
        alone = self.plan(items, {0: ("P02", None), 1: ("P02", None)}, leave_out=[0])
        self.assertEqual(len(alone[1].new_files), 2)          # without the other row it brings both itself
        self.assertEqual(self.copy(rows).files_added, 3)

    def test_a_second_row_brings_the_shared_file_when_the_first_one_fails(self):
        full = wrist_tables("", at("13:30"), streams=ss.WRIST_STREAMS[:2], prefix="one")
        other = wrist_tables("", at("13:30"), streams=[ss.WRIST_STREAMS[0], ("met", "met")], prefix="two")
        first = self.write_all("a", full)
        self.write_all("b", other)
        rows = self.plan(self.recognise(self.downloads / "a", self.downloads / "b"), {0: ("P02", None), 1: ("P02", None)})
        first[0].unlink()
        report = self.copy(rows)
        self.assertEqual((report.files_added, [a.index for a in report.added]), (2, [1]))


class Remains(CopyCase):
    def refusing(self, times: int, name: str = "~$gazewake-add-"):
        real, refused = os.remove, []

        def remove(path, *args, **kwargs):
            if name in str(path) and len(refused) < times:
                refused.append(path)
                raise PermissionError(errno.EACCES, "held by another program")
            return real(path, *args, **kwargs)

        return mock.patch.object(sa.os, "remove", remove)

    def test_a_temporary_file_that_is_held_for_a_moment_is_removed(self):
        with self.refusing(3), mock.patch.object(sa, "_publish", side_effect=OSError(errno.EIO, "drive")):
            report = self.copy([self.eye_row])
        self.assertEqual((report.files_added, self.parts_left(), report.left_behind), (0, [], False))
        self.assertFalse(self.eye_target.parent.exists())

    def test_a_temporary_file_that_stays_is_said(self):
        with self.refusing(10 ** 6), mock.patch.object(sa, "_publish", side_effect=OSError(errno.EIO, "drive")):
            report = sa.copy([self.eye_row])
        left = self.parts_left()
        self.assertEqual((report.files_added, len(left), report.left_behind), (0, 1, True))
        self.assertIn(os.path.basename(left[0]), report.not_added[0].reason)
        self.assertIn("could not be removed", report.not_added[0].reason)

    def test_a_folder_that_is_held_for_a_moment_is_removed(self):
        real, refused = os.rmdir, []

        def rmdir(path, *args, **kwargs):
            if str(path).startswith(str(self.root)) and len(refused) < 3:
                refused.append(path)
                raise PermissionError(errno.EACCES, "held by another program")
            return real(path, *args, **kwargs)

        with mock.patch.object(sa.os, "rmdir", rmdir), mock.patch.object(sa, "_publish", side_effect=OSError(errno.EIO, "drive")):
            self.copy([self.eye_row])
        self.assertFalse(self.eye_target.parent.exists())

    def test_a_name_that_is_too_long_for_windows_is_said(self):
        track = self.write("w" * 200 + ".gpx", gpx_bytes(points_of(at("17:00"), seed=4)))
        row = self.plan(self.recognise(track), {0: ("P03", None)})[0]
        self.assertEqual(row.status, READY)
        self.assertGreater(len(row.files[0].destination), 260)
        with mock.patch.object(sa, "_publish", side_effect=FileNotFoundError(errno.ENOENT, "no such path")):
            report = self.copy([row])
        self.assertIn("is too long for Windows", report.not_added[0].reason)


class TracksWithoutATimeZone(AddCase):
    def zoneless(self, clock: str) -> Path:
        """A track whose times are the clock of the study written without a time zone (an hour ahead of world time on these days)."""
        text = ss.gpx_text(points_of(at(clock), seed=3), shift_s=3600)
        self.assertIn("Z</time>", text)
        return self.write("local.gpx", text.replace("Z</time>", "</time>"))

    def test_its_participant_is_not_guessed_when_the_other_reading_fits_somebody_else(self):
        """Read as world time the track is the one of the 11:00 walk; as the clock of the phone it is the one of the 10:00 walk."""
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", gps=False), ss.Person("P02", "11:00", gps=False)])])
        self.zoneless("10:00")
        row = self.plan()[0]
        self.assertIn("carry no time zone", row.item.detail)
        self.assertEqual((row.status, row.pid), (NEEDS, None), row.why)
        self.assertIn("More than one participant fits (P01, P02)", row.why)

    def test_it_is_suggested_when_the_other_reading_fits_nobody_else(self):
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "11:00", gps=False), ss.Person("P02", "15:00", gps=False)])])
        self.zoneless("10:00")
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid), (READY, "P01"), row.why)

    def test_the_other_reading_alone_never_suggests_anybody(self):
        """The study will read the track as world time, so a participant whom only the phone clock reading fits is not suggested."""
        ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", gps=False), ss.Person("P02", "15:00", gps=False)])])
        self.zoneless("10:00")
        row = self.plan()[0]
        self.assertEqual((row.status, row.pid), (NEEDS, None), row.why)


class SavedTimeChanges(AddCase):
    def study(self):
        """P01 walked at 10:00 and has an eye export, P02 the same at 12:00; neither has a GPS file or wristband tables."""
        return ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", gps=False, wrist="none"),
                                                           ss.Person("P02", "12:00", gps=False, wrist="none")])])

    def test_a_new_file_is_compared_with_the_times_the_study_will_read(self):
        self.study()
        self.gps("late.gpx", "12:00", seed=3)
        self.assertEqual((self.plan()[0].pid, self.plan()[0].status), ("P02", READY))
        study_corrections.add(str(self.root), "gps", D1, "P01", -7200, "a made-up late clock")
        row = self.plan()[0]                                   # it could be P01's track (moved to 10:00) or P02's
        self.assertEqual((row.status, row.pid), (NEEDS, None), row.why)
        self.assertIn("More than one participant fits (P01, P02)", row.why)

    def test_a_saved_change_is_said_for_the_file_it_will_move(self):
        self.study()
        study_corrections.add(str(self.root), "wrist", D1, "P01", -7200, "a made-up band clock")
        self.band("band", "band-new", "12:00", pad_min=0)
        items = self.recognise()
        row = self.plan(items, {0: ("P01", None)})[0]
        self.assertEqual(row.status, READY)
        self.assertIn("A saved time change applies to this file too: the study will read its times moved 2 hours earlier.", row.note)
        self.assertEqual(self.plan(items, {0: ("P02", None)})[0].note, "")
        self.eye("x.zip", "15:00")
        self.assertEqual([r.note for r in self.plan() if r.item.kind == "eye"], [""])

    def test_a_saved_change_of_the_air_sensor_is_said(self):
        self.study()
        self.write("day.csv", air_bytes(ss.DAY2))
        study_corrections.add(str(self.root), "air", D2, None, 3600, "a made-up air clock")
        self.assertIn("moved 1 hour later", self.plan()[0].note)


class TheModule(unittest.TestCase):
    def test_it_needs_no_qt_and_is_plain_ascii(self):
        for path in (ROOT / "gazewake_qt" / "study_add.py", Path(__file__)):
            data = path.read_bytes()
            self.assertTrue(all(b < 128 for b in data), path.name)
            self.assertNotIn(b"\r", data, path.name)
            self.assertLess(len(data), 200_000, path.name)
        names = set()
        for node in ast.walk(ast.parse((ROOT / "gazewake_qt" / "study_add.py").read_bytes())):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names.add((node.module or "").split(".")[0])
        self.assertLessEqual(names, set(sys.stdlib_module_names) | {"gazewake"})

    def test_no_function_of_it_deletes_anything_but_its_own(self):
        """os.remove and os.rmdir appear only where this module takes back what it made itself."""
        tree = ast.parse((ROOT / "gazewake_qt" / "study_add.py").read_bytes())
        places = []
        for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            for node in ast.walk(function):
                if isinstance(node, ast.Attribute) and node.attr in ("remove", "rmdir", "unlink", "rmtree", "replace", "move", "truncate") \
                        and isinstance(node.value, ast.Name) and node.value.id in ("os", "shutil"):
                    places.append((function.name, node.attr))
        self.assertEqual(sorted(set(places)), [("_exclusive_copy", "remove"), ("_publish", "remove"), ("copy_file", "remove"), ("remove_folders", "rmdir"),
                                               ("take_back", "remove")])


if __name__ == "__main__":
    unittest.main()
