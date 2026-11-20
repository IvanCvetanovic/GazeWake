"""Tests of the tidy files (gazewake/tidy.py): the long file, the wide file, the codebook, the two CSV styles, the bundle, the README and the two scripts, the names of the
variables, the descriptive numbers of a signal (pinned against metrics.compute), and the parts that stats.pool needs. Pure data, no server. Synthetic data only.
Expectations are written out or worked out by hand (the arithmetic is in a comment); a number is never judged by the code that made it.
Run:  python -I -B -X utf8 tests/test_tidy.py"""
import array
import csv
import io
import itertools
import json
import math
import random
import re
import sys
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_stats as cs  # noqa: E402
from test_metrics import intervals, make_session, track  # noqa: E402
from gazewake import metrics, stats, tidy  # noqa: E402

NAN = math.nan
UNIT_OF = {"gaze_samples": "count", "fixations_per_min": "per min"}


# ---------------------------------------------------------------------------------------------------------------------------------
# a small world: two walks, two signals (one with an unsafe id), tricky text
# ---------------------------------------------------------------------------------------------------------------------------------
HR = tidy.Signal("emp_hr_bpm", tidy.safe_base("emp_hr_bpm"), "Heart rate", "bpm", "Wristband", "wristband", "about a minute", "step")
EDA = tidy.Signal("sig_p01_eda-uS.raw", tidy.safe_base("sig_p01_eda-uS.raw"), "Skin conductance", "uS", "Imported", "imported: p01_eda", "imported file; times as given", "line")
TRICKY = ['=1+1 crossing', '-5 minus', '+plus', '@at', '\tTab', 'Café, "bench"; ö\nnext line', "plain", ""]


def values_for(walk_seed: int, seg: int, signals) -> dict:
    """Numbers that are easy to recognise: fixed variables get a value that tells the walk, the stretch and the variable; every 5th is missing."""
    out = {}
    for i, name in enumerate(cs.FIXED_NAMES):
        out[name] = None if (i + seg) % 5 == 0 else walk_seed * 1000.0 + seg * 10 + i + 0.125
    for sig in signals:
        for j, suffix in enumerate(cs.SIGNAL_SUFFIXES):
            out[f"{sig.base}_{suffix}"] = None if (j + seg) % 4 == 0 else -(walk_seed + seg + j) * 0.1
    return out


def make_walk(number: int, signals, labels, *, key=None, group="", left_out=0, areas=False) -> tidy.Walk:
    segs = []
    for i, label in enumerate(labels):
        kind = "recording" if i == 0 else "walk" if i == 1 else "annotation"
        segment_id = kind if kind != "annotation" else f"annotation:n{i}"
        vals = values_for(number, i, signals)
        if kind == "recording":
            vals[tidy.LEFT_OUT.name] = left_out
        area_rows = ()
        if areas and i == 2:
            area_rows = (tidy.AreaRow(1, "Bench, \"north\"", {f: 1.5 * (k + 1) if k % 3 else None for k, f in enumerate(tidy.AOI_FIELDS)}),
                         tidy.AreaRow(2, "=Shade", {f: -2.0 * k for k, f in enumerate(tidy.AOI_FIELDS)}))
        segs.append(tidy.Segment(segment_id, label, kind, 0.0 if i == 0 else 10.5 * i, 60.0 if i == 0 else 10.5 * i + 5.25, "2026-08-06T09:06:40+02:00" if i % 2 == 0 else "",
                                 60.0 if i == 0 else 5.25, "window_cut point_mark_5s" if i == 2 else "", vals, area_rows))
    return tidy.Walk(number, key if key is not None else f"{number:016x}", f"P0{number} - 2{number} Jul 2027", group, tuple(signals), tuple(segs), left_out)


def world(areas=False):
    labels = ["Whole recording", "The walk"] + TRICKY
    return [make_walk(1, [HR, EDA], labels, left_out=3, areas=areas), make_walk(2, [HR], labels[:5], group="A", areas=False), make_walk(3, [], labels[:2], key="")]


def parse(data: bytes, style: str):
    assert data.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(data[3:].decode("utf-8"), newline=""), delimiter=tidy.STYLE_INFO[style]["delimiter"]))


def as_float(cell: str, style: str) -> float:
    return float(cell.replace(",", ".") if style == "excel_de" else cell)


# =====================================================================================================================
class Headers(unittest.TestCase):
    def test_the_header_lists_are_those_written_out_in_the_contract(self):
        self.assertEqual(tidy.LONG_COLUMNS, cs.LONG_HEAD)
        self.assertEqual(tidy.WIDE_FIXED, cs.WIDE_FIXED)
        self.assertEqual(tidy.CODEBOOK_COLUMNS, cs.CODEBOOK_HEAD)
        self.assertEqual(sorted(tidy.NUMBER_COLUMNS), sorted(cs.NUMBER_COLUMNS))
        self.assertEqual(list(tidy.FIXED_NAMES), cs.FIXED_NAMES)
        self.assertEqual(list(tidy.SIGNAL_SUFFIXES), cs.SIGNAL_SUFFIXES)
        self.assertEqual(list(tidy.AOI_FIELDS), cs.AOI_FIELDS)
        self.assertEqual(list(tidy.FLAG_HELP), list(cs.FLAG_WORDS))
        self.assertEqual(list(tidy.BUNDLE_MEMBERS), cs.BUNDLE_NAMES)
        self.assertEqual(tidy.MAX_SEGMENTS, 200)

    def test_the_fixed_variables_are_the_columns_of_segments_csv(self):
        """The same 24 numbers, in the same order, as the Metrics tab's segments.csv (written out in tests/contract_metrics.py)."""
        import contract_metrics
        self.assertEqual(cs.FIXED_NAMES, contract_metrics.METRIC_HEAD)
        from gazewake import api_metrics
        self.assertEqual(list(tidy.FIXED_NAMES), [name for name, _ in api_metrics.METRIC_COLUMNS])
        for name, path in tidy.FIXED_PATHS.items():
            self.assertEqual(path, dict(api_metrics.METRIC_COLUMNS)[name], name)

    def test_the_area_fields_are_those_of_the_engine(self):
        from gazewake import aoi
        self.assertEqual(tuple(tidy.AOI_FIELDS), tuple(aoi.AREA_FIELDS))

    def test_the_wide_header_has_the_fixed_columns_then_every_variable_that_is_not_an_area_one(self):
        walks = world(areas=True)
        head = tidy.wide_columns(tidy.variables_for(walks))
        self.assertEqual(head[:12], cs.WIDE_FIXED)
        self.assertEqual(head[12:12 + 24], cs.FIXED_NAMES)
        self.assertEqual(head[36], "segments_left_out")
        self.assertEqual(head[37:49], [f"emp_hr_bpm_{s}" for s in cs.SIGNAL_SUFFIXES])
        self.assertEqual(len(head), 12 + 24 + 1 + 12 * 2)
        self.assertFalse([c for c in head if c.startswith("aoi_")])


