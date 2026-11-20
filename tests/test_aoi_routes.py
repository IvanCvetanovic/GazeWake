"""The routes of the areas of interest (gazewake/api_aoi.py) on a REAL in-process server with synthetic exports: GET and PUT of the areas, the numbers, the heat
map, aoi.csv, the caches, the limits, and that nothing in an answer names a person, a recording or a place on the disk. Synthetic data only.

Expected numbers are worked out here from the rows of the gaze table that the test writes itself (a closed-form path, see Truth) and from the generator's own
list of fixations, with the arithmetic in a comment; the numbers of the engine are never used to judge the routes. The engine itself is tested in tests/test_aoi.py
(hand vectors, an independent oracle) and the store in tests/test_aoi_store.py: what is tested here is the plumbing, the window rules, the caches and the files.
The world below: recording A (60 s, with a walk from a database; its export exists twice, two library entries of one recording), recording B (40 s, no walk).
Run:  python -I -B -X utf8 tests/test_aoi_routes.py"""
import copy
import csv
import http.client
import io
import json
import math
import os
import random
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from array import array
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_aoi  # noqa: E402
import synthetic  # noqa: E402
from test_aoi_store import maximal_document  # noqa: E402
from gazewake import annotations, aoi, api_aoi, features, library, metrics, routes, server  # noqa: E402
from gazewake.neon import NeonError  # noqa: E402
from gazewake.session import Session  # noqa: E402

BLINK = "Samples taken during blinks are not counted, even when the yellow dot is inside the outline."
STANDING = ("rest on a match between the gaze position and the camera picture", "may be off")
WALK_OUTSIDE = "The walk lies outside the recording (check the time shift of the phone GPS in the Alignment tab), so the whole recording is used."
S = {}                                                # the world, filled by setUpModule


# ---------------------------------------------------------------------------------------------------------------------------------
# small tools
# ---------------------------------------------------------------------------------------------------------------------------------
def f32(v: float) -> float:
    """The value as the session holds it (the gaze table keeps positions as 32-bit floats)."""
    return struct.unpack("<f", struct.pack("<f", v))[0]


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
        data = r.read()
        out = Reply(r.status, data, dict(r.getheaders()))
        c.close()
        return out

    def get(self, rel: str) -> Reply:
        return self.call("GET", rel)

    def put(self, rel: str, obj=None, raw=None, headers=None) -> Reply:
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps(obj, separators=(",", ":"))
        return self.call("PUT", rel, body=body, headers=h)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def still(aid: str, label: str, points, t0: float, t1: float) -> dict:
    """An area whose shape does not change between two keyframes."""
    return {"id": aid, "label": label, "keyframes": [{"t_ms": round(t0, 3), "gap_after": False, "points": points}, {"t_ms": round(t1, 3), "gap_after": False, "points": points}]}


def r1(v: float) -> float:
    return round(v, 1)


# ---------------------------------------------------------------------------------------------------------------------------------
# the gaze path and the expectations worked out from it
# ---------------------------------------------------------------------------------------------------------------------------------
class Truth:
    """The rows of the replacement gaze table (a closed-form path) and the generator's fixations, as the test wrote them, and the arithmetic of the numbers.

    Path (the circle of tools/make_synthetic_video.py): for a sample at t seconds, x = W (0.15 + 0.7 ((t / 6) mod 1)), y = 0.4 H + 40 sin(3 t); a sample in a blink
    gets the made-up position (0.5 W + i mod 7, 0.97 H - i mod 5) that the generator uses for the blink samples.
    """

    def __init__(self, exp: dict, W: int, H: int):
        self.W, self.H, self.exp = W, H, exp
        self.rows = []                                       # (ns, x, y, worn, blink) as written
        for i, ns in enumerate(exp["gaze_ns"]):
            ts = (ns - exp["start_ns"]) / 1e6 / 1000.0
            if exp["gaze_blink"][i]:
                x, y = 0.5 * W + i % 7, 0.97 * H - i % 5
            else:
                x, y = W * (0.15 + 0.7 * ((ts / 6.0) % 1.0)), H * 0.4 + 40.0 * math.sin(3.0 * ts)
            self.rows.append((ns, round(x, 3), round(y, 3), exp["gaze_worn"][i], 1 if exp["gaze_blink"][i] else 0))
        self.t = [(r[0] - exp["start_ns"]) / 1e6 for r in self.rows]
        self.x, self.y = [f32(r[1]) for r in self.rows], [f32(r[2]) for r in self.rows]
        self.valid = [bool(r[3]) and not r[4] and 0 <= self.x[i] < W and 0 <= self.y[i] < H for i, r in enumerate(self.rows)]
        gaps = [b - a for a, b in zip(self.t, self.t[1:])]
        median = statistics.median(gaps)
        cap = max(20.0, 4.0 * median)                        # the dwell cap: the larger of 20 ms and four typical gaps
        n = len(self.t)
        self.weight = [min(self.t[i + 1] - self.t[i], cap) if i + 1 < n else min(median, cap) for i in range(n)]
        self.duration = exp["duration_ns"] / 1e6
        self.fixes = [((f["start_ns"] - exp["start_ns"]) / 1e6, (f["end_ns"] - exp["start_ns"]) / 1e6, f["duration_ms"], f["x_px"], f["y_px"]) for f in exp["fixations"]]

    def csv_bytes(self) -> bytes:
        lines = [",".join(synthetic.GAZE_HEADER)]
        for ns, x, y, worn, blink in self.rows:
            lines.append(f"sect,rec,{ns},{x},{y},{x - 3:.3f},{y:.3f},{x + 3:.3f},{y:.3f},{worn},,{blink or ''},0.000,0.000")
        return ("\n".join(lines) + "\n").encode("utf-8")

    def window(self, a: float, b: float) -> list[int]:
        return [i for i, t in enumerate(self.t) if a <= t < b]

    def numbers(self, box, a: float, b: float, first: float = 0.0, last: float | None = None) -> tuple[dict, dict]:
        """What an area that is the rectangle box = (x0, y0, x1, y1) between its first and its last keyframe (closed in time) must report for the stretch [a, b):
        a rectangle contains x0 <= x < x1 and y0 <= y < y1, so a sample on its right or lower edge is outside (the edge rule of the module text of aoi.py)."""
        last = self.duration if last is None else last
        x0, y0, x1, y1 = box
        idx = self.window(a, b)
        valid = [i for i in idx if self.valid[i]]
        present = [i for i in valid if first <= self.t[i] <= last]
        hits = [i for i in present if x0 <= self.x[i] < x1 and y0 <= self.y[i] < y1]
        starts = [f for f in self.fixes if a <= f[0] < b]
        in_picture = [f for f in starts if 0 <= f[3] < self.W and 0 <= f[4] < self.H]
        mids = [(f[0] + f[1]) / 2.0 for f in starts]
        flags = [first <= m <= last and 0 <= f[3] < self.W and 0 <= f[4] < self.H and x0 <= f[3] < x1 and y0 <= f[4] < y1 for f, m in zip(starts, mids)]
        inside = [f for f, ok in zip(starts, flags) if ok]
        visits = sum(1 for k, ok in enumerate(flags) if ok and (k == 0 or not flags[k - 1]))
        zero = max(a, first) if last >= a and first < b else None                           # the later of the start of the stretch and the first moment in view
        out = {"present_s": max(0.0, min(b, last) - max(a, first)) / 1000.0, "valid_samples_present": len(present), "hit_samples": len(hits),
               "share_of_view_in_area": len(hits) / len(present) if present else None, "gaze_share_fraction": len(hits) / len(valid) if valid else None,
               "dwell_ms": math.fsum(self.weight[i] for i in hits), "fixations_while_present": sum(1 for f, m in zip(starts, mids) if first <= m <= last and f in in_picture),
               "total_fixations": len(inside), "total_fixation_duration_ms": math.fsum(f[2] for f in inside),
               "average_fixation_duration_ms": math.fsum(f[2] for f in inside) / len(inside) if inside else None,
               "time_to_first_fixation_ms": max(0.0, inside[0][0] - zero) if inside and zero is not None else None,
               "ttff_zero_ms": zero, "visits": visits, "revisits": max(0, visits - 1)}
        return out, {"samples": len(idx), "valid": len(valid), "fixations_in_window": len(starts)}


def build_world():
    tmp = tempfile.TemporaryDirectory(prefix="gw aoi routes ")
    root = Path(tmp.name)
    S["tmp"] = tmp
    base = root / "base"
    base.mkdir()
    exp_a = synthetic.build_export_zip(base / "a.zip", seconds=60, deflate=False, blink_cells="keep", seed=1)
    exp_b = synthetic.build_export_zip(base / "b.zip", seconds=40, deflate=False, blink_cells="keep", seed=2)
    probe = Session.open(str(base / "a.zip"), tz="UTC")
    W, H = probe.neon.gaze().width_px, probe.neon.gaze().height_px           # 1600 x 1200 for random video bytes, the picture of the clip when GAZEWAKE_TEST_CLIP is set
    S.update(W=W, H=H, exp_a=exp_a, exp_b=exp_b, truth_a=Truth(exp_a, W, H), truth_b=Truth(exp_b, W, H))
    layout = [("SampleWalks/270720/P01", "a", exp_a), ("SampleWalks/270721/P02", "a", exp_a), ("Bare/270722/P03", "b", exp_b)]
    for where, which, _ in layout:
        folder = root / where / "eyetracker"
        folder.mkdir(parents=True)
        synthetic.replace_member(base / f"{which}.zip", folder / "export.zip", "gaze.csv", S["truth_a" if which == "a" else "truth_b"].csv_bytes())
    db = synthetic.build_urban_heat_db(root / "urban_heat.sqlite", export=exp_a)
    S["root"], S["db"] = root, db
    entries = list(library.scan(str(root / "SampleWalks"), db_path=str(root / "urban_heat.sqlite"))) + list(library.scan(str(root / "Bare")))
    S["live"] = live = Live(entries, root / "notes")
    by_label = {e.label.split(" - ")[0]: e.rid for e in entries}
    S["rid_a"], S["rid_a2"], S["rid_b"] = by_label["P01"], by_label["P02"], by_label["P03"]
    S["notes_dir"] = root / "notes"
    if not (S["truth_a"].rows and S["truth_b"].rows):
        raise AssertionError("the synthetic export has no gaze rows")


def setUpModule():
    build_world()
    live, a, b = S["live"], S["rid_a"], S["rid_b"]
    T, TB = S["truth_a"].duration, S["truth_b"].duration
    # marks on the timeline of A: a point (no end) at 10 s, a stretch 20 s to 30 s, one that reaches past the end, one entirely outside the recording
    note = lambda i, t0, t1, label: {"id": f"n{i}", "lane": "Annotation", "label": label, "t0_ms": t0, "t1_ms": t1, "note": "+ a note" if i == 1 else ""}
    items_a = [note(1, 10000.0, None, "=1+1 crossing"), note(2, 20000.0, 30000.0, "crossing two"), note(3, 900000.0, 910000.0, "after the end"),
               note(4, T - 5000.0, T + 10000.0, "at the end")]
    r = live.put(f"api/rec/{a}/annotations", {"revision": 0, "items": items_a})
    assert r.status == 200, r.body
    r = live.put(f"api/rec/{b}/annotations", {"revision": 0, "items": [note(1, 8000.0, None, "a mark"), note(2, TB + 5000.0, TB + 9000.0, "outside")]})
    assert r.status == 200, r.body


def tearDownModule():
    S["live"].close()
    S["tmp"].cleanup()


def standard_areas(T: float) -> list[dict]:
    """Four areas for the whole recording (two keyframes with the same corners): a band around the path, the left half of the picture, a band far below the path, and
    a small box where the made-up positions of the blink samples are."""
    W, H = S["W"], S["H"]
    return [still("wide0001", "Wide band", rect(r1(0.1 * W), r1(0.4 * H - 60), r1(0.9 * W), r1(0.4 * H + 60)), 0.0, T),
            still("left0002", "Left half", rect(0.0, 0.0, r1(0.5 * W), float(H)), 0.0, T),
            still("away0003", "Far below", rect(r1(0.1 * W), r1(0.7 * H - 60), r1(0.9 * W), r1(0.7 * H + 60)), 0.0, T),
            still("blnk0004", "Blink spot", rect(r1(0.5 * W - 5), r1(0.97 * H - 10), r1(0.5 * W + 10), r1(0.97 * H + 5)), 0.0, T)]


def box_of(area: dict) -> tuple:
    pts = area["keyframes"][0]["points"]
    return pts[0][0], pts[0][1], pts[2][0], pts[2][1]


class WithAreas(unittest.TestCase):
    """Base: the live server, recording A (rid) with the four standard areas saved before each test."""
    live: Live

    @classmethod
    def setUpClass(cls):
        cls.live, cls.rid, cls.rid2, cls.bare = S["live"], S["rid_a"], S["rid_a2"], S["rid_b"]
        cls.W, cls.H, cls.ta, cls.tb = S["W"], S["H"], S["truth_a"], S["truth_b"]
        cls.areas = standard_areas(cls.ta.duration)

    def setUp(self):
        self.save(self.areas)

    def save(self, areas, rid=None, revision=None):
        r = self.live.put(f"api/rec/{rid or self.rid}/aoi", {"revision": revision, "scene_px": [self.W, self.H], "areas": areas})
        self.assertEqual(r.status, 200, r.body)
        return r.json()

    def get(self, what, rid=None):
        return self.live.get(f"api/rec/{rid or self.rid}/{what}")

    def metrics(self, query="", rid=None):
        r = self.get("aoi/metrics" + (f"?{query}" if query else ""), rid)
        self.assertEqual(r.status, 200, r.body)
        return r.json()

    def session(self, rid=None):
        return self.live.srv.registry.session(rid or self.rid)


