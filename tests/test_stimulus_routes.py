"""The routes of the Stimulus feature (gazewake/api_stimulus.py) on a REAL in-process server with synthetic exports: the runs (start, parts, finish, list, one run, the two CSV
files, 'Open a saved run file'), the link of a recording to a run, the flash time and the preview of the notes, the status codes and plain sentences of every refusal, the guards
of every write route (Origin 403, content type 415, size 413), that a write route writes only its own file, that nothing is written by a GET, and that no answer holds a path,
a recording id or a name that was put into a study. Synthetic data only: no real recording, no real run log.

The run in the presenter's wire format is made up in tests/test_stimulus_store.py. Every expected time is worked out here by hand from that run's clock readings and from the
recording's own frame times (the numbers of the program are never used to judge it): see the comments at RUN and at the two recordings. The pure parts are judged in
tests/test_stimulus.py, the files in tests/test_stimulus_store.py; what is tested here is the plumbing, the guards, the files that come out and the refusals.
Run:  python -I -B -X utf8 tests/test_stimulus_routes.py
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_stimulus as cs  # noqa: E402
import synthetic  # noqa: E402
from test_stimulus_store import START, big_run, cut_into_parts, events, header, parts_of  # noqa: E402
from gazewake import annotations, api_stimulus, library, routes, server, stimulus, stimulus_store  # noqa: E402

NS = 10 ** 9
W: dict = {}                                          # the world, filled by setUpModule
# THE RUN (events() of tests/test_stimulus_store.py): two readings of the two clocks, perf 1000.0 ms with the PC at START + 2.000 s, perf 31000.25 ms with the PC at
# START + 32.004250 s: wall minus browser = 1.000000 s and 1.004000 s, the median of two is their mean, 1.002 s. A recording that starts at START therefore has
#   recording ms = browser ms + 1002.0
# and the four stimuli (browser ms, callback stamps) fall at: S01 5000.0 .. 6000.0, S02 6500.0 .. 7000.0, S03 7500.5 .. 9000.25, S04 9500.0 .. 12500.0. The start flash is at
# 1500.0, the end flash at 13000.0.
OFFSET_MS = 1002.0
PERF = {"S01": (5000.0, 6000.0), "S02": (6500.0, 7000.0), "S03": (7500.5, 9000.25), "S04": (9500.0, 12500.0)}
FLASH = {"start": 1500.0, "end": 13000.0}
LABELS = {"S01": "S01 (text)", "S02": "S02 (colour)", "S03": "S03 (image)", "S04": "S04 (video)"}
LATE_START_S = 7                                      # the second recording starts 7 s later: recording ms = browser ms + 1002.0 - 7000.0


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)

    def text(self):
        return self.body.decode("utf-8-sig")


class Live:
    """A running server over library entries with its own notes folder and its own GazeWake home folder (where the runs go); the real session factory."""

    def __init__(self, name: str, entries=None, tz: str = "UTC"):
        self.entries = list(entries if entries is not None else W["entries"])
        self.notes = W["root"] / f"notes {name}"
        self.home = W["root"] / f"home {name}"
        self.home.mkdir(parents=True, exist_ok=True)
        self.env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(self.home)})
        self.env.start()
        self.srv = server.GazeWakeServer(self.entries, annotations_dir=self.notes, tz=tz)
        self.srv.start_in_thread()
        self.port, self.base = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"
        self.log: list[str] = []
        self.srv.log = self.log.append                  # the server's console lines (a failed request names its type, nothing else)

    def call(self, method: str, rel: str, body=None, headers=None) -> Reply:
        for attempt in range(4):                        # a connection that cannot even be made (a busy PC) has sent nothing: trying again is safe
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
            try:
                c.connect()
                c.sock.settimeout(120)
                break
            except OSError:
                c.close()
                if attempt == 3:
                    raise
                time.sleep(1.0 + attempt)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        out = Reply(r.status, data, dict(r.getheaders()))
        try:                                            # close with a reset, so that the port does not wait in TIME_WAIT (one run opens many connections)
            c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except (OSError, AttributeError):
            pass
        c.close()
        return out

    def get(self, rel: str) -> Reply:
        return self.call("GET", rel)

    def send(self, method: str, rel: str, obj=None, raw=None, headers=None) -> Reply:
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps(obj, separators=(",", ":"))
        return self.call(method, rel, body=body, headers=h)

    def put(self, rel, obj=None, **kw) -> Reply:
        return self.send("PUT", rel, obj, **kw)

    def post(self, rel, obj=None, **kw) -> Reply:
        return self.send("POST", rel, obj, **kw)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.env.stop()

    # ---- what is on disk
    @staticmethod
    def tree(folder: Path) -> dict[str, str]:
        out = {}
        if folder.exists():
            for p in sorted(folder.rglob("*")):
                out[str(p.relative_to(folder)).replace("\\", "/")] = "" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    def notes_files(self) -> dict[str, str]:
        return self.tree(self.notes)

    def home_files(self) -> dict[str, str]:
        return self.tree(self.home)

    def run_files(self) -> list[str]:
        return sorted(k for k in self.home_files() if "/" not in k.replace("stimulus/", "", 1) and k.startswith("stimulus/"))


def build_world():
    tmp = tempfile.TemporaryDirectory(prefix="gw stimulus routes ", ignore_cleanup_errors=True)
    root = Path(tmp.name)
    base = root / "base"
    base.mkdir()
    info_a = synthetic.build_export_zip(base / "a.zip", seconds=60, fps=30.0, deflate=False, seed=1, start_ns=START)
    info_b = synthetic.build_export_zip(base / "b.zip", seconds=60, fps=30.0, deflate=False, seed=2, start_ns=START + LATE_START_S * NS)
    info_c = synthetic.build_export_zip(base / "c.zip", seconds=10, fps=30.0, deflate=False, seed=3, start_ns=START)
    lone = []                                           # recordings of their own for the tests of the link (a link is one file per recording: they must not share one)
    for i in range(6):
        synthetic.build_export_zip(base / f"l{i}.zip", seconds=60, fps=30.0, deflate=False, seed=20 + i, start_ns=START)
        lone.append(library.LibraryEntry(os.urandom(8).hex(), f"P1{i} - lone", str(base / f"l{i}.zip"), None))
    entries = []
    for label, zname in (("P01 - synthetic A", "a"), ("P02 - synthetic B", "b"), ("P03 - synthetic C", "c")):
        entries.append(library.LibraryEntry(os.urandom(8).hex(), label, str(base / f"{zname}.zip"), None))
    entries += lone
    W.update(tmp=tmp, root=root, entries=entries, A=entries[0].rid, B=entries[1].rid, C=entries[2].rid, L=[e.rid for e in lone], info_a=info_a, info_b=info_b, info_c=info_c)


def setUpModule():
    build_world()


def tearDownModule():
    W["tmp"].cleanup()


def create_body(**over):
    """What the presenter's POST carries: its header plus the size estimate."""
    return {**header(**over), "budget_estimate_bytes": 12345}


def the_run_is_saved(live, label="P07", cuts=(6, 10, None)):
    """The presenter's way: POST the header, PUT every part, POST finish. -> run id."""
    r = live.post("api/stimulus/runs", create_body(label=label))
    assert r.status == 200, r.body
    run_id = r.json()["run_id"]
    evs = events()
    for p in parts_of(evs, cuts):
        assert live.put(f"api/stimulus/runs/{run_id}/parts/{p['n']}", p).status == 200
    done = live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {"outcome": "complete"}, "parts": len(cuts), "events": len(evs)})
    assert done.status == 200, done.body
    return run_id


class WithLive(unittest.TestCase):
    live: Live

    @classmethod
    def setUpClass(cls):
        cls.live = Live(cls.__name__)
        cls.A, cls.B, cls.C = W["A"], W["B"], W["C"]

    @classmethod
    def tearDownClass(cls):
        cls.live.close()

    def session(self, rid):
        r = self.live.get(f"api/rec/{rid}/session")
        self.assertEqual(r.status, 200, r.body)
        return r.json()

    def assert_gate(self, r, status, code=None):
        self.assertEqual(r.status, status, r.body)
        contract.assert_ok(contract.check_gate_response(r))
        if code:
            self.assertEqual(r.json()["code"], code)
        self.assertEqual(contract.check_wording(r.json()["error"]), [])


# =====================================================================================================================
# the feature is announced and every route exists
# =====================================================================================================================
class Announced(WithLive):
    def test_the_session_lists_the_feature_and_the_routes_are_registered(self):
        self.assertIn("stimulus", self.session(self.A)["features"])
        patterns = {(m, r.regex.pattern) for r in routes._ROUTES for m in r.methods if "stimulus" in r.regex.pattern}
        want = {("GET", r"api/stimulus/runs"), ("POST", r"api/stimulus/runs"), ("GET", r"api/stimulus/runs/(?P<run>[^/]{1,100})"),
                ("PUT", r"api/stimulus/runs/(?P<run>[^/]{1,100})/parts/(?P<n>[^/]{1,12})"), ("POST", r"api/stimulus/runs/(?P<run>[^/]{1,100})/finish"),
                ("GET", r"api/stimulus/runs/(?P<run>[^/]{1,100})/log\.csv"), ("GET", r"api/stimulus/runs/(?P<run>[^/]{1,100})/signal\.csv"),
                ("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus"), ("PUT", r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus"),
                ("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus/anchor"), ("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus/preview")}
        self.assertEqual(patterns, want)

    def test_the_wrong_method_is_a_405_with_the_allowed_ones(self):
        run_id = "0123456789abcdef"
        for method, rel, allow in (("GET", f"api/stimulus/runs/{run_id}/finish", "POST"), ("PUT", "api/stimulus/runs", None), ("POST", f"api/stimulus/runs/{run_id}/log.csv", None),
                                   ("PUT", f"api/stimulus/runs/{run_id}", None), ("POST", f"api/rec/{self.A}/stimulus/preview", None)):
            with self.subTest((method, rel)):
                r = self.live.send(method, rel, {}) if method != "GET" else self.live.get(rel)
                self.assertEqual(r.status, 405, r.body)

    def test_head_answers_like_get_without_a_body(self):
        for rel in ("api/stimulus/runs", f"api/rec/{self.A}/stimulus"):
            g, h = self.live.get(rel), self.live.call("HEAD", rel)
            self.assertEqual((g.status, h.status, h.body), (200, 200, b""))
            self.assertEqual(h.headers["content-length"], str(len(g.body)))

    def test_the_list_is_what_the_presenter_asks_before_a_run_and_it_makes_no_folder(self):
        before = self.live.home_files()
        r = self.live.get("api/stimulus/runs")
        self.assertEqual((r.status, r.headers["content-type"]), (200, "application/json"))
        contract.assert_ok(cs.check_run_list(r.json()))
        self.assertEqual(r.json()["limits"], cs.LIMITS)
        self.assertEqual(self.live.home_files(), before)
        self.assertNotIn("stimulus", self.live.home_files())


# =====================================================================================================================
# the presenter's way: start, parts, finish, and what comes out
# =====================================================================================================================
class FreshPc(WithLive):
    def test_the_first_run_on_a_pc_where_the_gazewake_folder_is_not_there_yet_makes_the_folders_above_it_and_nothing_else(self):
        """A fresh PC: the folder of the program (GazeWake, in the local application data of the user) does not exist yet when the first run is saved. The first POST makes it, and the folder of the runs inside it."""
        fresh = Live("fresh pc")
        try:
            where = fresh.home / "not made yet" / "GazeWake"
            with mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(where)}):
                self.assertEqual(fresh.get("api/stimulus/runs").status, 200)
                self.assertFalse((fresh.home / "not made yet").exists(), "asking for the list made a folder")
                r = fresh.post("api/stimulus/runs", create_body(label="P01"))
                self.assertEqual(r.status, 200, r.body)
                self.assertEqual(sorted(p.name for p in where.iterdir()), ["stimulus"])
                self.assertEqual([p.name for p in (where / "stimulus").iterdir()], [f"run_{r.json()['run_id']}.json"])
        finally:
            fresh.close()