# =====================================================================================================================
class Csv(unittest.TestCase):
    def test_round_trip_in_both_styles_every_cell_is_the_source_value(self):
        walks = world(areas=True)
        for style in tidy.STYLES:
            with self.subTest(style=style):
                data = tidy.long_csv(walks, style=style)
                rows = parse(data, style)
                self.assertEqual(rows[0], cs.LONG_HEAD)
                by_key = {(w.key, w.number): w for w in walks}
                seen = 0
                for row in rows[1:]:
                    rec = dict(zip(cs.LONG_HEAD, row))
                    w = by_key[(rec["walk_key"], int(rec["walk_no"]))]
                    seg = next(s for s in w.segments if s.segment_id == rec["segment_id"])
                    guard = lambda t: "'" + t if t[:1] in ("=", "+", "-", "@", "\t", "\r") else t           # noqa: E731
                    self.assertEqual(rec["walk_label"], guard(w.label))
                    self.assertEqual(rec["segment"], guard(seg.label))
                    self.assertEqual(rec["start_local"], guard(seg.start_local))
                    for col, src in (("start_video_s", seg.start_s), ("end_video_s", seg.end_s), ("duration_s", seg.duration_s)):
                        self.assertEqual(as_float(rec[col], style), src)
                    if rec["area_no"]:
                        area = next(a for a in seg.areas if a.number == int(rec["area_no"]))
                        self.assertEqual(rec["area"], guard(area.label))
                        src = area.values[rec["variable"][4:]]
                    else:
                        src = seg.values.get(rec["variable"])
                    if src is None:
                        self.assertEqual(rec["value"], "", rec)
                    else:
                        self.assertEqual(as_float(rec["value"], style), src, rec)              # EXACT: the shortest repr gives the very same float
                    seen += 1
                # rows: per walk and stretch, the fixed variables (24) and 12 per signal, plus segments_left_out on the recording row only; plus 14 per area
                expect = 0
                for w in walks:
                    for seg in w.segments:
                        expect += 24 + 12 * len(w.signals) + (1 if seg.kind == "recording" else 0) + 14 * len(seg.areas)
                self.assertEqual(seen, expect)

    def test_the_wide_file_holds_the_same_numbers_as_the_long_file(self):
        walks = world(areas=True)
        for style in tidy.STYLES:
            with self.subTest(style=style):
                long_rows = parse(tidy.long_csv(walks, style=style), style)
                wide_rows = parse(tidy.wide_csv(walks, style=style), style)
                head = wide_rows[0]
                wide = {(r[0], r[1], r[4]): dict(zip(head, r)) for r in wide_rows[1:]}
                self.assertEqual(len(wide), sum(len(w.segments) for w in walks))
                for row in long_rows[1:]:
                    rec = dict(zip(cs.LONG_HEAD, row))
                    if rec["area_no"]:
                        self.assertNotIn(rec["variable"], head)                       # area numbers are in the long file only
                        continue
                    self.assertEqual(wide[(rec["walk_key"], rec["walk_no"], rec["segment_id"])][rec["variable"]], rec["value"])
                # a variable a walk does not have is an empty cell; segments_left_out only on the recording row
                third = [r for r in wide_rows[1:] if r[1] == "3"]
                self.assertTrue(all(dict(zip(head, r))["emp_hr_bpm_mean"] == "" for r in third))
                for r in wide_rows[1:]:
                    rec = dict(zip(head, r))
                    if rec["kind"] != "recording":
                        self.assertEqual(rec["segments_left_out"], "")
                self.assertEqual(dict(zip(head, wide_rows[1]))["segments_left_out"], "3")

    def test_numbers_never_get_an_apostrophe_and_text_that_looks_like_a_formula_always_does(self):
        walks = world()
        for style in tidy.STYLES:
            data = tidy.long_csv(walks, style=style)
            contract.assert_ok(cs.check_long(data, style))
            text = parse(data, style)
            segment_col = cs.LONG_HEAD.index("segment")
            labels = {r[segment_col] for r in text[1:]}
            for raw in ("=1+1 crossing", "-5 minus", "+plus", "@at", "\tTab"):
                self.assertIn("'" + raw, labels)
                self.assertNotIn(raw, labels)
            # negative numbers (signals are written with negative values here) stay numbers
            values = [r[cs.LONG_HEAD.index("value")] for r in text[1:] if r[cs.LONG_HEAD.index("value")].startswith("-")]
            self.assertTrue(values)
            self.assertFalse([v for v in values if "'" in v])
        self.assertEqual(tidy.guard("=SUM(A1)"), "'=SUM(A1)")
        self.assertEqual(tidy.guard("\r"), "'\r")
        self.assertEqual(tidy.guard("safe"), "safe")
        self.assertEqual(tidy.number_text(-0.5), "-0.5")
        self.assertEqual(tidy.number_text(-0.5, "excel_de"), "-0,5")

    def test_missing_is_an_empty_cell_never_na(self):
        for style in tidy.STYLES:
            for bad in (None, NAN, math.inf, -math.inf):
                self.assertEqual(tidy.number_text(bad, style), "")
        data = tidy.long_csv(world(), style="csv").decode("utf-8")
        self.assertNotRegex(data, r"(?i)(^|,)(na|nan|null|none|-999|inf)(,|\r)")
        self.assertIn(",,", data)

    def test_number_text_is_the_shortest_exact_text(self):
        for x in (0.1 + 0.2, 1e-9, 1e22, 123456789.123456789, -0.0, 5e-324, 1.7976931348623157e308, 0.30000000000000004):
            for style in tidy.STYLES:
                text = tidy.number_text(x, style)
                self.assertEqual(float(text.replace(",", ".")), x if x != 0 else 0.0)
                self.assertNotIn("'", text)
        self.assertEqual(tidy.number_text(3.0), "3")
        self.assertEqual(tidy.number_text(7), "7")
        self.assertEqual(tidy.number_text(-0.0), "0")
        with self.assertRaises(TypeError):
            tidy.number_text(True)
        with self.assertRaises(TypeError):
            tidy.number_text("3")

    def test_the_two_styles_differ_in_the_delimiter_and_the_decimal_sign_only(self):
        walks = world()
        a = parse(tidy.wide_csv(walks, style="csv"), "csv")
        b = parse(tidy.wide_csv(walks, style="excel_de"), "excel_de")
        self.assertEqual(len(a), len(b))
        head = a[0]
        numeric = set(head[12:]) | {"walk_no", "start_video_s", "end_video_s", "duration_s"}
        for ra, rb in zip(a[1:], b[1:]):
            for col, x, y in zip(head, ra, rb):
                self.assertEqual(x.replace(".", ",") if col in numeric else x, y, col)
        raw = tidy.wide_csv(walks, style="excel_de")
        self.assertTrue(raw.startswith(b"\xef\xbb\xbfwalk_key;walk_no;"))
        self.assertEqual(raw.count(b"\r\n"), len(a))

    def test_a_label_with_the_delimiter_a_quote_and_a_line_break_survives_in_both_styles(self):
        for style in tidy.STYLES:
            rows = parse(tidy.long_csv(world(), style=style), style)
            labels = {r[cs.LONG_HEAD.index("segment")] for r in rows[1:]}
            self.assertIn('Café, "bench"; ö\nnext line', labels)

    def test_without_names_and_clock_times_empties_two_columns_and_numbers_the_marks(self):
        walks = world()
        for builder in (tidy.long_csv, tidy.wide_csv):
            plain = parse(builder(walks), "csv")
            masked = parse(builder(walks, without_names=True), "csv")
            head = plain[0]
            for rp, rm in zip(plain[1:], masked[1:]):
                for col, x, y in zip(head, rp, rm):
                    if col in ("walk_label", "start_local"):
                        self.assertEqual(y, "")
                    elif col == "segment_id":                                # the id of a mark carries the moment it was made: a rank instead (see MarksAreNumberedWithoutNames)
                        self.assertEqual(y, x if not x.startswith("annotation:") else "annotation:" + y.split(":")[1])
                        self.assertTrue(y in ("recording", "walk") or re.fullmatch(r"annotation:\d+", y), y)
                    else:
                        self.assertEqual(x, y, col)
        self.assertIn(b"P01 - 21 Jul 2027", tidy.long_csv(walks))
        self.assertNotIn(b"P01 - 21 Jul 2027", tidy.long_csv(walks, without_names=True))
        self.assertNotIn(b"2026-08-06", tidy.wide_csv(walks, without_names=True))

    def test_a_row_of_the_wrong_length_is_refused(self):
        with self.assertRaises(ValueError):
            tidy.to_csv(["a", "b"], [["x"]])
        with self.assertRaises(stats.StatsError):
            tidy.to_csv(["a"], [], "tsv")

    def test_the_validators_can_fail(self):
        walks = world()
        good = tidy.long_csv(walks)
        contract.assert_ok(cs.check_long(good))
        self.assertTrue(cs.check_long(good[3:]))                                        # no BOM
        self.assertTrue(cs.check_long(good.replace(b"\r\n", b"\n")))                    # LF line ends
        self.assertTrue(cs.check_long(good.replace(b"'=1+1 crossing", b"=1+1 crossing", 1)))     # an unguarded formula
        self.assertTrue(cs.check_long(good.replace(b",gaze_samples,", b",gaze_samples,", 1).replace(b"count,", b"count,'", 1)))
        self.assertTrue(cs.check_long(good.replace(b"walk_key", b"walk_id", 1)))        # another header
        wide = tidy.wide_csv(walks)
        self.assertTrue(cs.check_wide(wide.replace(b"emp_hr_bpm_mean", b"emp-hr-bpm-mean", 1)))
        book = tidy.codebook_csv(tidy.variables_for(walks))
        self.assertTrue(cs.check_codebook(book.replace(b"gaze_samples,measure", b"fixation_count,measure", 1)))      # a name twice
        self.assertTrue(cs.check_tables(good, wide, tidy.codebook_csv(tidy.variables_for(world()[1:2]))))               # the codebook lacks the variables of the third signal