# =====================================================================================================================
# the feature is announced and a broken module costs nothing else
# =====================================================================================================================
SUBPROCESS = r"""
import json, sys, http.client
from pathlib import Path
sys.path.insert(0, {root!r}); sys.path.insert(0, {tests!r})
sys.modules[{blocked!r}] = None                      # an import of this module now fails, as if the file were damaged or missing
import synthetic
from gazewake import library, server, routes
d = Path({work!r})
d.mkdir(parents=True, exist_ok=True)
synthetic.build_export_zip(d / "export.zip", seconds=20, deflate=False)
entries = [library.make_entry(str(d / "export.zip"), label="R")]
srv = server.GazeWakeServer(entries, annotations_dir=d / "notes")
srv.start_in_thread()
port, base, rid = srv.server_address[1], "/t/%s/" % srv.token, entries[0].rid
def get(rel):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("GET", base + rel, headers={{"Host": "127.0.0.1:%d" % port}})
    r = c.getresponse(); data = r.read(); c.close()
    return r.status, data
out = {{"features": sorted(routes.FEATURES), "session": json.loads(get("api/rec/%s/session" % rid)[1])["features"]}}
for what in ("metrics", "aoi", "aoi/metrics", "export/aoi.csv", "export/segments.csv"):
    out[what] = get("api/rec/%s/%s" % (rid, what))[0]
print(json.dumps(out))
srv.shutdown(); srv.server_close()
"""


class Registration(unittest.TestCase):
    def test_the_feature_is_announced_in_every_session_and_is_a_built_in_one(self):
        for rid in (S["rid_a"], S["rid_a2"], S["rid_b"]):
            names = S["live"].get(f"api/rec/{rid}/session").json()["features"]
            self.assertIn("aoi", names)
            self.assertIn("metrics", names)
        self.assertIn("aoi", routes.FEATURES)
        self.assertIn("gazewake.api_aoi", features.FEATURE_MODULES)                       # one line in FEATURE_MODULES ...
        self.assertNotIn("aoi", features.OPTIONAL_FEATURES)                                # ... and not behind the optional switch
        self.assertNotIn("gazewake.api_aoi", [m for v in features.OPTIONAL_FEATURE_MODULES.values() for m in ((v,) if isinstance(v, str) else v)])

    def test_a_module_that_cannot_be_imported_costs_one_plain_line_and_nothing_else(self):
        for blocked in ("gazewake.aoi_store", "gazewake.aoi"):
            with self.subTest(blocked=blocked):
                script = SUBPROCESS.format(root=str(ROOT), tests=str(ROOT / "tests"), blocked=blocked, work=str(Path(S["tmp"].name) / ("broken " + blocked.rsplit(".", 1)[-1])))
                env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k != "GAZEWAKE_FEATURES"}
                env["GAZEWAKE_HOME"] = str(Path(S["tmp"].name) / "home")
                run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", script], capture_output=True, text=True, encoding="utf-8", env=env,
                                     stdin=subprocess.DEVNULL, timeout=120)
                self.assertEqual(run.returncode, 0, run.stderr)
                lines = [line for line in run.stderr.splitlines() if line.strip()]
                self.assertEqual(len(lines), 1, run.stderr)
                self.assertRegex(lines[0], r"^GazeWake: the feature 'api_aoi' could not be loaded \((ImportError|ModuleNotFoundError)\); the rest works\.$")
                out = json.loads(run.stdout.strip().splitlines()[-1])
                self.assertNotIn("aoi", out["features"])                                   # no feature name, no tab ...
                self.assertNotIn("aoi", out["session"])
                self.assertEqual(out["aoi"], 404)                                          # ... and no route (the ordinary 404 for an address that does not exist)
                self.assertEqual((out["aoi/metrics"], out["export/aoi.csv"]), (404, 404))
                self.assertIn("metrics", out["session"])                                   # the rest of the program works
                self.assertEqual((out["metrics"], out["export/segments.csv"]), (200, 200))


# =====================================================================================================================
# GET and PUT of the areas
# =====================================================================================================================
class Document(WithAreas):
    def test_a_recording_without_areas_answers_an_empty_list_at_revision_0_and_a_read_writes_nothing(self):
        tmp = tempfile.TemporaryDirectory(prefix="gw aoi fresh ")
        self.addCleanup(tmp.cleanup)
        notes = Path(tmp.name) / "notes"
        entry = library.scan(str(Path(S["root"]) / "Bare"))[0]
        live = Live([entry], notes)
        self.addCleanup(live.close)
        rid = entry.rid
        got = live.get(f"api/rec/{rid}/aoi")
        self.assertEqual(got.status, 200)
        d = got.json()
        contract.assert_ok(contract_aoi.check_aoi_document(d, (self.W, self.H)))
        self.assertEqual((d["version"], d["revision"], d["scene_px"], d["areas"], d["notes"]), (1, 0, [self.W, self.H], [], []))
        self.assertEqual(d["limits"], {"areas": 30, "points_min": 3, "points_max": 24, "bytes": 900000, "label_chars": 60})
        self.assertEqual(got.headers["content-type"], "application/json")
        self.assertEqual(live.get(f"api/rec/{rid}/aoi/metrics").status, 200)
        self.assertEqual(live.get(f"api/rec/{rid}/aoi/heatmap?aoi=abcd").status, 400)
        self.assertEqual(live.get(f"api/rec/{rid}/export/aoi.csv").status, 200)
        self.assertFalse(notes.exists(), "a read created the notes folder or a file in it")

    def test_a_put_is_answered_with_the_cleaned_document_which_is_what_the_next_get_says(self):
        points = [[100.26, 100.04], [200.0, 100.0], [200.0, 200.0], [-0.0, 200.0]]
        sent = {"id": "door1", "label": "Door", "keyframes": [{"t_ms": 1000.0004, "points": points}, {"t_ms": 2000.0, "gap_after": False, "points": points}]}
        saved = self.save([sent])
        contract.assert_ok(contract_aoi.check_aoi_document(saved, (self.W, self.H)))
        # points are rounded to 0.1 px (100.26 -> 100.3, 100.04 -> 100.0, -0.0 -> 0.0), t_ms to 0.001 ms (1000.0004 -> 1000.0), a missing gap_after is written as false
        self.assertEqual(saved["areas"], [{"id": "door1", "label": "Door", "keyframes": [
            {"t_ms": 1000.0, "gap_after": False, "points": [[100.3, 100.0], [200.0, 100.0], [200.0, 200.0], [0.0, 200.0]]},
            {"t_ms": 2000.0, "gap_after": False, "points": [[100.3, 100.0], [200.0, 100.0], [200.0, 200.0], [0.0, 200.0]]}]}])
        again = self.get("aoi")
        self.assertEqual(again.json(), saved)
        self.assertEqual(self.live.put(f"api/rec/{self.rid}/aoi", {"revision": saved["revision"], "scene_px": [self.W, self.H], "areas": saved["areas"]}).json()["areas"], saved["areas"])

    def test_a_gap_mark_on_the_last_keyframe_is_saved_as_false_and_a_blank_label_as_the_empty_label(self):
        # the editor lets the person mark the final keyframe "leaves the picture after this"; nothing follows it, so the save is not refused: the mark is cleared
        sq = rect(100.0, 100.0, 200.0, 200.0)
        marked = {"id": "gapa0001", "label": "Marked", "keyframes": [{"t_ms": 1000.0, "gap_after": True, "points": sq}, {"t_ms": 2000.0, "gap_after": False, "points": sq},
                                                                       {"t_ms": 3000.0, "gap_after": True, "points": sq}]}
        blank = {"id": "blank001", "label": "\u200b  ", "keyframes": [{"t_ms": 1000.0, "gap_after": True, "points": sq}]}
        saved = self.save([marked, blank])
        self.assertEqual([k["gap_after"] for k in saved["areas"][0]["keyframes"]], [True, False, False])        # the real gap stays, the last mark is cleared
        self.assertEqual([k["gap_after"] for k in saved["areas"][1]["keyframes"]], [False])
        self.assertEqual(saved["areas"][1]["label"], "")
        contract.assert_ok(contract_aoi.check_aoi_document(saved, (self.W, self.H)))
        self.assertEqual(self.get("aoi").json(), saved)
        m = self.metrics("t0=0&t1=5000")                                                     # and the numbers run: two runs of the first area, a blank label
        self.assertEqual([a["label"] for a in m["areas"]], ["Marked", ""])
        contract.assert_ok(contract_aoi.check_aoi_metrics(m))

    def test_revisions_count_up_a_stale_one_is_a_409_with_the_current_revision_and_a_null_overwrites(self):
        start = self.get("aoi").json()["revision"]
        two = self.areas[:2]
        r2 = self.save(two, revision=start)
        self.assertEqual(r2["revision"], start + 1)
        stale = self.live.put(f"api/rec/{self.rid}/aoi", {"revision": start, "scene_px": [self.W, self.H], "areas": self.areas})
        self.assertEqual(stale.status, 409)
        body = stale.json()
        self.assertEqual(body["revision"], start + 1)
        self.assertEqual(body["code"], "conflict")
        contract.assert_ok(contract.check_gate_response(stale))
        contract.assert_ok(contract.check_wording(body["error"], where="error"))
        self.assertEqual(self.get("aoi").json()["areas"], two)                              # nothing was written by the refused request
        over = self.save(self.areas[:3], revision=None)                                     # null = overwrite without asking; the revision still counts up
        self.assertEqual(over["revision"], start + 2)

    def test_two_library_entries_of_one_export_share_one_set_of_areas(self):
        self.assertNotEqual(self.rid, self.rid2)
        first = self.save(self.areas[:2])
        self.assertEqual(self.get("aoi", self.rid2).json(), first)                          # the other entry shows the very same document ...
        stale = self.live.put(f"api/rec/{self.rid2}/aoi", {"revision": first["revision"] - 1, "scene_px": [self.W, self.H], "areas": []})
        self.assertEqual((stale.status, stale.json()["revision"]), (409, first["revision"]))      # ... and clashes with it
        self.save(self.areas[:1], rid=self.rid2, revision=first["revision"])
        self.assertEqual([a["id"] for a in self.get("aoi").json()["areas"]], ["wide0001"])

    def test_every_broken_document_is_a_400_with_a_sentence_that_names_the_area_and_nothing_is_written(self):
        W, H = self.W, self.H
        good = self.areas[0]
        sq = rect(100.0, 100.0, 200.0, 200.0)

        def one(**over):
            a = json.loads(json.dumps(good))
            a.update(over)
            return a
        kf = lambda **o: {"t_ms": 1000.0, "gap_after": False, "points": sq, **o}
        cases = [
            ("two corners", [one(keyframes=[kf(points=sq[:2])])], "invalid_areas", ("Wide band", "corners")),
            ("25 corners", [one(keyframes=[kf(points=[[100.0 + i, 100.0 + (i % 5)] for i in range(25)])])], "invalid_areas", ("Wide band", "25 corners")),
            ("times not increasing", [one(keyframes=[kf(t_ms=2000.0), kf(t_ms=1000.0)])], "invalid_areas", ("Wide band", "increase")),
            ("corners differ between keyframes", [one(keyframes=[kf(), kf(t_ms=2000.0, points=sq[:3])])], "invalid_areas", ("Wide band", "same number of corners")),
            ("an id in capitals", [one(id="ABCD")], "invalid_areas", ("Wide band", "id")),
            ("the same id twice", [good, one(label="Twin")], "invalid_areas", ("Twin", "same id")),
            ("a label of 61 characters", [one(label="x" * 61)], "invalid_areas", ("61", "60")),
            ("a control character in the label", [one(label="two\nlines")], "invalid_areas", ("control character",)),
            ("a field that is not known (area)", [one(colour="red")], "invalid_areas", ("Wide band", "colour")),
            ("a field that is not known (keyframe)", [one(keyframes=[kf(frame=3)])], "invalid_areas", ("Wide band", "frame")),
            ("a corner outside the allowed range", [one(keyframes=[kf(points=[[100.0, 100.0], [200.0, 100.0], [3.0 * W, 200.0]])])], "invalid_areas", ("Wide band", "too far")),
            ("a gap mark that is not true or false", [one(keyframes=[kf(), kf(t_ms=2000.0, gap_after="yes")])], "invalid_areas", ("Wide band", "true or false")),
            ("a text direction mark in the label", [one(label="two\u202elines")], "invalid_areas", ("control character",)),
            ("no keyframe", [one(keyframes=[])], "invalid_areas", ("Wide band", "keyframe")),
            ("31 areas", [{**one(), "id": f"area{i:04d}"} for i in range(31)], "invalid_areas", ("31", "30")),
        ]
        before = self.get("aoi").json()
        for name, areas, code, words in cases:
            with self.subTest(name):
                r = self.live.put(f"api/rec/{self.rid}/aoi", {"revision": before["revision"], "scene_px": [W, H], "areas": areas})
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                body = r.json()
                self.assertEqual(body["code"], code)
                for word in words:
                    self.assertIn(word, body["error"])
                contract.assert_ok(contract.check_wording(body["error"], where="error"))         # no banned word; a sentence that interprets carries a hedge
                contract.assert_ok(contract_aoi.check_no_identifiers(body["error"]))
        mismatch = self.live.put(f"api/rec/{self.rid}/aoi", {"revision": before["revision"], "scene_px": [W + 1, H], "areas": []})
        self.assertEqual((mismatch.status, mismatch.json()["code"]), (400, "scene_mismatch"))
        self.assertIn(f"{W + 1} x {H}", mismatch.json()["error"])
        contract.assert_ok(contract.check_gate_response(mismatch))
        self.assertEqual(self.get("aoi").json(), before)                                    # no refused request wrote anything

    def test_a_request_that_is_not_shaped_right_is_a_400_with_its_own_code(self):
        url = f"api/rec/{self.rid}/aoi"
        W, H = self.W, self.H
        cases = [("no revision", {"scene_px": [W, H], "areas": []}, "bad_request"), ("no scene", {"revision": 0, "areas": []}, "bad_request"),
                 ("no areas", {"revision": 0, "scene_px": [W, H]}, "bad_request"), ("a list", [], "bad_request"),
                 ("revision as text", {"revision": "1", "scene_px": [W, H], "areas": []}, "bad_revision"),
                 ("revision true", {"revision": True, "scene_px": [W, H], "areas": []}, "bad_revision"),
                 ("revision 1.5", {"revision": 1.5, "scene_px": [W, H], "areas": []}, "bad_revision"),
                 ("revision -1", {"revision": -1, "scene_px": [W, H], "areas": []}, "bad_revision")]
        for name, body, code in cases:
            with self.subTest(name):
                r = self.live.put(url, body)
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                self.assertEqual(r.json()["code"], code)
        extra = self.live.put(url, {**self.get("aoi").json()})                              # the page must not send the GET answer back whole (limits and notes are not part of it)
        self.assertEqual(extra.status, 400)
        self.assertIn("limits", extra.json()["error"])
        r = self.live.put(url, raw='{"revision":0,"scene_px":[1,1],"areas":[NaN]}')
        self.assertEqual(r.status, 400)                                                     # NaN is not JSON (the server's own refusal)
        r = self.live.put(url, {"revision": 0, "scene_px": [W, H], "areas": []}, headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)

    def test_the_write_route_reads_its_body_first_and_checks_the_origin(self):
        def send(method, rel, body, headers):
            return self.live.call(method, rel, body=body, headers=headers)
        problems = contract.check_write_route_guarded(send, f"api/rec/{self.rid}/aoi", self.live.origin, method="PUT")
        contract.assert_ok(problems)
        foreign = self.live.put(f"api/rec/{self.rid}/aoi", {"revision": None, "scene_px": [self.W, self.H], "areas": []}, headers={"Origin": "http://evil.example"})
        self.assertEqual(foreign.status, 403)
        self.assertEqual([a["id"] for a in self.get("aoi").json()["areas"]], [a["id"] for a in self.areas])      # nothing changed
        unknown = "0123456789abcdef"
        self.assertEqual(self.live.get(f"api/rec/{unknown}/aoi").status, 404)               # an unknown recording is the ordinary 404 ...
        self.assertEqual(self.live.put(f"api/rec/{unknown}/aoi", {"revision": None, "scene_px": [1, 1], "areas": []}).status, 404)
        self.assertEqual(self.live.put(f"api/rec/{unknown}/aoi", {"revision": None, "scene_px": [1, 1], "areas": []}, headers={"Origin": "http://evil.example"}).status, 403)

    def test_the_maximal_document_goes_through_the_one_megabyte_check_and_can_be_counted(self):
        doc = maximal_document(5)
        body = json.dumps({"revision": None, "scene_px": [self.W, self.H], "areas": doc["areas"]}, separators=(",", ":")).encode("utf-8")
        self.assertGreater(len(body), 899_000)
        self.assertLessEqual(len(body), server.MAX_BODY)                                    # (the page sends compact JSON; ordinary spacing would add about 10 per cent)
        r = self.live.put(f"api/rec/{self.rid}/aoi", raw=body)
        self.assertEqual(r.status, 200, r.body[:300])
        saved = r.json()
        contract.assert_ok(contract_aoi.check_aoi_document(saved, (self.W, self.H)))
        self.assertEqual(saved["areas"], doc["areas"])                                      # (already clean: nothing was rounded)
        self.assertEqual(self.get("aoi").body, r.body)
        counted = self.metrics("t0=1000&t1=30000")                                          # 30 areas of 24 corners in view at 100 s only: nothing to test, but it must answer
        contract.assert_ok(contract_aoi.check_aoi_metrics(counted))
        self.assertEqual(len(counted["areas"]), 30)
        one_more = maximal_document(6)                                                      # 900,062 bytes of compact JSON: over the cap by 62 bytes
        big = json.dumps({"revision": None, "scene_px": [self.W, self.H], "areas": one_more["areas"]}, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(big), server.MAX_BODY)
        refused = self.live.put(f"api/rec/{self.rid}/aoi", raw=big)
        self.assertEqual((refused.status, refused.json()["code"]), (400, "too_large"))
        contract.assert_ok(contract.check_gate_response(refused))
        self.assertEqual(self.get("aoi").body, r.body)

    def test_a_damaged_file_is_set_aside_and_the_plain_note_is_shown_without_a_path(self):
        saved = self.save(self.areas[:2])
        path = S["notes_dir"] / f"aoi_{annotations.store_key(S['exp_a']['recording_id'])}.json"
        path.write_bytes(b'{"version": 1, "revision": 5, "scene_px": [1, 1], "areas": [{"id": ')        # cut off in the middle, as after a crash of another program
        d = self.get("aoi").json()
        contract.assert_ok(contract_aoi.check_aoi_document(d, (self.W, self.H)))
        self.assertEqual((d["revision"], [a["id"] for a in d["areas"]]), (saved["revision"], ["wide0001", "left0002"]))     # what the program held is kept
        self.assertEqual(len(d["notes"]), 1)
        self.assertIn("could not be read", d["notes"][0])
        self.assertIn(".bad", d["notes"][0])
        contract.assert_ok(contract_aoi.check_no_identifiers(d["notes"][0]))
        self.assertTrue(path.with_name(path.name + ".bad").is_file())                         # the damaged file is kept for a person to look at
        again = self.save(self.areas[:3], revision=d["revision"])                             # saving writes a good file again
        self.assertEqual(again["revision"], d["revision"] + 1)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["revision"], again["revision"])

    def test_a_file_replaced_by_hand_under_the_same_revision_number_is_not_mistaken_for_the_old_one(self):
        r = self.save(self.areas[:1])
        first = self.metrics("t0=1000&t1=9000")
        self.assertEqual([a["id"] for a in first["areas"]], ["wide0001"])
        path = S["notes_dir"] / f"aoi_{annotations.store_key(S['exp_a']['recording_id'])}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["revision"], r["revision"])
        data["areas"] = [self.areas[1]]                                                     # another area, the same revision number: a backup copied back, say
        path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        second = self.metrics("t0=1000&t1=9000")
        self.assertEqual([a["id"] for a in second["areas"]], ["left0002"])
        want, _ = self.ta.numbers(box_of(self.areas[1]), 1000.0, 9000.0)
        self.assertEqual(second["areas"][0]["hit_samples"], want["hit_samples"])

    def test_areas_drawn_on_another_picture_size_are_not_served_or_counted_and_a_new_save_replaces_them(self):
        self.save(self.areas[:2])
        # the file on disk is changed behind the program's back so that it says another picture size (a hand edit): the store reads it on the next request
        path = S["notes_dir"] / f"aoi_{annotations.store_key(S['exp_a']['recording_id'])}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["scene_px"] = [self.W // 2, self.H // 2]
        data["areas"] = [still("tiny0001", "Tiny", rect(1.0, 1.0, 9.0, 9.0), 0.0, 5.0)]
        path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        d = self.get("aoi").json()
        self.assertEqual((d["areas"], d["scene_px"]), ([], [self.W, self.H]))               # not served ...
        self.assertTrue(any(f"{self.W // 2} x {self.H // 2}" in n and "not shown or counted" in n for n in d["notes"]), d["notes"])
        for what in ("aoi/metrics", "export/aoi.csv"):                                      # ... and not counted
            r = self.get(what)
            self.assertEqual(r.status, 400, what)
            self.assertEqual(r.json()["code"], "scene_mismatch")
        r = self.get("aoi/heatmap?aoi=tiny0001")
        self.assertEqual((r.status, r.json()["code"]), (400, "scene_mismatch"))
        fixed = self.live.put(f"api/rec/{self.rid}/aoi", {"revision": d["revision"], "scene_px": [self.W, self.H], "areas": self.areas[:1]})
        self.assertEqual(fixed.status, 200)                                                 # saving again replaces the unusable ones
        self.assertEqual(self.get("aoi/metrics").status, 200)


