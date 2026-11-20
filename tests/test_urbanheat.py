"""Tests of gazewake/urbanheat.py with a synthetic SQLite file (tests/synthetic.py). No real data.
Run:  python -I -B -X utf8 tests/test_urbanheat.py"""
import hashlib
import math
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402
from gazewake import urbanheat as uh  # noqa: E402

NS = 1_000_000_000
GROUP_ORDER = ["Wristband (Empatica)", "Air sensor (Atmotube)", "Weather station", "Phone GPS", "Eye tracker", "Other"]


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def edit(path, *statements: str) -> None:
    con = sqlite3.connect(path)
    try:
        for sql in statements:
            con.execute(sql)
        con.commit()
    finally:
        con.close()


_SHARED = {}


def setUpModule():                                                         # built once for all test classes
    tmp = tempfile.TemporaryDirectory(prefix="gw uh #% äü ")                # spaces, '#', '%' and umlauts in the folder name
    d = Path(tmp.name)
    export = synthetic.build_export_zip(d / "e.zip", seconds=300, deflate=False)
    path = d / "urban heat #1 100%.sqlite"                                # spaces, '#' and '%' in the name
    _SHARED.update(tmp=tmp, dir=d, export=export, path=path, db_info=synthetic.build_urban_heat_db(path, export=export))


def tearDownModule():
    _SHARED["tmp"].cleanup()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir, cls.export, cls.path, cls.db_info = (_SHARED[k] for k in ("dir", "export", "path", "db_info"))
        cls.db = uh.UrbanHeatDb(str(cls.path))
        cls.pid = cls.db_info["participant"]

    def fresh_db(self, name, **kw):
        p = self.dir / name
        info = synthetic.build_urban_heat_db(p, export=self.export, **kw)
        return p, info

    def assertPlainError(self, ctx, *needles):
        text = str(ctx.exception)
        self.assertNotIn(str(self.dir), text)
        self.assertNotIn(self.dir.name, text)
        self.assertNotIn("Traceback", text)
        self.assertNotIn("sqlite3.", text)
        for n in needles:
            self.assertIn(n, text)


class Opening(Base):
    def test_a_path_with_spaces_hash_and_percent_opens(self):
        self.assertIn("#", str(self.path))
        self.assertIn("%", str(self.path))
        self.assertEqual(self.db.participant_for_recording(self.export["recording_id"]), self.pid)

    def test_a_relative_path_and_path_objects_open(self):
        self.assertEqual(uh.UrbanHeatDb(self.path).participant_for_recording(self.export["recording_id"]), self.pid)

    def test_the_file_is_opened_read_only_and_never_changed(self):
        before = sha(self.path)
        self.db.minute_tracks(self.pid)
        self.db.route(self.pid)
        self.db.walk_ns(self.pid)
        self.db.participant_for_recording(self.export["recording_id"])
        self.assertEqual(sha(self.path), before)
        con = sqlite3.connect(self.db._uri, uri=True)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("CREATE TABLE sneaky (a)")
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("DELETE FROM walk")
        finally:
            con.close()
        self.assertEqual(sha(self.path), before)
        self.assertTrue(self.db._uri.endswith("?mode=ro"))
        self.assertNotIn(" ", self.db._uri)                                # percent-encoded: a plain space would break the URI


class Participant(Base):
    def test_known_recording(self):
        rid = self.export["recording_id"]
        self.assertEqual(self.db.participant_for_recording(rid), "P01")
        self.assertEqual(self.db.participant_for_recording(rid.upper()), "P01")
        self.assertEqual(self.db.participant_for_recording(f"  {rid}\n"), "P01")
        other_pid, other_rec = self.db_info["other_participants"][0]
        self.assertEqual(self.db.participant_for_recording(other_rec), other_pid)

    def test_unknown_or_empty(self):
        for bad in ("-".join("0" * k for k in (8, 4, 4, 4, 12)), "", None, "x" * 500):               # an id that is in no table
            self.assertIsNone(self.db.participant_for_recording(bad), repr(bad))

    def test_falls_back_to_the_participant_table(self):
        p, info = self.fresh_db("fallback.sqlite")
        edit(p, "DELETE FROM neon_recording")
        self.assertEqual(uh.UrbanHeatDb(str(p)).participant_for_recording(self.export["recording_id"]), "P01")


