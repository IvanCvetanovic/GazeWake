"""The routes of the Statistics tab (gazewake/api_stats.py, api_stats_compare.py) on a REAL in-process server. Two worlds, synthetic data only:

  * A: real synthetic exports (tests/synthetic.py): four recordings in the study layout (P01 twice, P02, P03), a database for the first (wristband signals), marks on the
    timeline, areas of interest. Used for the descriptive numbers (pinned against the Metrics tab and against what the generator wrote), the downloads, the cap of 200
    stretches, the identifiers, "nothing is written", and the failure of a module.
  * B: fake sessions whose per-walk numbers the test chooses (metrics.compute is replaced by a function of the recording and the stretch), so that the comparison can be
    checked against numbers worked out by hand or by an independent oracle (tests/stats_oracle.py), including the worst-case request, the gates, the warnings about one
    person's walks and the isolation of failures.

Expected values are written out (with the arithmetic in a comment) or come from the generator's own truth or from the oracle; the numbers of the code under test are never
used to judge it.   Run:  python -I -B -X utf8 tests/test_stats_routes.py"""
import builtins
import csv
import hashlib
import http.client
import io
import itertools
import json
import math
import os
import re
import secrets
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_stats as cs  # noqa: E402
import stats_oracle  # noqa: E402
import synthetic  # noqa: E402
from gazewake import annotations, api_stats, api_stats_compare, features, library, metrics, routes, server, stats, tidy  # noqa: E402
from gazewake.session import Session  # noqa: E402

S = {}                                                # world A, filled by setUpModule
START_NS = 1_786_000_000 * 1_000_000_000              # synthetic-ok (a made-up start of the fake recordings: a whole second)
HEDGE_EXEMPT = ()       # nothing is exempt: the sentences that say which way a difference runs are worded without a cue word (stats.PAIRS_MEANING_SENTENCE)


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)


class Live:
    """A running server over library entries (the real session factory unless `session_factory` is given)."""

    def __init__(self, entries, ann_dir: Path, **kw):
        self.entries = list(entries)
        self.srv = server.GazeWakeServer(self.entries, annotations_dir=ann_dir, **kw)
        self.srv.start_in_thread()
        self.port, self.base = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"
        self.rids = [e.rid for e in self.entries]

    def call(self, method: str, rel: str, body=None, headers=None) -> Reply:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=300)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + rel, body=body, headers=h)
        r = c.getresponse()
        out = Reply(r.status, r.read(), dict(r.getheaders()))
        c.close()
        return out

    def get(self, rel: str) -> Reply:
        return self.call("GET", rel)

    def send(self, method, rel, obj=None, raw=None, headers=None) -> Reply:
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps(obj, separators=(",", ":"))
        return self.call(method, rel, body=body, headers=h)

    def put(self, rel, obj=None, **kw):
        return self.send("PUT", rel, obj, **kw)

    def post(self, rel, obj=None, **kw):
        return self.send("POST", rel, obj, **kw)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def long_rows(data: bytes, style="csv"):
    rows = list(csv.reader(io.StringIO(data[3:].decode("utf-8"), newline=""), delimiter=tidy.STYLE_INFO[style]["delimiter"]))
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def number(cell: str, style="csv"):
    return None if cell == "" else float(cell.replace(",", ".") if style == "excel_de" else cell)


def gate(test: unittest.TestCase, reply: Reply, code: str | None = None):
    """A refusal is a 400 {error, code} with a sentence of its own (docs/INTERFACES.md section 9)."""
    contract.assert_ok(contract.check_gate_response(reply))
    test.assertEqual(reply.status, 400, reply.body[:200])
    if code:
        test.assertEqual(reply.json()["code"], code)
    test.assertNotRegex(reply.body.decode("utf-8"), r"[0-9a-f]{16}")


# =====================================================================================================================
# world A
# =====================================================================================================================
def rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def build_world():
    tmp = tempfile.TemporaryDirectory(prefix="gw stats routes ")
    root = Path(tmp.name)
    S["tmp"], S["root"] = tmp, root
    layout = [("270720", "P01", 1, 60), ("270721", "P01", 2, 40), ("270720", "P02", 3, 40), ("270721", "P03", 4, 40)]
    S["exps"] = []
    for day, p, seed, seconds in layout:
        folder = root / "SampleWalks" / day / p / "eyetracker"
        folder.mkdir(parents=True)
        S["exps"].append(synthetic.build_export_zip(folder / "export.zip", seconds=seconds, deflate=False, blink_cells="keep", seed=seed))
    db = synthetic.build_urban_heat_db(root / "urban_heat.sqlite", export=S["exps"][0])
    entries = list(library.scan(str(root / "SampleWalks"), db_path=str(root / "urban_heat.sqlite")))
    S["live"] = live = Live(entries, root / "notes")
    S["rids"] = live.rids
    S["db"] = db
    assert [e.label for e in entries] == ["P01 - 20 Jul 2027", "P01 - 21 Jul 2027", "P02 - 20 Jul 2027", "P03 - 21 Jul 2027"], [e.label for e in entries]
    probe = Session.open(str(entries[0].zip_path), tz="UTC")
    S["W"], S["H"] = probe.neon.gaze().width_px, probe.neon.gaze().height_px


def setUpModule():
    build_world()
    live, a, b = S["live"], S["rids"][0], S["rids"][1]
    mark = lambda i, t0, t1, label: {"id": f"n{i}", "lane": "Annotation", "label": label, "t0_ms": t0, "t1_ms": t1, "note": ""}      # noqa: E731
    items = [mark(1, 10000.0, None, "=1+1 crossing"), mark(2, 20000.0, 30000.0, "park"), mark(3, 35000.0, 40000.0, "Park "), mark(4, 42000.0, 45000.0, "parks"),
             mark(5, 900000.0, 910000.0, "park")]
    r = live.put(f"api/rec/{a}/annotations", {"revision": 0, "items": items})
    assert r.status == 200, r.body
    many = [mark(i, 100.0 * i, None, f"mark {i}") for i in range(250)]
    r = live.put(f"api/rec/{b}/annotations", {"revision": 0, "items": many})
    assert r.status == 200, r.body
    W, H = S["W"], S["H"]
    area = lambda aid, label, pts, t1: {"id": aid, "label": label, "keyframes": [{"t_ms": 0.0, "gap_after": False, "points": pts},             # noqa: E731
                                                                              {"t_ms": t1, "gap_after": False, "points": pts}]}
    T = S["exps"][0]["duration_ns"] / 1e6
    areas = [area("wide0001", "Wide band", rect(0.1 * W, 0.4 * H - 60, 0.9 * W, 0.4 * H + 60), T), area("left0002", "Left, \"half\"", rect(0.0, 0.0, 0.5 * W, float(H)), T)]
    r = live.put(f"api/rec/{a}/aoi", {"revision": None, "scene_px": [W, H], "areas": areas})
    assert r.status == 200, r.body


def tearDownModule():
    S["live"].close()
    S["tmp"].cleanup()


class WriteRecorder:
    """Records every attempt, in ANY thread (the server runs in one), to open a file for writing, to make or remove a folder or a file, to move one, or to make a temporary
    one, while it is active. The calls go on to the real functions. `writes` is empty when nothing was written anywhere (not only: nothing in a folder that a test looks at)."""
    MODES = set("wax+")
    FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

    def __init__(self):
        self.writes, self.patches = [], []

    def _wrap_open(self, real, label):
        def opened(file, mode="r", *args, **kwargs):
            if isinstance(mode, str) and set(mode) & self.MODES:
                self.writes.append((label, str(file), mode))
            return real(file, mode, *args, **kwargs)
        return opened

    def _wrap_path(self, real, label):
        def called(path, *args, **kwargs):
            self.writes.append((label, str(path), ""))
            return real(path, *args, **kwargs)
        return called

    def __enter__(self):
        real_os_open = os.open

        def os_open(path, flags, *args, **kwargs):
            if flags & self.FLAGS:
                self.writes.append(("os.open", str(path), flags))
            return real_os_open(path, flags, *args, **kwargs)
        self.patches = [mock.patch.object(builtins, "open", self._wrap_open(builtins.open, "open")), mock.patch.object(io, "open", self._wrap_open(io.open, "io.open")),
                        mock.patch.object(os, "open", os_open)]
        for name in ("mkdir", "rmdir", "remove", "unlink", "rename", "replace"):
            self.patches.append(mock.patch.object(os, name, self._wrap_path(getattr(os, name), "os." + name)))
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        return False


class RealWorld(unittest.TestCase):
    live: Live

    @classmethod
    def setUpClass(cls):
        cls.live, cls.rids = S["live"], S["rids"]

    def metrics_json(self, rid, query=""):
        r = self.live.get(f"api/rec/{rid}/metrics" + (f"?{query}" if query else ""))
        self.assertEqual(r.status, 200, r.body)
        return r.json()

    def stats_json(self, rid, query=""):
        r = self.live.get(f"api/rec/{rid}/stats" + (f"?{query}" if query else ""))
        self.assertEqual(r.status, 200, r.body)
        return r.json()


class Registration(RealWorld):
    def test_the_feature_is_built_in_announced_and_loaded_from_one_module(self):
        for rid in self.rids:
            self.assertIn("stats", self.live.get(f"api/rec/{rid}/session").json()["features"])
        self.assertIn("stats", routes.FEATURES)
        self.assertIn("gazewake.api_stats", features.FEATURE_MODULES)
        self.assertNotIn("stats", features.OPTIONAL_FEATURES)
        self.assertNotIn("gazewake.api_stats", [m for v in features.OPTIONAL_FEATURE_MODULES.values() for m in ((v,) if isinstance(v, str) else v)])
        for name in ("POST api/stats/compare", "GET api/stats/variables", "GET api/stats/labels", "GET api/stats/tidy_long.csv", "GET api/stats/bundle.zip"):
            method, rest = name.split(" ")
            self.assertIn(method, routes.methods_for(rest), name)
        self.assertEqual(routes.methods_for("api/stats/compare"), ("POST",))

    def test_a_module_that_cannot_be_imported_costs_one_plain_line_and_nothing_else(self):
        script = r"""
import json, sys, http.client
from pathlib import Path
sys.path.insert(0, %r); sys.path.insert(0, %r)
sys.modules[%r] = None
import synthetic
from gazewake import library, server, routes
d = Path(%r); d.mkdir(parents=True, exist_ok=True)
synthetic.build_export_zip(d / "export.zip", seconds=20, deflate=False)
entries = [library.make_entry(str(d / "export.zip"), label="R")]
srv = server.GazeWakeServer(entries, annotations_dir=d / "notes"); srv.start_in_thread()
port, base, rid = srv.server_address[1], "/t/%%s/" %% srv.token, entries[0].rid
def get(rel):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("GET", base + rel, headers={"Host": "127.0.0.1:%%d" %% port}); r = c.getresponse(); data = r.read(); c.close()
    return r.status, data
out = {"features": sorted(routes.FEATURES), "session": json.loads(get("api/rec/%%s/session" %% rid)[1])["features"]}
for what in ("stats", "export/tidy_long.csv", "export/bundle.zip", "metrics"):
    out[what] = get("api/rec/%%s/%%s" %% (rid, what))[0]
for what in ("variables", "tidy_long.csv", "labels"):
    out["all " + what] = get("api/stats/" + what)[0]
print(json.dumps(out))
srv.shutdown(); srv.server_close()
"""
        for blocked in ("gazewake.tidy", "gazewake.api_stats_compare"):
            with self.subTest(blocked=blocked):
                work = Path(S["tmp"].name) / ("broken " + blocked.rsplit(".", 1)[-1])
                code = script % (str(ROOT), str(ROOT / "tests"), blocked, str(work))
                env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k != "GAZEWAKE_FEATURES"}
                env["GAZEWAKE_HOME"] = str(Path(S["tmp"].name) / "home")
                run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL, timeout=120)
                self.assertEqual(run.returncode, 0, run.stderr)
                lines = [line for line in run.stderr.splitlines() if line.strip()]
                self.assertEqual(len(lines), 1, run.stderr)
                self.assertRegex(lines[0], r"^GazeWake: the feature 'api_stats' could not be loaded \((ImportError|ModuleNotFoundError)\); the rest works\.$")
                out = json.loads(run.stdout.strip().splitlines()[-1])
                self.assertNotIn("stats", out["features"])                                # no feature name, so no tab ...
                self.assertNotIn("stats", out["session"])
                self.assertEqual([out[k] for k in ("stats", "export/tidy_long.csv", "export/bundle.zip", "all variables", "all tidy_long.csv", "all labels")], [404] * 6)   # ... no route
                self.assertEqual(out["metrics"], 200)                                      # the rest of the program works