# =====================================================================================================================
# the numbers
# =====================================================================================================================
class Numbers(WithAreas):
    A, B = 10000.25, 40000.25

    def check_against_truth(self, got: dict, truth: Truth, areas: list[dict], a: float, b: float, rid=None):
        """Every number of every area against the arithmetic of Truth, and the gaze block against the rows (and against metrics.compute)."""
        for area, row in zip(areas, got["areas"]):
            want, blocks = truth.numbers(box_of(area), a, b)
            with self.subTest(area=area["id"]):
                self.assertEqual((row["id"], row["label"], row["source"], row["keyframes"]), (area["id"], area["label"], "drawn", 2))
                for field, value in want.items():
                    if isinstance(value, float):
                        self.assertAlmostEqual(row[field], value, places=6, msg=field)
                    else:
                        self.assertEqual(row[field], value, field)
        self.assertEqual(got["gaze"], {"samples": blocks["samples"], "valid": blocks["valid"]})
        self.assertEqual(got["fixations_in_window"], blocks["fixations_in_window"])
        m = metrics.compute(self.session(rid), a, b)                                         # the stretch block and the count of gaze rows are metrics.compute's
        self.assertEqual(got["window"], m["window"])
        self.assertEqual(got["gaze"]["samples"], m["eye"]["gaze_samples"])

    def test_the_numbers_of_four_areas_equal_the_arithmetic_on_the_rows_of_the_path(self):
        got = self.metrics(f"t0={self.A}&t1={self.B}")
        contract.assert_ok(contract_aoi.check_aoi_metrics(got))
        self.assertEqual([r["id"] for r in got["areas"]], ["wide0001", "left0002", "away0003", "blnk0004"])
        self.check_against_truth(got, self.ta, self.areas, self.A, self.B)
        rows = {r["id"]: r for r in got["areas"]}
        wide, left, away, spot = rows["wide0001"], rows["left0002"], rows["away0003"], rows["blnk0004"]
        # sanity on the shape of the data itself (the arithmetic above is what judges the numbers): every valid sample lies on the path, so the band has a hit rate of 1,
        # the left half has about half of the samples, the band far below none
        self.assertEqual(wide["share_of_view_in_area"], 1.0)
        self.assertGreater(left["share_of_view_in_area"], 0.3)
        self.assertLess(left["share_of_view_in_area"], 0.7)
        self.assertEqual((away["hit_samples"], away["dwell_ms"], away["share_of_view_in_area"]), (0, 0.0, 0.0))
        self.assertGreater(wide["valid_samples_present"], 5000)                              # 30 s at 200 Hz = 6,000 rows, a few of them blinks or glasses-off
        self.assertEqual(wide["present_s"], 30.0)
        self.assertEqual(spot["hit_samples"], 0)
        self.assertGreater(spot["valid_samples_present"], 5000)

    def test_blink_samples_inside_an_outline_give_exactly_zero_hits_in_the_route_the_heat_map_and_the_file(self):
        t = self.ta
        spot_box = box_of(self.areas[3])
        inside_blink = [i for i in range(len(t.t)) if t.rows[i][4] and spot_box[0] <= t.x[i] < spot_box[2] and spot_box[1] <= t.y[i] < spot_box[3]]
        self.assertGreater(len(inside_blink), 40)                                            # the blink samples really lie inside the outline ...
        got = {r["id"]: r for r in self.metrics("t0=0&t1=60000")["areas"]}["blnk0004"]
        self.assertEqual((got["hit_samples"], got["dwell_ms"]), (0, 0.0))                                                  # ... and none of them counts
        hm = self.get("aoi/heatmap?aoi=blnk0004&t0=0&t1=60000").json()
        self.assertEqual((hm["n"], hm["max"]), (0, 0))
        rows = contract_aoi.csv_rows(self.get("export/aoi.csv").body)
        spot_rows = [r for r in rows[1:] if r[12] == "Blink spot"]
        self.assertTrue(spot_rows and all(r[15] == "0" for r in spot_rows))                  # hit_samples of every row of that area

    def test_the_default_stretch_is_the_counted_walk_and_a_recording_without_a_walk_is_counted_whole(self):
        s = self.session()
        w0, w1 = metrics.walk_window(s)
        got = self.metrics()
        self.assertEqual((got["window"]["t0_ms"], got["window"]["t1_ms"]), (w0, w1))
        self.check_against_truth(got, self.ta, self.areas, w0, w1)
        if metrics.walk_note(s):
            self.assertEqual(got["notes"][0], metrics.walk_note(s))                            # the sentence about the walk comes first
        self.save([still("wide0001", "Wide band", box_rect(self.areas[0]), 0.0, self.tb.duration)], rid=self.bare)
        whole = self.metrics(rid=self.bare)
        self.assertEqual((whole["window"]["t0_ms"], whole["window"]["t1_ms"]), (0.0, self.tb.duration))
        want, blocks = self.tb.numbers(box_of(self.areas[0]), 0.0, self.tb.duration)
        self.assertEqual(whole["areas"][0]["hit_samples"], want["hit_samples"])
        self.assertEqual(whole["gaze"]["valid"], blocks["valid"])
        self.assertNotIn(WALK_OUTSIDE, whole["notes"])                                       # (no walk, nothing to say about it)
        one = self.metrics("t1=30000")                                                       # a single missing end is replaced by the matching end of the default
        self.assertEqual((one["window"]["t0_ms"], one["window"]["t1_ms"]), (w0, 30000.0))

    def test_a_stretch_that_reaches_outside_the_recording_is_cut_and_says_so_and_a_bad_stretch_is_a_400(self):
        T = self.ta.duration
        cut = self.metrics("t0=-5000&t1=20000")
        self.assertEqual((cut["window"]["t0_ms"], cut["window"]["t1_ms"]), (0.0, 20000.0))
        self.assertIn("This stretch reaches outside the recording; only the part inside the recording is counted.", cut["notes"])
        self.check_against_truth(cut, self.ta, self.areas, 0.0, 20000.0)
        end = self.metrics(f"t0={T - 3000}&t1={T + 9000}")
        self.assertEqual((end["window"]["t0_ms"], end["window"]["t1_ms"]), (T - 3000.0, T))
        outside = self.metrics("t0=900000&t1=910000")
        self.assertIn("This stretch lies outside the recording, so there is nothing to count.", outside["notes"])
        self.assertEqual(outside["window"]["t0_ms"], outside["window"]["t1_ms"])
        self.assertEqual((outside["gaze"], outside["fixations_in_window"]), ({"samples": 0, "valid": 0}, 0))
        for row in outside["areas"]:
            self.assertEqual((row["valid_samples_present"], row["hit_samples"], row["present_s"], row["dwell_ms"], row["share_of_view_in_area"]), (0, 0, 0.0, 0.0, None))
        contract.assert_ok(contract_aoi.check_aoi_metrics(outside))
        for query, code in (("t0=5000&t1=5000", "bad_stretch"), ("t0=9000&t1=1000", "bad_stretch"), ("t0=abc", "bad_value"), ("t1=nan", "bad_value"),
                            ("t0=1e12&t1=2e12", "bad_value")):
            with self.subTest(query):
                r = self.get(f"aoi/metrics?{query}")
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                self.assertEqual(r.json()["code"], code)
        self.assertIn("must come after its start", self.get("aoi/metrics?t0=9000&t1=1000").json()["error"])

    def test_the_notes_are_plain_hedged_and_always_carry_the_blink_sentence_and_the_standing_caveat(self):
        self.save([still("long0001", "Long", rect(10.0, 10.0, 90.0, 90.0), 0.0, self.ta.duration),
                   {"id": "one00002", "label": "One moment", "keyframes": [{"t_ms": 5000.0, "gap_after": False, "points": rect(10.0, 10.0, 90.0, 90.0)}]},
                   still("late0003", "Late", rect(10.0, 10.0, 90.0, 90.0), 50000.0, 55000.0)])
        got = self.metrics("t0=1000&t1=20000")
        contract.assert_ok(contract_aoi.check_aoi_metrics(got))
        contract.assert_ok(contract_aoi.check_aoi_wording(got))
        notes = got["notes"]
        self.assertEqual(notes.count(BLINK), 1)
        self.assertEqual(sum(1 for n in notes if all(w in n for w in STANDING)), 1)
        self.assertEqual(notes[-2:], [BLINK, api_aoi.CAVEAT_NOTE])                           # the standing sentences come last, in this order
        self.assertTrue(any("'One moment' is defined at one moment only" in n for n in notes), notes)
        self.assertTrue(any("'Late' is not in view in this stretch" in n for n in notes), notes)
        self.save([])                                                                        # without areas the standing sentences are there too
        empty = self.metrics()
        self.assertEqual((empty["areas"], empty["notes"][-2:]), ([], [BLINK, api_aoi.CAVEAT_NOTE]))
        contract.assert_ok(contract_aoi.check_aoi_metrics(empty))

    def test_a_stretch_over_the_work_limit_is_a_400_with_the_numbers_in_a_plain_sentence(self):
        t = self.ta
        quad = still("quad0001", "Quad", rect(10.0, 10.0, 90.0, 90.0), 0.0, t.duration)
        self.save([quad, {**quad, "id": "quad0002", "label": "Second"}])
        valid = sum(1 for i in t.window(0.0, t.duration) if t.valid[i])
        work = 2 * valid                                                                     # two areas in view the whole time, four corners each (weight 1)
        with mock.patch.object(aoi, "MAX_PRESENCE_SAMPLES", work - 1):
            r = self.get("aoi/metrics?t0=0&t1=60000")
            self.assertEqual(r.status, 400)
            contract.assert_ok(contract.check_gate_response(r))
            self.assertEqual(r.json()["code"], "too_much_work")
            self.assertEqual(r.json()["error"], f"This stretch is too long for the areas drawn: roughly {work:,} gaze-sample tests would be needed and the limit is "
                                                f"{work - 1:,}. Choose a shorter stretch or use fewer areas.")
            self.assertEqual(self.get("aoi/heatmap?aoi=quad0001&t0=0&t1=60000").status, 200)       # one area alone is half of it: under the limit
        with mock.patch.object(aoi, "MAX_PRESENCE_SAMPLES", work):
            self.assertEqual(self.get("aoi/metrics?t0=0&t1=60000").status, 200)               # exactly at the limit still passes

    def test_nothing_in_the_numbers_changes_the_wording_of_a_gaze_point_into_a_look(self):
        got = self.metrics("t0=1000&t1=20000")
        text = json.dumps(got) + json.dumps(self.get("aoi/heatmap?aoi=wide0001").json()) + self.get("export/aoi.csv").body.decode("utf-8")
        self.assertEqual(contract_aoi.check_no_identifiers(text), [])
        self.assertIn("inside the area", json.dumps(got["definitions"]))