class Walk(Base):
    def test_walk_is_the_first_and_last_gps_fix(self):
        first, last = self.db.walk_ns(self.pid)
        self.assertEqual((first, last), (self.db_info["walk_first_ns"], self.db_info["walk_last_ns"]))
        start, end = self.export["start_ns"], self.export["start_ns"] + self.export["duration_ns"]
        self.assertTrue(start < first < last < end, "the synthetic walk lies inside the recording")

    def test_without_a_walk_row_the_gps_fixes_decide(self):
        p, info = self.fresh_db("nowalkrow.sqlite")
        edit(p, "DELETE FROM walk")
        self.assertEqual(uh.UrbanHeatDb(str(p)).walk_ns("P01"), (info["walk_first_ns"], info["walk_last_ns"]))

    def test_nothing_known(self):
        self.assertIsNone(self.db.walk_ns("P99"))
        self.assertIsNone(self.db.route("P99"))
        self.assertEqual(self.db.minute_tracks("P99"), [])


class Route(Base):
    def test_route_matches_gps_fix(self):
        r = self.db.route(self.pid)
        truth = self.db_info["route"]
        self.assertEqual((r.t_ns.typecode, r.lat.typecode, r.lon.typecode, r.speed_ms.typecode, r.hacc_m.typecode), ("q", "d", "d", "d", "d"))
        self.assertEqual(list(r.t_ns), [g["t_ns"] for g in truth])
        self.assertEqual(list(r.lat), [g["lat"] for g in truth])
        self.assertEqual(list(r.lon), [g["lon"] for g in truth])
        for got, want in zip(r.speed_ms, [g["speed_ms"] for g in truth]):
            self.assertTrue(math.isnan(got) if want is None else got == want)
        for got, want in zip(r.hacc_m, [g["hacc_m"] for g in truth]):
            self.assertTrue(math.isnan(got) if want is None else got == want)
        self.assertTrue(any(math.isnan(v) for v in r.speed_ms), "NULL speed becomes NaN")
        self.assertTrue(all(b > a for a, b in zip(r.t_ns, r.t_ns[1:])))

    def test_a_gps_gap_stays_a_gap(self):
        r = self.db.route(self.pid)
        gaps = [b - a for a, b in zip(r.t_ns, r.t_ns[1:]) if b - a > NS]
        self.assertEqual(gaps, [6 * NS])                                    # five missing seconds, nothing interpolated

    def test_only_this_participants_fixes(self):
        r = self.db.route(self.pid)
        r2 = self.db.route(self.db_info["other_participants"][0][0])
        self.assertNotEqual(list(r.t_ns), list(r2.t_ns))


