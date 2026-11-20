"""Tests of the imported surfaces (gazewake/aoi_surface.py and its routes in gazewake/api_aoi.py): AOI stage 4, DORMANT. Synthetic data only; every file is written by the
test at run time, with the header strings that the module ASSUMES (written out below on their own, from the documentation of Neon Player and Pupil Cloud). NOT ONE REAL
FILE HAS BEEN SEEN: nothing here can say that a real export reads the same way.   Run:  python -I -B -X utf8 tests/test_aoi_surface.py

How the numbers are checked (so that a test can fail):
* the tiny recording below carries its arithmetic in comments, worked out on paper (the row for every sample, what the join does with it, the stretches, the hits, the
  fixations); the code under test is never asked what the answer should be;
* a SECOND, independent implementation of the rules (`oracle`, written from the module text, by brute force over every pair of row and sample) is compared with the module on
  120 seeded random recordings with jitter of up to 1.5 ms, duplicates, unreadable rows, rows without a sample and every state of a row;
* the routes are compared with a closed-form count from the truth of a synthetic export (which samples are worn, in a blink, inside the picture, and which row each one got);
* the central rules are checked to FAIL on a mutated copy of the module (a wider tolerance, an edge dropped, the flag ignored, presence taken from the flag ...);
* DORMANCY: without the folder nothing is read, written, printed or added: the answers of the existing routes are byte for byte those of a run where the hook is cut out, a
  second run leaves every folder as it was, nothing is printed, and the new route refuses with a sentence that names nothing.
"""
import contextlib
import io
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_aoi  # noqa: E402
import contract_aoi_surface as cs  # noqa: E402
import synthetic  # noqa: E402
from test_aoi import START_NS, gaze_table, make_session  # noqa: E402
from test_aoi_routes import Live, still  # noqa: E402
from test_clap_sync_routes import watching  # noqa: E402  (an audit hook that sees every write, by any thread, anywhere: the folder snapshot sees only the test folder)
from gazewake import aoi, aoi_surface, api_aoi, library, routes  # noqa: E402

# ---- the assumed header strings, WRITTEN OUT here (not read from the module)
G_TIME, G_X, G_Y, G_FLAG = "timestamp [ns]", "gaze position on surface x [normalized]", "gaze position on surface y [normalized]", "gaze detected on surface"
F_TIME, F_X, F_Y, F_FLAG = "start timestamp [ns]", "fixation x [normalized]", "fixation y [normalized]", "fixation detected on surface"
GAZE_HEAD = [G_TIME, G_X, G_Y, G_FLAG]
FIX_HEAD = [F_TIME, F_X, F_Y, F_FLAG]
NO_HEADER = ('The file "{name}" was left out: its first line has neither a column "gaze detected on surface" nor a column "fixation detected on surface", '
             "so GazeWake cannot tell what kind of table it is.")
MISSING = 'The file "{name}" was left out: it looks like a {kind} table for a surface, but its first line has no column called "{col}".'
MIXED = ('The file "{name}" was left out: its first line has columns of a gaze table and of a fixation table for a surface. '
         "GazeWake reads one kind of table per file.")
NOT_FOUND, OFF_SURFACE, OUTSIDE, ON_SURFACE = 0, 1, 2, 3
SECRET_SECTION, SECRET_RECORDING = "SECTION-SECRET-0001", "RECORDING-SECRET-0002"          # planted in the columns the module must never read (synthetic-ok)


# ---------------------------------------------------------------------------------------------------------------------------------
# small tools
# ---------------------------------------------------------------------------------------------------------------------------------
def write_csv(path: Path, header, rows, delimiter=",", bom=False, newline="\r\n"):
    lines = [delimiter.join(header)] + [delimiter.join(str(c) for c in r) for r in rows]
    path.write_bytes((("\ufeff" if bom else "") + newline.join(lines) + newline).encode("utf-8"))


def ns(t_ms, jitter=0):
    """Absolute nanoseconds of a moment t_ms after the start of the tiny recording."""
    return START_NS + round(t_ms * 1e6) + jitter