def box_rect(area):
    return area["keyframes"][0]["points"]


# =====================================================================================================================
# the heat map
# =====================================================================================================================
class HeatMap(WithAreas):
    def test_the_grid_equals_the_count_of_the_path_samples_in_each_cell(self):
        t, W, H = self.ta, self.W, self.H
        a, b = 10000.25, 40000.25
        nx, ny = 8, 6
        r = self.get(f"aoi/heatmap?aoi=left0002&t0={a}&t1={b}&bins={nx}x{ny}")
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        contract.assert_ok(contract_aoi.check_aoi_heatmap(d))
        self.assertEqual((d["aoi"], d["frame"], d["skipped"], d["width_px"], d["height_px"], d["bins"]), ({"id": "left0002", "label": "Left half"}, "picture", 0, W, H, [nx, ny]))
        want = [[0] * nx for _ in range(ny)]                                                 # the cell of a sample is (floor(y * ny / H), floor(x * nx / W)); row 0 is the top
        box = box_of(self.areas[1])
        hits = [i for i in t.window(a, b) if t.valid[i] and box[0] <= t.x[i] < box[2] and box[1] <= t.y[i] < box[3]]
        for i in hits:
            want[min(ny - 1, int(t.y[i] * ny / H))][min(nx - 1, int(t.x[i] * nx / W))] += 1
        self.assertEqual(d["counts"], want)
        self.assertEqual((d["n"], d["max"], d["samples_total"]), (len(hits), max(max(row) for row in want), len(t.window(a, b))))
        # the left half of the picture holds the left half of the grid: the columns from nx / 2 on are empty
        self.assertTrue(all(sum(row[nx // 2:]) == 0 for row in d["counts"]))
        # the dots are the fixations that count for the area: starting in the stretch, the centre in the left half of the picture
        dots = [f for f in t.fixes if a <= f[0] < b and 0 <= f[3] < box[2] and 0 <= f[4] < H]
        self.assertEqual(len(d["fixations"]), len(dots))
        self.assertEqual([round(x["x"], 3) for x in d["fixations"]], [round(f[3], 3) for f in dots])

    def test_without_a_grid_the_map_is_32_columns_by_24_rows(self):
        for query in ("aoi=wide0001&t0=0&t1=60000", "aoi=wide0001&t0=0&t1=60000&bins="):
            d = self.get("aoi/heatmap?" + query).json()
            contract.assert_ok(contract_aoi.check_aoi_heatmap(d))
            self.assertEqual(d["bins"], [32, 24])                                          # [columns, rows], not the other way round
            self.assertEqual((len(d["counts"]), len(d["counts"][0])), (24, 32))
            # the band is at y = 0.4 H +- 60: row = floor(y * 24 / H) = floor(9.6 +- 1.2) = 8 .. 10 (the path's own +-40 px keeps it in these rows); every other row is empty
            rows_with_hits = [k for k, row in enumerate(d["counts"]) if sum(row)]
            self.assertTrue(rows_with_hits and set(rows_with_hits) <= {8, 9, 10}, rows_with_hits)
            # and the columns: the path runs from 0.15 W to 0.85 W: floor(32 * 0.15) = 4 .. floor(32 * 0.85) = 27
            columns = [c for c in range(32) if sum(row[c] for row in d["counts"])]
            self.assertTrue(columns and min(columns) >= 4 and max(columns) <= 27, columns)

    def test_a_far_area_is_empty_and_the_biggest_grid_is_accepted(self):
        d = self.get("aoi/heatmap?aoi=away0003&bins=4x4").json()
        contract.assert_ok(contract_aoi.check_aoi_heatmap(d))
        self.assertEqual((d["n"], d["max"]), (0, 0))
        self.assertIn("No gaze point that counts lay inside this area", d["note"])
        big = self.get("aoi/heatmap?aoi=wide0001&bins=128x128&t0=0&t1=60000")
        self.assertEqual(big.status, 200)
        contract.assert_ok(contract_aoi.check_aoi_heatmap(big.json()))
        valid = sum(1 for i in range(len(self.ta.t)) if self.ta.valid[i])
        self.assertEqual(big.json()["n"], valid)                                             # the band holds every valid sample

    def test_a_bad_request_is_a_400_with_a_code_and_never_a_404(self):
        for query, code in (("", "unknown_area"), ("aoi=", "unknown_area"), ("aoi=nosuch1", "unknown_area"), ("aoi=wide0001&bins=3x3", "bad_grid"),
                            ("aoi=wide0001&bins=129x4", "bad_grid"), ("aoi=wide0001&bins=32", "bad_grid"), ("aoi=wide0001&bins=axb", "bad_grid"),
                            ("aoi=wide0001&t0=9&t1=2", "bad_stretch"), ("aoi=wide0001&t0=x", "bad_value")):
            with self.subTest(query):
                r = self.get("aoi/heatmap" + (f"?{query}" if query else ""))
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                self.assertEqual(r.json()["code"], code)
        self.assertEqual(self.get("aoi/heatmap?aoi=wide0001&bins=4x4").status, 200)


# =====================================================================================================================
# the caches
# =====================================================================================================================
class Caches(WithAreas):
    def setUp(self):
        super().setUp()
        api_aoi.RESULTS.clear()

    def test_a_repeat_comes_from_the_cache_and_a_new_version_a_new_stretch_or_an_alignment_shift_is_what_it_should_be(self):
        q = "t0=11000.5&t1=21000.5"
        with mock.patch.object(aoi, "compute", wraps=aoi.compute) as spy:
            first = self.get(f"aoi/metrics?{q}")
            self.assertEqual(spy.call_count, 1)
            second = self.get(f"aoi/metrics?{q}")
            self.assertEqual((spy.call_count, second.body), (1, first.body))                  # answered from the cache: the engine was not asked again
            rev = self.get("aoi").json()["revision"]
            align = self.live.get(f"api/rec/{self.rid}/alignment").json()
            shifted = self.live.put(f"api/rec/{self.rid}/alignment", {"revision": align["revision"], "offsets_s": {"route": 30.0}})
            self.assertEqual(shifted.status, 200, shifted.body)
            try:
                third = self.get(f"aoi/metrics?{q}")
                self.assertEqual((spy.call_count, third.body), (1, first.body))               # a time shift of the phone GPS cannot change a gaze number: not invalidated
            finally:
                self.live.put(f"api/rec/{self.rid}/alignment", {"revision": shifted.json()["revision"], "offsets_s": {}})
            self.save(self.areas[:2], revision=rev)                                          # a new version of the areas: a new revision
            fourth = self.get(f"aoi/metrics?{q}")
            self.assertEqual(spy.call_count, 2)
            self.assertEqual([r["id"] for r in fourth.json()["areas"]], ["wide0001", "left0002"])
            self.get("aoi/metrics?t0=11000.5&t1=22000.5")                                     # another stretch
            self.assertEqual(spy.call_count, 3)
            self.get(f"aoi/metrics?{q}")
            self.assertEqual(spy.call_count, 3)

    def test_every_part_of_the_stretch_is_part_of_the_cache_key(self):
        # three stretches that share an end or a start: each is its own question. A key without t0 (or without t0 and t1) would answer the later ones with the numbers of
        # the first. The expected numbers are worked out from the rows of the path, not read from the program.
        stretches = [(5000.5, 30000.5), (10000.5, 30000.5), (5000.5, 20000.5)]
        box = box_of(self.areas[0])
        with mock.patch.object(aoi, "compute", wraps=aoi.compute) as spy:
            hits = []
            for n, (a, b) in enumerate(stretches, 1):
                got = self.metrics(f"t0={a}&t1={b}")
                self.assertEqual(spy.call_count, n, (a, b))                                # computed afresh, not taken from the cache
                want, blocks = self.ta.numbers(box, a, b)
                self.assertEqual((got["window"]["t0_ms"], got["window"]["t1_ms"]), (a, b))
                self.assertEqual((got["areas"][0]["hit_samples"], got["gaze"]["valid"]), (want["hit_samples"], blocks["valid"]), (a, b))
                hits.append(want["hit_samples"])
            self.assertEqual(len(set(hits)), 3, hits)                                      # the three answers really differ: a mix-up could not pass unnoticed
            for a, b in stretches:                                                         # now each of them is cached
                self.metrics(f"t0={a}&t1={b}")
            self.assertEqual(spy.call_count, 3)
        with mock.patch.object(aoi, "heat_map", wraps=aoi.heat_map) as spy:
            for n, (a, b) in enumerate(stretches, 1):
                d = self.get(f"aoi/heatmap?aoi=wide0001&bins=8x6&t0={a}&t1={b}").json()
                self.assertEqual(spy.call_count, n, (a, b))
                want, blocks = self.ta.numbers(box, a, b)
                self.assertEqual((d["n"], d["samples_total"]), (want["hit_samples"], blocks["samples"]), (a, b))
            for a, b in stretches:
                self.get(f"aoi/heatmap?aoi=wide0001&bins=8x6&t0={a}&t1={b}")
            self.assertEqual(spy.call_count, 3)

    def test_a_second_export_with_the_same_recording_id_does_not_get_the_numbers_of_the_first(self):
        # Two exports of one recording id (a re-export, say) share the areas file and its revision, and are told apart by the session only. The second export has other
        # gaze rows (40 s instead of 60 s, another sequence of blinks), so the same stretch has other numbers.
        tmp = tempfile.TemporaryDirectory(prefix="gw aoi twin ")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        exp = synthetic.build_export_zip(root / "c.zip", seconds=40, deflate=False, blink_cells="keep", seed=1)          # seed 1 gives recording A's id
        self.assertEqual(exp["recording_id"], S["exp_a"]["recording_id"])
        truth = Truth(exp, self.W, self.H)
        folder = root / "Twin" / "270723" / "P04" / "eyetracker"
        folder.mkdir(parents=True)
        synthetic.replace_member(root / "c.zip", folder / "export.zip", "gaze.csv", truth.csv_bytes())
        entry = library.scan(str(root / "Twin"))[0]
        other = Live([entry], S["notes_dir"])                                              # the same notes folder: the same store of the areas
        self.addCleanup(other.close)
        a, b = 10000.25, 30000.25
        box = box_of(self.areas[0])
        mine = self.metrics(f"t0={a}&t1={b}")                                              # A's answer is in the cache now
        theirs = other.get(f"api/rec/{entry.rid}/aoi/metrics?t0={a}&t1={b}")
        self.assertEqual(theirs.status, 200, theirs.body)
        want_a, _ = self.ta.numbers(box, a, b)
        want_c, blocks_c = truth.numbers(box, a, b, last=self.ta.duration)
        self.assertNotEqual(want_a["hit_samples"], want_c["hit_samples"])                  # (the premise: the two exports differ for this stretch)
        self.assertEqual(mine["areas"][0]["hit_samples"], want_a["hit_samples"])
        self.assertEqual((theirs.json()["areas"][0]["hit_samples"], theirs.json()["gaze"]["valid"]), (want_c["hit_samples"], blocks_c["valid"]))
        # the same for the heat map
        q = f"aoi=wide0001&bins=8x6&t0={a}&t1={b}"
        mine = self.get(f"aoi/heatmap?{q}").json()
        theirs = other.get(f"api/rec/{entry.rid}/aoi/heatmap?{q}").json()
        self.assertEqual((mine["n"], theirs["n"]), (want_a["hit_samples"], want_c["hit_samples"]))

    def test_a_file_replaced_by_hand_under_the_same_revision_is_not_served_from_the_heat_map_cache(self):
        r = self.save(self.areas[:1])
        q = "aoi=wide0001&bins=8x6&t0=1000&t1=20000"
        first = self.get(f"aoi/heatmap?{q}").json()
        path = S["notes_dir"] / f"aoi_{annotations.store_key(S['exp_a']['recording_id'])}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["revision"], r["revision"])
        data["areas"] = [dict(self.areas[1], id="wide0001", label="Wide band")]            # the left half of the picture under the same id and the same revision number
        path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        second = self.get(f"aoi/heatmap?{q}").json()
        want_first, _ = self.ta.numbers(box_of(self.areas[0]), 1000.0, 20000.0)
        want_second, _ = self.ta.numbers(box_of(self.areas[1]), 1000.0, 20000.0)
        self.assertNotEqual(want_first["hit_samples"], want_second["hit_samples"])
        self.assertEqual((first["n"], second["n"]), (want_first["hit_samples"], want_second["hit_samples"]))

    def test_the_sentence_about_the_walk_reaches_the_heat_map_once_and_when_only_one_end_is_missing(self):
        try:
            align = self.live.get(f"api/rec/{self.rid}/alignment").json()
            shifted = self.live.put(f"api/rec/{self.rid}/alignment", {"revision": align["revision"], "offsets_s": {"route": 3000.0}})
            self.assertEqual(shifted.status, 200, shifted.body)
            with mock.patch.object(aoi, "heat_map", wraps=aoi.heat_map) as spy:
                for _ in range(3):                                                         # the cached answer is never changed: the sentence does not pile up
                    d = self.get("aoi/heatmap?aoi=wide0001&bins=8x6").json()
                    self.assertEqual(d["note"].count(WALK_OUTSIDE), 1)
                    self.assertTrue(d["note"].startswith(WALK_OUTSIDE))
                self.assertEqual(spy.call_count, 1)
                explicit = self.get("aoi/heatmap?aoi=wide0001&bins=8x6&t0=0&t1=60000").json()
                self.assertNotIn(WALK_OUTSIDE, explicit["note"])                          # both ends given: nothing to say about the walk
            # one end given, the other missing: the missing end is the default one, so the walk sentence applies (in either order)
            for query in ("t0=0", "t1=20000"):
                m = self.metrics(query)
                self.assertEqual(m["notes"][0], WALK_OUTSIDE, query)
                h = self.get(f"aoi/heatmap?aoi=wide0001&bins=8x6&{query}").json()
                self.assertTrue(h["note"].startswith(WALK_OUTSIDE), query)
        finally:
            now = self.live.get(f"api/rec/{self.rid}/alignment").json()
            self.live.put(f"api/rec/{self.rid}/alignment", {"revision": now["revision"], "offsets_s": {}})

    def test_the_sentence_about_the_walk_is_added_to_a_copy_so_it_appears_once_and_follows_the_alignment(self):
        try:
            align = self.live.get(f"api/rec/{self.rid}/alignment").json()
            shifted = self.live.put(f"api/rec/{self.rid}/alignment", {"revision": align["revision"], "offsets_s": {"route": 3000.0}})
            self.assertEqual(shifted.status, 200, shifted.body)
            with mock.patch.object(aoi, "compute", wraps=aoi.compute) as spy:
                counts = []
                for _ in range(3):
                    got = self.metrics()
                    counts.append(got["notes"].count(WALK_OUTSIDE))
                    self.assertEqual(got["notes"][0], WALK_OUTSIDE)                           # the walk is now outside the recording: the whole recording is counted, and it says so
                    self.assertEqual((got["window"]["t0_ms"], got["window"]["t1_ms"]), (0.0, self.ta.duration))
                self.assertEqual(counts, [1, 1, 1])
                self.assertEqual(spy.call_count, 1)
                explicit = self.metrics("t0=0&t1=1000")
                self.assertNotIn(WALK_OUTSIDE, explicit["notes"])                              # an explicit stretch has nothing to say about the walk
        finally:
            now = self.live.get(f"api/rec/{self.rid}/alignment").json()
            self.live.put(f"api/rec/{self.rid}/alignment", {"revision": now["revision"], "offsets_s": {}})
        back = self.metrics()
        self.assertNotIn(WALK_OUTSIDE, back["notes"])
        # the very stretch that was cached while the walk was outside, asked for explicitly after the shift is taken back: no sentence about the walk is left in it
        again = self.metrics(f"t0=0&t1={self.ta.duration!r}")
        self.assertNotIn(WALK_OUTSIDE, again["notes"])
        self.assertEqual(again["notes"].count(BLINK), 1)

    def test_the_heat_map_is_cached_too(self):
        q = "aoi=wide0001&bins=16x12&t0=5000.5&t1=15000.5"
        with mock.patch.object(aoi, "heat_map", wraps=aoi.heat_map) as spy:
            a = self.get(f"aoi/heatmap?{q}")
            b = self.get(f"aoi/heatmap?{q}")
            self.assertEqual((spy.call_count, a.body), (1, b.body))
            self.get(f"aoi/heatmap?{q.replace('16x12', '16x13')}")
            self.get(f"aoi/heatmap?{q.replace('wide0001', 'left0002')}")
            self.assertEqual(spy.call_count, 3)                                               # another grid or another area is another answer

    def test_the_index_is_built_once_per_session_even_when_many_requests_arrive_together(self):
        session = self.session(self.bare)
        self.save([still("wide0001", "Wide band", box_rect(self.areas[0]), 0.0, self.tb.duration)], rid=self.bare)
        if hasattr(session, api_aoi._STATE_ATTRIBUTE):
            delattr(session, api_aoi._STATE_ATTRIBUTE)                                         # as if the session had just been opened
        real = aoi.build_index
        calls = []

        def slow(s):
            calls.append(threading.get_ident())
            time.sleep(0.4)
            return real(s)
        replies = []

        def ask(k):
            replies.append(self.get(f"aoi/metrics?t0={1000 + k}&t1={9000 + k}", self.bare))
        with mock.patch.object(aoi, "build_index", side_effect=slow):
            threads = [threading.Thread(target=ask, args=(k,)) for k in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.get("aoi/metrics?t0=2000&t1=3000", self.bare)
        self.assertEqual(len(calls), 1, "the valid-sample index was built more than once")
        self.assertEqual([r.status for r in replies], [200] * 8)

    def test_reading_or_saving_the_areas_does_not_build_the_index(self):
        session = self.session(self.bare)
        if hasattr(session, api_aoi._STATE_ATTRIBUTE):
            delattr(session, api_aoi._STATE_ATTRIBUTE)
        with mock.patch.object(aoi, "build_index", side_effect=AssertionError("the index was built")):
            self.assertEqual(self.get("aoi", self.bare).status, 200)
            self.save([], rid=self.bare)

    def test_the_result_cache_is_bounded_by_entries_and_by_bytes_and_keeps_the_most_recently_used(self):
        cache = api_aoi._ResultCache(entries=3, size=500)
        value = lambda n: {"v": "x" * n}                                                     # compact JSON {"v":"xxx...": 8 bytes and n more
        self.assertEqual(len(json.dumps(value(100), separators=(",", ":"))), 108)
        present = lambda: sorted(k for k in range(8) if k in cache._items)
        for k in range(3):
            cache.put(k, value(100))                                                          # 3 x 108 = 324 bytes <= 500, 3 entries
        self.assertEqual(present(), [0, 1, 2])
        cache.get(0)                                                                          # 0 is now the most recently used: the order of use is 1, 2, 0
        cache.put(3, value(100))                                                              # a fourth entry (the limit is 3): the least recently used one, 1, goes
        self.assertEqual(present(), [0, 2, 3])
        cache.get(2)                                                                          # the order of use: 0, 3, 2
        cache.put(4, value(250))                                                              # 108 + 108 + 258 = 474 <= 500 but 4 entries: 0 goes
        self.assertEqual(present(), [2, 3, 4])
        cache.put(5, value(300))                                                              # 308 bytes: 3 goes (4 entries), then 2 (108 + 258 + 308 = 674 > 500), then 4 (566 > 500)
        self.assertEqual(present(), [5])
        cache.put(6, value(1000))                                                             # 1,008 bytes, more than the whole cache: not kept, and nothing else is thrown out
        self.assertEqual(present(), [5])
        cache.put(5, value(10))                                                               # the same key again replaces the value and its weight (18 bytes now)
        cache.put(7, value(450))                                                              # 18 + 458 = 476 <= 500
        self.assertEqual(present(), [5, 7])
        cache.clear()
        self.assertEqual(len(cache), 0)


# =====================================================================================================================
# aoi.csv
# =====================================================================================================================
class Csv(WithAreas):
    def rows(self, rid=None):
        r = self.get("export/aoi.csv", rid)
        self.assertEqual(r.status, 200, r.body[:300])
        return r, contract_aoi.csv_rows(r.body)

    def segments(self, rid=None) -> bytes:
        r = self.get("export/segments.csv", rid)
        self.assertEqual(r.status, 200)
        return r.body

    def test_the_file_has_the_agreed_shape_and_its_first_eleven_columns_equal_segments_csv(self):
        for rid, name in ((self.rid, "the recording with a walk"), (self.bare, "the recording without a walk")):
            with self.subTest(name):
                self.save([still("wide0001", "Wide band", box_rect(self.areas[0]), 0.0, 40000.0), self.areas[1]], rid=rid)
                r, rows = self.rows(rid)
                self.assertEqual(r.headers["content-type"], "text/csv; charset=utf-8")
                self.assertEqual(r.headers["content-disposition"], 'attachment; filename="gazewake_aoi.csv"')
                contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=2, segments_raw=self.segments(rid)))
                self.assertEqual(rows[0], contract_aoi.CSV_HEAD)
                self.assertEqual(len(contract_aoi.CSV_HEAD), 28)
                # the stretches, each twice (two areas): the recording, the walk, the marks in time order. Recording A: a point at 10 s, 20-30 s, the one at the end
                # (T - 5 s) and the one after the end (900 s); recording B: a mark at 8 s and one outside (T + 5 s).
                ids = list(dict.fromkeys(row[0] for row in rows[1:]))
                self.assertEqual(ids[:2], ["recording", "walk"])
                self.assertEqual(len(rows) - 1, 2 * len(ids))
                self.assertEqual(len(ids), 6 if rid == self.rid else 4)
                by = {row[0]: row for row in rows[1:]}
                if rid == self.rid:
                    self.assertIn("A mark without an end: the 5 seconds after it are used.", by["annotation:n1"][10])             # a point annotation
                    self.assertIn("The stretch lies outside the recording, so there is nothing to count.", by["annotation:n3"][10])    # an annotation outside the recording
                    self.assertIn("The stretch reaches outside the recording; only the part inside is counted.", by["annotation:n4"][10])
                else:
                    self.assertEqual(by["walk"][10], "This recording has no walk (no phone GPS route), so there are no numbers for it.")
                    self.assertEqual([by["walk"][i] for i in range(5, 10)], [""] * 5)                                                  # empty times, as in segments.csv
                    self.assertEqual([c for c in by["walk"][13:27]], [""] * 14)
        # the recording without areas: a header only
        self.save([], rid=self.rid)
        r, rows = self.rows()
        self.assertEqual(rows, [contract_aoi.CSV_HEAD])
        self.assertEqual(r.body, b"\xef\xbb\xbf" + ",".join(contract_aoi.CSV_HEAD).encode("ascii") + b"\r\n")
        contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=0, segments_raw=self.segments()))

    def test_the_cells_of_the_whole_recording_row_equal_the_arithmetic_on_the_rows_of_the_path(self):
        _, rows = self.rows()
        T = self.ta.duration
        by = {(row[0], row[11]): row for row in rows[1:]}
        for n, area in enumerate(self.areas, 1):
            want, _ = self.ta.numbers(box_of(area), 0.0, T)
            cells = by[("recording", str(n))]
            with self.subTest(area=area["label"]):
                self.assertEqual((cells[0], cells[1], cells[2], cells[12]), ("recording", "Whole recording", "recording", area["label"]))
                self.assertEqual((cells[5], cells[6]), ("0.000", f"{T / 1000.0:.3f}"))
                for field in contract_aoi.AREA_KEYS[4:]:                                      # present_s ... revisits, in the order of the file's columns
                    value = want[field]
                    cell = cells[contract_aoi.CSV_HEAD.index(field)]
                    if value is None:
                        self.assertEqual(cell, "", field)
                    elif isinstance(value, int):
                        self.assertEqual(cell, str(value), field)
                    else:
                        self.assertAlmostEqual(float(cell), value, delta=1e-6 + 1e-9 * abs(value), msg=field)
                self.assertEqual(cells[27], "")

    def test_a_file_with_areas_ends_with_the_definitions_of_its_columns(self):
        # So that the file is not mistaken for a Pupil Cloud aoi_metrics.csv when it is mailed on its own: after one blank row, one line for every column, the sentence
        # that the names are GazeWake's own, the blink sentence and the standing caveat.
        r, rows = self.rows()
        block = contract_aoi.csv_block(r.body)
        self.assertEqual([row[0] for row in block], contract_aoi.BLOCK_NAMES)
        self.assertTrue(all(len(row) == 28 for row in rows), "the table is still a rectangle of 28 columns")
        by = dict((row[0], row[1]) for row in block)
        for name in aoi.AREA_FIELDS:                                                         # the one-line definitions of the program, the same words as the metrics route
            self.assertEqual(by[name], aoi.DEFINITIONS[name], name)
        self.assertIn("Pupil Cloud", by["About these columns"])
        self.assertEqual(by["blinks"], BLINK)
        self.assertIn("not yet been checked on real recordings", by["picture match"])
        self.assertIn("share_of_view_in_area", by)                                           # and the renamed column is there under its new name
        self.assertNotIn("hit_rate", " ".join(row[0] for row in block))
        for row in block:
            self.assertEqual(len(row), 2)
            self.assertNotIn(row[1][:1], "=+-@\t\r", row)                                    # no cell is read as a formula
        contract.assert_ok(contract.check_banned_words([row[1] for row in block], where="aoi.csv definitions"))
        raw = r.body.decode("utf-8-sig")
        self.assertEqual(raw.count("\r\n\r\n"), 1)                                           # exactly one blank row, before the block
        self.assertTrue(raw.endswith("\r\n") and not raw.endswith("\r\n\r\n"))
        # a recording without a walk has the block too; one without areas has none
        self.save([still("wide0001", "Wide band", box_rect(self.areas[0]), 0.0, 40000.0)], rid=self.bare)
        bare = self.get("export/aoi.csv", self.bare).body
        self.assertEqual([row[0] for row in contract_aoi.csv_block(bare)], contract_aoi.BLOCK_NAMES)
        self.save([], rid=self.bare)
        self.assertIsNone(contract_aoi.csv_block(self.get("export/aoi.csv", self.bare).body))

    def test_a_row_note_says_why_zeros_are_not_nothing(self):
        # Three kinds of area: the standard band (in view for the whole recording), one defined at the single moment 5 s, one in view from 50 s to 55 s only. A row of
        # an area that was not in view in the stretch has zeros; its note says so, so that the zeros are not read as "the gaze point never came near the area".
        band = self.areas[0]
        moment = {"id": "mome0001", "label": "Moment", "keyframes": [{"t_ms": 5000.0, "gap_after": False, "points": box_rect(band)}]}
        later = still("late0002", "Later", box_rect(band), 50000.0, 55000.0)
        self.save([band, moment, later])
        r, rows = self.rows()
        contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=3, segments_raw=self.segments()))
        items = self.live.get(f"api/rec/{self.rid}/annotations").json()["items"]
        got = {(row[0], row[11]): row for row in rows[1:]}
        box = box_of(band)
        noted = {"band": 0, "moment": 0, "later": 0}
        for seg in metrics.segment_windows(self.session(), items):
            if seg.cut is None:
                continue
            a, b = seg.cut
            outside = not a < b                                                              # a stretch outside the recording is cut to nothing
            for number, (name, first, last) in enumerate((("band", 0.0, None), ("moment", 5000.0, 5000.0), ("later", 50000.0, 55000.0)), 1):
                want, _ = self.ta.numbers(box, a, b, first=first, last=last)
                if outside or name == "band":
                    expected = ""
                elif name == "moment":
                    if want["valid_samples_present"] == 0:
                        expected = ("The area 'Moment' is defined at one moment only, so it is in view for 0 seconds and normally no gaze sample falls into it; "
                                    "add a second keyframe or use 'Same shape for the whole stretch'.")
                    else:
                        expected = ("The area 'Moment' is defined at one moment only, so it is in view for 0 seconds; only a gaze sample that falls on exactly "
                                    "that moment is counted inside it. Add a second keyframe or use 'Same shape for the whole stretch'.")
                elif want["present_s"] == 0.0 and want["valid_samples_present"] == 0:
                    expected = "The area 'Later' is not in view in this stretch."
                elif want["valid_samples_present"] == 0:
                    expected = "The area 'Later' is in view in this stretch, but no counted gaze sample falls into that time."
                else:
                    expected = ""
                row = got[(seg.segment_id, str(number))]
                self.assertEqual(row[27], expected, (seg.segment_id, name))
                noted[name] += bool(expected)
        # the cases really occur: the single moment is noted in every counted stretch, "Later" in the stretches that do not reach 50 s .. 55 s
        self.assertEqual(noted["band"], 0)                                                   # the band is in view all the time and holds samples: nothing to add
        self.assertGreaterEqual(noted["moment"], 3)
        self.assertGreaterEqual(noted["later"], 2)
        # a row that carries a note still has its zeros (not empty cells): the note explains them
        zero_rows = [row for row in rows[1:] if row[27] and row[12] == "Later"]
        self.assertTrue(zero_rows and all(row[13] == "0" and row[14] == "0" and row[15] == "0" for row in zero_rows), zero_rows[:1])

    def test_an_area_without_a_label_is_named_no_label_in_the_file_and_the_budget_factor_is_three(self):
        sq = rect(10.0, 10.0, 90.0, 90.0)
        self.save([still("empt0001", "", sq, 0.0, 60000.0), still("blnk0002", "\u200b ", sq, 0.0, 60000.0), still("real0003", "Real", sq, 0.0, 60000.0)])
        r, rows = self.rows()
        self.assertEqual({row[11]: row[12] for row in rows[1:]}, {"1": "(no label)", "2": "(no label)", "3": "Real"})
        contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=3, segments_raw=self.segments()))
        # the work of a whole file may be this many times the limit of one stretch (pinned: a change is a decision, not an accident)
        self.assertEqual(api_aoi.CSV_WORK_FACTOR, 3)
        self.assertEqual(aoi.MAX_PRESENCE_SAMPLES, 6_000_000)

    def test_text_cells_that_look_like_a_formula_get_an_apostrophe_and_numbers_never_do(self):
        evil = [still("evil0001", "=1+1", rect(10.0, 10.0, 90.0, 90.0), 0.0, 60000.0), still("evil0002", "@SUM(A1)", rect(10.0, 10.0, 90.0, 90.0), 0.0, 60000.0),
                still("evil0003", "-2+3", rect(10.0, 10.0, 90.0, 90.0), 0.0, 60000.0), still("evil0004", "+cmd", rect(10.0, 10.0, 90.0, 90.0), 0.0, 60000.0),
                still("evil0005", " =ok", rect(10.0, 10.0, 90.0, 90.0), 0.0, 60000.0)]
        self.save(evil)
        r, rows = self.rows()
        labels = {row[11]: row[12] for row in rows[1:]}
        self.assertEqual(labels, {"1": "'=1+1", "2": "'@SUM(A1)", "3": "'-2+3", "4": "'+cmd", "5": " =ok"})
        crossing = [row for row in rows[1:] if row[0] == "annotation:n1"]
        self.assertTrue(crossing and all(row[1] == "'=1+1 crossing" and row[4] == "'+ a note" for row in crossing))      # the marks' own text cells follow the same rule as segments.csv
        for row in rows[1:]:
            for j in contract_aoi.NUMBER_COLUMNS:
                self.assertFalse(row[j].startswith("'"), (j, row[j]))
        contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=5, segments_raw=self.segments()))

    def states(self, cap: int, factor: int) -> dict:
        """For every stretch of recording A: what the file must say, worked out from the rows of the path. The four standard areas are in view for the whole recording
        and have four corners (weight 1), so the work of a stretch is 4 x its valid samples. A stretch is left out when that is over `cap` ("limit") or when the work of
        the stretches counted before it, plus its own, is over factor x cap ("budget"); the work of a stretch that is left out is not added."""
        t = self.ta
        items = self.live.get(f"api/rec/{self.rid}/annotations").json()["items"]
        out, spent = {}, 0
        for seg in metrics.segment_windows(self.session(), items):
            if seg.cut is None:
                out[seg.segment_id] = ("none", 0)
                continue
            work = 4 * sum(1 for i in t.window(*seg.cut) if t.valid[i])
            if work > cap:
                out[seg.segment_id] = ("limit", work)
            elif spent + work > factor * cap:
                out[seg.segment_id] = ("budget", work)
            else:
                spent += work
                out[seg.segment_id] = ("ok", work)
        return out

    def test_a_stretch_over_the_work_limit_has_empty_numbers_and_a_plain_note_and_the_rest_are_counted(self):
        _, real = self.rows()                                                                # the file with the real limit: nothing is left out
        self.assertTrue(all(row[27] == "" for row in real[1:]))
        cap = 10_000                                                                         # the recording row needs 4 x about 10,000 tests, a mark of 10 s about 4 x 2,000
        with mock.patch.object(aoi, "MAX_PRESENCE_SAMPLES", cap):
            r, rows = self.rows()
        contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=4, segments_raw=self.segments()))
        states = self.states(cap, 3)
        self.assertEqual(states["recording"][0], "limit")
        self.assertIn("ok", [kind for kind, _ in states.values()])
        for sid, (kind, work) in states.items():
            group = [row for row in rows[1:] if row[0] == sid]
            same = [row for row in real[1:] if row[0] == sid]
            self.assertEqual(len(group), 4, sid)
            with self.subTest(stretch=sid, kind=kind):
                if kind == "limit":
                    note = (f"This stretch is too long for the areas drawn: roughly {work:,} gaze-sample tests would be needed and the limit is {cap:,}. "
                            "Choose a shorter stretch or use fewer areas.")
                    for row, full in zip(group, same):
                        self.assertEqual(row[27], note)
                        self.assertEqual(row[13:27], [""] * 14)
                        self.assertEqual(row[:13], full[:13])                                # the times of the stretch and the area stay
                else:
                    self.assertEqual([row[:27] for row in group], [row[:27] for row in same])   # a row that fits is the very row of the real file
                    self.assertTrue(all(row[27] == "" for row in group))
        self.assertEqual(states["annotation:n3"], ("ok", 0))                                 # the mark outside the recording needs no work and keeps its (empty) numbers

    def test_once_the_work_of_all_stretches_together_passes_the_budget_the_rest_of_the_file_says_so(self):
        _, real = self.rows()
        cap, factor = 10_000, 1
        with mock.patch.object(aoi, "MAX_PRESENCE_SAMPLES", cap), mock.patch.object(api_aoi, "CSV_WORK_FACTOR", factor):
            r, rows = self.rows()
        states = self.states(cap, factor)
        self.assertIn("budget", [kind for kind, _ in states.values()], f"the test needs one stretch that is over the budget: {states}")
        self.assertIn("ok", [kind for kind, _ in states.values()])
        for sid, (kind, work) in states.items():
            group = [row for row in rows[1:] if row[0] == sid]
            same = [row for row in real[1:] if row[0] == sid]
            with self.subTest(stretch=sid, kind=kind):
                if kind == "budget":
                    for row in group:
                        self.assertEqual(row[27], api_aoi.BUDGET_TEXT)
                        self.assertEqual(row[13:27], [""] * 14)
                elif kind == "limit":
                    self.assertTrue(all("too long for the areas drawn" in row[27] for row in group))
                else:
                    self.assertEqual([row[:27] for row in group], [row[:27] for row in same])
        self.assertTrue(api_aoi.BUDGET_TEXT.endswith(".") and "too long" in api_aoi.BUDGET_TEXT)
        contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=4, segments_raw=self.segments()))

    def test_the_same_file_is_written_every_time_cache_or_not(self):
        api_aoi.RESULTS.clear()
        cold = self.get("export/aoi.csv").body
        warm = self.get("export/aoi.csv").body
        self.assertEqual(cold, warm)
        with mock.patch.object(aoi, "compute", wraps=aoi.compute) as spy:
            again = self.get("export/aoi.csv").body
            self.assertEqual((again, spy.call_count), (cold, 0))                              # every stretch of the file was in the cache