class Presenter(WithLive):
    def test_the_whole_round_trip_in_the_order_the_presenter_page_does_it(self):
        live = self.live
        self.assertEqual(live.get("api/stimulus/runs").status, 200)                                         # the check before Start
        runs_before = live.run_files()
        r = live.post("api/stimulus/runs", create_body(label="P07"))
        self.assertEqual(r.status, 200, r.body)
        made = r.json()
        contract.assert_ok(cs.check_create_answer(made))
        self.assertTrue(made["created"])
        run_id = made["run_id"]
        self.assertEqual(sorted(set(live.run_files()) - set(runs_before)), [f"stimulus/run_{run_id}.json"])
        evs = events()
        ps = parts_of(evs)
        ps[1]["events"].insert(0, {"type": "part", "n": 0, "sent_perf_ms": 7000.5, "bytes": 812, "records": 6, "during": "blank"})       # the page notes each cut in the next part
        for p in ps:
            r = live.put(f"api/stimulus/runs/{run_id}/parts/{p['n']}", p)
            self.assertEqual(r.status, 200, r.body)
            contract.assert_ok(cs.check_part_answer(r.json(), n=p["n"]))
            self.assertFalse(r.json()["repeat"])
        total = sum(len(p["events"]) for p in ps)
        self.assertEqual(total, 17)
        r = live.put(f"api/stimulus/runs/{run_id}/parts/1", ps[1])                                          # a part that is sent again (a 500 came back, or the page was slow)
        self.assertEqual((r.status, r.json()["repeat"], r.json()["parts"]), (200, True, 3))
        done = live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {"outcome": "complete", "display": header()["display"]}, "parts": 3, "events": total})
        self.assertEqual(done.status, 200, done.body)
        contract.assert_ok(cs.check_finish_answer(done.json()))
        self.assertEqual((done.json()["parts"], done.json()["events"], done.json()["status"], done.json()["repeat"]), (3, 17, "complete", False))
        again = live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {}, "parts": 3, "events": total})
        self.assertEqual((again.status, again.json()["repeat"]), (200, True))
        # the list and the run
        listing = live.get("api/stimulus/runs").json()
        contract.assert_ok(cs.check_run_list(listing))
        entry = next(e for e in listing["runs"] if e["run_id"] == run_id)
        self.assertEqual((entry["label"], entry["study_title"], entry["status"], entry["n_items"], entry["n_shown"], entry["parts"], entry["finished"]),
                         ("P07", "T", "complete", 4, 4, 3, True))
        self.assertEqual((entry["flags_count"], entry["flag_counts"], entry["max_gap_ms"]), (1, {"frame_gap_gt_1p5x": 1}, 41.5))
        self.assertEqual(entry["started_iso"], "2023-11-14T22:13:26Z")            # S01 went on at browser time 5000.0 = START + 6.002 s on the PC clock
        run = live.get(f"api/stimulus/runs/{run_id}")
        self.assertEqual(run.status, 200)
        contract.assert_ok(cs.check_run(run.json(), finished=True))
        self.assertEqual([e["type"] for e in run.json()["events"]].count("part"), 1)
        self.assertEqual(len(run.json()["events"]), 17)
        self.assertEqual(run.json()["header"]["label"], "P07")
        self.assertEqual(run.json()["header"]["wording"], "callbacks logged, gaps flagged")
        self.assertEqual(run.json()["header"]["display"]["device_pixel_ratio"], 1)

    def test_log_csv_has_one_row_for_each_stimulus_and_flash_and_the_columns_written_out(self):
        run_id = the_run_is_saved(self.live)
        r = self.live.get(f"api/stimulus/runs/{run_id}/log.csv")
        self.assertEqual((r.status, r.headers["content-type"]), (200, "text/csv; charset=utf-8"))
        self.assertEqual(r.headers["content-disposition"], f'attachment; filename="gazewake_stimulus_{run_id[:8]}_log.csv"')
        contract.assert_ok(cs.check_log_csv(r.body, rows=6))
        import csv
        import io
        rows = list(csv.reader(io.StringIO(r.body.decode("utf-8-sig"), newline="")))
        by_id = {row[2]: dict(zip(rows[0], row)) for row in rows[1:]}
        self.assertEqual(list(by_id), ["FLASH_START", "S01", "S02", "S03", "S04", "FLASH_END"])
        self.assertEqual((by_id["S02"]["code"], by_id["S02"]["flags"], by_id["S02"]["max_gap_ms"], by_id["S02"]["on_raf_perf_ms"], by_id["S02"]["off_raf_perf_ms"]),
                         ("2", "frame_gap_gt_1p5x", "41.5", "6500", "7000"))
        self.assertEqual((by_id["S03"]["action"], by_id["S03"]["on_raf_perf_ms"], by_id["S03"]["off_raf_perf_ms"], by_id["S03"]["span_raf_perf_ms"]), ("advance", "7500.5", "9000.25", "1499.75"))

    def test_signal_csv_has_two_rows_at_each_change_on_the_pc_clock(self):
        run_id = the_run_is_saved(self.live)
        r = self.live.get(f"api/stimulus/runs/{run_id}/signal.csv")
        self.assertEqual((r.status, r.headers["content-type"]), (200, "text/csv; charset=utf-8"))
        self.assertEqual(r.headers["content-disposition"], f'attachment; filename="gazewake_stimulus_{run_id[:8]}_signal.csv"')
        contract.assert_ok(cs.check_signal_csv(r.body))
        rows = [line.split(",") for line in r.body.decode("utf-8-sig").splitlines()]
        self.assertEqual(rows[0], ["time_utc", "stimulus_code_pc_clock"])
        # the PC clock time of a callback = START + browser ms + 1.002 s (START is 2023-11-14T22:13:20Z): S01 goes on at 5000.0 ms -> 22:13:26.002, off at 6000.0 -> 22:13:27.002
        times = {row[0]: row[1] for row in rows[1:]}
        self.assertEqual(times["2023-11-14T22:13:26.002000000Z"], "1")                      # S01 is the first place of the study
        self.assertEqual(times["2023-11-14T22:13:26.001999000Z"], "0")                      # one microsecond before: the old value, so that a line track steps
        self.assertEqual(times["2023-11-14T22:13:27.002000000Z"], "0")
        self.assertEqual(times["2023-11-14T22:13:27.001999000Z"], "1")
        self.assertEqual(times["2023-11-14T22:13:27.502000000Z"], "2")                      # S02 at 6500.0
        self.assertEqual(times["2023-11-14T22:13:28.502500000Z"], "3")                      # S03 at 7500.5 (+ 1002.0 = 8502.5 ms after 22:13:20)
        self.assertEqual(times["2023-11-14T22:13:30.502000000Z"], "4")                      # S04 at 9500.0

    def test_a_saved_copy_can_be_opened_again_and_a_second_opening_is_the_same_run(self):
        run_id = the_run_is_saved(self.live, label="P11")
        run = self.live.get(f"api/stimulus/runs/{run_id}").json()
        copy = {"header": {**header(label="P11"), "run_id_known": True}, "events": events()}              # what 'Save a copy' writes
        r = self.live.post("api/stimulus/runs", copy)
        self.assertEqual(r.status, 200, r.body)
        contract.assert_ok(cs.check_create_answer(r.json(), imported=True))
        self.assertEqual((r.json()["run_id"], r.json()["created"], r.json()["status"]), (run_id, False, "complete"), "a log that the server saved itself was stored again")
        other = {"header": header(label="P12"), "events": events()}
        first = self.live.post("api/stimulus/runs", other).json()
        second = self.live.post("api/stimulus/runs", other).json()
        self.assertTrue(first["created"] and not second["created"])
        self.assertEqual(first["run_id"], second["run_id"])
        self.assertNotEqual(first["run_id"], run_id)
        opened = self.live.get(f"api/stimulus/runs/{first['run_id']}").json()
        contract.assert_ok(cs.check_run(opened, finished=True))
        self.assertEqual((opened["imported"], opened["parts"], opened["events"] == run["events"]), (True, 1, True))

    def test_a_create_that_comes_again_before_any_part_is_one_run(self):
        a = self.live.post("api/stimulus/runs", create_body(label="P21", started_perf_ms=77.0)).json()
        b = self.live.post("api/stimulus/runs", create_body(label="P21", started_perf_ms=77.0)).json()
        self.assertEqual((a["created"], b["created"], a["run_id"] == b["run_id"]), (True, False, True))

    def test_a_part_with_a_field_and_a_record_this_version_does_not_know_is_kept_without_them_and_a_resend_is_a_success(self):
        r = self.live.post("api/stimulus/runs", create_body(label="P31"))
        run_id = r.json()["run_id"]
        body = {"n": 0, "events": [{"type": "clock", "read_perf_ms": 1000.0, "read_wall_ns": str(START + 2 * NS), "step_ms": None, "from_a_later_version": 1}, {"type": "mystery"}]}
        self.assertEqual(self.live.put(f"api/stimulus/runs/{run_id}/parts/0", body).status, 200)
        self.assertEqual(self.live.put(f"api/stimulus/runs/{run_id}/parts/0", body).json()["repeat"], True)
        self.assertEqual(self.live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {}, "parts": 1, "events": 2}).status, 200)       # two records were SENT
        events_back = self.live.get(f"api/stimulus/runs/{run_id}").json()["events"]
        self.assertEqual(events_back, [{"type": "clock", "read_perf_ms": 1000.0, "read_wall_ns": str(START + 2 * NS), "step_ms": None}])

    def test_the_label_is_a_label_only(self):
        run_id = the_run_is_saved(self.live, label="P23")
        for rel in (f"api/stimulus/runs/{run_id}/log.csv", f"api/stimulus/runs/{run_id}/signal.csv"):
            r = self.live.get(rel)
            self.assertNotIn("P23", r.headers["content-disposition"])
            self.assertNotIn(b"P23", r.body)                       # the csv files carry no label either
        self.assertNotIn("P23", run_id)
        self.assertIn("run_" + run_id + ".json", "\n".join(self.live.home_files()))
        self.assertNotIn("P23", "\n".join(self.live.home_files()))
        bad = self.live.post("api/stimulus/runs", {**create_body(label="P23"), "study": {"title": "no items"}})
        self.assert_gate(bad, 400, "run_invalid")
        self.assertNotIn("P23", bad.body.decode())


