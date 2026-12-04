"""Tests of the choice of the two time zones of a study, without Qt: the names that are offered and checked (gazewake_qt/study_settings.py), where each setting comes
from (study_scan.read_settings), the save of _gazewake/settings.json, and what follows the choice (the scan, the table, the study database, the export, the files that
are added). The dialog and the window are in tests/test_study_timezone_dialog.py.

All data are made up while the tests run, in temporary folders (the days lie in 2031: 4 March is winter time, one hour ahead of UTC in Vienna, Budapest and Prague).
The expected texts and clock times are written down here or worked out by hand from the offsets of the zones.

    python -I -B -X utf8 tests/test_study_timezone_settings.py
"""
from __future__ import annotations

import ast
import dataclasses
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

from gazewake import annotations as notes_store  # noqa: E402
from gazewake import timeutil  # noqa: E402
from gazewake_qt import study_corrections, study_db, study_export, study_scan, study_settings, study_table  # noqa: E402
from gazewake_qt.study_model import DEFAULT_ZONE, StudyError, StudySettings, StudyTable, offsets_for  # noqa: E402

D1 = "2031-03-04"
STATE: dict = {}
OLDER = {"local_tz": "Europe/Berlin", "atmotube_tz": "Europe/Vienna", "pad_min": 9, "empatica_label_offset_s": -30, "atmotube_warmup_min": 7,
         "reference_stations": [3, "4"], "reference_primary_station": "4"}                 # the older database program's names; a station number may be text there
FIRST_WORDS = "The time zone '"                                                            # how the sentence of timeutil begins for a name that is not known


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_zones_")
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(Path(STATE["tmp"].name) / "home")})
    STATE["env"].start()


def tearDownModule():
    STATE["env"].stop()
    STATE["tmp"].cleanup()