# =====================================================================================================================
class Codebook(unittest.TestCase):
    def test_exactly_one_row_per_variable_and_per_column_in_both_styles(self):
        for areas in (False, True):
            walks = world(areas=areas)
            variables = tidy.variables_for(walks)
            for style in tidy.STYLES:
                contract.assert_ok(cs.check_tables(tidy.long_csv(walks, variables, style), tidy.wide_csv(walks, variables, style), tidy.codebook_csv(variables, style), style))
            names = [v.name for v in variables]
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(len(names), 24 + 1 + 12 * 2 + (14 if areas else 0))
            rows = parse(tidy.codebook_csv(variables), "csv")[1:]
            self.assertEqual(len(rows), len(cs.LONG_HEAD) + len(names))

    def test_the_stable_key_is_explained_and_the_walk_number_is_shown_as_unstable(self):
        rows = {r[0]: r for r in parse(tidy.codebook_csv(tidy.variables_for(world())), "csv")[1:]}
        key, number = rows["walk_key"], rows["walk_no"]
        self.assertIn("SHA-256", key[9])
        self.assertIn("annotation (notes) file", key[9])
        self.assertIn("join", key[9])
        self.assertIn("does not reveal", key[9])
        self.assertIn("NOT stable", number[2])
        self.assertIn("CHANGES", number[9])
        self.assertIn("use walk_key", number[9])

    def test_every_variable_says_how_it_is_pooled_and_when_it_is_empty(self):
        for r in parse(tidy.codebook_csv(tidy.variables_for(world(areas=True))), "csv")[1:]:
            if r[1] != "measure":
                continue
            self.assertTrue(r[8].startswith(("Yes", "No")), r[0])
            self.assertTrue(r[9] and r[10], r[0])
        by = {r[0]: r for r in parse(tidy.codebook_csv(tidy.variables_for(world())), "csv")[1:]}
        self.assertTrue(by["fixations_per_min"][8].startswith("Yes: total count divided by total minutes"))
        self.assertTrue(by["fixation_median_ms"][8].startswith("No"))
        self.assertTrue(by["pupil_left_mm"][8].startswith("No"))
        self.assertTrue(by["route_max_speed_ms"][8].startswith("No"))
        self.assertIn("R type 7", by["emp_hr_bpm_q1"][9])
        self.assertIn("QUARTILE.INC", by["emp_hr_bpm_q3"][9])
        self.assertEqual(by["emp_hr_bpm_mean"][7], "long, wide")
        self.assertEqual(by["emp_hr_bpm_n"][3], "count")
        self.assertEqual(by["emp_hr_bpm_coverage"][3], "fraction")
        self.assertEqual(by["emp_hr_bpm_mean"][3], "bpm")
        self.assertIn("about a minute", by["emp_hr_bpm_mean"][11])                      # the alignment sentence of the track

    def test_area_variables_are_in_the_long_file_only(self):
        by = {r[0]: r for r in parse(tidy.codebook_csv(tidy.variables_for(world(areas=True))), "csv")[1:]}
        for f in cs.AOI_FIELDS:
            self.assertEqual(by["aoi_" + f][7], "long")
            self.assertTrue(by["aoi_" + f][9], f)                                       # the engine's own sentence

    def test_the_pooling_kinds_are_the_ones_of_the_maths_module(self):
        kinds = {v.name: v.pool for v in tidy.fixed_variables()}
        self.assertEqual(kinds["fixations_per_min"], "rate")
        self.assertEqual(kinds["fixation_mean_ms"], "count_weighted_mean")
        self.assertEqual(kinds["route_distance_m"], "sum")
        self.assertEqual(kinds["route_mean_speed_ms"], "coverage_weighted_mean")
        for v in tidy.fixed_variables():
            self.assertIn(v.pool, stats.POOLABLE_KINDS + stats.NON_POOLABLE_KINDS, v.name)
        self.assertEqual([c["name"] for c in tidy.compare_variables() if not c["poolable"]],
                         ["fixation_median_ms", "pupil_left_mm", "pupil_right_mm", "gaze_mean_x_px", "gaze_mean_y_px", "gaze_sd_x_px", "gaze_sd_y_px", "route_max_speed_ms"])


# =====================================================================================================================
class Names(unittest.TestCase):
    def test_safe_base_is_lower_case_short_unique_and_deterministic(self):
        ids = ["emp_hr_bpm", "atmo_temp_c", "sig_p01_eda-uS.raw", "SIG_P01_EDA-US.RAW", "sig_p01_eda_us_raw", "1abc", "aoi_x", "a" * 80, "x.y", "x-y", "x_y", "ü", "", "gaze_pupil_left"]
        names = [tidy.safe_base(i) for i in ids]
        self.assertEqual(names, [tidy.safe_base(i) for i in ids])
        self.assertEqual(len(set(names)), len(ids))
        for n in names:
            self.assertRegex(n, r"^[a-z][a-z0-9_]*$")
            self.assertLessEqual(len(n), tidy.MAX_SIGNAL_BASE)
            self.assertLessEqual(len(tidy.final_name(n, "coverage")), 32)
            self.assertFalse(n.startswith("aoi_"))
        self.assertEqual(tidy.safe_base("emp_hr_bpm"), "emp_hr_bpm")              # an id that is already safe is kept
        self.assertEqual(tidy.safe_base("atmo_temp_c"), "atmo_temp_c")

    def test_a_thousand_random_ids_never_clash(self):
        rnd = random.Random(7)
        alphabet = "abcdefghijklmnopqrstuvwxyz0123456789_.-ABC"
        ids = {"".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, 70))) for _ in range(1000)}
        names = {tidy.safe_base(i) for i in ids}
        self.assertEqual(len(names), len(ids))

    def test_no_name_is_a_reserved_word_of_spss_or_r(self):
        for v in tidy.variables_for(world(areas=True)):
            self.assertNotIn(v.name, tidy.RESERVED)
        self.assertEqual(tidy.final_name("x", "mean"), "x_mean")

    def test_two_signals_that_would_get_the_same_name_are_refused(self):
        twin = tidy.Signal("other", HR.base, "Other", "x", "g", "s", "", "line")
        with self.assertRaises(ValueError):
            tidy.variables_for([make_walk(1, [HR, twin], ["Whole recording", "The walk"])])