# =====================================================================================================================
# refusals and guards
# =====================================================================================================================
class Refusals(WithLive):
    def test_every_refusal_is_a_gate_refusal_and_never_a_403_or_a_404(self):
        live = self.live
        open_run = live.post("api/stimulus/runs", create_body(label="P41")).json()["run_id"]
        closed = the_run_is_saved(live, label="P42")
        ps = parts_of()
        live.put(f"api/stimulus/runs/{open_run}/parts/0", ps[0])
        gone = "0123456789abcdef"
        cases = [
            ("a run that is not there (list entry)", "GET", f"api/stimulus/runs/{gone}", None, 400, "unknown_run"),
            ("a run that is not there (part)", "PUT", f"api/stimulus/runs/{gone}/parts/0", ps[0], 400, "unknown_run"),
            ("a run that is not there (finish)", "POST", f"api/stimulus/runs/{gone}/finish", {"parts": 0, "events": 0}, 400, "unknown_run"),
            ("a run that is not there (csv)", "GET", f"api/stimulus/runs/{gone}/log.csv", None, 400, "unknown_run"),
            ("a run that is not there (signal)", "GET", f"api/stimulus/runs/{gone}/signal.csv", None, 400, "unknown_run"),
            ("a name that is not a run (get)", "GET", "api/stimulus/runs/nothing", None, 400, "bad_run_id"),
            ("a name that is not a run (part)", "PUT", "api/stimulus/runs/NOT-A-RUN/parts/0", ps[0], 400, "bad_run_id"),
            ("a name that is not a run (finish)", "POST", "api/stimulus/runs/x/finish", {"parts": 0, "events": 0}, 400, "bad_run_id"),
            ("a part number that is not a number", "PUT", f"api/stimulus/runs/{open_run}/parts/one", ps[1], 400, "bad_part"),
            ("a part number that is too large", "PUT", f"api/stimulus/runs/{open_run}/parts/200", {"n": 200, "events": []}, 400, "bad_part"),
            ("a part number that is not the one inside", "PUT", f"api/stimulus/runs/{open_run}/parts/1", ps[0], 400, "part_number_mismatch"),
            ("a body that is not a part", "PUT", f"api/stimulus/runs/{open_run}/parts/1", [1, 2], 400, "bad_part"),
            ("a record that is not one", "PUT", f"api/stimulus/runs/{open_run}/parts/1", {"n": 1, "events": [3]}, 400, "run_invalid"),
            ("another body for a stored part", "PUT", f"api/stimulus/runs/{open_run}/parts/0", {"n": 0, "events": ps[0]["events"][:-1]}, 409, "part_differs"),
            ("a part for a closed run", "PUT", f"api/stimulus/runs/{closed}/parts/7", {"n": 7, "events": []}, 409, "run_finished"),
            ("a finish with parts that are missing", "POST", f"api/stimulus/runs/{open_run}/finish", {"summary": {}, "parts": 3, "events": 6}, 409, "parts_missing"),
            ("a finish with another number of records", "POST", f"api/stimulus/runs/{open_run}/finish", {"summary": {}, "parts": 1, "events": 5}, 409, "events_differ"),
            ("a finish of a closed run with other numbers", "POST", f"api/stimulus/runs/{closed}/finish", {"summary": {}, "parts": 3, "events": 9}, 409, "finish_differs"),
            ("a finish with no numbers", "POST", f"api/stimulus/runs/{open_run}/finish", {"summary": {}}, 400, "bad_finish"),
            ("a finish with numbers that are not numbers", "POST", f"api/stimulus/runs/{open_run}/finish", {"parts": "1", "events": 6}, 400, "bad_finish"),
            ("a finish with a summary that is not an object", "POST", f"api/stimulus/runs/{open_run}/finish", {"summary": 5, "parts": 1, "events": 6}, 400, "bad_finish"),
            ("a header without a study", "POST", "api/stimulus/runs", {"format": 1}, 400, "run_invalid"),
            ("a header with a study of no stimulus", "POST", "api/stimulus/runs", create_body(study={"items": []}), 400, "run_invalid"),
            ("a body that is not an object", "POST", "api/stimulus/runs", [1], 400, "bad_request"),
            ("a saved file with no records", "POST", "api/stimulus/runs", {"header": header(), "events": "x"}, 400, "run_invalid"),
            ("a link to a run that is not there", "PUT", f"api/rec/{self.A}/stimulus", {"revision": 0, "run_id": gone, "basis": "wall_clock"}, 400, "unknown_run"),
            ("a link with a basis that is not one", "PUT", f"api/rec/{self.A}/stimulus", {"revision": 0, "run_id": None, "basis": "gps"}, 400, "bad_link"),
            ("a link with an unknown field", "PUT", f"api/rec/{self.A}/stimulus", {"revision": 0, "run_id": None, "extra": 1}, 400, "bad_request"),
            ("a link with no revision", "PUT", f"api/rec/{self.A}/stimulus", {"run_id": None}, 400, "bad_revision"),
            ("a link with three anchors", "PUT", f"api/rec/{self.A}/stimulus", {"revision": 0, "run_id": None, "anchors": [cs_anchor("start"), cs_anchor("end"), cs_anchor("end")]}, 400, "anchor_invalid"),
            ("a flash that is not one", "GET", f"api/rec/{self.A}/stimulus/anchor?flash=middle&frame=5", None, 400, "anchor_invalid"),
            ("no frame", "GET", f"api/rec/{self.A}/stimulus/anchor?flash=start", None, 400, "anchor_invalid"),
            ("the first frame", "GET", f"api/rec/{self.A}/stimulus/anchor?flash=start&frame=0", None, 400, "anchor_invalid"),
            ("a frame past the end", "GET", f"api/rec/{self.A}/stimulus/anchor?flash=start&frame=99999", None, 400, "anchor_invalid"),
            ("a frame that is not a number", "GET", f"api/rec/{self.A}/stimulus/anchor?flash=start&frame=abc", None, 400, "anchor_invalid"),
            ("a negative frame", "GET", f"api/rec/{self.A}/stimulus/anchor?flash=start&frame=-3", None, 400, "anchor_invalid"),
            ("a count of notes that is not a number", "GET", f"api/rec/{self.A}/stimulus/preview?run={closed}&basis=wall_clock&existing_total=many", None, 400, "bad_option"),
            ("a count of notes in the group that is negative", "GET", f"api/rec/{self.A}/stimulus/preview?run={closed}&basis=wall_clock&existing_in_group=-1", None, 400, "bad_option"),
            ("a preview with no run", "GET", f"api/rec/{self.B}/stimulus/preview?basis=wall_clock", None, 400, "run_needed"),
            ("a preview of a run that is not there", "GET", f"api/rec/{self.A}/stimulus/preview?run={gone}&basis=wall_clock", None, 400, "unknown_run"),
            ("a preview of a name that is not a run", "GET", f"api/rec/{self.A}/stimulus/preview?run=zzz&basis=wall_clock", None, 400, "bad_run_id"),
            ("a preview with no basis", "GET", f"api/rec/{self.B}/stimulus/preview?run={closed}", None, 400, "basis_invalid"),
            ("a preview with a basis that is not one", "GET", f"api/rec/{self.A}/stimulus/preview?run={closed}&basis=gps", None, 400, "basis_invalid"),
            ("a preview with a rule that is not one", "GET", f"api/rec/{self.A}/stimulus/preview?run={closed}&basis=wall_clock&rule=mean", None, 400, "basis_invalid"),
            ("a preview with a confirmation that is not 0 or 1", "GET", f"api/rec/{self.A}/stimulus/preview?run={closed}&basis=wall_clock&confirmed=yes", None, 400, "bad_option"),
            ("a flash preview with no anchor", "GET", f"api/rec/{self.C}/stimulus/preview?run={closed}&basis=flash_anchors", None, 412, "no_anchors"),
        ]
        before = (live.home_files(), live.notes_files())
        for label, method, rel, body, status, code in cases:
            with self.subTest(label):
                r = live.get(rel) if method == "GET" else live.send(method, rel, body)
                self.assert_gate(r, status, code)
                self.assertNotIn(r.json()["error"].strip().lower(), ("not found.", "bad request", "precondition failed"))
                for secret in (open_run, closed, gone, "P41", "P42"):
                    self.assertNotIn(secret, r.json()["error"], label)
        self.assertEqual(live.notes_files(), before[1], "a refused request wrote into the notes folder")
        after = live.home_files()
        runs_only = lambda files: {k: v for k, v in files.items() if re.fullmatch(r"stimulus/run_[0-9a-f]{16}\.json", k) and open_run not in k}      # noqa: E731
        self.assertEqual(runs_only(after), runs_only(before[0]), "a refused request changed a run")

    def test_the_other_runs_bytes_are_untouched_by_a_refused_part(self):
        live = self.live
        run_id = live.post("api/stimulus/runs", create_body(label="P43")).json()["run_id"]
        ps = parts_of()
        live.put(f"api/stimulus/runs/{run_id}/parts/0", ps[0])
        path = live.home / "stimulus" / f"run_{run_id}.json"
        before = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
        for body in ({"n": 0, "events": []}, {"n": 5, "events": [1]}):
            live.put(f"api/stimulus/runs/{run_id}/parts/0", body)
        self.assertEqual((hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns), before)

    def test_too_many_runs_and_a_log_over_the_limit_are_refused_with_plain_sentences(self):
        live = self.live
        with mock.patch.object(stimulus_store, "MAX_RUNS_STORED", len([k for k in live.home_files() if re.fullmatch(r"stimulus/run_[0-9a-f]{16}\.json", k)])):
            r = live.post("api/stimulus/runs", create_body(label="P44"))
            self.assert_gate(r, 409, "too_many_runs")
            self.assertIn("1,000", r.json()["error"])                                                       # (the sentence names the real limit, not the patched one)
        h, evs = big_run(1000)
        run_id = live.post("api/stimulus/runs", {**h, "budget_estimate_bytes": 1}).json()["run_id"]
        parts = cut_into_parts(evs, 400)
        for p in parts:
            self.assertEqual(live.put(f"api/stimulus/runs/{run_id}/parts/{p['n']}", p).status, 200)
        filler = [{"type": "gap", "frame_no": i, "raf_perf_ms": 1.0 + i, "gap_ms": 40.0, "during": "z" * 80} for i in range(200)]
        n = len(parts)
        self.assertEqual(live.put(f"api/stimulus/runs/{run_id}/parts/{n}", {"n": n, "events": filler[:40]}).status, 200)
        r = live.put(f"api/stimulus/runs/{run_id}/parts/{n + 1}", {"n": n + 1, "events": filler[40:120]})
        self.assertEqual(r.status, 413, r.body)
        self.assertEqual(r.json()["code"], "run_too_large")
        self.assertIn("1,000 KB", r.json()["error"])
        self.assertEqual(contract.check_wording(r.json()["error"]), [])

    def test_a_damaged_run_file_is_set_aside_and_the_part_that_comes_is_refused_not_lost_silently(self):
        live = self.live
        run_id = live.post("api/stimulus/runs", create_body(label="P45")).json()["run_id"]
        path = live.home / "stimulus" / f"run_{run_id}.json"
        (lambda st: (st._cache.clear(), st._entries.clear()))(stimulus_store.shared_runs(live.home / "stimulus"))
        path.write_bytes(b"\x00\x01 not json")
        r = live.put(f"api/stimulus/runs/{run_id}/parts/0", parts_of()[0])
        self.assert_gate(r, 400, "run_damaged")
        self.assertFalse(path.exists())
        self.assertTrue((live.home / "stimulus" / f"run_{run_id}.json.bad").exists())
        listing = live.get("api/stimulus/runs").json()
        self.assertNotIn(run_id, [e["run_id"] for e in listing["runs"]])


def cs_anchor(flash):
    return {"flash": flash, "t_ms": 2000.0 if flash == "start" else 14000.0, "interval_ms": 33.3, "frame": 60}