class Folder:
    """A temporary 'recording folder' with a zip file name (no zip needed) and a 'surfaces' folder next to it (created on demand)."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw surface ")
        self.home = Path(self.tmp.name) / "eyetracker"
        self.home.mkdir()
        self.zip = str(self.home / "export.zip")
        self.dir = self.home / "surfaces"

    def make(self):
        self.dir.mkdir(exist_ok=True)
        return self.dir

    def scan(self):
        return aoi_surface.scan(self.zip)

    def close(self):
        self.tmp.cleanup()


def snapshot(folder: Path):
    """(relative path, size, modification time in ns) of every file and folder below `folder`. A FOLDER has no size and no time here: its modification time moves whenever
    something inside it is made or removed (also by the test itself, between two snapshots), which made a test fail about one run in three; what is inside it is listed."""
    out = []
    for root, dirs, files in os.walk(folder):
        for name in sorted(dirs + files):
            p = Path(root) / name
            st = p.stat()
            out.append((p.relative_to(folder).as_posix(), 0 if p.is_dir() else st.st_size, 0 if p.is_dir() else st.st_mtime_ns))
    return sorted(out)


def f32(v):
    import struct
    return struct.unpack("<f", struct.pack("<f", v))[0]


# ---------------------------------------------------------------------------------------------------------------------------------
# the tiny recording, worked out on paper
# ---------------------------------------------------------------------------------------------------------------------------------
# Gaze: 12 samples, 10 ms apart, t = 0, 10, ... 110; the picture is 640 x 480, the recording lasts 1000 ms. Every sample is at (50, 50) except
#   sample 3 (t = 30)  is in a blink, sample 5 (t = 50) was taken with the glasses off -> the counted ("valid") samples are t = 0 10 20 40 60 70 80 90 100 110  (10 of them)
#   gaps: 11 of 10 ms -> median 10 -> the dwell cap and the largest gap that keeps a stretch together are max(20, 4 * 10) = 40 ms; every counted sample stands for 10 ms.
# Fixations (start, end, x, y, duration): F0 (0, 40, 40 ms)  F1 (50, 70, 20 ms)  F2 (75, 85, 10 ms)  F3 (200, 260, 60 ms).
#
# The surface table (rows come in REVERSED order in the file, with two extra columns that hold planted secrets). Row, what it says, what the join makes of it:
#   r0   t = 0,   +0 ns         0.5 0.5 True    sample 0: ON (a hit)
#   r0b  t = 0,   +500 000 ns   0.1 0.1 false   the same sample, but farther away: a DUPLICATE, thrown away (if it were kept, sample 0 would be OFF)
#   r1   t = 10,  +1 000 000    0.2 0.9 true    exactly 1 ms away: matched (the tolerance is inclusive), ON
#   r2   t = 20,  -1 000 001    0.5 0.5 true    one nanosecond too far from sample 2: UNMATCHED (sample 2 has no row)
#   r3   t = 30,  +0            0.5 0.5 true    the sample is in a blink: matched, NOT COUNTED
#   r4   t = 40,  +0            1.0 0.0 true    both edges of the surface count: ON
#   r5   t = 50,  +0            0.5 0.5 true    glasses off: matched, NOT COUNTED
#   r6   t = 60,  +0            1.0000001 0.5 true   a position beyond 1: in view, OUTSIDE (not a hit)
#   r7   t = 70,  +0            NaN (empty) FALSE    no position: the surface is NOT FOUND (ends a stretch)
#   r8   t = 80,  +0            0.3 0.3 false   in view, OFF the surface
#   r9   t = 90,  -1 000 000    0.3 0.3 1       exactly 1 ms EARLIER than its sample: matched as well, ON
#   r10  t = 100, +0            0.3 0.3 0       OFF
#   (t = 110 has no usable row)  four rows are unreadable: x = abc; flag = maybe; a row of two cells; a flag that is empty although there are positions;
#   and one row at t = 5000 ms, which has no sample: unmatched.
#   -> rows 17 = 4 unreadable + 2 unmatched (r2, t = 5000) + 1 duplicate (r0b) + 2 not counted (r3, r5) + 8 used; of the 8 used: not found 1 (r7), off 2 (r8, r10),
#      outside 1 (r6), on 4 (r0, r1, r4, r9).
# Stretches (a present row joins the stretch before it when it is at most 40 ms later; a not-found row ends it): rows r0 r1 r3 r4 r5 r6 (t = 0 .. 60; r2 is missing but
#   r1 -> r3 is 20 ms) make one stretch [0, 60]; r7 ends it; r8 r9 r10 (t = 80 .. 100) make a second [80, 100]. So 2 stretches, in view for 60 + 20 = 80 ms.
# Whole recording [0, 1000):
#   counted samples that fall in a stretch: t = 0 10 20 40 60 (the stretch [0, 60]; 30 and 50 do not count) and 80 90 100 -> 8;   gaze.valid = 10, gaze.samples = 12
#   hits: the counted samples whose row is ON: t = 0, 10, 40, 90 -> 4;  share_of_view = 4 / 8 = 0.5;  gaze_share = 4 / 10 = 0.4;  dwell = 4 * 10 = 40 ms
#   coverage = used rows / counted samples = 8 / 10 = 0.8 (below 0.9: a note)
# The fixation table (columns in another order, capitals): F0 true (0.4, 0.4) at +0; F1 false at +999 999 ns; F2 TRUE (0.6, 0.6); F3 has no row; and a row at 777 ms (no fixation
#   there: unmatched). -> rows 4 = 1 unmatched + 3 used; of the 3: off 1 (F1), on 2 (F0, F2).
#   fixations starting in the stretch: 4;  while the surface is in view (the middle of the fixation is in a stretch): F0 (middle 20), F1 (60, the end of the stretch counts),
#   F2 (80, the start of the second stretch counts) -> 3; F3 (middle 230) is not;  inside: F0 and F2 -> 2, together 40 + 10 = 50 ms, average 25;
#   TTFF zero = 0 (the start of the stretch; the surface is in view from 0), the first inside fixation starts at 0 -> TTFF 0;  visits: F0 inside, F1 not, F2 inside -> 2; revisits 1.
# Stretch [45, 95): counted samples t = 60 70 80 90 (50 is not counted) -> gaze.valid 4, gaze.samples 5 (50 60 70 80 90); in view [45, 60] and [80, 95] = 15 + 15 = 30 ms;
#   counted samples in view: 60, 80, 90 -> 3; hits: 90 only (60 is OUTSIDE) -> 1; share 1/3, gaze share 1/4, dwell 10;  fixations starting in it: F1, F2 -> 2, both in view -> 2,
#   inside: F2 -> 1 (10 ms, average 10); TTFF zero = later of 45 and the first moment in view (45) = 45, TTFF = 75 - 45 = 30; visits 1, revisits 0.
GAZE_ROWS = [  # (sample time ms, jitter ns, x, y, flag)
    (0, 0, "0.5", "0.5", "True"), (0, 500_000, "0.1", "0.1", "false"), (10, 1_000_000, "0.2", "0.9", "true"), (20, -1_000_001, "0.5", "0.5", "true"),
    (30, 0, "0.5", "0.5", "true"), (40, 0, "1.0", "0.0", "true"), (50, 0, "0.5", "0.5", "true"), (60, 0, "1.0000001", "0.5", "true"), (70, 0, "NaN", "", "FALSE"),
    (80, 0, "0.3", "0.3", "false"), (90, -1_000_000, "0.3", "0.3", "1"), (100, 0, "0.3", "0.3", "0"),
    (110, 0, "abc", "0.5", "true"), (105, 0, "0.5", "0.5", "maybe"), (110, 0, "0.5", "0.5", ""), (5000, 0, "0.5", "0.5", "true"),
]
FIX_ROWS = [(0, 0, "0.4", "0.4", "true"), (50, 999_999, "0.4", "0.4", "false"), (75, 0, "0.6", "0.6", "TRUE"), (777, 0, "0.5", "0.5", "true")]
GAZE_COUNTS = {"rows": 17, "unreadable_rows": 4, "unmatched_rows": 2, "duplicate_rows": 1, "rows_not_counted": 2, "used_rows": 8, "surface_not_found": 1, "off_surface": 2,
               "outside_range": 1, "on_surface": 4}
FIX_COUNTS = {"rows": 4, "unreadable_rows": 0, "unmatched_rows": 1, "duplicate_rows": 0, "rows_not_counted": 0, "used_rows": 3, "surface_not_found": 0, "off_surface": 1,
              "outside_range": 0, "on_surface": 2}


def tiny_session():
    times = [10.0 * i for i in range(12)]
    rows = [(t, 50.0, 50.0, 1, 0) for t in times]
    rows[3] = (30.0, 50.0, 50.0, 1, 1)
    rows[5] = (50.0, 50.0, 50.0, 0, 0)
    fixes = [(0.0, 40.0, 100.0, 100.0, 40.0), (50.0, 70.0, 100.0, 100.0, 20.0), (75.0, 85.0, 100.0, 100.0, 10.0), (200.0, 260.0, 100.0, 100.0, 60.0)]
    return make_session(gaze_table(rows), fixes, duration_ms=1000.0)


def write_tiny_tables(folder: Folder, gaze="gaze.csv", fixations="fixations.csv", reverse=True):
    d = folder.make()
    if gaze:
        rows = [[SECRET_SECTION, ns(t, j), SECRET_RECORDING, x, y, "0", flag, "x"] for t, j, x, y, flag in GAZE_ROWS]
        rows.insert(5, ["a", "b"])                                              # the row of two cells
        write_csv(d / gaze, ["section id", G_TIME, "recording id", G_X, G_Y, "worn", G_FLAG, "extra"], list(reversed(rows)) if reverse else rows)
    if fixations:
        rows = [["1", f, ns(t, j), x, y] for k, (t, j, x, y, f) in enumerate(FIX_ROWS)]
        write_csv(d / fixations, ["fixation id", F_FLAG.upper(), F_TIME, "Fixation X [normalized]", F_Y], rows)


def tiny_join(mod=aoi_surface, gaze=True, fixations=True, reverse=True):
    """-> (session, Joined) for the tiny recording with the tables above, run through `mod` (the real module, or a mutated copy)."""
    folder = Folder()
    write_tiny_tables(folder, "gaze.csv" if gaze else None, "fixations.csv" if fixations else None, reverse)
    scan = mod.scan(folder.zip)
    surface = scan.surfaces[0]
    session = tiny_session()
    index = aoi.build_index(session)
    tables = {k: mod.read_table(f) for k, f in (("gaze", surface.gaze), ("fixations", surface.fixations)) if f is not None}
    joined = mod.join(index, session.neon.start_ns, surface, tables.get("gaze"), tables.get("fixations"))
    folder.close()
    return session, joined, scan


HIT_CASES = ((0.0, 0.0, 1), (1.0, 1.0, 1), (1.0, 0.0, 1), (0.0, 1.0, 1), (1.0000001, 1.0, 0), (1.0, 1.0000001, 0), (-0.0000001, 0.5, 0), (0.5, -0.0000001, 0), (1.0000001, 0.5, 0),
             (0.5, 1.0000001, 0), (0.5, 0.5, 1))


def hit_problems(mod) -> list[str]:
    """The surface rule is closed (0 <= x <= 1 and 0 <= y <= 1) whatever the engine does with an edge, checked for each end and each direction on its own."""
    out = []
    for x, y, hit in HIT_CASES:
        folder = Folder()
        write_csv(folder.make() / "g.csv", GAZE_HEAD, [[ns(40), x, y, "true"]])
        sc = mod.scan(folder.zip)
        session = tiny_session()
        j = mod.join(aoi.build_index(session), session.neon.start_ns, sc.surfaces[0], mod.read_table(sc.surfaces[0].gaze), None)
        got = mod.numbers(session, j, 0.0, 1000.0)["surface"]["hit_samples"]
        if got != hit:
            out.append(f"({x}, {y}): {got} hits instead of {hit}")
        folder.close()
    return out


def tiny_problems(mod) -> list[str]:
    """Every difference between what `mod` makes of the tiny recording and the numbers worked out on paper above ([] = none). The mutated copies must make this list longer."""
    try:
        return _tiny_problems(mod)
    except Exception as e:                                         # noqa: BLE001 - a mutated copy may fail anywhere: that is a difference too
        return [f"the module failed: {type(e).__name__}: {e}"]


def _tiny_problems(mod) -> list[str]:
    out = hit_problems(mod)

    def want(what, got, expected):
        if got != expected and not (isinstance(got, float) and isinstance(expected, float) and math.isclose(got, expected, rel_tol=1e-9, abs_tol=1e-9)):
            out.append(f"{what}: {got!r} instead of {expected!r}")
    session, joined, scan = tiny_join(mod)
    want("tables", joined.tables, ("gaze", "fixations"))
    want("gaze counts", joined.report["gaze"], GAZE_COUNTS)
    want("fixation counts", joined.report["fixations"], FIX_COUNTS)
    want("stretches", joined.stretches, 2)
    want("coverage", joined.coverage, 0.8)
    want("gap", joined.gap_ms, 40.0)
    s = mod.numbers(session, joined, 0.0, 1000.0)["surface"]
    for k, v in {"stretches_in_view": 2, "present_s": 0.08, "valid_samples_present": 8, "hit_samples": 4, "share_of_view_in_area": 0.5, "gaze_share_fraction": 0.4, "dwell_ms": 40.0,
                 "fixations_while_present": 3, "total_fixations": 2, "total_fixation_duration_ms": 50.0, "average_fixation_duration_ms": 25.0, "time_to_first_fixation_ms": 0.0,
                 "ttff_zero_ms": 0.0, "visits": 2, "revisits": 1}.items():
        want(f"[0, 1000) {k}", s[k], v)
    s2 = mod.numbers(session, joined, 45.0, 95.0)
    for k, v in {"present_s": 0.03, "valid_samples_present": 3, "hit_samples": 1, "share_of_view_in_area": 1 / 3, "gaze_share_fraction": 0.25, "dwell_ms": 10.0, "fixations_while_present": 2,
                 "total_fixations": 1, "total_fixation_duration_ms": 10.0, "average_fixation_duration_ms": 10.0, "time_to_first_fixation_ms": 30.0, "ttff_zero_ms": 45.0, "visits": 1,
                 "revisits": 0}.items():
        want(f"[45, 95) {k}", s2["surface"][k], v)
    want("[45, 95) gaze", s2["gaze"], {"samples": 5, "valid": 4})
    # the edges of the join and the stretches, on their own: rows at t = 0 and one other moment, nothing else
    for later, stretches in ((40, 1), (50, 2)):                      # 40 ms apart = the largest gap that keeps one stretch (inclusive); 50 ms: two
        folder = Folder()
        write_csv(folder.make() / "g.csv", GAZE_HEAD, [[ns(0), "0.5", "0.5", "true"], [ns(later), "0.5", "0.5", "true"]])
        sc = mod.scan(folder.zip)
        session = tiny_session()
        j = mod.join(aoi.build_index(session), session.neon.start_ns, sc.surfaces[0], mod.read_table(sc.surfaces[0].gaze), None)
        want(f"stretches for rows 0 and {later}", j.stretches, stretches)
        folder.close()
    # a table that lacks two columns: the sentence names the FIRST of them in the documented order (time before the flag)
    folder = Folder()
    write_csv(folder.make() / "g.csv", [G_X, G_Y], [["0.5", "0.5"]])
    want("only x and y", mod.scan(folder.zip).notes, [MISSING.format(name="g", kind="gaze", col=G_TIME)])
    write_csv(folder.dir / "g.csv", [G_TIME, G_X], [["1", "0.5"]])
    want("time and x only", mod.scan(folder.zip).notes, [MISSING.format(name="g", kind="gaze", col=G_Y)])
    folder.close()
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# 1. the files: which are understood, which are left out, and what the sentences say
# ---------------------------------------------------------------------------------------------------------------------------------
class Files(unittest.TestCase):
    def setUp(self):
        self.f = Folder()
        self.addCleanup(self.f.close)

    def put(self, name, header, rows=(), **kw):
        write_csv(self.f.make() / name, header, rows, **kw)

    def test_the_assumed_header_strings_are_the_documented_ones(self):
        self.assertEqual(aoi_surface.ASSUMED_HEADERS, {"gaze": {"time": G_TIME, "x": G_X, "y": G_Y, "flag": G_FLAG}, "fixations": {"time": F_TIME, "x": F_X, "y": F_Y, "flag": F_FLAG}})
        self.assertEqual((cs.GAZE_HEADER, cs.FIXATION_HEADER), (GAZE_HEAD, FIX_HEAD))
        text = Path(aoi_surface.__file__).read_text(encoding="utf-8")
        for s in (G_TIME, G_X, G_Y, G_FLAG, F_TIME, F_X, F_Y, F_FLAG):
            self.assertGreaterEqual(text.count(f'"{s}"'), 2, f"{s}: once in the constant and once in the text above it")        # (the constant and the docstring)

    def test_files_are_known_by_their_first_line_not_by_their_name(self):
        self.put("anything at all.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]])
        self.put("zzz fixations are here.csv", FIX_HEAD, [[1, 0.5, 0.5, "true"]])
        sc = self.f.scan()
        self.assertTrue(sc.visible)
        self.assertEqual([(i.kind, i.problem) for i in sc.files], [("gaze", None), ("fixations", None)])
        self.assertEqual(sc.notes, [])

    def test_capitals_spaces_a_byte_order_mark_other_separators_and_other_columns_do_not_matter(self):
        wide = ["Section ID", G_TIME.upper(), "  Gaze   Position On Surface X [Normalized] ", G_Y.title(), "worn", "GAZE DETECTED ON SURFACE", "Recording ID"]
        self.put("a.csv", wide, [[1, 5, 0.5, 0.5, 1, "true", "r"]], bom=True)
        self.put("b.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]], delimiter=";")
        self.put("c.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]], delimiter="\t", newline="\n")
        sc = self.f.scan()
        self.assertEqual([(i.kind, i.problem) for i in sc.files], [("gaze", None)] * 3)
        self.assertEqual({i.delimiter for i in sc.files}, {",", ";", "\t"})
        t = aoi_surface.read_table(sc.files[0])
        self.assertEqual((list(t.t_ns), list(t.state), t.rows), ([5], [ON_SURFACE], 1))                              # the time column is the right one: 5, not the section id 1

    def test_a_missing_column_is_named_in_a_plain_sentence_and_the_file_is_left_out(self):
        for kind, word, head in (("gaze", "gaze", GAZE_HEAD), ("fixations", "fixation", FIX_HEAD)):
            for col in head:
                with self.subTest(kind=kind, missing=col):
                    f = Folder()
                    write_csv(f.make() / "t.csv", [c for c in head if c != col] + ["recording id"], [])
                    sc = f.scan()
                    self.assertTrue(sc.visible)
                    self.assertEqual(sc.notes, [MISSING.format(name="t", kind=word, col=col)])
                    self.assertEqual((sc.surfaces, [i.kind for i in sc.files]), ([], [None]))
                    f.close()

    def test_two_missing_columns_name_the_first_in_the_documented_order(self):
        for head, word, cut, first in ((GAZE_HEAD, "gaze", [1, 3], G_X), (GAZE_HEAD, "gaze", [0, 3], G_TIME), (GAZE_HEAD, "gaze", [2, 3], G_Y), (FIX_HEAD, "fixation", [0, 2], F_TIME),
                                       (FIX_HEAD, "fixation", [1, 2], F_X)):
            f = Folder()
            write_csv(f.make() / "t.csv", [c for i, c in enumerate(head) if i not in cut], [])
            self.assertEqual(f.scan().notes, [MISSING.format(name="t", kind=word, col=first)], f"{cut}")
            f.close()

    def test_a_file_with_no_matching_header_is_left_out_and_says_what_the_first_line_should_hold(self):
        self.put("gaze.csv", ["section id", "recording id", "timestamp [ns]", "gaze x [px]", "gaze y [px]", "worn"], [[1, 2, 3, 4, 5, 1]])      # the recording's own gaze table
        self.put("notes.csv", ["name", "value"], [["a", 1]])
        self.put("shop.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]])
        sc = self.f.scan()
        self.assertEqual(sc.notes, [NO_HEADER.format(name="gaze"), NO_HEADER.format(name="notes")])
        self.assertEqual([s.label for s in sc.surfaces], ["shop"])                                                        # the good file is still used
        self.assertTrue(sc.visible)

    def test_columns_of_both_kinds_are_refused(self):
        self.put("m.csv", GAZE_HEAD + [F_FLAG], [])
        self.assertEqual(self.f.scan().notes, [MIXED.format(name="m")])

    def test_a_file_that_is_not_a_utf8_text_table_is_left_out_with_a_plain_reason(self):
        d = self.f.make()
        (d / "a.csv").write_bytes(b"\xff\xfe" + "timestamp".encode("utf-16-le"))
        (d / "b.csv").write_bytes(b"\x00\x01\x02 binary")
        (d / "c.csv").write_bytes(b"")
        (d / "d.csv").write_bytes(b"\r\n \r\n")
        sc = self.f.scan()
        self.assertEqual(sc.notes, ['The file "a" was left out: it is saved as UTF-16 ("Unicode text"). Save it again as CSV UTF-8 and try again.',
                                    'The file "b" was left out: it is not a text file (it contains binary data).', 'The file "c" was left out: it is empty.',
                                    'The file "d" was left out: it is empty.'])

    def test_the_folder_is_invisible_without_a_csv_file_and_nothing_is_ever_created(self):
        before = snapshot(Path(self.f.tmp.name))
        sc = self.f.scan()                                                           # no folder
        self.assertEqual((sc.visible, sc.surfaces, sc.notes), (False, [], []))
        self.assertFalse(self.f.dir.exists())
        self.f.make()                                                                # an empty folder
        self.assertFalse(self.f.scan().visible)
        (self.f.dir / "readme.txt").write_text("hello")
        (self.f.dir / "folder.csv").mkdir()                                          # a folder that is called like a table is no table
        self.assertFalse(self.f.scan().visible)
        self.assertEqual(sorted(p.name for p in self.f.dir.iterdir()), ["folder.csv", "readme.txt"])
        for bad in (None, "", 5, b"x"):
            self.assertFalse(aoi_surface.scan(bad).visible)
        after = snapshot(Path(self.f.tmp.name))
        self.assertEqual([p for p in after if "surfaces" not in p[0]], [p for p in before if "surfaces" not in p[0]])         # (the folder we made ourselves, and nothing else)

    def test_the_tables_of_the_folder_are_read_only_up_to_a_total_size(self):
        self.put("a.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]] * 20)
        self.put("b.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]] * 20)
        self.put("c.csv", ["x"], [])
        size = (self.f.dir / "a.csv").stat().st_size
        with mock.patch.object(aoi_surface, "MAX_TOTAL_BYTES", size + 10):
            sc = self.f.scan()
        self.assertEqual([i.kind for i in sc.files], ["gaze", None, None])
        self.assertEqual(sc.notes[0], f'The file "b" was left out: the tables in the folder together are larger than {(size + 10) // (1024 * 1024)} MB, which GazeWake does not read in one go.')
        self.assertEqual([s.label for s in sc.surfaces], ["a"])

    def test_the_files_are_only_read_never_changed(self):
        write_tiny_tables(self.f)
        before = snapshot(self.f.dir)
        sc = self.f.scan()
        for info in sc.files:
            aoi_surface.read_table(info)
        self.assertEqual(before, snapshot(self.f.dir))

    def test_more_than_twenty_tables_use_the_first_twenty_by_name_and_say_so(self):
        for i in range(25):
            self.put(f"t{i:02d}.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]])
        sc = self.f.scan()
        self.assertEqual(sc.notes[0], 'The folder "surfaces" holds 25 tables; only the first 20 (by name) are used.')
        self.assertEqual(len(sc.files), 20)
        self.assertEqual(len(sc.surfaces), 10)                                       # and at most ten surfaces
        self.assertIn("Only the first 10 surfaces are used; the others were left out.", sc.notes)

    def test_the_name_of_a_file_that_looks_like_an_identifier_never_reaches_a_sentence_or_a_label(self):
        rnd = random.Random(5)
        hexid = "".join(rnd.choice("0123456789abcdef") for _ in range(32))
        uuid_like = f"{hexid[:8]}-{hexid[8:12]}-{hexid[12:16]}-{hexid[16:20]}-{hexid[20:]}"
        self.put(f"gaze_positions_on_surface_{hexid}.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]])
        self.put(f"{uuid_like}.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]])
        self.put(f"{hexid[:12]}.csv", ["a", "b"], [])                                  # and one that is left out: its sentence must not repeat the name either
        self.put("shop window.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]])
        sc = self.f.scan()
        shown = json.dumps([[s.id, s.label, s.tables] for s in sc.surfaces]) + json.dumps(sc.notes) + json.dumps([i.name for i in sc.files])
        self.assertNotIn(hexid[:8], shown)
        self.assertEqual([s.label for s in sc.surfaces], ["Surface 1", "Surface 2", "shop window"])                         # numbered in the order of the file names
        place = sorted(p.name.lower() for p in self.f.dir.iterdir()).index(f"{hexid[:12]}.csv") + 1                          # the file without a header is called by its place in the folder
        self.assertEqual(sc.notes, [NO_HEADER.format(name=f"file {place}")])
        self.assertEqual([s.id for s in sc.surfaces], ["surf1", "surf2", "surf3"])
        self.assertEqual(cs.check_imported_summary({"surfaces": [{"id": s.id, "label": s.label, "source": "imported", "tables": list(s.tables)} for s in sc.surfaces], "notes": sc.notes}), [])

    def test_a_gaze_table_and_a_fixation_table_of_one_surface_are_put_together_by_their_names(self):
        self.put("gaze_positions_on_surface_Shop.csv", GAZE_HEAD, [])
        self.put("fixations_on_surface_Shop.csv", FIX_HEAD, [])
        self.put("gaze.csv", GAZE_HEAD, [])                                          # the Cloud names: gaze.csv + fixations.csv are one surface (no name left)
        self.put("fixations.csv", FIX_HEAD, [])
        self.put("gazelle.csv", GAZE_HEAD, [])                                       # does not begin with the word "gaze"
        self.put("poster fixations.csv", FIX_HEAD, [])                               # another name: a surface of its own
        sc = self.f.scan()
        self.assertEqual([(s.label, s.tables) for s in sc.surfaces], [("Surface 1", ("gaze", "fixations")), ("Shop", ("gaze", "fixations")), ("gazelle", ("gaze",)),
                                                                      ("poster fixations", ("fixations",))])
        self.f.close()
        self.f = Folder()
        self.addCleanup(self.f.close)
        self.put("gaze_positions_on_surface_Shop.csv", GAZE_HEAD, [])
        self.put("gaze_Shop.csv", GAZE_HEAD, [])                                     # the same name after the usual beginning, and a gaze table again: a surface of its own, named apart
        self.assertEqual([(s.label, s.tables) for s in self.f.scan().surfaces], [("Shop", ("gaze",)), ("Shop (2)", ("gaze",))])

    def test_a_link_that_leaves_the_folder_or_goes_to_a_network_is_not_followed(self):
        if os.name != "nt":
            self.skipTest("a junction is made with mklink /J")
        other = Path(self.f.tmp.name) / "elsewhere"
        other.mkdir()
        write_csv(other / "x.csv", GAZE_HEAD, [[1, 0.5, 0.5, "true"]])
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.f.dir), str(other)], capture_output=True)
        if made.returncode != 0:
            self.skipTest("no junction could be made here")
        sc = self.f.scan()
        self.assertEqual((sc.visible, sc.surfaces, sc.notes), (True, [], ['The folder "surfaces" is a link that leads somewhere else, so it was not used.']))
        with mock.patch.object(aoi_surface.localpath, "link_points_to_network", return_value=True):
            sc = self.f.scan()
        self.assertEqual((sc.visible, sc.surfaces, sc.notes), (True, [], ['The folder "surfaces" is a link to a folder on a network, so it was not used.']))
        with mock.patch.object(aoi_surface.localpath, "is_network_path", return_value=True):
            self.assertFalse(self.f.scan().visible)                                  # a recording on a network is not looked at at all
        subprocess.run(["cmd", "/c", "rmdir", str(self.f.dir)], capture_output=True)                                 # removes the junction, not what it points to
        self.assertTrue((other / "x.csv").exists())


# ---------------------------------------------------------------------------------------------------------------------------------
# 2. the cells of a table
# ---------------------------------------------------------------------------------------------------------------------------------
class Cells(unittest.TestCase):
    def setUp(self):
        self.f = Folder()
        self.addCleanup(self.f.close)

    def read(self, rows, name="g.csv", head=GAZE_HEAD):
        write_csv(self.f.make() / name, head, rows)
        return aoi_surface.read_table(self.f.scan().files[0])

    def test_the_flag_accepts_true_false_one_and_zero_in_any_capitals(self):
        yes = ["true", "True", "TRUE", "tRuE", "1", " true "]
        no = ["false", "False", "FALSE", "0", " 0 "]
        t = self.read([[i, 0.5, 0.5, f] for i, f in enumerate(yes + no)])
        self.assertEqual(list(t.state), [ON_SURFACE] * len(yes) + [OFF_SURFACE] * len(no))
        self.assertEqual((t.rows, t.unreadable), (len(yes + no), 0))

    def test_any_other_flag_makes_the_row_unreadable_and_an_empty_flag_only_goes_with_empty_positions(self):
        t = self.read([[1, 0.5, 0.5, "yes"], [2, 0.5, 0.5, "2"], [3, 0.5, 0.5, "maybe"], [4, 0.5, 0.5, ""], [5, "", "", "maybe"], [6, "", "", ""], [7, "", "", "false"]])
        self.assertEqual((list(t.t_ns), list(t.state), t.rows, t.unreadable), ([6, 7], [NOT_FOUND, NOT_FOUND], 7, 5))

    def test_empty_positions_and_nan_mean_the_surface_was_not_found(self):
        t = self.read([[1, "", "", "false"], [2, "", 0.5, "true"], [3, 0.5, "", "true"], [4, "nan", "nan", "true"], [5, "NaN", 0.2, "1"], [6, "  ", "  ", "0"],
                       [7, 0.5, "nan", "true"], [8, "nan", 0.5, "false"], [9, 0.5, "NAN", "1"]])                      # (a number and a nan, either way round: not found, not unreadable)
        self.assertEqual((list(t.state), t.unreadable), ([NOT_FOUND] * 9, 0))

    def test_positions_that_are_not_numbers_make_the_row_unreadable(self):
        t = self.read([[1, "abc", 0.5, "true"], [2, 0.5, "1,5", "true"], [3, "inf", 0.5, "true"], [4, 0.5, "-inf", "false"], [5, "1e-3", "5E-1", "true"], [6, " 0.25 ", "0.75", "true"]])
        self.assertEqual((list(t.t_ns), list(t.state), t.unreadable), ([5, 6], [ON_SURFACE, ON_SURFACE], 4))

    def test_the_range_is_zero_to_one_with_both_ends_and_the_flag_decides_first(self):
        rows = [[1, 0, 0, "true"], [2, 1, 1, "true"], [3, 1.0000001, 0.5, "true"], [4, -0.0000001, 0.5, "true"], [5, 0.5, 1.5, "true"], [6, 0.5, -3, "true"], [7, 7, 7, "true"],
                [8, 7, 7, "false"], [9, 0.5, 0.5, "false"], [10, 0.0, 1.0, "1"], [11, 1.0, 0.0, "1"]]
        t = self.read(rows)
        self.assertEqual(list(t.state), [ON_SURFACE, ON_SURFACE, OUTSIDE, OUTSIDE, OUTSIDE, OUTSIDE, OUTSIDE, OFF_SURFACE, OFF_SURFACE, ON_SURFACE, ON_SURFACE])

    def test_times_must_be_whole_nanoseconds_and_short_rows_are_unreadable_blank_lines_are_not_rows(self):
        write_csv(self.f.make() / "g.csv", GAZE_HEAD, [["12", 0.5, 0.5, "true"], [" 13 ", 0.5, 0.5, "true"], ["1.5e18", 0.5, 0.5, "true"], ["", 0.5, 0.5, "true"], ["14.0", 0.5, 0.5, "true"],
                                                       ["15", 0.5], [], ["", "", "", ""], ["-16", 0.5, 0.5, "true"],
                                                       ["8999999999999999999", 0.5, 0.5, "true"], ["9000000000000000000", 0.5, 0.5, "true"], ["99999999999999999999", 0.5, 0.5, "true"],
                                                       ["-99999999999999999999", 0.5, 0.5, "true"]])
        t = aoi_surface.read_table(self.f.scan().files[0])
        # (a time must fit the 64-bit array that holds it: the last four rows are a time just inside the bound of 9 x 10^18 ns (year 2255), the bound itself, and two numbers of 20 digits)
        self.assertEqual((list(t.t_ns), t.rows, t.unreadable), ([12, 13, -16, 8999999999999999999], 11, 7))

    def test_columns_the_module_does_not_need_are_never_read(self):
        write_csv(self.f.make() / "g.csv", ["recording id", *GAZE_HEAD, "section id"], [[SECRET_RECORDING, 5, 0.5, 0.5, "true", SECRET_SECTION]])
        t = aoi_surface.read_table(self.f.scan().files[0])
        self.assertEqual(sorted(t.__dict__), ["kind", "rows", "state", "t_ns", "unreadable"])
        self.assertNotIn("SECRET", repr(t.__dict__))

    def test_a_table_with_a_header_only_has_no_rows_and_a_bad_encoding_or_too_many_rows_is_refused(self):
        self.assertEqual((self.read([]).rows, self.read([]).kind), (0, "gaze"))
        (self.f.dir / "g.csv").write_bytes((",".join(GAZE_HEAD) + "\n1,0.5,0.5,true\n2,\xe4,0.5,true\n").encode("latin-1"))
        with self.assertRaises(aoi_surface.SurfaceError) as e:
            aoi_surface.read_table(self.f.scan().files[0])
        self.assertEqual(str(e.exception), 'The file "g" was left out: it is not UTF-8 text. Save it again as CSV UTF-8 and try again.')
        write_csv(self.f.dir / "g.csv", GAZE_HEAD, [[i, 0.5, 0.5, "true"] for i in range(5)])
        with mock.patch.object(aoi_surface, "MAX_ROWS", 3), self.assertRaises(aoi_surface.SurfaceError) as e:
            aoi_surface.read_table(self.f.scan().files[0])
        self.assertEqual(str(e.exception), 'The file "g" was left out: it has more than 3 rows. Cut it into the part you need.')
        with self.assertRaises(aoi_surface.SurfaceError):
            aoi_surface.read_table(aoi_surface.FileInfo(1, "x", "x", 0, 0))              # a file that was not understood has nothing to read


# ---------------------------------------------------------------------------------------------------------------------------------
# 3. the join and the numbers, on the tiny recording worked out on paper
# ---------------------------------------------------------------------------------------------------------------------------------
class TinyRecording(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session, cls.joined, cls.scan = tiny_join()

    def test_everything_worked_out_on_paper_comes_out(self):
        self.assertEqual(tiny_problems(aoi_surface), [])

    def test_the_tables_are_counted_row_by_row(self):
        self.assertEqual(self.joined.report["gaze"], GAZE_COUNTS)
        self.assertEqual(self.joined.report["fixations"], FIX_COUNTS)
        self.assertEqual(self.scan.notes, [])
        self.assertEqual(cs.check_imported_summary({"surfaces": [{"id": s.id, "label": s.label, "source": "imported", "tables": list(s.tables)} for s in self.scan.surfaces],
                                                    "notes": []}), [])

    def test_the_same_engine_makes_the_numbers_and_calls_the_area_imported(self):
        self.assertEqual(self.joined.area.source, "imported")
        engine = aoi.compute(self.session, [self.joined.area], 0.0, 1000.0, self.joined.index)["areas"][0]
        mine = aoi_surface.numbers(self.session, self.joined, 0.0, 1000.0)["surface"]
        self.assertEqual(engine["source"], "imported")
        self.assertEqual(mine["source"], "imported")
        for k in aoi.AREA_FIELDS:
            self.assertEqual(mine[k], engine[k], k)
        self.assertEqual(list(mine), cs.SURFACE_KEYS)

    def test_the_order_of_the_rows_in_the_file_does_not_matter(self):
        a = aoi_surface.numbers(self.session, self.joined, 0.0, 1000.0)
        session, joined, _ = tiny_join(reverse=False)
        self.assertEqual(aoi_surface.numbers(session, joined, 0.0, 1000.0), a)

    def test_the_planted_secrets_of_the_unread_columns_appear_nowhere(self):
        answer = json.dumps(aoi_surface.numbers(self.session, self.joined, 0.0, 1000.0)) + json.dumps(self.scan.notes) + repr(self.joined.report)
        for secret in (SECRET_SECTION, SECRET_RECORDING):
            self.assertNotIn(secret, answer)

    def test_a_stretch_without_the_surface_and_one_outside_the_recording_say_so_plainly(self):
        r = aoi_surface.numbers(self.session, self.joined, 200.0, 300.0)                # F3 starts here; the surface is not in view; no gaze sample falls in it
        s = r["surface"]
        self.assertEqual((s["present_s"], s["valid_samples_present"], s["hit_samples"], s["share_of_view_in_area"], s["gaze_share_fraction"], s["dwell_ms"]), (0.0, 0, 0, None, None, 0.0))
        self.assertEqual((s["fixations_while_present"], s["total_fixations"], s["time_to_first_fixation_ms"], s["ttff_zero_ms"], s["visits"]), (0, 0, None, None, 0))
        self.assertEqual(r["fixations_in_window"], 1)
        self.assertIn('The surface "Surface 1" is not in view in this stretch.', r["notes"])
        self.assertIn("There are no gaze samples in this stretch.", r["notes"])
        out = aoi_surface.numbers(self.session, self.joined, 5000.0, 6000.0)
        self.assertEqual(out["window"]["duration_s"], 0.0)
        self.assertIn("This stretch lies outside the recording, so there is nothing to count.", out["notes"])
        self.assertNotIn('The surface "Surface 1" is not in view in this stretch.', out["notes"])

    def test_the_sentences_about_the_rows_that_were_left_out_and_the_coverage(self):
        notes = aoi_surface.numbers(self.session, self.joined, 0.0, 1000.0)["notes"]
        self.assertEqual(notes, [
            'In the gaze table for "Surface 1", 4 rows could not be read; 2 rows had no gaze sample within 1 ms; 1 row repeated a moment that another row already used.',
            'In the fixation table for "Surface 1", 1 row had no fixation of the recording starting within 1 ms.',
            'The gaze table for "Surface 1" has a usable row for about 80 % of the counted gaze samples. Samples without a row are counted as not on the surface, so the shares may be too low.'])

    def test_a_surface_with_one_table_has_no_numbers_for_the_other(self):
        session, joined, _ = tiny_join(fixations=False)
        s = aoi_surface.numbers(session, joined, 0.0, 1000.0)["surface"]
        self.assertEqual((s["tables"], list(s["files"])), (["gaze"], ["gaze"]))
        self.assertEqual([s[k] for k in cs.FIXATION_NUMBERS], [None] * 8)
        self.assertEqual((s["valid_samples_present"], s["hit_samples"], s["dwell_ms"], s["present_s"]), (8, 4, 40.0, 0.08))
        session, joined, _ = tiny_join(gaze=False)
        s = aoi_surface.numbers(session, joined, 0.0, 1000.0)["surface"]
        self.assertEqual((s["tables"], list(s["files"])), (["fixations"], ["fixations"]))
        self.assertEqual([s[k] for k in cs.GAZE_NUMBERS], [None] * 5)
        # without a gaze table the fixations that are on the surface give the stretch: F0 (0..40), F1 (50..70), F2 (75..85) follow each other within 40 ms -> [0, 85]; F3 has no row
        self.assertEqual((s["stretches_in_view"], s["present_s"], s["fixations_while_present"], s["total_fixations"], s["total_fixation_duration_ms"], s["visits"], s["revisits"]),
                         (1, 0.085, 3, 2, 50.0, 2, 1))

    def test_a_table_with_no_row_at_all_for_the_recording_means_never_in_view(self):
        folder = Folder()
        write_csv(folder.make() / "g.csv", GAZE_HEAD, [[ns(5000), "0.5", "0.5", "true"], [ns(10), "", "", "false"]])        # one row without a sample, one that says "not found"
        sc = folder.scan()
        session = tiny_session()
        j = aoi_surface.join(aoi.build_index(session), session.neon.start_ns, sc.surfaces[0], aoi_surface.read_table(sc.surfaces[0].gaze), None)
        s = aoi_surface.numbers(session, j, 0.0, 1000.0)["surface"]
        self.assertEqual((j.stretches, s["stretches_in_view"], s["present_s"], s["valid_samples_present"], s["hit_samples"], s["ttff_zero_ms"]), (0, 0, 0.0, 0, 0, None))
        folder.close()

    def test_the_tolerance_is_inclusive_in_both_directions_and_exact_to_the_nanosecond(self):
        for jitter, matched in ((0, 1), (1_000_000, 1), (-1_000_000, 1), (1_000_001, 0), (-1_000_001, 0), (999_999, 1), (-999_999, 1)):
            with self.subTest(jitter=jitter):
                folder = Folder()
                write_csv(folder.make() / "g.csv", GAZE_HEAD, [[ns(40, jitter), "0.5", "0.5", "true"]])
                sc = folder.scan()
                session = tiny_session()
                j = aoi_surface.join(aoi.build_index(session), session.neon.start_ns, sc.surfaces[0], aoi_surface.read_table(sc.surfaces[0].gaze), None)
                self.assertEqual((j.report["gaze"]["used_rows"], j.report["gaze"]["unmatched_rows"]), (matched, 1 - matched))
                folder.close()

    def test_two_rows_equally_near_one_sample_keep_the_earlier_one(self):
        folder = Folder()
        write_csv(folder.make() / "g.csv", GAZE_HEAD, [[ns(40, 400_000), "0.5", "0.5", "false"], [ns(40, -400_000), "0.5", "0.5", "true"]])          # (the file lists the later row first)
        sc = folder.scan()
        session = tiny_session()
        j = aoi_surface.join(aoi.build_index(session), session.neon.start_ns, sc.surfaces[0], aoi_surface.read_table(sc.surfaces[0].gaze), None)
        self.assertEqual((j.report["gaze"]["on_surface"], j.report["gaze"]["off_surface"], j.report["gaze"]["duplicate_rows"]), (1, 0, 1))
        folder.close()

    def test_the_hit_rule_has_both_ends_whatever_the_engine_does_with_an_edge(self):
        # the engine's own rule for a point on the right or lower edge of a rectangle is half-open; the surface rule is closed, so (1, 1) is a hit and (1.0000001, 1) is not
        self.assertEqual(hit_problems(aoi_surface), [])
        self.assertEqual(len(HIT_CASES), 11)

    def test_a_surface_that_flickers_more_often_than_the_limit_is_left_out_with_a_sentence(self):
        folder = Folder()
        write_csv(folder.make() / "gaze.csv", GAZE_HEAD, [[ns(0), "0.5", "0.5", "true"], [ns(10), "", "", "false"], [ns(20), "0.5", "0.5", "true"]])
        sc = folder.scan()
        session = tiny_session()
        with mock.patch.object(aoi_surface, "MAX_STRETCHES", 1), self.assertRaises(aoi_surface.SurfaceError) as e:
            aoi_surface.join(aoi.build_index(session), session.neon.start_ns, sc.surfaces[0], aoi_surface.read_table(sc.surfaces[0].gaze), None)
        self.assertEqual(str(e.exception), 'The surface "Surface 1" is found and lost again more than 1 times, which is more than GazeWake can follow, so it was left out.')
        folder.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# 4. an independent oracle on seeded random recordings
# ---------------------------------------------------------------------------------------------------------------------------------
def oracle(case, t0, t1):
    """The rules of the module text, applied by brute force: for every readable row the nearest sample within 1 ms (the earlier on a tie), for every sample the nearest row (the
    earlier row on a tie), stretches from the sample times, then counts by plain loops. Shares nothing with the module. case: dict(samples, valid, rows, fixes, frows)."""
    S, valid = case["samples"], case["valid"]                              # offsets in ns after the start; valid flags
    n = len(S)
    tol = 1_000_000
    gaps = [(S[i + 1] - S[i]) / 1e6 for i in range(n - 1)]
    nominal = statistics.median(gaps)
    cap = max(20.0, 4.0 * nominal)
    weight = [min((S[i + 1] - S[i]) / 1e6, cap) if i + 1 < n else min(nominal, cap) for i in range(n)]
    tms = [s / 1e6 for s in S]

    def pairs(rows, targets):
        readable = sorted([r for r in rows if r[2] is not None], key=lambda r: (r[1], r[0]))          # (file position, time, state)
        chosen, unmatched, dup = {}, 0, 0
        for r in readable:
            best, bd = None, None
            for i, s in enumerate(targets):
                d = abs(s - r[1])
                if d <= tol and (bd is None or d < bd):
                    best, bd = i, d
            if best is None:
                unmatched += 1
            elif best in chosen:
                dup += 1
                if bd < chosen[best][1]:
                    chosen[best] = (r, bd)
            else:
                chosen[best] = (r, bd)
        return {i: v[0][2] for i, v in chosen.items()}, unmatched, dup

    g_state, g_unmatched, g_dup = pairs(case["rows"], S)
    runs = []                                                              # [first, last] in ms
    cur = None
    for i in sorted(g_state):
        if g_state[i] == NOT_FOUND:
            cur = None
        elif cur is not None and tms[i] - cur[1] <= cap:
            cur[1] = tms[i]
        else:
            cur = [tms[i], tms[i]]
            runs.append(cur)
    in_view = lambda t: any(a <= t <= b for a, b in runs)                  # noqa: E731
    members = [i for i in range(n) if t0 <= tms[i] < t1]
    ok = [i for i in members if valid[i]]
    present = [i for i in ok if in_view(tms[i])]
    hits = [i for i in present if g_state.get(i) == ON_SURFACE]
    seconds = sum(max(0.0, min(b, t1) - max(a, t0)) for a, b in runs) / 1000.0
    out = {"stretches_in_view": len(runs), "present_s": seconds, "valid_samples_present": len(present), "hit_samples": len(hits), "dwell_ms": math.fsum(weight[i] for i in hits),
           "gaze_valid": len(ok), "gaze_samples": len(members)}
    F = case["fixes"]                                                      # (start ns, end ns, duration ms)
    f_state, f_unmatched, f_dup = pairs(case["frows"], [f[0] for f in F])
    starts = [k for k, f in enumerate(F) if t0 <= f[0] / 1e6 < t1]
    while_present, inside, total, visits, prev = 0, 0, 0.0, 0, False
    for k in starts:
        mid = (F[k][0] + F[k][1]) / 2e6
        here = in_view(mid)
        while_present += here
        is_in = here and f_state.get(k) == ON_SURFACE
        inside += is_in
        total += F[k][2] if is_in else 0.0
        visits += is_in and not prev
        prev = is_in
    out.update({"fixations_while_present": while_present, "total_fixations": inside, "total_fixation_duration_ms": total, "visits": visits, "fixations_in_window": len(starts)})
    out["counts"] = (g_unmatched, g_dup, f_unmatched, f_dup)
    return out


def random_case(seed):
    rnd = random.Random(seed)
    n = rnd.randint(160, 300)
    S = [5_000_000 * i + rnd.randint(-100_000, 100_000) for i in range(n)]
    S[0] = 0
    valid = [rnd.random() > 0.15 for _ in range(n)]
    rows = []
    state_of = {0: NOT_FOUND, 1: OFF_SURFACE, 2: OUTSIDE, 3: ON_SURFACE}
    weights = [1, 3, 2, 14] if seed % 2 == 0 else [1, 2, 1, 3]            # even seeds: the surface is rarely lost (long stretches, fixations inside); odd seeds: lost often (many short stretches)
    for i in range(n):
        if rnd.random() < 0.8:
            jitter = rnd.choice([0, 0, 200_000, -999_999, 1_000_000, -1_000_000, 1_000_001, -1_300_000, 1_500_000, rnd.randint(-1_500_000, 1_500_000)])
            rows.append([S[i] + jitter, state_of[rnd.choices([0, 1, 2, 3], weights)[0]]])
            if rnd.random() < 0.06:
                rows.append([S[i] + rnd.randint(-1_200_000, 1_200_000), state_of[rnd.randint(0, 3)]])           # a second row for the same moment
    rows += [[S[-1] + 70_000_000 + k, ON_SURFACE] for k in range(rnd.randint(0, 2))]                              # rows after the last sample: unmatched
    bad = rnd.randint(0, 4)
    rnd.shuffle(rows)
    fixes, t = [], 40_000_000
    while t + 120_000_000 < S[-1]:
        d = rnd.randint(50, 400) * 1_000_000
        fixes.append([t, t + d, d / 1e6])
        t += d + rnd.randint(10, 60) * 1_000_000
    frows = []
    for f in fixes:
        if rnd.random() < 0.85:
            frows.append([f[0] + rnd.choice([0, 0, 999_999, -1_000_000, 1_000_001, -2_000_000]), state_of[rnd.choices([0, 1, 2, 3], [1, 1, 1, 5])[0]]])
    return {"samples": S, "valid": valid, "rows": rows, "fixes": fixes, "frows": frows, "bad": bad, "seed": seed}


STATE_TEXT = {NOT_FOUND: ("", "", "false"), OFF_SURFACE: ("0.4", "0.6", "false"), OUTSIDE: ("1.4", "0.6", "true"), ON_SURFACE: ("0.4", "0.6", "true")}


def run_case(case, t0, t1):
    """The module on the same case: the tables are written as CSV (rows in the order of the case), the join and the numbers are made, and the oracle's inputs are laid out with the
    position of every row in the file so that it can break ties the same way."""
    folder = Folder()
    d = folder.make()
    gaze_lines = [[START_NS + ts, *STATE_TEXT[st]] for ts, st in case["rows"]] + [["bad", "0.5", "0.5", "true"]] * case["bad"]
    write_csv(d / "gaze.csv", GAZE_HEAD, gaze_lines)
    write_csv(d / "fixations.csv", FIX_HEAD, [[START_NS + ts, *STATE_TEXT[st]] for ts, st in case["frows"]])
    sc = folder.scan()
    times = [s / 1e6 for s in case["samples"]]
    gt = gaze_table([(times[i], 50.0, 50.0, 1, 0 if case["valid"][i] else 1) for i in range(len(times))])
    session = make_session(gt, [(f[0] / 1e6, f[1] / 1e6, 100.0, 100.0, f[2]) for f in case["fixes"]], duration_ms=times[-1] + 500.0)
    index = aoi.build_index(session)
    surface = sc.surfaces[0]
    joined = aoi_surface.join(index, session.neon.start_ns, surface, aoi_surface.read_table(surface.gaze), aoi_surface.read_table(surface.fixations))
    got = aoi_surface.numbers(session, joined, t0, t1)
    folder.close()
    return got, joined


class OracleAgreement(unittest.TestCase):
    def test_120_random_recordings_agree_with_the_brute_force_oracle(self):
        checked = {"stretches": 0, "hits": 0, "fixations": 0, "dup": 0, "unmatched": 0}
        for seed in range(120):
            case = random_case(seed)
            rows = [(k, r[0], r[1]) for k, r in enumerate(case["rows"])]
            frows = [(k, r[0], r[1]) for k, r in enumerate(case["frows"])]
            end = case["samples"][-1] / 1e6 + 500.0
            for t0, t1 in ((0.0, end), (150.0, 400.0)):
                got, joined = run_case(case, t0, t1)
                want = oracle({**case, "rows": rows, "frows": frows}, t0, t1)
                s = got["surface"]
                label = f"seed {seed} [{t0}, {t1})"
                for k in ("stretches_in_view", "valid_samples_present", "hit_samples", "fixations_while_present", "total_fixations", "visits"):
                    self.assertEqual(s[k], want[k], f"{label}: {k}")
                self.assertAlmostEqual(s["present_s"], want["present_s"], places=9, msg=f"{label}: present_s")
                self.assertAlmostEqual(s["dwell_ms"], want["dwell_ms"], places=6, msg=f"{label}: dwell_ms")
                self.assertAlmostEqual(s["total_fixation_duration_ms"], want["total_fixation_duration_ms"], places=6, msg=f"{label}: total_fixation_duration_ms")
                self.assertEqual((got["gaze"], got["fixations_in_window"]), ({"samples": want["gaze_samples"], "valid": want["gaze_valid"]}, want["fixations_in_window"]), label)
                g, f = joined.report["gaze"], joined.report["fixations"]
                self.assertEqual((g["unmatched_rows"], g["duplicate_rows"], f["unmatched_rows"], f["duplicate_rows"]), want["counts"], f"{label}: counts")
                self.assertEqual(g["rows"], len(case["rows"]) + case["bad"], label)
                self.assertEqual(g["rows"], g["unreadable_rows"] + g["unmatched_rows"] + g["duplicate_rows"] + g["rows_not_counted"] + g["used_rows"], f"{label}: rows add up")
                if t0 == 0.0:
                    checked["stretches"] += s["stretches_in_view"] > 1
                    checked["hits"] += s["hit_samples"] > 0
                    checked["fixations"] += s["total_fixations"] > 0
                    checked["dup"] += g["duplicate_rows"] > 0
                    checked["unmatched"] += g["unmatched_rows"] > 0
        # the comparison above is only worth something when the random cases reach the corners: most of them have several stretches, hits, fixations inside, duplicates and unmatched rows
        for k, v in checked.items():
            self.assertGreaterEqual(v, 60, f"only {v} of 120 random cases had {k}")


# ---------------------------------------------------------------------------------------------------------------------------------
# 5. the central rules fail on a mutated copy
# ---------------------------------------------------------------------------------------------------------------------------------
def load_mutant(*changes):
    """A copy of gazewake/aoi_surface.py with the given (old, new) text changes, run as its own module (every old text must be there exactly once)."""
    src = Path(aoi_surface.__file__).read_text(encoding="utf-8")
    for old, new in changes:
        if src.count(old) != 1:
            raise AssertionError(f"the text to mutate is not there exactly once ({src.count(old)}x): {old[:70]!r}")
        src = src.replace(old, new)
    name = "gazewake.aoi_surface_mutant"
    mod = type(sys)(name)
    mod.__package__ = "gazewake"
    mod.__file__ = "<mutant>"
    sys.modules[name] = mod
    try:
        exec(compile(src, "<mutant>", "exec"), mod.__dict__)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return mod


MUTANTS = {
    "a tolerance of 2 ms instead of 1": [("TOLERANCE_NS = 1_000_000 ", "TOLERANCE_NS = 2_000_000 ")],
    "a tolerance that leaves out exactly +1 ms": [("while p < nt and targets[p] < off - tolerance:", "while p < nt and targets[p] <= off - tolerance:")],
    "a tolerance that leaves out exactly -1 ms": [("while q < nt and targets[q] <= off + tolerance:", "while q < nt and targets[q] < off + tolerance:")],
    "only y is judged (x may be anything)": [("(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)", "(0.0 <= y <= 1.0)")],
    "the right edge of the surface (x = 1) is not a hit": [("(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)", "(0.0 <= x < 1.0 and 0.0 <= y <= 1.0)")],
    "the lower end of y (y = 0) is not a hit": [("(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)", "(0.0 <= x <= 1.0 and 0.0 < y <= 1.0)")],
    "only x is judged (y may be anything)": [("(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)", "(0.0 <= x <= 1.0)")],
    "the flag is ignored (a false flag with positions is a hit)": [("OFF_SURFACE if flag == 0 else", "OFF_SURFACE if flag == 7 else")],
    "stretches are taken from the flag instead of from the positions": [("events.append((t, t, st != NOT_FOUND))", "events.append((t, t, st == ON_SURFACE))")],
    "a row where the surface is not found does not end a stretch": [("        if not present:\n            cur = None\n            continue", "        if not present:\n            continue")],
    "the farther of two rows for one sample wins": [("            if bd < last_d:\n                rows[-1] = r", "            if True:\n                rows[-1] = r")],
    "the number 1 is not a flag": [('_TRUE = frozenset({"true", "1"})', '_TRUE = frozenset({"true"})')],
    "capitals matter in the header": [('return " ".join(cell.strip().lower().split())', 'return " ".join(cell.strip().split())')],
    "the last missing column is named instead of the first": [("for what in _ORDER[kind]:\n        if wanted[what] not in first:", "for what in reversed(_ORDER[kind]):\n        if wanted[what] not in first:")],
    "rows are not sorted by time first": [("    if all(t_ns[i] <= t_ns[i + 1] for i in range(n - 1)):", "    if True:")],
    "a gap of exactly the limit ends a stretch": [("elif cur is not None and ta - cur[1] <= gap_ms:", "elif cur is not None and ta - cur[1] < gap_ms:")],
}


class MutatedCopies(unittest.TestCase):
    def test_the_real_module_passes_the_check_the_copies_must_fail(self):
        self.assertEqual(tiny_problems(aoi_surface), [])
        self.assertEqual(tiny_problems(load_mutant()), [])                          # (a copy with no change is as good as the original: the loader itself works)

    def test_every_mutated_copy_is_caught(self):
        for what, changes in MUTANTS.items():
            with self.subTest(mutation=what):
                try:
                    mod = load_mutant(*changes)
                finally:
                    sys.modules.pop("gazewake.aoi_surface_mutant", None)
                self.assertNotEqual(tiny_problems(mod), [], f"nothing noticed: {what}")


# ---------------------------------------------------------------------------------------------------------------------------------
# 6. the routes, on a real in-process server with synthetic exports
# ---------------------------------------------------------------------------------------------------------------------------------
W = {}                                                       # the world, filled by setUpModule


def surface_rows(exp):
    """Per gaze sample i, the row that the test writes (None = no row), by i mod 8, with a jitter that is always within 1 ms. -> [(cells, state)]"""
    rows = []
    for i, t in enumerate(exp["gaze_ns"]):
        k = i % 8
        jitter = (0, 400_000, -999_999, 1_000_000)[i % 4]
        if k == 6:
            rows.append(None)
        elif k == 0:
            rows.append(([t + jitter, "", "", "False"], NOT_FOUND))
        elif k in (1, 2):
            rows.append(([t + jitter, "0.25", "0.75", "True"], ON_SURFACE))
        elif k == 3:
            rows.append(([t + jitter, "0.5", "0.5", "false"], OFF_SURFACE))
        elif k == 4:
            rows.append(([t + jitter, "1.5", "0.5", "true"], OUTSIDE))
        elif k == 5:
            rows.append(([t + jitter, "1", "1", "TRUE"], ON_SURFACE))
        else:
            rows.append(([t + jitter, "0.9", "0.1", "1"], ON_SURFACE))
    return rows


def expected_for(exp, t0, t1):
    """The numbers of the whole synthetic recording for [t0, t1), counted from the truth of the generator and the rows above - with plain loops and none of the module's code."""
    start = exp["start_ns"]
    ms = [(t - start) / 1e6 for t in exp["gaze_ns"]]
    n = len(ms)
    W_, H_ = synthetic.SCENE_SIZE
    ok = [bool(exp["gaze_worn"][i]) and not exp["gaze_blink"][i] and exp["gaze_x"][i] is not None and 0 <= f32(exp["gaze_x"][i]) < W_ and 0 <= f32(exp["gaze_y"][i]) < H_ for i in range(n)]
    gaps = [b - a for a, b in zip(ms, ms[1:])]
    nominal = statistics.median(gaps)
    cap = max(20.0, 4 * nominal)
    weight = [min(ms[i + 1] - ms[i], cap) if i + 1 < n else min(nominal, cap) for i in range(n)]
    rows = surface_rows(exp)
    runs, cur = [], None
    for i, r in enumerate(rows):
        if r is None:
            continue
        if r[1] == NOT_FOUND:
            cur = None
        elif cur is not None and ms[i] - cur[1] <= cap:
            cur[1] = ms[i]
        else:
            cur = [ms[i], ms[i]]
            runs.append(cur)
    in_view = lambda t: any(a <= t <= b for a, b in runs)               # noqa: E731
    members = [i for i in range(n) if t0 <= ms[i] < t1]
    present = [i for i in members if ok[i] and in_view(ms[i])]
    hits = [i for i in present if rows[i] is not None and rows[i][1] == ON_SURFACE]
    fixes = exp["fixations"]
    starts = [j for j, f in enumerate(fixes) if t0 <= (f["start_ns"] - start) / 1e6 < t1]
    f_state = {j: (NOT_FOUND, OFF_SURFACE, ON_SURFACE, None)[j % 4] for j in range(len(fixes))}          # j mod 4: not found, off, on, no row
    inside, total, visits, prev, while_present = 0, 0.0, 0, False, 0
    for j in starts:
        mid = ((fixes[j]["start_ns"] - start) + (fixes[j]["end_ns"] - start)) / 2e6
        while_present += in_view(mid)                      # (a fixation with no row still falls while the surface is in view: the gaze table says so)
        is_in = in_view(mid) and f_state[j] == ON_SURFACE
        inside += is_in
        total += fixes[j]["duration_ms"] if is_in else 0.0
        visits += is_in and not prev
        prev = is_in
    return {"stretches_in_view": len(runs), "present_s": sum(max(0.0, min(b, t1) - max(a, t0)) for a, b in runs) / 1000.0, "valid_samples_present": len(present),
            "hit_samples": len(hits), "dwell_ms": math.fsum(weight[i] for i in hits), "gaze_valid": sum(1 for i in members if ok[i]), "gaze_samples": len(members),
            "fixations_while_present": while_present, "total_fixations": inside, "total_fixation_duration_ms": total, "visits": visits, "fixations_in_window": len(starts)}