class DescriptiveNumbers(RealWorld):
    def test_the_answer_has_the_shape_of_the_contract(self):
        for rid in self.rids:
            contract.assert_ok(cs.check_stats(self.stats_json(rid)))
        contract.assert_ok(cs.check_stats(self.stats_json(self.rids[0], "t0=5000&t1=47000")))

    def test_n_mean_coverage_and_extremes_are_those_of_the_metrics_tab_for_the_same_stretch(self):
        """Step tracks with partly covered minutes (the weighted mean) and a missing value: the Statistics tab shows the Metrics tab's own numbers."""
        rid = self.rids[0]
        checked = 0
        for query in ("", "t0=5000&t1=47000", "t0=0&t1=60000", "t0=61000&t1=119000", "t0=-5000&t1=1000000000", "t0=20000&t1=20100", "t0=30500&t1=31500"):
            m, s = self.metrics_json(rid, query), self.stats_json(rid, query)
            self.assertEqual(m["window"], s["window"], query)
            self.assertEqual([x["id"] for x in m["signals"]], [x["id"] for x in s["signals"]])
            for a, b in zip(m["signals"], s["signals"]):
                self.assertEqual((a["n"], a["mean"], a["coverage_fraction"], a["min"], a["max"], a["first"], a["last"]),
                                 (b["n"], b["mean"], b["coverage"], b["min"], b["max"], b["first"], b["last"]), (query, a["id"]))
                if b["n"] > 1:
                    self.assertIsNotNone(b["sd"], (query, a["id"]))
                    self.assertLessEqual(b["q1"], b["median"] + 1e-12)
                    self.assertLessEqual(b["median"], b["q3"] + 1e-12)
                elif b["n"] == 1:
                    self.assertIsNone(b["sd"])
                    for k in ("median", "q1", "q3"):
                        self.assertAlmostEqual(b[k], b["mean"], places=9)                                 # the one value (the weighted mean of one value may differ by an ulp)
                checked += 1
        self.assertGreater(checked, 100)
        partial = {x["id"]: x for x in self.stats_json(rid, "t0=5000&t1=47000")["signals"]}
        self.assertEqual(partial["emp_hr_bpm"]["missing"], 1)                                # the generator leaves minutes 3, 4 and 11 of the heart rate empty
        self.assertTrue(partial["emp_hr_bpm"]["mean_weighted_by_time"])

    def test_the_eye_and_route_numbers_are_those_of_the_metrics_tab(self):
        rid = self.rids[0]
        m, s = self.metrics_json(rid, "t0=5000&t1=47000"), self.stats_json(rid, "t0=5000&t1=47000")
        by = {n["name"]: n["value"] for n in s["numbers"]}
        for name, path in (("gaze_samples", ("eye", "gaze_samples")), ("fixation_count", ("eye", "fixations", "count")), ("fixations_per_min", ("eye", "fixations", "per_minute")),
                           ("blink_count", ("eye", "blinks", "count")), ("pupil_left_mm", ("eye", "pupil_mm", "left")), ("route_distance_m", ("route", "distance_m")),
                           ("saccade_mean_amplitude_deg", ("eye", "saccades", "mean_amplitude_deg"))):
            v = m
            for k in path:
                v = v[k]
            self.assertEqual(by[name], v, name)

    def test_the_recording_row_agrees_with_what_the_generator_wrote(self):
        """fixation_count of the whole recording = the fixations in the generator's list (all start inside the recording)."""
        exp = S["exps"][0]
        rows = long_rows(self.live.get(f"api/rec/{self.rids[0]}/export/tidy_long.csv").body)
        rec = {r["variable"]: r["value"] for r in rows if r["segment_id"] == "recording" and not r["area_no"]}
        self.assertEqual(number(rec["fixation_count"]), len(exp["fixations"]))
        self.assertEqual(number(rec["blink_count"]), len(exp["blinks"]))
        self.assertEqual(number(rec["saccade_count"]), len(exp["saccades"]))
        self.assertEqual(number(rec["gaze_samples"]), len(exp["gaze_ns"]))
        worn = sum(1 for w in exp["gaze_worn"] if w)
        self.assertAlmostEqual(number(rec["worn_fraction"]), worn / len(exp["gaze_ns"]), places=12)
        minutes = exp["duration_ns"] / 1e9 / 60.0
        self.assertAlmostEqual(number(rec["fixations_per_min"]), len(exp["fixations"]) / minutes, places=9)

    def test_the_wide_rows_agree_with_segments_csv_cell_for_cell(self):
        rid = self.rids[0]
        seg = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{rid}/export/segments.csv").body[3:].decode("utf-8"), newline="")))
        seg = {r[0]: dict(zip(seg[0], r)) for r in seg[1:]}
        wide = long_rows(self.live.get(f"api/rec/{rid}/export/walks_wide.csv").body)
        self.assertEqual(set(seg), {w["segment_id"] for w in wide})
        compared = 0
        for w in wide:
            ref = seg[w["segment_id"]]
            for name in cs.FIXED_NAMES:
                a, b = number(w[name]), number(ref[name])
                if a is None or b is None:
                    self.assertEqual((a, b), (None, None), (w["segment_id"], name))
                else:
                    self.assertLessEqual(abs(a - b), 5.1e-7, (w["segment_id"], name, a, b))            # segments.csv rounds to six decimals
                    compared += 1
            if w["emp_hr_bpm_mean"] and ref["emp_hr_bpm_mean"]:
                self.assertAlmostEqual(number(w["emp_hr_bpm_mean"]), number(ref["emp_hr_bpm_mean"]), places=5)
        self.assertGreater(compared, 60)

    def test_a_stretch_that_ends_before_it_starts_is_a_plain_400(self):
        gate(self, self.live.get(f"api/rec/{self.rids[0]}/stats?t0=5000&t1=1000"), "bad_stretch")
        gate(self, self.live.get(f"api/rec/{self.rids[0]}/stats?t0=abc&t1=1000"), "bad_value")
        self.assertEqual(self.live.get("api/rec/0123456789abcdef/stats").status, 404)         # an unknown recording is the ordinary 404

    def test_the_segment_list_is_the_one_of_segments_csv_and_notes_are_plain(self):
        s = self.stats_json(self.rids[0])
        self.assertEqual([r["segment_id"] for r in s["segments"]["rows"]], ["recording", "walk", "annotation:n1", "annotation:n2", "annotation:n3", "annotation:n4", "annotation:n5"])
        self.assertEqual(s["segments"]["rows"][2]["flag"], "point_mark_5s")
        self.assertEqual(s["segments"]["rows"][6]["flag"], "outside_recording")
        self.assertEqual((s["segments"]["total"], s["segments"]["left_out"]), (7, 0))
        contract.assert_ok(cs.check_stats_wording(s["notes"], hedge_exempt=HEDGE_EXEMPT))
        self.assertTrue(any("not independent" in n for n in s["notes"]))


class Areas(RealWorld):
    def test_area_numbers_are_in_the_long_file_and_the_stats_answer_and_equal_the_areas_tab(self):
        rid = self.rids[0]
        t0, t1 = 5000.0, 47000.0
        tab = self.live.get(f"api/rec/{rid}/aoi/metrics?t0={t0}&t1={t1}").json()
        s = self.stats_json(rid, f"t0={t0}&t1={t1}")
        self.assertEqual([a["label"] for a in s["areas"]], ["Wide band", "Left, \"half\""])
        for got, ref in zip(s["areas"], tab["areas"]):
            self.assertEqual(got["values"], {f: ref[f] for f in cs.AOI_FIELDS})
        long = long_rows(self.live.get(f"api/rec/{rid}/export/tidy_long.csv").body)
        aoi_rows = [r for r in long if r["variable"].startswith("aoi_")]
        self.assertEqual(len(aoi_rows), 7 * 2 * 14)                                       # seven stretches, two areas, fourteen numbers
        self.assertEqual({r["area"] for r in aoi_rows}, {"Wide band", "Left, \"half\""})
        walk = {(r["area_no"], r["variable"]): number(r["value"]) for r in aoi_rows if r["segment_id"] == "walk"}
        w = self.live.get(f"api/rec/{rid}/aoi/metrics").json()                           # the default stretch: the counted walk
        for n, area in enumerate(w["areas"], 1):
            for f in cs.AOI_FIELDS:
                self.assertEqual(walk[(str(n), "aoi_" + f)], area[f], (n, f))
        # a walk with no areas has no area rows, and the wide file never has them
        other = long_rows(self.live.get(f"api/rec/{self.rids[2]}/export/tidy_long.csv").body)
        self.assertFalse([r for r in other if r["variable"].startswith("aoi_")])
        for rid_ in self.rids:
            self.assertFalse([c for c in next(csv.reader(io.StringIO(self.live.get(f"api/rec/{rid_}/export/walks_wide.csv").body[3:].decode("utf-8"), newline=""))) if c.startswith("aoi_")])
        self.assertEqual(self.stats_json(self.rids[2])["areas"], [])

    def test_the_codebook_has_a_row_for_the_area_variables_only_when_areas_exist(self):
        with_areas = [r["name"] for r in long_rows(self.live.get(f"api/rec/{self.rids[0]}/export/codebook.csv").body)]
        without = [r["name"] for r in long_rows(self.live.get(f"api/rec/{self.rids[2]}/export/codebook.csv").body)]
        self.assertEqual([n for n in with_areas if n.startswith("aoi_")], ["aoi_" + f for f in cs.AOI_FIELDS])
        self.assertFalse([n for n in without if n.startswith("aoi_")])


class Downloads(RealWorld):
    def test_every_file_of_every_walk_passes_the_contract_in_both_styles(self):
        for style in ("csv", "excel_de"):
            for rid in self.rids:
                files = {w: self.live.get(f"api/rec/{rid}/export/{w}?style={style}") for w in ("tidy_long.csv", "walks_wide.csv", "codebook.csv", "bundle.zip")}
                self.assertEqual({r.status for r in files.values()}, {200})
                contract.assert_ok(cs.check_tables(files["tidy_long.csv"].body, files["walks_wide.csv"].body, files["codebook.csv"].body, style))
                contract.assert_ok(cs.check_bundle(files["bundle.zip"].body))
                self.assertTrue(files["tidy_long.csv"].headers["content-type"].startswith("text/csv"))
                self.assertIn("attachment", files["tidy_long.csv"].headers["content-disposition"])
                self.assertEqual(files["bundle.zip"].headers["content-type"], "application/zip")
            allw = {w: self.live.get(f"api/stats/{w}?style={style}") for w in ("tidy_long.csv", "walks_wide.csv", "codebook.csv", "bundle.zip")}
            self.assertEqual({r.status for r in allw.values()}, {200})
            contract.assert_ok(cs.check_tables(allw["tidy_long.csv"].body, allw["walks_wide.csv"].body, allw["codebook.csv"].body, style))
            contract.assert_ok(cs.check_bundle(allw["bundle.zip"].body))

    def test_the_stable_key_is_the_notes_file_key_and_the_walk_number_is_the_library_position(self):
        rows = long_rows(self.live.get("api/stats/walks_wide.csv").body)
        by_no = {}
        for r in rows:
            by_no.setdefault(r["walk_no"], set()).add(r["walk_key"])
        self.assertEqual(sorted(by_no), ["1", "2", "3", "4"])
        for n, exp in enumerate(S["exps"], 1):
            key = hashlib.sha256(exp["recording_id"].encode("utf-8")).hexdigest()[:16]                    # the rule of annotations.store_key, written out again
            self.assertEqual(by_no[str(n)], {key})
            self.assertTrue((Path(S["root"]) / "notes" / f"annotations_{key}.json").exists() or n > 2)
        one = long_rows(self.live.get(f"api/rec/{self.rids[2]}/export/walks_wide.csv").body)
        self.assertEqual({r["walk_no"] for r in one}, {"3"})                                              # a single walk keeps its place in the library

    def test_the_cap_of_200_stretches_is_stated_in_the_file_and_the_first_stretches_are_kept(self):
        rid = self.rids[1]                                                                                # 250 marks + the recording + the walk = 252
        long = long_rows(self.live.get(f"api/rec/{rid}/export/tidy_long.csv").body)
        ids = []
        for r in long:
            if r["segment_id"] not in ids:
                ids.append(r["segment_id"])
        self.assertEqual(len(ids), 200)
        self.assertEqual(ids[:3], ["recording", "walk", "annotation:n0"])
        self.assertEqual(ids[-1], "annotation:n197")                                                      # the first 198 marks by start time (mark i starts at i x 100 ms)
        left = [r for r in long if r["variable"] == "segments_left_out"]
        self.assertEqual([(r["segment_id"], r["value"]) for r in left], [("recording", "52")])
        s = self.stats_json(rid)
        self.assertEqual(s["segments"], dict(s["segments"], max=200, total=252, shown=200, left_out=52))
        zf = zipfile.ZipFile(io.BytesIO(self.live.get(f"api/rec/{rid}/export/bundle.zip").body))
        self.assertIn("At most 200 stretches per walk", zf.read("README.txt").decode("utf-8"))
        self.assertIn("together 52 in this export", zf.read("README.txt").decode("utf-8"))
        wide = long_rows(self.live.get(f"api/rec/{rid}/export/walks_wide.csv").body)
        self.assertEqual((len(wide), wide[0]["segments_left_out"], {w["segments_left_out"] for w in wide[1:]}), (200, "52", {""}))

    def test_without_names_and_clock_times_only_empties_the_name_and_the_clock_time(self):
        rid = self.rids[0]
        plain = long_rows(self.live.get(f"api/rec/{rid}/export/tidy_long.csv").body)
        masked = long_rows(self.live.get(f"api/rec/{rid}/export/tidy_long.csv?without_names=1").body)
        self.assertEqual(len(plain), len(masked))
        self.assertEqual({r["walk_label"] for r in plain}, {"P01 - 20 Jul 2027"})
        for a, b in zip(plain, masked):
            self.assertEqual((b["walk_label"], b["start_local"]), ("", ""))
            self.assertEqual({k: v for k, v in a.items() if k not in ("walk_label", "start_local", "segment_id")}, {k: v for k, v in b.items() if k not in ("walk_label", "start_local", "segment_id")})
        self.assertTrue(any(r["start_local"] for r in plain))
        # the id of a mark (here n1 ... n5: the page makes ids that hold the moment of typing) is a rank in the file made without names; the recording and the walk keep theirs
        marks = list(dict.fromkeys(r["segment_id"] for r in plain if r["segment_id"].startswith("annotation:")))
        self.assertEqual(marks, [f"annotation:n{i}" for i in range(1, 6)])
        self.assertEqual(list(dict.fromkeys(r["segment_id"] for r in masked if r["segment_id"].startswith("annotation:"))), [f"annotation:{i}" for i in range(1, 6)])
        self.assertEqual({(a["segment_id"], b["segment_id"]) for a, b in zip(plain, masked) if a["segment_id"] in ("recording", "walk")}, {("recording", "recording"), ("walk", "walk")})
        text = zipfile.ZipFile(io.BytesIO(self.live.get(f"api/rec/{rid}/export/bundle.zip?without_names=1").body)).read("README.txt").decode("utf-8")
        self.assertIn("made WITHOUT names and clock times", text)
        self.assertIn("leak risk", text)

    def test_a_text_cell_that_looks_like_a_formula_is_guarded_and_numbers_are_not(self):
        rows = long_rows(self.live.get(f"api/rec/{self.rids[0]}/export/tidy_long.csv").body)
        self.assertIn("'=1+1 crossing", {r["segment"] for r in rows})
        self.assertNotIn("=1+1 crossing", {r["segment"] for r in rows})
        self.assertFalse([r for r in rows if r["value"].startswith("'")])

    def test_the_groups_of_an_all_walks_file_follow_a_and_b(self):
        a, b = ",".join(self.rids[:2]), self.rids[3]
        rows = long_rows(self.live.get(f"api/stats/walks_wide.csv?a={a}&b={b}").body)
        self.assertEqual({(r["walk_no"], r["group"]) for r in rows}, {("1", "A"), ("2", "A"), ("4", "B")})
        none = long_rows(self.live.get("api/stats/walks_wide.csv").body)
        self.assertEqual({r["group"] for r in none}, {""})

    def test_the_gates_of_the_downloads_are_plain_400s(self):
        r0 = self.rids[0]
        gate(self, self.live.get(f"api/rec/{r0}/export/tidy_long.csv?style=tsv"), "bad_style")
        gate(self, self.live.get(f"api/rec/{r0}/export/tidy_long.csv?without_names=yes"), "bad_option")
        gate(self, self.live.get("api/stats/tidy_long.csv?style=xlsx"), "bad_style")
        gate(self, self.live.get("api/stats/tidy_long.csv?a=0123456789abcdef"), "unknown_walk")
        gate(self, self.live.get(f"api/stats/tidy_long.csv?a={r0}&b={r0}"), "walk_in_both_groups")
        gate(self, self.live.get(f"api/stats/tidy_long.csv?a={r0},{r0}"), "repeated_walk")
        self.assertEqual(self.live.get("api/rec/0123456789abcdef/export/tidy_long.csv").status, 404)
        self.assertEqual(self.live.call("POST", "api/stats/tidy_long.csv", body="{}", headers={"Content-Type": "application/json", "Origin": self.live.origin}).status, 405)
        head = self.live.call("HEAD", f"api/rec/{r0}/export/codebook.csv")
        self.assertEqual((head.status, head.body), (200, b""))

    def test_a_file_that_would_be_too_large_is_refused_with_a_plain_sentence(self):
        with mock.patch.object(api_stats, "MAX_ROWS", 100):
            gate(self, self.live.get("api/stats/tidy_long.csv"), "too_large")
            gate(self, self.live.get("api/stats/bundle.zip?style=excel_de"), "too_large")
            gate(self, self.live.get("api/stats/walks_wide.csv"), "too_large")
        self.assertEqual(self.live.get("api/stats/tidy_long.csv").status, 200)                 # the real limit is far above these four small walks
        self.assertEqual(api_stats.MAX_ROWS, 1_500_000)

    def test_nothing_in_any_answer_names_a_recording_a_person_or_a_place_on_the_disk(self):
        secrets_ = [s for exp in S["exps"] for s in exp["secrets"]]
        texts = []
        for rid in self.rids:
            for what in ("stats", "export/tidy_long.csv", "export/walks_wide.csv", "export/codebook.csv"):
                texts.append((what, self.live.get(f"api/rec/{rid}/{what}").body.decode("utf-8")))
            zf = zipfile.ZipFile(io.BytesIO(self.live.get(f"api/rec/{rid}/export/bundle.zip").body))
            texts += [(n, zf.read(n).decode("utf-8")) for n in zf.namelist()]
        for what in ("variables", "labels", "tidy_long.csv", "codebook.csv"):
            texts.append((what, self.live.get(f"api/stats/{what}").body.decode("utf-8")))
        zf = zipfile.ZipFile(io.BytesIO(self.live.get("api/stats/bundle.zip").body))
        texts += [(n, zf.read(n).decode("utf-8")) for n in zf.namelist()]
        walk = self.live.post("api/stats/compare", {"design": "groups", "groups": [self.rids[:2], self.rids[2:]], "variables": ["fixations_per_min", "signal:emp_hr_bpm"]})
        self.assertEqual(walk.status, 200, walk.body)
        texts.append(("compare", walk.body.decode("utf-8")))
        for what, text in texts:
            contract.assert_ok(cs.check_no_identifiers(text, rids=self.rids, secrets=secrets_, where=what))
        self.assertGreater(len(texts), 30)
        # the root of the temporary folder does not appear either
        self.assertFalse([w for w, t in texts if str(S["root"]) in t or S["root"].name in t])

    def test_nothing_is_written_to_disk_by_any_route(self):
        def snapshot():
            return sorted((str(p.relative_to(S["root"])), p.stat().st_size, p.stat().st_mtime_ns) for p in S["root"].rglob("*") if p.is_file())
        def everything():
            for rid in self.rids:
                for what in ("stats", "export/tidy_long.csv", "export/walks_wide.csv", "export/codebook.csv", "export/bundle.zip"):
                    self.assertEqual(self.live.get(f"api/rec/{rid}/{what}").status, 200)
            for what in ("variables", "labels", "tidy_long.csv", "walks_wide.csv", "codebook.csv", "bundle.zip"):
                self.assertEqual(self.live.get(f"api/stats/{what}").status, 200)
            self.assertEqual(self.live.get("api/stats/tidy_long.csv?without_names=1&style=excel_de&a=" + self.rids[0] + "&b=" + self.rids[1]).status, 200)
            self.assertEqual(self.live.post("api/stats/compare", {"design": "paired", "pairs": [[self.rids[0], self.rids[2]]], "variables": ["blinks_per_min"], "stretch": {"label": "park"},
                                                                  "style": "excel_de"}).status, 200)
            self.assertEqual(self.live.post("api/stats/compare", {"design": "groups", "groups": [self.rids[:2], self.rids[2:]], "variables": ["fixations_per_min", "signal:emp_hr_bpm"]}).status, 200)
        everything()                                                                                # (once without a recorder: the first call may open a recording and read it)
        before = snapshot()
        with WriteRecorder() as recorder:
            everything()
        self.assertEqual(recorder.writes, [], "a route wrote to the disk (anywhere: the temporary folder, the working folder, a download folder ...)")
        self.assertEqual(snapshot(), before)

    def test_the_recorder_sees_a_write_wherever_it_happens(self):
        """The test above is only worth something if the recorder can fail: each kind of write is noticed, in the main thread and in another thread."""
        import threading
        scratch = tempfile.TemporaryDirectory(prefix="gw recorder ")
        self.addCleanup(scratch.cleanup)
        target = Path(scratch.name) / "probe.tmp"
        actions = {
            "open w": lambda: open(target, "w").close(),
            "open ab": lambda: open(target, "ab").close(),
            "Path.write_bytes": lambda: target.write_bytes(b"x"),
            "os.open": lambda: os.close(os.open(str(target), os.O_WRONLY | os.O_CREAT)),
            "mkstemp": lambda: (lambda fd_path: (os.close(fd_path[0]), os.unlink(fd_path[1])))(tempfile.mkstemp(prefix="gw_probe_")),
            "mkdir": lambda: (target.mkdir(), target.rmdir()),
        }
        try:
            for name, action in actions.items():
                for in_thread in (False, True):
                    with WriteRecorder() as recorder:
                        if in_thread:
                            t = threading.Thread(target=action)
                            t.start()
                            t.join()
                        else:
                            action()
                    self.assertTrue(recorder.writes, (name, in_thread))
                    if target.exists():
                        target.unlink() if target.is_file() else target.rmdir()
            with WriteRecorder() as recorder:                                                       # reading is not writing
                open(__file__, "rb").close()
                os.close(os.open(__file__, os.O_RDONLY))
                Path(__file__).read_bytes()
            self.assertEqual(recorder.writes, [])
        finally:
            if target.exists():
                target.unlink() if target.is_file() else target.rmdir()


