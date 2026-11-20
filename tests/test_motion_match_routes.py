"""The route of the clap search, part 2 (gazewake/api_motion_match.py): POST api/rec/<rid>/clap/match on a REAL in-process server with synthetic exports and made-up movement
files (an accelerometer at 32 Hz with uneven spacing and a stretch of missing values, a flat file, a file quantised to 1/64 g, a file with one value every 10 s, a file at
4 Hz). Run:  python -I -B -X utf8 tests/test_motion_match_routes.py

EVERYTHING IS MADE UP; no real movement file of a second device exists for this program. The claps are planted: the file clock shows each clap 19.0 s before the video clock
does (the numbers of the worked example in the Clap section of docs/USER_GUIDE.md), so the right proposal is +19.0 s.

What is covered: the shape and the sentences of the answer (tests/contract_motion_match.py, written out apart from the program); an ABSOLUTE proposal (a saved +5 s shift, and the
proposal itself saved, change nothing in it; current_shift_s shows the saved one); refusals (eye-tracker names, unknown and non-imported sources, a file that is too slow or has
steps only, bad bodies, a search beyond an hour) with the status and the {error, code} of docs/INTERFACES.md section 9; 'valid request, nothing found' as a 200; the guards of a
write route (a foreign Origin, no body, a wrong content type, a body over 1 MB); NOTHING IS WRITTEN (the alignment store, the notes and every file below the test folder, and an
audit hook for writes anywhere); loading is silent (a fresh process prints nothing and creates nothing); the answers of the existing routes do not change by a byte when the
route is there; and the central route rules are run against mutated copies of the route module (the shifted tracks read, the eye-tracker refusal removed ...), every one of which
must fail a check.
"""
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import contract  # noqa: E402
import contract_clap_sync as cc  # noqa: E402
import contract_motion_match as cm  # noqa: E402
import synthetic  # noqa: E402
import test_motion_match as tm  # noqa: E402
from test_clap_sync_routes import Live, snapshot, watching  # noqa: E402
from gazewake import alignment, library, routes  # noqa: E402

FILE_SHIFT = 19.0                                     # the clap is 19.0 s later on the video clock than in the motion files
CLAP_FILE_TIMES = [(100.0, 3.0), (101.7, 3.0), (103.0, 3.0)]
S = {}                                                # the world, filled by setUpModule
TAU = 0.15


def write_csv(path: Path, start_ns: int, tracks, header_extra=(), extra_columns=()):
    """The made-up movement file: 'timestamp [ns]' (whole nanoseconds, exact), the three axes of `tracks` and optional extra columns."""
    names = ["timestamp [ns]"] + [t.label for t in tracks] + list(header_extra)
    lines = [",".join(names)]
    t_ms = tracks[0].t_ms
    for i in range(len(t_ms)):
        cells = [str(start_ns + round(t_ms[i] * 1e6))]
        for t in tracks:
            v = t.v[i]
            cells.append("" if v != v else repr(v))
        for col in extra_columns:
            cells.append(repr(col[i]))
        lines.append(",".join(cells))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_plain_csv(path: Path, start_ns: int, rows, header: str):
    path.write_text(header + "\n" + "\n".join(f"{start_ns + round(t * 1e9)},{v}" for t, v in rows) + "\n", encoding="utf-8")