def write_surface_files(folder: Path, exp, hexname=None):
    rows = surface_rows(exp)
    lines = [[SECRET_SECTION, r[0][0], SECRET_RECORDING, *r[0][1:]] for r in rows if r is not None]
    write_csv(folder / (f"gaze_positions_on_surface_{hexname}.csv" if hexname else "gaze.csv"), ["section id", G_TIME, "recording id", G_X, G_Y, G_FLAG], lines)
    states = {NOT_FOUND: ("", "", "false"), OFF_SURFACE: ("0.4", "0.4", "false"), ON_SURFACE: ("0.5", "0.5", "true")}
    frows = []
    for j, f in enumerate(exp["fixations"]):
        st = (NOT_FOUND, OFF_SURFACE, ON_SURFACE, None)[j % 4]
        if st is not None:
            frows.append([SECRET_SECTION, j + 1, f["start_ns"] + (0, 300_000)[j % 2], *states[st]])
    write_csv(folder / (f"fixations_on_surface_{hexname}.csv" if hexname else "fixations.csv"), ["recording id", "fixation id", F_TIME, F_X, F_Y, F_FLAG], frows)


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw surface routes ")
    root = Path(tmp.name)
    W["tmp"], W["root"] = tmp, root
    layout = {}
    for key, seed, secs in (("a", 11, 30), ("b", 12, 20), ("c", 13, 20)):
        folder = root / "SampleWalks" / f"2707{20 + len(layout)}" / f"P0{len(layout) + 1}" / "eyetracker"
        folder.mkdir(parents=True)
        exp = synthetic.build_export_zip(folder / "export.zip", seconds=secs, deflate=False, blink_cells="keep", seed=seed)
        layout[key] = (folder, exp)
    entries = list(library.scan(str(root / "SampleWalks")))
    by_label = {e.label.split(" - ")[0]: e.rid for e in entries}
    W.update(layout=layout, rid_a=by_label["P01"], rid_b=by_label["P02"], rid_c=by_label["P03"], entries=entries)
    W["live"] = Live(entries, root / "notes")
    (layout["a"][0] / "surfaces").mkdir()                                               # recording A (and only A) has the folder
    write_surface_files(layout["a"][0] / "surfaces", layout["a"][1])