class NamesAndEmptyCells(unittest.TestCase):
    """A world of its own: P01 has an imported signals file that is named after a person; P02 has no table of blinks. Synthetic data only."""
    STEM = "Maria_Huber_wristband"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw stats names ")
        root = Path(cls.tmp.name)
        cls.exps = []
        for day, p, seed, faults in (("270720", "P01", 1, ()), ("270721", "P02", 2, ("no:blinks.csv",))):
            folder = root / "SampleWalks" / day / p / "eyetracker"
            folder.mkdir(parents=True)
            cls.exps.append(synthetic.build_export_zip(folder / "export.zip", seconds=30, deflate=False, blink_cells="keep", seed=seed, faults=faults))
            if p == "P01":
                (folder / "signals").mkdir()
                base_ms = int(cls.exps[0]["start_ns"] / 1e6)
                rows = ["unix_ms,Heart rate [bpm],Skin conductance [uS]"] + [f"{base_ms + i * 1000},{70 + i % 5},{0.5 + (i % 3) / 10}" for i in range(60)]
                (folder / "signals" / f"{cls.STEM}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        entries = list(library.scan(str(root / "SampleWalks")))
        assert entries[0].signals, "the signals folder was not found"
        cls.live = Live(entries, root / "notes")
        cls.rids = cls.live.rids
        mark = lambda i, label, t0, t1: {"id": f"amhx4k2n7c{i}q{i}w2e3", "lane": "Annotation", "label": label, "t0_ms": t0, "t1_ms": t1, "note": ""}      # noqa: E731
        for rid, items in ((cls.rids[0], [mark(1, "park", 5000.0, 9000.0), mark(2, "brief", 12000.0, 15000.0), mark(3, "shade", 20000.0, None)]),
                           (cls.rids[1], [mark(1, "brief", 5000.0, 8000.0), mark(2, "park", 10000.0, 20000.0)])):
            r = cls.live.put(f"api/rec/{rid}/annotations", {"revision": 0, "items": items})
            assert r.status == 200, r.body

    @classmethod
    def tearDownClass(cls):
        cls.live.close()
        cls.tmp.cleanup()

    def files(self, without_names, style="csv", scope="all"):
        """{file name: bytes} (the members of the zip counted as files too) for all walks or for the first walk."""
        base = "api/stats/" if scope == "all" else f"api/rec/{self.rids[0]}/export/"
        out = {}
        for what in ("tidy_long.csv", "walks_wide.csv", "codebook.csv", "bundle.zip"):
            r = self.live.get(f"{base}{what}?style={style}&without_names={int(without_names)}")
            self.assertEqual(r.status, 200, r.body[:200])
            out[what] = r.body
        zf = zipfile.ZipFile(io.BytesIO(out.pop("bundle.zip")))
        for name in zf.namelist():
            out["bundle/" + name] = zf.read(name)
        return out

    def test_no_file_name_of_an_imported_signals_file_reaches_a_file_made_without_names(self):
        for style in tidy.STYLES:
            for scope in ("all", "one"):
                for name, data in self.files(True, style, scope).items():
                    low = data.lower()
                    self.assertNotIn(b"maria", low, (style, scope, name))
                    self.assertNotIn(b"huber", low, (style, scope, name))
        files = self.files(True)
        book = long_rows(files["codebook.csv"])
        imported = [r for r in book if r["name"].startswith("imported_")]
        self.assertEqual(len(imported), 2 * len(tidy.SIGNAL_SUFFIXES))                               # two columns of the one file, twelve numbers each
        self.assertEqual({(r["group"], r["source"]) for r in imported}, {("Imported file 1", "imported file 1")})
        self.assertTrue(all(len(r["name"]) <= 32 and re.fullmatch(r"[a-z][a-z0-9_]*", r["name"]) for r in imported))
        self.assertIn("imported_1_", files["bundle/read_in_SPSS.sps"].decode("utf-8"))
        long = long_rows(files["tidy_long.csv"])
        self.assertTrue({r["variable"] for r in long} >= {r["name"] for r in imported})

    def test_with_the_names_the_files_hold_what_the_page_shows(self):
        files = self.files(False)
        self.assertIn(b"maria_huber", files["tidy_long.csv"].lower())
        book = long_rows(files["codebook.csv"])
        self.assertIn(f"Imported: {self.STEM}", {r["group"] for r in book})
        self.assertIn(f"imported: {self.STEM}", {r["source"] for r in book})
        readme = files["bundle/README.txt"].decode("utf-8")
        self.assertIn("name of an imported signals file is part of", readme)

    def test_the_same_signal_has_the_same_variable_names_in_every_walk_of_a_file_made_without_names(self):
        rows = long_rows(self.files(True)["tidy_long.csv"])
        mine = {r["variable"] for r in rows if r["walk_no"] == "1" and r["variable"].startswith("imported_")}
        other = {r["variable"] for r in rows if r["walk_no"] == "2" and r["variable"].startswith("imported_")}
        self.assertEqual(len(mine), 2 * len(tidy.SIGNAL_SUFFIXES))
        self.assertEqual(other, set())                                                               # P02 has no imported file: no variable of it, and no column of it filled
        # the heart-rate numbers are those of the imported file (made up here: 70, 71, 72, 73, 74 ...)
        mean = next(r for r in rows if r["walk_no"] == "1" and r["segment_id"] == "recording" and r["variable"].startswith("imported_1_heart") and r["variable"].endswith("_mean"))
        self.assertTrue(70.0 <= float(mean["value"]) <= 74.0, mean)

    def test_a_count_of_a_table_that_is_not_there_is_an_empty_cell_everywhere(self):
        rec = {1: self.metrics(self.rids[0]), 2: self.metrics(self.rids[1])}
        self.assertEqual(rec[2]["eye"]["blinks"]["count"], 0)                                          # the Metrics tab says 0 ... and, in its notes, why
        self.assertIn("This recording has no table of blinks, so none are counted.", rec[2]["notes"])
        self.assertGreater(rec[1]["eye"]["blinks"]["count"], 0)
        for style in tidy.STYLES:
            files = self.files(False, style)
            long = long_rows(files["tidy_long.csv"], style)
            wide = long_rows(files["walks_wide.csv"], style)
            def cell(walk, name, rows=long):
                if rows is wide:
                    return next(r[name] for r in rows if r["walk_no"] == walk and r["segment_id"] == "recording")
                return next(r["value"] for r in rows if r["walk_no"] == walk and r["segment_id"] == "recording" and r["variable"] == name)
            self.assertEqual(cell("2", "blink_count"), "")
            self.assertEqual(cell("2", "blink_count", wide), "")
            self.assertEqual(cell("1", "blink_count"), str(rec[1]["eye"]["blinks"]["count"]))
            self.assertEqual(cell("1", "blink_count", wide), str(rec[1]["eye"]["blinks"]["count"]))
            self.assertEqual(cell("2", "fixation_count"), str(rec[2]["eye"]["fixations"]["count"]))       # this table is there
            self.assertEqual(cell("2", "blinks_per_min"), "")
            for walk in ("1", "2"):                                                                  # no GPS route in these exports: no fixes, no distance
                self.assertEqual(cell(walk, "route_fixes"), "")
                self.assertEqual(cell(walk, "route_distance_m"), "")
        book = {r["name"]: r for r in long_rows(self.files(False)["codebook.csv"])}
        self.assertIn("no table of these events", book["blink_count"]["missing"])
        self.assertIn("no phone GPS route", book["route_fixes"]["missing"])

    def test_a_stretch_of_three_seconds_still_tells_a_missing_table_from_a_real_zero(self):
        """The mark 'brief' is 3 seconds long (no rate per minute is given for it by the Metrics tab). P02 has no table of blinks: empty. Its table of fixations is there, so its
        count (maybe 0) is a number."""
        rows = long_rows(self.files(False)["tidy_long.csv"])
        brief = [r for r in rows if r["walk_no"] == "2" and r["segment"] == "brief"]
        self.assertTrue(brief)
        by = {r["variable"]: r["value"] for r in brief}
        window = self.metrics(self.rids[1], "t0=5000&t1=8000")
        self.assertEqual(window["window"]["duration_s"], 3.0)
        self.assertIsNone(window["eye"]["blinks"]["per_minute"])
        self.assertEqual(by["blink_count"], "")
        self.assertEqual(by["fixation_count"], str(window["eye"]["fixations"]["count"]))
        # and a comparison does not pool the missing table as 'no events'
        d = self.live.post("api/stats/compare", {"design": "groups", "groups": [[self.rids[1]], [self.rids[0]]], "variables": ["blink_count", "fixation_count"], "stretch": {"label": "brief"}}).json()
        self.assertIsNone(d["variables"][0]["values"][0])                                           # P02: no table, so no value (a 0 would be a number)
        self.assertIsNotNone(d["variables"][0]["values"][1])
        self.assertIsNotNone(d["variables"][1]["values"][0])

    def test_the_ids_of_the_marks_hold_the_moment_of_typing_only_in_a_file_with_names(self):
        plain = self.files(False)["tidy_long.csv"].decode("utf-8")
        masked = self.files(True)["tidy_long.csv"].decode("utf-8")
        self.assertIn("amhx4k2n", plain)
        self.assertNotIn("amhx4k2n", masked)
        ids = [r["segment_id"] for r in long_rows(self.files(True)["tidy_long.csv"]) if r["walk_no"] == "1" and r["segment_id"].startswith("annotation:")]
        self.assertEqual(list(dict.fromkeys(ids)), ["annotation:1", "annotation:2", "annotation:3"])

    def test_a_walk_that_cannot_be_opened_has_an_empty_count_of_left_out_marks_and_the_codebook_says_so(self):
        row = tidy.Segment("recording", "Whole recording", "recording", None, None, "", None, "not_computed", {}, ())
        placeholder = tidy.Walk(3, "", "Gone", "", (), (row,), 0, ("could not be opened",))
        rows = long_rows(tidy.long_csv([placeholder]))
        left = next(r for r in rows if r["variable"] == "segments_left_out")
        self.assertEqual((left["value"], left["flag"]), ("", "not_computed"))
        book = {r["name"]: r for r in long_rows(tidy.codebook_csv(tidy.variables_for([placeholder])))}
        self.assertIn("could not be opened", book["segments_left_out"]["missing"])
        self.assertIn("Never empty on the row of the whole recording of a walk that was worked out", book["segments_left_out"]["missing"])

    def metrics(self, rid, query=""):
        r = self.live.get(f"api/rec/{rid}/metrics" + (f"?{query}" if query else ""))
        self.assertEqual(r.status, 200, r.body)
        return r.json()


class ValidatorsCanFail(RealWorld):
    """tests/contract_stats.py is only worth something if each validator, and each of its rules, can say no. Each test takes a GOOD document (made by the real server or by
    stats.py), shows that it passes, and breaks it in one way at a time."""

    @staticmethod
    def broken(doc, *path_and_value):
        """A deep copy of `doc` with the item at the path replaced (path = keys and indexes, the last argument is the new value; DELETE removes the key)."""
        import copy
        out = copy.deepcopy(doc)
        *path, value = path_and_value
        node = out
        for key in path[:-1]:
            node = node[key]
        if value is DELETE:
            del node[path[-1]]
        else:
            node[path[-1]] = value
        return out

    def each_breaks(self, check, good, breaks, *args, **kw):
        self.assertEqual(check(good, *args, **kw), [], "the good document must pass")
        for what, bad in breaks.items():
            self.assertTrue(check(bad, *args, **kw), f"the validator did not notice: {what}")

    def test_the_stats_validator_notices_each_broken_rule(self):
        good = self.stats_json(self.rids[0], "t0=0&t1=60000")
        b = self.broken
        i = next(k for k, s in enumerate(good["signals"]) if s["sd"] is not None and s["q1"] is not None)           # a signal that has values and a spread in this stretch
        self.each_breaks(cs.check_stats, good, {
            "a missing key": b(good, "notes", DELETE), "a coverage above 1": b(good, "signals", i, "coverage", 1.5), "a statistic without a value": b(good, "signals", i, "n", 0),
            "q1 above the median": b(good, "signals", i, "q1", 1e9), "a spread of one value": b(good, "signals", i, "n", 1), "numbers in another order": b(good, "numbers", list(reversed(good["numbers"]))),
            "shown more than the rows": b(good, "segments", "shown", good["segments"]["shown"] + 1), "walk before the recording": b(good, "segments", "rows", list(reversed(good["segments"]["rows"]))),
            "the cap of 100": b(good, "limits", "max_segments", 100), "not a number": b(good, "signals", i, "mean", float("nan")), "the same sentence twice": b(good, "notes", good["notes"] + good["notes"][:1]),
            "an area block of the wrong shape": b(good, "areas", [{"number": 1}]),
        })

    def test_the_variables_and_labels_validators_notice_each_broken_rule(self):
        good = self.live.get("api/stats/variables").json()
        b = self.broken
        self.each_breaks(cs.check_variables, good, {
            "the names reversed": b(good, "variables", list(reversed(good["variables"]))), "another limit": b(good, "limits", "max_walks", 41), "p on at floor 0": b(good, "p_values", "on", True),
            "a ceiling above 0.05": b(good, "p_values", "floor_max", 0.2), "another label for the p": b(good, "p_values", "label", "p"),
            "cross-checked with a sentence": b(good, "intervals", "cross_checked", True), "a style missing": b(good, "styles", good["styles"][:1]), "no pooling sentence": b(good, "variables", 0, "pooling", ""),
            "a poolable that is a text": b(good, "variables", 0, "poolable", "yes"),
        })
        labels = self.live.get("api/stats/labels").json()
        self.each_breaks(cs.check_labels, labels, {"more walks than marks": b(labels, "labels", 0, "walks", 99), "a key missing": b(labels, "note", DELETE), "a label that is a number": b(labels, "labels", 0, "label", 5)})

    def test_the_comparison_validators_notice_each_broken_rule(self):
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            exploratory = stats.compare_groups([5, 6, 7, 8, 9], [1, 2, 3, 4, 5.5])
        size_only = stats.compare_groups([1, 2, 3], [4, 5, 6])
        values_only = stats.compare_groups([1], [4, 5, 6])
        flat = stats.compare_groups([1, 1, 1], [2, 2, 2])
        pairs = stats.compare_pairs([12, 13, 11, 14, 15], [10, 10, 10, 10, 10])
        b = self.broken
        self.assertEqual(exploratory["tier"], "exploratory_p")
        self.each_breaks(cs.check_comparison, exploratory, {
            "a p below its floor": b(exploratory, "p_text", "0.001"), "an adjusted p below the p": b(b(exploratory, "p_adjusted_text", "0.001"), "p_text", "0.0159"),
            "a p without the exact fraction": b(exploratory, "p_exact", None), "no p at all": b(exploratory, "p", None), "p under the floor as a number": b(exploratory, "p", 1e-9),
            "scientific notation": b(exploratory, "p_text", "1.6e-2"), "another label": b(exploratory, "p_label", "p"), "the tier sentence missing": b(exploratory, "notes", []),
            "an unknown tier": b(exploratory, "tier", "inference"), "the interval does not hold the difference": b(exploratory, "difference", "ci", [100.0, 101.0]),
            "a reversed interval": b(exploratory, "difference", "ci", [5.0, -5.0]), "no interval for a difference with a spread": b(exploratory, "difference", "ci", None),
        }, "groups", "x", p_on=True)
        self.assertTrue(cs.check_comparison(exploratory, "groups", "x", p_on=False), "a p-value shown while p-values are off")
        self.each_breaks(cs.check_comparison, size_only, {"a p with size_only": b(size_only, "p_text", "0.5"), "no floor with size_only": b(size_only, "floor", None)}, "groups", "x", p_on=False)
        self.each_breaks(cs.check_comparison, values_only, {"a floor under values_only": b(values_only, "floor", 0.1), "an interval under values_only": b(values_only, "difference", "ci", [0.0, 1.0])}, "groups", "x")
        self.each_breaks(cs.check_comparison, flat, {"a zero-width interval of a flat design": b(flat, "difference", "ci", [-1.0, -1.0]), "an effect size of a flat design": b(flat, "effect", "d", 2.0)}, "groups", "x")
        self.each_breaks(cs.check_comparison, pairs, {"design groups for pairs": pairs | {"design": "groups"}}, "paired", "x")
        self.assertTrue(cs.check_comparison(pairs, "groups", "x"), "the design must be the one asked for")

    def test_the_compare_answer_validator_notices_each_broken_rule(self):
        body = {"design": "groups", "groups": [self.rids[:2], self.rids[2:]], "variables": ["fixations_per_min", "blinks_per_min"]}
        good = self.live.post("api/stats/compare", body).json()
        b = self.broken
        self.each_breaks(cs.check_compare, good, {
            "a wrong family size of the Holm adjustment": b(good, "holm", "family_size", 9), "Holm not adjusted for two measures": b(good, "holm", "adjusted", False),
            "a value per walk missing": b(good, "variables", 0, "values", good["variables"][0]["values"][:-1]), "a walk of another shape": b(good, "walks", 0, "slot", "c"),
            "pair numbers for groups": b(good, "walks", 0, "pair", 1), "a refused measure with a comparison": b(good, "variables", 0, "status", "refused"),
            "an unknown warning code": b(good, "warnings", [{"code": "other", "text": "x."}]), "other limits": b(good, "limits", "max_walks", 50),
            "a p-values block without the label": b(good, "p_values", "label", DELETE), "intervals that are cross-checked and give a sentence": b(good, "intervals", "cross_checked", True),
            "a key missing": b(good, "notes", DELETE), "a NaN": b(good, "variables", 0, "values", 0, float("nan")), "the same note twice": b(good, "notes", good["notes"] + good["notes"][:1]),
            "a stretch of another shape": b(good, "stretch", {"kind": "mark"}),
        }, "groups", n_walks=4, n_variables=2)
        self.assertTrue(cs.check_compare(good, "groups", n_walks=5, n_variables=2))
        self.assertTrue(cs.check_compare(good, "groups", n_walks=4, n_variables=3))
        self.assertTrue(cs.check_compare(good, "paired", n_walks=4, n_variables=2))

    def test_the_bundle_validator_notices_each_broken_rule(self):
        good = self.live.get(f"api/rec/{self.rids[0]}/export/bundle.zip").body
        self.assertEqual(cs.check_bundle(good), [])
        members = {n: zipfile.ZipFile(io.BytesIO(good)).read(n) for n in zipfile.ZipFile(io.BytesIO(good)).namelist()}

        def rebuilt(order=None, drop=(), text=None, stamp=None):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as zf:
                for name in (order or list(members)):
                    if name in drop:
                        continue
                    info = zipfile.ZipInfo(name, stamp or (2000, 1, 1, 0, 0, 0))
                    zf.writestr(info, (text or {}).get(name, members[name]))
            return out.getvalue()
        self.assertEqual(cs.check_bundle(rebuilt()), [])
        for what, bad in {"not a zip": b"PK nothing", "the members in another order": rebuilt(order=list(reversed(list(members)))), "a member missing": rebuilt(drop=("read_in_R.R",)),
                          "an R script that does not say it is untested": rebuilt(text={"read_in_R.R": b"# fine\nlong <- 1\n"}),
                          "an SPSS file that does not say it is untested": rebuilt(text={"read_in_SPSS.sps": b"* fine.\n"}), "a time stamp of the build": rebuilt(stamp=(2026, 11, 13, 10, 0, 0))}.items():
            self.assertTrue(cs.check_bundle(bad), f"the validator did not notice: {what}")

    def test_the_identifier_validator_notices_each_kind_of_identifier(self):
        rid = self.rids[0]
        self.assertEqual(cs.check_no_identifiers("Walk P01 - 20 Jul 2027 has 12 fixations.", rids=self.rids, secrets=["Synthetic Wearer"]), [])
        planted = {"a rid": f"the walk {rid} was", "the wearer": "Synthetic Wearer wore it",
                   "a UUID": "id 123e4567-e89b-12d3-a456-426614174000 here",                                  # synthetic-ok (made up, to show that the validator bites)
                   "a Windows path": r"in C:" r"\Users\someone\walks\export.zip",                                 # synthetic-ok (made up, to show that the validator bites)
                   "a file name": "from export.zip",
                   "a unix path": "see /home/someone/walks/x"}                                              # synthetic-ok (made up, to show that the validator bites)
        for what, text in planted.items():
            self.assertTrue(cs.check_no_identifiers(text, rids=self.rids, secrets=["Synthetic Wearer"]), f"the validator did not notice: {what}")


DELETE = object()


class LabelsAndVariables(RealWorld):
    def test_labels_are_counted_after_trimming_and_ignoring_capitals(self):
        d = self.live.get("api/stats/labels").json()
        contract.assert_ok(cs.check_labels(d))
        by = {cs_label(x["label"]): x for x in d["labels"]}
        self.assertEqual((by["park"]["walks"], by["park"]["stretches"]), (1, 3))               # "park", "Park " and the one outside the recording; "parks" is another label
        self.assertEqual((by["parks"]["walks"], by["parks"]["stretches"]), (1, 1))
        self.assertEqual(by["mark 7"]["walks"], 1)
        self.assertEqual((d["walks_checked"], d["walks_unavailable"], d["walks_left_out"], d["note"]), (4, 0, 0, None))
        first = next(x for x in d["labels"] if cs_label(x["label"]) == "park")
        self.assertIn(first["label"], ("park", "Park "))

    def test_the_variable_list_and_the_standing_sentences(self):
        d = self.live.get("api/stats/variables").json()
        contract.assert_ok(cs.check_variables(d))
        self.assertEqual(d["p_values"], {"on": False, "floor_max": 0.0, "recommended": 0.01, "ceiling": 0.05, "label": "p (exploratory)"})
        self.assertEqual(d["intervals"], {"cross_checked": False, "sentence": "Intervals are computed by GazeWake and not cross-checked against R."})
        self.assertEqual(d["sentences"]["unit"], stats.UNIT_SENTENCE)
        self.assertEqual(d["signal"]["pattern"], "signal:<track id>")
        contract.assert_ok(cs.check_stats_wording(d, hedge_exempt=HEDGE_EXEMPT + (stats.INDEPENDENCE_SENTENCE, stats.MANY_MEASURES_SENTENCE, stats.UNIT_SENTENCE), hedge=False))
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            self.assertEqual(self.live.get("api/stats/variables").json()["p_values"]["on"], True)
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.2):                                    # above the ceiling: refused, the page is told p-values are off
            self.assertEqual(self.live.get("api/stats/variables").json()["p_values"], {"on": False, "floor_max": None, "recommended": 0.01, "ceiling": 0.05, "label": "p (exploratory)"})