# =====================================================================================================================
# no identifier, no path
# =====================================================================================================================
class Failures(unittest.TestCase):
    """The 500 answers: a table that cannot be read, a file that cannot be read, a disk that refuses the write. Each is a plain sentence and a short code, never a
    traceback, a path or an identifier (docs/INTERFACES.md, Status codes of refusals). A made-up session stands in for the damaged export."""

    def fake(self, gaze_error=False, fixation_error=False):
        def gaze():
            if gaze_error:
                raise NeonError("The gaze table (gaze.csv) in this export has no usable rows, so there is nothing to show. The export may be damaged.")
            return types.SimpleNamespace(t_ms=[0.0, 5.0], x=[1.0, 2.0], y=[1.0, 2.0], worn=[1, 1], width_px=640, height_px=480)

        def intervals(kind):
            if fixation_error:
                raise NeonError("The table fixations.csv in this export is empty (it has not even a header row). The export may be incomplete.")
            return types.SimpleNamespace(t0_ms=[], t1_ms=[], extra={})
        neon = types.SimpleNamespace(start_ns=1_786_000_000_000_000_000, duration_ns=1_000_000_000, recording_id="damaged-recording", gaze=gaze, intervals=intervals,
                                     pupil=lambda: None)
        return types.SimpleNamespace(neon=neon, tz="UTC", tracks=[], route=None, walk=None)

    def live(self, session):
        tmp = tempfile.TemporaryDirectory(prefix="gw aoi failure ")
        self.addCleanup(tmp.cleanup)
        notes = Path(tmp.name) / "notes"
        entry = library.make_entry("broken.zip", label="Broken")
        live = Live([entry], notes, session_factory=lambda e: session)
        self.addCleanup(live.close)
        self.rid = entry.rid
        return live, entry.rid, notes

    AREAS = [{"id": "abcd", "label": "A", "keyframes": [{"t_ms": 0.0, "gap_after": False, "points": [[1.0, 1.0], [9.0, 1.0], [9.0, 9.0]]},
                                                       {"t_ms": 500.0, "gap_after": False, "points": [[1.0, 1.0], [9.0, 1.0], [9.0, 9.0]]}]}]

    def expect(self, reply, code, what):
        self.assertEqual(reply.status, 500, (what, reply.body))
        body = reply.json()
        self.assertEqual(list(body), ["error", "code"], what)
        self.assertEqual(body["code"], code, what)
        self.assertTrue(body["error"].endswith(".") and len(body["error"]) > 20, body)
        self.assertEqual(reply.headers["content-type"], "application/json")
        contract.assert_ok(contract.check_banned_words([body["error"]], where="error"))
        contract.assert_ok(contract_aoi.check_no_identifiers(reply.body, rid=self.rid, secrets=["damaged-recording"], words=[annotations.store_key("damaged-recording")]))

    def test_a_gaze_table_that_cannot_be_read_gives_no_picture_size(self):
        live, rid, _ = self.live(self.fake(gaze_error=True))
        for what, reply in (("GET aoi", live.get(f"api/rec/{rid}/aoi")),
                            ("PUT aoi", live.put(f"api/rec/{rid}/aoi", {"revision": None, "scene_px": [640, 480], "areas": self.AREAS})),
                            ("GET metrics", live.get(f"api/rec/{rid}/aoi/metrics?t0=0&t1=500")),
                            ("GET heatmap", live.get(f"api/rec/{rid}/aoi/heatmap?aoi=abcd&t0=0&t1=500")),
                            ("GET csv", live.get(f"api/rec/{rid}/export/aoi.csv"))):
            self.expect(reply, "no_picture", what)

    def test_a_table_that_cannot_be_read_when_the_numbers_are_made_is_a_plain_500(self):
        live, rid, _ = self.live(self.fake(fixation_error=True))
        saved = live.put(f"api/rec/{rid}/aoi", {"revision": None, "scene_px": [640, 480], "areas": self.AREAS})
        self.assertEqual(saved.status, 200, saved.body)                                    # the areas can be read and saved without the tables
        self.assertEqual(live.get(f"api/rec/{rid}/aoi").status, 200)
        for what, reply in (("GET metrics", live.get(f"api/rec/{rid}/aoi/metrics?t0=0&t1=500")),
                            ("GET heatmap", live.get(f"api/rec/{rid}/aoi/heatmap?aoi=abcd&t0=0&t1=500")),
                            ("GET csv", live.get(f"api/rec/{rid}/export/aoi.csv"))):
            self.expect(reply, "no_gaze", what)

    def test_a_file_of_areas_that_cannot_be_read_is_a_plain_500_and_not_a_crash(self):
        live, rid, notes = self.live(self.fake())
        (notes / f"aoi_{annotations.store_key('damaged-recording')}.json").mkdir(parents=True)          # a folder stands where the file should be
        with mock.patch.object(time, "sleep"):                                              # (the store waits a moment and tries again)
            for what, reply in (("GET aoi", live.get(f"api/rec/{rid}/aoi")),
                                ("PUT aoi", live.put(f"api/rec/{rid}/aoi", {"revision": None, "scene_px": [640, 480], "areas": self.AREAS})),
                                ("GET metrics", live.get(f"api/rec/{rid}/aoi/metrics?t0=0&t1=500")),
                                ("GET csv", live.get(f"api/rec/{rid}/export/aoi.csv"))):
                self.expect(reply, "not_readable", what)

    def test_a_disk_that_refuses_the_write_is_a_plain_500_and_nothing_is_written(self):
        live, rid, notes = self.live(self.fake())
        with mock.patch.object(annotations, "_replace", side_effect=OSError(r"C:\secret\place")):
            reply = live.put(f"api/rec/{rid}/aoi", {"revision": None, "scene_px": [640, 480], "areas": self.AREAS})
        self.expect(reply, "not_saved", "PUT aoi")
        self.assertNotIn("secret", reply.body.decode("utf-8"))
        self.assertEqual(live.get(f"api/rec/{rid}/aoi").json()["revision"], 0)             # nothing was saved
        self.assertEqual(live.put(f"api/rec/{rid}/aoi", {"revision": 0, "scene_px": [640, 480], "areas": self.AREAS}).status, 200)      # the disk is back: the same save works