def tearDownModule():
    W["live"].close()
    W["tmp"].cleanup()


def tree(root: Path):
    return snapshot(root)


class Dormant(unittest.TestCase):
    """Recording B has no folder `surfaces` (and neither has C): everything must be as if this feature did not exist."""

    @classmethod
    def setUpClass(cls):
        cls.live, cls.rid, cls.root = W["live"], W["rid_b"], W["root"]
        W_, H_ = synthetic.SCENE_SIZE
        dur = W["layout"]["b"][1]["duration_ns"] / 1e6
        cls.areas = [still("band0001", "Wide band", [[0.0, 0.0], [W_ / 2, 0.0], [W_ / 2, float(H_)], [0.0, float(H_)]], 0.0, dur)]
        r = cls.live.put(f"api/rec/{cls.rid}/aoi", {"revision": None, "scene_px": [W_, H_], "areas": cls.areas})
        assert r.status == 200, r.body

    def answers(self):
        g = f"api/rec/{self.rid}/"
        return {"aoi": self.live.get(g + "aoi"), "metrics": self.live.get(g + "aoi/metrics"), "window": self.live.get(g + "aoi/metrics?t0=3000&t1=9000"),
                "heat": self.live.get(g + "aoi/heatmap?aoi=band0001"), "csv": self.live.get(g + "export/aoi.csv"), "unknown": self.live.get(g + "aoi/heatmap?aoi=nope"),
                "bad": self.live.get(g + "aoi/metrics?t0=5&t1=1"), "session": self.live.get(g + "session")}

    def test_no_existing_answer_changes_by_a_byte_when_the_hook_is_cut_out(self):
        with_hook = self.answers()
        with mock.patch.object(api_aoi.aoi_surface, "scan", side_effect=RuntimeError("cut out")):
            without = self.answers()
        for k in with_hook:
            self.assertEqual((with_hook[k].status, with_hook[k].body), (without[k].status, without[k].body), k)
        # and the answers are the contract of the areas, to the key
        contract.assert_ok(contract_aoi.check_aoi_document(with_hook["aoi"].json(), synthetic.SCENE_SIZE))
        self.assertEqual(list(with_hook["aoi"].json()), contract_aoi.DOCUMENT_KEYS)
        self.assertEqual(list(with_hook["metrics"].json()), contract_aoi.METRICS_KEYS)
        self.assertEqual(contract_aoi.check_aoi_metrics(with_hook["metrics"].json()), [])
        self.assertEqual(contract_aoi.check_aoi_csv(with_hook["csv"].body, n_areas=1), [])

    def test_no_answer_names_the_feature(self):
        for k, r in self.answers().items():
            if k != "session":                                                   # (the session body is every feature's: it is judged by its list of features below)
                self.assertNotRegex(r.body.decode("utf-8", "replace"), r"(?i)imported|surface", k)
        self.assertEqual([f for f in routes.FEATURES if re.search("(?i)surface|import", f)], [])             # the feature list of the session has no new name
        names = json.loads(self.answers()["session"].body)["features"]
        self.assertEqual([f for f in names if re.search("(?i)surface|import", f)], [])

    def test_the_new_route_refuses_with_a_plain_sentence_that_names_nothing(self):
        r = self.live.get(f"api/rec/{self.rid}/aoi/imported")
        self.assertEqual(cs.check_dormant_refusal(r.status, r.json()), [])
        self.assertEqual(contract.check_gate_response(r), [])
        self.assertEqual(r.json(), {"error": "There is nothing to show here for this recording.", "code": "nothing_to_show"})
        self.assertEqual(self.live.get(f"api/rec/{self.rid}/aoi/imported?t0=5&t1=1").status, 412)               # the refusal comes first
        self.assertEqual(self.live.get("api/rec/0123456789abcdef/aoi/imported").status, 404)                    # an unknown recording is the ordinary 404

    def test_nothing_is_printed_created_or_changed(self):
        self.answers()                                                           # (a first round: lazy files that the server makes on its own are made now)
        self.live.get(f"api/rec/{W['rid_c']}/aoi")
        before = tree(self.root)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), watching() as writes:
            for _ in range(2):
                self.answers()
                self.live.get(f"api/rec/{self.rid}/aoi/imported")
                self.live.get(f"api/rec/{W['rid_c']}/aoi")
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        self.assertEqual(writes, [], "a write anywhere on the PC while the dormant routes were asked")
        self.assertEqual(tree(self.root), before)
        for key in ("b", "c"):
            self.assertFalse((W["layout"][key][0] / "surfaces").exists())

    def test_an_empty_folder_or_one_without_a_csv_file_is_as_good_as_none(self):
        folder = W["layout"]["c"][0] / "surfaces"
        folder.mkdir()
        try:
            (folder / "readme.txt").write_text("not a table")
            self.assertEqual(self.live.get(f"api/rec/{W['rid_c']}/aoi/imported").status, 412)
            r = self.live.get(f"api/rec/{W['rid_c']}/aoi")
            self.assertEqual(r.status, 200)
            self.assertNotIn("imported", r.json())
        finally:
            for p in folder.iterdir():
                p.unlink()
            folder.rmdir()

    def test_loading_the_features_is_silent_and_makes_nothing(self):
        home = tempfile.TemporaryDirectory(prefix="gw home ")
        self.addCleanup(home.cleanup)
        code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); from gazewake import features; features.load()"
        env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE")}
        env["GAZEWAKE_HOME"] = home.name
        before = tree(Path(home.name))
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, env=env, cwd=home.name)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        self.assertEqual(tree(Path(home.name)), before)
        code2 = f"import sys; sys.path.insert(0, {str(ROOT)!r}); import gazewake.aoi_surface, gazewake.api_aoi"
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code2], capture_output=True, env=env, cwd=home.name)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))