def cs_label(text: str) -> str:
    return " ".join(text.split()).casefold()


class CompareOnRealWalks(RealWorld):
    ALIGN = api_stats_compare.ALIGN_NOTE_START
    SHORT = "One value per minute: in a stretch this short"

    def test_the_standing_sentences_of_the_metrics_tab_about_signals_come_with_a_signal_comparison(self):
        window = self.metrics_json(self.rids[0], "t0=20000&t1=30000")                              # a 10-second mark: shorter than the one-minute steps of the wristband signal
        align = next(n for n in window["notes"] if n.startswith(self.ALIGN))
        short = next(n for n in window["notes"] if n.startswith(self.SHORT))
        body = {"design": "groups", "groups": [self.rids[:2], self.rids[2:]], "variables": ["signal:emp_skin_temp_c"], "stretch": {"label": "park"}}      # (the heart rate has no value in this window: no caveat for a signal without values)
        d = self.live.post("api/stats/compare", body).json()
        contract.assert_ok(cs.check_compare(d, "groups", n_walks=4, n_variables=1))
        self.assertIn(align, d["notes"])                                                           # the sentences are those of the Metrics tab, word for word
        self.assertIn(short, d["notes"])
        self.assertIn(tidy.NOT_CLAIM[1], d["notes"])                                               # a sensor value says nothing about how the person was doing
        self.assertIn("sweating to cool down", " ".join(d["notes"]))
        self.assertEqual(len(d["notes"]), len(set(d["notes"])))
        # the whole walk: whatever the Metrics tab says for the counted walks of these recordings is what comes with the comparison, and nothing else
        whole = self.live.post("api/stats/compare", dict(body, stretch=None)).json()
        said = {n for rid in self.rids for n in self.metrics_json(rid)["notes"]}
        self.assertIn(align, whole["notes"])
        for n in whole["notes"]:
            if n.startswith(self.ALIGN) or n.startswith(self.SHORT):
                self.assertIn(n, said)
        self.assertIn(tidy.NOT_CLAIM[1], whole["notes"])
        # a signal without a value in the stretch (the heart rate in this window) has no clock or step to warn about; the sentence about sensor values is still there
        none = self.live.post("api/stats/compare", dict(body, variables=["signal:emp_hr_bpm"])).json()
        self.assertFalse([n for n in none["notes"] if n.startswith(self.ALIGN) or n.startswith(self.SHORT)])
        self.assertIn(tidy.NOT_CLAIM[1], none["notes"])
        # a comparison of eye numbers only has none of them
        eye = self.live.post("api/stats/compare", dict(body, variables=["fixations_per_min"])).json()
        self.assertFalse([n for n in eye["notes"] if n.startswith(self.ALIGN) or n.startswith(self.SHORT) or n == tidy.NOT_CLAIM[1]])
        contract.assert_ok(cs.check_stats_wording(d["notes"], hedge=False))

    def test_the_markers_of_the_sentences_are_the_beginnings_of_the_sentences_metrics_writes(self):
        texts = [n for rid in self.rids[:1] for q in ("t0=20000&t1=30000", "") for n in self.metrics_json(rid, q)["notes"]]
        self.assertTrue([n for n in texts if n.startswith(api_stats_compare.ALIGN_NOTE_START)])
        self.assertTrue([n for n in texts if n.startswith(api_stats_compare.SHORT_STEP_NOTE_START)])
        self.assertEqual(tidy.NOT_CLAIM[1].split(".")[0], "A sensor value (heart rate, skin temperature, air temperature) is a reading of that sensor")

    def test_the_step_mean_note_comes_with_a_signal_that_has_steps(self):
        with_steps = self.stats_json(self.rids[0])
        self.assertTrue([s for s in with_steps["signals"] if s["n"] and s["mean_weighted_by_time"]])
        self.assertIn(api_stats.STEP_MEAN_NOTE, with_steps["notes"])
        none = self.stats_json(self.rids[2])                                                        # no database: no signal at all
        self.assertFalse(none["signals"])
        self.assertNotIn(api_stats.STEP_MEAN_NOTE, none["notes"])
        self.assertIn(api_stats.SPREAD_NOTE, none["notes"])

    def test_the_five_numbers_of_a_walk_come_from_its_counted_walk(self):
        d = self.live.post("api/stats/compare", {"design": "groups", "groups": [self.rids[:2], self.rids[2:]], "variables": ["fixations_per_min", "signal:emp_hr_bpm"]}).json()
        contract.assert_ok(cs.check_compare(d, "groups", n_walks=4, n_variables=2))
        first = d["variables"][0]["values"]
        for rid, got in zip(self.rids, first):
            m = self.metrics_json(rid)                                                           # the default stretch is the counted walk
            self.assertAlmostEqual(got, m["eye"]["fixations"]["per_minute"], places=9)
        hr = d["variables"][1]["values"]
        m0 = self.metrics_json(self.rids[0])
        self.assertAlmostEqual(hr[0], next(s["mean"] for s in m0["signals"] if s["id"] == "emp_hr_bpm"), places=9)
        self.assertEqual(hr[1:], [None, None, None])                                             # only the first recording has the database
        codes = {w["code"] for w in d["warnings"]}
        self.assertIn("repeated_participant", codes)                                             # P01 appears twice in group A

    def test_marks_with_a_label_are_pooled_by_the_fixed_rules(self):
        d = self.live.post("api/stats/compare", {"design": "paired", "pairs": [[self.rids[0], self.rids[2]]], "variables": ["fixation_count", "fixations_per_min"],
                                                 "stretch": {"label": "  PARK"}}).json()
        contract.assert_ok(cs.check_compare(d, "paired", n_walks=2, n_variables=2))
        # the first walk has two marks called park inside the recording ("park" 20-30 s and "Park " 35-40 s; the one after the end and "parks" do not count)
        a = self.metrics_json(self.rids[0], "t0=20000&t1=30000")["eye"]["fixations"]["count"]
        b = self.metrics_json(self.rids[0], "t0=35000&t1=40000")["eye"]["fixations"]["count"]
        self.assertEqual(d["variables"][0]["values"], [a + b, None])
        self.assertAlmostEqual(d["variables"][1]["values"][0], (a + b) / (15.0 / 60.0), places=9)       # total count / total minutes
        self.assertEqual(d["walks"][0]["stretches"], 2)
        self.assertIn("no_stretch", {w["code"] for w in d["warnings"]})
        self.assertEqual(d["variables"][0]["comparison"]["tier"], "values_only")