# =====================================================================================================================
class Bundle(unittest.TestCase):
    def test_the_bundle_is_byte_for_byte_the_same_on_two_builds_whatever_the_clock_says(self):
        walks = world(areas=True)
        a = tidy.build_bundle(walks, "csv")
        with mock.patch.object(time, "time", return_value=4102444800.0), mock.patch.object(time, "localtime", side_effect=AssertionError("no clock time may be used")):
            b = tidy.build_bundle(world(areas=True), "csv")
        self.assertEqual(a, b)
        self.assertNotEqual(a, tidy.build_bundle(walks, "excel_de"))
        self.assertNotEqual(a, tidy.build_bundle(walks, "csv", without_names=True))

    def test_the_zip_is_sound_has_the_six_members_in_order_and_fixed_attributes(self):
        data = tidy.build_bundle(world(areas=True), "csv")
        contract.assert_ok(cs.check_bundle(data))
        zf = zipfile.ZipFile(io.BytesIO(data))
        self.assertIsNone(zf.testzip())
        self.assertEqual(zf.namelist(), ["README.txt", "tidy_long.csv", "walks_wide.csv", "codebook.csv", "read_in_R.R", "read_in_SPSS.sps"])
        for info in zf.infolist():
            self.assertEqual(info.date_time, (2000, 1, 1, 0, 0, 0))
            self.assertEqual(info.create_system, 3)
            self.assertEqual(info.external_attr, 0o644 << 16)
            self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
        # the files inside are the files the bundle promises, in the style asked for
        walks = world(areas=True)
        self.assertEqual(zf.read("tidy_long.csv"), tidy.long_csv(walks, style="csv"))
        self.assertEqual(zf.read("walks_wide.csv"), tidy.wide_csv(walks, style="csv"))
        self.assertEqual(zf.read("codebook.csv"), tidy.codebook_csv(tidy.variables_for(walks), "csv"))
        z2 = zipfile.ZipFile(io.BytesIO(tidy.build_bundle(walks, "excel_de")))
        self.assertTrue(z2.read("walks_wide.csv").startswith(b"\xef\xbb\xbfwalk_key;"))
        contract.assert_ok(cs.check_tables(zf.read("tidy_long.csv"), zf.read("walks_wide.csv"), zf.read("codebook.csv")))

    def test_a_member_name_must_be_a_plain_file_name(self):
        for bad in ("../x.csv", "a/b.csv", "a\\b.csv", "/x", "C:x", "", ".hidden..csv", "x" * 100, "a b.csv", "ü.csv"):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                tidy.build_zip([(bad, b"x")])
        self.assertTrue(tidy.build_zip([("ok-1.csv", b"x")]))

    def test_the_bundle_holds_no_identifier_no_uuid_and_no_path(self):
        data = tidy.build_bundle(world(areas=True), "csv")
        zf = zipfile.ZipFile(io.BytesIO(data))
        for name in zf.namelist():
            contract.assert_ok(cs.check_no_identifiers(zf.read(name).decode("utf-8"), where=name))


# =====================================================================================================================
class Readme(unittest.TestCase):
    def setUp(self):
        self.text = tidy.readme_text("csv", n_walks=3, without_names=False, left_out_total=3)

    def test_it_lists_every_file_the_limit_and_the_untested_scripts(self):
        for name in tidy.BUNDLE_MEMBERS:
            self.assertIn(name, self.text)
        self.assertIn("NOT TESTED", self.text)
        self.assertIn("At most 200 stretches per walk", self.text)
        self.assertIn("segments_left_out", self.text)
        self.assertIn("together 3 in this export", self.text)
        self.assertIn("EMPTY cell", self.text)
        self.assertIn("walk_key", self.text)
        self.assertIn("NOT stable", self.text)
        self.assertIn("Neither style has been tried in Excel", self.text)
        self.assertIn("not been cross-checked against R", self.text)

    def test_it_has_the_must_not_claim_list(self):
        self.assertIn("WHAT THESE NUMBERS DO NOT SHOW", self.text)
        for needle in ("where the eyes pointed", "sweating to cool down", "to about a minute", "not yet been checked on real recordings", "GPS noise", "not independent",
                       "first look, not an answer"):
            self.assertIn(needle, self.text)
        self.assertEqual(sum(1 for line in self.text.splitlines() if line.startswith("  - ")), len(tidy.NOT_CLAIM))

    def test_it_flags_free_text_labels_as_a_leak_risk_in_both_cases(self):
        masked = tidy.readme_text("csv", n_walks=1, without_names=True)
        for text in (self.text, masked):
            self.assertIn("leak risk", text)
            self.assertIn("column segment", text)
            self.assertIn("(column area)", text)
        self.assertIn("made WITHOUT names and clock times", masked)
        self.assertNotIn("made WITHOUT", self.text)

    def test_it_uses_none_of_the_words_the_feature_must_not_use(self):
        for style in tidy.STYLES:
            for flag in (False, True):
                text = tidy.readme_text(style, n_walks=2, without_names=flag, walks_left_out=2)
                contract.assert_ok(contract.check_banned_words([text], where="README"))
                self.assertIsNone(cs.STATS_BANNED.search(text), cs.STATS_BANNED.search(text))
                self.assertNotRegex(text, r"\b(20[0-9]{2}-[0-9]{2}-[0-9]{2}|[0-9]{2}:[0-9]{2}:[0-9]{2})\b")      # no date or clock time of the build

    def test_the_wording_of_every_sentence_that_is_always_shown_is_free_of_the_banned_words(self):
        contract.assert_ok(contract.check_banned_words(list(tidy.NOT_CLAIM) + [tidy.UNTESTED_SENTENCE] + list(tidy.FLAG_HELP.values()), where="static text"))
        self.assertIsNone(cs.STATS_BANNED.search(" ".join(tidy.NOT_CLAIM)))