class MinuteTracks(Base):
    def setUp(self):
        self.tracks = self.db.minute_tracks(self.pid)
        self.by = {t.column: t for t in self.tracks}
        self.expected = [c for c in self.db_info["numeric_columns"] if c not in uh.EXCLUDED_COLUMNS]

    def test_which_columns_become_tracks(self):
        self.assertEqual(sorted(self.by), sorted(self.expected))
        self.assertEqual(len(self.tracks), len(self.by))
        for column in self.db_info["text_columns"] + self.db_info["empty_columns"] + self.db_info["mixed_columns"]:
            self.assertNotIn(column, self.by, column)
        for column in ("participant", "date", "time_local", "time_utc", "phase", "walk_min", "gps_lat", "gps_lon", "atmo_lat", "atmo_lon"):
            self.assertNotIn(column, self.by, column)
        self.assertIn("atmo_blank_gaps", self.by, "empty text counts as 'no value', the numbers stay")
        self.assertIn("gps_n_fix", self.by, "a column of zeros and numbers is a signal")

    def test_values_and_times(self):
        minutes = self.db_info["minute_ns"]
        for t in self.tracks:
            self.assertEqual(t.t_ns.typecode, "q")
            self.assertEqual(t.v.typecode, "d")
            self.assertEqual(list(t.t_ns), minutes)
            self.assertTrue(all(m % (60 * NS) == 0 for m in t.t_ns), "time_utc is the START of the minute")
            want = self.db_info["values"][t.column]
            self.assertEqual(len(t.v), len(want))
            for got, w in zip(t.v, want):
                if w is None or w == "":
                    self.assertTrue(math.isnan(got), t.column)
                else:
                    self.assertAlmostEqual(got, w, places=9, msg=t.column)
        self.assertTrue(any(math.isnan(v) for v in self.by["emp_hr_bpm"].v), "holes stay holes")
        self.assertTrue(self.by["emp_hr_bpm"].t_ns is self.by["atmo_rh_pct"].t_ns or self.by["emp_hr_bpm"].t_ns == self.by["atmo_rh_pct"].t_ns)

    def test_groups_and_order(self):
        groups = {"emp_": "Wristband (Empatica)", "atmo_": "Air sensor (Atmotube)", "ref_": "Weather station", "gps_": "Phone GPS", "neon_": "Eye tracker"}
        for t in self.tracks:
            want = next((g for p, g in groups.items() if t.column.startswith(p)), "Other")
            self.assertEqual(t.group, want, t.column)
        ranks = [GROUP_ORDER.index(t.group) for t in self.tracks]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(self.tracks[-1].column, "quality_index")
        self.assertEqual(self.tracks[-1].group, "Other")
        in_table = [c for c in self.db_info["columns"] if c in self.by and c.startswith("emp_")]
        self.assertEqual([t.column for t in self.tracks if t.column.startswith("emp_")], in_table, "table order is kept inside a group")

    def test_units_descriptions_and_labels_come_from_the_dictionary(self):
        t = self.by["emp_hr_bpm"]
        self.assertEqual((t.unit, t.description, t.label), ("bpm", "heart rate", "Heart rate"))
        self.assertEqual(self.by["emp_skin_temp_c"].label, "WRIST SKIN temperature")
        self.assertEqual(self.by["atmo_temp_c"].label, "Air temperature at the air sensor")
        self.assertEqual(self.by["gps_dist_m"].label, "Distance walked")
        self.assertEqual(self.by["ref_tl_c"].label, "Reference station air temperature")
        self.assertEqual(self.by["ref_tl_c"].description, self.db_info["dictionary"]["ref_tl_c"][1])
        self.assertEqual(self.by["gps_n_fix"].unit, "")
        self.assertEqual(self.by["emp_paren_first"].label, "A value whose description starts with a bracket")
        self.assertTrue(all(0 < len(t.label) <= 60 for t in self.tracks))
        self.assertTrue(self.by["ref_long_label"].label.endswith("…"))
        self.assertLessEqual(len(self.by["ref_long_label"].label), 60)

    def test_a_column_without_a_dictionary_row_still_works(self):
        t = self.by["emp_unlisted_value"]
        self.assertEqual((t.unit, t.description, t.label), ("", "", "Unlisted value"))

    def test_only_the_asked_participant(self):
        other = self.db_info["other_participants"][0][0]
        a = self.by["emp_hr_bpm"]
        b = {t.column: t for t in self.db.minute_tracks(other)}["emp_hr_bpm"]
        self.assertNotEqual(list(a.t_ns), list(b.t_ns))
        self.assertGreater(sum(x for x in b.v if x == x) / sum(1 for x in b.v if x == x), 150)        # the other person's synthetic offset is +100 bpm

    def test_eight_threads_read_at_once(self):
        results, errors = [], []

        def work():
            try:
                results.append([(t.column, list(t.t_ns)[:3]) for t in self.db.minute_tracks(self.pid)])
            except Exception as e:                                           # pragma: no cover - reported below
                errors.append(repr(e))
        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 8)
        self.assertTrue(all(r == results[0] for r in results))