class WithFolder(unittest.TestCase):
    """Recording A has a folder `surfaces` with a gaze table and a fixation table that the test wrote (the truth of the generator is the oracle)."""

    @classmethod
    def setUpClass(cls):
        cls.live, cls.rid = W["live"], W["rid_a"]
        cls.folder, cls.exp = W["layout"]["a"]
        cls.g = f"api/rec/{cls.rid}/"

    def ask(self, query=""):
        r = self.live.get(self.g + "aoi/imported" + (f"?{query}" if query else ""))
        self.assertEqual(r.status, 200, r.body)
        return r.json()

    def test_the_answer_for_the_areas_gains_one_block_and_nothing_else(self):
        d = self.live.get(self.g + "aoi").json()
        self.assertEqual(cs.check_document_with_imported(d, synthetic.SCENE_SIZE), [])
        self.assertEqual(d["imported"], {"surfaces": [{"id": "surf1", "label": "Surface 1", "source": "imported", "tables": ["gaze", "fixations"]}], "notes": []})
        with mock.patch.object(api_aoi.aoi_surface, "scan", side_effect=RuntimeError("cut out")):                 # the same answer with the hook cut out
            plain = self.live.get(self.g + "aoi")
        self.assertEqual(plain.status, 200)
        self.assertEqual({k: v for k, v in d.items() if k != "imported"}, plain.json())
        self.assertEqual(list(d), list(plain.json()) + ["imported"])
        # the same block is not in the answer to a save, the metrics, the heat map or the file of the areas
        for rel in ("aoi/metrics", "export/aoi.csv"):
            self.assertNotIn(b"imported", self.live.get(self.g + rel).body)

    def test_the_numbers_of_the_whole_recording_equal_a_plain_count_from_the_truth(self):
        a = self.ask()
        self.assertEqual(cs.check_imported_answer(a), [])
        end = self.exp["duration_ns"] / 1e6
        want = expected_for(self.exp, 0.0, end)
        s = a["surfaces"][0]
        for k in ("stretches_in_view", "valid_samples_present", "hit_samples", "fixations_while_present", "total_fixations", "visits"):
            self.assertEqual(s[k], want[k], k)
        for k in ("present_s", "dwell_ms", "total_fixation_duration_ms"):
            self.assertAlmostEqual(s[k], want[k], places=6, msg=k)
        self.assertEqual((a["gaze"], a["fixations_in_window"]), ({"samples": want["gaze_samples"], "valid": want["gaze_valid"]}, want["fixations_in_window"]))
        self.assertGreater(want["hit_samples"], 100)
        self.assertGreater(want["stretches_in_view"], 100)
        self.assertGreater(want["total_fixations"], 3)

    def test_a_chosen_stretch_is_counted_from_its_own_samples(self):
        for t0, t1 in ((5000.0, 15000.0), (0.0, 2500.0), (26000.0, 40000.0)):
            a = self.ask(f"t0={t0}&t1={t1}")
            want = expected_for(self.exp, t0, t1)
            s = a["surfaces"][0]
            self.assertEqual((s["valid_samples_present"], s["hit_samples"], s["total_fixations"], s["visits"]), (want["valid_samples_present"], want["hit_samples"], want["total_fixations"], want["visits"]), (t0, t1))
            self.assertAlmostEqual(s["present_s"], want["present_s"], places=6)
            self.assertAlmostEqual(s["dwell_ms"], want["dwell_ms"], places=6)
            self.assertEqual(a["gaze"], {"samples": want["gaze_samples"], "valid": want["gaze_valid"]})
        self.assertEqual(self.live.get(self.g + "aoi/imported?t0=5&t1=1").status, 400)
        r = self.live.get(self.g + "aoi/imported?t0=5&t1=1")
        self.assertEqual(contract.check_gate_response(r), [])
        self.assertEqual(r.json()["code"], "bad_stretch")
        self.assertEqual(self.live.get(self.g + "aoi/imported?t0=abc").json()["code"], "bad_value")

    def test_the_counts_the_parameters_and_the_notes_are_in_the_answer(self):
        a = self.ask()
        self.assertEqual(a["parameters"], {"tolerance_ms": 1.0, "presence_gap_ms": a["parameters"]["presence_gap_ms"], "hit_range": [0.0, 1.0], "coverage_note_below": 0.9})
        self.assertAlmostEqual(a["parameters"]["presence_gap_ms"], 20.0, delta=0.1)
        f = a["surfaces"][0]["files"]
        n = len(self.exp["gaze_ns"])
        rows = surface_rows(self.exp)
        self.assertEqual(f["gaze"]["rows"], sum(1 for r in rows if r is not None))
        self.assertEqual(f["gaze"]["unreadable_rows"] + f["gaze"]["unmatched_rows"] + f["gaze"]["duplicate_rows"], 0)
        self.assertEqual(f["gaze"]["on_surface"] + f["gaze"]["off_surface"] + f["gaze"]["outside_range"] + f["gaze"]["surface_not_found"] + f["gaze"]["rows_not_counted"], f["gaze"]["rows"])
        self.assertLess(f["gaze"]["rows"], n)
        for piece in cs.STANDING_PIECES:
            self.assertTrue(any(all(w in s for w in piece) for s in a["notes"]), piece)
        self.assertTrue(any("usable row for about" in s for s in a["notes"]))                    # one sample in eight has no row: the coverage note

    def test_wording_of_every_sentence_of_the_answer(self):
        a = self.ask()
        self.assertEqual(cs.check_imported_wording(a), [])
        self.assertEqual(contract_aoi.check_no_identifiers(json.dumps(a), rid=self.rid, secrets=self.exp["secrets"], words=[SECRET_SECTION, SECRET_RECORDING]), [])
        self.assertEqual(contract_aoi.check_aoi_wording(a), [])

    def test_the_tables_are_read_once_and_again_only_when_a_file_changes(self):
        real = aoi_surface.read_table
        with mock.patch.object(api_aoi.aoi_surface, "read_table", side_effect=real) as spy:
            api_aoi._IMPORTED.clear()
            self.ask()
            self.ask("t0=1000&t1=9000")
            self.ask("t0=2000&t1=3000")
            first = spy.call_count
            self.assertEqual(first, 2)                                                           # a gaze table and a fixation table, once
            path = self.folder / "surfaces" / "gaze.csv"
            old = path.read_bytes()
            try:
                path.write_bytes(old + b"\r\n")                                                  # a change of size = a different state of the folder
                self.ask()
                self.assertEqual(spy.call_count, first + 2)
            finally:
                path.write_bytes(old)
            api_aoi._IMPORTED.clear()

    def test_a_time_stamp_beyond_64_bits_is_one_unreadable_row_and_the_rest_still_counts(self):
        """A cell of 20 digits (and its negative) in a gaze table and in a fixation table is an unreadable row like any other: the route answers 200, says how many rows could
        not be read, and the numbers are those of the clean rows. Before, the number did not fit the 64-bit array and every request ended in an error and a log line."""
        folder = W["layout"]["c"][0] / "surfaces"
        folder.mkdir()
        exp = W["layout"]["c"][1]
        try:
            write_surface_files(folder, exp, hexname="Shop")
            write_surface_files(folder, exp, hexname="Door")                                                      # a clean twin: it must be untouched by the bad cells of the other
            with open(folder / "gaze_positions_on_surface_Shop.csv", "ab") as f:
                f.write(f"{SECRET_SECTION},99999999999999999999,{SECRET_RECORDING},0.5,0.5,true\r\n{SECRET_SECTION},-99999999999999999999,{SECRET_RECORDING},0.5,0.5,true\r\n".encode())
            with open(folder / "fixations_on_surface_Shop.csv", "ab") as f:
                f.write(f"{SECRET_RECORDING},99,18446744073709551616,0.5,0.5,true\r\n".encode())
            r = self.live.get(f"api/rec/{W['rid_c']}/aoi/imported")
            self.assertEqual(r.status, 200, r.body[:300])
            a = r.json()
            self.assertEqual(cs.check_imported_answer(a), [])
            shown = {s["label"]: s for s in a["surfaces"]}
            self.assertEqual(sorted(shown), ["Door", "Shop"])
            self.assertEqual(shown["Shop"]["tables"], ["gaze", "fixations"])                                       # both tables of the surface with the bad cells were kept
            self.assertEqual((shown["Shop"]["files"]["gaze"]["unreadable_rows"], shown["Shop"]["files"]["fixations"]["unreadable_rows"]), (2, 1))
            self.assertEqual((shown["Door"]["files"]["gaze"]["unreadable_rows"], shown["Door"]["files"]["fixations"]["unreadable_rows"]), (0, 0))
            want = expected_for(exp, 0.0, exp["duration_ns"] / 1e6)
            for label in ("Shop", "Door"):
                self.assertEqual(shown[label]["hit_samples"], want["hit_samples"], label)
                self.assertEqual(shown[label]["total_fixations"], want["total_fixations"], label)
            self.assertEqual(self.live.get(f"api/rec/{W['rid_c']}/aoi").status, 200)
        finally:
            for p in folder.iterdir():
                p.unlink()
            folder.rmdir()

    def test_a_table_that_fails_in_a_way_nobody_planned_for_costs_that_table_only(self):
        """A table whose reading raises something unexpected (made to happen here) is left out with a sentence; the other surface and the answer stay."""
        folder = W["layout"]["c"][0] / "surfaces"
        folder.mkdir()
        exp = W["layout"]["c"][1]
        real = aoi_surface.read_table
        try:
            write_surface_files(folder, exp, hexname="Shop")
            write_surface_files(folder, exp, hexname="Door")

            def reader(info):
                if info.kind == "gaze" and "Shop" in str(info.path):
                    raise RuntimeError("planted failure")
                return real(info)

            api_aoi._IMPORTED.clear()
            with mock.patch.object(api_aoi.aoi_surface, "read_table", side_effect=reader):
                r = self.live.get(f"api/rec/{W['rid_c']}/aoi/imported")
            self.assertEqual(r.status, 200, r.body[:300])
            a = r.json()
            labels = {s["label"]: s["tables"] for s in a["surfaces"]}
            self.assertEqual(labels.get("Door"), ["gaze", "fixations"])
            self.assertEqual(labels.get("Shop"), ["fixations"])                                                    # only the table that failed is missing
            self.assertTrue(any("was left out: GazeWake could not read it." in n for n in a["notes"]), a["notes"])
            self.assertNotIn("planted failure", r.body.decode("utf-8"))
        finally:
            api_aoi._IMPORTED.clear()
            for p in folder.iterdir():
                p.unlink()
            folder.rmdir()

    def test_a_file_that_changes_gives_new_numbers_not_the_old_ones_from_memory(self):
        """Ask for the whole recording, then rewrite the gaze table so that no row is ON the surface (every position lies outside 0..1: counted in view, never a hit) and ask
        again. The new count of hits is written out by hand: ZERO. (The answer for a stretch is kept in memory; the file's name, size and time are part of its key.)"""
        folder = W["layout"]["c"][0] / "surfaces"
        folder.mkdir()
        exp = W["layout"]["c"][1]
        try:
            write_surface_files(folder, exp)
            first = json.loads(self.live.get(f"api/rec/{W['rid_c']}/aoi/imported").body)["surfaces"][0]
            want = expected_for(exp, 0.0, exp["duration_ns"] / 1e6)
            self.assertEqual(first["hit_samples"], want["hit_samples"])
            self.assertGreater(first["hit_samples"], 100)
            rows = [[SECRET_SECTION, r[0][0], SECRET_RECORDING, "7.5", "7.5", "true"] for r in surface_rows(exp) if r is not None]
            write_csv(folder / "gaze.csv", ["section id", G_TIME, "recording id", G_X, G_Y, G_FLAG], rows)
            second = json.loads(self.live.get(f"api/rec/{W['rid_c']}/aoi/imported").body)["surfaces"][0]
            self.assertEqual(second["hit_samples"], 0, "the numbers of the old file came back from memory")
            self.assertGreater(second["valid_samples_present"], 100)                                                   # (they are in view, just not on the surface)
        finally:
            for p in folder.iterdir():
                p.unlink()
            folder.rmdir()

    def test_the_folder_is_not_touched_by_any_request(self):
        before = tree(self.folder)
        with watching() as writes:
            for q in ("", "t0=1000&t1=9000", "t0=900000&t1=910000"):
                self.live.get(self.g + "aoi/imported" + (f"?{q}" if q else ""))
            self.live.get(self.g + "aoi")
        self.assertEqual(tree(self.folder), before)
        self.assertEqual(writes, [], "a route wrote something somewhere on the PC")
        self.assertEqual(sorted(p.name for p in (self.folder / "surfaces").iterdir()), ["fixations.csv", "gaze.csv"])

    def test_a_route_that_writes_a_file_anywhere_is_noticed(self):
        """The check above sees a write to the working folder, the real temporary folder and the user's folder, not only to the folder of the test (a control writer is put into
        the route; every one must show up)."""
        real = aoi_surface.numbers
        targets = {"the working folder": Path.cwd() / "gw_surface_control.tmp", "the temporary folder": Path(tempfile.gettempdir()) / "gw_surface_control.tmp",
                   "the user's folder": Path.home() / "gw_surface_control.tmp"}
        for i, (where, target) in enumerate(targets.items()):
            def writer(*a, _target=target, **kw):
                with open(_target, "w") as f:
                    f.write("x")
                _target.unlink()
                return real(*a, **kw)

            with mock.patch.object(api_aoi.aoi_surface, "numbers", side_effect=writer), watching() as writes:
                self.live.get(self.g + f"aoi/imported?t0={123 + i}&t1=4567")                 # (a stretch nobody asked for yet: the answer is not in memory)
            self.assertTrue(any(w[1] == str(target)[:150] for w in writes), f"a write to {where} was not noticed: {writes}")

    def test_an_identifier_in_a_file_name_and_in_spare_columns_never_reaches_an_answer(self):
        rnd = random.Random(9)
        hexid = "".join(rnd.choice("0123456789abcdef") for _ in range(32))
        folder = W["layout"]["c"][0] / "surfaces"
        folder.mkdir()
        try:
            write_surface_files(folder, W["layout"]["c"][1], hexname=hexid)
            write_csv(folder / f"{hexid[:16]}.csv", ["a", "b"], [])
            (folder / "gaze_positions_on_surface_Shop.csv").write_bytes(b"\x00\x01")
            body = self.live.get(f"api/rec/{W['rid_c']}/aoi").body + self.live.get(f"api/rec/{W['rid_c']}/aoi/imported").body
            text = body.decode("utf-8")
            self.assertNotIn(hexid[:8], text)
            for secret in (SECRET_SECTION, SECRET_RECORDING, *W["layout"]["c"][1]["secrets"]):
                self.assertNotIn(secret, text)
            d = json.loads(self.live.get(f"api/rec/{W['rid_c']}/aoi").body)
            self.assertEqual([s["label"] for s in d["imported"]["surfaces"]], ["Surface 1"])
            self.assertEqual(len(d["imported"]["notes"]), 2)
            self.assertEqual(contract_aoi.check_no_identifiers(text, rid=W["rid_c"], secrets=W["layout"]["c"][1]["secrets"]), [])
            self.assertEqual(cs.check_imported_wording(json.loads(self.live.get(f"api/rec/{W['rid_c']}/aoi/imported").body), extra=d["imported"]["notes"]), [])
        finally:
            for p in folder.iterdir():
                p.unlink()
            folder.rmdir()

    def test_a_table_that_cannot_be_read_is_told_and_the_good_one_still_counts(self):
        folder = W["layout"]["c"][0] / "surfaces"
        folder.mkdir()
        try:
            exp = W["layout"]["c"][1]
            write_surface_files(folder, exp)
            (folder / "fixations.csv").write_bytes((",".join(["recording id", "fixation id", F_TIME, F_X, F_Y, F_FLAG]) + "\r\n1,1,5,\xe4,0.5,true\r\n").encode("latin-1"))
            a = json.loads(self.live.get(f"api/rec/{W['rid_c']}/aoi/imported").body)
            self.assertEqual(cs.check_imported_answer(a), [])
            self.assertEqual([s["tables"] for s in a["surfaces"]], [["gaze"]])
            self.assertIn('The file "fixations" was left out: it is not UTF-8 text. Save it again as CSV UTF-8 and try again.', a["notes"])
        finally:
            for p in folder.iterdir():
                p.unlink()
            folder.rmdir()