# =====================================================================================================================
class Scripts(unittest.TestCase):
    def test_the_r_script_reads_the_three_files_and_says_it_is_untested(self):
        for style, reader in (("csv", "read.csv("), ("excel_de", "read.csv2(")):
            text = tidy.r_script(style)
            self.assertIn("NOT TESTED", text.splitlines()[1])
            self.assertEqual(text.count(reader), 3)
            self.assertEqual(text.count("fileEncoding = \"UTF-8-BOM\""), 3)
            for name in (tidy.FILE_LONG, tidy.FILE_WIDE, tidy.FILE_CODEBOOK):
                self.assertIn(f'"{name}"', text)
            self.assertEqual(text.count('"') % 2, 0)
            self.assertEqual(text.count("("), text.count(")"))
            self.assertNotRegex(text, r"[A-Za-z]:[\\/]|/Users/|/home/|\\\\")

    def test_the_spss_syntax_declares_every_column_of_the_wide_file_once(self):
        walks = world()
        variables = tidy.variables_for(walks)
        head = tidy.wide_columns(variables)
        for style in tidy.STYLES:
            text = tidy.spss_syntax(style, variables)
            self.assertIn("NOT TESTED", text.splitlines()[1])
            block = text.split("/VARIABLES=")[1].split("  .")[0]
            declared = [line.split()[0] for line in block.strip().splitlines()]
            self.assertEqual(declared, head)
            self.assertEqual(len(set(declared)), len(declared))
            labels = text.split("VARIABLE LABELS")[1].split("  .")[0]
            self.assertEqual([line.split()[0] for line in labels.strip().splitlines()], head)
            self.assertEqual(text.count("'") % 2, 0)
            self.assertNotRegex(text, r"[A-Za-z]:[\\/]|/Users/|/home/|\\\\")
            self.assertIn("SET DECIMAL=COMMA." if style == "excel_de" else "/DELIMITERS=\",\"", text)
            self.assertIn(f"/FILE='{tidy.FILE_WIDE}'", text)
            self.assertIn("/FIRSTCASE=2", text)

    def test_a_label_with_an_apostrophe_is_doubled_in_the_syntax(self):
        sig = tidy.Signal("x", "x", "Walker's pace\nfast", "m/s", "g", "s", "", "line")
        text = tidy.spss_syntax("csv", tidy.variables_for([make_walk(1, [sig], ["Whole recording", "The walk"])]))
        self.assertIn("'Walker''s pace fast: mean'", text)


# =====================================================================================================================
class SignalNumbers(unittest.TestCase):
    """The descriptive row of a signal against metrics.compute for the same stretch, and against numbers worked out by hand."""

    def row(self, tr, t0, t1):
        sess = make_session(duration_ms=300000.0, tracks=[tr])
        m = metrics.compute(sess, t0, t1)
        sig = next(s for s in m["signals"] if s["id"] == tr.id)
        return tidy.signal_row(tr, m["window"], sig), sig

    def test_a_step_track_with_partial_steps_and_a_missing_value(self):
        # steps of one minute: 10 | missing | 30 | 40 at 0, 60, 120, 180 s. Stretch 45 s to 150 s: step 0 overlaps 15 s (value 10), step 1 is missing, step 2 overlaps 30 s
        # (value 30). Weighted mean = (10 x 15 + 30 x 30) / 45 = 23.333...; the plain values are 10 and 30: sd = 14.1421356, median 20, q1 15, q3 25.
        tr = track("hr", [0.0, 60000.0, 120000.0, 180000.0], [10.0, NAN, 30.0, 40.0], kind="step", dt=60000.0)
        row, sig = self.row(tr, 45000.0, 150000.0)
        self.assertEqual((row["n"], row["missing"]), (2, 1))
        self.assertEqual(row["n"], sig["n"])
        self.assertEqual(row["mean"], sig["mean"])                                      # the ONE mean per signal and stretch: the Metrics tab's
        self.assertAlmostEqual(row["mean"], 70.0 / 3.0, places=12)                       # (150 + 900) / 45
        self.assertNotAlmostEqual(row["mean"], 20.0, places=3)                           # not the plain mean of the two values
        self.assertAlmostEqual(row["sd"], math.sqrt(200.0), places=12)
        self.assertEqual((row["median"], row["q1"], row["q3"]), (20.0, 15.0, 25.0))
        self.assertEqual((row["min"], row["max"], row["first"], row["last"]), (10.0, 30.0, 10.0, 30.0))
        self.assertAlmostEqual(row["coverage"], 45000.0 / 105000.0, places=12)           # steps 0 and 2 cover 45 s of 105 s
        self.assertTrue(row["mean_weighted_by_time"])

    def test_a_line_track_with_a_missing_sample(self):
        # one sample per second, 0 .. 9 s, value = second, sample 5 missing. Stretch 2 s to 8 s holds the samples at 2..7 s: values 2 3 4 6 7 (n = 5, one missing).
        # mean 4.4; deviations -2.4 -1.4 -0.4 1.6 2.6, squares 5.76 1.96 0.16 2.56 6.76 = 17.2, / 4 = 4.3, sd = 2.0736441; median 4; q1 = 3, q3 = 6 (position 1 and 3 of 0..4).
        t = [1000.0 * i for i in range(10)]
        v = [float(i) if i != 5 else NAN for i in range(10)]
        tr = track("co2", t, v, kind="line", dt=None, source="imported: x", unit="ppm")
        row, sig = self.row(tr, 2000.0, 8000.0)
        self.assertEqual((row["n"], row["missing"], sig["n"]), (5, 1, 5))
        self.assertEqual(row["mean"], sig["mean"])
        self.assertAlmostEqual(row["mean"], 4.4, places=12)
        self.assertAlmostEqual(row["sd"], math.sqrt(4.3), places=12)
        self.assertEqual((row["median"], row["q1"], row["q3"], row["min"], row["max"], row["first"], row["last"]), (4.0, 3.0, 6.0, 2.0, 7.0, 2.0, 7.0))
        self.assertAlmostEqual(row["coverage"], 5 * 1000.0 / 6000.0, places=12)
        self.assertFalse(row["mean_weighted_by_time"])

    def test_n_and_mean_equal_the_metrics_tab_for_many_random_stretches(self):
        rnd = random.Random(11)
        step = track("s", [60000.0 * i for i in range(12)], [NAN if i % 5 == 3 else rnd.uniform(50, 150) for i in range(12)], kind="step", dt=60000.0)
        line = track("l", [250.0 * i for i in range(2000)], [NAN if i % 7 == 3 else rnd.uniform(0, 9) for i in range(2000)], kind="line", dt=None, source="imported: x")
        for tr in (step, line):
            sess = make_session(duration_ms=500000.0, tracks=[tr])
            for _ in range(60):
                a = rnd.uniform(-50000, 480000)
                b = a + rnd.uniform(500, 300000)
                m = metrics.compute(sess, a, b)
                sig = next(s for s in m["signals"] if s["id"] == tr.id)
                row = tidy.signal_row(tr, m["window"], sig)
                self.assertEqual((row["n"], row["mean"], row["coverage"], row["min"], row["max"]), (sig["n"], sig["mean"], sig["coverage_fraction"], sig["min"], sig["max"]), (a, b))
                values, expected = tidy.signal_values(tr, m["window"]["t0_ms"], m["window"]["t1_ms"])
                self.assertEqual(len(values), sig["n"], (a, b))
                if sig["n"] > 1:
                    self.assertIsNotNone(row["sd"], (a, b))
                    self.assertAlmostEqual(row["sd"], __import__("statistics").stdev(values), places=9)

    def test_no_value_in_the_stretch_gives_empty_statistics_not_zeros(self):
        tr = track("hr", [0.0, 60000.0], [NAN, NAN], kind="step", dt=60000.0)
        row, _ = self.row(tr, 0.0, 120000.0)
        self.assertEqual((row["n"], row["missing"]), (0, 2))
        self.assertTrue(all(row[k] is None for k in ("mean", "sd", "median", "q1", "q3", "min", "max", "first", "last")))
        self.assertEqual(tidy.signal_row(tr, {"t0_ms": 0.0, "t1_ms": 1.0}, None)["n"], 0)

    def test_a_count_that_differs_from_the_metrics_tab_leaves_the_spread_empty(self):
        tr = track("hr", [0.0, 60000.0, 120000.0], [1.0, 2.0, 3.0], kind="step", dt=60000.0)
        sess = make_session(duration_ms=300000.0, tracks=[tr])
        m = metrics.compute(sess, 0.0, 180000.0)
        sig = dict(next(s for s in m["signals"] if s["id"] == "hr"), n=2)                # the Metrics tab "says" 2
        row = tidy.signal_row(tr, m["window"], sig)
        self.assertEqual(row["n"], 2)
        self.assertIsNone(row["sd"])
        self.assertIsNone(row["median"])

    def test_signal_cells_name_the_twelve_variables(self):
        row = {"n": 2, "missing": 1, "coverage": 0.5, "mean": 3.0, "sd": 1.0, "median": 3.0, "q1": 2.0, "q3": 4.0, "min": 1.0, "max": 5.0, "first": 1.0, "last": 5.0}
        cells = tidy.signal_cells(row, HR)
        self.assertEqual(sorted(cells), sorted(f"emp_hr_bpm_{s}" for s in cs.SIGNAL_SUFFIXES))
        self.assertEqual(cells["emp_hr_bpm_q1"], 2.0)
        self.assertEqual(cells["emp_hr_bpm_missing"], 1)

    def test_metric_cells_read_the_paths_of_the_metrics_answer(self):
        m = metrics.compute(make_session(duration_ms=60000.0), 0.0, 60000.0)
        cells = tidy.metric_cells(m)
        self.assertEqual(list(cells), cs.FIXED_NAMES)
        self.assertEqual(cells["gaze_samples"], 0)
        self.assertIsNone(cells["fixations_per_min"])                                    # an export without that table: no rate, never a zero rate