class Labels(unittest.TestCase):
    def test_first_clause_rules(self):
        d = {"emp_a": "heart rate", "emp_b": "WRIST SKIN temperature, not air temperature", "atmo_c": "air temperature at the Atmotube (see caveats: sun, body, warm-up)",
             "ref_d": "reference station (5925) air temperature: the last 10-minute reading", "gps_e": "distance walked: sum of straight steps",
             "emp_f": "pulse-rate variability - only computed at rest [same value as the device table of that minute]", "emp_g": "wearing detection. More text.",
             "neon_h": "seconds of eye-tracker data in the minute (60 = complete)"}
        out = uh.make_labels(list(d), d)
        self.assertEqual(out, {"emp_a": "Heart rate", "emp_b": "WRIST SKIN temperature", "atmo_c": "Air temperature at the Atmotube",
                               "ref_d": "Reference station air temperature", "gps_e": "Distance walked", "emp_f": "Pulse-rate variability",
                               "emp_g": "Wearing detection", "neon_h": "Seconds of eye-tracker data in the minute"})

    def test_a_colon_inside_a_word_is_no_delimiter_and_a_code_definition_is_no_name(self):
        d = {"emp_a": "heart rate kept in check:low_hr_walking minutes, see notes", "atmo_warmup": "1 = less than 90 min since the sensor started reporting (a flag only)",
             "atmo_charging": "yes = on the charger, blank = not charging", "emp_b": "PM2.5 and 0.5 m/s"}
        out = uh.make_labels(list(d), d)
        self.assertEqual(out, {"emp_a": "Heart rate kept in check:low_hr_walking minutes", "atmo_warmup": "Warmup", "atmo_charging": "Charging", "emp_b": "PM2.5 and 0.5 m/s"})

    def test_a_second_clause_tells_two_names_apart_before_the_column_name_is_used(self):
        d = {"emp_bodypos_left": "body position estimate, left-wrist assumption [same value as the device table]",
             "emp_bodypos_right": "body position estimate, right-wrist assumption [same value as the device table]"}
        out = uh.make_labels(list(d), d)
        self.assertEqual(out, {"emp_bodypos_left": "Body position estimate, left-wrist assumption", "emp_bodypos_right": "Body position estimate, right-wrist assumption"})

    def test_same_names_in_one_group_are_told_apart(self):
        d = {f"emp_actigraphy_{a}": f"Wristband actigraphy counts per minute (axis {a}); a different scale from the others" for a in "xyz"}
        out = uh.make_labels(list(d), d)
        self.assertEqual(out["emp_actigraphy_y"], "Wristband actigraphy counts per minute (axis y)")
        self.assertEqual(len(set(out.values())), 3)
        same = {"emp_p": "identical text", "emp_q": "identical text", "atmo_p": "identical text"}
        out = uh.make_labels(list(same), same)
        self.assertEqual((out["emp_p"], out["emp_q"], out["atmo_p"]), ("Identical text (emp_p)", "Identical text (emp_q)", "Identical text"))

    def test_never_longer_than_sixty_characters(self):
        long_text = "a very long first clause with no punctuation at all that just keeps on going and going and going"
        d = {"emp_aaaaaaaaaaaaaaaaaaaaaaaa": long_text, "emp_bbbbbbbbbbbbbbbbbbbbbbbb": long_text, "ref_z": "x" * 200}
        out = uh.make_labels(list(d), d)
        self.assertTrue(all(len(v) <= 60 for v in out.values()), out)
        self.assertEqual(len(set(out.values())), 3)

    def test_fallbacks(self):
        out = uh.make_labels(["emp_unknown_thing", "plain_name", "emp_notes"], {"emp_notes": "(see the notes)"})
        self.assertEqual(out, {"emp_unknown_thing": "Unknown thing", "plain_name": "Plain name", "emp_notes": "Notes"})