# =====================================================================================================================
# world B: fake sessions with chosen numbers
# =====================================================================================================================
def shape(seconds: float, *, fix=None, blink=None, mean_fix=None, median_fix=None, pupil=None, samples=None, worn=None, signals=()):
    """A metrics.compute answer written out by hand for a stretch of `seconds`: fixations per minute `fix` (the count follows), and so on."""
    minutes = seconds / 60.0
    count = None if fix is None else round(fix * minutes)
    return {"window": {"t0_ms": 0.0, "t1_ms": seconds * 1000.0, "duration_s": float(seconds), "start_local": None, "end_local": None},
            "eye": {"gaze_samples": samples or 0, "worn_fraction": worn, "valid_fraction": None,
                    "fixations": {"count": count or 0, "per_minute": fix, "mean_duration_ms": mean_fix, "median_duration_ms": median_fix},
                    "saccades": {"count": 0, "mean_amplitude_deg": None, "mean_peak_velocity_px_s": None},
                    "blinks": {"count": 0 if blink is None else round(blink * minutes), "per_minute": blink, "mean_duration_ms": None},
                    "pupil_mm": {"left": pupil, "right": None}, "gaze_px": {"mean_x": None, "mean_y": None, "sd_x": None, "sd_y": None}},
            "route": {"fixes": 0, "coverage_fraction": None, "distance_m": None, "mean_speed_ms": None, "max_speed_ms": None},
            "signals": [{"id": sid, "label": "Signal", "unit": "bpm", "group": "g", "n": 3, "mean": mean, "min": mean, "max": mean, "first": mean, "last": mean,
                         "coverage_fraction": cover[0] if cover else 1.0} for sid, mean, *cover in signals], "notes": []}


class FakeWorld:
    """`layout`: [(folder below SampleWalks or 'Other/x', recording id)]. `answers[index]`: a function (t0_ms, t1_ms) -> a metrics answer, or a dict of keyword
    arguments of shape() (the same answer for every stretch)."""

    def __init__(self, layout, answers):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw stats fake ")
        root = Path(self.tmp.name)
        self.entries, self.recording_of, self.answers, self.walk_of = [], {}, {}, {}
        for i, (where, rec_id) in enumerate(layout):
            rid = secrets.token_hex(8)
            zip_path = root / where / "eyetracker" / "export.zip" if where.startswith("SampleWalks") else root / where / "export.zip"
            self.entries.append(library.LibraryEntry(rid, library.label_for(zip_path), str(zip_path), None))
            self.recording_of[rid] = rec_id
            self.answers[rid] = answers[i] if i < len(answers) else {}
        self.live = Live(self.entries, root / "notes", session_factory=self.factory)
        self.rids = self.live.rids
        self.patch = mock.patch.object(metrics, "compute", side_effect=self.compute)
        self.patch.start()

    def factory(self, entry):
        return types.SimpleNamespace(rid=entry.rid, label=entry.label, tz="UTC", tracks=[], route=None, walk=self.walk_of.get(entry.rid),
                                     neon=types.SimpleNamespace(start_ns=START_NS, duration_ns=600_000_000_000, recording_id=self.recording_of[entry.rid]))

    def compute(self, session, t0, t1):
        a = self.answers[session.rid]
        out = a(t0, t1) if callable(a) else shape((t1 - t0) / 1000.0, **a)
        out["window"] = dict(out["window"], t0_ms=float(t0), t1_ms=float(t1), duration_s=(t1 - t0) / 1000.0)
        return out

    def close(self):
        self.patch.stop()
        self.live.close()
        self.tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def walks_layout(codes):
    """['P01', 'P02', ...] -> folders in the study layout, one date each; a code that is not P<number> is a folder outside the layout."""
    out = []
    for i, c in enumerate(codes):
        out.append((f"SampleWalks/2707{20 + i:02d}/{c}", f"fake recording {i}") if re.fullmatch(r"P\d+", c) else (f"Other/{c}", f"fake recording {i}"))
    return out