# ---------------------------------------------------------------------------------------------------------------------------------
# 7. the wording of every sentence the module can produce, and the page
# ---------------------------------------------------------------------------------------------------------------------------------
class Wording(unittest.TestCase):
    def test_every_sentence_passes_the_banned_word_and_hedge_lint(self):
        sentences = [aoi_surface.MADE_UP_NOTE, aoi_surface.MAPPING_NOTE, aoi_surface.NOT_COUNTED_NOTE, api_aoi.NOTHING_TEXT, *aoi_surface.DEFINITIONS.values(), *aoi_surface.HOW_COMPUTED.values(),
                     aoi_surface.UNREADABLE_NOTE.format(name="Shop"), aoi_surface.UNREADABLE_SURFACE_NOTE.format(name="Surface 1")]
        session, joined, scan = tiny_join()
        for window in ((0.0, 1000.0), (45.0, 95.0), (200.0, 300.0), (5000.0, 6000.0)):
            sentences += aoi_surface.numbers(session, joined, *window)["notes"]
        for kind in ("gaze", "fixations"):
            f = Folder()
            write_csv(f.make() / "t.csv", [c for c in (GAZE_HEAD if kind == "gaze" else FIX_HEAD) if c != (G_Y if kind == "gaze" else F_FLAG)], [])
            (f.dir / "b.csv").write_bytes(b"\x00")
            (f.dir / "c.csv").write_bytes(b"")
            (f.dir / "d.csv").write_bytes(b"\xff\xfe")
            write_csv(f.dir / "e.csv", GAZE_HEAD + [F_FLAG], [])
            write_csv(f.dir / "f.csv", ["x", "y"], [])
            sentences += f.scan().notes
            f.close()
        self.assertGreater(len(sentences), 25)
        self.assertEqual(contract.check_banned_words(sentences, where="surface sentences"), [])
        self.assertEqual(contract.check_hedged(sentences, where="surface sentences"), [])
        self.assertEqual([s for s in sentences if contract_aoi.LOOKED_AT_RE.search(s)], [])
        # every standing sentence says that it is a reading and not a fact, and the made-up one says it all
        self.assertTrue(contract.has_hedge(aoi_surface.MADE_UP_NOTE) and "made-up files only" in aoi_surface.MADE_UP_NOTE and "not yet seen a real export" in aoi_surface.MADE_UP_NOTE)
        self.assertIn("assumed", aoi_surface.MADE_UP_NOTE)                                  # the names are an assumption, not something read from a documentation page we checked

    def test_the_fixed_sentences_of_the_page_pass_the_lint_too(self):
        js = (ROOT / "gazewake" / "web" / "js" / "aoi.js").read_text(encoding="utf-8")
        found = {k: re.search(rf'\b{k}: "((?:[^"\\]|\\.)*)"', js).group(1) for k in ("importedTitle", "importedLead", "importedNone")}
        self.assertEqual(found["importedTitle"], "Imported areas")
        self.assertGreater(len(found["importedLead"]), 60)
        texts = list(found.values())
        self.assertEqual(contract.check_banned_words(texts, where="page sentences") + contract.check_hedged(texts, where="page sentences"), [])
        self.assertEqual([t for t in texts if re.search(r"(?i)\b(looked|looking at|look at|hit rate|attention|watched|stared|saw)\b", t)], [])

    def test_the_lint_bites_on_a_planted_sentence(self):
        bad = ["The surface shows how stressed the wearer felt.", "Gaze on the poster means the person was interested."]
        self.assertNotEqual(contract.check_banned_words(bad, where="x") + contract.check_hedged(bad, where="x"), [])

    def test_the_names_of_the_fields_in_python_and_in_the_page_agree(self):
        js = (ROOT / "gazewake" / "web" / "js" / "aoi.js").read_text(encoding="utf-8")
        block = re.search(r"export const MEASURES = \[(.*?)\n\];", js, re.S).group(1)
        keys = re.findall(r'key: "([a-z_]+)"', block)
        self.assertEqual(["stretches_in_view"] + [k for k in keys if k != "keyframes"], cs.FIELDS)
        self.assertEqual(list(aoi_surface.FIELDS), cs.FIELDS)
        self.assertEqual(list(aoi_surface.DEFINITIONS), cs.FIELDS)
        self.assertEqual(list(aoi_surface.HOW_COMPUTED), cs.HOW_KEYS)
        cases = (ROOT / "gazewake" / "web" / "selftest" / "aoi_tab_cases.js").read_text(encoding="utf-8")
        listed = re.search(r"const IMPORTED_FIELDS = \[(.*?)\];", cases, re.S).group(1)
        self.assertEqual(re.findall(r'"([a-z_]+)"', listed), cs.FIELDS)
        self.assertRegex((ROOT / "gazewake" / "web" / "js" / "api.js").read_text(encoding="utf-8"), r'imported: "the imported areas"')

    def test_the_standing_sentences_of_the_page_cases_are_those_of_the_server(self):
        cases = (ROOT / "gazewake" / "web" / "selftest" / "aoi_tab_cases.js").read_text(encoding="utf-8")
        for sentence in (aoi_surface.NOT_COUNTED_NOTE, aoi_surface.MAPPING_NOTE, aoi_surface.MADE_UP_NOTE):
            self.assertIn(sentence, cases)


if __name__ == "__main__":
    unittest.main()
