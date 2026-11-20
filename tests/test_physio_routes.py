"""The routes of the physiology part of the Statistics tab (gazewake/api_physio.py) on a REAL in-process server with REAL sessions made from synthetic exports. Everything
is MADE UP: signals files written by the test into the `signals` folder next to the zip (the only per-walk route), skin conductance with responses at known onsets,
beat intervals, a heart rate, and files that do not belong. Nothing was run on a real wristband file (none exists in the pilot data).

World: P01 has an export of 150 s, a database (so the per-minute wristband table with its heart-rate step track exists: it must never be offered) and six signals files;
P02 has an export and NO signals folder (the dormant case). Every expected number is written out or comes from the generator's own truth.   Run:  python -I -B -X utf8
tests/test_physio_routes.py"""
import contextlib
import http.client
import io
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_physio as cp  # noqa: E402
import synthetic  # noqa: E402
from test_clap_sync_routes import watching  # noqa: E402  (an audit hook that sees every write, by any thread, anywhere: the folder snapshot sees only the test folder)
from gazewake import api_physio, library, physio, routes, server  # noqa: E402
from gazewake.session import Session  # noqa: E402

S = {}
NS = 1_000_000_000
BIG = 10 ** 9                                                          # a stretch end far beyond any recording (ms)


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)

    @property
    def text(self):
        return self.body.decode("utf-8")


class Live:
    def __init__(self, entries, ann_dir: Path, **kw):
        self.entries = list(entries)
        self.srv = server.GazeWakeServer(self.entries, annotations_dir=ann_dir, **kw)
        self.srv.start_in_thread()
        self.port, self.base = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"
        self.rids = [e.rid for e in self.entries]

    def call(self, method, rel, body=None, headers=None) -> Reply:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=300)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + rel, body=body, headers=h)
        r = c.getresponse()
        out = Reply(r.status, r.read(), dict(r.getheaders()))
        c.close()
        return out

    def get(self, rel) -> Reply:
        return self.call("GET", rel)

    def put(self, rel, obj) -> Reply:
        return self.call("PUT", rel, body=json.dumps(obj), headers={"Content-Type": "application/json", "Origin": self.origin})

    def post(self, rel, obj) -> Reply:
        return self.call("POST", rel, body=json.dumps(obj), headers={"Content-Type": "application/json", "Origin": self.origin})

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


# ---------------------------------------------------------------------------------------------------------------------------------
# the made-up signals
# ---------------------------------------------------------------------------------------------------------------------------------
def bateman(t, amp, tau1=1.0, tau2=4.0):
    if t < 0:
        return 0.0
    top = math.log(tau2 / tau1) * tau1 * tau2 / (tau2 - tau1)
    scale = math.exp(-top / tau2) - math.exp(-top / tau1)
    return amp * (math.exp(-t / tau2) - math.exp(-t / tau1)) / scale


def eda_values(seed, times, onsets, sigma=0.01, slope=0.002):
    rnd = random.Random(seed)
    return [round(2.0 + slope * t + sum(bateman(t - o, a) for o, a in onsets) + rnd.gauss(0.0, sigma), 6) for t in times]


ONSETS_A = [(20.0, 0.3), (50.0, 0.15), (80.0, 0.5), (110.0, 0.1)]       # "Skin conductance [uS]" of eda_4hz.csv: a known unit
ONSETS_B = [(30.0, 0.2), (70.0, 0.4), (120.0, 0.12)]                    # "EDA raw" of eda_4hz.csv: no unit stated
RECORDING_S = 150


def write_csv(path: Path, header: list[str], rows: list[list]):
    path.write_text("\n".join([",".join(header)] + [",".join(str(c) for c in r) for r in rows]) + "\n", encoding="utf-8")


def build_world():
    tmp = tempfile.TemporaryDirectory(prefix="gw physio routes ", ignore_cleanup_errors=True)
    root = Path(tmp.name)
    S["tmp"], S["root"] = tmp, root
    f1 = root / "SampleWalks" / "270720" / "P01" / "eyetracker"
    f2 = root / "SampleWalks" / "270721" / "P02" / "eyetracker"
    f1.mkdir(parents=True)
    f2.mkdir(parents=True)
    exp1 = synthetic.build_export_zip(f1 / "export.zip", seconds=RECORDING_S, deflate=False, seed=1)
    exp2 = synthetic.build_export_zip(f2 / "export.zip", seconds=40, deflate=False, seed=2)
    synthetic.build_urban_heat_db(root / "urban_heat.sqlite", export=exp1)
    start = exp1["start_ns"]
    sig = f1 / "signals"
    sig.mkdir()
    ns = lambda t: start + round(t * NS)                                  # noqa: E731
    t4 = [k / 4 for k in range(RECORDING_S * 4)]
    a, b = eda_values(11, t4, ONSETS_A), eda_values(12, t4, ONSETS_B, sigma=0.005)
    write_csv(sig / "eda_4hz.csv", ["timestamp_ns", "Skin conductance [uS]", "EDA raw", "Heart rate [bpm]", "Temperature [C]"],
              [[ns(t), a[i], b[i], 70 + i % 5, 31.5] for i, t in enumerate(t4)])
    t1 = [float(k) for k in range(RECORDING_S)]
    one = eda_values(13, t1, [(40.0, 0.4)])
    write_csv(sig / "eda_1hz.csv", ["timestamp_ns", "Skin conductance [uS]"], [[ns(t), one[i]] for i, t in enumerate(t1)])
    S["one_hz"] = one
    beat_t, t = [], 0.0
    for i in range(175):
        t += (0.8, 0.85)[i % 2]
        beat_t.append(t)
    write_csv(sig / "beats.csv", ["timestamp_ns", "IBI [ms]"], [[ns(t), (800, 850)[i % 2]] for i, t in enumerate(beat_t)])
    write_csv(sig / "heart.csv", ["timestamp_ns", "Heart rate [bpm]", "IBI fixed [ms]"], [[ns(t), 70 + i % 7, 800 + (i % 7) * 20] for i, t in enumerate(t1)])
    day = 86400
    write_csv(sig / "earlier_day.csv", ["timestamp_ns", "Skin conductance [uS]"], [[ns(t - day), 2.0 + 0.01 * (i % 3)] for i, t in enumerate(t4[:200])])
    # one row a minute (a "step" track: the same shape as the wristband's per-minute table) with columns that would qualify if they were fast enough: never offered
    write_csv(sig / "per_minute.csv", ["timestamp_ns", "Skin conductance [uS]", "IBI [ms]", "Heart rate [bpm]"], [[ns(t), 2.0 + 0.1 * i, 800 + 10 * i, 70 + i] for i, t in enumerate((10.0, 70.0, 130.0))])
    entries = list(library.scan(str(root / "SampleWalks"), db_path=str(root / "urban_heat.sqlite")))
    assert len(entries) == 2 and len(entries[0].signals) == 6 and not entries[1].signals, [len(e.signals) for e in entries]
    S["exp1"], S["exp2"] = exp1, exp2
    S["live"] = Live(entries, root / "notes")
    S["rids"] = S["live"].rids
    S["start"] = start
    S["duration_ms"] = exp1["duration_ns"] / 1e6
    S["ids"] = {"eda": "sig_eda_4hz_skin_conductance", "raw": "sig_eda_4hz_eda_raw", "hr4": "sig_eda_4hz_heart_rate", "eda1": "sig_eda_1hz_skin_conductance",
                "ibi": "sig_beats_ibi", "hr": "sig_heart_heart_rate", "fixed": "sig_heart_ibi_fixed", "outside": "sig_earlier_day_skin_conductance",
                  "minute_eda": "sig_per_minute_skin_conductance", "minute_ibi": "sig_per_minute_ibi"}