class NothingPrivate(WithAreas):
    def test_no_answer_of_the_four_routes_holds_an_id_a_key_a_path_or_the_words_of_a_failed_program(self):
        exp = S["exp_a"]
        key = annotations.store_key(exp["recording_id"])
        secrets = [s for s in exp["secrets"] if isinstance(s, str) and len(s) >= 4]
        self.assertTrue(secrets)
        words = [key, str(S["root"]), S["root"].name, "export.zip", "urban_heat"]
        asked = [("GET", "aoi"), ("GET", "aoi/metrics"), ("GET", "aoi/metrics?t0=5&t1=1"), ("GET", "aoi/heatmap?aoi=wide0001"), ("GET", "aoi/heatmap?aoi=zzzz"),
                 ("GET", "aoi/heatmap?aoi=wide0001&bins=1x1"), ("GET", "export/aoi.csv"), ("GET", "aoi/metrics?t0=x")]
        seen = 0
        for method, rel in asked:
            r = self.live.get(f"api/rec/{self.rid}/{rel}")
            text = r.body.decode("utf-8") + json.dumps(r.headers)
            with self.subTest(rel):
                contract.assert_ok(contract_aoi.check_no_identifiers(text, rid=self.rid, secrets=secrets, words=words))
                self.assertNotIn(self.rid2, text)
                seen += 1
        for body in ({"revision": 0, "scene_px": [self.W, self.H], "areas": [{"id": "bad!", "label": "x", "keyframes": []}]},
                     {"revision": 99, "scene_px": [self.W, self.H], "areas": []}, {"revision": 0, "scene_px": [3, 3], "areas": []}):
            r = self.live.put(f"api/rec/{self.rid}/aoi", body)
            contract.assert_ok(contract_aoi.check_no_identifiers(r.body, rid=self.rid, secrets=secrets, words=words))
            seen += 1
        self.assertEqual(seen, len(asked) + 3)
        save = self.save(self.areas)
        contract.assert_ok(contract_aoi.check_no_identifiers(json.dumps(save), rid=self.rid, secrets=secrets, words=words))
        # the file on disk is named after a hash, not after anything that identifies the recording
        names = sorted(p.name for p in S["notes_dir"].iterdir())
        self.assertIn(f"aoi_{key}.json", names)
        for name in names:
            for secret in secrets:
                self.assertNotIn(secret, name)