class Errors(Base):
    def test_file_missing_or_not_a_file(self):
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(self.dir / "nothing.sqlite"))
        self.assertPlainError(cm, "could not be found")
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(self.dir))
        self.assertPlainError(cm, "could not be found")

    def test_a_file_that_is_not_sqlite(self):
        p = self.dir / "text.sqlite"
        p.write_text("this is not a database, just some text that is long enough to look like a file " * 5, encoding="utf-8")
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(p))
        self.assertPlainError(cm, "not a usable Urban Heat database", "SQLite")

    def test_an_empty_file_has_no_tables(self):
        p = self.dir / "empty.sqlite"
        p.write_bytes(b"")
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(p))
        self.assertPlainError(cm, "missing the tables", "'analysis_minute'", "Run_Urban_Heat_Database.bat")

    def test_each_missing_table_is_named(self):
        for table in synthetic.TABLES:
            p, _ = self.fresh_db(f"no_{table}.sqlite", omit_tables=(table,))
            with self.assertRaises(uh.UrbanHeatError, msg=table) as cm:
                uh.UrbanHeatDb(str(p))
            self.assertPlainError(cm, f"missing the table '{table}'", "Run_Urban_Heat_Database.bat", "without a database")

    def test_several_missing_tables(self):
        p, _ = self.fresh_db("two_missing.sqlite", omit_tables=("walk", "gps_fix"))
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(p))
        self.assertPlainError(cm, "missing the tables", "'walk'", "'gps_fix'")

    def test_missing_column_is_named(self):
        p, _ = self.fresh_db("nocolumn.sqlite")
        edit(p, "ALTER TABLE gps_fix DROP COLUMN hacc_m")
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(p))
        self.assertPlainError(cm, "'gps_fix'", "'hacc_m'")

    def test_a_database_held_by_another_program(self):
        p, _ = self.fresh_db("locked.sqlite")
        db = uh.UrbanHeatDb(str(p))
        holder = sqlite3.connect(p, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        try:
            with mock.patch.object(uh, "BUSY_TIMEOUT_S", 0.2):
                with self.assertRaises(uh.UrbanHeatError) as cm:
                    db.route("P01")
            self.assertPlainError(cm, "in use by another program")
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertIsNotNone(db.route("P01"))                                # fine again once released

    def test_unreadable_times_are_reported(self):
        p, _ = self.fresh_db("badtime.sqlite")
        edit(p, "UPDATE analysis_minute SET time_utc = 'garbage' WHERE participant = 'P01' AND time_utc = (SELECT MIN(time_utc) FROM analysis_minute WHERE participant = 'P01')",
             "UPDATE gps_fix SET t_utc = 'garbage' WHERE participant_id = 'P01' AND t_utc = (SELECT MIN(t_utc) FROM gps_fix WHERE participant_id = 'P01')",
             "UPDATE walk SET first_fix_utc = 'garbage' WHERE participant_id = 'P01'")
        db = uh.UrbanHeatDb(str(p))
        for call in (lambda: db.minute_tracks("P01"), lambda: db.route("P01"), lambda: db.walk_ns("P01")):
            with self.assertRaises(uh.UrbanHeatError) as cm:
                call()
            self.assertPlainError(cm, "cannot be read as a date and time")

    def test_a_file_that_goes_missing_after_opening(self):
        p, _ = self.fresh_db("vanishing.sqlite")
        db = uh.UrbanHeatDb(str(p))
        p.unlink()
        with self.assertRaises(uh.UrbanHeatError) as cm:
            db.route("P01")
        self.assertPlainError(cm)


if __name__ == "__main__":
    unittest.main(verbosity=2)