def setUpModule():
    build_world()
    session = json.loads(S["live"].get(f"api/rec/{S['rids'][0]}/session").body)
    ids = {t["id"] for t in session["tracks"]}
    missing = [v for v in S["ids"].values() if v not in ids]
    assert not missing, (missing, sorted(ids))


def tearDownModule():
    S["live"].close()
    S["tmp"].cleanup()


def url(kind, track=None, rid=None, **query):
    rid = rid or S["rids"][0]
    parts = {"track": track, **query} if track else dict(query)
    q = "&".join(f"{k}={v}" for k, v in parts.items())
    return f"api/rec/{rid}/physio/{kind}" + (f"?{q}" if q else "")


def whole(**more):
    return {"t0": 0, "t1": BIG, **more}


def gate(test: unittest.TestCase, reply: Reply, code: str, status: int = 400):
    contract.assert_ok(contract.check_gate_response(reply))
    test.assertEqual((reply.status, reply.json()["code"]), (status, code), reply.body[:300])
    contract.assert_ok(cp.check_physio_wording(reply.json()))
    contract.assert_ok(cp.check_no_identifiers(reply.text, rids=S["rids"], secrets=S["exp1"]["secrets"]))


def matches(events, onsets, onset_tol=1.5, amp_tol=0.25, shift=0.0):
    used, missed = set(), []
    for onset, amp in onsets:
        hit = next((i for i, e in enumerate(events) if i not in used and abs(e["onset_s"] - (onset + shift)) <= onset_tol and abs(e["amplitude"] - amp) <= amp_tol * amp), None)
        if hit is None:
            missed.append((onset, amp))
        else:
            used.add(hit)
    return missed, [e["onset_s"] for i, e in enumerate(events) if i not in used]