# =====================================================================================================================
# a two-hour recording
# =====================================================================================================================
def two_hour_session():
    """200 Hz for two hours: 1.44 million samples, all valid, spread over the whole picture (so a big shape is hit by many and nothing is rejected cheaply);
    a fixation every 0.3 s. A light session (a namespace with what the routes read), not a zip."""
    rnd = random.Random(5)
    n, T = 1_440_000, 7_200_000.0
    g = types.SimpleNamespace(t_ms=array("d", (5.0 * i for i in range(n))), x=array("f", (rnd.uniform(0.0, 1599.0) for _ in range(n))),
                              y=array("f", (rnd.uniform(0.0, 1199.0) for _ in range(n))), worn=array("B", [1]) * n, width_px=1600, height_px=1200)
    starts = [300.0 * i for i in range(int(T / 300.0))]
    fix = types.SimpleNamespace(t0_ms=array("d", starts), t1_ms=array("d", (s + 200.0 for s in starts)),
                                extra={"x_px": array("d", (800.0 + 300.0 * math.sin(s) for s in starts)), "y_px": array("d", (600.0 + 200.0 * math.cos(s) for s in starts)),
                                       "duration_ms": array("d", [200.0] * len(starts))})
    empty = types.SimpleNamespace(t0_ms=array("d"), t1_ms=array("d"), extra={})
    tables = {"fixations": fix, "saccades": empty, "blinks": empty}
    neon = types.SimpleNamespace(start_ns=synthetic.START_NS, duration_ns=round(T * 1e6), recording_id="synthetic two hour recording", gaze=lambda: g,
                                 intervals=lambda kind: tables[kind], pupil=lambda: None)
    return types.SimpleNamespace(neon=neon, tz="UTC", tracks=[], route=None, walk=None)