# =====================================================================================================================
class PoolParts(unittest.TestCase):
    """The numbers stats.pool needs, from a metrics-shaped answer written by hand (not made by the code under test)."""

    @staticmethod
    def m(seconds, fixations=None, per_minute="auto", **eye):
        count = 0 if fixations is None else fixations
        pm = (count / (seconds / 60.0) if fixations is not None else None) if per_minute == "auto" else per_minute
        e = {"gaze_samples": 0, "worn_fraction": None, "valid_fraction": None, "fixations": {"count": count, "per_minute": pm, "mean_duration_ms": None, "median_duration_ms": None},
             "saccades": {"count": 0, "mean_amplitude_deg": None, "mean_peak_velocity_px_s": None}, "blinks": {"count": 0, "per_minute": None, "mean_duration_ms": None},
             "pupil_mm": {"left": None, "right": None}, "gaze_px": {"mean_x": None, "mean_y": None, "sd_x": None, "sd_y": None}}
        e.update(eye)
        notes = [] if fixations is not None else ["This recording has no table of fixations, so none are counted."]          # the sentence of metrics._events
        return {"window": {"t0_ms": 0.0, "t1_ms": seconds * 1000.0, "duration_s": float(seconds)}, "eye": e,
                "route": {"fixes": 0, "coverage_fraction": None, "distance_m": None, "mean_speed_ms": None, "max_speed_ms": None}, "signals": [], "notes": notes}

    def pooled(self, name, answers):
        kind = tidy.pool_kind(name)
        return stats.pool(kind, [tidy.pool_part(name, kind, m) for m in answers])

    def test_a_rate_is_total_count_over_total_minutes_not_the_mean_of_the_rates(self):
        # 30 fixations in 1 minute (30 per minute) and 40 in 2 minutes (20 per minute): 70 / 3 = 23.333..., and the mean of the two rates would be 25.
        res = self.pooled("fixations_per_min", [self.m(60, 30), self.m(120, 40)])
        self.assertAlmostEqual(res["value"], 70.0 / 3.0, places=12)
        self.assertGreater(abs(res["value"] - 25.0), 1.6)
        self.assertEqual((res["total"], res["weight"]), (70.0, 3.0))

    def test_a_stretch_without_a_fixation_table_is_missing_not_zero_events(self):
        # the first stretch has no table (count 0, no rate): it must leave BOTH the count and the minutes out. Right: 40 / 2 = 20. A zero would give 40 / 3.
        res = self.pooled("fixations_per_min", [self.m(60, None), self.m(120, 40)])
        self.assertAlmostEqual(res["value"], 20.0, places=12)
        self.assertEqual((res["n_used"], res["n_skipped"]), (1, 1))
        # a stretch shorter than 5 seconds has no rate in the Metrics tab either, but its count is real and is pooled
        short = self.pooled("fixations_per_min", [self.m(3, 1, per_minute=None), self.m(57, 29)])
        self.assertAlmostEqual(short["value"], 30.0, places=12)                           # 30 fixations in 60 s

    def test_a_rate_over_less_than_five_seconds_is_empty(self):
        self.assertIsNone(self.pooled("fixations_per_min", [self.m(3, 1, per_minute=None)])["value"])

    def test_a_mean_duration_is_weighted_by_its_number_of_events(self):
        # 10 fixations of 100 ms mean and 30 of 200 ms: (1000 + 6000) / 40 = 175, not 150
        a, b = self.m(60, 10), self.m(60, 30)
        a["eye"]["fixations"]["mean_duration_ms"], b["eye"]["fixations"]["mean_duration_ms"] = 100.0, 200.0
        self.assertAlmostEqual(self.pooled("fixation_mean_ms", [a, b])["value"], 175.0, places=12)

    def test_a_share_of_samples_is_weighted_by_the_number_of_samples(self):
        # 50 of 100 samples worn, then 300 of 300: 350 / 400 = 0.875
        a, b = self.m(60, 1, gaze_samples=100, worn_fraction=0.5), self.m(60, 1, gaze_samples=300, worn_fraction=1.0)
        self.assertAlmostEqual(self.pooled("worn_fraction", [a, b])["value"], 0.875, places=12)

    def test_a_mean_speed_is_the_total_distance_over_the_time_covered(self):
        # 1 minute with 100 % coverage at 1.0 m/s (60 m) and 2 minutes with 50 % coverage at 2.0 m/s (60 s covered, 120 m): 180 m / 120 s = 1.5 m/s
        a, b = self.m(60, 1), self.m(120, 1)
        a["route"].update(coverage_fraction=1.0, mean_speed_ms=1.0, distance_m=60.0)
        b["route"].update(coverage_fraction=0.5, mean_speed_ms=2.0, distance_m=120.0)
        self.assertAlmostEqual(self.pooled("route_mean_speed_ms", [a, b])["value"], 1.5, places=12)
        self.assertAlmostEqual(self.pooled("route_distance_m", [a, b])["value"], 180.0, places=12)
        # the share of the stretch with a GPS step is weighted by minutes: (1 x 1 + 0.5 x 2) / 3 = 0.6667
        self.assertAlmostEqual(self.pooled("route_coverage_fraction", [a, b])["value"], 2.0 / 3.0, places=12)

    def test_counts_are_added_up(self):
        self.assertEqual(self.pooled("fixation_count", [self.m(60, 30), self.m(120, 40)])["value"], 70.0)

    def test_a_kind_that_cannot_be_pooled_is_refused_by_the_maths_module(self):
        for name in ("fixation_median_ms", "pupil_left_mm", "route_max_speed_ms", "gaze_sd_x_px", "gaze_mean_x_px"):
            kind = tidy.pool_kind(name)
            self.assertFalse(stats.poolable(kind), name)
            with self.assertRaises(stats.NotPoolable):
                stats.pool(kind, [tidy.pool_part(name, kind, self.m(60, 1))])
        self.assertIsNone(tidy.pool_kind("not_a_variable"))