# =====================================================================================================================
class Dormant(unittest.TestCase):
    def test_a_walk_without_a_signals_folder_lists_nothing_and_says_nothing(self):
        live = S["live"]
        r = live.get(url("candidates", rid=S["rids"][1]))
        self.assertEqual(r.status, 200, r.body[:200])
        d = r.json()
        contract.assert_ok(cp.check_candidates(d))
        self.assertEqual((d["eda"], d["ibi"], d["refused"], d["alignment"], d["notes"]), ([], [], [], [], []))
        self.assertAlmostEqual(d["recording_s"], S["exp2"]["duration_ns"] / 1e9, places=6)
        self.assertEqual(sorted(d), sorted(cp.CANDIDATES_KEYS))
        for kind in ("eda", "ibi"):
            gate(self, live.get(url(kind, "sig_eda_4hz_skin_conductance", rid=S["rids"][1])), "unknown_track")

    def test_the_per_minute_wristband_table_is_never_offered(self):
        """P01 has a database, so emp_hr_bpm and the other per-minute columns exist as step tracks; a per-minute value cannot show a response or variation between beats."""
        live = S["live"]
        session = json.loads(live.get(f"api/rec/{S['rids'][0]}/session").body)
        self.assertTrue(any(t["id"] == "emp_hr_bpm" and t["kind"] == "step" for t in session["tracks"]))
        d = live.get(url("candidates")).json()
        listed = {e["track"] for kind in ("eda", "ibi", "refused") for e in d[kind]}
        self.assertFalse(any(t.startswith("emp_") or t.startswith("atmo_") or t.startswith("gps_") or t.startswith("neon_") for t in listed), listed)
        for kind in ("eda", "ibi"):
            gate(self, live.get(url(kind, "emp_hr_bpm", **whole())), "unknown_track")

    def test_a_file_with_one_value_a_minute_is_never_offered_whatever_its_columns_are_called(self):
        """per_minute.csv has columns 'Skin conductance [uS]' and 'IBI [ms]' that would qualify by title and unit, but one value a minute is a step track: no response and no
        variation between beats can be seen in it. It is neither listed nor answered (the rule is the kind of the track; the title does not matter)."""
        live = S["live"]
        session = json.loads(live.get(f"api/rec/{S['rids'][0]}/session").body)
        kinds = {t["id"]: t["kind"] for t in session["tracks"]}
        self.assertEqual((kinds[S["ids"]["minute_eda"]], kinds[S["ids"]["minute_ibi"]]), ("step", "step"), "premise: the file is a step track")
        d = live.get(url("candidates")).json()
        listed = {e["track"] for kind in ("eda", "ibi", "refused") for e in d[kind]}
        self.assertFalse(listed & {S["ids"]["minute_eda"], S["ids"]["minute_ibi"], "sig_per_minute_heart_rate"}, listed)
        for kind, key in (("eda", "minute_eda"), ("ibi", "minute_ibi")):
            gate(self, live.get(url(kind, S["ids"][key], **whole())), "unknown_track")

    def test_only_lines_of_an_imported_file_are_ever_considered(self):
        """Both halves of the rule, on a stand-in session: a LINE from a file the person imported is considered; a step track from such a file is not; a line from another source
        (the eye tracker, the route, the wristband database) is not either."""
        class Track:
            def __init__(self, tid, kind, source):
                self.id, self.kind, self.source = tid, kind, source

        class Fake:
            def effective_tracks(self):
                return [Track("a", "line", "imported: eda.csv"), Track("b", "step", "imported: per_minute.csv"), Track("c", "line", "wristband"), Track("d", "line", "eye tracker"),
                        Track("e", "step", "wristband"), Track("f", "line", "imported: beats.csv"), Track("g", "line", "imported")]

        self.assertEqual([t.id for t in api_physio._lines(Fake())], ["a", "f"])
        self.assertEqual(api_physio._imported(), "imported: ")

    def test_requests_for_a_dormant_walk_print_and_write_nothing(self):
        live = S["live"]
        before = sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in S["root"].rglob("*") if p.is_file())
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), watching() as writes:
            for rid in S["rids"]:
                live.get(url("candidates", rid=rid))
            live.get(url("eda", S["ids"]["eda"], **whole()))
            live.get(url("ibi", S["ids"]["ibi"], **whole()))
            live.get(url("eda", "nothing", rid=S["rids"][1]))
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        self.assertEqual(writes, [], "a write anywhere on the PC")
        after = sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in S["root"].rglob("*") if p.is_file())
        self.assertEqual(before, after)

    def test_loading_the_feature_is_silent_and_creates_nothing(self):
        """features.load() in a fresh process: nothing on the console, no file or folder in the working folder or the home folder of GazeWake."""
        with tempfile.TemporaryDirectory(prefix="gw physio load ", ignore_cleanup_errors=True) as work:
            work = Path(work)
            home = work / "home"
            home.mkdir()
            env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA")}
            env["GAZEWAKE_HOME"] = str(home)
            code = f"import sys; sys.path.insert(0, {str(ROOT)!r})\nfrom gazewake import features, routes\nprint(features.load())\nprint(sorted(routes.FEATURES))\n"
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=work,
                               stdin=subprocess.DEVNULL, env=env, timeout=120)
            self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)
            lines = r.stdout.splitlines()
            self.assertEqual(lines[0], "[]")
            self.assertIn("'physio'", lines[1])
            self.assertEqual(sorted(p.name for p in work.rglob("*")), ["home"])

    def test_a_broken_physio_module_costs_one_line_and_the_other_features_stay(self):
        env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA")}
        code = (f"import sys, json; sys.path.insert(0, {str(ROOT)!r})\nsys.modules['gazewake.api_physio'] = None\nfrom gazewake import features, routes\n"
                "print(json.dumps({'failed': features.load(), 'features': sorted(routes.FEATURES)}))\n")
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        report = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(report["failed"], ["gazewake.api_physio"])
        self.assertEqual(r.stderr.splitlines(), ["GazeWake: the feature 'api_physio' could not be loaded (ModuleNotFoundError); the rest works."])
        self.assertIn("stats", report["features"])
        self.assertNotIn("physio", report["features"])

    def test_no_existing_answer_changes_by_a_byte_with_the_feature_loaded(self):
        """The same server, asked twice: with the physiology routes and feature name, and with both taken away. Only the list of features in the session may differ."""
        live, rid = S["live"], S["rids"][0]
        paths = ["api/library", f"api/rec/{rid}/session", f"api/rec/{rid}/tracks", f"api/rec/{rid}/lanes", f"api/rec/{rid}/route", f"api/rec/{rid}/annotations",
                 f"api/rec/{rid}/alignment", f"api/rec/{rid}/stats", f"api/rec/{rid}/metrics", "api/stats/variables", "api/stats/labels", f"api/rec/{rid}/export/table.csv",
                 f"api/rec/{rid}/export/tidy_long.csv", f"api/rec/{S['rids'][1]}/session", f"api/rec/{S['rids'][1]}/stats"]
        with_it = {p: live.get(p) for p in paths}
        kept = [r for r in routes._ROUTES if r.handler.__module__ != "gazewake.api_physio"]
        self.assertLess(len(kept), len(routes._ROUTES))
        with mock.patch.object(routes, "_ROUTES", kept), mock.patch.object(routes, "FEATURES", set(routes.FEATURES) - {"physio"}):
            self.assertEqual(live.get(url("candidates")).status, 404)                          # (the switch really took the routes away)
            without = {p: live.get(p) for p in paths}
        for p in paths:
            a, b = with_it[p], without[p]
            self.assertEqual((a.status, a.headers.get("content-type")), (b.status, b.headers.get("content-type")), p)
            if p.endswith("/session"):
                ja, jb = a.json(), b.json()
                self.assertIn("physio", ja["features"])
                self.assertNotIn("physio", jb["features"])
                ja["features"].remove("physio")
                self.assertEqual(ja, jb, p)
            else:
                self.assertEqual(a.body, b.body, p)