class Compare(unittest.TestCase):
    """Hand constants of phase3.md: t quantiles, the paired example (differences 2, 3, 1, 4, 5: mean 3, interval 1.037 to 4.963, d_z 1.897), Holm on 0.01 0.04 0.03."""

    @classmethod
    def setUpClass(cls):
        a = [12, 13, 11, 14, 15, 1, 2, 3, 4, 5]
        b = [10, 10, 10, 10, 10, 4, 5, 6, 7, 8]
        cls.world = FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(10)]),
                              [dict(fix=float(x), blink=float((7 * i) % 5 + 1), mean_fix=100.0 + (i * 37) % 11, median_fix=200.0, pupil=3.0 + i) for i, x in enumerate(a)])
        cls.live, cls.rids = cls.world.live, cls.world.rids
        cls.values = a
        cls.other = b

    @classmethod
    def tearDownClass(cls):
        cls.world.close()

    def compare(self, body, status=200):
        r = self.live.post("api/stats/compare", body)
        self.assertEqual(r.status, status, r.body[:300])
        return r.json()

    # ---- numbers
    def test_the_paired_example_of_the_spec_through_the_route(self):
        """Five pairs; fixations per minute 12 13 11 14 15 against 10 10 10 10 10: differences 2 3 1 4 5. Mean 3, sd 1.5811, se 0.7071, t 4.2426, df 4,
        interval 3 +- 2.7764451 x 0.7071068 = 1.037 to 4.963, d_z = 3 / 1.5811388 = 1.897, g = d_z x J(4) = 1.897 x 0.797885 = 1.5137."""
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(10)]), [dict(fix=float(x)) for x in [12, 13, 11, 14, 15, 10, 10, 10, 10, 10]]) as as_world:
            pairs = [[as_world.rids[i], as_world.rids[i + 5]] for i in range(5)]
            d = as_world.live.post("api/stats/compare", {"design": "paired", "pairs": pairs, "variables": ["fixations_per_min"]}).json()
        contract.assert_ok(cs.check_compare(d, "paired", n_walks=10, n_variables=1))
        v = d["variables"][0]
        self.assertEqual(v["values"], [12.0, 10.0, 13.0, 10.0, 11.0, 10.0, 14.0, 10.0, 15.0, 10.0])          # in the order of the request: A and B of pair 1, then pair 2 ...
        c = v["comparison"]
        self.assertEqual((c["tier"], c["n"], c["n_nonzero"], c["p"], c["p_text"]), ("size_only", 5, 5, None, None))
        self.assertAlmostEqual(c["difference"]["value"], 3.0, places=12)
        self.assertAlmostEqual(c["difference"]["ci"][0], 1.037, places=3)
        self.assertAlmostEqual(c["difference"]["ci"][1], 4.963, places=3)
        self.assertEqual(c["difference"]["df"], 4)
        self.assertAlmostEqual(c["effect"]["d"], 1.897, places=3)
        self.assertAlmostEqual(c["effect"]["j"], 0.797885, places=6)
        self.assertAlmostEqual(c["effect"]["g"], 1.8974 * 0.797885, places=3)
        self.assertEqual(c["floor_text"], "0.0625")                                                # 2 / 2^5
        self.assertEqual(c["notes"][0].split(".")[0], "No p-value is shown: p-values are switched off")
        self.assertIn("Intervals are computed by GazeWake and not cross-checked against R.", c["notes"])
        self.assertEqual(d["p_values"]["on"], False)

    def test_the_group_example_of_the_spec_through_the_route(self):
        """Groups 1 2 3 and 4 5 6: difference -3, pooled sd 1, se = sqrt(2/3) = 0.8165, t = -3.674, df 4, interval -3 +- 2.7764451 x 0.8165 = -5.267 to -0.733."""
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(6)]), [dict(fix=float(x)) for x in [1, 2, 3, 4, 5, 6]]) as as_world:
            d = as_world.live.post("api/stats/compare", {"design": "groups", "groups": [as_world.rids[:3], as_world.rids[3:]], "variables": ["fixations_per_min"]}).json()
        c = d["variables"][0]["comparison"]
        self.assertEqual((c["tier"], c["n_a"], c["n_b"], c["floor_text"]), ("size_only", 3, 3, "0.1"))
        self.assertAlmostEqual(c["difference"]["value"], -3.0, places=12)
        self.assertAlmostEqual(c["difference"]["se"], 0.8165, places=4)
        self.assertAlmostEqual(c["difference"]["t"], -3.674, places=3)
        self.assertEqual(c["difference"]["df"], 4)
        self.assertAlmostEqual(c["difference"]["ci"][0], -5.267, places=3)
        self.assertAlmostEqual(c["difference"]["ci"][1], -0.733, places=3)
        self.assertIn(stats.VARIANCE_SENTENCE, c["notes"])                                        # the one variance assumption is stated

    def test_a_walk_made_of_marks_follows_the_pooling_rules_70_over_3_and_not_25(self):
        """Two marks called park: 30 fixations in 1 minute (30 per minute) and 40 in 2 minutes (20 per minute). Total count / total minutes = 70 / 3 = 23.33; the mean of
        the rates would be 25. A mark called 'parks' does not count (no fuzzy matching), and 'PARK ' does."""
        def answers(t0, t1):
            return shape((t1 - t0) / 1000.0, fix=30.0 if t0 == 0.0 else 20.0 if t0 == 120000.0 else 99.0)
        with FakeWorld(walks_layout(["P01", "P02", "P03", "P04"]), [answers, answers, dict(fix=10.0), dict(fix=40.0)]) as w:
            mark = lambda i, t0, t1, label: {"id": f"n{i}", "lane": "Annotation", "label": label, "t0_ms": t0, "t1_ms": t1, "note": ""}      # noqa: E731
            for rid in w.rids[:2]:
                w.live.srv.registry.store(rid).replace([mark(1, 0.0, 60000.0, "park"), mark(2, 120000.0, 240000.0, "PARK "), mark(3, 300000.0, 330000.0, "parks")], None)
            d = w.live.post("api/stats/compare", {"design": "groups", "groups": [w.rids[:2], w.rids[2:]], "variables": ["fixations_per_min", "fixation_count"],
                                                  "stretch": {"label": "park"}}).json()
        contract.assert_ok(cs.check_compare(d, "groups", n_walks=4, n_variables=2))
        rate = d["variables"][0]["values"]
        self.assertAlmostEqual(rate[0], 70.0 / 3.0, places=12)
        self.assertGreater(abs(rate[0] - 25.0), 1.6)
        self.assertEqual(rate[2:], [None, None])                                                   # the walks without marks have no value (and are told so)
        self.assertEqual(d["variables"][1]["values"][0], 70.0)                                     # counts are added up
        self.assertEqual([w["stretches"] for w in d["walks"]], [2, 2, 0, 0])
        self.assertEqual({w["code"] for w in d["warnings"]}, {"no_stretch"})

    def test_the_signal_of_a_walk_made_of_marks_is_weighted_by_the_minutes_with_data(self):
        """Two marks called park: 1 minute with mean 80 and full coverage, 2 minutes with mean 100 and a quarter covered. Weights: 1 x 1 = 1 and 0.25 x 2 = 0.5 minutes of data,
        so (80 x 1 + 100 x 0.5) / 1.5 = 86.667; the plain mean of the two means would be 90."""
        def answers(t0, t1):
            return shape((t1 - t0) / 1000.0, fix=1.0, signals=[("hr", 80.0, 1.0)] if t0 == 0.0 else [("hr", 100.0, 0.25)])
        with FakeWorld(walks_layout(["P01", "P02", "P03", "P04"]), [answers, answers, dict(fix=1.0, signals=[("hr", 70.0)]), dict(fix=1.0, signals=[("hr", 71.0)])]) as w:
            mark = lambda i, t0, t1: {"id": f"n{i}", "lane": "Annotation", "label": "park", "t0_ms": t0, "t1_ms": t1, "note": ""}      # noqa: E731
            for rid in w.rids[:2]:
                w.live.srv.registry.store(rid).replace([mark(1, 0.0, 60000.0), mark(2, 120000.0, 240000.0)], None)
            d = w.live.post("api/stats/compare", {"design": "groups", "groups": [w.rids[:2], w.rids[2:]], "variables": ["signal:hr"], "stretch": {"label": "park"}}).json()
        self.assertAlmostEqual(d["variables"][0]["values"][0], 130.0 / 1.5, places=12)
        self.assertGreater(abs(d["variables"][0]["values"][0] - 90.0), 3.0)

    def test_a_variable_that_cannot_be_pooled_is_refused_whatever_the_stretch(self):
        """One fixed pooling rule set: a median, a pupil size, a spread, a position, a top speed cannot be built from stretches, so they are refused, for a walk as one
        stretch as well as for the marks with a label (the value of a walk must not depend on how the walk is cut). The others are compared."""
        mark = lambda i, t0, t1, label: {"id": f"n{i}", "lane": "Annotation", "label": label, "t0_ms": t0, "t1_ms": t1, "note": ""}      # noqa: E731
        for rid in self.rids[:2]:
            self.live.srv.registry.store(rid).replace([mark(1, 0.0, 60000.0, "park")], None)
        names = ["fixation_median_ms", "pupil_left_mm", "gaze_sd_x_px", "gaze_mean_x_px", "route_max_speed_ms", "fixation_mean_ms"]
        for stretch in (None, {"label": "park"}):
            d = self.compare({"design": "groups", "groups": [self.rids[:2], self.rids[2:4]], "variables": names, "stretch": stretch})
            contract.assert_ok(cs.check_compare(d, "groups", n_walks=4, n_variables=len(names)))
            by = {v["variable"]: v for v in d["variables"]}
            for name in names[:5]:
                self.assertEqual((by[name]["status"], by[name]["comparison"], by[name]["poolable"], by[name]["values"]), ("refused", None, False, [None] * 4), (stretch, name))
                self.assertIn("is not compared", by[name]["message"])
                self.assertIn("Use the exported files", by[name]["message"])
            self.assertEqual(by["fixation_mean_ms"]["status"], "ok")
            self.assertEqual([w["code"] for w in d["warnings"]].count("not_poolable"), 5)
            self.assertEqual(d["holm"], {"method": "Holm", "family_size": 1, "adjusted": False})      # a refused measure is not part of the family
            contract.assert_ok(cs.check_stats_wording([v["message"] for v in d["variables"] if v["message"]], hedge=False))
        self.assertEqual([c["name"] for c in tidy.compare_variables() if not c["poolable"]],
                         ["fixation_median_ms", "pupil_left_mm", "pupil_right_mm", "gaze_mean_x_px", "gaze_mean_y_px", "gaze_sd_x_px", "gaze_sd_y_px", "route_max_speed_ms"])

    def test_p_values_are_off_by_default_and_the_exact_p_appears_only_when_the_floor_allows(self):
        """Five against five walks, completely separated: the smallest and only p of the exact test is 2 / C(10, 5) = 2 / 252. Off by default; with the limit at 0.01 it is shown."""
        body = {"design": "groups", "groups": [self.rids[:5], self.rids[5:]], "variables": ["fixations_per_min"]}
        off = self.compare(body)["variables"][0]["comparison"]
        self.assertEqual((off["tier"], off["p"], off["p_text"], off["floor_text"]), ("size_only", None, None, "0.00794"))
        # separated: the first five get 12 13 11 14 15, the last five 1 2 3 4 5 (see setUpClass)
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            d = self.compare(body)
            c = d["variables"][0]["comparison"]
            self.assertEqual(c["tier"], "exploratory_p")
            self.assertEqual(c["p_exact"], [1, 126])
            self.assertAlmostEqual(c["p"], 2.0 / 252.0, places=15)
            self.assertEqual((c["p_text"], c["floor_text"], c["p_adjusted_text"]), ("0.00794", "0.00794", "0.00794"))
            self.assertEqual(c["p_label"], "p (exploratory)")
            self.assertEqual(d["p_values"], {"on": True, "floor_max": 0.01, "recommended": 0.01, "ceiling": 0.05, "label": "p (exploratory)"})
            contract.assert_ok(cs.check_compare(d, "groups", n_walks=10, n_variables=1))
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.001):                                      # a stricter limit: the floor 0.00794 is above it, no p
            self.assertEqual(self.compare(body)["variables"][0]["comparison"]["tier"], "size_only")
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.2):                                         # above the ceiling of 0.05: every measure fails with a plain sentence
            d = self.compare(body)
            self.assertEqual(d["variables"][0]["status"], "failed")
            self.assertIn("0.05", d["variables"][0]["message"])
            self.assertEqual(d["p_values"]["on"], False)

    def test_holm_adjusts_several_measures_together_and_the_p_shown_is_never_below_its_floor(self):
        """Three measures, five against five. fixations_per_min is separated (p = 2/252); blinks_per_min and fixation_mean_ms are not: their exact p is taken from the
        oracle that lists every one of the 252 splits. Holm: sorted p times (3, 2, 1) with a running maximum, from the oracle's own definition."""
        a_ids, b_ids = self.rids[:5], self.rids[5:]
        body = {"design": "groups", "groups": [a_ids, b_ids], "variables": ["fixations_per_min", "blinks_per_min", "fixation_mean_ms"]}
        with mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
            d = self.compare(body)
        contract.assert_ok(cs.check_compare(d, "groups", n_walks=10, n_variables=3))
        expected_p = []
        for v in d["variables"]:
            vals = v["values"]
            ge, le, splits, p = stats_oracle.perm_groups(vals[:5], vals[5:])
            expected_p.append(p)
            c = v["comparison"]
            self.assertEqual(Fraction_of(c["p_exact"]), p, v["variable"])
        self.assertEqual(expected_p[0], stats_oracle.perm_groups(self.values[:5], self.values[5:])[3])
        expected_adjusted = stats_oracle.holm(expected_p)
        for v, adj in zip(d["variables"], expected_adjusted):
            self.assertEqual(v["comparison"]["p_adjusted"], adj, v["variable"])
            self.assertGreaterEqual(v["comparison"]["p_adjusted"], v["comparison"]["p"])
            self.assertGreaterEqual(float(v["comparison"]["p_text"]), float(v["comparison"]["floor_text"]))
        self.assertEqual(d["holm"], {"method": "Holm", "family_size": 3, "adjusted": True})
        self.assertIn(stats.MANY_MEASURES_SENTENCE, d["notes"])

    def test_eight_pairs_reach_the_exploratory_tier_and_seven_do_not(self):
        """Pairs with all differences positive: the sign-flip test has 2^n patterns and p = 2 / 2^n: 7 pairs 0.0156 (above the limit 0.01), 8 pairs 0.00781."""
        for n_pairs, tier, p in ((7, "size_only", None), (8, "exploratory_p", 2 / 256)):
            with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(2 * n_pairs)]), [dict(fix=10.0 + i) for i in range(n_pairs)] + [dict(fix=float(i % 3)) for i in range(n_pairs)]) as w, \
                    mock.patch.object(stats, "P_FLOOR_MAX", 0.01):
                d = w.live.post("api/stats/compare", {"design": "paired", "pairs": [[w.rids[i], w.rids[n_pairs + i]] for i in range(n_pairs)], "variables": ["fixations_per_min"]}).json()
                c = d["variables"][0]["comparison"]
                self.assertEqual(c["tier"], tier, n_pairs)
                self.assertEqual(c["p"], p)
                if p:
                    self.assertEqual(c["p_text"], "0.00781")
                    self.assertEqual(c["floor_text"], "0.00781")

    def test_fewer_than_two_walks_in_a_group_gives_the_values_only(self):
        d = self.compare({"design": "groups", "groups": [self.rids[:1], self.rids[1:5]], "variables": ["fixations_per_min"]})
        c = d["variables"][0]["comparison"]
        self.assertEqual((c["tier"], c["floor"], c["difference"]["ci"], c["effect"]["g"]), ("values_only", None, None, None))
        self.assertEqual(d["variables"][0]["values"], [12.0, 13.0, 11.0, 14.0, 15.0])
        d = self.compare({"design": "paired", "pairs": [[self.rids[0], self.rids[1]]], "variables": ["fixations_per_min"]})
        self.assertEqual(d["variables"][0]["comparison"]["tier"], "values_only")

    def test_the_answer_uses_none_of_the_words_the_feature_must_not_use(self):
        for body in ({"design": "groups", "groups": [self.rids[:5], self.rids[5:]], "variables": ["fixations_per_min", "blinks_per_min"]},
                     {"design": "paired", "pairs": [[self.rids[i], self.rids[i + 5]] for i in range(5)], "variables": ["fixation_mean_ms"]}):
            for limit in (0.0, 0.01):
                with mock.patch.object(stats, "P_FLOOR_MAX", limit):
                    d = self.compare(body)
                contract.assert_ok(cs.check_stats_wording({k: d[k] for k in ("notes", "warnings", "walks")}, hedge_exempt=HEDGE_EXEMPT + (stats.UNIT_SENTENCE, stats.MANY_MEASURES_SENTENCE, stats.INDEPENDENCE_SENTENCE)))
                contract.assert_ok(cs.check_stats_wording([c for v in d["variables"] for c in (v["comparison"] or {}).get("notes", [])], hedge=False))
                contract.assert_ok(cs.check_stats_wording(d["variables"], hedge=False, where="variables"))
        # and the validator bites on a planted word
        self.assertTrue(cs.check_stats_wording(["A significant difference."], hedge=False))
        self.assertTrue(cs.check_stats_wording(["This proves it."], hedge=False))
        self.assertTrue(cs.check_stats_wording(["A large effect."], hedge=False))
        self.assertTrue(cs.check_stats_wording(["The data are normally distributed."], hedge=False))
        self.assertTrue(cs.check_stats_wording(["The person felt calm."], hedge=False))

    def test_the_csv_of_the_results_uses_the_formula_guard_for_text_only(self):
        d = self.compare({"design": "paired", "pairs": [[self.rids[i], self.rids[i + 5]] for i in range(5)], "variables": ["fixations_per_min"], "style": "excel_de"})
        rows = list(csv.reader(io.StringIO(d["csv"][1:], newline=""), delimiter=";"))
        self.assertEqual(d["csv"][0], "\ufeff")
        self.assertEqual(rows[0], api_stats_compare.RESULT_COLUMNS)
        row = dict(zip(rows[0], rows[1]))
        self.assertEqual((row["variable"], row["design"], row["status"], row["tier"]), ("fixations_per_min", "paired", "ok", "size_only"))
        self.assertAlmostEqual(float(row["difference_a_minus_b"].replace(",", ".")), float(d["variables"][0]["comparison"]["difference"]["value"]), places=12)
        self.assertEqual(row["p"], "")
        self.assertNotIn("'", "".join(rows[1][6:20]))
        self.assertNotIn("csv", self.compare({"design": "paired", "pairs": [[self.rids[0], self.rids[1]]], "variables": ["fixations_per_min"]}))

    # ---- the independence warning: one person is one participant NUMBER
    def test_p3_p03_and_p003_are_one_person_and_so_are_p01_and_p01_in_another_case(self):
        layout = [("SampleWalks/270720/P3", "r0"), ("SampleWalks/270721/P03", "r1"), ("SampleWalks/270722/P003", "r2"), ("SampleWalks/270723/P7", "r3"),
                  ("SampleWalks/270724/P01", "r4"), ("SampleWalks/270725/p01", "r5"), ("SampleWalks/270726/P8", "r6")]
        with FakeWorld(layout, [dict(fix=float(i)) for i in range(7)]) as w:
            r = w.rids
            self.assertEqual([x["participant"] for x in w.live.post("api/stats/compare", {"design": "groups", "groups": [r[:2], r[3:4]], "variables": ["fixations_per_min"]}).json()["walks"]],
                             ["P3", "P03", "P7"])
            def codes(body):
                d = w.live.post("api/stats/compare", dict(body, variables=["fixations_per_min"])).json()
                return sorted(x["code"] for x in d["warnings"]), d
            got, d = codes({"design": "groups", "groups": [[r[0], r[1]], [r[3], r[6]]]})                 # P3 and P03: one person twice in group A
            self.assertEqual(got, ["repeated_participant"])
            self.assertIn("Participant P3 has 2 walks in group A", d["warnings"][0]["text"])
            self.assertIn(stats.INDEPENDENCE_SENTENCE, d["notes"])
            got, d = codes({"design": "groups", "groups": [[r[0], r[3]], [r[2], r[6]]]})                 # P3 against P003
            self.assertEqual(got, ["participant_in_both_groups"])
            got, d = codes({"design": "groups", "groups": [[r[4], r[3]], [r[5], r[6]]]})                 # P01 against p01
            self.assertEqual(got, ["participant_in_both_groups"])
            got, d = codes({"design": "paired", "pairs": [[r[0], r[3]], [r[1], r[6]]]})                    # P3 in one pair, P03 in another
            self.assertEqual(got, ["repeated_participant"])
            self.assertIn("appears in 2 different pairs", d["warnings"][0]["text"])
            got, d = codes({"design": "paired", "pairs": [[r[0], r[3]], [r[6], r[4]]]})                    # P3 and P7, P8 and P01: four people
            self.assertEqual(got, [])
            self.assertNotIn(stats.INDEPENDENCE_SENTENCE, d["notes"])
        self.assertEqual(api_stats_compare.person_key("P3"), api_stats_compare.person_key("p003"))
        self.assertNotEqual(api_stats_compare.person_key("P3"), api_stats_compare.person_key("P30"))
        self.assertEqual(api_stats_compare.person_key("Somewhere"), "somewhere")

    # ---- the sentences that need a walk to go wrong in a particular way
    def test_two_marks_of_one_label_that_overlap_are_flagged_and_counted_twice(self):
        mark = lambda i, t0, t1: {"id": f"n{i}", "lane": "Annotation", "label": "park", "t0_ms": t0, "t1_ms": t1, "note": ""}      # noqa: E731
        with FakeWorld(walks_layout(["P01", "P02", "P03", "P04"]), [dict(fix=10.0)] * 4) as w:
            w.live.srv.registry.store(w.rids[0]).replace([mark(1, 0.0, 30000.0), mark(2, 20000.0, 40000.0)], None)            # 20-30 s are in both
            w.live.srv.registry.store(w.rids[1]).replace([mark(1, 0.0, 30000.0), mark(2, 30000.0, 40000.0)], None)            # the marks touch: no shared time
            d = w.live.post("api/stats/compare", {"design": "groups", "groups": [w.rids[:2], w.rids[2:]], "variables": ["fixation_count"], "stretch": {"label": "park"}}).json()
        overlap = "Two marks with this label overlap, so the time they share is counted twice."
        self.assertEqual(d["walks"][0]["notes"], [overlap])
        self.assertEqual(d["walks"][1]["notes"], [])
        self.assertEqual([x["code"] for x in d["warnings"] if x["code"] == "overlap"], ["overlap"])
        self.assertIn(w.entries[0].label, next(x["text"] for x in d["warnings"] if x["code"] == "overlap"))
        # the fake answers 10 fixations per minute, so a stretch of s seconds has round(10 s / 60) of them: 30 s -> 5, 20 s -> 3 (3.33), 10 s -> 2 (1.67). Walk 1: 5 + 3 = 8; walk 2: 5 + 2 = 7
        self.assertEqual(d["variables"][0]["values"][:2], [8.0, 7.0])

    def test_a_walk_that_lies_outside_its_recording_says_so_and_the_whole_recording_is_used(self):
        with FakeWorld(walks_layout(["P01", "P02", "P03", "P04"]), [dict(fix=10.0)] * 4) as w:
            w.walk_of[w.rids[0]] = (700000.0, 800000.0)                                          # the recording is 600 s long
            d = w.live.post("api/stats/compare", {"design": "groups", "groups": [w.rids[:2], w.rids[2:]], "variables": ["fixations_per_min"]}).json()
        self.assertEqual(d["walks"][0]["notes"], [metrics.WALK_OUTSIDE_NOTE])
        self.assertEqual(d["walks"][1]["notes"], [])
        self.assertEqual(d["variables"][0]["values"], [10.0] * 4)

    def test_the_sentence_about_chance_is_for_several_measures_only(self):
        body = {"design": "groups", "groups": [self.rids[:3], self.rids[3:6]]}
        one = self.compare(dict(body, variables=["fixations_per_min"]))
        self.assertNotIn(stats.MANY_MEASURES_SENTENCE, one["notes"])
        self.assertEqual(one["notes"], [stats.UNIT_SENTENCE])
        many = self.compare(dict(body, variables=["fixations_per_min", "blinks_per_min"]))
        self.assertIn(stats.MANY_MEASURES_SENTENCE, many["notes"])
        # a refused or failed measure is not a measure that was compared: one measure compared beside one refused is still one
        mixed = self.compare(dict(body, variables=["fixations_per_min", "fixation_median_ms"]))
        self.assertNotIn(stats.MANY_MEASURES_SENTENCE, mixed["notes"])

    def test_a_stretch_has_a_label_and_nothing_else(self):
        good = {"design": "groups", "groups": [self.rids[:2], self.rids[2:4]], "variables": ["fixations_per_min"]}
        gate(self, self.live.post("api/stats/compare", dict(good, stretch={"label": "park", "kind": "walk"})), "bad_stretch")
        gate(self, self.live.post("api/stats/compare", dict(good, stretch={"label": "park", "kind": 5})), "bad_stretch")
        self.assertEqual(self.live.post("api/stats/compare", dict(good, stretch={"label": "park", "kind": "label"})).status, 200)

    # ---- the limits
    def test_exactly_twenty_pairs_are_forty_walks_and_twenty_one_are_not(self):
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(42)]), [dict(fix=float(i)) for i in range(42)]) as w:
            r = w.rids
            ok = w.live.post("api/stats/compare", {"design": "paired", "variables": ["fixations_per_min"], "pairs": [[r[2 * i], r[2 * i + 1]] for i in range(20)]})
            self.assertEqual(ok.status, 200, ok.body[:200])
            contract.assert_ok(cs.check_compare(ok.json(), "paired", n_walks=40, n_variables=1))
            gate(self, w.live.post("api/stats/compare", {"design": "paired", "variables": ["fixations_per_min"], "pairs": [[r[2 * i], r[2 * i + 1]] for i in range(21)]}), "too_many_walks")

    def test_the_labels_look_at_the_first_forty_recordings_only_and_say_so(self):
        mark = lambda i, label: {"id": f"n{i}", "lane": "Annotation", "label": label, "t0_ms": 1000.0 * i, "t1_ms": 1000.0 * i + 500, "note": ""}      # noqa: E731
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(42)]), [dict(fix=1.0)] * 42) as w:
            opened = []
            original = w.factory
            w.live.srv.registry.factory = lambda entry: (opened.append(entry.rid), original(entry))[1]
            w.live.srv.registry.store(w.rids[0]).replace([mark(1, "Shade")], None)
            w.live.srv.registry.store(w.rids[41]).replace([mark(1, "Only in the last")], None)           # the 42nd: never looked at (the store opened these two recordings; they stay open)
            opened.clear()
            d = w.live.get("api/stats/labels").json()
        contract.assert_ok(cs.check_labels(d))
        self.assertEqual((d["walks_checked"], d["walks_left_out"], d["walks_unavailable"]), (40, 2, 0))
        self.assertEqual(d["note"], "GazeWake looks at the first 40 recordings only; 2 more were not looked at.")
        self.assertEqual([x["label"] for x in d["labels"]], ["Shade"])
        self.assertEqual(opened, w.rids[1:40])                                                       # the others of the first 40, one by one; the 41st and the 42nd are not opened

    def test_only_the_first_two_hundred_marks_with_a_label_are_used(self):
        marks = [{"id": f"n{i}", "lane": "Annotation", "label": "x", "t0_ms": 2000.0 * i, "t1_ms": 2000.0 * i + 1000.0, "note": ""} for i in range(201)]        # 402 s: inside 600 s
        with FakeWorld(walks_layout(["P01", "P02", "P03", "P04"]), [dict(fix=600.0)] * 4) as w:         # 600 per minute: a mark of 1 second has 10
            w.live.srv.registry.store(w.rids[0]).replace(marks, None)
            w.live.srv.registry.store(w.rids[1]).replace(marks[:200], None)
            d = w.live.post("api/stats/compare", {"design": "groups", "groups": [w.rids[:2], w.rids[2:]], "variables": ["fixation_count"], "stretch": {"label": "x"}}).json()
        cap = "Only the first 200 marks with this label (by start time) are used."
        self.assertEqual([x["stretches"] for x in d["walks"]], [200, 200, 0, 0])
        self.assertEqual(d["walks"][0]["notes"], [cap])
        self.assertEqual(d["walks"][1]["notes"], [])                                                 # exactly 200 is not capped
        self.assertEqual(d["variables"][0]["values"][:2], [2000.0, 2000.0])                         # 200 marks x 10: the 201st is not counted

    # ---- the table of results
    def test_the_csv_of_the_results_keeps_negative_numbers_as_numbers_and_guards_only_text(self):
        results = []
        for label, message in (("=Fixations", ""), ("Plain", "-a message"), ("+Signal: mean", "@home")):
            c = stats.compare_groups([1.0, 2.0, 3.0], [3.5, 4.5, 5.5])                                 # difference 2 - 4.5 = -2.5
            results.append({"variable": "fixations_per_min", "label": label, "unit": "per min", "status": "ok", "comparison": c, "message": message or None})
        results.append({"variable": "fixation_median_ms", "label": "Median", "unit": "ms", "status": "refused", "comparison": None, "message": "=SUM(A1) is not compared."})
        for style, decimal, sep in (("csv", ".", ","), ("excel_de", ",", ";")):
            data = api_stats_compare.results_csv("groups", results, style)
            self.assertEqual(data[:3], b"\xef\xbb\xbf")
            rows = list(csv.reader(io.StringIO(data[3:].decode("utf-8"), newline=""), delimiter=sep))
            head = rows[0]
            self.assertEqual(head, api_stats_compare.RESULT_COLUMNS)
            first = dict(zip(head, rows[1]))
            self.assertEqual(first["label"], "'=Fixations")                                            # text: guarded
            self.assertEqual(dict(zip(head, rows[2]))["message"], "'-a message")
            self.assertEqual(dict(zip(head, rows[3]))["label"], "'+Signal: mean")
            self.assertEqual(dict(zip(head, rows[4]))["message"], "'=SUM(A1) is not compared.")
            # numbers: never guarded, the decimal sign of the style, the same digits
            self.assertEqual(first["difference_a_minus_b"], f"-2{decimal}5")
            self.assertEqual(first["mean_a"], "2")
            self.assertEqual(first["mean_b"], f"4{decimal}5")
            self.assertEqual((first["n_a"], first["n_b"], first["p"], first["p_adjusted"]), ("3", "3", "", ""))
            for column in sorted(api_stats_compare.RESULT_NUMBERS):
                for row in rows[1:4]:
                    cell = dict(zip(head, row))[column]
                    self.assertNotIn("'", cell, (style, column))
                    if cell:
                        float(cell.replace(",", ".") if style == "excel_de" else cell)
            for column in ("ci_low", "ci_high", "effect_size", "effect_ci_low", "effect_ci_high"):
                self.assertTrue(first[column].startswith("-"), (style, column, first[column]))        # a lower A gives a negative interval and a negative effect size
            self.assertEqual(first["floor"], f"0{decimal}1")
        self.assertEqual(api_stats_compare.RESULT_NUMBERS, set(api_stats_compare.RESULT_COLUMNS) & api_stats_compare.RESULT_NUMBERS)
        self.assertEqual(sorted(api_stats_compare.RESULT_NUMBERS), sorted(["n_a", "n_b", "mean_a", "mean_b", "difference_a_minus_b", "ci_low", "ci_high", "effect_size", "effect_ci_low",
                                                                         "effect_ci_high", "floor", "p", "p_adjusted"]))

    def test_the_csv_of_the_results_through_the_route_with_a_lower_group_a(self):
        # group A = walks 6, 7, 8 (fixations per minute 1, 2, 3: mean 2), group B = walks 1, 2, 3 (12, 13, 11: mean 12): the difference A minus B is 2 - 12 = -10
        for style, sep in (("excel_de", ";"), ("csv", ",")):
            d = self.compare({"design": "groups", "groups": [[self.rids[5], self.rids[6], self.rids[7]], [self.rids[0], self.rids[1], self.rids[2]]], "variables": ["fixations_per_min"], "style": style})
            rows = list(csv.reader(io.StringIO(d["csv"][1:], newline=""), delimiter=sep))
            row = dict(zip(rows[0], rows[1]))
            self.assertEqual(row["difference_a_minus_b"], "-10")
            self.assertEqual((row["mean_a"], row["mean_b"], row["p"]), ("2", "12", ""))
            self.assertTrue(float(row["ci_high"].replace(",", ".")) < 0 and float(row["effect_size"].replace(",", ".")) < 0, row)
            self.assertNotIn("'", "".join(rows[1]))

    # ---- every sentence of every warning branch is checked for the words the feature must not use
    def test_the_sentences_of_every_warning_branch_use_none_of_the_banned_words(self):
        everything = []
        layout = [("SampleWalks/270720/P01", "r0"), ("SampleWalks/270721/P01", "r1"), ("SampleWalks/270722/P02", "r2"), ("Other/x", "r3"), ("SampleWalks/270723/P04", "r4"), ("SampleWalks/270724/P05", "r5")]
        mark = lambda i, label, t0, t1: {"id": f"n{i}", "lane": "Annotation", "label": label, "t0_ms": t0, "t1_ms": t1, "note": ""}      # noqa: E731
        with FakeWorld(layout, [dict(fix=1.0)] * 6) as w:
            r = w.rids
            w.live.srv.registry.store(r[0]).replace([mark(1, "park", 0.0, 30000.0), mark(2, "park", 20000.0, 40000.0), mark(3, "park", 900000.0, 910000.0)], None)
            w.walk_of[r[2]] = (700000.0, 800000.0)
            w.recording_of[r[5]] = w.recording_of[r[4]]                                                                              # two library entries of one export
            runs = [({"design": "groups", "groups": [[r[0], r[1]], [r[2], r[3]]], "variables": ["fixations_per_min", "fixation_median_ms"]}),        # repeated, unknown, not poolable, outside
                    ({"design": "groups", "groups": [[r[0], r[2]], [r[1], r[4]]], "variables": ["fixations_per_min"]}),                           # in both groups
                    ({"design": "paired", "pairs": [[r[0], r[2]], [r[1], r[4]]], "variables": ["fixations_per_min"]}),                           # in two pairs
                    ({"design": "groups", "groups": [[r[0], r[1]], [r[2], r[4]]], "variables": ["fixations_per_min"], "stretch": {"label": "park"}}),    # overlap, no mark, outside
                    ({"design": "groups", "groups": [[r[4]], [r[5]]], "variables": ["fixations_per_min"]})]                                          # the same recording twice
            for body in runs:
                d = w.live.post("api/stats/compare", body).json()
                everything += [d["notes"], d["warnings"], d["walks"], [v["message"] for v in d["variables"]]]
            real = stats.compare_groups
            def boom(a, b, **kw):
                raise ValueError("internal detail D:\\data\\secret")
            with mock.patch.object(stats, "compare_groups", side_effect=boom):
                d = w.live.post("api/stats/compare", {"design": "groups", "groups": [[r[0], r[2]], [r[4], r[5]]], "variables": ["fixations_per_min"]}).json()
                everything.append([v["message"] for v in d["variables"]])
                self.assertEqual(d["variables"][0]["message"], api_stats_compare.FAILED_VARIABLE)
            with mock.patch.object(metrics, "compute", side_effect=RuntimeError("D:\\data\\secret")):
                d = w.live.post("api/stats/compare", {"design": "groups", "groups": [[r[0], r[2]], [r[4], r[5]]], "variables": ["fixations_per_min"]}).json()
                everything += [d["warnings"], d["walks"]]
        codes = {x["code"] for run in everything for x in (run if isinstance(run, list) else []) if isinstance(x, dict) and "code" in x}
        self.assertTrue({"repeated_participant", "participant_in_both_groups", "participant_unknown", "same_recording", "walk_failed", "not_poolable", "no_stretch", "overlap"} <= codes, codes)
        contract.assert_ok(cs.check_stats_wording(everything, hedge=False, where="warnings and notes"))
        self.assertGreater(len(contract.strings_of(everything)), 40)
        # and the lint bites on a planted sentence in each of the places
        for planted in ("The person felt stressed.", "This difference is significant.", "A large effect."):
            self.assertTrue(cs.check_stats_wording([everything, planted], hedge=False), planted)

    # ---- who is in the comparison
    def test_the_signal_of_the_walks_is_compared_as_a_coverage_weighted_mean(self):
        with FakeWorld(walks_layout(["P01", "P02", "P03", "P04"]), [dict(fix=1.0, signals=[("emp_hr_bpm", 80.0)]), dict(fix=1.0, signals=[("emp_hr_bpm", 90.0)]),
                                                                 dict(fix=1.0, signals=[("emp_hr_bpm", 70.0)]), dict(fix=1.0)]) as w:
            d = w.live.post("api/stats/compare", {"design": "groups", "groups": [w.rids[:2], w.rids[2:]], "variables": ["signal:emp_hr_bpm"]}).json()
            c = d["variables"][0]["comparison"]
            self.assertEqual(d["variables"][0]["values"], [80.0, 90.0, 70.0, None])
            self.assertEqual((d["variables"][0]["label"], d["variables"][0]["unit"]), ("Signal: mean", "bpm"))
            self.assertEqual((c["n_a"], c["n_b"], c["left_out_b"]), (2, 1, 1))                        # the walk without the signal is left out, and counted
            gate(self, w.live.post("api/stats/compare", {"design": "groups", "groups": [w.rids[:2], w.rids[2:]], "variables": ["signal:nothing_like_it"]}), "unknown_variable")

    def test_one_walk_that_cannot_be_worked_out_leaves_the_others_alone(self):
        original = self.world.compute

        def maybe(session, t0, t1):
            if session.rid == self.rids[1]:
                raise RuntimeError("boom D:\\data\\secret\\file.zip " + session.rid)
            return original(session, t0, t1)
        with mock.patch.object(metrics, "compute", side_effect=maybe):
            d = self.compare({"design": "groups", "groups": [self.rids[:3], self.rids[3:6]], "variables": ["fixations_per_min"]})
        contract.assert_ok(cs.check_compare(d, "groups", n_walks=6, n_variables=1))
        self.assertEqual(d["variables"][0]["values"], [12.0, None, 11.0, 14.0, 15.0, 1.0])
        self.assertEqual(d["walks"][1]["notes"], [api_stats_compare.FAILED_WALK])
        self.assertIn("walk_failed", {w["code"] for w in d["warnings"]})
        self.assertEqual(d["variables"][0]["comparison"]["left_out_a"], 1)
        text = json.dumps(d)
        self.assertNotIn("boom", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("Traceback", text)

    def test_when_the_numbers_cannot_be_worked_out_at_all_the_answer_says_so_in_plain_words(self):
        with mock.patch.object(metrics, "compute", side_effect=RuntimeError("D:\\data\\secret\\x.zip")):
            d = self.compare({"design": "paired", "pairs": [[self.rids[0], self.rids[1]], [self.rids[2], self.rids[3]]], "variables": ["fixations_per_min", "blinks_per_min"]})
        contract.assert_ok(cs.check_compare(d, "paired", n_walks=4, n_variables=2))
        self.assertEqual([w["code"] for w in d["warnings"]].count("walk_failed"), 4)
        for v in d["variables"]:
            self.assertEqual((v["status"], v["values"], v["comparison"]["tier"], v["comparison"]["n"]), ("ok", [None] * 4, "values_only", 0))
        self.assertNotIn("secret", json.dumps(d))
        self.assertTrue(all(w["notes"] == [api_stats_compare.FAILED_WALK] for w in d["walks"]))

    def test_a_failure_while_comparing_one_variable_is_isolated_to_it(self):
        real = stats.compare_groups
        calls = []

        def flaky(a, b, **kw):
            calls.append(1)
            if len(calls) == 2:
                raise stats.StatsError("This measure cannot be compared: a made-up reason.")
            if len(calls) == 3:
                raise ValueError("internal detail D:\\data\\secret")
            return real(a, b, **kw)
        with mock.patch.object(stats, "compare_groups", side_effect=flaky):
            d = self.compare({"design": "groups", "groups": [self.rids[:3], self.rids[3:6]], "variables": ["fixations_per_min", "blinks_per_min", "fixation_mean_ms", "worn_fraction"]})
        contract.assert_ok(cs.check_compare(d, "groups", n_walks=6, n_variables=4))
        self.assertEqual([v["status"] for v in d["variables"]], ["ok", "failed", "failed", "ok"])
        self.assertEqual(d["variables"][1]["message"], "This measure cannot be compared: a made-up reason.")
        self.assertEqual(d["variables"][2]["message"], api_stats_compare.FAILED_VARIABLE)
        self.assertNotIn("secret", json.dumps(d))
        self.assertEqual(d["holm"]["family_size"], 2)                                                  # only the measures that were compared count in the family

    # ---- warnings about one person
    def test_walks_of_one_person_are_flagged_in_groups_and_in_pairs(self):
        # P01 twice (two dates), P02 .. P05, and one walk outside the study layout
        with FakeWorld(walks_layout(["P01", "P01", "P02", "P03", "P04", "P05", "Somewhere"]), [dict(fix=float(i)) for i in range(7)]) as w:
            def post(body):
                d = w.live.post("api/stats/compare", body).json()
                return sorted(x["code"] for x in d["warnings"]), d
            r = w.rids
            # the first two entries have the same folder name P01 but different dates, so they are two walks of one person
            got, d = post({"design": "groups", "groups": [[r[0], r[1]], [r[2], r[3]]], "variables": ["fixations_per_min"]})
            self.assertEqual(got, ["repeated_participant"])
            self.assertIn("Participant P01 has 2 walks in group A", d["warnings"][0]["text"])
            self.assertIn(stats.INDEPENDENCE_SENTENCE, d["notes"])
            got, d = post({"design": "groups", "groups": [[r[0], r[2]], [r[1], r[3]]], "variables": ["fixations_per_min"]})
            self.assertEqual(got, ["participant_in_both_groups"])
            got, d = post({"design": "groups", "groups": [[r[0], r[2]], [r[3], r[4]]], "variables": ["fixations_per_min"]})
            self.assertEqual(got, [])
            self.assertNotIn(stats.INDEPENDENCE_SENTENCE, d["notes"])
            got, d = post({"design": "groups", "groups": [[r[0], r[2]], [r[3], r[6]]], "variables": ["fixations_per_min"]})
            self.assertEqual(got, ["participant_unknown"])                                         # one walk outside the study layout: GazeWake cannot know
            self.assertIn("cannot tell from the folder names", d["warnings"][0]["text"])
            # pairs: the same person on both sides of one pair is the point of a pair; the same person in two pairs is not independent
            got, d = post({"design": "paired", "pairs": [[r[0], r[1]], [r[2], r[3]]], "variables": ["fixations_per_min"]})
            self.assertEqual(got, [])
            got, d = post({"design": "paired", "pairs": [[r[0], r[2]], [r[1], r[3]]], "variables": ["fixations_per_min"]})
            self.assertEqual(got, ["repeated_participant"])
            self.assertIn("appears in 2 different pairs", d["warnings"][0]["text"])

    def test_two_copies_of_one_recording_are_told_apart_from_two_walks(self):
        with FakeWorld(walks_layout(["P01", "P02", "P03"]), [dict(fix=1.0)] * 3) as w:
            w.recording_of[w.rids[1]] = w.recording_of[w.rids[0]]                                   # two library entries of one export
            d = w.live.post("api/stats/compare", {"design": "groups", "groups": [[w.rids[0]], [w.rids[1], w.rids[2]]], "variables": ["fixations_per_min"]}).json()
        self.assertIn("same_recording", {x["code"] for x in d["warnings"]})
        self.assertIn(stats.INDEPENDENCE_SENTENCE, d["notes"])

    # ---- the gates
    def test_a_walk_that_is_unknown_repeated_or_in_both_groups_is_refused_with_a_plain_400(self):
        r = self.rids
        base = {"design": "groups", "variables": ["fixations_per_min"]}
        for groups, code in (([[r[0], "0123456789abcdef"], [r[1]]], "unknown_walk"), ([[r[0], r[0]], [r[1]]], "repeated_walk"), ([[r[0]], [r[1], r[1]]], "repeated_walk"),
                             ([[r[0], r[1]], [r[1], r[2]]], "walk_in_both_groups"), ([[], [r[1]]], "empty_group"), ([[r[0]], []], "empty_group"), ([[], []], "empty_group"),
                             ([[r[0]]], "bad_groups"), ([[r[0]], [r[1]], [r[2]]], "bad_groups"), ("x", "bad_groups"), ([[r[0], 5], [r[1]]], "bad_walk"),
                             ([[r[0], [r[1]]], [r[2]]], "bad_walk"), ([[r[0], {"a": 1}], [r[2]]], "bad_walk"), ([r[0], [r[1]]], "bad_walk"), ([[r[0].upper()], [r[1]]], "unknown_walk"),
                             ([[None], [r[1]]], "bad_walk"), ([[r[0], "x" * 5000], [r[1]]], "unknown_walk")):
            with self.subTest(groups=str(groups)[:60]):
                gate(self, self.live.post("api/stats/compare", dict(base, groups=groups)), code)
        for pairs, code in (([[r[0], r[1]], [r[1], r[2]]], "repeated_walk"), ([[r[0], r[0]]], "repeated_walk"), ([], "no_pairs"), ([[r[0]]], "bad_pairs"), ([[r[0], r[1], r[2]]], "bad_pairs"),
                            ("x", "bad_pairs"), ([[r[0], "0123456789abcdef"]], "unknown_walk"), ([[r[0], 7]], "bad_walk"), ([r[0]], "bad_pairs")):
            with self.subTest(pairs=str(pairs)[:60]):
                gate(self, self.live.post("api/stats/compare", {"design": "paired", "variables": ["fixations_per_min"], "pairs": pairs}), code)

    def test_more_than_forty_walks_are_refused_before_any_recording_is_opened(self):
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(42)]), [dict(fix=float(i)) for i in range(42)]) as w:
            opened = []
            original = w.factory
            w.live.srv.registry.factory = lambda entry: (opened.append(entry.rid), original(entry))[1]
            r = w.rids
            body = {"design": "groups", "variables": ["fixations_per_min"]}
            gate(self, w.live.post("api/stats/compare", dict(body, groups=[r[:20], r[20:41]])), "too_many_walks")           # 41 distinct, valid walks
            gate(self, w.live.post("api/stats/compare", dict(body, groups=[r[:41], r[41:]])), "too_many_walks")
            gate(self, w.live.post("api/stats/compare", {"design": "paired", "variables": ["fixations_per_min"], "pairs": [[r[2 * i], r[2 * i + 1]] for i in range(21)]}), "too_many_walks")
            gate(self, w.live.post("api/stats/compare", dict(body, groups=[r[:41], [r[0]] * 3])), "too_many_walks")
            self.assertEqual(opened, [])
            ok = w.live.post("api/stats/compare", dict(body, groups=[r[:20], r[20:40]]))                                    # exactly 40 is fine
            self.assertEqual(ok.status, 200, ok.body[:200])
            self.assertEqual(len(opened), 40)

    def test_the_other_gates_of_the_body_are_plain_400s_too(self):
        r = self.rids
        good = {"design": "groups", "groups": [r[:2], r[2:4]], "variables": ["fixations_per_min"]}
        cases = [({"design": "triples"}, "bad_design"), ({}, "bad_design"), (dict(good, variables=[]), "bad_variables"), (dict(good, variables="fixations_per_min"), "bad_variables"),
                 (dict(good, variables=["nope"]), "unknown_variable"), (dict(good, variables=["fixations_per_min", "fixations_per_min"]), "bad_variables"),
                 (dict(good, variables=[5]), "bad_variables"), (dict(good, variables=[""]), "bad_variables"), (dict(good, variables=["signal:"]), "unknown_variable"),
                 (dict(good, variables=["x" * 161]), "bad_variables"), (dict(good, variables=list(tidy.FIXED_NAMES[:13])), "too_many_variables"),
                 (dict(good, stretch="park"), "bad_stretch"), (dict(good, stretch={"label": ""}), "bad_stretch"), (dict(good, stretch={"label": "x" * 201}), "bad_stretch"),
                 (dict(good, stretch={"label": 5}), "bad_stretch"), (dict(good, stretch={"label": "a", "other": 1}), "bad_stretch"), (dict(good, style="tsv"), "bad_style"),
                 ([1, 2], "bad_request"), ("text", "bad_request"), (5, "bad_request"), (None, "bad_request")]
        for body, code in cases:
            with self.subTest(body=str(body)[:70]):
                gate(self, self.live.post("api/stats/compare", body), code)
        self.assertEqual(self.live.post("api/stats/compare", dict(good, variables=list(tidy.FIXED_NAMES[:12]))).status, 200)        # exactly 12 is fine
        self.assertEqual(self.live.post("api/stats/compare", dict(good, stretch=None, style="csv")).status, 200)

    def test_the_body_is_read_first_and_a_foreign_page_cannot_start_a_comparison(self):
        problems = contract.check_write_route_guarded(lambda m, rel, body, headers: self.live.call(m, rel, body=body, headers=headers), "api/stats/compare", self.live.origin)
        contract.assert_ok(problems)
        self.assertEqual(self.live.get("api/stats/compare").status, 405)
        r = self.live.call("POST", "api/stats/compare", body="not json", headers={"Content-Type": "application/json", "Origin": self.live.origin})
        self.assertEqual(r.status, 400)
        self.assertEqual(self.live.call("POST", "api/stats/compare", body="{}", headers={"Content-Type": "text/plain", "Origin": self.live.origin}).status, 415)
        too_big = "[" + "0," * 600_000 + "0]"
        gate(self, self.live.call("POST", "api/stats/compare", body=too_big, headers={"Content-Type": "application/json", "Origin": self.live.origin}), "body_too_large")     # the server's 1 MB limit, as a plain 400

    def test_the_worst_case_request_is_far_longer_than_a_query_may_be_and_still_works(self):
        """40 walks, 12 measures (five of them signals with 105-character ids), a 200-character label with non-ASCII letters: well over the 2000 characters that an
        address may have, which is why the comparison is a POST with a JSON body."""
        sid = lambda k: "x" * 103 + f"{k:02d}"                                                        # noqa: E731  the longest id an imported signal can have: 105 characters
        signals = [(sid(k), 50.0 + k) for k in range(5)]
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(40)]), [dict(fix=float(i), signals=signals) for i in range(40)]) as w:
            label = ("ä" * 100) + ("é" * 100)
            for rid in w.rids[:3]:
                w.live.srv.registry.store(rid).replace([{"id": "n1", "lane": "Annotation", "label": label, "t0_ms": 1000.0, "t1_ms": 61000.0, "note": ""}], None)
            fixed = ["gaze_samples", "worn_fraction", "valid_fraction", "fixation_count", "fixations_per_min", "fixation_mean_ms", "saccade_count"]
            variables = fixed + ["signal:" + sid(k) for k in range(5)]
            body = {"design": "groups", "groups": [w.rids[:20], w.rids[20:]], "variables": variables, "style": "excel_de"}
            r = w.live.post("api/stats/compare", body)                                                # a walk is its counted walk
            self.assertEqual(r.status, 200, r.body[:300])
            d = r.json()
            contract.assert_ok(cs.check_compare(d, "groups", n_walks=40, n_variables=12))
            self.assertEqual(d["variables"][7]["values"], [50.0] * 40)
            self.assertEqual(d["variables"][11]["label"], "Signal: mean")
            self.assertEqual(d["variables"][0]["comparison"]["n_a"], 20)
            # with the 200-character label (non-ASCII letters are written as \uXXXX in JSON: 1200 characters) the request is far over the 2000 characters of an address
            body = dict(body, stretch={"label": label})
            self.assertGreater(len(json.dumps(body)), routes.MAX_QUERY_CHARS)
            r = w.live.post("api/stats/compare", body)
            self.assertEqual(r.status, 200, r.body[:300])
            d = r.json()
            self.assertEqual(d["stretch"], {"kind": "label", "label": label})
            contract.assert_ok(cs.check_compare(d, "groups", n_walks=40, n_variables=12))
            self.assertEqual(d["variables"][4]["values"][:3], [0.0, 1.0, 2.0])                             # fixations per minute of the three walks that have the mark
            self.assertEqual(d["variables"][4]["values"][3:], [None] * 37)

    def test_the_answer_never_holds_a_recording_id(self):
        d = self.live.post("api/stats/compare", {"design": "groups", "groups": [self.rids[:5], self.rids[5:]], "variables": ["fixations_per_min", "blinks_per_min"]})
        contract.assert_ok(cs.check_no_identifiers(d.body.decode("utf-8"), rids=self.rids))
        self.assertEqual([w["participant"] for w in d.json()["walks"]], [f"P{i + 1:02d}" for i in range(10)])