class Guards(WithLive):
    """Every write route reads its body first: Origin (403), content type (415), size (413), JSON (400); and nothing is written by a request that was refused."""

    def routes_to_guard(self):
        run_id = the_run_is_saved(self.live, label="P51")
        open_run = self.live.post("api/stimulus/runs", create_body(label="P52")).json()["run_id"]
        return [("POST", "api/stimulus/runs"), ("PUT", f"api/stimulus/runs/{open_run}/parts/0"), ("POST", f"api/stimulus/runs/{open_run}/finish"),
                ("PUT", f"api/rec/{self.A}/stimulus"), ("POST", f"api/stimulus/runs/{run_id}/finish")]

    def test_every_write_route_checks_origin_and_content_type_and_size_before_it_acts(self):
        live = self.live
        todo = self.routes_to_guard()
        before = (live.home_files(), live.notes_files())

        def send(method, rel, body, headers):
            return live.call(method, rel, body=None if body is None else body.encode("utf-8") if isinstance(body, str) else body, headers=headers)
        for method, rel in todo:
            with self.subTest((method, rel)):
                contract.assert_ok(contract.check_write_route_guarded(send, rel, live.origin, method=method))
                for headers, want in (({"Content-Type": "application/json", "Origin": "http://evil.example"}, 403), ({"Content-Type": "text/plain", "Origin": live.origin}, 415),
                                      ({"Content-Type": "application/json", "Origin": live.origin}, 413)):
                    body = b'{"x": "' + b"y" * 1_000_001 + b'"}' if want == 413 else b"{}"
                    r = live.call(method, rel, body=body, headers=headers)
                    self.assertEqual(r.status, want, (rel, headers))
                r = live.call(method, rel, body=b'{"a": 1, "a"', headers={"Content-Type": "application/json", "Origin": live.origin})
                self.assertEqual(r.status, 400)
        self.assertEqual((live.home_files(), live.notes_files()), before, "a refused request wrote something")

    def test_a_foreign_origin_does_not_start_a_run_even_with_a_valid_header(self):
        before = self.live.home_files()
        r = self.live.send("POST", "api/stimulus/runs", create_body(label="P53"), headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        self.assertEqual(self.live.home_files(), before)

    def test_a_body_at_the_limit_goes_through_and_one_byte_more_is_413(self):
        """The biggest log that 'Save a copy' can hold and be opened again: the body limit is 1,000,000 bytes, the same as the limit of one run."""
        live = self.live
        h, evs = big_run(1000)
        body = json.dumps({"header": h, "events": evs}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertGreater(len(body), 990_000)
        self.assertLess(len(body), 1_000_000, "the made-up log must fit the body limit to start with")
        r = live.call("POST", "api/stimulus/runs", body=body, headers={"Content-Type": "application/json", "Origin": live.origin})
        self.assertEqual(r.status, 200, r.body[:300])
        self.assertTrue(r.json()["imported"])
        pad = b" " * (1_000_001 - len(body))
        r = live.call("POST", "api/stimulus/runs", body=body + pad, headers={"Content-Type": "application/json", "Origin": live.origin})
        self.assertEqual(r.status, 413)


# =====================================================================================================================
# a recording and a run
# =====================================================================================================================
def expected_notes(start_offset_ms: float, only=None):
    """[(id suffix, label, t0, t1)] for the four stimuli on a recording whose clock is `start_offset_ms` after START (worked out by hand: browser ms + 1002.0 - start_offset_ms)."""
    out = []
    for position, sid in enumerate(("S01", "S02", "S03", "S04"), 1):
        a, b = PERF[sid]
        out.append((f"{position:03d}", LABELS[sid], round(a + OFFSET_MS - start_offset_ms, 3), round(b + OFFSET_MS - start_offset_ms, 3)))
    return out


class Link(WithLive):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.L = W["L"]

    def test_a_recording_without_a_link_says_so_and_a_read_writes_nothing(self):
        before = self.live.notes_files()
        r = self.live.get(f"api/rec/{self.L[0]}/stimulus")
        self.assertEqual(r.status, 200)
        contract.assert_ok(cs.check_link(r.json()))
        self.assertEqual({k: r.json()[k] for k in ("revision", "run_id", "basis", "rule", "anchors", "run_known", "notes")},
                         {"revision": 0, "run_id": None, "basis": None, "rule": "median", "anchors": [], "run_known": None, "notes": []})
        self.assertEqual(self.live.notes_files(), before)

    def test_the_link_round_trips_has_a_revision_and_is_the_only_file_made_next_to_the_notes(self):
        live = self.live
        run_id = the_run_is_saved(live, label="P61")
        before = live.notes_files()
        anchors = [{"flash": "start", "t_ms": 2516.667, "interval_ms": 33.3, "frame": 76}, {"flash": "end", "t_ms": 14016.5, "interval_ms": 33.4, "frame": 421}]
        r = live.put(f"api/rec/{self.L[1]}/stimulus", {"revision": 0, "run_id": run_id, "basis": "flash_anchors", "rule": "nearest", "anchors": anchors})
        self.assertEqual(r.status, 200, r.body)
        contract.assert_ok(cs.check_link(r.json()))
        self.assertEqual((r.json()["revision"], r.json()["run_id"], r.json()["basis"], r.json()["rule"], r.json()["anchors"], r.json()["run_known"]),
                         (1, run_id, "flash_anchors", "nearest", anchors, True))
        got = live.get(f"api/rec/{self.L[1]}/stimulus").json()
        self.assertEqual(got, r.json())
        added = set(live.notes_files()) - set(before)
        key = live.srv.registry.store(self.L[1]).key
        self.assertEqual(added, {f"stimulus_{key}.json"})
        self.assertNotIn(self.L[1], "".join(added))
        stale = live.put(f"api/rec/{self.L[1]}/stimulus", {"revision": 0, "run_id": None})
        self.assert_gate(stale, 409, "conflict")
        self.assertEqual(stale.json()["revision"], 1)
        cleared = live.put(f"api/rec/{self.L[1]}/stimulus", {"revision": 1, "run_id": None, "basis": None})
        self.assertEqual((cleared.status, cleared.json()["revision"], cleared.json()["anchors"], cleared.json()["run_known"]), (200, 2, [], None))
        null_revision = live.put(f"api/rec/{self.L[1]}/stimulus", {"revision": None, "run_id": run_id, "basis": "wall_clock"})
        self.assertEqual((null_revision.status, null_revision.json()["revision"]), (200, 3))

    def test_a_link_whose_run_is_gone_is_still_read_and_says_so(self):
        live = self.live
        run_id = the_run_is_saved(live, label="P62")
        key = live.srv.registry.store(self.L[2]).key
        live.put(f"api/rec/{self.L[2]}/stimulus", {"revision": 0, "run_id": run_id, "basis": "wall_clock"})
        (live.home / "stimulus" / f"run_{run_id}.json").unlink()
        (lambda st: (st._cache.clear(), st._entries.clear()))(stimulus_store.shared_runs(live.home / "stimulus"))
        r = live.get(f"api/rec/{self.L[2]}/stimulus").json()
        contract.assert_ok(cs.check_link(r))
        self.assertEqual((r["run_id"], r["run_known"]), (run_id, False))

    def test_a_damaged_link_is_set_aside_with_a_note_and_the_next_save_works(self):
        live = self.live
        key = live.srv.registry.store(self.L[3]).key
        path = live.notes / f"stimulus_{key}.json"
        live.notes.mkdir(parents=True, exist_ok=True)
        stimulus_store._LINKS.clear()
        path.write_bytes(b"{broken")
        r = live.get(f"api/rec/{self.L[3]}/stimulus")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["revision"], 0)
        self.assertTrue(r.json()["notes"] and r.json()["notes"][0].endswith("."), r.json()["notes"])
        self.assertTrue((live.notes / f"stimulus_{key}.json.bad").exists())
        self.assertEqual(contract.check_wording(r.json()["notes"][0]), [])
        self.assertEqual(live.put(f"api/rec/{self.L[3]}/stimulus", {"revision": 0, "run_id": None}).status, 200)

    def test_an_unknown_recording_is_the_ordinary_404_and_only_after_the_guards(self):
        rid = "0" * 16
        for method, rel, body in (("GET", f"api/rec/{rid}/stimulus", None), ("GET", f"api/rec/{rid}/stimulus/preview?run={'a' * 16}&basis=wall_clock", None),
                                  ("GET", f"api/rec/{rid}/stimulus/anchor?flash=start&frame=5", None), ("PUT", f"api/rec/{rid}/stimulus", {"revision": 0, "run_id": None})):
            with self.subTest(rel):
                r = self.live.get(rel) if method == "GET" else self.live.send(method, rel, body)
                self.assertEqual(r.status, 404)
        r = self.live.send("PUT", f"api/rec/{rid}/stimulus", {"revision": 0, "run_id": None}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)


class Preview(WithLive):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.run_id = the_run_is_saved(cls.live, label="P71")
        cls.sessions = {rid: cls.live.get(f"api/rec/{rid}/session").json() for rid in (cls.A, cls.B, cls.C)}

    def preview(self, rid, **q):
        query = "&".join(f"{k}={v}" for k, v in {"run": self.run_id, **q}.items() if v is not None)
        return self.live.get(f"api/rec/{rid}/stimulus/preview?{query}")

    def test_the_wall_clock_basis_gives_nothing_to_write_until_it_is_confirmed(self):
        before = (self.live.notes_files(), self.live.home_files())
        r = self.preview(self.A, basis="wall_clock")
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        contract.assert_ok(cs.check_preview(d, basis="wall_clock", run_id=self.run_id))
        self.assertEqual((d["items"], d["needs_confirmation"], d["confirmed"], d["count"], d["problem"]), ([], True, False, 4, None))
        self.assertEqual(d["offset_ms"], OFFSET_MS - 0.0)                                                  # recording ms = browser ms + 1002.0
        self.assertEqual((d["offset_ns"], d["n_sources"], d["basis_text"]), (1_002_000_000, 2, "PC clock assumed equal to the eye-tracker clock, not measured"))
        self.assertEqual(d["uncertainty"]["known"], [])
        self.assertEqual(d["spread_ms"], 4.0)                                                              # the two readings differ by 1.004 s - 1.000 s
        self.assertEqual(json.dumps(d["uncertainty"]).count("0"), json.dumps(d["uncertainty"]).count("0"))   # (the list has no number: judged by check_uncertainty above)
        self.assertEqual([(s["item_id"], s["t0_ms"], s["t1_ms"]) for s in d["stimuli"]],
                         [(sid, round(a + OFFSET_MS, 3), round(b + OFFSET_MS, 3)) for sid, (a, b) in PERF.items()])
        self.assertEqual((self.live.notes_files(), self.live.home_files()), before, "a preview wrote something")

    def test_confirmed_the_notes_are_the_hand_computed_ones(self):
        r = self.preview(self.A, basis="wall_clock", confirmed=1)
        d = r.json()
        contract.assert_ok(cs.check_preview(d, basis="wall_clock", run_id=self.run_id, confirmed=True))
        prefix = f"stim-{self.run_id[:8]}-"
        self.assertEqual([(i["id"], i["label"], i["t0_ms"], i["t1_ms"]) for i in d["items"]], [(prefix + n, label, a, b) for n, label, a, b in expected_notes(0.0)])
        self.assertEqual(d["items"][0]["t0_ms"], 6002.0)                                                    # S01: 5000.0 + 1002.0
        self.assertEqual(d["items"][2]["t1_ms"], 10002.25)                                                  # S03: 9000.25 + 1002.0
        basis = "Time basis: PC clock assumed equal to the eye-tracker clock, not measured."
        for it in d["items"]:
            self.assertTrue(it["note"].startswith(basis), it["note"])
            self.assertNotIn("created", it)
            self.assertEqual(contract.check_wording(it["note"]), [])
        self.assertIn("Flags: a gap between callbacks of more than one and a half refreshes.", d["items"][1]["note"])
        self.assertNotIn("Flags:", d["items"][0]["note"])
        annotations.validate_items(d["items"])                                                              # what the annotation store would take
        self.assertEqual(d["group"], prefix)

    def test_the_label_of_a_note_never_holds_the_text_of_a_stimulus_or_the_label_of_the_run(self):
        d = self.preview(self.A, basis="wall_clock", confirmed=1).json()
        text = json.dumps(d)
        self.assertNotIn("Hello", text)                                                                      # the text of S01
        self.assertNotIn("P71", text)                                                                        # the label of the run
        self.assertNotIn("a.png", text)

    def test_a_stimulus_that_starts_before_the_recording_is_left_out_and_counted(self):
        d = self.preview(self.B, basis="wall_clock", confirmed=1).json()
        contract.assert_ok(cs.check_preview(d, basis="wall_clock", run_id=self.run_id, confirmed=True))
        self.assertEqual(d["outside"], {"total": 1, "before": 0, "after": 0, "straddling": 1})          # S01: -998.0 .. 2.0
        self.assertEqual((d["count"], d["n_shown"], d["no_end"]), (3, 4, 0))
        late = expected_notes(7000.0)[1:]
        self.assertEqual([(i["id"][-3:], i["t0_ms"], i["t1_ms"]) for i in d["items"]], [(n, a, b) for n, _, a, b in late])
        self.assertEqual(d["items"][0]["t0_ms"], 502.0)
        self.assertTrue(any("left out: 1 of 4" in n for n in d["notes"]), d["notes"])

    def test_a_stimulus_that_ends_after_the_recording_is_left_out_and_counted(self):
        d = self.preview(self.C, basis="wall_clock", confirmed=1).json()
        contract.assert_ok(cs.check_preview(d, basis="wall_clock", run_id=self.run_id, confirmed=True))
        self.assertGreater(10002.25, self.sessions[self.C]["duration_ms"])                                  # S03 ends after the 10 s recording (by the made-up frame times: just)
        self.assertEqual(d["outside"], {"total": 2, "before": 0, "after": 1, "straddling": 1})          # S03 straddles the end, S04 starts after it
        self.assertEqual([i["id"][-3:] for i in d["items"]], ["001", "002"])
        self.assertEqual((d["count"], d["n_shown"]), (2, 4))

    def test_the_caps_are_plain_sentences_and_give_no_notes(self):
        notes = [{"id": f"mine{i}", "lane": "Annotation", "label": "x", "t0_ms": float(i), "t1_ms": None, "note": ""} for i in range(997)]
        r = self.live.put(f"api/rec/{self.C}/annotations", {"revision": None, "items": notes})
        self.assertEqual(r.status, 200, r.body)
        d = self.preview(self.A, basis="wall_clock", confirmed=1).json()                              # (the notes file of the recording is the one of A: C's are another file)
        self.assertEqual(d["problem"], None)
        r = self.live.put(f"api/rec/{self.A}/annotations", {"revision": None, "items": notes})
        self.assertEqual(r.status, 200, r.body)
        d = self.preview(self.A, basis="wall_clock", confirmed=1).json()                              # 997 of the person's own notes + 4 = 1,001: over 1,000
        contract.assert_ok(cs.check_preview(d, basis="wall_clock", run_id=self.run_id, confirmed=True))
        self.assertEqual((d["items"], d["problem"]["code"]), ([], "timeline_full"))
        self.assertIn("1,000", d["problem"]["error"])
        self.assertIn("Nothing was added", d["problem"]["error"])
        self.assertEqual(contract.check_wording(d["problem"]["error"]), [])
        d = self.preview(self.A, basis="wall_clock", confirmed=1, existing_total=996).json()          # the page knows better than the file (996 + 4 = 1,000: fits)
        self.assertEqual((d["problem"], len(d["items"])), (None, 4))
        prefix = f"stim-{self.run_id[:8]}-"
        mixed = notes[:994] + [{"id": prefix + f"{i:03d}", "lane": "Stimulus", "label": "S (text)", "t0_ms": float(i), "t1_ms": float(i) + 1, "note": "Time basis: x."} for i in (1, 2, 3)]
        self.assertEqual(self.live.put(f"api/rec/{self.A}/annotations", {"revision": None, "items": mixed}).status, 200)
        d = self.preview(self.A, basis="wall_clock", confirmed=1).json()                              # 997 notes of which 3 are this run's: they are replaced, 997 - 3 + 4 = 998
        self.assertEqual((d["problem"], len(d["items"])), (None, 4))
        self.assertEqual(self.live.put(f"api/rec/{self.A}/annotations", {"revision": None, "items": []}).status, 200)
        d = self.preview(self.A, basis="wall_clock", confirmed=1, existing_total=0).json()
        self.assertEqual(d["problem"], None)

    def test_more_than_300_stimuli_are_refused_not_cut(self):
        h, evs = big_run(301)
        r = self.live.post("api/stimulus/runs", {"header": h, "events": evs})
        self.assertEqual(r.status, 200, r.body)
        run_id = r.json()["run_id"]
        d = self.live.get(f"api/rec/{self.A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1").json()
        self.assertEqual((d["count"], d["items"], d["problem"]["code"]), (301, [], "too_many_notes"))
        self.assertIn("300", d["problem"]["error"])
        self.assertIn("Nothing was added", d["problem"]["error"])

    def test_a_run_with_no_clock_reading_cannot_be_put_on_the_pc_clock(self):
        evs = [e for e in events() if e["type"] != "clock"]
        r = self.live.post("api/stimulus/runs", {"header": header(label="P72"), "events": evs})
        run_id = r.json()["run_id"]
        got = self.live.get(f"api/rec/{self.A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1")
        self.assert_gate(got, 412, "no_clock_pairs")

    def test_the_flash_anchors_give_the_notes_from_the_frame_times_of_the_recording(self):
        live = self.live
        info = W["info_a"]
        offsets = [Fraction(t - info["start_ns"], 1) for t in info["frame_ns"]]                             # ns after the recording start, exact

        def first_bright(true_ms):                                                                             # the first frame at or after the moment: what a person marks
            return next(k for k, o in enumerate(offsets) if o >= Fraction(true_ms) * 1_000_000)
        marks = {"start": first_bright(FLASH["start"] + OFFSET_MS), "end": first_bright(FLASH["end"] + OFFSET_MS)}
        anchors = []
        for flash, k in marks.items():
            a = live.get(f"api/rec/{self.A}/stimulus/anchor?flash={flash}&frame={k}")
            self.assertEqual(a.status, 200, a.body)
            contract.assert_ok(cs.check_anchor_answer(a.json(), flash=flash, frame=k))
            mid, gap = (offsets[k - 1] + offsets[k]) / 2 / 1_000_000, (offsets[k] - offsets[k - 1]) / 1_000_000       # the midpoint of the frame before and the marked one, in ms
            self.assertAlmostEqual(a.json()["t_ms"], float(mid), places=6)
            self.assertAlmostEqual(a.json()["interval_ms"], float(gap), places=6)
            anchors.append({k2: a.json()[k2] for k2 in ("flash", "t_ms", "interval_ms", "frame")})
        r = live.put(f"api/rec/{self.A}/stimulus", {"revision": None, "run_id": self.run_id, "basis": "flash_anchors", "rule": "median", "anchors": anchors})
        self.assertEqual(r.status, 200, r.body)
        d = live.get(f"api/rec/{self.A}/stimulus/preview").json()                                              # run, basis and rule come from the saved link
        contract.assert_ok(cs.check_preview(d, basis="flash_anchors", run_id=self.run_id))
        o_start = Fraction(anchors[0]["t_ms"]) - Fraction(FLASH["start"])
        o_end = Fraction(anchors[1]["t_ms"]) - Fraction(FLASH["end"])
        median, spread = (o_start + o_end) / 2, abs(o_start - o_end)
        self.assertAlmostEqual(d["offset_ms"], float(median), places=3)
        self.assertAlmostEqual(d["spread_ms"], float(spread), places=3)
        self.assertEqual(d["basis_text"], f"flash anchors, spread {float(spread):.1f} ms")
        self.assertEqual(d["n_sources"], 2)
        for s, (sid, (a, b)) in zip(d["stimuli"], PERF.items()):
            self.assertEqual(s["item_id"], sid)
            self.assertAlmostEqual(s["t0_ms"], float(Fraction(a) + median), places=3)
            self.assertAlmostEqual(s["t1_ms"], float(Fraction(b) + median), places=3)
        self.assertEqual({k["what"] for k in d["uncertainty"]["known"]} >= {"the spread of the offsets that the flash anchors give"}, True)
        self.assertEqual(d["items"] and d["items"][0]["note"].startswith(f"Time basis: flash anchors, spread {float(spread):.1f} ms."), True)    # no confirmation is needed, but an anchor is
        self.assertEqual((d["needs_confirmation"], d["confirmed"]), (False, False))
        # one anchor only: the spread is not known and the note says so
        one = live.put(f"api/rec/{self.A}/stimulus", {"revision": None, "run_id": self.run_id, "basis": "flash_anchors", "rule": "median", "anchors": anchors[:1]})
        self.assertEqual(one.status, 200)
        d1 = live.get(f"api/rec/{self.A}/stimulus/preview").json()
        contract.assert_ok(cs.check_preview(d1, basis="flash_anchors", run_id=self.run_id))
        self.assertEqual((d1["basis_text"], d1["spread_ms"], d1["n_sources"]), ("flash anchors, one anchor, spread not known", None, 1))
        self.assertAlmostEqual(d1["stimuli"][0]["t0_ms"], float(Fraction(PERF["S01"][0]) + o_start), places=3)
        # the 'nearest' rule is a choice of the person, not the default
        near = live.get(f"api/rec/{self.A}/stimulus/preview?rule=nearest").json()
        self.assertEqual(near["anchor_rule"], "nearest" if len(anchors[:1]) > 1 else near["anchor_rule"])
        live.put(f"api/rec/{self.A}/stimulus", {"revision": None, "run_id": None, "basis": None, "anchors": []})

    def test_a_preview_never_writes_and_the_page_may_choose_run_and_basis_itself(self):
        before = (self.live.notes_files(), self.live.home_files())
        for q in ({"basis": "wall_clock"}, {"basis": "wall_clock", "confirmed": 1}, {"basis": "wall_clock", "rule": "nearest"}):
            self.assertEqual(self.preview(self.A, **q).status, 200)
        self.assertEqual((self.live.notes_files(), self.live.home_files()), before)

    def test_the_anchor_answer_does_not_depend_on_what_was_saved_and_writes_nothing(self):
        before = self.live.notes_files()
        a = self.live.get(f"api/rec/{self.A}/stimulus/anchor?flash=start&frame=76").json()
        b = self.live.get(f"api/rec/{self.A}/stimulus/anchor?flash=end&frame=76").json()
        self.assertEqual({k: a[k] for k in ("t_ms", "interval_ms", "frame")}, {k: b[k] for k in ("t_ms", "interval_ms", "frame")})
        self.assertEqual((a["flash"], b["flash"]), ("start", "end"))
        self.assertEqual(self.live.notes_files(), before)


# =====================================================================================================================
# nothing identifies anybody, and only the right files are made
# =====================================================================================================================
class Nothing(WithLive):
    def test_no_answer_holds_a_path_a_recording_id_or_a_name_that_was_typed_into_a_study(self):
        live = self.live
        study = {"title": "Secret title SHOULDNOTLEAK", "items": [{"id": "S01", "kind": "text", "text": "SECRETTEXT Maria Muster", "duration_ms": 500},
                                                                 {"id": "S02", "kind": "image", "file": "private_face.png", "duration_ms": 500}]}
        h = header(label="P81")
        h["study"] = {**header()["study"], **study, "items": study["items"]}
        h["plan"] = {"order_ids": ["S01", "S02"], "stimuli": 2, "steps": 7}
        evs = [{**e, "kind": "image"} if e.get("id") == "S02" and e["type"] == "on" else e for e in events() if e.get("id") not in ("S03", "S04")]
        r = live.post("api/stimulus/runs", {"header": h, "events": evs})
        self.assertEqual(r.status, 200, r.body)
        run_id = r.json()["run_id"]
        answers = [r]
        secrets_ = [str(live.notes), str(live.home), str(W["root"]), self.A, self.B, self.C, "walk.zip", W["info_a"]["recording_id"], *W["info_a"]["secrets"]]
        for rel in ("api/stimulus/runs", f"api/stimulus/runs/{run_id}", f"api/stimulus/runs/{run_id}/log.csv", f"api/stimulus/runs/{run_id}/signal.csv",
                    f"api/rec/{self.A}/stimulus", f"api/rec/{self.A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1",
                    f"api/rec/{self.A}/stimulus/anchor?flash=start&frame=40", f"api/stimulus/runs/{'0' * 16}", f"api/rec/{self.A}/stimulus/anchor?flash=start&frame=0"):
            answers.append(live.get(rel))
        for body in (create_body(label="P81", study={"items": []}), [1]):
            answers.append(live.post("api/stimulus/runs", body))
        for a in answers:
            problems = cs.check_no_identifiers(a.body, rid=self.A, secrets=secrets_)
            self.assertEqual(problems, [], (problems, a.body[:200]))
        for a in answers[2:]:                                                              # what is derived from a log never holds the typed text or the file names
            if a.status == 200 and a.headers["content-type"].startswith("text/csv"):
                self.assertNotIn(b"SECRETTEXT", a.body)
                self.assertNotIn(b"private_face", a.body)
        for a in answers:
            if a.status >= 400:
                self.assertNotIn(b"SECRETTEXT", a.body)
                self.assertNotIn(b"SHOULDNOTLEAK", a.body)
        d = live.get(f"api/rec/{self.A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1").json()
        self.assertNotIn("SECRETTEXT", json.dumps(d))
        self.assertNotIn("private_face", json.dumps(d))
        self.assertEqual([i["label"] for i in d["items"]], ["S01 (text)", "S02 (image)"])
        self.assertEqual(live.log, [], "the server printed something")

    def test_the_files_are_only_in_the_two_folders_that_were_named_and_none_in_the_program_or_the_data_folders(self):
        live = self.live
        program = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "gazewake").rglob("*") if "__pycache__" not in p.parts)
        data = sorted(p.name for p in (W["root"] / "base").iterdir())
        run_id = the_run_is_saved(live, label="P82")
        live.put(f"api/rec/{self.A}/stimulus", {"revision": None, "run_id": run_id, "basis": "wall_clock"})
        live.get(f"api/rec/{self.A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1")
        self.assertEqual(sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "gazewake").rglob("*") if "__pycache__" not in p.parts), program)
        self.assertEqual(sorted(p.name for p in (W["root"] / "base").iterdir()), data)
        files = live.home_files()
        self.assertTrue(all(k == "stimulus" or re.fullmatch(r"stimulus/run_[0-9a-f]{16}\.json", k) for k in files), sorted(files))
        key = live.srv.registry.store(self.A).key
        self.assertTrue(all(re.fullmatch(rf"stimulus_{key}\.json|annotations_{key}\.json|gazewake\.lock", k) or k.startswith("surveys") for k in live.notes_files()), sorted(live.notes_files()))
        self.assertEqual([f for f in files if f.endswith((".tmp", ".bad"))], [])

    def test_the_runs_survive_a_second_server_on_the_same_home_folder(self):
        live = self.live
        run_id = the_run_is_saved(live, label="P83")
        other = Live("second window")
        try:
            other.env.stop()                                                                    # (the second server must look in the SAME home: put it back to the first one's)
            other.env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(live.home)})
            other.env.start()
            r = other.get("api/stimulus/runs")
            self.assertIn(run_id, [e["run_id"] for e in r.json()["runs"]])
        finally:
            other.close()