# =====================================================================================================================
class Candidates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reply = S["live"].get(url("candidates"))
        cls.d = cls.reply.json()
        cls.by_id = {e["track"]: e for kind in ("eda", "ibi", "refused") for e in cls.d[kind]}

    def test_the_answer_has_the_documented_shape_and_wording(self):
        self.assertEqual(self.reply.status, 200)
        contract.assert_ok(cp.check_candidates(self.d))
        contract.assert_ok(cp.check_physio_wording(self.d))
        contract.assert_ok(cp.check_no_identifiers(self.reply.text, rids=S["rids"], secrets=S["exp1"]["secrets"]))
        self.assertIn(api_physio.FILES_SENTENCE, self.d["notes"])
        self.assertIn(physio.NOT_SEEN_SENTENCE, self.d["notes"])
        self.assertIn("--signals", api_physio.FILES_SENTENCE)

    def test_the_signals_are_sorted_into_skin_conductance_beats_and_refused(self):
        ids = S["ids"]
        self.assertEqual(sorted(e["track"] for e in self.d["eda"]), sorted([ids["eda"], ids["raw"], ids["eda1"], ids["outside"]]))
        self.assertEqual([e["track"] for e in self.d["ibi"]], [ids["ibi"]])
        self.assertEqual(sorted(e["track"] for e in self.d["refused"]), sorted([ids["hr4"], ids["hr"], ids["fixed"]]))
        self.assertNotIn("sig_eda_4hz_temperature", self.by_id)                                # a column that is neither stays unlisted

    def test_units_rates_and_what_can_be_done(self):
        ids, by = S["ids"], self.by_id
        e = by[ids["eda"]]
        self.assertEqual((e["unit"], e["unit_known"], e["needs_unit_confirmation"], e["detection"], e["inside"], e["rate_hz"]), ("uS", True, False, True, True, 4.0))
        e = by[ids["raw"]]
        self.assertEqual((e["unit"], e["unit_known"], e["needs_unit_confirmation"], e["detection"]), ("", False, True, True))
        self.assertIn(physio.UNIT_SENTENCE, e["text"])
        e = by[ids["eda1"]]
        self.assertEqual((e["detection"], e["rate_hz"], e["inside"]), (False, 1.0, True))
        self.assertIn("Only the level can be worked out", e["text"])
        e = by[ids["ibi"]]
        self.assertEqual((e["unit"], e["inside"], e["rows_in_recording"]), ("ms", True, 175))

    def test_a_signal_that_does_not_overlap_the_recording_says_so(self):
        e = self.by_id[S["ids"]["outside"]]
        self.assertEqual((e["inside"], e["detection"], e["samples_in_recording"]), (False, False, 0))
        self.assertIn("outside this recording", e["text"])
        gate(self, S["live"].get(url("eda", S["ids"]["outside"], **whole())), "outside_this_recording")

    def test_a_heart_rate_and_a_fixed_clock_are_refused_with_their_reasons(self):
        by, ids = self.by_id, S["ids"]
        self.assertEqual(by[ids["hr"]]["text"], physio.HEART_RATE_SENTENCE)
        self.assertEqual(by[ids["hr4"]]["text"], physio.HEART_RATE_SENTENCE)
        self.assertEqual(by[ids["fixed"]]["text"], physio.FIXED_CLOCK_SENTENCE)

    def test_each_listed_source_gets_a_sentence_with_its_own_shift(self):
        labels = {a["source"] for a in self.d["alignment"]}
        self.assertEqual(labels, {'Imported file "eda_4hz"', 'Imported file "eda_1hz"', 'Imported file "beats"', 'Imported file "earlier_day"'})
        self.assertTrue(all(a["shift_s"] == 0.0 for a in self.d["alignment"]))

    def test_the_session_tells_the_page_what_it_needs_to_decide_whether_to_ask(self):
        """The page asks for the candidates only if the server lists the feature and the session holds an imported line track (the dormancy gate of the page)."""
        session = json.loads(S["live"].get(f"api/rec/{S['rids'][0]}/session").body)
        self.assertIn("physio", session["features"])
        lines = [t for t in session["tracks"] if t["kind"] == "line" and t["source"].startswith("imported: ")]
        self.assertGreaterEqual(len(lines), 8)
        other = json.loads(S["live"].get(f"api/rec/{S['rids'][1]}/session").body)
        self.assertEqual([t for t in other["tracks"] if t["kind"] == "line" and t["source"].startswith("imported: ")], [])

    def test_only_get_is_answered(self):
        r = S["live"].post(url("candidates"), {})
        self.assertEqual(r.status, 405)