class AllWalksGates(unittest.TestCase):
    def test_more_than_forty_walks_in_an_all_walks_file_are_refused_unless_the_walks_are_chosen(self):
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(42)]), [dict(fix=float(i)) for i in range(42)]) as w:
            r = w.rids
            for what in ("tidy_long.csv", "walks_wide.csv", "codebook.csv", "bundle.zip"):
                gate(self, w.live.get(f"api/stats/{what}"), "too_many_walks")
            gate(self, w.live.get(f"api/stats/walks_wide.csv?a={','.join(r[:21])}&b={','.join(r[21:42])}"), "too_many_walks")
            ok = w.live.get(f"api/stats/walks_wide.csv?a={','.join(r[:20])}&b={','.join(r[20:40])}")                  # exactly 40 chosen: fine
            self.assertEqual(ok.status, 200, ok.body[:200])
            contract.assert_ok(cs.check_wide(ok.body))
            rows = long_rows(ok.body)
            self.assertEqual({row["walk_no"] for row in rows}, {str(i) for i in range(1, 41)})
            self.assertEqual({row["group"] for row in rows}, {"A", "B"})
            self.assertEqual({row["flag"] for row in rows}, {"", "no_walk"})                                           # the fake walks have no walk; no area flag on walks without areas
            self.assertEqual(w.live.get(f"api/rec/{r[41]}/export/walks_wide.csv").status, 200)                          # one walk of the 42 on its own is fine

    def test_a_library_of_forty_walks_can_be_exported_whole(self):
        with FakeWorld(walks_layout([f"P{i + 1:02d}" for i in range(40)]), [dict(fix=float(i)) for i in range(40)]) as w:
            ok = w.live.get("api/stats/tidy_long.csv")
            self.assertEqual(ok.status, 200)
            contract.assert_ok(cs.check_long(ok.body))
            self.assertEqual(len({row["walk_key"] for row in long_rows(ok.body)}), 40)


def Fraction_of(pair):
    from fractions import Fraction
    return Fraction(pair[0], pair[1])


if __name__ == "__main__":
    unittest.main()