# =====================================================================================================================
def every_text_of_the_bundle(walks, style="csv", without_names=False):
    """Every text that the bundle shows a person, as a list of strings: every cell of the codebook, and the whole README, R script and SPSS syntax (as lines)."""
    zf = zipfile.ZipFile(io.BytesIO(tidy.build_bundle(walks, style, without_names=without_names, walks_left_out=2)))
    out = []
    for row in parse(zf.read(tidy.FILE_CODEBOOK), style):
        out += [cell for cell in row if cell]
    for name in (tidy.FILE_README, tidy.FILE_R, tidy.FILE_SPSS):
        out += [line for line in zf.read(name).decode("utf-8").splitlines() if line.strip()]
    return out


def wording_problems(texts):
    problems = contract.check_banned_words(texts, where="bundle text")
    for t in texts:
        m = cs.STATS_BANNED.search(t)
        if m:
            problems.append(f"'{m.group(0)}' in {t[:70]!r}")
    return problems


class EveryTextIsLinted(unittest.TestCase):
    """The words the feature must not use (significant, proves, a verbal size of an effect, a test of normality, feelings and stress) are checked in EVERY text of the bundle:
    the codebook (also the parts of it that are not in the fixed lists: the sentences of the identifier columns, of the signal statistics, of the areas and of the pooling),
    the R script, the SPSS syntax and the README, in both styles and with and without names."""

    def test_no_text_of_the_bundle_uses_a_banned_word(self):
        total = 0
        for style in tidy.STYLES:
            for flag in (False, True):
                texts = every_text_of_the_bundle(world(areas=True), style, flag)
                total += len(texts)
                self.assertEqual(wording_problems(texts), [], (style, flag))
        self.assertGreater(total, 800)

    def test_the_lint_bites_on_text_that_the_fixed_lists_do_not_cover(self):
        plants = [
            ("an identifier column", lambda: mock.patch.dict(tidy.ID_HELP, {"value": ("Value", "A significant value is marked by a high number.", "long", "")})),
            ("a statistic of a signal", lambda: mock.patch.object(tidy, "SIGNAL_STATS", (("mean", "mean", "coverage_weighted_mean", "mean", "A large spread proves a rough walk."),) + tidy.SIGNAL_STATS[1:])),
            ("the R script", lambda: mock.patch.object(tidy, "r_script", lambda style: "# A significant result proves the effect.\n")),
            ("the SPSS syntax", lambda: mock.patch.object(tidy, "spss_syntax", lambda style, variables: "* The person felt stressed.\n")),
            ("a pooling sentence", lambda: mock.patch.dict(tidy.POOLING_TEXT, {"sum": "Yes: added up, and a high sum shows stress."})),
            ("the area caveat", lambda: mock.patch.object(tidy, "NOT_CLAIM", tidy.NOT_CLAIM + ("A large number of areas proves interest.",))),
        ]
        for what, patch in plants:
            with patch():
                self.assertNotEqual(wording_problems(every_text_of_the_bundle(world(areas=True))), [], what)
        self.assertEqual(wording_problems(every_text_of_the_bundle(world(areas=True))), [])             # and the patches are gone again


# =====================================================================================================================
class AbsentTablesAreEmptyCells(unittest.TestCase):
    """metrics.compute reports a count of 0 both for 'there is no table of these events' and for 'there is one and nothing happened here', and says which in its notes. The
    files write an EMPTY cell for the first (the codebook says so), a real 0 for the second; a pooled rate never counts the first as 'no events'."""

    NO_BLINKS = "This recording has no table of blinks, so none are counted."
    NO_ROUTE = "This recording has no phone GPS route, so there is no distance or speed."

    def answer(self, notes=()):
        m = PoolParts.m(60, 5)
        m["eye"]["blinks"]["count"] = 0
        m["eye"]["saccades"]["count"] = 4
        m["notes"] = list(notes)
        return m

    def test_a_count_of_a_table_that_is_not_there_is_empty_and_a_real_zero_stays_zero(self):
        absent = tidy.metric_cells(self.answer([self.NO_BLINKS, self.NO_ROUTE]))
        self.assertIsNone(absent["blink_count"])
        self.assertIsNone(absent["route_fixes"])
        self.assertEqual((absent["fixation_count"], absent["saccade_count"]), (5, 4))           # the other tables are there
        present = tidy.metric_cells(self.answer())
        self.assertEqual((present["blink_count"], present["route_fixes"]), (0, 0))                # a real zero is a zero
        other = tidy.metric_cells(self.answer(["This recording has no table of fixations, so none are counted."]))
        self.assertIsNone(other["fixation_count"])
        self.assertEqual(other["blink_count"], 0)
        self.assertEqual(tidy.metric_cells({"eye": {"blinks": {"count": 0}}})["blink_count"], 0)    # an answer without notes: nothing is said to be absent

    def test_the_codebook_says_the_same(self):
        by = {v.name: v for v in tidy.fixed_variables()}
        for name in ("fixation_count", "saccade_count", "blink_count"):
            self.assertIn("no table of these events", by[name].missing)
            self.assertNotIn("5 seconds", by[name].missing)                                       # a count has no 5-second rule
        self.assertIn("no phone GPS route", by["route_fixes"].missing)
        self.assertIn("5 seconds", by["blinks_per_min"].missing)                                   # a rate has

    def test_a_pooled_count_and_a_pooled_rate_leave_an_absent_table_out(self):
        gone, there = self.answer([self.NO_BLINKS]), self.answer()
        # 'sum' of blink counts: the stretch without a table is missing, it is not a zero
        self.assertEqual(stats.pool("sum", [tidy.pool_part("blink_count", "sum", gone)])["value"], None)
        self.assertEqual(stats.pool("sum", [tidy.pool_part("blink_count", "sum", gone), tidy.pool_part("blink_count", "sum", there)])["value"], 0.0)
        # a rate at ANY length of the stretch (also under 5 seconds, where metrics gives no rate even when the table exists)
        for seconds in (3, 60):
            m = PoolParts.m(seconds, 1, per_minute=None)
            m["eye"]["blinks"]["count"] = 0
            m["notes"] = [self.NO_BLINKS]
            self.assertIsNone(tidy.pool_part("blinks_per_min", "rate", m)["count"], seconds)
            m["notes"] = []
            self.assertEqual(tidy.pool_part("blinks_per_min", "rate", m)["count"], 0, seconds)

    def test_the_marker_is_the_sentence_that_metrics_writes(self):
        """Live metrics output (a session built here): a 3-second and a 60-second stretch, with and without the table of blinks."""
        for seconds in (3.0, 60.0):
            for has_table in (False, True):
                blk = intervals("blinks") if not has_table else intervals("blinks", [1000.0], [200.0])
                sess = make_session(duration_ms=120000.0, blk=blk)
                m = metrics.compute(sess, 0.0, seconds * 1000.0)
                self.assertEqual(tidy.table_absent(m, "blinks"), not has_table, (seconds, has_table))
                self.assertTrue(tidy.table_absent(m, "fixations"))                                # these sessions have no table of fixations either
                cells = tidy.metric_cells(m)
                self.assertEqual(cells["blink_count"] is None, not has_table, (seconds, has_table))
                self.assertEqual(cells["blink_count"], None if not has_table else 1)
                self.assertEqual(cells["route_fixes"], None)                                      # these sessions have no route
                self.assertTrue(tidy.route_absent(m))
                self.assertEqual(tidy.pool_part("blinks_per_min", "rate", m)["count"], cells["blink_count"])