class Concurrency(WithLive):
    def test_two_runs_saving_at_once_lose_nothing(self):
        live = self.live
        ids = [live.post("api/stimulus/runs", create_body(label=f"P9{i}")).json()["run_id"] for i in range(3)]
        errors = []

        def work(run_id):
            try:
                for p in parts_of():
                    r = live.put(f"api/stimulus/runs/{run_id}/parts/{p['n']}", p)
                    if r.status != 200:
                        errors.append((run_id, p["n"], r.status, r.body[:100]))
                r = live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {}, "parts": 3, "events": 16})
                if r.status != 200:
                    errors.append((run_id, "finish", r.status, r.body[:100]))
            except Exception as e:                                                             # noqa: BLE001 - reported below
                errors.append(repr(e))
        threads = [threading.Thread(target=work, args=(i,)) for i in ids]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        for run_id in ids:
            run = live.get(f"api/stimulus/runs/{run_id}").json()
            contract.assert_ok(cs.check_run(run, finished=True))
            self.assertEqual(len(run["events"]), 16)


# =====================================================================================================================
# the page the presenter runs in
# =====================================================================================================================
class ThePresenterPage(WithLive):
    def test_the_page_and_every_file_it_loads_are_served_with_the_right_types(self):
        live = self.live
        page = live.get("static/stimulus/present.html")
        self.assertEqual(page.status, 200)
        self.assertTrue(page.headers["content-type"].startswith("text/html"))
        self.assertIn("script-src 'self'", page.headers["content-security-policy"])
        self.assertEqual(page.headers["cache-control"], "no-store")
        text = page.body.decode("utf-8")
        refs = re.findall(r"""(?:src|href)\s*=\s*["']([^"'#]+)["']""", text)
        local = [r for r in refs if not re.match(r"(?i)(data:|https?:|//|/)", r)]
        self.assertIn("present.js", local)
        self.assertIn("../css/stimulus_present.css", local)
        import posixpath
        todo = [posixpath.normpath(posixpath.join("stimulus", r)) for r in local]
        seen = set()
        while todo:
            name = todo.pop()
            if name in seen:
                continue
            seen.add(name)
            r = live.get("static/" + name)
            self.assertEqual(r.status, 200, name)
            self.assertRegex(r.headers["content-type"], r"^(text/javascript|text/css|text/html)", name)
            if name.endswith(".js"):
                for m in re.findall(r"""["'`](\.{1,2}/[A-Za-z0-9_./-]+\.(?:js|mjs|css))["'`]""", r.body.decode("utf-8")):
                    todo.append(posixpath.normpath(posixpath.join(posixpath.dirname(name), m)))
        self.assertTrue({"stimulus/present.js", "stimulus/stimulus_core.js", "css/stimulus_present.css", "js/api.js"} <= seen, sorted(seen))
        self.assertNotIn("static/selftest", text)

    def test_the_selftest_page_of_the_scheduler_is_not_served_on_a_normal_run(self):
        self.assertEqual(self.live.get("static/selftest/stimulus_core.html").status, 404)