class TwoHours(unittest.TestCase):
    """The timings of the dev PC (Windows 11, Python 3.14 / 3.11) are in the comments; the ceilings are 10 to 20 times higher so that a busy PC does not make the test
    flaky, and still far below what an algorithm that stops using bisect and the bounding box would need."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw aoi two hours ")
        started = time.perf_counter()
        cls.session = two_hour_session()
        print(f"\n  building the two-hour session: {time.perf_counter() - started:.1f} s", flush=True)
        entry = library.make_entry("two hours.zip", label="Two hours")
        cls.live = Live([entry], Path(cls.tmp.name) / "notes", session_factory=lambda e: cls.session)
        cls.rid = entry.rid
        T = 7_200_000.0
        cls.areas = [still(f"stat{i:04d}", f"Static {i}", rect(100.0 + 150 * i, 100.0, 200.0 + 150 * i, 300.0), 0.0, T) for i in range(5)]
        cls.areas += [still("big00001", "Big", rect(40.0, 40.0, 1560.0, 1160.0), 0.0, T), still("big00002", "Bigger", rect(100.0, 100.0, 1500.0, 1100.0), 0.0, T)]
        cls.areas += [{"id": f"move{i:04d}", "label": f"Moving {i}", "keyframes": [{"t_ms": k * 36_000.0, "gap_after": False,
                                                                                     "points": rect(300.0 + 400 * i + round(30 * math.sin(k)), 400.0, 380.0 + 400 * i + round(30 * math.sin(k)), 480.0)}
                                                                                    for k in range(201)]} for i in range(3)]
        r = cls.live.put(f"api/rec/{cls.rid}/aoi", {"revision": None, "scene_px": [1600, 1200], "areas": cls.areas})
        assert r.status == 200, r.body

    @classmethod
    def tearDownClass(cls):
        cls.live.close()
        cls.tmp.cleanup()

    def setUp(self):
        api_aoi.RESULTS.clear()

    def test_ten_areas_over_half_an_hour_are_counted_under_the_ceiling_and_a_repeat_is_answered_from_the_cache(self):
        q = "t0=2700000&t1=4500000"                                                          # 30 minutes = 360,000 samples per area: 3.6 million tests, under the limit of 6 million
        with mock.patch.object(aoi, "compute", wraps=aoi.compute) as spy:
            started = time.perf_counter()
            first = self.live.get(f"api/rec/{self.rid}/aoi/metrics?{q}")
            took = time.perf_counter() - started
            self.assertEqual(first.status, 200, first.body[:300])
            print(f"  ten areas, 30 minutes of a two-hour recording through the route (with the index): {took:.2f} s", flush=True)
            self.assertLess(took, 120.0, "dev PC: about 4 s")
            started = time.perf_counter()
            second = self.live.get(f"api/rec/{self.rid}/aoi/metrics?{q}")
            repeat = time.perf_counter() - started
            print(f"  the same request again (from the cache): {repeat * 1000:.0f} ms", flush=True)
            self.assertEqual((spy.call_count, second.body), (1, first.body))
            self.assertLess(repeat, 5.0)
        d = first.json()
        contract.assert_ok(contract_aoi.check_aoi_metrics(d))
        self.assertEqual(d["gaze"], {"samples": 360_000, "valid": 360_000})
        self.assertTrue(all(a["valid_samples_present"] == 360_000 for a in d["areas"]))
        self.assertEqual(len(d["areas"]), 10)
        self.assertEqual((d["areas"][5]["present_s"], d["window"]["duration_s"]), (1800.0, 1800.0))
        self.assertGreater(d["areas"][5]["hit_samples"], 100_000)                             # the big quad covers most of the picture: well over a fifth of 360,000 samples

    def test_the_whole_recording_of_ten_areas_is_refused_with_the_numbers_and_the_file_says_so_per_row(self):
        whole = self.live.get(f"api/rec/{self.rid}/aoi/metrics")
        self.assertEqual(whole.status, 400)
        # ten areas, each in view for the whole two hours: 10 x 1,440,000 valid samples = 14,400,000 tests (all of them four corners, weight 1), the limit is 6,000,000
        self.assertEqual(whole.json()["error"], "This stretch is too long for the areas drawn: roughly 14,400,000 gaze-sample tests would be needed and the limit is "
                                                "6,000,000. Choose a shorter stretch or use fewer areas.")
        self.assertEqual(whole.json()["code"], "too_much_work")
        contract.assert_ok(contract.check_gate_response(whole))
        started = time.perf_counter()
        r = self.live.get(f"api/rec/{self.rid}/export/aoi.csv")
        took = time.perf_counter() - started
        self.assertEqual(r.status, 200)
        self.assertLess(took, 60.0, "the refusal uses bisect only; dev PC: well under a second")
        contract.assert_ok(contract_aoi.check_aoi_csv(r.body, n_areas=10))
        rows = contract_aoi.csv_rows(r.body)[1:]
        self.assertEqual(len(rows), 20)                                                      # the whole recording and the walk (no walk here: its row is empty), ten areas each
        recording = [row for row in rows if row[0] == "recording"]
        walk = [row for row in rows if row[0] == "walk"]
        self.assertEqual(len(recording), 10)
        self.assertTrue(all(row[27].startswith("This stretch is too long for the areas drawn: roughly 14,400,000 gaze-sample tests") and row[13:27] == [""] * 14
                            for row in recording))
        self.assertTrue(all(row[10] == "This recording has no walk (no phone GPS route), so there are no numbers for it." and row[27] == "" for row in walk))
        self.assertEqual((recording[0][5], recording[0][6], recording[0][9]), ("0.000", "7200.000", "7200"))

    def test_the_worst_case_through_the_route_stays_under_a_generous_ceiling(self):
        T = 7_200_000.0
        gon = [[800.0 + 700.0 * math.cos(2 * math.pi * i / 24) + (i % 3), 600.0 + 500.0 * math.sin(2 * math.pi * i / 24)] for i in range(24)]
        wobble = [[x + 5.0, y] for x, y in gon]
        moving = {"id": "gon00001", "label": "Big moving 24-gon", "keyframes": [{"t_ms": k * 4000.0, "gap_after": False, "points": [[round(x, 1), round(y, 1)] for x, y in (gon if k % 2 else wobble)]}
                                                                                for k in range(int(T / 4000.0) + 1)]}      # a keyframe every 4 s: 1,801 of them, about 800 kB of JSON
        body = json.dumps({"revision": None, "scene_px": [1600, 1200], "areas": [moving]}, separators=(",", ":"))
        self.assertLess(len(body), 900_000)
        r = self.live.put(f"api/rec/{self.rid}/aoi", raw=body)
        self.assertEqual(r.status, 200, r.body[:300])
        try:
            api_aoi.RESULTS.clear()
            # one hour = 720,000 samples, corner weight 3 for 24 corners: 2,160,000 units of work, under the limit
            started = time.perf_counter()
            got = self.live.get(f"api/rec/{self.rid}/aoi/metrics?t0=1800000&t1=5400000")
            took = time.perf_counter() - started
            self.assertEqual(got.status, 200, got.body[:300])
            print(f"  one moving 24-gon through the route, one hour: {took:.1f} s", flush=True)
            self.assertLess(took, 240.0, "dev PC: about 5 s")
            self.assertEqual(got.json()["areas"][0]["valid_samples_present"], 720_000)
            self.assertGreater(got.json()["areas"][0]["hit_samples"], 100_000)
        finally:
            self.live.put(f"api/rec/{self.rid}/aoi", {"revision": None, "scene_px": [1600, 1200], "areas": self.areas})


# =====================================================================================================================
# the validators of tests/contract_aoi.py can fail (a validator that never finds anything proves nothing)
# =====================================================================================================================
class ValidatorsCanFail(WithAreas):
    def found(self, problems, name, *words):
        self.assertTrue(problems, f"{name}: the planted defect was not found")
        for word in words:
            self.assertTrue(any(word in p for p in problems), f"{name}: no problem mentions {word!r}: {problems}")

    def test_defects_planted_in_a_good_metrics_answer_are_found(self):
        good = self.metrics("t0=10000.25&t1=40000.25")
        self.assertEqual(contract_aoi.check_aoi_metrics(good), [])

        def planted(name, change, *words):
            d = copy.deepcopy(good)
            out = change(d)
            self.found(contract_aoi.check_aoi_metrics(out if isinstance(out, dict) else d), name, *words)
        planted("a wrong share_of_view_in_area", lambda d: d["areas"][0].update(share_of_view_in_area=0.5), "share_of_view_in_area")
        planted("a wrong gaze_share_fraction", lambda d: d["areas"][0].update(gaze_share_fraction=0.001), "gaze_share_fraction")
        planted("a wrong revisits", lambda d: d["areas"][0].update(revisits=5), "revisits")
        planted("more hits than samples in view", lambda d: d["areas"][0].update(hit_samples=d["areas"][0]["valid_samples_present"] + 1), "hit_samples")
        planted("dwell without a hit", lambda d: d["areas"][2].update(dwell_ms=3.0), "dwell_ms")
        planted("a negative dwell", lambda d: d["areas"][0].update(dwell_ms=-1.0), "dwell_ms")
        planted("a first fixation without a zero", lambda d: d["areas"][0].update(ttff_zero_ms=None, time_to_first_fixation_ms=1.0), "ttff")
        planted("a zero outside the stretch", lambda d: d["areas"][0].update(ttff_zero_ms=d["window"]["t1_ms"] + 5.0), "ttff_zero_ms")
        planted("an area that is not drawn", lambda d: d["areas"][0].update(source="imported"), "source")
        planted("more valid samples than samples", lambda d: d["gaze"].update(valid=d["gaze"]["samples"] + 1), "valid")
        planted("keys in the wrong order", lambda d: dict(reversed(list(d.items()))), "keys")
        planted("a key too many", lambda d: d.update(extra=1), "keys")
        planted("an area key missing", lambda d: d["areas"][0].pop("revisits"), "revisits")
        planted("the blink sentence missing", lambda d: d["notes"].remove(BLINK), "blink")
        planted("the standing caveat missing", lambda d: d.update(notes=[n for n in d["notes"] if "may be off" not in n]), "caveat")
        planted("the same sentence twice", lambda d: d["notes"].append(d["notes"][0]), "twice")
        planted("a NaN", lambda d: d["areas"][0].update(dwell_ms=math.nan), "dwell_ms")
        planted("the end before the start", lambda d: d["window"].update(t1_ms=d["window"]["t0_ms"] - 1.0), "window")
        planted("a definition missing", lambda d: d["definitions"].pop("share_of_view_in_area"), "definitions")

    def test_defects_planted_in_a_good_document_and_heat_map_are_found(self):
        doc = self.get("aoi").json()
        self.assertEqual(contract_aoi.check_aoi_document(doc, (self.W, self.H)), [])
        self.assertGreater(len(doc["areas"]), 1)

        def planted(name, change, *words):
            d = copy.deepcopy(doc)
            change(d)
            self.found(contract_aoi.check_aoi_document(d, (self.W, self.H)), name, *words)
        planted("another picture size", lambda d: d.update(scene_px=[self.W + 1, self.H]), "scene_px")
        planted("other limits", lambda d: d["limits"].update(areas=31), "limits")
        planted("an id in capitals", lambda d: d["areas"][0].update(id="ABCD"), "id")
        planted("times that do not increase", lambda d: d["areas"][0]["keyframes"][1].update(t_ms=d["areas"][0]["keyframes"][0]["t_ms"]), "t_ms")
        planted("corners that differ", lambda d: d["areas"][0]["keyframes"][1].update(points=d["areas"][0]["keyframes"][1]["points"][:3]), "same number")
        planted("a gap after the last keyframe", lambda d: d["areas"][0]["keyframes"][-1].update(gap_after=True), "gap_after")
        planted("a corner out of range", lambda d: d["areas"][0]["keyframes"][0]["points"][0].__setitem__(0, 3.0 * self.W), "corner")
        planted("a label of 61 characters", lambda d: d["areas"][0].update(label="x" * 61), "label")
        planted("a field that does not belong", lambda d: d["areas"][0].update(colour="red"), "keys")
        planted("a revision that is not a count", lambda d: d.update(revision=-1), "revision")
        planted("a second area with the same id", lambda d: d["areas"][1].update(id=d["areas"][0]["id"]), "unique")
        hm = self.get("aoi/heatmap?aoi=wide0001&bins=8x6&t0=10000&t1=20000").json()
        self.assertEqual(contract_aoi.check_aoi_heatmap(hm), [])

        def planted_map(name, change, *words):
            d = copy.deepcopy(hm)
            change(d)
            self.found(contract_aoi.check_aoi_heatmap(d), name, *words)
        planted_map("another frame", lambda d: d.update(frame="box"), "frame")
        planted_map("skipped samples", lambda d: d.update(skipped=1), "skipped")
        planted_map("a count that is not the sum of the cells", lambda d: d.update(n=d["n"] + 1), "n ")
        planted_map("a row too few", lambda d: d["counts"].pop(), "counts")
        planted_map("no area", lambda d: d.pop("aoi"), "keys")

    def test_defects_planted_in_a_good_csv_are_found(self):
        raw = self.get("export/aoi.csv").body
        segments = self.live.get(f"api/rec/{self.rid}/export/segments.csv").body
        self.assertEqual(contract_aoi.check_aoi_csv(raw, n_areas=4, segments_raw=segments), [])
        text = raw.decode("utf-8-sig")
        rows = contract_aoi.csv_rows(raw)
        block = contract_aoi.csv_block(raw)

        def as_bytes(table, bom=True, eol="\r\n", tail=block):
            out = io.StringIO(newline="")
            csv.writer(out, lineterminator=eol).writerows(table if tail is None else [*table, [], *tail])
            return (b"\xef\xbb\xbf" if bom else b"") + out.getvalue().encode("utf-8")
        self.assertEqual(as_bytes(rows), raw)                                                  # (the helper writes the file as it is)
        wrong = lambda i, j, value: [r if k != i else [c if m != j else value for m, c in enumerate(r)] for k, r in enumerate(rows)]
        self.found(contract_aoi.check_aoi_csv(raw.replace(b"share_of_view_in_area", b"hit_share"), n_areas=4), "header", "header")
        self.found(contract_aoi.check_aoi_csv(raw[3:], n_areas=4), "no byte-order mark", "byte-order")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, eol="\n"), n_areas=4), "LF line ends", "CRLF")
        self.found(contract_aoi.check_aoi_csv(as_bytes(wrong(1, 15, "'3")), n_areas=4), "an apostrophe in a number", "not a plain number")
        self.found(contract_aoi.check_aoi_csv(as_bytes(wrong(1, 5, "abc")), n_areas=4), "text in a time", "not a plain number")
        self.found(contract_aoi.check_aoi_csv(as_bytes(wrong(1, 7, "yesterday")), n_areas=4), "a start_local that is not ISO", "ISO")
        self.found(contract_aoi.check_aoi_csv(raw, n_areas=0), "rows under n_areas=0", "header only")
        self.found(contract_aoi.check_aoi_csv(raw, n_areas=3), "one area too many", "areas 1 to 3")
        self.found(contract_aoi.check_aoi_csv(as_bytes(wrong(1, 27, "Not counted.")), n_areas=4), "numbers beside a row_note", "row_note")
        self.found(contract_aoi.check_aoi_csv(as_bytes(wrong(1, 11, "0")), n_areas=4), "an area number of 0", "area_number")
        self.found(contract_aoi.check_aoi_csv(as_bytes([r[:-1] for r in rows]), n_areas=4), "a row of the wrong length", "header")
        self.found(contract_aoi.check_aoi_csv(raw, n_areas=4, segments_raw=segments.replace(b"The walk", b"A walk")), "a prefix that differs from segments.csv", "segments.csv")
        self.found(contract_aoi.check_aoi_csv(as_bytes(wrong(2, 4, "another note")), n_areas=4, segments_raw=segments), "a text cell that differs", "segments.csv")
        self.assertEqual(text.count("\r\n"), len(rows) + 1 + len(block))
        # the block of definitions: a file with areas must end with it, and every line of it is judged
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, tail=None), n_areas=4), "no block of definitions", "block of definitions")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, tail=block[:-1]), n_areas=4), "the last line of the block missing", "block of definitions")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, tail=block[1:]), n_areas=4), "the first line of the block missing", "block of definitions")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, tail=[[r[0], "Not a sentence"] if r[0] == "dwell_ms" else r for r in block]), n_areas=4),
                   "a line that is not a sentence", "full sentence")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, tail=[[r[0], "Samples are counted."] if r[0] == "blinks" else r for r in block]), n_areas=4),
                   "another blink sentence", "blink sentence")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, tail=[[r[0], "The numbers are exact."] if r[0] == "picture match" else r for r in block]), n_areas=4),
                   "no caveat", "caveat")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows, tail=[[r[0], "Our own columns."] if r[0] == "About these columns" else r for r in block]), n_areas=4),
                   "no word about Pupil Cloud", "Pupil Cloud")
        self.found(contract_aoi.check_aoi_csv(as_bytes(rows[:1]), n_areas=0), "a block under n_areas=0", "header only")
        # a note on a row WITH numbers is allowed only for an area that is not in view (present_s or valid_samples_present 0), never beside real numbers
        zero = [r if k != 1 else [c if m not in (13, 14) else "0" for m, c in enumerate(r)] for k, r in enumerate(rows)]
        zero[1][27] = "The area 'Door' is not in view in this stretch."
        self.assertEqual(contract_aoi.check_aoi_csv(as_bytes(zero), n_areas=4), [])

    def test_defects_planted_in_text_that_must_not_name_anything_are_found(self):
        rid, key = self.rid, annotations.store_key(S["exp_a"]["recording_id"])
        secret = S["exp_a"]["recording_id"]
        clean = '{"error":"The areas were changed somewhere else.","notes":["Based on 12 gaze samples inside the area."]}'
        self.assertEqual(contract_aoi.check_no_identifiers(clean, rid=rid, secrets=[secret], words=[key]), [])
        cases = [("a UUID", f"id {secret}", {}), ("a UUID in capitals", f"id {secret.upper()}", {}), ("the rid", f"/api/rec/{rid}/aoi", {"rid": rid}),
                 ("the store key", f"aoi_{key}.json", {"words": [key]}), ("an identifier of the recording", f"recording {secret[:12]}", {"secrets": [secret[:12]]}),
                 ("a Windows path", "in C:" "\\Users\\someone\\Desktop\\walk", {}), ("a path with a slash", "see D:/data/walk", {}), ("a network path", "at \\\\server\\share", {}),   # synthetic-ok (a made-up path, planted so that it is found)
                 ("a user folder", "under /Users/someone/walks", {}), ("a file name of the export", "from export.zip", {}), ("a database file", "from urban_heat.sqlite", {}),   # synthetic-ok (a made-up path, planted so that it is found)
                 ("looked at", "The wearer looked at the shop window.", {}), ("look at", "Please look at the table.", {}), ("NaN", '{"dwell_ms": NaN}', {}),
                 ("Traceback", "Traceback (most recent call last)", {}), ("undefined", "value undefined", {}), ("infinity", "Infinity", {})]
        for name, text, kw in cases:
            with self.subTest(name):
                self.found(contract_aoi.check_no_identifiers(text, **kw), name)
        for name, text in (("a banned word", "This means the person felt stress."), ("an interpretation without a hedge", "The person was interested in the shop."),
                           ("a feeling", "Her mood changed.")):
            with self.subTest(name):
                self.found(contract_aoi.check_aoi_wording({"notes": [text]}), name)
        self.assertEqual(contract_aoi.check_aoi_wording({"notes": ["The area 'Door' is not in view in this stretch.", "The numbers may be off."]}), [])


class CsvWriters(unittest.TestCase):
    """The small writers of aoi.csv; they need no recording."""

    def test_a_number_is_plain_text_and_never_the_text_inf_or_nan(self):
        for value, text in ((None, ""), (0, "0"), (7, "7"), (0.1, "0.1"), (2.5000004, "2.5"), (-0.0, "0"), (1e-7, "0"), (1234567.0, "1234567"),
                            (math.inf, ""), (-math.inf, ""), (math.nan, "")):                       # (the engine never returns the last three; the file must not print them)
            self.assertEqual(api_aoi._number(value), text, value)

    def test_an_area_with_nothing_to_see_in_its_label_is_named_no_label_in_its_row(self):
        for label in ("", " ", "​", "‍‌", "﻿", " ⁠ "):
            area = aoi.compile_area({"id": "abcd", "label": label, "keyframes": [{"t_ms": 0.0, "gap_after": False, "points": rect(1.0, 1.0, 9.0, 9.0)}]})
            self.assertEqual(api_aoi._area_row(3, area, None, "")[:2], ["3", "(no label)"], repr(label))
        for label, cell in (("Door", "Door"), ("=1+1", "'=1+1"), ("a​", "a​")):
            area = aoi.compile_area({"id": "abcd", "label": label, "keyframes": [{"t_ms": 0.0, "gap_after": False, "points": rect(1.0, 1.0, 9.0, 9.0)}]})
            self.assertEqual(api_aoi._area_row(1, area, None, "")[1], cell)


if __name__ == "__main__":
    unittest.main(verbosity=2)