# =====================================================================================================================
class SkinConductance(unittest.TestCase):
    def eda(self, key="eda", **query):
        return S["live"].get(url("eda", S["ids"][key], **query))

    def test_the_responses_at_the_known_onsets_are_found_and_nothing_else(self):
        r = self.eda(**whole())
        self.assertEqual(r.status, 200, r.body[:300])
        d = r.json()
        contract.assert_ok(cp.check_eda(d))
        contract.assert_ok(cp.check_physio_wording(d))
        contract.assert_ok(cp.check_no_identifiers(r.text, rids=S["rids"], secrets=S["exp1"]["secrets"]))
        self.assertEqual(matches(d["responses"]["events"], ONSETS_A), ([], []))
        self.assertEqual(d["responses"]["count"], len(ONSETS_A))
        self.assertTrue(d["responses"]["count_is_lower_bound"])
        self.assertEqual((d["track"]["unit"], d["track"]["unit_confirmed_by_person"]), ("uS", False))
        self.assertEqual(d["detection"], {"ran": True, "code": None, "reason": None})
        self.assertAlmostEqual(d["rate"]["hz"], 4.0, places=6)

    def test_the_thresholds_are_reported_and_used(self):
        d = self.eda(**whole()).json()
        par = d["parameters"]
        self.assertEqual((par["threshold"], par["noise_factor"], par["min_rise_s"], par["max_rise_s"], par["max_gap_s"], par["recovery_search_s"], par["min_valid_s"]),
                         (0.05, 5.0, 0.5, 5.0, 2.0, 10.0, 30.0))
        self.assertEqual(par["range"], [0.0, 100.0])
        q = d["quality"]
        self.assertAlmostEqual(q["floor"], max(0.05, 5 * q["noise_sd"]), places=9)
        self.assertTrue(0.005 < q["noise_sd"] < 0.02, q["noise_sd"])                            # the noise written was 0.01
        d2 = self.eda(**whole(thr="0.35", maxrise="6")).json()
        self.assertEqual((d2["parameters"]["threshold"], d2["parameters"]["max_rise_s"]), (0.35, 6.0))
        self.assertEqual(d2["responses"]["count"], 1)                                          # only the 0.5 response is above 0.35
        self.assertAlmostEqual(d2["responses"]["events"][0]["onset_s"], 80.0, delta=1.5)
        self.assertIn(q["floor_set_by"], ("threshold", "noise"))                                 # (5 x 0.01 is about the 0.05 of the threshold: either may win)
        self.assertEqual(d2["quality"]["floor_set_by"], "threshold")
        self.assertEqual(d2["quality"]["floor"], 0.35)

    def test_the_stretch_picks_the_responses(self):
        d = self.eda(t0=0, t1=65000).json()
        self.assertEqual(d["window"]["t0_ms"], 0.0)
        self.assertEqual(d["window"]["t1_ms"], 65000.0)
        self.assertEqual(matches(d["responses"]["events"], ONSETS_A[:2]), ([], []))
        self.assertEqual(d["responses"]["count"], 2)
        d = self.eda(t0=45000, t1=100000).json()
        self.assertEqual(matches(d["responses"]["events"], ONSETS_A[1:3]), ([], []))
        self.assertEqual(d["responses"]["count"], 2)
        d = self.eda(t0=0, t1=BIG).json()                                                         # beyond the end: cut to the recording
        self.assertAlmostEqual(d["window"]["t1_ms"], S["duration_ms"], places=3)
        self.assertAlmostEqual(d["window"]["duration_s"], S["duration_ms"] / 1000.0, places=3)

    def test_without_a_stretch_the_counted_walk_is_used_and_said(self):
        with_db = Session.open(str(S["live"].entries[0].zip_path), db_path=str(S["live"].entries[0].db_path), tz="UTC")
        from gazewake import metrics
        first, last = metrics.default_window(with_db)
        d = self.eda().json()
        self.assertAlmostEqual(d["window"]["t0_ms"], first, places=3)
        self.assertAlmostEqual(d["window"]["t1_ms"], last, places=3)
        self.assertGreater(first, 0.0)                                                            # the synthetic walk lies inside the recording (15 % to 85 %)
        contract.assert_ok(cp.check_eda(d))

    def test_an_unknown_unit_is_refused_until_the_person_confirms_it(self):
        raw = S["ids"]["raw"]
        r = S["live"].get(url("eda", raw, **whole()))
        gate(self, r, "unit_not_confirmed", 412)
        self.assertEqual(r.json()["error"], physio.UNIT_SENTENCE)
        r = S["live"].get(url("eda", raw, **whole(assume="uS")))
        self.assertEqual(r.status, 200, r.body[:300])
        d = r.json()
        contract.assert_ok(cp.check_eda(d))
        self.assertTrue(d["track"]["unit_confirmed_by_person"])
        self.assertEqual(matches(d["responses"]["events"], ONSETS_B), ([], []))
        self.assertTrue(any("You said that this signal is in microsiemens" in n for n in d["notes"]))
        gate(self, S["live"].get(url("eda", raw, **whole(assume="mS"))), "bad_unit")
        gate(self, S["live"].get(url("eda", raw, **whole(assume=""))), "unit_not_confirmed", 412)
        d = self.eda(**whole(assume="uS")).json()                                                 # confirming a unit that is known changes nothing
        self.assertFalse(d["track"]["unit_confirmed_by_person"])

    def test_every_standing_sentence_is_in_the_answer_whole(self):
        """Whole sentences (a list lookup, not a word in a sentence): the person reads these next to the numbers."""
        d = self.eda(**whole()).json()
        for sentence in (physio.LEVEL_SENTENCE, physio.LOWER_BOUND_SENTENCE, physio.MOVEMENT_SENTENCE, physio.NOISE_SENTENCE, physio.SWEAT_SENTENCE, physio.NOT_SEEN_SENTENCE):
            self.assertIn(sentence, d["notes"])
        self.assertTrue(any(n.startswith("Only rises of at least ") for n in d["notes"]))
        self.assertTrue(any(n.startswith("Found: ") and "(a lower bound)" in n for n in d["notes"]))
        slow = self.eda("eda1", **whole()).json()["notes"]
        self.assertIn(physio.NOT_SEEN_SENTENCE, slow)                                              # also where no response is looked for
        self.assertIn(physio.SWEAT_SENTENCE, slow)
        self.assertNotIn(physio.LOWER_BOUND_SENTENCE, slow)                                        # (there is no count to be a bound of)

    def test_one_value_per_second_refuses_the_responses_and_still_gives_the_level(self):
        r = self.eda("eda1", **whole())
        self.assertEqual(r.status, 200)
        d = r.json()
        contract.assert_ok(cp.check_eda(d))
        self.assertIsNone(d["responses"])
        self.assertEqual((d["detection"]["ran"], d["detection"]["code"], d["detection"]["reason"]), (False, "too_slow", physio.TOO_SLOW_SENTENCE))
        values = S["one_hz"]
        self.assertEqual(d["level"]["n"], len(values))
        self.assertAlmostEqual(d["level"]["mean"], sum(values) / len(values), places=9)
        self.assertEqual((d["level"]["min"], d["level"]["max"]), (min(values), max(values)))
        self.assertIn(physio.TOO_SLOW_SENTENCE, d["notes"])

    def test_a_column_that_is_not_skin_conductance_is_refused(self):
        for key in ("hr", "ibi", "hr4"):
            gate(self, S["live"].get(url("eda", S["ids"][key], **whole())), "not_skin_conductance")

    def test_the_sentence_about_the_shift_names_the_source_and_follows_the_alignment_tab(self):
        live, rid = S["live"], S["rids"][0]
        base = self.eda(**whole()).json()
        self.assertEqual(base["alignment"], {"source": 'Imported file "eda_4hz"', "shift_s": 0.0, "sentence": base["alignment"]["sentence"]})
        self.assertIn('Imported file "eda_4hz"', base["alignment"]["sentence"])
        self.assertIn("own shift", base["alignment"]["sentence"])
        r = live.put(f"api/rec/{rid}/alignment", {"revision": None, "offsets_s": {"imported: eda_4hz": 7.5}})
        self.assertEqual(r.status, 200, r.body)
        try:
            shifted = self.eda(**whole()).json()
            self.assertEqual(shifted["alignment"]["shift_s"], 7.5)
            self.assertIn("7.5", shifted["alignment"]["sentence"])
            self.assertEqual(matches(shifted["responses"]["events"], ONSETS_A, shift=7.5), ([], []))      # every response moved by the shift, and none was lost
            other = live.get(url("eda", S["ids"]["eda1"], **whole())).json()                           # another file of the same walk: its own shift, still zero
            self.assertEqual(other["alignment"]["shift_s"], 0.0)
            cand = live.get(url("candidates")).json()
            self.assertEqual({a["source"]: a["shift_s"] for a in cand["alignment"]}['Imported file "eda_4hz"'], 7.5)
        finally:
            live.put(f"api/rec/{rid}/alignment", {"revision": None, "offsets_s": {}})
        self.assertEqual(self.eda(**whole()).json()["alignment"]["shift_s"], 0.0)

    def test_refusals_have_a_code_and_a_sentence_and_never_a_404(self):
        eda = S["ids"]["eda"]
        cases = [(url("eda", **whole()), "no_track"), (url("eda", "nothing", **whole()), "unknown_track"), (url("eda", eda, **whole(thr="0")), "bad_threshold"),
                 (url("eda", eda, **whole(thr="9")), "bad_threshold"), (url("eda", eda, **whole(thr="abc")), "bad_value"), (url("eda", eda, **whole(maxrise="99")), "bad_max_rise"),
                 (url("eda", eda, t0=5000, t1=5000), "bad_stretch"), (url("eda", eda, t0=9000, t1=1000), "bad_stretch"), (url("eda", eda, t0=BIG // 2, t1=BIG), "outside_recording"),
                 (url("eda", eda, t0="x", t1=5000), "bad_value"), (url("eda", eda, assume="kS"), "bad_unit")]
        for path, code in cases:
            gate(self, S["live"].get(path), code)

    def test_a_stretch_with_too_many_values_is_refused_with_a_plain_sentence(self):
        with mock.patch.object(physio, "MAX_SAMPLES", 100):
            gate(self, self.eda(**whole()), "too_many_samples")
        self.assertEqual(self.eda(**whole()).status, 200)

    def test_a_failure_inside_is_a_plain_500_and_one_console_line(self):
        err = io.StringIO()
        with mock.patch.object(physio, "eda", side_effect=RuntimeError("C:/secret/path")), contextlib.redirect_stderr(err):
            r = self.eda(**whole())
        self.assertEqual(r.status, 500)
        self.assertEqual(r.json()["error"], api_physio.FAILED_SENTENCE)
        self.assertNotIn("secret", r.text)
        self.assertEqual(err.getvalue().count("\n"), 1)
        self.assertNotIn("secret", err.getvalue())

    def test_nothing_is_written(self):
        """Nothing in the folder of the test changes, and nothing is written ANYWHERE else on the PC (the working folder, the temporary folder, the user's folder: the audit
        hook sees every write of this process, by any thread)."""
        before = sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in S["root"].rglob("*") if p.is_file())
        with watching() as writes:
            for path in (url("candidates"), url("eda", S["ids"]["eda"], **whole()), url("eda", S["ids"]["raw"], **whole(assume="uS")), url("ibi", S["ids"]["ibi"], **whole())):
                self.assertEqual(S["live"].get(path).status, 200)
        after = sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in S["root"].rglob("*") if p.is_file())
        self.assertEqual(before, after)
        self.assertEqual(writes, [], "a route wrote something somewhere on the PC")