# =====================================================================================================================
class MarksAreNumberedWithoutNames(unittest.TestCase):
    TIME_ID = "annotation:amhx4k2n7cq1w2e3"            # what the page makes from the moment of typing: "a" + Date.now() in base 36 + a random part

    def walk(self):
        w = make_walk(1, [HR], ["Whole recording", "The walk", "one", "two", "three"])
        segs = list(w.segments)
        for i, new_id in zip((2, 3, 4), (self.TIME_ID, "annotation:amhx4k9zzzzz", "annotation:amhx5a0abcdef")):
            segs[i] = segs[i]._replace(segment_id=new_id)
        return w._replace(segments=tuple(segs))

    def test_the_ids_of_marks_are_ranks_and_the_others_are_kept(self):
        w = self.walk()
        self.assertEqual(tidy.visible_segment_ids(w, False), ["recording", "walk", self.TIME_ID, "annotation:amhx4k9zzzzz", "annotation:amhx5a0abcdef"])
        self.assertEqual(tidy.visible_segment_ids(w, True), ["recording", "walk", "annotation:1", "annotation:2", "annotation:3"])

    def test_no_file_made_without_names_holds_the_moment_a_mark_was_typed(self):
        w = self.walk()
        for style in tidy.STYLES:
            for name, data in (("long", tidy.long_csv([w], None, style, without_names=True)), ("wide", tidy.wide_csv([w], None, style, without_names=True))):
                text = data.decode("utf-8")
                self.assertNotIn("amhx", text, (style, name))
                self.assertIn("annotation:3", text)
            plain = tidy.long_csv([w], None, style).decode("utf-8")
            self.assertIn(self.TIME_ID, plain)                                                    # with names the ids are those the page shows
        # the same tidy files, row for row, apart from the id: nothing else changes
        a, b = parse(tidy.long_csv([w]), "csv"), parse(tidy.long_csv([w], without_names=True), "csv")
        skip = {cs.LONG_HEAD.index(c) for c in ("segment_id", "walk_label", "start_local")}
        self.assertEqual(len(a), len(b))
        for ra, rb in zip(a, b):
            self.assertEqual([x for i, x in enumerate(ra) if i not in skip], [x for i, x in enumerate(rb) if i not in skip])

    def test_the_readme_and_the_codebook_say_so(self):
        masked = tidy.readme_text("csv", n_walks=1, without_names=True)
        self.assertIn("numbered (annotation:1, annotation:2 ...)", masked)
        row = next(r for r in tidy.codebook_rows(tidy.variables_for([self.walk()])) if r[0] == "segment_id")
        self.assertIn("numbered instead (annotation:1", row[cs.CODEBOOK_HEAD.index("definition")])


# =====================================================================================================================
class KeysAndExcelLimits(unittest.TestCase):
    def test_two_copies_of_one_export_share_a_key_and_the_files_say_how_to_tell_the_rows_apart(self):
        a, b = make_walk(1, [HR], ["Whole recording", "The walk"], key="58685cf503f288af"), make_walk(2, [HR], ["Whole recording", "The walk"], key="58685cf503f288af")
        rows = [dict(zip(cs.LONG_HEAD, r)) for r in tidy.long_rows([a, b])]
        pairs = [(r["walk_key"], r["segment_id"], r["variable"]) for r in rows]
        self.assertGreater(len(pairs) - len(set(pairs)), 0)                                         # the key alone does not identify a row ...
        full = [(r["walk_key"], r["walk_no"], r["segment_id"], r["variable"]) for r in rows]
        self.assertEqual(len(full), len(set(full)))                                                 # ... with walk_no it does
        row = next(r for r in tidy.codebook_rows(tidy.variables_for([a])) if r[0] == "walk_key")
        self.assertIn("SAME key", row[cs.CODEBOOK_HEAD.index("definition")])
        self.assertIn("walk_key together with walk_no", row[cs.CODEBOOK_HEAD.index("definition")])
        self.assertIn("SAME key", tidy.readme_text("csv", n_walks=2, without_names=False))

    def test_the_row_count_is_exact_and_the_readme_says_when_excel_cannot_open_a_file(self):
        for walks in (world(), world(areas=True), [make_walk(1, [HR, EDA], ["Whole recording", "The walk"], areas=False)]):
            self.assertEqual(tidy.long_row_count(walks), len(list(tidy.long_rows(walks))))
        plain = tidy.readme_text("csv", n_walks=1, without_names=False)
        self.assertIn("1,048,576 rows and 16,384 columns", plain)
        self.assertNotIn("THIS tidy_long.csv HAS", plain)
        loud = tidy.readme_text("csv", n_walks=1, without_names=False, long_rows=1_200_000, wide_columns=30_000)
        self.assertIn("THIS tidy_long.csv HAS 1,200,000 ROWS", loud)
        self.assertIn("THIS walks_wide.csv HAS 30,000 COLUMNS", loud)
        walks = world(areas=True)
        with mock.patch.object(tidy, "EXCEL_MAX_ROWS", 50), mock.patch.object(tidy, "EXCEL_MAX_COLUMNS", 20):
            text = zipfile.ZipFile(io.BytesIO(tidy.build_bundle(walks))).read(tidy.FILE_README).decode("utf-8")
        self.assertIn(f"THIS tidy_long.csv HAS {tidy.long_row_count(walks):,} ROWS", text)
        self.assertIn(f"THIS walks_wide.csv HAS {len(tidy.wide_columns(tidy.variables_for(walks))):,} COLUMNS", text)
        self.assertNotIn("THIS tidy_long.csv HAS", zipfile.ZipFile(io.BytesIO(tidy.build_bundle(walks))).read(tidy.FILE_README).decode("utf-8"))

    def test_the_readme_names_the_imported_file_names_as_a_leak_in_both_cases(self):
        self.assertIn("name of an imported signals file is part of", tidy.readme_text("csv", n_walks=1, without_names=False))
        masked = tidy.readme_text("csv", n_walks=1, without_names=True)
        self.assertIn("'Imported file 1'", masked)
        self.assertIn("column titles of an imported signals file", masked)


# =====================================================================================================================
class Spec(unittest.TestCase):
    def test_the_walk_cap_and_the_variable_for_it(self):
        self.assertEqual(tidy.MAX_SEGMENTS, 200)
        self.assertIn("200", tidy.LEFT_OUT.definition)
        self.assertIn("198", tidy.LEFT_OUT.definition)
        # only on the row of the whole recording
        rows = list(tidy.long_rows([make_walk(1, [HR], ["Whole recording", "The walk", "x"], left_out=7)]))
        flagged = [r for r in rows if r[cs.LONG_HEAD.index("variable")] == "segments_left_out"]
        self.assertEqual(len(flagged), 1)
        self.assertEqual((flagged[0][cs.LONG_HEAD.index("segment_id")], flagged[0][cs.LONG_HEAD.index("value")]), ("recording", 7))

    def test_a_walk_that_could_not_be_opened_is_one_row_that_says_so(self):
        seg = tidy.Segment("recording", "Whole recording", "recording", None, None, "", None, "not_computed", {}, ())
        rows = parse(tidy.long_csv([tidy.Walk(4, "", "Gone", "", (), (seg,), 0)]), "csv")
        self.assertEqual(len(rows) - 1, 24 + 1)
        self.assertTrue(all(r[-1] == "not_computed" and r[cs.LONG_HEAD.index("value")] == "" for r in rows[1:]))

    def test_the_json_of_a_row_is_json_safe_numbers_only(self):
        json.dumps([list(r) for r in tidy.long_rows(world(areas=True))], allow_nan=False)


if __name__ == "__main__":
    unittest.main()