def build_world():
    tmp = tempfile.TemporaryDirectory(prefix="gw motion routes ", ignore_cleanup_errors=True)
    root = Path(tmp.name)
    S["tmp"], S["root"] = tmp, root
    home = root / "home"
    home.mkdir()
    S["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(home)})
    S["env"].start()
    layout = [("SampleWalks/270720/P01", "a"), ("SampleWalks/270721/P02", "b")]
    exports = {}
    for where, key in layout:
        folder = root / where / "eyetracker"
        folder.mkdir(parents=True)
        exports[key] = synthetic.build_export_zip(folder / "export.zip", seconds=200, deflate=False, seed=len(exports) + 1)
    start = exports["a"]["start_ns"]
    signals = root / "SampleWalks/270720/P01/eyetracker/signals"
    signals.mkdir()
    # the motion file: 32 Hz, uneven spacing, a stretch of missing values elsewhere in the file, the three claps at file times 100.0, 101.7 and 103.0 s
    tracks, events = tm.build(32, 200, 77, spikes=CLAP_FILE_TIMES, jitter=0.25, nan_gaps=[(30.0, 45.0)])
    write_csv(signals / "motion32.csv", start, tracks, header_extra=("temperature [c]",), extra_columns=([21.5 + 0.001 * i for i in range(len(tracks[0].t_ms))],))
    q_tracks, q_events = tm.build(50, 200, 78, spikes=CLAP_FILE_TIMES, quant=1 / 64)
    write_csv(signals / "quant64.csv", start, q_tracks)
    flat, _ = tm.build(25, 200, 79, spikes=[], flat=True)
    write_csv(signals / "flatfile.csv", start, flat)
    write_plain_csv(signals / "slowfile.csv", start, [(10.0 * k, 20 + (k % 3)) for k in range(20)], "timestamp [ns],level [u]")        # a value every 10 s: steps
    write_plain_csv(signals / "fourhz.csv", start, [(0.25 * k + (0.01 if k % 2 else 0), 20 + (k % 5)) for k in range(800)], "timestamp [ns],level [u]")  # 4 Hz: a line, too slow
    S["events"], S["q_events"] = events, q_events
    db = synthetic.build_urban_heat_db(root / "urban_heat.sqlite", export=exports["a"])
    S["db_secrets"] = [str(db.get(k)) for k in ("participant",) if isinstance(db, dict) and db.get(k)]
    entries = list(library.scan(str(root / "SampleWalks"), db_path=str(root / "urban_heat.sqlite")))
    S["live"] = live = Live(entries, root / "notes")
    by_label = {e.label.split(" - ")[0]: e.rid for e in entries}
    S.update(a=by_label["P01"], b=by_label["P02"], exports=exports, zip_a=next(e.zip_path for e in entries if e.rid == by_label["P01"]), entries=entries)
    r = live.put(f"api/rec/{S['a']}/alignment", {"revision": 0, "offsets_s": {}})
    assert r.status == 200, r.body


def setUpModule():
    build_world()


def tearDownModule():
    S["live"].close()
    S["env"].stop()
    S["tmp"].cleanup()


def sounds_for(events, shift=FILE_SHIFT, over_db=30.0):
    return [{"t_ms": e + shift * 1000.0, "over_db": over_db} for e in events]


SRC = "imported: motion32"


class WithWorld(unittest.TestCase):
    live: Live

    @classmethod
    def setUpClass(cls):
        cls.live, cls.root = S["live"], S["root"]
        cls.rid_a, cls.rid_b = S["a"], S["b"]
        cls.exports = S["exports"]

    def state(self):
        return {"files": snapshot(self.root), "alignment": self.live.get(f"api/rec/{self.rid_a}/alignment").body, "annotations": self.live.get(f"api/rec/{self.rid_a}/annotations").body,
                "session": self.live.get(f"api/rec/{self.rid_a}/session").json()["alignment"]}

    @contextlib.contextmanager
    def unchanged(self):
        self.state()
        before = self.state()
        with watching() as writes:
            yield
        after = self.state()
        self.assertEqual(writes, [], "something wrote, created, renamed or removed a file or folder while the route was being called")
        for k in before:
            self.assertEqual(before[k], after[k], f"{k} changed")

    def match(self, body, rid=None, **kw):
        with self.unchanged():
            return self.live.post(f"api/rec/{rid or self.rid_a}/clap/match", body, **kw)

    def good(self, body=None, **kw):
        body = body or {"source": SRC, "sounds": sounds_for(S["events"])}
        r = self.match(body, **kw)
        self.assertEqual(r.status, 200, r.body[:300])
        return r.json()

    def refused(self, r, code, status=400):
        self.assertEqual(r.status, status, r.body[:300])
        self.assertEqual(contract.check_gate_response(r), [])
        d = r.json()
        self.assertEqual(d["code"], code, d)
        self.assertIn(code, cm.REFUSAL_CODES)
        self.assertEqual(cm.check_no_identifiers(r.body, rid=self.rid_a, secrets=self.exports["a"]["secrets"], words=[str(self.root), "export.zip"]), [])
        self.assertEqual(cm.check_wording(d), [])
        return d


class Answers(WithWorld):
    def test_the_proposal_for_the_d7_numbers(self):
        r = self.match({"source": SRC, "sounds": sounds_for(S["events"])})
        self.assertEqual((r.status, r.headers["content-type"], r.headers["cache-control"]), (200, "application/json", "no-store"))
        d = r.json()
        contract.assert_ok(cm.check_answer(d, source=SRC, current_shift_s=0.0))
        self.assertEqual(cm.check_wording(d), [])
        self.assertEqual(cm.check_no_identifiers(r.body, rid=self.rid_a, secrets=self.exports["a"]["secrets"], words=[str(self.root), "export.zip"]), [])
        self.assertLessEqual(abs(d["shift_s"] - FILE_SHIFT), max(TAU, 3 / 32), d["shift_s"])
        self.assertEqual((d["status"], d["confidence"], len(d["matched"])), ("suggestion", "clear", 3))
        self.assertEqual(d["label"], 'Imported file "motion32"')
        self.assertEqual([t["label"] for t in d["tracks"]], ["acc x", "acc y", "acc z"])         # the temperature column was not read
        self.assertEqual((d["current_shift_s"], d["alignment_revision"], d["search_s"]), (0.0, self.live.get(f"api/rec/{self.rid_a}/alignment").json()["revision"], 180.0))
        self.assertAlmostEqual(d["rate_hz"], 32.0, delta=1.0)
        self.assertEqual(d["resolution_s"], 0.04)
        self.assertTrue(d["text"].startswith('If these are the same claps, the clock of the imported file "motion32" may be about'))

    def test_the_answer_is_the_same_every_time(self):
        a, b = self.good(), self.good()
        self.assertEqual(a, b)

    def test_a_negative_shift_and_a_wide_search(self):
        events = S["events"]
        d = self.good({"source": SRC, "sounds": sounds_for(events, -63.7)})
        self.assertLessEqual(abs(d["shift_s"] + 63.7), 3 / 32 + 0.05)
        self.assertEqual(d["confidence"], "clear")
        d = self.good({"source": SRC, "sounds": sounds_for(events, 19.0), "search_s": 3600})
        self.assertLessEqual(abs(d["shift_s"] - 19.0), 0.15)
        self.assertEqual(d["search_s"], 3600.0)

    def test_the_quantised_file_and_the_flat_file(self):
        q = self.good({"source": "imported: quant64", "sounds": sounds_for(S["q_events"])})
        contract.assert_ok(cm.check_answer(q, source="imported: quant64"))
        self.assertLessEqual(abs(q["shift_s"] - FILE_SHIFT), 0.15)
        self.assertEqual(q["confidence"], "clear")
        f = self.good({"source": "imported: flatfile", "sounds": sounds_for(S["events"])})
        contract.assert_ok(cm.check_answer(f, source="imported: flatfile"))
        self.assertEqual((f["status"], f["confidence"], f["shift_s"], f["alternatives"]["events"]), ("none", "none", None, 0))
        self.assertIn("No sharp movement was found", f["text"])

    def test_weak_sounds_and_sounds_far_from_the_file_are_a_result_not_an_error(self):
        weak = self.good({"source": SRC, "sounds": sounds_for(S["events"], over_db=14.0)})
        self.assertEqual((weak["status"], weak["confidence"], weak["shift_s"]), ("none", "none", None))
        contract.assert_ok(cm.check_answer(weak))
        far = self.good({"source": SRC, "sounds": [{"t_ms": 250000.0, "over_db": 30.0}], "search_s": 10})
        self.assertEqual(far["status"], "none")
        contract.assert_ok(cm.check_answer(far))

    def test_one_sound_is_never_clear(self):
        d = self.good({"source": SRC, "sounds": sounds_for(S["events"][:1])})
        self.assertEqual((d["status"], d["confidence"], len(d["matched"])), ("suggestion", "unclear", 1))
        contract.assert_ok(cm.check_answer(d))
        self.assertIn("single pair", d["confidence_reason"])

    def test_only_the_named_signals_are_read(self):
        d = self.good({"source": SRC, "sounds": sounds_for(S["events"]), "tracks": ["sig_motion32_acc_y", "sig_motion32_acc_z"]})
        self.assertEqual(d["confidence"], "none")                                   # the claps are on x
        self.assertEqual([t["id"] for t in d["tracks"]], ["sig_motion32_acc_y", "sig_motion32_acc_z"])
        r = self.match({"source": SRC, "sounds": sounds_for(S["events"]), "tracks": ["sig_nothing"]})
        self.refused(r, "bad_tracks")


class AbsoluteProposal(WithWorld):
    def put(self, offsets):
        doc = self.live.get(f"api/rec/{self.rid_a}/alignment").json()
        r = self.live.put(f"api/rec/{self.rid_a}/alignment", {"revision": doc["revision"], "offsets_s": offsets})
        self.assertEqual(r.status, 200, r.body)
        return r.json()

    def tearDown(self):
        self.put({})

    def test_a_saved_shift_does_not_change_the_proposal_and_is_shown_beside_it(self):
        base = self.good()
        saved = self.put({SRC: 5.0})
        again = self.good()
        self.assertEqual(again["current_shift_s"], 5.0)
        self.assertEqual(again["alignment_revision"], saved["revision"])
        self.assertEqual(again["shift_s"], base["shift_s"], "the proposal is the absolute shift: a saved +5 s must not move it")
        self.assertEqual(again["matched"], base["matched"])
        contract.assert_ok(cm.check_answer(again, current_shift_s=5.0))
        # the proposal itself saved: nothing moves either
        saved = self.put({SRC: base["shift_s"]})
        third = self.good()
        self.assertEqual((third["current_shift_s"], third["shift_s"]), (base["shift_s"], base["shift_s"]))
        self.assertEqual(third["alignment_revision"], saved["revision"])
        # and a negative saved shift
        self.put({SRC: -3600.0})
        self.assertEqual(self.good()["shift_s"], base["shift_s"])

    def test_other_sources_shifts_do_not_matter(self):
        base = self.good()
        self.put({"wristband": 12.0, "imported: quant64": -7.0})
        d = self.good()
        self.assertEqual((d["shift_s"], d["current_shift_s"]), (base["shift_s"], 0.0))

    def test_the_proposal_can_be_saved_through_the_alignment_store(self):
        d = self.good()
        before = self.live.get(f"api/rec/{self.rid_a}/tracks").json()["sig_motion32_acc_x"]["t_ms"][0]
        saved = self.put({SRC: d["shift_s"]})                         # what 'Use this' sends: the absolute value
        self.assertEqual(saved["offsets_s"], {SRC: d["shift_s"]})
        after = self.live.get(f"api/rec/{self.rid_a}/tracks").json()["sig_motion32_acc_x"]["t_ms"][0]
        self.assertAlmostEqual(after - before, d["shift_s"] * 1000.0, places=3)         # the data of the file moved LATER by the proposal


class Refusals(WithWorld):
    def test_eye_tracker_names_are_refused_with_the_stores_sentence(self):
        for name in ("eye tracker", " Eye Tracker ", "GAZE", "video", "events", "pupil"):
            with self.subTest(name=name):
                d = self.refused(self.match({"source": name, "sounds": sounds_for(S["events"])}), "eye_clock")
                self.assertEqual(d["error"], alignment.EYE_MESSAGE)

    def test_unknown_and_not_imported_sources(self):
        d = self.refused(self.match({"source": "imported: nothere", "sounds": sounds_for(S["events"])}), "unknown_source")
        self.assertIn("no source called", d["error"])
        for name in ("wristband", "air sensor", "route", "phone GPS"):
            with self.subTest(name=name):
                known = {s["source"] for s in self.live.get(f"api/rec/{self.rid_a}/alignment").json()["sources"]}
                if name in known:
                    self.refused(self.match({"source": name, "sounds": sounds_for(S["events"])}), "not_imported")
        self.assertIn("wristband", {s["source"] for s in self.live.get(f"api/rec/{self.rid_a}/alignment").json()["sources"]}, "the world must have a database source, or this test cannot fail")
        self.refused(self.match({"source": "x" * 500, "sounds": sounds_for(S["events"])}), "unknown_source")
        self.refused(self.match({"source": "bad\x00name", "sounds": sounds_for(S["events"])}), "unknown_source")

    def test_a_recording_without_an_imported_file_answers_a_plain_400(self):
        r = self.match({"source": SRC, "sounds": sounds_for(S["events"])}, rid=self.rid_b)
        self.refused(r, "unknown_source")

    def test_files_that_are_too_slow_or_have_steps_only(self):
        for name in ("imported: slowfile", "imported: fourhz"):
            with self.subTest(name=name):
                d = self.refused(self.match({"source": name, "sounds": sounds_for(S["events"])}), "too_slow")
                self.assertIn("8 values a second", d["error"])

    def test_bad_bodies(self):
        ok = {"source": SRC, "sounds": sounds_for(S["events"])}
        cases = [("x", "bad_request"), ({"source": SRC}, "missing_field"), ({**ok, "extra": 1}, "unknown_field"), ({**ok, "sounds": []}, "bad_sounds"),
                 ({**ok, "sounds": [{"t_ms": "a", "over_db": 30}]}, "bad_sounds"), ({**ok, "sounds": [{"t_ms": 9e9, "over_db": 30}]}, "bad_sounds"),
                 ({**ok, "sounds": [{"t_ms": 1000.0, "over_db": 30.0}] * 201}, "too_many_sounds"), ({**ok, "search_s": 0}, "bad_search"), ({**ok, "search_s": "x"}, "bad_search"),
                 ({**ok, "search_s": 3600.1}, "search_too_wide"), ({**ok, "tracks": "x"}, "bad_tracks"), ({**ok, "source": 5}, "bad_source")]
        for body, code in cases:
            with self.subTest(body=str(body)[:60]):
                self.refused(self.match(body), code)
        for raw in ("{", "[", "null", "5", '"x"'):
            with self.subTest(raw=raw):
                r = self.match(None, raw=raw)
                self.assertEqual(r.status, 400, r.body)

    def test_a_refusal_for_a_search_beyond_an_hour_is_in_plain_words(self):
        d = self.refused(self.match({"source": SRC, "sounds": sounds_for(S["events"]), "search_s": 7200}), "search_too_wide")
        self.assertIn("one hour", d["error"])

    def test_the_boundary_of_the_search(self):
        self.assertEqual(self.match({"source": SRC, "sounds": sounds_for(S["events"]), "search_s": 3600}).status, 200)
        self.assertEqual(self.match({"source": SRC, "sounds": sounds_for(S["events"]), "search_s": 3600.001}).status, 400)


class WriteRouteGuards(WithWorld):
    def test_origin_and_body_are_checked_before_anything_else(self):
        rel = f"api/rec/{self.rid_a}/clap/match"
        problems = contract.check_write_route_guarded(lambda method, rel_, body, headers: self.live.call(method, rel_, body=body, headers=headers), rel, self.live.origin)
        self.assertEqual(problems, [])
        r = self.live.call("POST", rel, body=json.dumps({"source": SRC, "sounds": sounds_for(S["events"])}), headers={"Content-Type": "text/plain", "Origin": self.live.origin})
        self.assertEqual(r.status, 415)
        big = json.dumps({"source": SRC, "sounds": [], "pad": "x" * 1_100_000})
        r = self.live.call("POST", rel, body=big, headers={"Content-Type": "application/json", "Origin": self.live.origin})
        self.assertEqual(r.status, 413)

    def test_the_unknown_recording_is_the_ordinary_404_and_other_methods_are_refused(self):
        r = self.live.post(f"api/rec/{'0' * 16}/clap/match", {"source": SRC, "sounds": sounds_for(S["events"])})
        self.assertEqual(r.status, 404)
        r = self.live.get(f"api/rec/{self.rid_a}/clap/match")
        self.assertEqual((r.status, r.headers.get("allow")), (405, "POST"))
        for name in ("clap/matches", "clap/match/", "clap_sync/match", "clap/Match"):
            self.assertEqual(self.live.post(f"api/rec/{self.rid_a}/{name}", {"source": SRC, "sounds": []}).status, 404, name)

    def test_the_session_lists_the_feature_and_the_clap_setup_is_not_changed(self):
        self.assertIn("motion_match", self.live.get(f"api/rec/{self.rid_a}/session").json()["features"])
        setup = self.live.get(f"api/rec/{self.rid_a}/clap/setup").json()
        contract.assert_ok(cc.check_setup(setup))
        self.assertNotIn("motion_match", json.dumps(setup))


class Silence(unittest.TestCase):
    """Loading the module prints nothing, creates nothing, and changes no existing answer by a byte."""

    def run_python(self, code: str, folder: Path):
        env = {k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "PATH", "TEMP", "TMP")}
        env["GAZEWAKE_HOME"] = str(folder / "home")
        return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], cwd=folder, env=env, capture_output=True, text=True, timeout=120)

    def test_loading_is_silent_and_creates_nothing(self):
        with tempfile.TemporaryDirectory(prefix="gw motion silent ") as d:
            folder = Path(d)
            (folder / "home").mkdir()
            before = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))
            done = self.run_python(f"import sys; sys.path.insert(0, r'{ROOT}'); import gazewake.api_motion_match", folder)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), done.stderr[-300:])
            code = (f"import sys; sys.path.insert(0, r'{ROOT}'); from gazewake import features, routes; failed = features.load(); "
                    "assert 'gazewake.api_motion_match' not in failed, failed; assert 'motion_match' in routes.FEATURES")
            done = self.run_python(code, folder)
            self.assertEqual(done.returncode, 0, done.stderr[-300:])
            self.assertEqual(done.stdout, "")
            self.assertNotIn("motion_match", done.stderr)
            self.assertEqual(sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")), before)

    def test_the_module_imports_nothing_but_the_standard_library_and_the_program(self):
        for name in ("motion_match", "api_motion_match"):
            src = (ROOT / "gazewake" / f"{name}.py").read_text(encoding="utf-8")
            imports = [line.split()[1].split(".")[0] for line in src.splitlines() if line.startswith("import ")] + [line.split()[1].split(".")[0] for line in src.splitlines() if line.startswith("from ") and " import " in line]
            allowed = {"__future__", "bisect", "math", "dataclasses", ""}
            self.assertTrue(set(imports) <= allowed, (name, set(imports) - allowed))

    def test_existing_answers_do_not_change_by_a_byte_when_the_route_is_there(self):
        live, a = S["live"], S["a"]
        paths = [f"api/rec/{a}/{x}" for x in ("tracks", "lanes", "alignment", "annotations", "metrics", "clap/setup", "aoi", "stats")] + ["api/library", f"api/rec/{a}/session"]

        def answers():
            out = {}
            for path in paths:
                r = live.get(path)
                body = r.body
                if path.endswith("/session"):
                    doc = json.loads(body)
                    doc["features"] = [f for f in doc.get("features", []) if f != "motion_match"]
                    body = json.dumps(doc, sort_keys=True).encode()
                out[path] = (r.status, hashlib.sha256(body).hexdigest())
            return out

        with_route = answers()
        removed = [r for r in routes._ROUTES if getattr(r.handler, "__module__", "") == "gazewake.api_motion_match"]
        self.assertEqual(len(removed), 1)
        keep = list(routes._ROUTES)
        features_before = set(routes.FEATURES)
        try:
            routes._ROUTES[:] = [r for r in routes._ROUTES if r not in removed]
            routes.FEATURES.discard("motion_match")
            self.assertEqual(live.post(f"api/rec/{a}/clap/match", {"source": SRC, "sounds": []}).status, 404, "the route must be gone for this comparison to mean anything")
            without_route = answers()
        finally:
            routes._ROUTES[:] = keep
            routes.FEATURES.clear()
            routes.FEATURES.update(features_before)
        self.assertEqual(with_route, without_route)
        self.assertGreaterEqual(len(with_route), 10)


# =====================================================================================================================
# mutated copies of the route module
# =====================================================================================================================
class FakeRequest:
    def __init__(self, session, body):
        self._session, self._body = session, body
        self.params = {"rid": session.rid}

    def json(self):
        return self._body

    def session(self):
        return self._session


def load_route_variant(replacements, name="api_motion_match_variant"):
    import types
    src = (ROOT / "gazewake" / "api_motion_match.py").read_text(encoding="utf-8")
    for old, new in replacements:
        assert src.count(old) == 1, f"{old!r} occurs {src.count(old)} times"
        src = src.replace(old, new)
    mod = types.ModuleType(f"gazewake.{name}")
    mod.__package__ = "gazewake"
    mod.__file__ = str(ROOT / "gazewake" / f"{name}.py")
    sys.modules[mod.__name__] = mod
    undo = routes.checkpoint()                               # (the module registers its route when it loads: take that back)
    try:
        exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    finally:
        undo()
    return mod


def central_route_checks(module, session):
    """Raises AssertionError when `module` (the route module or a mutated copy) is wrong in one of the ways the mutants below are wrong."""
    handler = module.post_match
    body = {"source": SRC, "sounds": sounds_for(S["events"])}

    def call(b):
        try:
            return handler(FakeRequest(session, b)).body, 200, None
        except routes.HttpError as e:
            return None, e.status, e.fields.get("code")

    session.set_offsets({}, revision=1)
    base = json.loads(call(body)[0])
    session.set_offsets({SRC: 5.0}, revision=2)
    saved = json.loads(call(body)[0])
    session.set_offsets({}, revision=3)
    assert saved["shift_s"] == base["shift_s"], f"a saved +5 s shift moved the proposal from {base['shift_s']} to {saved['shift_s']}"
    assert saved["current_shift_s"] == 5.0
    for name in ("eye tracker", "gaze", " Video "):
        _, status, code = call({**body, "source": name})
        assert (status, code) == (400, "eye_clock"), f"{name!r}: {status} {code}"
    _, status, code = call({**body, "source": "wristband"})
    assert (status, code) == (400, "not_imported"), f"a source that is not an imported file: {status} {code}"
    _, status, code = call({**body, "source": "imported: nothere"})
    assert (status, code) == (400, "unknown_source"), (status, code)
    _, status, code = call({**body, "source": "imported: slowfile"})
    assert (status, code) == (400, "too_slow"), (status, code)
    _, status, code = call({**body, "search_s": 3601})
    assert (status, code) == (400, "search_too_wide"), (status, code)
    # the route changes nothing in the session
    before = (session.alignment_revision, session.offsets_s)
    call(body)
    assert (session.alignment_revision, session.offsets_s) == before


ROUTE_MUTANTS = [
    ("the shifted tracks are read", [("tracks = [t for t in session.tracks if t.source == request.source]", "tracks = [t for t in session.effective_tracks() if t.source == request.source]")]),
    ("the source is not checked", [("    _check_source(request.source, session)\n", "")]),
    ("the eye-tracker names get the wrong code", [('"eye_clock" if eye else "unknown_source"', '"unknown_source"')]),
    ("any source may be searched", [("    if not source.startswith(IMPORTED):\n        raise _refuse(NOT_IMPORTED_TEXT, \"not_imported\")\n", "")]),
]


class RouteMutants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gazewake.session import Session
        cls.session = Session.open(S["zip_a"], db_path=str(S["root"] / "urban_heat.sqlite"), signals=sorted((Path(S["zip_a"]).parent / "signals").glob("*.csv")), label="mutants")

    def test_the_central_route_checks_pass_on_the_real_module(self):
        from gazewake import api_motion_match
        central_route_checks(api_motion_match, self.session)

    def test_every_mutated_route_fails_a_check(self):
        for name, replacements in ROUTE_MUTANTS:
            with self.subTest(mutant=name):
                variant = load_route_variant(replacements)
                try:
                    with self.assertRaises(AssertionError, msg=f"the mutated route '{name}' passes every check"):
                        central_route_checks(variant, self.session)
                finally:
                    sys.modules.pop(variant.__name__, None)
                    self.session.set_offsets({}, revision=1)


if __name__ == "__main__":
    unittest.main()