# =====================================================================================================================
class BeatIntervals(unittest.TestCase):
    def ibi(self, key="ibi", **query):
        return S["live"].get(url("ibi", S["ids"][key], **query))

    def test_the_measures_of_alternating_800_and_850_milliseconds(self):
        """175 intervals alternating 800 and 850 ms, 88 of 800 and 87 of 850 (the first row is at 0.8 s): the mean is (88 x 800 + 87 x 850) / 175, every difference is 50, so
        RMSSD = 50 and pNN50 = 0 (50 is not above 50); the last row is at 144.3 s, before the 150 s of the recording, so all of them count; 174 differences."""
        r = self.ibi(**whole())
        self.assertEqual(r.status, 200, r.body[:300])
        d = r.json()
        contract.assert_ok(cp.check_ibi(d))
        contract.assert_ok(cp.check_physio_wording(d))
        contract.assert_ok(cp.check_no_identifiers(r.text, rids=S["rids"], secrets=S["exp1"]["secrets"]))
        self.assertEqual((d["rows"], d["beats"], d["dropped"], d["pairs"]), (175, 175, 0, 174))
        m = d["measures"]
        self.assertEqual((m["rmssd_ms"], m["pnn50_percent"]), (50.0, 0.0))
        self.assertAlmostEqual(m["mean_nn_ms"], (88 * 800 + 87 * 850) / 175, places=9)
        self.assertAlmostEqual(m["mean_heart_rate_per_min"], 60000.0 / m["mean_nn_ms"], places=9)
        self.assertTrue(d["gates"]["ok"])
        self.assertTrue(d["short_window"])
        self.assertIn(physio.SHORT_WINDOW_SENTENCE, d["notes"])
        for sentence in (physio.VARIATION_SENTENCE, physio.PULSE_SENTENCE, physio.NOT_SEEN_SENTENCE):                 # (whole sentences: the person reads them next to the numbers)
            self.assertIn(sentence, d["notes"])
        self.assertEqual(d["track"], {"id": S["ids"]["ibi"], "label": "IBI", "unit": "ms"})

    def test_a_short_stretch_gives_no_numbers_and_says_why(self):
        d = self.ibi(t0=0, t1=20000).json()
        contract.assert_ok(cp.check_ibi(d))
        self.assertIsNone(d["measures"])
        self.assertEqual(d["gates"]["reasons"], [physio.GATE_COUNT_SENTENCE, physio.GATE_TIME_SENTENCE])
        for sentence in d["gates"]["reasons"]:
            self.assertIn(sentence, d["notes"])

    def test_a_heart_rate_is_never_beats(self):
        r = self.ibi("hr", **whole())
        gate(self, r, "heart_rate")
        self.assertEqual(r.json()["error"], physio.HEART_RATE_SENTENCE)
        gate(self, self.ibi("hr4", **whole()), "heart_rate")

    def test_values_on_a_fixed_clock_and_other_signals_are_refused(self):
        r = self.ibi("fixed", **whole())
        gate(self, r, "fixed_clock")
        self.assertEqual(r.json()["error"], physio.FIXED_CLOCK_SENTENCE)
        r = self.ibi("eda", **whole())
        gate(self, r, "beat_unit")
        self.assertEqual(r.json()["error"], physio.BEAT_UNIT_SENTENCE)
        gate(self, self.ibi("outside", **whole()), "outside_this_recording")

    def test_the_other_refusals(self):
        ibi = S["ids"]["ibi"]
        for path, code in ((url("ibi", **whole()), "no_track"), (url("ibi", "nothing", **whole()), "unknown_track"), (url("ibi", ibi, t0=5, t1=5), "bad_stretch"),
                           (url("ibi", ibi, t0=BIG // 2, t1=BIG), "outside_recording"), (url("ibi", ibi, t0="x", t1=9), "bad_value")):
            gate(self, S["live"].get(path), code)
        with mock.patch.object(physio, "MAX_BEATS", 50):
            gate(self, self.ibi(**whole()), "too_many_samples")

    def test_the_shift_of_a_beat_file_is_its_own(self):
        live, rid = S["live"], S["rids"][0]
        r = live.put(f"api/rec/{rid}/alignment", {"revision": None, "offsets_s": {"imported: beats": -3.25}})
        self.assertEqual(r.status, 200, r.body)
        try:
            d = self.ibi(**whole()).json()
            self.assertEqual(d["alignment"]["shift_s"], -3.25)
            self.assertIn("-3.25", d["alignment"]["sentence"])
            self.assertEqual(d["rows"], 175 - 3)                                                  # the rows at 0.8, 1.65 and 2.45 s moved in front of the recording
        finally:
            live.put(f"api/rec/{rid}/alignment", {"revision": None, "offsets_s": {}})


# =====================================================================================================================
class GivenWithTheOption(unittest.TestCase):
    """--signals attaches ONE file to EVERY recording of a run. That is not a route for the signal of one walk: the notes say so whenever a file of the walk does not lie in the
    folder called signals next to its zip. (The routes still work on such a file: it is a signals file like any other.)"""

    @classmethod
    def setUpClass(cls):
        from gazewake import cli
        folder = S["root"] / "given"
        folder.mkdir(exist_ok=True)
        path = folder / "wristband_eda.csv"
        times = [k / 4 for k in range(160)]
        values = eda_values(5, times, [(10.0, 0.3)])
        write_csv(path, ["timestamp_ns", "Skin conductance [uS]"], [[S["start"] + round(t * NS), values[i]] for i, t in enumerate(times)])
        cls.live = Live(cli.attach_signals(list(S["live"].entries), [str(path)]), S["root"] / "notes_given")

    @classmethod
    def tearDownClass(cls):
        cls.live.close()

    def test_every_recording_of_the_run_gets_the_file_and_the_notes_say_it_is_not_one_walks(self):
        for index in (0, 1):
            d = self.live.get(url("candidates", rid=self.live.rids[index])).json()
            contract.assert_ok(cp.check_candidates(d))
            contract.assert_ok(cp.check_physio_wording(d))
            self.assertIn("sig_wristband_eda_skin_conductance", [e["track"] for e in d["eda"]], index)
            self.assertEqual(d["notes"], [api_physio.FILES_SENTENCE, api_physio.ARGUMENT_SENTENCE, physio.NOT_SEEN_SENTENCE])
        d = S["live"].get(url("candidates")).json()
        self.assertNotIn(api_physio.ARGUMENT_SENTENCE, d["notes"])                              # the folder next to the zip alone: no such note

    def test_a_walk_with_no_other_signals_still_lists_nothing_without_the_option(self):
        d = S["live"].get(url("candidates", rid=S["rids"][1])).json()
        self.assertEqual((d["eda"], d["notes"]), ([], []))


# =====================================================================================================================
class Sentences(unittest.TestCase):
    def test_every_sentence_of_the_routes_passes_the_lint_without_any_exemption(self):
        texts = list(api_physio.ALL_SENTENCES) + list(physio.ALL_SENTENCES) + [api_physio.ALIGNMENT_SENTENCE.format(label='Imported file "x"', shift="+5")]
        contract.assert_ok(contract.check_banned_words(texts, where="text", rules=cp.ALL_BANNED))
        contract.assert_ok(contract.check_hedged(texts, where="text"))

    def test_the_sentences_built_from_numbers_pass_the_lint_too(self):
        """The notes that carry a count (rises left out next to missing data, values left out, the number of responses) only appear in some answers: build such answers here."""
        rnd = random.Random(3)
        times = [k / 4 for k in range(960) if not 103.6 <= k / 4 < 107.6]
        values = [2.0 + bateman(t - 100.0, 0.3, 1.5, 6.0) + bateman(t - 180.0, 0.3) + rnd.gauss(0, 0.005) for t in times]
        values[5], values[6] = math.nan, -1.0
        result = physio.eda(times, values)
        self.assertEqual(result["quality"]["dropped_near_gap"], 1)
        align = {"source": 'Imported file "x"', "shift_s": 0.0, "sentence": api_physio.ALIGNMENT_SENTENCE.format(label='Imported file "x"', shift="0")}
        notes = api_physio._eda_notes(result, align, None, True)
        self.assertTrue(any("left out" in n and "missing data" in n for n in notes), notes)
        self.assertTrue(any("values were left out" in n for n in notes), notes)
        slow = physio.eda([float(k) for k in range(100)], [2.0] * 100)
        for answer in (notes, api_physio._eda_notes(slow, align, "The walk is only partly inside the recording.", False)):
            contract.assert_ok(contract.check_banned_words(answer, where="note", rules=cp.ALL_BANNED))
            contract.assert_ok(contract.check_hedged(answer, where="note"))
        short = physio.ibi(*([0.8 * k for k in range(1, 41)], [800.0] * 40), "ms")
        for sentence in short["gates"]["reasons"] + short["notes"]:
            contract.assert_ok(contract.check_banned_words(sentence, where="note", rules=cp.ALL_BANNED))
            contract.assert_ok(contract.check_hedged(sentence, where="note"))

    def test_the_banned_words_include_the_ones_this_feature_must_never_use(self):
        for word in ("stress", "emotion", "arousal", "comfortable", "calm", "healthy", "significant", "felt"):
            self.assertTrue(contract.banned_hits(word, cp.ALL_BANNED), word)
        self.assertEqual(contract.banned_hits("A rising level may come from sweating to cool down.", cp.ALL_BANNED), [])


# =====================================================================================================================
class TheChecksCanFail(unittest.TestCase):
    """Each rule of the routes is judged by tests above that pass on the real module. Here the rule is broken in memory (the server runs in this process, so the change reaches its
    threads) and the tests that guard it must fail. A test that stays green when the rule is gone proves nothing."""

    def green(self, cls, name) -> bool:
        result = unittest.TestResult()
        unittest.TestSuite([cls(name)]).run(result)
        return result.wasSuccessful()

    def test_each_broken_rule_is_noticed(self):
        import contextlib
        real_lines = api_physio._lines
        real_unit = physio.unit_kind
        real_fast = physio.fast_enough
        real_check = physio.check_beats
        real_sentence = api_physio.ALIGNMENT_SENTENCE

        def written(*a, **k):
            (S["root"] / "oops.txt").write_text("written by a route", encoding="utf-8")
            return real_lines(*a, **k)

        def writer_to(path):
            def write(*a, **k):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("written by a route")
                os.remove(path)
                return real_lines(*a, **k)
            return write

        mutants = {
            "a route writes into the working folder": (SkinConductance, "test_nothing_is_written", [mock.patch.object(api_physio, "_lines", writer_to(Path.cwd() / "gw_physio_control.tmp"))]),
            "a route writes into the real temporary folder": (SkinConductance, "test_nothing_is_written", [mock.patch.object(api_physio, "_lines", writer_to(Path(tempfile.gettempdir()) / "gw_physio_control.tmp"))]),
            "a route writes into the user's folder": (SkinConductance, "test_nothing_is_written", [mock.patch.object(api_physio, "_lines", writer_to(Path.home() / "gw_physio_control.tmp"))]),
            "a dormant walk's request writes into the temporary folder": (Dormant, "test_requests_for_a_dormant_walk_print_and_write_nothing", [mock.patch.object(api_physio, "_lines", writer_to(Path(tempfile.gettempdir()) / "gw_physio_control.tmp"))]),
            "the kind of a track is not looked at": (Dormant, "test_a_file_with_one_value_a_minute_is_never_offered_whatever_its_columns_are_called", [mock.patch.object(api_physio, "_lines", lambda s: [t for t in s.effective_tracks() if str(t.source).startswith("imported: ")])]),
            "a line of another source is considered": (Dormant, "test_only_lines_of_an_imported_file_are_ever_considered", [mock.patch.object(api_physio, "_lines", lambda s: [t for t in s.effective_tracks() if t.kind == "line"])]),
            "the unit is never asked about": (SkinConductance, "test_an_unknown_unit_is_refused_until_the_person_confirms_it", [mock.patch.object(physio, "unit_kind", lambda u: "uS")]),
            "a heart rate is read as beat intervals": (BeatIntervals, "test_a_heart_rate_is_never_beats", [
                mock.patch.object(physio, "check_beats", lambda *a, **k: {**real_check(*a, **k), "ok": True, "code": None, "reason": None}),
                mock.patch.object(physio, "unit_kind", lambda u: "ms" if real_unit(u) == "bpm" else real_unit(u)), mock.patch.object(physio, "heart_rate_name", lambda *a: False)]),
            "every track, also the per-minute table, is offered": (Dormant, "test_the_per_minute_wristband_table_is_never_offered", [mock.patch.object(api_physio, "_lines", lambda s: list(s.effective_tracks()))]),
            "1 value per second is searched for responses": (SkinConductance, "test_one_value_per_second_refuses_the_responses_and_still_gives_the_level", [mock.patch.object(physio, "fast_enough", lambda step: True)]),
            "the sentence about the shift does not name the source": (SkinConductance, "test_the_sentence_about_the_shift_names_the_source_and_follows_the_alignment_tab", [mock.patch.object(api_physio, "ALIGNMENT_SENTENCE", "These times follow a shift of {label} (now {shift} s).")]),
            "the shift of the source is not looked up": (SkinConductance, "test_the_sentence_about_the_shift_names_the_source_and_follows_the_alignment_tab", [mock.patch.object(api_physio, "_signed", lambda x: "0")]),
            "a route writes a file": (SkinConductance, "test_nothing_is_written", [mock.patch.object(api_physio, "_lines", written)]),
            "a signal outside the recording is worked out": (Candidates, "test_a_signal_that_does_not_overlap_the_recording_says_so", [mock.patch.object(api_physio, "OUTSIDE_TEXT", "Nothing to say here.")]),
            "the threshold of the page is ignored": (SkinConductance, "test_the_thresholds_are_reported_and_used", [mock.patch.object(physio, "THRESHOLD_US", 0.05), mock.patch.object(api_physio, "_number", lambda req, key, default: default)]),
        }
        for what, (cls, name, patches) in mutants.items():
            with self.subTest(rule=what):
                self.assertTrue(self.green(cls, name), f"{what}: premise, the test fails on the real module")
                with contextlib.ExitStack() as stack:
                    for p in patches:
                        stack.enter_context(p)
                    broken = self.green(cls, name)
                (S["root"] / "oops.txt").unlink(missing_ok=True)
                self.assertFalse(broken, f"{what}: the test did not notice")
        del real_unit, real_fast, real_sentence


if __name__ == "__main__":
    unittest.main(verbosity=2)