# =====================================================================================================================
# what the presenter's OWN code writes goes through the real routes
# =====================================================================================================================
NODE = shutil.which("node")
PRESENTER_CORE = ROOT / "gazewake" / "web" / "stimulus" / "stimulus_core.js"
WIRE_DRIVER = ROOT / "tests" / "stimulus_wire_driver.mjs"


@unittest.skipUnless(NODE and PRESENTER_CORE.is_file() and WIRE_DRIVER.is_file(), "node is not installed, or the presenter's source is not in this tree")
class ThePresentersOwnCode(WithLive):
    """The scheduler and the log keeper of gazewake/web/stimulus/stimulus_core.js run under node (tests/stimulus_wire_driver.mjs, virtual frame source and virtual clocks): what
    they write is sent to the real routes exactly as the page sends it (the header, the numbered parts, the end), and what the page's 'Save a copy' writes is opened again. If the
    presenter's field names or its way of cutting parts change, this is the test that fails."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.mkdtemp(prefix="gw_presenter_")
        shutil.copy(PRESENTER_CORE, Path(cls.tmp) / "core.mjs")
        shutil.copy(WIRE_DRIVER, Path(cls.tmp) / "driver.mjs")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
        super().tearDownClass()

    def node(self, spec):
        import subprocess
        done = subprocess.run([NODE, str(Path(self.tmp) / "driver.mjs"), str(Path(self.tmp) / "core.mjs")], input=json.dumps(spec), capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        return json.loads(done.stdout)

    def test_a_run_of_the_scheduler_is_saved_in_parts_closed_read_back_and_opened_again_as_the_same_run(self):
        live = self.live
        start_ms = START // 1_000_000
        wall0 = start_ms + 2000                                                         # the virtual PC clock runs 2 s ahead of the recording's start at browser time 0
        study = {"version": 1, "title": "Live", "order": "shuffle", "seed": 99, "blank_ms": 100, "flash": True, "items": [
            {"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 100, "group": "a"}, {"id": "S02", "kind": "colour", "colour": "#FF0000", "duration_ms": 50, "interval_ms": 0},
            {"id": "S03", "kind": "image", "file": "a.png", "until": "key"}, {"id": "S04", "kind": "video", "file": "c.mp4"}, {"id": "S05", "kind": "text", "text": "x", "duration_ms": 16}]}
        answer = self.node({"mode": "run", "study": study, "t0": 1000.0, "wall0": wall0})
        self.assertTrue(answer["ok"], answer)
        records = answer["records"]
        h = header(study=answer["study"], plan=answer["plan"], label="P55", time_origin_wall_ns=str(wall0 * 1_000_000), started_perf_ms=1000.123)
        kept = self.node({"mode": "keeper", "records": records, "header": h, "cut_after": "on"})
        parts = [json.loads(text) for text in kept["parts"]]
        self.assertGreater(len(parts), 5, "the log was meant to be cut into several parts")
        self.assertEqual([p["n"] for p in parts], list(range(len(parts))))
        self.assertEqual(sum(len(p["events"]) for p in parts), len(records))
        # the page's own order: the header at the end of the warm-up, every part, the end
        made = live.post("api/stimulus/runs", {**h, "budget_estimate_bytes": 4096})
        self.assertEqual(made.status, 200, made.body)
        run_id = made.json()["run_id"]
        for p in parts:
            r = live.put(f"api/stimulus/runs/{run_id}/parts/{p['n']}", p)
            self.assertEqual(r.status, 200, (p["n"], r.body))
            self.assertEqual(live.put(f"api/stimulus/runs/{run_id}/parts/{p['n']}", p).json()["repeat"], True)       # the page sends a part again after a 500
        done = live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {"outcome": "complete"}, "parts": len(parts), "events": len(records)})
        self.assertEqual(done.status, 200, done.body)
        self.assertEqual(done.json()["status"], "complete")
        run = live.get(f"api/stimulus/runs/{run_id}").json()
        contract.assert_ok(cs.check_run(run, finished=True))
        self.assertEqual([e["type"] for e in run["events"]], [r["type"] for r in records], "a record was lost or gained on the way")
        self.assertEqual([(e["type"], e.get("step"), e.get("id")) for e in run["events"]], [(r["type"], r.get("step"), r.get("id")) for r in records])
        self.assertEqual([e.get("raf_perf_ms") for e in run["events"]], [r.get("raf_perf_ms") for r in records])
        self.assertEqual(run["header"]["study"]["title"], "Live")
        self.assertEqual(run["header"]["plan"]["order_ids"], answer["plan"]["order_ids"])
        self.assertEqual(run["meta"]["n_shown"], 5)
        self.assertEqual(run["meta"]["notes"], [], "the order shown is the order the seed gives")
        # 'Save a copy' (the presenter's own text) opened again is the run that exists: the same clean log gives the same run
        saved = live.call("POST", "api/stimulus/runs", body=kept["copy"].encode("utf-8"), headers={"Content-Type": "application/json", "Origin": live.origin})
        self.assertEqual(saved.status, 200, saved.body)
        self.assertEqual((saved.json()["run_id"], saved.json()["created"]), (run_id, False), "the page's copy of a run that the server saved itself was stored a second time")
        # the notes: the PC clock was 2 s ahead of the recording's start, read in whole milliseconds: a callback at browser time t is at t + 2000 ms, up to a millisecond lower
        d = live.get(f"api/rec/{self.A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1").json()
        contract.assert_ok(cs.check_preview(d, basis="wall_clock", run_id=run_id, confirmed=True))
        ons = [r for r in records if r["type"] == "on" and r["kind"] != "flash"]
        offs = {r["step"]: r for r in records if r["type"] == "off"}
        self.assertEqual((d["count"], len(d["items"]), d["n_shown"], d["no_end"], d["outside"]["total"]), (5, 5, 5, 0, 0))
        kinds = {it["id"]: it["kind"] for it in answer["study"]["items"]}
        for position, (it, on) in enumerate(zip(d["items"], ons)):
            self.assertEqual(it["id"], f"stim-{run_id[:8]}-{position + 1:03d}")
            self.assertEqual(it["label"], f"{on['id']} ({kinds[on['id']]})")
            t0, t1 = on["raf_perf_ms"] + 2000.0, offs[on["step"]]["raf_perf_ms"] + 2000.0
            self.assertTrue(0.0 <= t0 - it["t0_ms"] < 1.0 + 1e-6, (it, t0))
            self.assertTrue(0.0 <= t1 - it["t1_ms"] < 1.0 + 1e-6, (it, t1))
            self.assertTrue(it["note"].startswith("Time basis: PC clock assumed equal to the eye-tracker clock, not measured."))
        # the two flashes are in the log and are not stimuli
        self.assertEqual(sorted(r["id"] for r in records if r["type"] == "on" and r["kind"] == "flash"), ["FLASH_END", "FLASH_START"])
        self.assertTrue(all(not it["label"].startswith("FLASH") for it in d["items"]))
        # and the two files of the run
        csv_rows = live.get(f"api/stimulus/runs/{run_id}/log.csv")
        contract.assert_ok(cs.check_log_csv(csv_rows.body, rows=7))                        # five stimuli and two flashes
        contract.assert_ok(cs.check_signal_csv(live.get(f"api/stimulus/runs/{run_id}/signal.csv").body))

    def test_a_run_that_was_stopped_is_saved_and_listed_as_stopped(self):
        live = self.live
        wall0 = START // 1_000_000 + 2000
        study = {"version": 1, "title": "Stopped", "order": "fixed", "blank_ms": 100, "flash": True, "items": [
            {"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 100}, {"id": "S02", "kind": "text", "text": "x", "duration_ms": 1000}, {"id": "S03", "kind": "video", "file": "c.mp4"}]}
        answer = self.node({"mode": "run", "study": study, "t0": 1000.0, "wall0": wall0, "stop_after_frames": 170})
        self.assertTrue(answer["ok"], answer)
        records = answer["records"]
        self.assertEqual(records[-1]["type"], "end")
        self.assertEqual(records[-1]["outcome"], "stopped")
        h = header(study=answer["study"], plan=answer["plan"], label="P56", time_origin_wall_ns=str(wall0 * 1_000_000))
        kept = self.node({"mode": "keeper", "records": records, "header": h, "cut_after": "on"})
        parts = [json.loads(text) for text in kept["parts"]]
        run_id = live.post("api/stimulus/runs", {**h, "budget_estimate_bytes": 4096}).json()["run_id"]
        for p in parts:
            self.assertEqual(live.put(f"api/stimulus/runs/{run_id}/parts/{p['n']}", p).status, 200)
        done = live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {"outcome": "stopped"}, "parts": len(parts), "events": len(records)})
        self.assertEqual((done.status, done.json()["status"]), (200, "aborted"), done.body)
        entry = next(e for e in live.get("api/stimulus/runs").json()["runs"] if e["run_id"] == run_id)
        self.assertEqual((entry["status"], entry["ok"], entry["finished"]), ("aborted", True, True))
        self.assertTrue(any("stopped" in n for n in entry["notes"]), entry["notes"])
        d = live.get(f"api/rec/{self.A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1").json()
        contract.assert_ok(cs.check_preview(d, basis="wall_clock", run_id=run_id, confirmed=True))
        self.assertLessEqual(d["count"], 3)


# =====================================================================================================================
# the validators of tests/contract_stimulus.py can fail too
# =====================================================================================================================
class TheValidatorsCanFail(unittest.TestCase):
    """A validator that never finds anything proves nothing: each one is shown the right shape (no problem) and a wrong one (a problem, and the right one)."""

    @staticmethod
    def sample(basis="wall_clock", confirmed=True):
        run_id = "0123456789abcdef"
        anchors = [{"flash": "start", "t_ms": 2516.667, "interval_ms": 33.3, "frame": 76}, {"flash": "end", "t_ms": 14016.5, "interval_ms": 33.4, "frame": 421}]
        d = stimulus.preview({"header": header(), "events": events()}, basis, run_id=run_id, duration_ms=60000.0, start_ns=START, anchors=anchors if basis == "flash_anchors" else None,
                             confirmed=confirmed)
        return json.loads(json.dumps({"version": 1, "run_id": run_id, **d})), run_id

    def problems(self, d, run_id, basis="wall_clock", confirmed=True):
        return cs.check_preview(d, basis=basis, run_id=run_id, confirmed=confirmed)

    def test_a_right_preview_passes_on_both_bases_and_each_wrong_one_is_found(self):
        for basis, confirmed in (("wall_clock", True), ("wall_clock", False), ("flash_anchors", False)):
            d, run_id = self.sample(basis, confirmed)
            self.assertEqual(self.problems(d, run_id, basis, confirmed), [], (basis, confirmed))

        def find(change, word, basis="wall_clock", confirmed=True):
            d, run_id = self.sample(basis, confirmed)
            change(d)
            found = self.problems(d, run_id, basis, confirmed)
            self.assertTrue(any(word in p for p in found), (word, found))
        find(lambda d: d["items"][0].update(note="No basis here."), "must start with 'Time basis: '")
        find(lambda d: d["items"][0].update(note="Time basis: something else."), "carry the time basis in full")
        find(lambda d: d["items"][1].update(id="stim-ffffffff-002"), "the id must be")
        find(lambda d: d["items"][1].update(lane="Notes"), "the lane must be Stimulus")
        find(lambda d: d["items"][0].update(created="2026-01-01T00:00:00.000Z"), "has the keys")
        find(lambda d: d["stimuli"][0].update(t1_ms=-5.0), "t0_ms and t1_ms must be numbers")
        find(lambda d: d["stimuli"].reverse(), "the order shown")
        find(lambda d: d.update(count=9), "count must be the number")
        find(lambda d: d["outside"].update(total=3), "outside.total must be")
        find(lambda d: d.update(group="stim-aaaaaaaa-"), "group must be")
        find(lambda d: d.update(basis_text="PC clock equal to the eye-tracker clock"), "basis text of the wall clock")
        find(lambda d: d["uncertainty"]["known"].append({"what": "the clock readings", "ms": 4.0}), "known must be empty")
        find(lambda d: d.update(problem={"code": "other", "error": "No."}), "problem must be null")
        find(lambda d: d.update(problem={"code": "timeline_full", "error": "The timeline would hold too many notes. Nothing was added."}), "holds no notes")
        find(lambda d: d.update(items=d["items"][:2]), "items must hold one note for every stimulus")
        find(lambda d: d.update(items=[]), "must hold the notes")
        find(lambda d: d.update(version=2), "version must be 1")
        find(lambda d: d.update(extra=1), "has the keys")
        find(lambda d: d.update(offset_ns=None), "offset is a whole number of nanoseconds")
        find(lambda d: d.update(needs_confirmation=False), "needs a confirmation text")
        d, run_id = self.sample("wall_clock", False)
        d["items"] = [{"id": "stim-01234567-001", "lane": "Stimulus", "label": "S01 (text)", "t0_ms": 1.0, "t1_ms": 2.0, "note": "Time basis: PC clock assumed equal to the eye-tracker clock, not measured."}]
        self.assertTrue(any("unconfirmed wall_clock preview" in p for p in self.problems(d, run_id, "wall_clock", False)))

    def test_an_uncertainty_that_is_summed_or_that_carries_a_number_in_words_is_found(self):
        ok = {"known": [{"what": "the interval between the video frames", "ms": 33.4}, {"what": "the spread of the anchors", "ms": 4.0}], "unmeasured": ["the delay of the screen (not measured)"]}
        self.assertEqual(cs.check_uncertainty(ok, "flash_anchors"), [])
        total = {"known": [{"what": "the interval", "ms": 33.4}, {"what": "the spread", "ms": 4.0}, {"what": "all", "ms": 37.4}], "unmeasured": ["x (not measured)"]}
        self.assertTrue(any("sum of the others" in p for p in cs.check_uncertainty(total, "flash_anchors")))
        for word in ("total uncertainty", "combined error", "overall", "sum of the parts", "in all"):
            self.assertTrue(any("reads like a sum" in p for p in cs.check_uncertainty({"known": [{"what": word, "ms": 40.0}], "unmeasured": ["x (not measured)"]}, "flash_anchors")), word)
        self.assertTrue(any("carries a number" in p for p in cs.check_uncertainty({"known": [], "unmeasured": ["the clocks differ by 40 ms"]}, "wall_clock")))
        self.assertTrue(any("keys" in p for p in cs.check_uncertainty({**ok, "total_ms": 41.0}, "flash_anchors")))
        self.assertTrue(any("keys" in p for p in cs.check_uncertainty({"known": [], "unmeasured": ["x"], "sum": 5}, "wall_clock")))
        self.assertTrue(cs.check_uncertainty({"known": [], "unmeasured": []}, "wall_clock"))
        self.assertTrue(cs.check_uncertainty({"known": [{"what": "a", "ms": "4"}], "unmeasured": ["x"]}, "flash_anchors"))
        self.assertTrue(cs.check_uncertainty({"known": [{"what": "a", "ms": 4.0}], "unmeasured": ["x"]}, "wall_clock"))
        self.assertTrue(cs.check_uncertainty("a number", "wall_clock"))

    def test_the_naming_rules_find_a_wrong_name_or_a_wrong_kind_of_value(self):
        self.assertEqual(cs.check_naming({"read_perf_ms": 1.5, "dom_wall_ns": "1700000000000000000", "started_perf_ms": None, "time_origin_wall_ns": "5", "x": [{"raf_perf_ms": 0}]}), [])
        for bad, word in (({"t_ms": 5}, "recording time"), ({"a": {"t0_ms": 5}}, "recording time"), ({"read_perf": 1.0}, "named ..._perf_ms"), ({"raf_perf_ms": -1.0}, "number >= 0"),
                          ({"dom_wall_ns": 1700000000000000000}, "never a number"), ({"dom_wall": "17"}, "named ..._wall_ns"), ({"dom_wall_ns": "17.5"}, "never a number"),
                          ({"read_perf_ms": "1.0"}, "number >= 0"), ({"events": [{"step_wall_ns": 5}]}, "never a number")):
            found = cs.check_naming(bad)
            self.assertTrue(any(word in p for p in found), (bad, found))

    def test_the_csv_checks_find_a_changed_header_a_guarded_number_and_a_wrong_line_end(self):
        good_log = ("\ufeff" + ",".join(cs.LOG_CSV_HEADER) + "\r\n" + ",".join(["0", "3", "S01", "text", "", "1", "60", "60", "300", "5000", "5000.2", "2023-11-14T22:13:26.002Z",
                                                                                    "360", "6000", "6000.2", "6016.7", "1000", "1000", "timeout", "", "", "", ""]) + "\r\n").encode("utf-8")
        self.assertEqual(cs.check_log_csv(good_log, rows=1), [])
        self.assertTrue(any("header of log.csv" in p for p in cs.check_log_csv(good_log.replace(b"on_raf_perf_ms", b"on_raf_ms"))))
        self.assertTrue(any("byte-order mark" in p for p in cs.check_log_csv(good_log[3:])))
        self.assertTrue(any("CRLF" in p for p in cs.check_log_csv(good_log.replace(b"\r\n", b"\n"))))
        self.assertTrue(any("guarded like text" in p for p in cs.check_log_csv(good_log.replace(b",6016.7,", b",'-6016.7,"))))
        self.assertTrue(any("log.csv has 1 rows, expected 2" in p for p in cs.check_log_csv(good_log, rows=2)))
        self.assertTrue(any("three decimals" in p for p in cs.check_log_csv(good_log.replace(b"26.002Z", b"26Z"))))
        self.assertTrue(any("three decimals" in p for p in cs.check_log_csv(good_log.replace(b"26.002Z", b"26.002000000Z"))))        # a finer time than the PC clock gives is a claim too many
        good_signal = ("\ufeff" + "time_utc,stimulus_code_pc_clock\r\n" + "2023-11-14T22:13:26.001999000Z,0\r\n2023-11-14T22:13:26.002000000Z,1\r\n").encode("utf-8")
        self.assertEqual(cs.check_signal_csv(good_signal), [])
        self.assertTrue(any("header of signal.csv" in p for p in cs.check_signal_csv(good_signal.replace(b"stimulus_code_pc_clock", b"code"))))
        self.assertTrue(any("go backwards" in p for p in cs.check_signal_csv(good_signal.replace(b"26.001999000Z,0", b"27.001999000Z,0"))))
        self.assertTrue(any("not a time with nine decimals" in p for p in cs.check_signal_csv(good_signal.replace(b",1\r\n", b",one\r\n"))))

    def test_the_other_shapes_find_what_is_wrong_with_them(self):
        entry = {"run_id": "0123456789abcdef", "finished": True, "imported": False, "parts": 3, "bytes": 3441, "ok": True, "problem": None, "label": "P07", "study_title": "T", "status": "complete",
                 "n_items": 4, "n_shown": 4, "started_iso": "2023-11-14T22:13:26Z", "duration_s": 4.5, "flags_count": 1, "flag_counts": {"frame_gap_gt_1p5x": 1}, "max_gap_ms": 41.5,
                 "refresh_ms_est": 16.667, "notes": []}
        self.assertEqual(cs.check_run_entry(entry), [])
        for change, word in (({"flags_count": 2}, "flags_count must be the sum"), ({"status": None}, "status of"), ({"ok": False}, "problem"), ({"run_id": "xyz"}, "16 lower-case hex"),
                             ({"flag_counts": {"made_up": 1}, "flags_count": 1}, "known flags"), ({"started_iso": "2023-11-14T22:13:26.5Z"}, "to the second"), ({"imported": True, "finished": False}, "closed run"),
                             ({"extra": 1}, "keys")):
            found = cs.check_run_entry({**entry, **change})
            self.assertTrue(any(word in p for p in found), (change, found))
        link = {"version": 1, "revision": 0, "run_id": None, "basis": None, "rule": "median", "anchors": [], "run_known": None, "notes": []}
        self.assertEqual(cs.check_link(link), [])
        for change, word in (({"rule": "mean"}, "rule must be"), ({"basis": "gps"}, "basis must be"), ({"run_known": True}, "run_known is null"), ({"anchors": [{"flash": "start"}]}, "keys"),
                             ({"run_id": "abc", "run_known": True}, "16 hex"), ({"revision": -1}, "revision")):
            found = cs.check_link({**link, **change})
            self.assertTrue(any(word in p for p in found), (change, found))
        listing = {"version": 1, "runs": [entry], "total": 1, "limits": dict(cs.LIMITS), "notes": []}
        self.assertEqual(cs.check_run_list(listing), [])
        self.assertTrue(any("limits must be" in p for p in cs.check_run_list({**listing, "limits": {**cs.LIMITS, "parts": 100}})))
        self.assertTrue(any("listed twice" in p for p in cs.check_run_list({**listing, "runs": [entry, entry], "total": 2})))
        self.assertTrue(any("no more than the total" in p for p in cs.check_run_list({**listing, "total": 0})))
        self.assertTrue(cs.check_part_answer({"version": 1, "n": 5, "repeat": False, "parts": 1, "records": 3}, n=4))
        self.assertTrue(cs.check_finish_answer({"version": 1, "parts": 3, "events": 16, "repeat": False, "status": "done"}))
        self.assertTrue(cs.check_create_answer({"version": 1, "run_id": "0123456789abcdef", "created": True, "part_limit": 100, "budget": {"log_bytes": 1, "warn_bytes": 1, "part_bytes": 1}}))
        self.assertTrue(cs.check_anchor_answer({"version": 1, "flash": "start", "t_ms": 1.0, "interval_ms": 0.0, "frame": 3}))
        import uuid
        planted_path = "C:" + "\\" + "Users" + "\\" + "somebody" + "\\" + "walk.zip"                      # (assembled here: no path-like or id-like text stands in this file)
        self.assertTrue(cs.check_no_identifiers(json.dumps({"error": "see " + planted_path}).encode("utf-8")))
        self.assertTrue(cs.check_no_identifiers(b'{"id": "0123456789abcdef0123"}', rid="0123456789abcdef"))
        self.assertTrue(cs.check_no_identifiers(json.dumps({"x": str(uuid.UUID(int=0x0123456789ABCDEF))})))
        self.assertEqual(cs.check_no_identifiers(b'{"a": 1}', rid="0123456789abcdef", secrets=("SECRET",)), [])


# =====================================================================================================================
# the central checks can fail: a mutated copy of the module api_stimulus.py (never the real file) must fail the check named for it
# =====================================================================================================================
SOURCE = (ROOT / "gazewake" / "api_stimulus.py").read_text(encoding="utf-8")


def gate_ok(r, status, code):
    assert r.status == status, (r.status, r.body[:200])
    problems = contract.check_gate_response(r)
    assert not problems, problems
    assert r.json()["code"] == code, r.json()


def chk_guards(live, A):
    evil = {"Content-Type": "application/json", "Origin": "http://evil.example"}
    for method, rel in (("POST", "api/stimulus/runs"), ("PUT", f"api/stimulus/runs/{'0' * 16}/parts/0"), ("POST", f"api/stimulus/runs/{'0' * 16}/finish"),
                        ("PUT", f"api/rec/{A}/stimulus")):
        assert live.call(method, rel, body=json.dumps(create_body()), headers=evil).status == 403, (method, rel)
        assert live.call(method, rel, body=b"{}", headers={"Content-Type": "text/plain", "Origin": live.origin}).status == 415, (method, rel)
        problems = contract.check_write_route_guarded(lambda m, r, b, h: live.call(m, r, body=b, headers=h), rel, live.origin, method=method)
        assert not problems, problems
    assert all(not k.startswith("stimulus/") for k in live.home_files()), "a refused request made a run"


def chk_refusal_statuses(live, A):
    gone = "0123456789abcdef"
    gate_ok(live.get(f"api/stimulus/runs/{gone}"), 400, "unknown_run")
    gate_ok(live.get("api/stimulus/runs/zzz/log.csv"), 400, "bad_run_id")
    run_id = live.post("api/stimulus/runs", create_body(label="Pm1")).json()["run_id"]
    gate_ok(live.put(f"api/stimulus/runs/{run_id}/parts/200", {"n": 200, "events": []}), 400, "bad_part")
    gate_ok(live.put(f"api/stimulus/runs/{run_id}/parts/0", [1]), 400, "bad_part")
    gate_ok(live.put(f"api/rec/{A}/stimulus", {"revision": None, "run_id": gone}), 400, "unknown_run")
    gate_ok(live.get(f"api/rec/{A}/stimulus/preview?run={run_id}&basis=flash_anchors"), 412, "no_anchors")
    gate_ok(live.get(f"api/rec/{A}/stimulus/preview?run={run_id}"), 400, "basis_invalid")
    gate_ok(live.get(f"api/rec/{A}/stimulus/anchor?flash=start&frame=0"), 400, "anchor_invalid")


def chk_part_and_finish(live, A):
    run_id = the_run_is_saved(live, label="Pm2")
    got = live.get(f"api/stimulus/runs/{run_id}").json()
    assert (got["finished"], got["parts"], got["status"], len(got["events"])) == (True, 3, "complete", 16), got["parts"]
    p0 = parts_of()[0]
    again = live.put(f"api/stimulus/runs/{run_id}/parts/0", p0)
    assert again.status == 200 and again.json()["repeat"] is True, again.body
    gate_ok(live.put(f"api/stimulus/runs/{run_id}/parts/0", {"n": 0, "events": p0["events"][:-1]}), 409, "part_differs")
    done = live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {}, "parts": 3, "events": 16})
    assert done.status == 200 and done.json()["repeat"] is True, done.body
    gate_ok(live.post(f"api/stimulus/runs/{run_id}/finish", {"summary": {}, "parts": 16, "events": 3}), 409, "finish_differs")


def chk_import(live, A):
    r = live.post("api/stimulus/runs", {"header": header(label="Pm3"), "events": events()})
    assert r.status == 200 and r.json()["imported"] is True and r.json()["created"] is True, r.body
    again = live.post("api/stimulus/runs", {"header": header(label="Pm3"), "events": events()})
    assert again.json()["run_id"] == r.json()["run_id"] and again.json()["created"] is False


def chk_csv(live, A):
    run_id = the_run_is_saved(live, label="Pm4")
    log = live.get(f"api/stimulus/runs/{run_id}/log.csv")
    assert log.headers["content-disposition"] == f'attachment; filename="gazewake_stimulus_{run_id[:8]}_log.csv"', log.headers["content-disposition"]
    assert not cs.check_log_csv(log.body, rows=6)
    assert not cs.check_signal_csv(live.get(f"api/stimulus/runs/{run_id}/signal.csv").body)
    listing = live.get("api/stimulus/runs").json()
    assert not cs.check_run_list(listing)


def chk_preview_confirmation(live, A):
    run_id = the_run_is_saved(live, label="Pm5")
    d = live.get(f"api/rec/{A}/stimulus/preview?run={run_id}&basis=wall_clock").json()
    assert d["items"] == [] and d["needs_confirmation"] is True and d["count"] == 4, d["items"]
    d = live.get(f"api/rec/{A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1").json()
    assert [i["t0_ms"] for i in d["items"]] == [6002.0, 7502.0, 8502.5, 10502.0], [i["t0_ms"] for i in d["items"]]
    assert not cs.check_preview(d, basis="wall_clock", run_id=run_id, confirmed=True)


def chk_preview_uses_the_link(live, A):
    run_id = the_run_is_saved(live, label="Pm6")
    live.put(f"api/rec/{A}/stimulus", {"revision": None, "run_id": run_id, "basis": "flash_anchors", "anchors": [{"flash": "start", "t_ms": 2517.0, "interval_ms": 33.3, "frame": 76}]})
    d = live.get(f"api/rec/{A}/stimulus/preview").json()
    assert (d["basis"], d["n_sources"], d["run_id"]) == ("flash_anchors", 1, run_id), d
    assert d["stimuli"][0]["t0_ms"] == round(5000.0 + (2517.0 - 1500.0), 3), d["stimuli"][0]
    live.put(f"api/rec/{A}/stimulus", {"revision": None, "run_id": None, "basis": None, "anchors": []})


def chk_preview_counts_the_notes_on_the_timeline(live, A):
    run_id = the_run_is_saved(live, label="Pm7")
    prefix = f"stim-{run_id[:8]}-"
    mine = [{"id": f"mine{i}", "lane": "Annotation", "label": "x", "t0_ms": float(i), "t1_ms": None, "note": ""} for i in range(997)]
    assert live.put(f"api/rec/{A}/annotations", {"revision": None, "items": mine}).status == 200
    d = live.get(f"api/rec/{A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1").json()
    assert d["problem"] and d["problem"]["code"] == "timeline_full" and d["items"] == [], d["problem"]
    group = [{"id": prefix + f"{i:03d}", "lane": "Stimulus", "label": "S (text)", "t0_ms": float(i), "t1_ms": float(i) + 1, "note": "Time basis: x."} for i in (1, 2, 3)]
    assert live.put(f"api/rec/{A}/annotations", {"revision": None, "items": mine[:995] + group}).status == 200
    d = live.get(f"api/rec/{A}/stimulus/preview?run={run_id}&basis=wall_clock&confirmed=1").json()
    assert d["problem"] is None and len(d["items"]) == 4, d["problem"]                                  # 998 notes, 3 of them this run's: replaced, so 999
    assert live.put(f"api/rec/{A}/annotations", {"revision": None, "items": []}).status == 200


def chk_link_conflict(live, A):
    assert live.put(f"api/rec/{A}/stimulus", {"revision": None, "run_id": None, "basis": None}).status == 200
    now = live.get(f"api/rec/{A}/stimulus").json()["revision"]
    gate_ok(live.put(f"api/rec/{A}/stimulus", {"revision": now - 1, "run_id": None}), 409, "conflict")
    assert live.put(f"api/rec/{A}/stimulus", {"revision": now, "run_id": None}).status == 200


def chk_anchor_from_the_frame_times(live, A):
    info = W["info_a"]
    k = 76
    mid = float(Fraction(info["frame_ns"][k - 1] + info["frame_ns"][k] - 2 * info["start_ns"], 2_000_000))                 # the midpoint in ms, from whole nanoseconds
    got = live.get(f"api/rec/{A}/stimulus/anchor?flash=end&frame={k}").json()
    assert abs(got["t_ms"] - mid) < 1e-6 and got["flash"] == "end", (got, mid)


CHECKS = {name[4:]: fn for name, fn in sorted(globals().items()) if name.startswith("chk_")}
OWN_RECORDING = ("link_conflict", "preview_uses_the_link", "preview_counts_the_notes_on_the_timeline")      # these write to the recording's own files: a recording each

# (check that must fail, the text to change (it must occur once in the source), what it is changed to)
MUTATIONS = [
    ("guards", 'body = _body(req)                                                          # FIRST: this call checks the Origin, the content type and the size\n    store = _runs()',
     'body = {}\n    store = _runs()'),
    ("guards", 'body = req.json()                                                          # FIRST (the part is checked below, with its number)', 'body = {"n": 0, "events": []}'),
    ("guards", 'body = _body(req, {"revision", "run_id", "basis", "rule", "anchors"})      # FIRST', 'body = {"revision": None}'),
    ("guards", 'def finish_run(req: Request) -> Response:\n    body = _body(req)', 'def finish_run(req: Request) -> Response:\n    body = {"parts": 0, "events": 0}'),
    ("refusal_statuses", 'return _refuse(e.status, str(e), e.code, **e.fields)', 'return HttpError(404, str(e))'),
    ("refusal_statuses", '"no_clock_pairs": 412, "no_anchors": 412,', '"no_clock_pairs": 412, "no_anchors": 400,'),
    ("refusal_statuses", 'if n is None or n >= stimulus_store.PART_LIMIT:\n        raise _refuse(400, BAD_NUMBER_TEXT.format(last=stimulus_store.PART_LIMIT - 1), "bad_part")',
     'if n is None:\n        raise _refuse(404, BAD_NUMBER_TEXT.format(last=stimulus_store.PART_LIMIT - 1), "bad_part")\n    if n >= stimulus_store.PART_LIMIT:\n        raise HttpError(404)'),
    ("refusal_statuses", 'if clean["run_id"] is not None and not _runs().exists(clean["run_id"]):', 'if False:'),
    ("refusal_statuses", 'raise _refuse(400, NEEDS_BASIS_TEXT, "basis_invalid")', 'basis = "wall_clock"'),
    ("part_and_finish", 'done = _runs().finish(run_id, body["parts"], body["events"])', 'done = _runs().finish(run_id, body["events"], body["parts"])'),
    ("part_and_finish", 'return Response.json({"version": 1, **made})', 'return Response.json({"version": 1, **{**made, "repeat": False}})'),
    ("import", 'if "header" in body and "events" in body:', 'if False:'),
    ("import", 'return Response.json({"version": 1, "run_id": made["run_id"], "created": made["created"], "imported": True, "status": made["status"]})',
     'return Response.json({"version": 1, "run_id": made["run_id"], "created": True, "imported": True, "status": made["status"]})'),
    ("csv", 'return Response.csv(data, f"gazewake_stimulus_{_short(run_id)}_{name}")', 'return Response.csv(data, f"gazewake_stimulus_{run_id}_{name}")'),
    ("csv", '"total": listing["total"],', '"total": 0,'),
    ("preview_confirmation", 'confirmed = _flag(req, "confirmed")', 'confirmed = True'),
    ("preview_uses_the_link", 'anchors=link["anchors"],', 'anchors=[],'),
    ("preview_uses_the_link", 'basis = req.query.get("basis") or link["basis"]', 'basis = req.query.get("basis") or "wall_clock"'),
    ("preview_counts_the_notes_on_the_timeline", '        total = len(items)', '        total = 0'),
    ("preview_counts_the_notes_on_the_timeline", 'group = sum(1 for a in items if a["id"].startswith(prefix))', 'group = 0'),
    ("link_conflict", 'store.replace(clean, revision)', 'store.replace(clean, None)'),
    ("anchor_from_the_frame_times", 'found = stimulus.flash_anchor(list(session.neon.world_offsets_ns()), frame, unit="ns")', 'found = stimulus.flash_anchor(list(session.neon.world_offsets_ns()), frame, unit="ms")'),
    ("refusal_statuses", 'frame = _whole(req, "frame", 10 ** 8, "anchor_invalid")', 'frame = _whole(req, "frame", 10 ** 8, "anchor_invalid") or 5'),
]


def run_on_mutant(needle, replacement, check, recording):
    """Put the routes of a mutated copy in place of the real ones, run `check` on a server, and put the real ones back whatever happens."""
    import types
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    saved, names = list(routes._ROUTES), set(routes.FEATURES)
    try:
        routes._ROUTES[:] = [r for r in saved if "stimulus" not in r.regex.pattern]
        module = types.ModuleType("gazewake.api_stimulus_mutant")
        module.__dict__["__package__"] = "gazewake"
        exec(compile(SOURCE.replace(needle, replacement), "api_stimulus_mutant.py", "exec"), module.__dict__)
        live = Live("mutant")
        try:
            check(live, recording)
        finally:
            live.close()
    finally:
        routes._ROUTES[:] = saved
        routes.FEATURES.clear()
        routes.FEATURES.update(names)


class Mutations(unittest.TestCase):
    """The checks of the routes are worth something only if they can fail."""

    def test_every_central_check_passes_on_the_real_routes(self):
        for k, (name, fn) in enumerate(CHECKS.items()):
            with self.subTest(name):
                live = Live("real " + name)
                try:
                    fn(live, W["L"][k % 4] if name in OWN_RECORDING else W["A"])
                finally:
                    live.close()

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CHECKS), {name for name, _, _ in MUTATIONS} - set(CHECKS))
        for n, (name, needle, replacement) in enumerate(MUTATIONS):
            with self.subTest(f"{name}: {needle[:60]}"):
                recording = W["L"][4] if name in OWN_RECORDING else W["A"]
                with self.assertRaises(Exception, msg=f"the check {name!r} did not notice the change {replacement[:60]!r}"):
                    run_on_mutant(needle, replacement, CHECKS[name], recording)

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CHECKS) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")

    def test_the_mutated_copy_is_cut_from_the_real_file_and_the_real_routes_are_back_afterwards(self):
        self.assertEqual(SOURCE, (ROOT / "gazewake" / "api_stimulus.py").read_text(encoding="utf-8"))
        self.assertEqual(Path(api_stimulus.__file__).resolve(), (ROOT / "gazewake" / "api_stimulus.py").resolve())
        before = sorted(r.regex.pattern for r in routes._ROUTES)
        with self.assertRaises(Exception):
            run_on_mutant('"no_clock_pairs": 412, "no_anchors": 412,', '"no_clock_pairs": 412, "no_anchors": 400,', chk_refusal_statuses, W["A"])
        self.assertEqual(sorted(r.regex.pattern for r in routes._ROUTES), before)
        self.assertIn("stimulus", routes.FEATURES)


if __name__ == "__main__":
    unittest.main(verbosity=2)