def small_days(late: bool = False) -> list:
    """One day with two short walks; `late`: the second one at 23:30 (Vienna), which is on the next date in a zone that is an hour or more ahead."""
    return [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", walk_min=3), ss.Person("P02", "23:30" if late else "13:30", walk_min=3)])]


def difference(before: dict, after: dict) -> set:
    """The names that were added, removed or changed between two snapshots (study_synthetic.snapshot)."""
    return {name for name in set(before) | set(after) if before.get(name) != after.get(name)}


def shape(snapshot: dict) -> dict:
    """A snapshot without the times of change of the folders (a folder's time changes when a file is made in it and taken away again): every name, and every file as
    it is."""
    return {name: (entry[0],) if entry[0] == "folder" else entry for name, entry in snapshot.items()}


class Case(unittest.TestCase):
    """A temporary folder with the study some levels down (an older program's files are looked for a few folders upwards: that stays inside)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gazewake-zones-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.root = self.tmp / "x" / "y" / "z" / "study"
        self.root.mkdir(parents=True)
        self.own = self.root / "_gazewake"
        self.file = self.own / "settings.json"

    def build(self, days=None, **options) -> ss.Built:
        self.built = ss.build_study(self.root, small_days() if days is None else days, **options)
        self.data = self.built.data
        return self.built

    def write(self, path: Path, data="x\n") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def older(self, value=None) -> Path:
        return self.write(self.root / "database" / "config" / "settings.json", json.dumps(OLDER if value is None else value))

    def own_file(self, value) -> Path:
        return self.write(self.file, value if isinstance(value, (str, bytes)) else json.dumps(value))

    def saved(self) -> dict:
        return json.loads(self.file.read_text(encoding="utf-8"))

    def save(self, local="Europe/Budapest", air="Europe/Prague"):
        return study_settings.save_zones(self.root, self.data, local, air)

    def scan(self):
        return study_scan.scan_study(self.root)

    def junction(self, target: Path, link: Path) -> None:
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, AttributeError, OSError) as e:
            self.skipTest(f"junctions cannot be made here ({type(e).__name__})")
        self.addCleanup(os.rmdir, link)                      # removes the junction only, before the temporary folder is cleared

    def refused(self, action, *words: str) -> str:
        with self.assertRaises(StudyError) as caught:
            action()
        text = str(caught.exception)
        for word in words:
            self.assertIn(word, text)
        self.assertNotIn(str(self.tmp), text, "a sentence for the person holds no path")
        self.assertNotIn(self.tmp.name, text)
        return text


# ================================================================================================================== this module and the files that it touches
class SourceRules(unittest.TestCase):
    def test_the_modules_and_this_file_are_ascii_with_lf_line_ends_and_small(self):
        for rel in ("gazewake_qt/study_settings.py", "gazewake_qt/study_zonedialog.py", "tests/test_study_timezone_settings.py", "tests/test_study_timezone_dialog.py"):
            raw = (ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")
            self.assertLess(len(raw), 120_000, rel)

    def test_the_writer_needs_no_qt_and_no_network(self):
        names = set()
        for node in ast.walk(ast.parse((ROOT / "gazewake_qt" / "study_settings.py").read_bytes())):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names.add(node.module.split(".")[0])
        self.assertEqual({n for n in names if n not in sys.stdlib_module_names} - {"gazewake"}, set())
        self.assertFalse(names & {"urllib", "http", "socket", "ssl", "subprocess", "PySide6"})

    def test_the_study_scan_still_does_not_pull_in_the_writer(self):
        """study_settings imports study_scan, so the scan must not import it (it only reads)."""
        tree = ast.parse((ROOT / "gazewake_qt" / "study_scan.py").read_bytes())
        relative = {a.name for n in tree.body if isinstance(n, ast.ImportFrom) and n.level for a in n.names}
        relative |= {n.module for n in tree.body if isinstance(n, ast.ImportFrom) and n.level}
        self.assertFalse(relative & {"study_settings", "study_zonedialog", "study_table", "study_db"})

    def test_the_default_zone_is_spelled_out_in_one_place(self):
        """Every default is study_model.DEFAULT_ZONE; the name itself is in the built-in list and nowhere else but in comments and sentences."""
        spelled = {}
        for rel in ("study_model", "study_adddialog", "study_window", "study_settings", "study_zonedialog", "study_table", "study_db", "study_checks", "study_fix"):
            lines = [line.strip() for line in (ROOT / "gazewake_qt" / f"{rel}.py").read_text(encoding="utf-8").splitlines() if '"Europe/Vienna"' in line]
            spelled[rel] = [line for line in lines if not line.startswith("#")]
        self.assertEqual(len(spelled["study_model"]), 1)
        self.assertTrue(spelled["study_model"][0].startswith("DEFAULT_ZONE = "))
        self.assertEqual(len(spelled["study_settings"]), 1, "the built-in list only")
        self.assertIn('"Europe/Vienna", "Europe/Berlin"', spelled["study_settings"][0])
        self.assertEqual({rel: lines for rel, lines in spelled.items() if rel not in ("study_model", "study_settings")}, {r: [] for r in spelled if r not in ("study_model", "study_settings")})
        self.assertEqual((StudySettings().local_tz, StudySettings().air_tz, StudyTable().local_tz), (DEFAULT_ZONE, DEFAULT_ZONE, DEFAULT_ZONE))


# ================================================================================================================== the names of the zones
class TheNamesOfZones(unittest.TestCase):
    def test_the_names_of_the_study_area_and_utc_are_accepted(self):
        for name in ("Europe/Budapest", "Europe/Prague", "Europe/Vienna", "UTC", "Asia/Kolkata", "America/Argentina/Buenos_Aires", "Pacific/Auckland"):
            self.assertEqual(study_settings.check_zone(name), name)

    def test_a_name_is_trimmed_and_spelled_as_the_list_spells_it(self):
        for typed, saved in ((" Europe/Budapest ", "Europe/Budapest"), ("europe/prague", "Europe/Prague"), ("EUROPE/VIENNA", "Europe/Vienna"), ("utc", "UTC"),
                             ("asia/kolkata", "Asia/Kolkata"), ("\tUTC\n", "UTC")):
            self.assertEqual(study_settings.check_zone(typed), saved, typed)

    def test_a_name_that_is_not_a_zone_is_refused_with_the_sentence_of_timeutil(self):
        for name in ("Mars/Phobos", "Europe/Atlantis", "Vienna", "Europe Vienna", "Europe/Vienna;", "../etc", "GMT+1", "x" * 70, "Europe\0Vienna"):
            with self.assertRaises(StudyError) as caught:
                study_settings.check_zone(name)
            with self.assertRaises(timeutil.TimeZoneError) as plain:
                timeutil.validate_tz(name.strip())
            self.assertEqual(str(caught.exception), str(plain.exception), name)
            self.assertIn("is not known", str(caught.exception))

    def test_no_name_is_refused_in_its_own_words(self):
        for name in ("", "   ", None, 5):
            with self.assertRaises(StudyError) as caught:
                study_settings.check_zone(name)
            self.assertIn("No time zone was chosen", str(caught.exception))

    def test_the_list_of_the_pc_is_used_when_it_has_one_and_utc_comes_first(self):
        with mock.patch.object(study_settings, "_names_of_the_pc", return_value=["Africa/Abidjan", "Europe/Budapest", "UTC", "Zulu", "not a zone!", "x" * 80, 5]):
            self.assertEqual(study_settings.zone_names(), ["UTC", "Africa/Abidjan", "Europe/Budapest", "Zulu"])

    def test_a_pc_without_a_list_is_offered_the_built_in_one_and_a_typed_name_is_still_checked(self):
        """Python for Windows brings no time zone data: zoneinfo lists nothing (here: simulated). The rules themselves come from Windows (timeutil)."""
        with mock.patch.object(study_settings, "_names_of_the_pc", return_value=[]):
            names = study_settings.zone_names()
            self.assertEqual(names, list(study_settings.COMMON_ZONES))
            self.assertEqual(names[0], "UTC")
            self.assertEqual(study_settings.check_zone("Asia/Tokyo"), "Asia/Tokyo")
            self.assertEqual(study_settings.check_zone("europe/budapest"), "Europe/Budapest")
            self.assertEqual(study_settings.check_zone("Pacific/Chatham"), "Pacific/Chatham", "valid, though not in the built-in list")
            self.assertNotIn("Pacific/Chatham", names)
            with self.assertRaises(StudyError) as caught:
                study_settings.check_zone("Mars/Phobos")
            self.assertIn("is not known", str(caught.exception))

    def test_a_zoneinfo_that_fails_gives_the_built_in_list_too(self):
        with mock.patch("zoneinfo.available_timezones", side_effect=OSError("secret")):
            self.assertEqual(study_settings.zone_names(), list(study_settings.COMMON_ZONES))

    def test_the_built_in_list_holds_only_names_that_this_pc_knows_once_each_and_the_usual_ones(self):
        names = list(study_settings.COMMON_ZONES)
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertEqual(timeutil.validate_tz(name), name)
        self.assertEqual(names[0], "UTC")
        for wanted in ("Europe/Vienna", "Europe/Budapest", "Europe/Prague", "Europe/Berlin", "Europe/London", "America/New_York", "Asia/Tokyo", "Australia/Sydney"):
            self.assertIn(wanted, names)

    def test_the_words_for_where_a_setting_comes_from(self):
        self.assertEqual(study_settings.where_from("own"), "this study's own settings file")
        self.assertEqual(study_settings.where_from("older"), "the settings file of the older database program")
        self.assertEqual(study_settings.where_from("default"), "the program's default (Europe/Vienna)")
        self.assertEqual(study_settings.where_from("something else"), study_settings.where_from("default"))


# ================================================================================================================== where each setting comes from
class WhereFromWords(Case):
    ALL = tuple(StudySettings.__dataclass_fields__)

    def test_a_study_without_any_file_has_the_defaults(self):
        self.build()
        found = study_scan.read_settings(self.root, self.data)
        self.assertEqual((found.settings, found.source, found.own), (StudySettings(), "default", None))
        self.assertEqual(found.origin, dict.fromkeys(self.ALL, "default"))

    def test_the_own_file_gives_what_it_names_and_the_rest_is_the_default_and_never_the_older_files(self):
        self.build()
        self.older()
        self.own_file({"local_tz": "Europe/Prague", "pad_min": 7, "a_note_of_mine": [1, 2]})
        found = study_scan.read_settings(self.root, self.data)
        self.assertEqual(found.settings, StudySettings(local_tz="Europe/Prague", pad_min=7))
        self.assertEqual(found.source, "own")
        self.assertEqual(found.own, {"local_tz": "Europe/Prague", "pad_min": 7, "a_note_of_mine": [1, 2]}, "what the file holds, the unknown name too")
        self.assertEqual({name: where for name, where in found.origin.items() if where == "own"}, {"local_tz": "own", "pad_min": "own"})
        self.assertEqual({where for name, where in found.origin.items() if name not in ("local_tz", "pad_min")}, {"default"})

    def test_the_older_programs_file_gives_what_it_names(self):
        self.build()
        self.older()
        found = study_scan.read_settings(self.root, self.data)
        self.assertEqual(found.source, "older")
        self.assertIsNone(found.own)
        self.assertEqual(found.settings, StudySettings(local_tz="Europe/Berlin", air_tz="Europe/Vienna", pad_min=9, wrist_label_offset_s=-30, air_warmup_min=7,
                                                       weather_stations=(3, 4), weather_primary=4))
        self.assertEqual(set(found.origin.values()), {"older"})
        self.older({"local_tz": "Europe/Prague", "reference_primary_station": None, "atmotube_tz": None})
        found = study_scan.read_settings(self.root, self.data)
        self.assertEqual((found.settings.local_tz, found.settings.air_tz, found.settings.weather_primary), ("Europe/Prague", DEFAULT_ZONE, None))
        self.assertEqual({name for name, where in found.origin.items() if where == "older"}, {"local_tz"}, "a name that holds null counts as not written")

    def test_load_settings_gives_the_same_settings_and_the_same_sentences(self):
        self.build()
        for write in (lambda: None, self.older, lambda: self.own_file({"air_tz": "UTC"})):
            write()
            self.assertEqual(study_scan.load_settings(self.root, self.data), study_scan.read_settings(self.root, self.data).settings)
        self.own_file({"local_tz": "Mars/Phobos"})
        with self.assertRaises(StudyError) as caught:
            study_scan.load_settings(self.root, self.data)
        self.assertIn("The setting local_tz of the study cannot be used.", str(caught.exception))

    def test_the_state_that_the_dialog_shows(self):
        self.build()
        self.older()
        study_corrections.add(self.root, "wrist", D1, "P01", 30, "made-up reason one", now=1_900_000_000)
        study_corrections.add(self.root, "gps", D1, "P02", 60, "made-up reason two", now=1_900_000_000)
        gone = study_corrections.add(self.root, "air", D1, None, 90, "made-up reason three", now=1_900_000_000)
        study_corrections.remove(self.root, gone.id, now=1_900_000_100)
        state = study_settings.now_in_force(self.root, self.data)
        self.assertEqual((state.local_tz, state.air_tz, state.local_from, state.air_from), ("Europe/Berlin", "Europe/Vienna", "older", "older"))
        self.assertEqual(state.changes, {"wrist": 1, "gps": 1}, "a change that was taken back does not count")
        self.assertEqual(state.changes_problem, "")
        study_settings.save_zones(self.root, self.data, "Europe/Prague", "Europe/Prague")
        state = study_settings.now_in_force(self.root, self.data)
        self.assertEqual((state.local_tz, state.air_tz, state.local_from, state.air_from), ("Europe/Prague", "Europe/Prague", "own", "own"))

    def test_the_state_says_which_file_is_read_so_that_the_dialog_can_tell_what_a_save_changes(self):
        self.build()
        self.assertEqual(study_settings.now_in_force(self.root, self.data).source, "default")
        self.older({"reference_stations": [5]})                                                # no zone in it: the file is the older program's all the same
        state = study_settings.now_in_force(self.root, self.data)
        self.assertEqual((state.source, state.local_from, state.air_from), ("older", "default", "default"))
        self.older()
        self.assertEqual(study_settings.now_in_force(self.root, self.data).source, "older")
        self.own_file({"pad_min": 4})
        self.assertEqual(study_settings.now_in_force(self.root, self.data).source, "own", "never both")
        self.assertEqual(study_settings.ZoneState("UTC", "UTC", "own", "own", {}).source, "default", "a state that is made without the file has the default")
        words = study_settings.OLDER_WORDS
        for part in ("no settings file of its own", "weather stations", "copied", "no longer read", "left exactly as it is"):
            self.assertIn(part, words)

    def test_a_file_of_changes_that_cannot_be_read_is_told_and_does_not_stop_the_zones(self):
        self.build()
        self.write(self.own / "corrections.json", "{broken")
        state = study_settings.now_in_force(self.root, self.data)
        self.assertEqual((state.local_tz, state.changes), (DEFAULT_ZONE, {}))
        self.assertIn("cannot be used", state.changes_problem)
        self.assertNotIn(str(self.tmp), state.changes_problem)

    def test_settings_that_cannot_be_used_are_refused_with_the_sentence_of_the_scan(self):
        self.build()
        self.own_file("{broken")
        self.refused(lambda: study_settings.now_in_force(self.root, self.data), "damaged")


# ================================================================================================================== saving
class SavingTheZones(Case):
    def test_z1_the_first_save_over_the_older_programs_file_keeps_every_other_setting(self):
        self.build()
        self.older()
        before = self.scan().settings
        self.assertEqual((before.weather_stations, before.weather_primary, before.pad_min), ((3, 4), 4, 9))
        snapshot = ss.snapshot(self.root)
        after = self.save("Europe/Budapest", "Europe/Prague")
        expected = dataclasses.replace(before, local_tz="Europe/Budapest", air_tz="Europe/Prague")
        self.assertEqual(after, expected)
        self.assertEqual(self.scan().settings, expected, "the scan reads the new file, which holds everything")
        self.assertEqual(self.saved(), {"local_tz": "Europe/Budapest", "air_tz": "Europe/Prague", "pad_min": 9, "wrist_label_offset_s": -30, "air_warmup_min": 7,
                                        "weather_stations": [3, 4], "weather_primary": 4})
        self.assertEqual(difference(snapshot, ss.snapshot(self.root)), {"_gazewake", os.path.join("_gazewake", "settings.json")},
                         "only the new file: the older program's file and the study's files are as they were")
        self.assertEqual(sorted(os.listdir(self.own)), ["settings.json", "weather"], "no lock file, no temporary file")

    def test_the_first_save_without_any_file_writes_the_defaults_with_the_two_zones(self):
        self.build(weather=False)
        self.assertFalse(self.own.exists())
        self.save("Europe/Budapest", "Europe/Budapest")
        self.assertEqual(self.saved(), {"local_tz": "Europe/Budapest", "air_tz": "Europe/Budapest", "pad_min": 5, "wrist_label_offset_s": -60, "air_warmup_min": 90,
                                        "weather_stations": [], "weather_primary": None})
        self.assertEqual(os.listdir(self.own), ["settings.json"])
        self.assertEqual(self.scan().settings, StudySettings(local_tz="Europe/Budapest", air_tz="Europe/Budapest"))
        raw = self.file.read_bytes()
        self.assertTrue(raw.isascii() and raw.endswith(b"}\n") and not raw.startswith(b"\xef\xbb\xbf"))

    def test_an_older_file_with_no_primary_station_saves_null(self):
        self.build()
        self.older({"local_tz": "Europe/Berlin", "reference_stations": [5], "reference_primary_station": None})
        self.save("Europe/Prague", "Europe/Prague")
        self.assertEqual((self.saved()["weather_stations"], self.saved()["weather_primary"]), ([5], None))
        self.assertEqual(self.scan().settings, StudySettings(local_tz="Europe/Prague", air_tz="Europe/Prague", weather_stations=(5,)))

    def test_only_one_zone_can_change(self):
        self.build()
        self.older()
        before = self.scan().settings
        after = self.save("Europe/Berlin", "Europe/Prague")                      # the clock of the people stays the older file's
        self.assertEqual(after, dataclasses.replace(before, air_tz="Europe/Prague"))
        self.assertEqual(self.scan().settings, after)

    def test_z2_a_later_save_keeps_every_name_that_the_file_holds_and_its_order(self):
        self.build()
        self.older()
        mine = {"my_note": "keep me, \u00e9\u00e8", "local_tz": "Europe/Prague", "nested": {"a": [1, {"b": None}]}, "air_tz": "Europe/Prague", "pad_min": 7}
        self.own_file(mine)
        before = self.scan().settings
        self.assertEqual(before, StudySettings(local_tz="Europe/Prague", air_tz="Europe/Prague", pad_min=7), "the older file is not read as well")
        after = self.save("Europe/Budapest", "Europe/Prague")
        self.assertEqual(after, dataclasses.replace(before, local_tz="Europe/Budapest"))
        saved = self.saved()
        self.assertEqual({k: v for k, v in saved.items() if k in mine and k != "local_tz"}, {k: v for k, v in mine.items() if k != "local_tz"})
        self.assertEqual(saved["local_tz"], "Europe/Budapest")
        self.assertEqual(list(saved)[:5], ["my_note", "local_tz", "nested", "air_tz", "pad_min"], "the names stay where the person put them")
        self.assertEqual(self.scan().settings, after)
        self.assertEqual(set(saved), set(mine) | set(StudySettings.__dataclass_fields__))
        self.assertIn("keep me, \u00e9\u00e8".encode("utf-8"), self.file.read_bytes(), "written as UTF-8, not as escapes")
        self.save("Europe/Berlin", "Europe/Berlin")                              # and once more
        self.assertEqual(self.saved()["my_note"], "keep me, \u00e9\u00e8")
        self.assertEqual(self.saved()["nested"], {"a": [1, {"b": None}]})

    def test_a_file_with_a_byte_order_mark_is_read_and_written_without_one(self):
        self.build()
        self.own_file(b"\xef\xbb\xbf" + json.dumps({"pad_min": 3, "extra": 1}).encode("utf-8"))
        self.save()
        self.assertFalse(self.file.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual((self.saved()["pad_min"], self.saved()["extra"]), (3, 1))

    def test_z2_a_file_that_cannot_be_used_is_never_replaced(self):
        self.build()
        too_large = b'{"a": "' + b"x" * (study_scan.MAX_SETTINGS_BYTES + 5) + b'"}'
        cases = {"broken": (b"{not json", "damaged"), "not an object": (b"[1, 2]", "damaged"), "empty": (b"", "damaged"), "too large": (too_large, "damaged"),
                 "a number where a zone belongs": (b'{"local_tz": 5}', '"local_tz" must be the name of a time zone'),
                 "a zone that is not known": (b'{"air_tz": "Mars/Phobos"}', "The setting air_tz of the study cannot be used."),
                 "text where a number belongs": (b'{"pad_min": "five"}', '"pad_min" must be a whole number'),
                 "a null where a zone belongs": (b'{"local_tz": null}', '"local_tz" must be')}
        for name, (content, word) in cases.items():
            with self.subTest(name):
                self.own_file(content)
                snapshot = ss.snapshot(self.root)
                text = self.refused(self.save, word, "Nothing was saved, and no file was changed.")
                self.assertEqual(ss.snapshot(self.root), snapshot, "not a byte, not a time of change, no file made")
                self.assertEqual(self.file.read_bytes(), content)
                self.assertEqual(sorted(os.listdir(self.own)), ["settings.json", "weather"])
                self.assertNotIn("\n", text)

    def test_z2_a_file_that_reads_but_cannot_be_written_back_is_refused_in_a_sentence_and_not_replaced(self):
        """A lone surrogate written as a JSON escape is read without a problem and cannot be written as UTF-8: that gave a raw UnicodeEncodeError and no sentence."""
        self.build()
        cases = {"a name that is not known": b'{"local_tz": "Europe/Vienna", "note": "\\ud800"}', "a key": b'{"\\udfff": 1}', "a nested value": b'{"a": [1, {"b": "\\udc00x"}]}'}
        for name, content in cases.items():
            with self.subTest(name):
                self.own_file(content)
                found = study_scan.read_settings(self.root, self.data)
                self.assertEqual((found.source, found.settings), ("own", StudySettings()), "it is read without a problem")
                snapshot = shape(ss.snapshot(self.root))                                       # the lock file was made and taken away: the time of change of the folder moved
                text = self.refused(self.save, "cannot be written down again", "Nothing was saved, and no file was changed.")
                self.assertNotIn("codec", text)
                self.assertNotIn("\n", text)
                self.assertEqual(shape(ss.snapshot(self.root)), snapshot, "not a byte of any file, no file made, no lock left")
                self.assertEqual(self.file.read_bytes(), content)
                self.assertEqual(sorted(os.listdir(self.own)), ["settings.json", "weather"])
        self.own_file(b'{"note": "fine \\u00e9", "local_tz": "Europe/Vienna"}')               # the same file without the surrogate saves
        self.save()
        self.assertEqual(self.saved()["note"], "fine \u00e9")

    def test_a_file_that_is_a_folder_is_not_replaced_either(self):
        self.build()
        (self.own / "settings.json").mkdir()
        snapshot = ss.snapshot(self.root)
        self.refused(self.save, "could not be opened", "Nothing was saved")
        self.assertEqual(ss.snapshot(self.root), snapshot)

    def test_z8_the_zones_that_are_in_force_already_write_nothing_and_make_no_folder(self):
        self.build(weather=False)
        self.assertFalse(self.own.exists())
        snapshot = ss.snapshot(self.root)
        self.assertEqual(self.save(DEFAULT_ZONE, DEFAULT_ZONE), StudySettings())
        self.assertEqual(ss.snapshot(self.root), snapshot)
        self.assertFalse(self.own.exists(), "not even the folder")
        self.older()
        snapshot = ss.snapshot(self.root)
        self.assertEqual(self.save("Europe/Berlin", "Europe/Vienna"), self.scan().settings)
        self.assertEqual(ss.snapshot(self.root), snapshot, "the older program's zones are the ones in force: nothing is written")
        self.assertFalse(self.own.exists())
        self.save("Europe/Prague", "Europe/Prague")
        snapshot = ss.snapshot(self.root)
        self.save("Europe/Prague", "Europe/Prague")
        self.assertEqual(ss.snapshot(self.root), snapshot, "also after a file of its own was written")

    def test_a_name_that_is_not_a_zone_makes_no_file_and_asks_for_none(self):
        self.build(weather=False)
        snapshot = ss.snapshot(self.root)
        with mock.patch("os.lstat", side_effect=AssertionError), mock.patch("os.mkdir", side_effect=AssertionError), mock.patch("os.path.isdir", side_effect=AssertionError), \
                mock.patch.object(study_settings, "_names_of_the_pc", return_value=[]):
            for local, air in (("Mars/Phobos", "UTC"), ("UTC", "Mars/Phobos"), ("", "UTC"), ("UTC", None)):
                with self.assertRaises(StudyError):
                    study_settings.save_zones(self.root, self.data, local, air)
        self.assertEqual(ss.snapshot(self.root), snapshot)
        self.assertFalse(self.own.exists())

    def test_the_settings_are_read_again_while_the_lock_is_held(self):
        """Another window saves between this one's look and its save: what it saved stays, as the settings of this one's save are built from it."""
        self.build()
        self.older()
        acquire = notes_store.SaveLock.acquire

        def meanwhile(lock):
            self.own_file({"local_tz": "Europe/Prague", "air_tz": "Europe/Prague", "pad_min": 12, "from_the_other_window": True})
            return acquire(lock)

        with mock.patch.object(notes_store.SaveLock, "acquire", meanwhile):
            after = self.save("Europe/Budapest", "Europe/Prague")
        self.assertEqual(after, StudySettings(local_tz="Europe/Budapest", air_tz="Europe/Prague", pad_min=12))
        self.assertEqual((self.saved()["pad_min"], self.saved()["from_the_other_window"]), (12, True))

    def test_the_other_window_may_have_made_the_wanted_zones_the_ones_in_force(self):
        self.build()
        acquire = notes_store.SaveLock.acquire

        def meanwhile(lock):
            self.own_file({"local_tz": "Europe/Budapest", "air_tz": "Europe/Prague"})
            return acquire(lock)

        with mock.patch.object(notes_store.SaveLock, "acquire", meanwhile):
            self.save("Europe/Budapest", "Europe/Prague")
        self.assertEqual(self.saved(), {"local_tz": "Europe/Budapest", "air_tz": "Europe/Prague"}, "nothing was added to what the other window wrote")

    def test_the_settings_that_come_back_are_those_in_force_after_the_save(self):
        self.build()
        self.older()
        self.assertEqual(self.save("Europe/Prague", "Europe/Vienna"), self.scan().settings)


# ================================================================================================================== the safe way of writing
class TheSafeWayOfWriting(Case):
    def test_z3_it_is_the_way_corrections_are_saved(self):
        self.assertIs(study_settings.atomic_write, study_corrections.atomic_write)
        self.assertIs(study_settings.SaveLock, study_corrections.SaveLock)
        self.assertIs(study_settings.study_corrections, study_corrections)
        self.assertEqual(study_settings.study_corrections.OWN_FOLDER, "_gazewake")
        self.assertEqual(study_settings.LOCK_NAME, "settings.json.lock")

    def test_z3_the_file_is_made_under_another_name_and_put_in_place_under_a_lock(self):
        self.build(weather=False)
        seen: dict = {}
        real_write, real_acquire = notes_store.atomic_write, notes_store.SaveLock.acquire

        def write(path, data):
            seen["write"] = (Path(path), sorted(os.listdir(self.own)))
            return real_write(path, data)

        def acquire(lock):
            seen["lock"] = Path(lock.path)
            return real_acquire(lock)

        with mock.patch.object(study_settings, "atomic_write", write), mock.patch.object(notes_store.SaveLock, "acquire", acquire):
            self.save()
        self.assertEqual(seen["lock"], self.own / "settings.json.lock")
        self.assertEqual(seen["write"], (self.own / "settings.json", ["settings.json.lock"]), "written while the lock file is there, and into _gazewake only")
        self.assertEqual(os.listdir(self.own), ["settings.json"], "the lock file and the temporary file are gone")

    def test_z3_nothing_outside_the_own_folder_is_written(self):
        self.build()
        self.older()
        snapshot = ss.snapshot(self.root)
        self.save()
        changed = difference(snapshot, ss.snapshot(self.root))
        self.assertTrue(changed and all(name == "_gazewake" or name.startswith("_gazewake" + os.sep) for name in changed), changed)

    def test_z3_a_second_window_that_saves_makes_this_one_wait_and_give_up_in_plain_words(self):
        self.build()
        self.own_file({"local_tz": "Europe/Prague"})
        other = notes_store.SaveLock(self.own / "settings.json.lock")
        self.assertTrue(other.acquire())
        try:
            data = self.file.read_bytes()
            with mock.patch.object(notes_store, "SAVE_LOCK_WAIT_S", 0.05):
                self.refused(self.save, "Another GazeWake window", "settings")
            self.assertEqual(self.file.read_bytes(), data)
            self.assertTrue((self.own / "settings.json.lock").exists(), "a save that gave up does not take away the lock file of the window that holds it")
            self.assertTrue(other.held)
        finally:
            other.release()
        self.assertEqual(sorted(os.listdir(self.own)), ["settings.json", "weather"])
        self.save()
        self.assertEqual(self.saved()["local_tz"], "Europe/Budapest")

    def test_z3_a_folder_that_this_save_made_is_removed_again_when_the_save_fails(self):
        self.build(weather=False)
        snapshot = ss.snapshot(self.root)
        with mock.patch.object(study_settings, "atomic_write", side_effect=PermissionError("secret")):
            text = self.refused(self.save, "could not be saved", "Nothing was changed")
        self.assertNotIn("secret", text)
        self.assertEqual(shape(ss.snapshot(self.root)), shape(snapshot))
        self.assertFalse(self.own.exists())

    def test_z3_a_read_only_place_leaves_everything_as_it_was(self):
        """The last step (the replacement of the file) fails, and the real atomic_write takes its temporary file away again."""
        self.build()
        self.older()
        self.own_file({"local_tz": "Europe/Prague"})
        snapshot = ss.snapshot(self.root)
        with mock.patch.object(notes_store, "_replace", side_effect=PermissionError("secret")):
            text = self.refused(self.save, "could not be saved", "Nothing was changed")
        self.assertNotIn("secret", text)
        self.assertEqual(shape(ss.snapshot(self.root)), shape(snapshot), "also no temporary file and no lock file")
        self.assertEqual(self.saved(), {"local_tz": "Europe/Prague"})
        with mock.patch.object(study_corrections.os, "mkdir", side_effect=PermissionError("secret")):
            (self.own / "settings.json").unlink()
            (self.own / "weather").rename(self.tmp / "weather-moved")
            self.own.rmdir()
            snapshot = ss.snapshot(self.root)
            self.refused(self.save, "could not be made", "Check that you may write there")
        self.assertEqual(shape(ss.snapshot(self.root)), shape(snapshot))

    def test_z3_a_linked_own_folder_is_never_followed(self):
        self.build(weather=False)
        outside = self.tmp / "outside"
        self.write(outside / "kept.txt", "kept")
        self.junction(outside, self.own)
        snapshot = ss.snapshot(outside)
        self.refused(self.save, "link", "Nothing was saved")
        self.assertEqual(ss.snapshot(outside), snapshot, "nothing was written where the link points")
        self.assertEqual(os.listdir(outside), ["kept.txt"])
        self.refused(lambda: study_settings.now_in_force(self.root, self.data), "link")

    def test_z3_a_linked_settings_file_is_never_followed(self):
        self.build(weather=False)
        self.own.mkdir()
        outside = self.write(self.tmp / "outside.json", json.dumps({"local_tz": "Europe/Prague"}))
        try:
            os.symlink(outside, self.file)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"symbolic links cannot be made here ({type(e).__name__})")
        self.refused(self.save, "link", "Nothing was saved")
        self.assertEqual(json.loads(outside.read_text()), {"local_tz": "Europe/Prague"})

    def test_z3_a_linked_lock_file_is_refused(self):
        self.build()
        outside = self.write(self.tmp / "outside.lock", "x")
        try:
            os.symlink(outside, self.own / "settings.json.lock")
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"symbolic links cannot be made here ({type(e).__name__})")
        snapshot = ss.snapshot(self.root)
        self.refused(self.save, "settings.json.lock", "link")
        self.assertEqual(ss.snapshot(self.root), snapshot)
        self.assertEqual(outside.read_text(), "x")

    def test_z3_a_file_where_the_own_folder_belongs_is_refused(self):
        self.build(weather=False)
        self.write(self.own, "a file where the folder belongs")
        self.refused(self.save, "_gazewake")
        self.assertEqual(self.own.read_text(), "a file where the folder belongs")

    def test_z3_a_study_folder_that_is_not_there_is_refused(self):
        self.refused(lambda: study_settings.save_zones(self.tmp / "absent", self.tmp / "absent", "UTC", "UTC"), "was not found")
        self.assertFalse((self.tmp / "absent").exists())

    def test_z3_a_network_folder_is_refused_before_the_file_system_is_asked(self):
        path = r"\\server\share\study"
        with mock.patch("os.lstat", side_effect=AssertionError), mock.patch("os.mkdir", side_effect=AssertionError), mock.patch("os.path.isdir", side_effect=AssertionError), \
                mock.patch("os.scandir", side_effect=AssertionError), mock.patch.object(study_settings, "_names_of_the_pc", return_value=[]):
            for action in (lambda: study_settings.save_zones(path, path, "Europe/Prague", "Europe/Prague"), lambda: study_settings.now_in_force(path, path)):
                self.assertNotIn("server", self.refused(action, "network"))


# ================================================================================================================== what the choice does to the prepared data
class TheDatabaseFollows(Case):
    def ensure(self, **options):
        return study_db.ensure_database(self.scan(), **options)

    def test_z4_a_changed_zone_makes_the_next_build_rebuild_the_study_database(self):
        self.build()
        path, rebuilt, table = self.ensure()
        self.assertEqual((rebuilt, table.local_tz), (True, DEFAULT_ZONE))
        self.assertEqual(self.ensure(), (path, False, None), "as before: up to date")
        mark = study_db.fingerprint(self.scan())
        self.save("Europe/Athens", DEFAULT_ZONE)                                   # the clock of the people only
        self.assertNotEqual(study_db.fingerprint(self.scan()), mark)
        path, rebuilt, table = self.ensure()
        self.assertTrue(rebuilt, "the stale check of the database sees the new zone")
        self.assertEqual(table.local_tz, "Europe/Athens")
        self.assertEqual(study_db.load_table(path).local_tz, "Europe/Athens")
        self.assertEqual(self.ensure(), (path, False, None))
        mark = study_db.fingerprint(self.scan())
        self.save("Europe/Athens", "Europe/Prague")                                # the zone of the air sensor only: the file says UTC+01:00, which Prague has in March
        self.assertNotEqual(study_db.fingerprint(self.scan()), mark)
        self.assertTrue(self.ensure()[1])
        self.assertFalse(self.ensure()[1])

    def test_z4_the_clock_times_of_the_table_are_those_of_the_new_zone_and_the_day_stays_the_folders(self):
        self.build()
        walk = lambda table: next(row for row in table.rows if row["participant"] == "P01" and row["phase"] == "walk" and row["walk_min"] == 0)   # noqa: E731
        first = walk(self.ensure()[2])
        self.assertEqual((first["time_local"], first["time_utc"], first["date"]), ("2031-03-04T10:00:00+01:00", "2031-03-04T09:00:00Z", D1))
        self.save("Europe/Athens", DEFAULT_ZONE)
        table = self.ensure()[2]
        later = walk(table)
        self.assertEqual((later["time_local"], later["time_utc"], later["date"]), ("2031-03-04T11:00:00+02:00", "2031-03-04T09:00:00Z", D1),
                         "the same instant, written on the other clock")
        self.assertEqual(table.local_tz, "Europe/Athens")

    def test_z4_saving_what_the_older_file_had_already_changes_no_value_and_costs_no_rebuild(self):
        self.build()
        self.older()
        self.ensure()
        mark = study_db.fingerprint(self.scan())
        self.own_file({"local_tz": "Europe/Berlin", "air_tz": "Europe/Vienna", "pad_min": 9, "wrist_label_offset_s": -30, "air_warmup_min": 7,
                       "weather_stations": [3, 4], "weather_primary": 4})                      # what the first save of study_settings writes for this older file
        self.assertEqual(study_db.fingerprint(self.scan()), mark)
        self.assertEqual(self.ensure()[1], False)

    def test_z4_the_same_files_and_zones_give_the_same_table_as_before_the_choice_existed(self):
        """Nothing that makes values was changed by the choice of zones: a table made from the defaults is the one that the settings file of a study
        that names the default zones gives, so that study_db.BUILD_VERSION needs no new number."""
        self.build()
        plain = study_table.build_table(self.scan())
        self.own_file({"local_tz": DEFAULT_ZONE, "air_tz": DEFAULT_ZONE})
        named = study_table.build_table(self.scan())
        self.assertEqual((named.rows, named.local_tz, named.notes, named.pad_min), (plain.rows, plain.local_tz, plain.notes, plain.pad_min))


# ================================================================================================================== everything follows the choice
class EverythingFollows(Case):
    def test_z5_the_scan_names_the_clock_times_on_the_clock_of_the_study(self):
        self.build()
        details = {}
        for zone in (DEFAULT_ZONE, "UTC", "Europe/Athens"):
            if zone != DEFAULT_ZONE:
                self.save(zone, DEFAULT_ZONE)
            info = self.scan()
            self.assertEqual(info.settings.local_tz, zone)
            details[zone] = {s: info.participants[0].sources[s].detail for s in ("eye", "gps")}
        self.assertEqual(details[DEFAULT_ZONE]["gps"], "Recorded 10:00 to 10:03 (3 min).")
        self.assertEqual(details["UTC"]["gps"], "Recorded 09:00 to 09:03 (3 min).")
        self.assertEqual(details["Europe/Athens"]["gps"], "Recorded 11:00 to 11:03 (3 min).")
        self.assertEqual(details["Europe/Athens"]["eye"], "Recorded 11:00 to 11:02 (2 min).")

    def test_z5_the_air_sensors_zone_decides_whether_its_file_fits(self):
        """The heading of the file says UTC+01:00: Vienna, Prague and Budapest have that in March; UTC does not, so the file is refused and the data check says so."""
        self.build()
        for zone in ("Europe/Prague", "Europe/Budapest"):
            self.save(DEFAULT_ZONE, zone)
            air = self.scan().participants[0].sources["air"]
            self.assertEqual((air.status, air.detail), ("ok", "Measured 06:00 to 18:00 (12 h)."), zone)
        self.save(DEFAULT_ZONE, "UTC")
        air = self.scan().participants[0].sources["air"]
        self.assertEqual(air.status, "problem")
        self.assertIn("does not fit the time zone UTC", air.detail + " ".join(f.text for f in self.scan().participants[0].findings))

    def test_z5_the_exported_notes_name_the_zone(self):
        self.build()
        self.save("Europe/Athens", DEFAULT_ZONE)
        table = study_db.ensure_database(self.scan())[2]
        out = self.tmp / "out"
        out.mkdir()
        _, notes = study_export.export_csv(table, out / "t.csv", "standard", self.scan())
        self.assertIn("Time zone of the column time_local: Europe/Athens", Path(notes).read_text(encoding="utf-8"))

    def test_z5_files_that_are_added_are_put_under_the_day_on_the_clock_of_the_study(self):
        """A file whose first time is 12:00 UTC on 4 March belongs to 4 March in Vienna (13:00) and to 5 March in Auckland (01:00)."""
        from gazewake_qt import study_add
        empty = self.tmp / "new study"
        empty.mkdir()
        noon = ss.local_s(D1, "12:00", "UTC")
        gpx = self.write(self.tmp / "downloads" / "walk.gpx", "<gpx/>")
        item = study_add.Item("gps", [str(gpx)], "walk.gpx", 6, noon, noon + 600)
        days = {}
        for zone in (DEFAULT_ZONE, "Pacific/Auckland"):
            if zone != DEFAULT_ZONE:
                study_settings.save_zones(empty, empty, zone, DEFAULT_ZONE)              # a new study: the zone is chosen before anything is added
            self.assertEqual(study_add.settings_for(empty).local_tz, zone)
            days[zone] = study_add.plan(empty, [item])[0].day
        self.assertEqual(days, {DEFAULT_ZONE: D1, "Pacific/Auckland": "2031-03-05"})


# ================================================================================================================== saved time changes and a recording near midnight
class SavedChangesStay(Case):
    """The words of the dialog about saved time changes: they keep acting on the same participant and day when the clock of the people changes, and the date that
    is shown for a recording close to midnight follows the new clock."""

    def test_z6_a_recording_that_moves_to_the_next_date_keeps_its_day_folder_and_its_saved_changes(self):
        self.build(small_days(late=True))
        gps = study_corrections.add(self.root, "gps", D1, "P02", 60, "made-up reason", now=1_900_000_000)
        air = study_corrections.add(self.root, "air", D1, None, 120, "made-up reason", now=1_900_000_000)
        before = self.scan()
        late = lambda info: next(p for p in info.participants if p.pid == "P02")             # noqa: E731
        self.assertEqual(late(before).sources["gps"].detail, "Recorded 23:31 to 23:34 (3 min).", "23:30 Vienna, and the change of 1 minute")
        self.save("Europe/Athens", DEFAULT_ZONE)                                              # one hour ahead of Vienna in March: 00:30 on 5 March
        after = self.scan()
        p = late(after)
        self.assertEqual(p.sources["gps"].detail, "Recorded 5 Mar 00:31 to 5 Mar 00:34 (3 min).", "the other date and clock; the change of 1 minute still applies")
        self.assertEqual((p.pid, p.day), ("P02", D1), "the participant's day is the name of the day folder")
        self.assertEqual({c.id for c in after.corrections}, {gps.id, air.id}, "both saved changes are in force, as saved")
        self.assertEqual(offsets_for(after.corrections, "P02", D1), offsets_for(before.corrections, "P02", D1))
        self.assertEqual(offsets_for(after.corrections, "P02", D1), {"gps": 60, "wrist": 0, "air": 120})
        codes = {f.code for f in p.findings}
        self.assertIn("CORRECTED", codes)
        self.assertNotIn("CORRECTION_UNUSED", codes, "no change was left without a participant")
        self.assertEqual([c for c in study_corrections.load(self.root)], [gps, air], "the file of the changes was not touched")
        table = study_table.build_table(after)
        rows = [row for row in table.rows if row["participant"] == "P02"]
        self.assertEqual({row["date"] for row in rows}, {D1}, "the table's day is the day folder's")
        self.assertTrue(any(row["time_local"].startswith("2031-03-05T00:") for row in rows), "its times are on the new clock")
        self.assertEqual([c.id for c in table.corrections], [gps.id, air.id])

    def test_z6_a_change_of_a_wrong_zone_is_counted_twice_and_the_dialog_says_to_look_at_it_again(self):
        """A change that moved the air sensor by an hour because its zone was wrong stays an hour: after the zone is right, it is one hour too much."""
        self.build()
        self.save(DEFAULT_ZONE, "Europe/Prague")
        study_corrections.add(self.root, "air", D1, None, 3600, "the sensor was read in the wrong zone", now=1_900_000_000)
        info = self.scan()
        self.assertEqual(offsets_for(info.corrections, "P01", D1)["air"], 3600)
        self.save(DEFAULT_ZONE, "Europe/Vienna")                                           # the same offset in March: the change is still 3600 s
        self.assertEqual(offsets_for(self.scan().corrections, "P01", D1)["air"], 3600, "it is not worked out again")
        text = " ".join(study_settings.SAVING_WORDS)
        for part in ("stay as they are", "fixed number of seconds", "None is renamed, moved or worked out again", "look at it again"):
            self.assertIn(part, text)

    def test_the_numbers_of_saved_changes_in_words(self):
        zd = study_settings
        self.assertEqual(zd.changes_words({}), "Saved time changes in this study: none.")
        self.assertEqual(zd.changes_words({"gps": 1}), "Saved time changes in this study: 1 (phone gps 1). They stay, as described below.")
        self.assertEqual(zd.changes_words({"wrist": 2, "air": 1, "gps": 1}), "Saved time changes in this study: 4 (air sensor 1, phone gps 1, wristband 2). They stay, as described below.")
        self.assertIn("could not be counted", zd.changes_words({}, "The file is broken."))


if __name__ == "__main__":
    unittest.main()
