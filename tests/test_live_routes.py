"""The routes of the Live feature (gazewake/api_live.py), judged two ways.

1. IN THIS PROCESS, on a real HTTP server over loopback, with a MANUAL CLOCK and sources that the test drives by hand (hub.runner(id).step()): no sleeps, no real time, no
   thread of a source. Every number of a poll answer is worked out here from the plan (a made-up wave at 100 Hz has its row k at k x 10 ms and the value of an independent
   oracle: tests/live_oracle.py imports nothing from gazewake). What is judged: the shapes (tests/contract_live.py, written out by hand), the guards of every write route
   (Origin 403, content type 415, size 413, the body read FIRST), the status codes and sentences of every refusal (400, 409 or 412 with a code, never 403 or 404; an unknown
   source or session is a 400), the cursors of the poll (dropped_before exact, reset, the run), the glue between hub and recorder (a recorded source's rows and gaps reach the
   session; a source started again leaves a gap; a session of this program that still records is "recording", not "interrupted"), the replay information, what is
   made on disk (nothing by a GET, parents on a first run, nothing for a network folder), that live.json is only read, and that no answer holds a path, an address, a port, a
   port name, a device name or an identifier (strings that the test planted in live.json are searched for in every answer).
2. IN A SEPARATE PROCESS (class RealServer): the real server started as the program starts it (GAZEWAKE_FEATURES names the feature, a home folder of its own), with
   real threads and loopback sockets: the poll cursor and dropped_before over HTTP with a small ring, a source of the kind tcp_lines against a listener of this test, a recording
   that is stopped, and one that is killed (a closed window): the next server lists it as interrupted and rebuilds it.

THE CHECKS CAN FAIL. The central checks (the chk_ functions) are run on the real module AND on copies of api_live.py with one deliberate fault each (class Mutations): every
mutant must be found by the check named for it, and every check has a mutant. Adapter kinds (lsl, pupil_realtime, serial, ble) are never started through their real factory
here: the factory of the harness refuses them, so a package that happens to be installed on this PC can never open a socket.
EVERYTHING HERE IS MADE UP. Run:  python -I -B -X utf8 tests/test_live_routes.py
"""
import contextlib
import copy
import gc
import hashlib
import http.client
import inspect
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import warnings
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_live as cl  # noqa: E402
import live_oracle as oracle  # noqa: E402
from gazewake import alignment, annotations, api_live, features, live, live_hub, live_recorder, live_sources, routes, server, signals  # noqa: E402

NS = 10 ** 9
W: dict = {}                                          # the scratch folder of the whole module, made by setUpModule

# ---------------------------------------------------------------------------------------------------------------------------------
# made-up sources
# ---------------------------------------------------------------------------------------------------------------------------------
RATE = 100                                            # rows per second of the made-up sources: row k is due at k x 10 ms
PERIOD_MS = 1000 / RATE
SINE = {"wave": "sine", "frequency_hz": 2, "amplitude": 1.5, "offset": 0.25}
RAMP = {"wave": "ramp", "frequency_hz": 1, "amplitude": 2, "offset": 0}
DEMO = {"id": "demo", "kind": "simulated", "label": "Made-up wave", "rate_hz": RATE, "channels": [{"label": "Sine", "unit": "a.u.", **SINE}, {"label": "Ramp", "unit": "a.u.", **RAMP}]}
SECOND = {"id": "other", "kind": "simulated", "label": "Second wave", "rate_hz": RATE, "channels": [{"label": "Level", "unit": "a.u.", "wave": "constant", "amplitude": 1, "offset": 3}]}
# strings planted in the settings of the real kinds, assembled while the test runs (no address- or identifier-shaped text stands in this file); none may ever reach an answer
PLANT = {"ip": ".".join(["192", "168", "77", "12"]), "port": 47731, "port_name": "COM" + "77", "mac": ":".join(["AA", "BB", "CC", "DD", "EE", "77"]), "stream": "SentinelStreamQ",
         "loop": "127.0.0.1"}
REAL = [
    {"id": "lines", "kind": "tcp_lines", "label": "Numbers over the network", "host": PLANT["loop"], "port": PLANT["port"], "rate_hz": 10,
     "channels": [{"label": "Temperature", "unit": "degC"}, {"label": "Humidity", "unit": "%"}]},
    {"id": "lab", "kind": "lsl", "label": "Streaming input", "stream_name": PLANT["stream"], "rate_hz": 50, "channels": ["One", "Two"]},
    {"id": "eye", "kind": "pupil_realtime", "label": "Eye input", "host": PLANT["ip"], "port": 8080, "rate_hz": 100, "channels": ["x", "y"]},
    {"id": "belt", "kind": "serial", "label": "Belt", "port_name": PLANT["port_name"], "baud": 9600, "rate_hz": 20, "channels": ["Stretch"]},
    {"id": "band", "kind": "ble", "label": "Heart band", "address": PLANT["mac"], "profile": "heart_rate", "rate_hz": 1, "channels": ["Beats per minute"]},
]
SECRETS = [PLANT["ip"], str(PLANT["port"]), PLANT["port_name"], PLANT["mac"], PLANT["stream"], PLANT["loop"]]


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)


class ManualClock:
    """The clock of the hub and the recorder: only the test moves it."""

    def __init__(self, start_ns: int = oracle.START):
        self.t = start_ns
        self.drift = 0

    def now_ns(self) -> int:
        return self.t

    def drift_ns(self) -> int:
        return self.drift

    def advance(self, seconds: float) -> None:
        self.t += round(seconds * NS)


def no_wait(stop, seconds):
    """The wait of a hub that is driven by hand: it never waits, and says whether the run is stopping."""
    return stop.is_set()


class Scripted(live_sources.Source):
    """Hands out scripted batches: each read() returns the next list of readings ([] when none are left)."""

    def __init__(self, batches):
        self.batches = [list(b) for b in batches]

    def read(self, max_wait_s):
        return self.batches.pop(0) if self.batches else []

    def counters(self):
        return {}


def make_factory(scripts=None):
    scripts = scripts or {}

    def factory(cfg, ctx):
        if cfg.id in scripts:
            return Scripted(scripts[cfg.id])
        if cfg.kind in live_sources.ADAPTER_KINDS:                      # never the real factory of an adapter: a package of this PC could open a socket
            raise live_sources.SourceProblem("not_set_up")
        if cfg.kind == "tcp_lines":                                     # never a real socket in this half of the file
            raise live_sources.SourceProblem("unexpected")
        return live_sources.create_source(cfg, ctx)
    return factory


class LowDisk(live_recorder.RealFiles):
    """The real disk, except that it says how much is free."""

    def __init__(self, free_bytes):
        self.free = free_bytes

    def free_bytes(self, path) -> int:
        return self.free


class Live:
    """A running in-process server with the Live routes, a MANUAL clock and sources driven by hand; its own home folder (live.json written from `sources`). The module that is
    judged is `module` (the real api_live, or a mutated copy)."""

    def __init__(self, name: str, sources=None, *, raw: bytes | None = None, hub=None, files=None, make_home: bool = True, scripts=None, module=None, threads: bool = False):
        self.mod = module or api_live
        self.base = W["root"] / name.replace(" ", "_")
        self.base.mkdir(parents=True)
        self.home = self.base / "home"
        if make_home:
            self.home.mkdir()
        if sources is not None:
            (self.home / "live.json").write_text(json.dumps({"version": 1, "sources": sources}), encoding="utf-8")
        if raw is not None:
            (self.home / "live.json").write_bytes(raw)
        self.env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(self.home)})
        self.env.start()
        self.clock = ManualClock()
        self.mod.configure(hub={"clock": self.clock, "wait": no_wait, "factory": make_factory(scripts), **(hub or {})}, threads=threads, files=files)
        self.srv = server.GazeWakeServer([], annotations_dir=self.base / "notes")
        self.srv.start_in_thread()
        self.port, self.prefix = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"

    # ---- HTTP
    def call(self, method: str, rel: str, body=None, headers=None) -> Reply:
        for attempt in range(4):                        # a connection that cannot even be made has sent nothing: trying again is safe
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
        c.request(method, self.prefix + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        out = Reply(r.status, data, dict(r.getheaders()))
        try:                                            # close with a reset, so that the port does not wait in TIME_WAIT
            c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except (OSError, AttributeError):
            pass
        c.close()
        return out

    def get(self, rel: str) -> Reply:
        return self.call("GET", rel)

    def post(self, rel: str, obj=None, raw=None, headers=None) -> Reply:
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps({} if obj is None else obj, separators=(",", ":"))
        return self.call("POST", rel, body=body, headers=h)

    def poll(self, streams: dict, **more) -> Reply:
        return self.post("api/live/poll", {"streams": streams, **more})

    def status(self) -> dict:
        r = self.get("api/live/status")
        assert r.status == 200, r.body
        return r.json()

    # ---- the harness
    def service(self):
        return self.mod.current()

    def runner(self, sid: str):
        return self.service().hub.runner(sid)

    def start(self, sid: str) -> dict:
        r = self.post(f"api/live/sources/{sid}/start")
        assert r.status == 200, r.body
        return r.json()["source"]

    def stop(self, sid: str) -> dict:
        r = self.post(f"api/live/sources/{sid}/stop")
        assert r.status == 200, r.body
        return r.json()["source"]

    def step(self, sid: str, n: int = 1) -> None:
        for _ in range(n):
            self.runner(sid).step()

    def produce(self, sid: str, seconds: float = 0.0) -> None:
        """Move the clock by `seconds`, then let the source connect (if it has not) and read what is due."""
        self.clock.advance(seconds)
        r = self.runner(sid)
        if r.state == "connecting" or r.state == "reconnecting":
            r.step()
        r.step()

    def close(self):
        self.mod.close_all()
        self.srv.shutdown()
        self.srv.server_close()
        self.env.stop()

    # ---- the disk
    @staticmethod
    def tree(folder: Path) -> dict:
        out = {}
        if folder.exists():
            for p in sorted(folder.rglob("*")):
                out[p.relative_to(folder).as_posix()] = "" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    def made(self) -> dict:
        return self.tree(self.base)


def setUpModule():
    W["tmp"] = tempfile.TemporaryDirectory(prefix="gw live routes ", ignore_cleanup_errors=True)
    W["root"] = Path(W["tmp"].name)
    W["n"] = 0


def tearDownModule():
    api_live.close_all()
    W["tmp"].cleanup()


_COUNTER = [0]


def fresh(prefix: str) -> str:
    _COUNTER[0] += 1
    return f"{prefix}{_COUNTER[0]}"


def gate_ok(r, status: int, code: str) -> None:
    """The answer is a refusal of the kind the convention asks for (400, 409 or 412 with a sentence of the feature's own and a short code), with this status and this code."""
    assert r.status == status, (r.status, r.body[:300])
    problems = contract.check_gate_response(r)
    assert not problems, problems
    assert r.json()["code"] == code, r.json()
    assert not contract.check_wording(r.json()["error"]), contract.check_wording(r.json()["error"])
    assert not cl.check_no_leaks(r.json(), secrets=SECRETS), cl.check_no_leaks(r.json(), secrets=SECRETS)


def expect_problem(testcase: unittest.TestCase, problems: list, word: str) -> None:
    testcase.assertTrue(any(word in p for p in problems), f"no problem names {word!r}: {problems}")


# =====================================================================================================================
# the central checks: each takes `make`, which makes a Live of the module that is judged (the real one, or a mutated copy)
# =====================================================================================================================
POST_ROUTES = ["api/live/reload", "api/live/poll", "api/live/sources/demo/start", "api/live/sources/demo/stop", "api/live/record/start", "api/live/record/stop",
               "api/live/sessions/20231114-221320/rebuild"]


def chk_guards(make):
    """Every write route reads its body FIRST: the Origin (403), the content type (415) and the size (413) are judged before anything is started, made or changed."""
    live_ = make(fresh("guards"), [DEMO])
    live_.start("demo")                                                # something that a request could stop: a running source and a recording that runs
    started = live_.post("api/live/record/start", {"sources": ["demo"]})
    assert started.status == 200, started.body
    before = live_.made()

    def send(method, rel, body, headers):
        return live_.call(method, rel, body=None if body is None else body.encode("utf-8") if isinstance(body, str) else body, headers=headers)
    for rel in POST_ROUTES:
        problems = contract.check_write_route_guarded(send, rel, live_.origin)
        assert not problems, (rel, problems)
        for headers, want in (({"Content-Type": "application/json", "Origin": "http://evil.example"}, 403), ({"Content-Type": "text/plain", "Origin": live_.origin}, 415),
                              ({"Content-Type": "application/json", "Origin": live_.origin}, 413)):
            body = b'{"label": "' + b"y" * 1_000_001 + b'"}' if want == 413 else b"{}"
            r = live_.call("POST", rel, body=body, headers=headers)
            assert r.status == want, (rel, headers, r.status, r.body[:100])
        r = live_.call("POST", rel, body=b'{"a": 1, "a"', headers={"Content-Type": "application/json", "Origin": live_.origin})
        assert r.status == 400, (rel, r.status)
    st = live_.status()
    assert [(s["state"], s["running"]) for s in st["sources"]] == [("connecting", True)], st    # not one of the refused requests stopped or restarted the source ...
    assert st["recording"] is not None and st["recording"]["state"] == "recording", st         # ... or the recording, or reloaded the file
    assert live_.made() == before, "a refused request made or changed a file"


def chk_refusal_statuses(make):
    """Every refusal is a 400, 409 or 412 with a sentence and a code; an unknown source or session is a 400, never a 404."""
    live_ = make(fresh("refusals"), [DEMO, SECOND])
    long_id = "x" * 100
    for rel in ("api/live/sources/nothere/start", "api/live/sources/Demo/start", f"api/live/sources/{long_id}/stop", "api/live/sources/%D0%B4/start", "api/live/sources/demo%20/stop"):
        gate_ok(live_.post(rel), 400, "source_unknown")
    live_.start("demo")
    gate_ok(live_.post("api/live/sources/demo/start"), 409, "source_running")
    gate_ok(live_.post("api/live/record/stop"), 409, "not_recording")
    gate_ok(live_.post("api/live/record/start", {"sources": ["other"]}), 409, "source_not_running")
    gate_ok(live_.post("api/live/record/start", {"sources": ["nothere"]}), 400, "source_unknown")
    gate_ok(live_.post("api/live/record/start", {"sources": []}), 409, "no_running_source")
    gate_ok(live_.post("api/live/record/start", {"sources": ["demo", "demo"]}), 400, "bad_sources")
    gate_ok(live_.post("api/live/record/start", {"sources": "demo"}), 400, "bad_sources")
    gate_ok(live_.post("api/live/record/start", {"sources": [7]}), 400, "bad_sources")
    gate_ok(live_.post("api/live/record/start", {"label": "x" * 61}), 400, "bad_label")
    gate_ok(live_.post("api/live/record/start", {"label": 7}), 400, "bad_label")
    gate_ok(live_.post("api/live/record/start", {"label": "a\nb"}), 400, "bad_label")
    gate_ok(live_.post("api/live/record/start", {"extra": 1}), 400, "bad_request")
    assert live_.status()["recording"] is None, "a refused request started a recording"
    live_.produce("demo", 0)
    assert live_.post("api/live/record/start").status == 200
    gate_ok(live_.post("api/live/record/start"), 409, "recording_running")
    gate_ok(live_.post("api/live/reload"), 409, "busy")
    assert live_.post("api/live/record/stop").status == 200
    live_.stop("demo")
    gate_ok(live_.post("api/live/record/start"), 409, "no_running_source")
    for rel in ("api/live/sessions/nothere", "api/live/sessions/..", "api/live/sessions/2023", "api/live/sessions/" + "9" * 100):
        gate_ok(live_.get(rel), 400, "bad_session_id")
    gate_ok(live_.get("api/live/sessions/20200101-000000"), 400, "unknown_session")
    gate_ok(live_.post("api/live/sessions/20200101-000000/rebuild"), 400, "unknown_session")
    gate_ok(live_.post("api/live/sessions/nothere/rebuild"), 400, "bad_session_id")
    gate_ok(live_.post("api/live/poll", {"streams": {"nothere": {}}}), 400, "source_unknown")
    gate_ok(live_.post("api/live/poll", {"streams": {"demo": {"cursor": -1}}}), 400, "cursor_invalid")
    gate_ok(live_.post("api/live/poll", {"streams": {"demo": {}}, "max": 0}), 400, "bad_max")
    gate_ok(live_.post("api/live/poll", {"nothing": 1}), 400, "bad_poll")
    gate_ok(live_.post("api/live/poll", {"streams": {f"s{i}": {} for i in range(9)}}), 400, "too_many_streams")


def rows_of(a: dict, first: int, last: int, rate=RATE) -> None:
    """The rows first .. last-1 of a stream answer have the times and values of the plan: row k at k x 10 ms, the sine and the ramp of the oracle."""
    for i, k in enumerate(range(first, last)):
        assert abs(a["t_ms"][i] - PERIOD_MS * k) < 1e-6, (k, a["t_ms"][i])
        assert abs(a["v"][0][i] - oracle.sine_at(k, SINE["frequency_hz"], rate, SINE["amplitude"], SINE["offset"])) < 1e-9, (k, a["v"][0][i])
        assert abs(a["v"][1][i] - oracle.ramp_at(k, RAMP["frequency_hz"], rate, RAMP["amplitude"], RAMP["offset"])) < 1e-9, (k, a["v"][1][i])


def chk_poll_cursors(make):
    """dropped_before is exact, a cursor ahead of everything is a reset, a read of another run starts at the oldest row of the current one; the rows are those of the plan."""
    live_ = make(fresh("cursors"), [DEMO, SECOND], hub={"ring_capacity": 20})
    live_.start("demo")
    live_.produce("demo", 0)                                            # connects; reading 0 is due at once
    live_.produce("demo", 1.49)                                         # 149 more are due: 150 rows in all (row k at k x 10 ms)
    st = live_.status()["sources"][0]
    assert (st["next_seq"], st["capacity"], st["counters"]["rows"], st["run"]) == (150, 20, 150, 1), st
    for cursor, mx in ((0, None), (0, 5), (129, None), (130, None), (131, 7), (140, None), (149, None), (150, None), (151, None), (1000, None), (140, 5), (2 ** 53, None)):
        body = {"streams": {"demo": {"cursor": cursor}}}
        if mx:
            body["max"] = mx
        r = live_.post("api/live/poll", body)
        assert r.status == 200, (cursor, mx, r.body[:200])
        contract.assert_ok(cl.check_poll(r.json(), {"demo": 2}))
        a = r.json()["streams"]["demo"]
        seq0, got, nxt, dropped, reset = oracle.ring_expected(150, 20, cursor, mx)
        assert (a["seq0"], a["n"], a["next"], a["dropped_before"], a["reset"], a["run"]) == (seq0, len(got), nxt, dropped, reset, 1), (cursor, mx, {k: a[k] for k in ("seq0", "n", "next", "dropped_before", "reset")})
        rows_of(a, seq0, seq0 + len(got))
    # the page keeps polling with `next`: no row twice, none missed
    seen, cursor = [], 130
    while True:
        a = live_.post("api/live/poll", {"streams": {"demo": {"run": 1, "cursor": cursor}}, "max": 6}).json()["streams"]["demo"]
        if not a["n"]:
            break
        seen += range(a["seq0"], a["next"])
        cursor = a["next"]
    assert seen == list(range(130, 150)), seen
    # a source that was never started: run 0, nothing, and the same refusals of a bad cursor
    a = live_.poll({"other": {"cursor": 3}}).json()["streams"]["other"]
    assert (a["run"], a["seq0"], a["next"], a["n"], a["dropped_before"], a["reset"], a["v"]) == (0, 0, 0, 0, 0, False, [[]]), a
    # another run: stop and start again; a page that still asks for run 1 is told, and starts at the oldest row of run 2
    live_.stop("demo")
    live_.start("demo")
    live_.produce("demo", 0)
    a = live_.poll({"demo": {"run": 1, "cursor": 17}}).json()["streams"]["demo"]
    assert (a["run"], a["reset"], a["seq0"], a["n"], a["next"], a["dropped_before"]) == (2, True, 0, 1, 1, 0), a
    a = live_.poll({"demo": {"run": 1, "cursor": 0}}).json()["streams"]["demo"]                     # the page names the old run: told, even with a cursor that fits
    assert (a["run"], a["reset"], a["seq0"], a["n"], a["next"], a["dropped_before"]) == (2, True, 0, 1, 1, 0), a
    a = live_.poll({"demo": {"run": 2, "cursor": 0}}).json()["streams"]["demo"]
    assert (a["run"], a["reset"], a["seq0"], a["n"], a["next"]) == (2, False, 0, 1, 1), a
    a = live_.poll({"demo": {"run": 2, "cursor": 5}}).json()["streams"]["demo"]
    assert (a["run"], a["reset"], a["seq0"], a["n"], a["dropped_before"]) == (2, True, 0, 1, 0), a
    a = live_.poll({"demo": {"cursor": 5}}).json()["streams"]["demo"]                  # no run named: a cursor ahead of everything is still a reset
    assert (a["run"], a["reset"], a["n"]) == (2, True, 1), a


def chk_poll_row_limits(make):
    """`max` is honoured, and no stream answers more than 100,000 numbers: 60 channels give 1,666 rows, 50 channels give 2,000 (both sides of the limit)."""
    def channels(n):
        return [{"label": f"Channel {i}", "unit": "a.u.", "wave": "constant", "amplitude": 1, "offset": i} for i in range(n)]
    live_ = make(fresh("limits"), [{"id": "wide", "kind": "simulated", "label": "Wide", "rate_hz": 100, "channels": channels(60)},
                                   {"id": "mid", "kind": "simulated", "label": "Middle", "rate_hz": 100, "channels": channels(50)}])
    for k, sid in enumerate(("wide", "mid")):
        live_.start(sid)
        live_.produce(sid, 0)
        for _ in range(5):
            live_.produce(sid, 5)                                       # 500 rows each time (a source makes at most 10 s of rows in one step): 2,501 rows in all
        assert live_.status()["sources"][k]["next_seq"] == 2501
    a = live_.poll({"wide": {}, "mid": {}}, max=2000).json()["streams"]
    assert (a["wide"]["n"], len(a["wide"]["v"]), a["mid"]["n"], len(a["mid"]["v"])) == (1666, 60, 2000, 50), (a["wide"]["n"], a["mid"]["n"])
    assert a["wide"]["next"] == 1666 and a["mid"]["next"] == 2000
    for mx, want in ((10, 10), (1, 1), (1666, 1666), (1000, 1000)):
        n = live_.poll({"wide": {}}, max=mx).json()["streams"]["wide"]["n"]
        assert n == want, (mx, n)
    assert live_.poll({"mid": {"cursor": 2000}}, max=2000).json()["streams"]["mid"]["n"] == 501
    gate_ok(live_.poll({"mid": {}}, max=2001), 400, "bad_max")
    default = live_.poll({"mid": {}}).json()["streams"]["mid"]["n"]
    assert default == 1000, default                                     # `max` left out: 1,000 rows


def chk_flags_and_gaps(make):
    """The flags of every row and the gaps with their own cursor, from a scripted source (a counter with a repeat and a jump, a value that is not a number)."""
    R = live.Reading
    script = [[R((1.0,), 0), R((2.0,), 1), R((3.0,), 2)], [R((3.5,), 2)], [R((9.0,), 6), R((float("nan"),), 7), R((11.0,), 8)]]
    live_ = make(fresh("gaps"), [{"id": "flaky", "kind": "simulated", "label": "Scripted", "rate_hz": 100, "channels": [{"label": "Level", "unit": "a.u.", "wave": "constant"}]}],
                 scripts={"flaky": script})
    live_.start("flaky")
    live_.produce("flaky", 0)                                           # 3 rows at the start time
    assert live_.post("api/live/record/start").status == 200            # (the recording takes what comes next)
    live_.produce("flaky", 0.5)                                         # a repeat of counter 2
    live_.produce("flaky", 0.5)                                         # counter 3, 4 and 5 never came; 7 is not a number
    r = live_.poll({"flaky": {}})
    contract.assert_ok(cl.check_poll(r.json(), {"flaky": 1}))
    a = r.json()["streams"]["flaky"]
    assert a["n"] == 7 and a["v"] == [[1.0, 2.0, 3.0, 3.5, 9.0, None, 11.0]], a["v"]
    assert a["flags"] == [1, 1, 0, 2, 1, 9, 0], a["flags"]             # repaired (spread back from the arrival), a repeat, a value that is not a number
    assert a["t_ms"] == [-20.0, -10.0, 0.0, 500.0, 980.0, 990.0, 1000.0], a["t_ms"]
    g = a["gaps"]
    assert (g["seq0"], g["next"], g["dropped_before"], g["reset"], len(g["items"])) == (0, 2, 0, False, 2), g
    # the repeat arrives 500 ms after the last row: a silence of 50 periods of 10 ms (49 values between), ended by the repeat itself (it is a row too); then the counter jumps
    first, item = g["items"]
    assert (first["kind"], first["missing"], first["t0_ms"], first["t1_ms"], first["text"]) == ("time_gap", 49, 0.0, 500.0, live.GAP_TEXT["time_gap"]), first
    assert (item["kind"], item["missing"], item["text"]) == ("seq_gap", 3, "Some numbered values did not arrive: the source's own counter skipped."), item
    assert item["t0_ms"] == a["t_ms"][3] == 500.0 and item["t1_ms"] == a["t_ms"][4] == 980.0, (item, a["t_ms"])
    again = live_.poll({"flaky": {"cursor": a["next"], "gaps": g["next"]}}).json()["streams"]["flaky"]
    assert (again["n"], again["gaps"]["items"], again["gaps"]["next"], again["gaps"]["reset"]) == (0, [], 2, False), again["gaps"]
    ahead = live_.poll({"flaky": {"gaps": 9}}).json()["streams"]["flaky"]["gaps"]
    assert (ahead["reset"], ahead["dropped_before"], len(ahead["items"])) == (True, 0, 2), ahead
    src = live_.status()["sources"][0]
    assert src["counters"]["duplicate"] == 1 and src["counters"]["gaps"] == 2 and src["counters"]["missing"] == 52 and src["counters"]["nonfinite"] == 1, src["counters"]
    # the recording got the same gap and the repeat (4 rows: the repeat, and the three after the jump; the repeat is in the raw record and not in the file for the viewer)
    s = live_.post("api/live/record/stop").json()["session"]
    st = s["streams"][0]
    assert (st["rows"], st["duplicates"], st["gaps"], st["gap_kinds"], st["missing"]) == (4, 1, 2, {"time_gap": 1, "seq_gap": 1}, 52), st
    assert st["exported_rows"] == 3, st                                 # the 3 rows of values; both gaps lie before the first of them, so they are in gaps.csv only (a file never begins with a row that breaks the line)


def chk_verification(make):
    """Only the made-up kind is 'synthetic'; every other kind is 'unverified' and not verified, in the status, in the answer to a start and in a poll; the banner is a sentence."""
    live_ = make(fresh("verify"), [DEMO, *REAL])
    ids = [DEMO["id"]] + [s["id"] for s in REAL]
    d = live_.status()
    contract.assert_ok(cl.check_status(d, config_state="ok", sources=ids))
    for s in d["sources"]:
        v = s["kind_info"]["verification"]
        want = ("synthetic", True) if s["kind"] == "simulated" else ("unverified", False)
        assert (v["status"], v["verified"]) == want, (s["kind"], v)
    assert d["banner"] and "not yet tested" in d["banner"].lower() and "made-up" in d["banner"].lower(), d["banner"]
    for sid in ("lab", "eye", "belt", "band"):
        a = live_.start(sid)                                            # (the harness refuses an adapter kind: 'not set up on this PC')
        contract.assert_ok(cl.check_source(a))
        assert (a["state"], a["problem"], a["last_error"]) == ("failed", "not_set_up", "This kind of source is not set up on this PC."), a
        assert a["kind_info"]["verification"]["status"] == "unverified" and a["kind_info"]["verification"]["verified"] is False
    d = live_.status()
    contract.assert_ok(cl.check_status(d, config_state="ok", sources=ids))
    polled = live_.poll({sid: {} for sid in ids}).json()
    contract.assert_ok(cl.check_poll(polled, {s["id"]: len(s["channels"]) for s in d["sources"]}))
    assert {sid: a["verification"] for sid, a in polled["streams"].items()} == {"demo": "synthetic", "lines": "unverified", "lab": "unverified", "eye": "unverified", "belt": "unverified",
                                                                                "band": "unverified"}


def chk_no_leaks(make):
    """Strings planted in the settings of every real kind (an address, a port, a port name, a MAC address, a stream name), and the folders of this test, appear nowhere."""
    live_ = make(fresh("leaks"), [DEMO, *REAL])
    secrets = SECRETS + [str(live_.home), W["root"].name, live_.home.parent.name]
    answers = [live_.status()]
    answers.append({"start": live_.start("demo")})
    live_.produce("demo", 0)
    live_.produce("demo", 0.25)
    answers.append({"failed": live_.start("lab")})
    answers.append(live_.poll({"demo": {}, "lab": {}, "lines": {}}).json())
    r = live_.post("api/live/record/start", {"label": "P01"})
    assert r.status == 200, r.body
    answers.append(r.json())
    live_.produce("demo", 0.25)
    answers.append(live_.status())
    r = live_.post("api/live/record/stop")
    assert r.status == 200, r.body
    answers.append(r.json())
    sid = r.json()["session"]["id"]
    answers += [live_.get("api/live/sessions").json(), live_.get(f"api/live/sessions/{sid}").json(), live_.post(f"api/live/sessions/{sid}/rebuild").json(), live_.status()]
    for k, doc in enumerate(answers):
        problems = cl.check_no_leaks(doc, secrets=secrets)
        assert not problems, (k, problems)
        problems = cl.check_wording_of(doc)
        assert not problems, (k, problems)


def chk_record_glue(make):
    """A recorded source's rows and gaps reach the session, a source that is started again leaves a gap, the session of this program that still records is 'recording' (not
    'interrupted'), a source that is not recorded is not in the session, and the files that come out are what the viewer reads."""
    live_ = make(fresh("record"), [DEMO, SECOND])
    live_.start("demo")
    live_.produce("demo", 0)                                            # row 0: before the recording starts
    r = live_.post("api/live/record/start", {"label": "P01"})
    assert r.status == 200, r.body
    contract.assert_ok(cl.check_record_start_answer(r.json()))
    assert (r.json()["recording"]["sources"], r.json()["recording"]["label"], r.json()["recording"]["state"]) == (["demo"], "P01", "recording")
    live_.start("other")                                                # started after the recording began: it is not part of it
    live_.produce("other", 0)
    live_.produce("demo", 0.49)                                         # rows 1 .. 49 are recorded
    d = live_.poll({"demo": {}, "other": {}}).json()
    assert d["recording"]["streams"]["demo"]["rows"] == 49 and list(d["recording"]["streams"]) == ["demo"], d["recording"]
    assert [d["streams"][s]["source"]["in_recording"] for s in ("demo", "other")] == [True, False]
    listing = live_.get("api/live/sessions")
    contract.assert_ok(cl.check_sessions(listing.json()))
    assert [(s["id"], s["state"]) for s in listing.json()["sessions"]] == [(d["recording"]["id"], "recording")], "a session of this program that still records must not be 'interrupted'"
    one = live_.get(f"api/live/sessions/{d['recording']['id']}")
    contract.assert_ok(cl.check_session_answer(one.json()))
    assert one.json()["session"]["state"] == "recording"
    live_.clock.advance(1)                                              # (less than the 2 s after which a silence is a stall)
    live_.stop("demo")                                                  # a source stopped and started again inside the recording leaves a gap
    live_.clock.advance(1)
    live_.start("demo")
    live_.produce("demo", 0)
    live_.produce("demo", 0.49)                                         # run 2: 50 rows
    r = live_.post("api/live/record/stop")
    assert r.status == 200, r.body
    contract.assert_ok(cl.check_session_answer(r.json(), record_stop=True))
    s = r.json()["session"]
    assert (s["state"], s["label"], s["stopped_reason"], s["signals_state"], s["gap_count"], s["contains_simulated"], s["all_simulated"]) == ("closed", "P01", "user", "ready", 1, True, True), s
    assert [st["id"] for st in s["streams"]] == ["demo"]
    st = s["streams"][0]
    assert (st["rows"], st["gaps"], st["gap_kinds"], st["exported_rows"], st["parts"], st["stem"]) == (99, 1, {"disconnect": 1}, 100, 1, "simulated_demo"), st
    rep = r.json()["replay"]
    assert rep["ready"] and rep["sources"][0]["files"] == [{"name": "simulated_demo.csv", "group": "Imported: simulated_demo"}], rep
    after = live_.status()
    assert after["recording"] is None and after["last_session"] == s["id"], after["recording"]
    assert [x["state"] for x in live_.get("api/live/sessions").json()["sessions"]] == ["closed"]
    # the file is what the viewer reads: the importer takes it without a note, 99 rows of values and the gap row, the channels under the owner's labels
    parsed = signals.parse_signals(live_.home / "live" / "sessions" / s["id"] / "signals" / "simulated_demo.csv", "UTC")
    assert (parsed.rows, parsed.notes, parsed.stem) == (100, [], "simulated_demo"), (parsed.rows, parsed.notes)
    assert [(t.label, t.unit, t.group) for t in parsed] == [("Sine", "a.u.", "Imported: simulated_demo"), ("Ramp", "a.u.", "Imported: simulated_demo")]
    assert sum(1 for x in parsed[0].v if x != x) == 1, "the gap row is one missing value"
    again = live_.post("api/live/record/start", {})
    assert again.status == 200 and again.json()["recording"]["id"] != s["id"], again.body        # a second recording in the same second gets a name of its own


def chk_stop_closes_the_open_gap(make):
    """A recording that stops while its source is silent holds the gap of the silence (the hub is asked for it: the run itself goes on)."""
    R = live.Reading
    live_ = make(fresh("stall"), [{"id": "quiet", "kind": "simulated", "label": "Scripted", "rate_hz": 100, "channels": [{"label": "Level", "unit": "a.u.", "wave": "constant"}]}],
                 scripts={"quiet": [[R((1.0,), 0), R((2.0,), 1), R((3.0,), 2)], [R((4.0,), 3), R((5.0,), 4)]]})
    live_.start("quiet")
    live_.produce("quiet", 0)
    assert live_.post("api/live/record/start").status == 200
    live_.produce("quiet", 0.02)                                        # 2 rows are recorded (20 ms later: no gap yet, a gap needs more than 2.5 periods)
    live_.clock.advance(5)                                              # silence for 5 s (stall_s is 2 s)
    live_.runner("quiet").step()
    assert live_.runner("quiet").state == "stalled"
    s = live_.post("api/live/record/stop").json()["session"]
    st = s["streams"][0]
    assert (st["rows"], st["gap_kinds"], s["gap_count"]) == (2, {"stall": 1}, 1), st
    assert live_.runner("quiet").state == "stalled", "stopping the recording must not stop the source"


def chk_disk(make):
    """The disk is looked at: 500 MB to start (both sides of the limit), 200 MB while it runs (the recording halts itself and says so, and can be stopped)."""
    mb = 1024 * 1024
    files = LowDisk(100 * mb)
    live_ = make(fresh("disk"), [DEMO], files=files)
    live_.start("demo")
    live_.produce("demo", 0)
    r = live_.post("api/live/record/start")
    gate_ok(r, 412, "disk_low")
    assert r.json()["error"] == "The disk has only about 100 MB free. A recording needs at least 500 MB; free some space and try again.", r.json()
    files.free = 500 * mb - 1
    gate_ok(live_.post("api/live/record/start"), 412, "disk_low")
    files.free = 500 * mb
    r = live_.post("api/live/record/start")
    assert r.status == 200, r.body
    files.free = 199 * mb
    live_.produce("demo", 0.2)
    live_.clock.advance(6)                                              # the disk is looked at every 5 s
    live_.service().tick()
    rec = live_.status()["recording"]
    contract.assert_ok(cl.check_recording(rec))
    assert (rec["state"], rec["problem"]) == ("halted", "The disk has only about 199 MB free, so the recording was stopped to keep the files safe. Free some space and start again."), rec
    s = live_.post("api/live/record/stop").json()["session"]
    assert (s["state"], s["stopped_reason"], s["problem"]) == ("closed", "disk_low", rec["problem"]), s


CHECKS = {name[4:]: fn for name, fn in sorted(globals().items()) if name.startswith("chk_")}


# =====================================================================================================================
# the real routes pass every central check
# =====================================================================================================================
class Lives(unittest.TestCase):
    """A Live made by a test is closed by the test, whatever happens."""

    def make(self, *args, **kw) -> Live:
        live_ = Live(fresh("t"), *args, **kw)
        self.addCleanup(live_.close)
        return live_


class RealRoutes(unittest.TestCase):
    def test_every_central_check_passes_on_the_real_routes(self):
        for name, fn in CHECKS.items():
            with self.subTest(name):
                lives = []

                def make(*a, **k):
                    lives.append(Live(*a, **k))
                    return lives[-1]
                try:
                    fn(make)
                finally:
                    for one in lives:
                        one.close()


# =====================================================================================================================
# the feature is announced and every route exists
# =====================================================================================================================
WANT_ROUTES = {("GET", r"api/live/status"), ("POST", r"api/live/reload"), ("POST", r"api/live/poll"), ("POST", r"api/live/record/start"), ("POST", r"api/live/record/stop"),
               ("POST", r"api/live/sources/(?P<sid>[^/]{1,100})/start"), ("POST", r"api/live/sources/(?P<sid>[^/]{1,100})/stop"), ("GET", r"api/live/sessions"),
               ("GET", r"api/live/sessions/(?P<xid>[^/]{1,100})"), ("POST", r"api/live/sessions/(?P<xid>[^/]{1,100})/rebuild")}


class Announced(Lives):
    def test_the_feature_name_and_exactly_these_routes_are_registered(self):
        self.assertIn("live", routes.FEATURES)
        self.assertNotIn("live_input", routes.FEATURES)
        have = {(m, r.regex.pattern) for r in routes._ROUTES for m in r.methods if "api/live/" in r.regex.pattern}
        self.assertEqual(have, WANT_ROUTES)
        self.assertEqual(sorted(routes.methods_for("api/live/status")), ["GET", "HEAD"])
        self.assertEqual(routes.methods_for("api/live/sources/demo/start"), ("POST",))

    def test_a_wrong_method_is_a_405_with_the_allowed_ones(self):
        live_ = self.make([DEMO])

        def send(method, rel):
            if method in ("POST", "PUT"):
                return live_.call(method, rel, body=b"{}", headers={"Content-Type": "application/json", "Origin": live_.origin})
            return live_.call(method, rel)
        for method, rel, allow in (("POST", "api/live/status", "GET, HEAD"), ("PUT", "api/live/status", "GET, HEAD"), ("DELETE", "api/live/status", "GET, HEAD"),
                                   ("GET", "api/live/poll", "POST"), ("GET", "api/live/reload", "POST"), ("GET", "api/live/sources/demo/start", "POST"),
                                   ("GET", "api/live/sources/demo/stop", "POST"), ("GET", "api/live/record/start", "POST"), ("GET", "api/live/record/stop", "POST"),
                                   ("POST", "api/live/sessions", "GET, HEAD"), ("POST", "api/live/sessions/20231114-221320", "GET, HEAD"), ("GET", "api/live/sessions/20231114-221320/rebuild", "POST"),
                                   ("PUT", "api/live/poll", "POST")):
            with self.subTest((method, rel)):
                r = send(method, rel)
                self.assertEqual(r.status, 405, r.body)
                self.assertEqual(r.headers["allow"], allow)
        self.assertEqual(live_.get("api/live/nothing").status, 404)                  # an address that is no route of the feature: the ordinary 404
        self.assertEqual(live_.get("api/live/sources/demo").status, 404)

    def test_head_answers_like_get_without_a_body(self):
        live_ = self.make([DEMO])
        for rel in ("api/live/status", "api/live/sessions"):
            g, h = live_.get(rel), live_.call("HEAD", rel)
            self.assertEqual((g.status, h.status, h.body), (200, 200, b""))
            self.assertEqual(h.headers["content-length"], str(len(g.body)))

    def test_the_first_requests_that_only_look_make_nothing(self):
        live_ = self.make([DEMO])
        before = live_.made()
        for rel in ("api/live/status", "api/live/sessions"):
            self.assertEqual(live_.get(rel).status, 200)
        self.assertEqual(live_.poll({"demo": {}}).status, 200)
        self.assertEqual(live_.get("api/live/sessions/20231114-221320").status, 400)
        self.assertEqual(live_.made(), before)
        self.assertEqual(sorted(p.name for p in live_.home.iterdir()), ["live.json"])


# =====================================================================================================================
# the status: the four states of live.json, first run, a network folder, lazy and read-only
# =====================================================================================================================
BAD_SOURCE = {"id": "Bad Id", "kind": "simulated", "label": "Broken", "rate_hz": 10, "channels": [{"label": "x", "unit": "u", "wave": "sine", "frequency_hz": 1, "amplitude": 1, "offset": 0}]}


class Status(Lives):
    def test_the_four_states_of_live_json_are_calm_sentences_and_the_tab_is_told_each_one(self):
        texts = {}
        for state, kw in (("missing", {}), ("empty", {"sources": []}), ("invalid", {"raw": b"{ not json"}), ("invalid", {"raw": b'{"version": 1, "sources": [' + json.dumps(BAD_SOURCE).encode() + b"]}"}),
                          ("ok", {"sources": [DEMO, SECOND]})):
            with self.subTest((state, sorted(kw))):
                live_ = self.make(**kw)
                d = live_.status()
                contract.assert_ok(cl.check_status(d, config_state=state))
                self.assertEqual(cl.check_wording_of(d), [])
                self.assertEqual(cl.check_no_leaks(d, secrets=[str(live_.home), W["root"].name]), [])
                if state != "ok":
                    self.assertEqual((d["sources"], d["banner"]), ([], None))
                    self.assertIn("live.json", d["config"]["text"])
                    self.assertIn("switched on", d["config"]["text"])
                texts.setdefault(state, []).append(d["config"]["text"])
        self.assertEqual(len({t[0] for t in texts.values()}), 4, "missing, empty, invalid and ok have each a sentence of their own")
        self.assertEqual(texts["ok"], ["Live input lists 2 sources."])
        self.assertEqual(texts["missing"][0], "Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed. The person who set up GazeWake can add one.")

    def test_a_source_that_cannot_be_used_is_left_out_and_said_without_repeating_what_was_written(self):
        live_ = self.make([DEMO, BAD_SOURCE, SECOND])
        d = live_.status()
        contract.assert_ok(cl.check_status(d, config_state="ok", sources=["demo", "other"]))
        self.assertEqual(len(d["config"]["problems"]), 1)
        self.assertTrue(d["config"]["problems"][0].startswith("Source 2:"), d["config"]["problems"])
        self.assertNotIn("Bad Id", json.dumps(d))
        d = self.make(raw=json.dumps({"version": 1, "enabled": True, "sources": [DEMO]}).encode()).status()
        self.assertTrue(any("features.txt" in p for p in d["config"]["problems"]), d["config"]["problems"])           # the switch is features.txt, not live.json

    def test_the_sources_come_in_the_order_of_the_file_and_none_has_run(self):
        live_ = self.make([DEMO, *REAL, SECOND])
        d = live_.status()
        self.assertEqual([s["id"] for s in d["sources"]], ["demo", "lines", "lab", "eye", "belt", "band", "other"])
        self.assertEqual([(s["state"], s["run"], s["running"], s["in_recording"]) for s in d["sources"]], [("idle", 0, False, False)] * 7)
        self.assertEqual([s["label"] for s in d["sources"]][:3], ["Made-up wave", "Numbers over the network", "Streaming input"])         # labels come from live.json
        self.assertEqual({s["id"]: [c["label"] for c in s["channels"]] for s in d["sources"]}["lab"], ["One", "Two"])

    def test_live_json_is_only_read_never_written_and_nothing_else_is_made_beside_it(self):
        live_ = self.make([DEMO, SECOND])
        path = live_.home / "live.json"
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        live_.status()
        live_.start("demo")
        live_.produce("demo", 0)
        live_.post("api/live/record/start", {"label": "P1"})
        live_.produce("demo", 0.2)
        live_.post("api/live/record/stop")
        live_.stop("demo")
        self.assertEqual(live_.post("api/live/reload").status, 200)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
        self.assertEqual(sorted(p.name for p in live_.home.iterdir()), ["live", "live.json"])
        self.assertEqual([p.name for p in (live_.home / "live").iterdir()], ["sessions"])

    def test_the_config_is_read_on_the_first_request_and_once_not_when_the_service_is_made_and_not_at_import(self):
        real = live.read_config
        with mock.patch.object(live, "read_config", side_effect=real) as spy:
            live_ = self.make([DEMO])
            self.assertEqual(spy.call_count, 0, "live.json was read before the first request")
            for _ in range(3):
                live_.status()
            live_.poll({"demo": {}})
            live_.get("api/live/sessions")
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(live_.post("api/live/reload").status, 200)
            live_.status()
            self.assertEqual(spy.call_count, 2, "a reload reads the file again, nothing else does")

    def test_a_first_run_where_the_home_folder_does_not_exist_yet_makes_nothing_and_says_so_calmly(self):
        live_ = self.make(make_home=False)
        before = live_.made()
        d = live_.status()
        contract.assert_ok(cl.check_status(d, config_state="missing"))
        contract.assert_ok(cl.check_sessions(live_.get("api/live/sessions").json()))
        self.assertEqual(live_.get("api/live/sessions").json()["sessions"], [])
        gate_ok(live_.poll({"demo": {}}), 400, "source_unknown")
        gate_ok(live_.post("api/live/sources/demo/start"), 400, "source_unknown")
        gate_ok(live_.post("api/live/record/start"), 409, "no_running_source")
        gate_ok(live_.post("api/live/record/stop"), 409, "not_recording")
        gate_ok(live_.get("api/live/sessions/20231114-221320"), 400, "unknown_session")
        gate_ok(live_.post("api/live/sessions/20231114-221320/rebuild"), 400, "unknown_session")
        self.assertEqual(live_.post("api/live/reload").status, 200)
        self.assertFalse(live_.home.exists(), "the home folder was made by a request that only looked")
        self.assertEqual(live_.made(), before)

    def test_the_first_recording_makes_the_folders_it_needs_below_the_home_folder_and_nothing_elsewhere(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        self.assertEqual(sorted(live_.tree(live_.home)), ["live.json"])
        before = set(live_.made())
        r = live_.post("api/live/record/start")
        self.assertEqual(r.status, 200, r.body)
        sid = r.json()["recording"]["id"]
        self.assertTrue((live_.home / "live" / "sessions" / sid / "session.json").is_file())
        new = set(live_.made()) - before
        self.assertTrue(new and all(k.startswith("home/live") for k in new), f"something was made outside the live folder: {sorted(new)[:5]}")
        live_.post("api/live/record/stop")
        self.assertEqual({k for k in set(live_.made()) - before if not k.startswith("home/live")}, set())

    def test_a_folder_on_a_network_is_never_contacted_and_the_tab_hears_that_nothing_is_listed(self):
        import builtins
        live_ = self.make([DEMO])
        unc = "\\\\gazewake-test.invalid\\share\\home"
        seen: list = []

        def watch(real):
            def wrapper(path, *args, **kwargs):
                try:
                    text = os.fsdecode(os.fspath(path))
                except (TypeError, ValueError):
                    text = ""
                if text.startswith(("\\\\", "//")):
                    seen.append(text)
                    raise OSError("the test refuses to contact a network path")
                return real(path, *args, **kwargs)
            return wrapper
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, {"GAZEWAKE_HOME": unc}))
            for owner, name in ((builtins, "open"), (os, "stat"), (os, "lstat"), (os, "mkdir"), (os, "makedirs"), (os, "scandir"), (os, "listdir")):
                stack.enter_context(mock.patch.object(owner, name, watch(getattr(owner, name))))
            d = live_.status()
            sessions = live_.get("api/live/sessions")
            one = live_.get("api/live/sessions/20231114-221320")
            rebuilt = live_.post("api/live/sessions/20231114-221320/rebuild")
            started = live_.post("api/live/sources/demo/start")
            polled = live_.poll({"demo": {}})
            recorded = live_.post("api/live/record/start")
        self.assertEqual(seen, [], "a path on a network was handed to the file system")
        contract.assert_ok(cl.check_status(d, config_state="invalid"))
        self.assertEqual((d["sources"], d["config"]["problems"]), ([], ["GazeWake could not find its own folder, so live input has nothing to read and nowhere to save."]))
        self.assertEqual(sessions.json(), {"version": 1, "sessions": [], "total": 0, "notes": ["GazeWake could not find its own folder, so no live sessions are listed."]})
        gate_ok(one, 412, "home_invalid")
        gate_ok(rebuilt, 412, "home_invalid")
        gate_ok(started, 400, "source_unknown")
        gate_ok(polled, 400, "source_unknown")
        gate_ok(recorded, 409, "no_running_source")
        for r in (d, sessions.json(), one.json()):
            self.assertEqual(cl.check_no_leaks(r, secrets=["gazewake-test.invalid", "share"]), [])

    def test_a_missing_localappdata_is_the_same_calm_state(self):
        live_ = self.make([DEMO])
        env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_HOME", "LOCALAPPDATA")}
        with mock.patch.dict(os.environ, env, clear=True):
            d = live_.status()
        contract.assert_ok(cl.check_status(d, config_state="invalid"))
        self.assertEqual(d["config"]["problems"], ["GazeWake could not find its own folder, so live input has nothing to read and nowhere to save."])

    def test_a_second_home_folder_has_a_service_of_its_own(self):
        a = self.make([DEMO])
        other_home = a.base / "other home"
        other_home.mkdir()
        (other_home / "live.json").write_text(json.dumps({"version": 1, "sources": [SECOND]}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(other_home)}):
            self.assertEqual([s["id"] for s in a.status()["sources"]], ["other"])
        self.assertEqual([s["id"] for s in a.status()["sources"]], ["demo"])

    def test_the_limits_and_the_replay_limit_are_the_ones_of_the_program(self):
        self.assertEqual(api_live.SHIFT_LIMIT_S, alignment.MAX_SHIFT_S)
        self.assertEqual(api_live.LIMITS["flag_bits"], {"repaired": live.FLAG_REPAIRED, "duplicate": live.FLAG_DUPLICATE, "late": live.FLAG_LATE, "nonfinite": live.FLAG_NONFINITE})
        self.assertEqual((api_live.LIMITS["poll_max"], api_live.LIMITS["max_sources"], api_live.LIMITS["disk_start_mb"], api_live.LIMITS["disk_stop_mb"]),
                         (live.POLL_MAX, live.MAX_SOURCES, live.DISK_MIN_START_MB, live.DISK_STOP_MB))
        self.assertEqual(self.make([DEMO]).status()["limits"], cl.LIMITS)


# =====================================================================================================================
# honesty: the guard
# =====================================================================================================================
class Honesty(Lives):
    def test_no_kind_but_the_made_up_one_is_marked_verified_and_no_kind_is_called_checked(self):
        for kind in live.KINDS:
            with self.subTest(kind):
                v = live.verification(kind)
                self.assertEqual((v["status"], v["verified"]), ("synthetic", True) if kind == "simulated" else ("unverified", False))
                self.assertIs(live.VERIFIED[kind], kind == "simulated")
        self.assertEqual(sorted(live.VERIFIED), sorted(live.KINDS))
        self.assertEqual(live.STATUSES, ("synthetic", "unverified"))

    def test_the_guard_of_the_contract_finds_a_table_that_was_flipped(self):
        live_ = self.make([DEMO, *REAL])
        ids = ["demo", "lines", "lab", "eye", "belt", "band"]
        self.assertEqual(cl.check_status(live_.status(), sources=ids), [])
        with mock.patch.dict(live.VERIFIED, {"serial": True}):                                             # what a careless edit of the table would do
            problems = cl.check_status(live_.status(), sources=ids)
        expect_problem(self, problems, "must not be marked verified")
        d = live_.status()
        for label, change in (("a real kind 'synthetic'", lambda s: s["kind_info"]["verification"].update(status="synthetic")),
                              ("a real kind 'checked'", lambda s: s["kind_info"]["verification"].update(status="checked")),
                              ("the made-up kind 'unverified'", lambda s: s["kind_info"]["verification"].update(status="unverified")),
                              ("a real kind verified", lambda s: s["kind_info"]["verification"].update(verified=True))):
            with self.subTest(label):
                bad = copy.deepcopy(d)
                change(bad["sources"][0 if "made-up" in label else 3])
                self.assertTrue(cl.check_status(bad, sources=ids), label)
        no_banner = copy.deepcopy(d)
        no_banner["banner"] = None
        expect_problem(self, cl.check_status(no_banner), "banner")

    def test_every_sentence_the_module_holds_is_plain_and_names_no_device_or_product(self):
        texts = [getattr(api_live, n) for n in dir(api_live) if n.endswith("_TEXT") and isinstance(getattr(api_live, n), str)] + [api_live.NO_HOME_HEADLINE]
        self.assertGreaterEqual(len(texts), 15)
        self.assertEqual(contract.check_banned_words(texts), [])
        self.assertEqual(contract.check_hedged(texts), [])
        for t in texts:
            self.assertEqual(cl.check_no_leaks({"t": t}), [], t)
            self.assertTrue(t.endswith("."), t)
        import re
        for product in ("neon", "pupil", "lsl", "polar", "garmin", "empatica", "arduino", "shimmer", "bluetooth le"):
            self.assertFalse([t for t in texts if re.search(r"\b" + product + r"\b", t, re.IGNORECASE)], product)


# =====================================================================================================================
# the sources
# =====================================================================================================================
class Sources(Lives):
    def test_start_and_stop_change_the_state_and_say_so_in_every_answer(self):
        live_ = self.make([DEMO, SECOND])
        r = live_.post("api/live/sources/demo/start")
        self.assertEqual(r.status, 200)
        contract.assert_ok(cl.check_source_answer(r.json(), "demo"))
        s = r.json()["source"]
        self.assertEqual((s["state"], s["run"], s["running"], s["state_text"]), ("connecting", 1, True, "Connecting to the source."))
        live_.produce("demo", 0)
        s = live_.status()["sources"][0]
        self.assertEqual((s["state"], s["counters"]["rows"], s["next_seq"]), ("receiving", 1, 1))
        self.assertEqual(live_.status()["sources"][1]["state"], "idle")
        r = live_.post("api/live/sources/demo/stop")
        contract.assert_ok(cl.check_source_answer(r.json(), "demo"))
        self.assertEqual((r.status, r.json()["source"]["state"], r.json()["source"]["running"]), (200, "stopped", False))
        again = live_.post("api/live/sources/demo/stop")
        self.assertEqual((again.status, again.json()["source"]["state"]), (200, "stopped"))                  # nothing to do is not a refusal
        never = live_.post("api/live/sources/other/stop")
        self.assertEqual((never.status, never.json()["source"]["state"], never.json()["source"]["run"]), (200, "idle", 0))
        again = live_.post("api/live/sources/demo/start")
        self.assertEqual((again.status, again.json()["source"]["run"]), (200, 2))

    def test_a_kind_that_is_not_set_up_is_a_failed_source_not_an_error(self):
        live_ = self.make([DEMO, *REAL])
        for sid in ("lab", "eye", "belt", "band"):
            r = live_.post(f"api/live/sources/{sid}/start")
            self.assertEqual(r.status, 200, r.body)
            s = r.json()["source"]
            self.assertEqual((s["state"], s["problem"], s["running"]), ("failed", "not_set_up", False))
            self.assertEqual(s["state_text"], "This source could not be started, or it can no longer go on.")
            self.assertEqual(live_.post(f"api/live/sources/{sid}/start").status, 200, "a source that failed to start can be started again")

    def test_a_source_that_does_not_let_go_is_a_409_with_its_own_sentence(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        with mock.patch.object(live_hub.Hub, "stop", return_value=False):
            r = live_.post("api/live/sources/demo/stop")
        gate_ok(r, 409, "source_busy")
        self.assertEqual(r.json()["error"], "The source has not stopped yet. It stops as soon as the device lets go.")

    def test_a_hub_that_was_shut_down_refuses_a_start_with_a_409(self):
        live_ = self.make([DEMO])
        live_.status()
        live_.service().hub.close()
        gate_ok(live_.post("api/live/sources/demo/start"), 409, "hub_closed")

    def test_a_started_source_in_a_thread_free_harness_is_stopped_with_the_service(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        runner = live_.runner("demo")
        live_.mod.close_all()
        self.assertEqual((runner.state, runner.done), ("stopped", True))


# =====================================================================================================================
# the poll: hostile bodies
# =====================================================================================================================
def poll_body(**streams_kw):
    return json.dumps(streams_kw).encode("utf-8")


BAD_POLLS = [
    ("an array", b"[]", "bad_request"), ("null", b"null", "bad_request"), ("a number", b"7", "bad_request"), ("a text", b'"x"', "bad_request"),
    ("no streams", b"{}", "bad_poll"), ("streams as a list", b'{"streams": []}', "bad_poll"), ("streams null", b'{"streams": null}', "bad_poll"),
    ("a field of its own", b'{"streams": {}, "extra": 1}', "bad_poll"), ("a stream that is null", b'{"streams": {"demo": null}}', "bad_poll"),
    ("a stream that is a list", b'{"streams": {"demo": []}}', "bad_poll"), ("a field of a stream", b'{"streams": {"demo": {"extra": 1}}}', "bad_poll"),
    ("a negative cursor", b'{"streams": {"demo": {"cursor": -1}}}', "cursor_invalid"), ("a cursor with a fraction", b'{"streams": {"demo": {"cursor": 1.5}}}', "cursor_invalid"),
    ("a cursor written as a float", b'{"streams": {"demo": {"cursor": 1.0}}}', "cursor_invalid"), ("a text cursor", b'{"streams": {"demo": {"cursor": "1"}}}', "cursor_invalid"),
    ("a true cursor", b'{"streams": {"demo": {"cursor": true}}}', "cursor_invalid"), ("a null cursor", b'{"streams": {"demo": {"cursor": null}}}', "cursor_invalid"),
    ("a cursor of 1e400", b'{"streams": {"demo": {"cursor": 1e400}}}', "cursor_invalid"), ("a cursor of -1e400", b'{"streams": {"demo": {"cursor": -1e400}}}', "cursor_invalid"),
    ("a cursor beyond 2**53", b'{"streams": {"demo": {"cursor": ' + str(2 ** 53 + 1).encode() + b"}}}", "cursor_invalid"),
    ("a cursor of 10**30", b'{"streams": {"demo": {"cursor": ' + b"1" + b"0" * 30 + b"}}}", "cursor_invalid"),
    ("a negative gaps cursor", b'{"streams": {"demo": {"gaps": -1}}}', "cursor_invalid"), ("a float gaps cursor", b'{"streams": {"demo": {"gaps": 0.5}}}', "cursor_invalid"),
    ("a negative run", b'{"streams": {"demo": {"run": -1}}}', "cursor_invalid"), ("a float run", b'{"streams": {"demo": {"run": 1.5}}}', "cursor_invalid"),
    ("a text run", b'{"streams": {"demo": {"run": "1"}}}', "cursor_invalid"), ("a true run", b'{"streams": {"demo": {"run": true}}}', "cursor_invalid"),
    ("max of zero", b'{"streams": {}, "max": 0}', "bad_max"), ("a negative max", b'{"streams": {}, "max": -5}', "bad_max"), ("max above the limit", b'{"streams": {}, "max": 2001}', "bad_max"),
    ("a float max", b'{"streams": {}, "max": 5.0}', "bad_max"), ("a text max", b'{"streams": {}, "max": "5"}', "bad_max"), ("a true max", b'{"streams": {}, "max": true}', "bad_max"),
    ("a null max", b'{"streams": {}, "max": null}', "bad_max"), ("max of 1e400", b'{"streams": {}, "max": 1e400}', "bad_max"),
    ("a lone surrogate for an id", b'{"streams": {"\\ud800": {}}}', "source_unknown"), ("an empty id", b'{"streams": {"": {}}}', "source_unknown"),
    ("an id of another case", b'{"streams": {"DEMO": {}}}', "source_unknown"), ("an id that is a path", b'{"streams": {"..\\\\x": {}}}', "source_unknown"),
    ("one unknown id among known ones", b'{"streams": {"demo": {}, "nothere": {}}}', "source_unknown"),
    ("nine streams", json.dumps({"streams": {f"s{i}": {} for i in range(9)}}).encode(), "too_many_streams"),
    ("a number of 5,000 digits", b'{"streams": {"demo": {"cursor": ' + b"9" * 5000 + b"}}}", None), ("nesting 100,000 deep", b"[" * 100_000, None), ("a body that is cut off", b'{"streams": {"demo"', None),
    ("a NaN", b'{"streams": {"demo": {"cursor": NaN}}}', None), ("an Infinity", b'{"streams": {"demo": {"cursor": Infinity}}}', None), ("bytes that are no UTF-8", b'{"streams": {"\xff": {}}}', None),
]


class Sentences(Lives):
    """What every refusal SAYS is pinned word for word (a change of wording is a deliberate edit of this table), and every sentence of the module is used by some answer."""

    TABLE = (
        ("bad_request", 400, "The request does not have the shape GazeWake expects. Reload the page and try again."),
        ("bad_poll", 400, "The request for new values does not have the shape GazeWake expects. Reload the page and try again."),
        ("cursor_invalid", 400, "A place to read from, and the number of a run, must be whole numbers of zero or more."),
        ("bad_max", 400, "The number of rows asked for must be a whole number from 1 to 2,000."),
        ("too_many_streams", 400, "One request can ask for at most 8 sources."),
        ("bad_sources", 400, "The sources of a recording must be a list of the ids written in live.json."),
        ("source_unknown", 400, "That source is not in live.json."),
        ("no_running_source", 409, "Start at least one source before you record."),
        ("source_not_running", 409, "A recording can only include sources that are running. Start the source first."),
        ("recording_running", 409, "A recording is already running. Stop it first."),
        ("not_recording", 409, "No live recording is running."),
        ("busy", 409, "A source or a recording is still running. Stop it first, then ask GazeWake to read live.json again."),
        ("rebuild_running", 409, "This session is being rebuilt right now. Try again in a moment."),
        ("source_busy", 409, "The source has not stopped yet. It stops as soon as the device lets go."),
        ("bad_session_id", 400, "That is not the name of a live session. Choose one from the list."),
        ("unknown_session", 400, "GazeWake has no live session like that. Choose one from the list."),
    )

    def requests(self, live_):
        yield "bad_request", live_.post("api/live/poll", raw=b"[]")
        yield "bad_poll", live_.post("api/live/poll", raw=b"{}")
        yield "cursor_invalid", live_.post("api/live/poll", {"streams": {"demo": {"cursor": -1}}})
        yield "bad_max", live_.post("api/live/poll", {"streams": {}, "max": 0})
        yield "too_many_streams", live_.post("api/live/poll", {"streams": {f"s{i}": {} for i in range(9)}})
        yield "bad_sources", live_.post("api/live/record/start", {"sources": "demo"})
        yield "source_unknown", live_.post("api/live/sources/nothere/start")
        yield "no_running_source", live_.post("api/live/record/start")
        yield "not_recording", live_.post("api/live/record/stop")
        yield "bad_session_id", live_.get("api/live/sessions/nothere")
        yield "unknown_session", live_.get("api/live/sessions/20200101-000000")
        live_.start("demo")
        live_.produce("demo", 0)
        yield "source_not_running", live_.post("api/live/record/start", {"sources": ["other"]})
        live_.post("api/live/record/start")
        yield "recording_running", live_.post("api/live/record/start")
        yield "busy", live_.post("api/live/reload")
        sid = live_.status()["recording"]["id"]
        live_.post("api/live/record/stop")
        live_.service().rebuilding.add(sid)
        yield "rebuild_running", live_.post(f"api/live/sessions/{sid}/rebuild")
        live_.service().rebuilding.discard(sid)
        with mock.patch.object(live_hub.Hub, "stop", return_value=False):
            yield "source_busy", live_.post("api/live/sources/demo/stop")

    def test_every_refusal_says_exactly_what_the_table_says(self):
        live_ = self.make([DEMO, SECOND])
        seen = {}
        for code, r in self.requests(live_):
            status, sentence = next((s, t) for c, s, t in self.TABLE if c == code)
            gate_ok(r, status, code)
            self.assertEqual(r.json()["error"], sentence, code)
            seen[code] = sentence
        self.assertEqual(sorted(seen), sorted(c for c, _, _ in self.TABLE), "every row of the table was asked for")

    def test_every_sentence_constant_of_the_module_is_in_the_table_or_pinned_here(self):
        elsewhere = {"NO_HOME_TEXT": "GazeWake could not find its own folder, so live input has nothing to read and nowhere to save.",
                     "NO_HOME_HEADLINE": "Live input is switched on, but GazeWake could not find its own folder, so no sources are listed.",
                     "NOT_READABLE_TEXT": "The saved live sessions cannot be read (no permission, or the drive is not there).",
                     "MAYBE_RUNNING_TEXT": "This session may still be recording in another GazeWake window, so the rebuilt files may not be complete.",
                     "NO_FILES_TEXT": "This session has no files for the viewer yet. If it was interrupted, use Rebuild.",
                     "HOME_NOTE_TEXT": "GazeWake could not find its own folder, so no live sessions are listed.",
                     "REPLAY_HOW_TEXT": ("To look at a session in the viewer, close GazeWake and start it again with the option --signals pointing at one of these files "
                                         "(the person who set up GazeWake knows how). Then move the track into place in the Alignment tab, by up to 3,600 seconds.")}
        mine = {n: getattr(api_live, n) for n in dir(api_live) if (n.endswith("_TEXT") or n.endswith("_HEADLINE")) and isinstance(getattr(api_live, n), str)}
        pinned = {t for _, _, t in self.TABLE} | set(elsewhere.values())
        self.assertEqual(sorted(set(mine.values()) - pinned), [], "a sentence of the module that no test pins")
        for name, text in elsewhere.items():
            self.assertEqual(mine[name], text, name)


class Poll(Lives):
    def test_a_poll_says_how_many_gaps_were_overwritten_before_the_page_asked(self):
        """A ring of 3 gaps and 5 gaps made (each batch skips one number): a page that asks from 0 has lost the two oldest, and the answer says exactly that (seq0 2, dropped_before 2)."""
        R = live.Reading
        script = [[R((float(i),), seq)] for i, seq in enumerate((0, 2, 4, 6, 8, 10))]
        source = {"id": "flaky", "kind": "simulated", "label": "Scripted", "rate_hz": 100, "channels": [{"label": "Level", "unit": "a.u.", "wave": "constant"}]}
        with mock.patch.object(live_hub, "GAP_RING", 3):
            live_ = self.make([source], scripts={"flaky": script})
            live_.start("flaky")
            for _ in range(6):
                live_.produce("flaky", 0)
        g = live_.poll({"flaky": {}}).json()["streams"]["flaky"]["gaps"]
        self.assertEqual((g["seq0"], g["next"], g["dropped_before"], g["reset"], len(g["items"])), (2, 5, 2, False, 3))
        self.assertEqual([i["missing"] for i in g["items"]], [1, 1, 1])
        g = live_.poll({"flaky": {"gaps": 3}}).json()["streams"]["flaky"]["gaps"]
        self.assertEqual((g["seq0"], g["next"], g["dropped_before"], len(g["items"])), (3, 5, 0, 2), "a page that is up to date has lost nothing")

    def test_a_request_may_ask_for_eight_sources_and_a_label_may_have_sixty_characters(self):
        many = [{**SECOND, "id": f"s{i}", "label": f"Wave {i}"} for i in range(8)]
        live_ = self.make(many)
        self.assertEqual(len(live_.status()["sources"]), 8)
        r = live_.poll({f"s{i}": {} for i in range(8)})
        self.assertEqual((r.status, sorted(r.json()["streams"])), (200, sorted(f"s{i}" for i in range(8))))
        live_.start("s0")
        live_.produce("s0", 0)
        r = live_.post("api/live/record/start", {"label": "x" * 60})
        self.assertEqual((r.status, len(r.json()["recording"]["label"])), (200, 60))
        live_.post("api/live/record/stop")

    def test_hostile_bodies_are_a_plain_400_with_a_code_never_a_500_and_change_nothing(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        before = live_.status()
        for label, body, code in BAD_POLLS:
            with self.subTest(label):
                r = live_.post("api/live/poll", raw=body)
                self.assertEqual(r.status, 400, (label, r.status, r.body[:200]))
                if code:
                    gate_ok(r, 400, code)
                self.assertTrue(r.json()["error"])
        self.assertEqual(live_.status(), before, "a refused poll changed the state")
        self.assertEqual(live_.poll({"demo": {}}).status, 200, "the service is still there")

    def test_the_answers_are_valid_json_for_a_value_the_source_cannot_make_into_a_number(self):
        R = live.Reading
        live_ = self.make([{"id": "odd", "kind": "simulated", "label": "Odd", "rate_hz": 100, "channels": [{"label": "A", "unit": "u", "wave": "constant"}, {"label": "B", "unit": "u", "wave": "constant"}]}],
                          scripts={"odd": [[R((float("inf"), 1.0), 0), R((float("-inf"), float("nan")), 1), R((1e308, -1e308), 2)]]})
        live_.start("odd")
        live_.produce("odd", 0)
        r = live_.poll({"odd": {}})
        self.assertEqual(r.status, 200, r.body[:200])
        self.assertNotIn(b"NaN", r.body)
        self.assertNotIn(b"Infinity", r.body)
        self.assertEqual(r.json()["streams"]["odd"]["v"], [[None, None, 1e308], [1.0, None, -1e308]])
        self.assertEqual(r.json()["streams"]["odd"]["flags"], [9, 9, 0])                          # repaired + not a number, repaired + not a number, a plain row

    def test_the_tab_can_ask_for_a_hundred_polls_in_a_row_and_the_ring_does_not_grow(self):
        live_ = self.make([DEMO], hub={"ring_capacity": 30})
        live_.start("demo")
        live_.produce("demo", 0)
        cursor, total = 0, 1
        for i in range(100):
            live_.produce("demo", 0.05)
            total += 5
            a = live_.poll({"demo": {"cursor": cursor}}).json()["streams"]["demo"]
            self.assertEqual((a["seq0"], a["dropped_before"], a["n"], a["next"]), (cursor, 0, total - cursor, total), i)
            cursor = a["next"]
        self.assertEqual(live_.status()["sources"][0]["capacity"], 30)

    def test_a_poll_of_a_source_whose_run_ended_still_answers_with_that_run(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        live_.produce("demo", 0.19)
        live_.stop("demo")
        a = live_.poll({"demo": {"run": 1, "cursor": 5}}).json()["streams"]["demo"]
        self.assertEqual((a["run"], a["reset"], a["n"], a["next"], a["source"]["state"]), (1, False, 15, 20, "stopped"))
        rows_of(a, 5, 20)


# =====================================================================================================================
# the recording
# =====================================================================================================================
class Recording(Lives):
    def test_a_recording_can_be_stopped_after_every_source_has_stopped_and_a_new_one_has_a_session_of_its_own(self):
        live_ = self.make([DEMO, SECOND])
        live_.start("demo")
        live_.start("other")
        live_.produce("demo", 0)
        live_.produce("other", 0)
        r = live_.post("api/live/record/start", {"label": "both"})
        self.assertEqual((r.status, r.json()["recording"]["sources"]), (200, ["demo", "other"]))
        live_.produce("demo", 0.1)
        live_.produce("other", 0)                                       # (the clock is one for all: the line above moved it)
        live_.stop("demo")
        live_.stop("other")
        s = live_.post("api/live/record/stop").json()["session"]
        self.assertEqual((s["state"], s["stopped_reason"], [(x["id"], x["rows"]) for x in s["streams"]]), ("closed", "user", [("demo", 10), ("other", 10)]))
        self.assertEqual([x["stem"] for x in s["streams"]], ["simulated_demo", "simulated_other"])
        live_.clock.advance(1)
        live_.start("demo")
        live_.produce("demo", 0)
        r = live_.post("api/live/record/start", {"sources": ["demo"]})
        self.assertEqual(r.status, 200, r.body)
        live_.post("api/live/record/stop")
        ids = [x["id"] for x in live_.get("api/live/sessions").json()["sessions"]]
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids, sorted(ids, reverse=True), "the newest first")

    def test_the_label_is_only_a_label_it_is_in_no_file_name_and_a_hostile_one_is_a_400_never_a_500(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        for what, raw in (("a lone surrogate", rb'{"label": "\ud800"}'), ("a control character", rb'{"label": "a\u0000b"}'), ("61 characters", json.dumps({"label": "x" * 61}).encode()),
                          ("a line break", rb'{"label": "line\nbreak"}'), ("a number", b'{"label": 5}'), ("null", b'{"label": null}'), ("a list", b'{"label": ["a"]}'),
                          ("a line separator", rb'{"label": "a\u2028b"}')):
            with self.subTest(what):
                gate_ok(live_.post("api/live/record/start", raw=raw), 400, "bad_label")
        self.assertIsNone(live_.status()["recording"])
        self.assertFalse((live_.home / "live").exists(), "a refused label made a folder")
        r = live_.post("api/live/record/start", {"label": "../../x"})
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(r.json()["recording"]["label"], "../../x")
        self.assertEqual([p.name for p in (live_.home / "live" / "sessions").iterdir()], [r.json()["recording"]["id"]])
        self.assertFalse((live_.base / "x").exists() or (live_.base.parent / "x").exists() or (live_.home / "x").exists())
        live_.post("api/live/record/stop")

    def test_a_recording_that_was_closed_a_moment_ago_is_not_shown_as_running(self):
        """The recorder has finished and the service has not yet let go of it (a poll that comes in between): the answer holds no recording, and the stop that follows still works."""
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        sid = live_.post("api/live/record/start").json()["recording"]["id"]
        live_.produce("demo", 0.1)
        live_.service().rec.stop("user")                                # (what record/stop does first)
        d = live_.status()
        contract.assert_ok(cl.check_status(d))
        self.assertIsNone(d["recording"])
        self.assertIsNone(live_.poll({"demo": {}}).json()["recording"])
        r = live_.post("api/live/record/stop")
        self.assertEqual((r.status, r.json()["session"]["id"], r.json()["session"]["state"]), (200, sid, "closed"))
        self.assertEqual(live_.status()["last_session"], sid)

    def test_a_recording_of_made_up_data_is_labelled_so_in_the_summary_and_the_banner_is_there(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        live_.post("api/live/record/start")
        live_.produce("demo", 0.1)
        s = live_.post("api/live/record/stop").json()["session"]
        self.assertEqual((s["contains_simulated"], s["all_simulated"], s["streams"][0]["verification"]["status"], s["streams"][0]["simulated"]), (True, True, "synthetic", True))
        self.assertIn("made-up", s["banner"])
        self.assertIn("not yet tested with a real device", s["banner"])


# =====================================================================================================================
# sessions: a crash, a rebuild, the replay information
# =====================================================================================================================
class Sessions(Lives):
    ROWS = 49

    def image_of_a_recording_that_was_cut_off(self):
        """(session id, the folder `live` as a power cut would leave it): a source recorded for a moment, the rows written (one tick later than a second), the program not closed."""
        a = self.make([DEMO])
        a.start("demo")
        a.produce("demo", 0)
        sid = a.post("api/live/record/start", {"label": "P01"}).json()["recording"]["id"]
        a.produce("demo", 0.49)                                         # rows 1 .. 49
        a.clock.advance(2)
        a.service().tick()                                              # more than a second later: what waited is written
        image = a.base / "image"
        shutil.copytree(a.home / "live", image)
        return sid, image, a

    def other_pc(self, image: Path, name: str = "after") -> Live:
        b = Live(fresh(name), [DEMO])
        self.addCleanup(b.close)
        shutil.copytree(image, b.home / "live")
        return b

    def test_a_session_that_a_power_cut_left_is_interrupted_and_the_rebuild_gives_exactly_the_complete_lines(self):
        sid, image, a = self.image_of_a_recording_that_was_cut_off()
        raw = image / "sessions" / sid / "streams" / "simulated_demo.raw.csv"
        self.assertEqual(raw.read_bytes().count(b"\n") - 1, self.ROWS, "the rows were written")
        raw.write_bytes(raw.read_bytes()[:-7])                          # the last line cut in the middle
        b = self.other_pc(image)
        listing = b.get("api/live/sessions")
        contract.assert_ok(cl.check_sessions(listing.json()))
        s = listing.json()["sessions"][0]
        self.assertEqual((s["id"], s["state"], s["maybe_running"], s["signals_state"], s["label"]), (sid, "interrupted", True, "none", "P01"))
        self.assertEqual(s["stopped_reason"], None)
        r = b.post(f"api/live/sessions/{sid}/rebuild")
        self.assertEqual(r.status, 200, r.body)
        contract.assert_ok(cl.check_session_answer(r.json(), rebuild=True))
        s = r.json()["session"]
        self.assertEqual((s["state"], s["recovered"], s["rebuilds"], s["signals_state"], s["streams"][0]["rows"], s["streams"][0]["exported_rows"]), ("closed", True, 1, "ready", self.ROWS - 1, self.ROWS - 1))
        self.assertEqual(r.json()["warnings"], ["This session may still be recording in another GazeWake window, so the rebuilt files may not be complete."])
        self.assertEqual(r.json()["replay"]["sources"][0]["files"], [{"name": "simulated_demo.csv", "group": "Imported: simulated_demo"}])
        file = b.home / "live" / "sessions" / sid / "signals" / "simulated_demo.csv"
        parsed = signals.parse_signals(file, "UTC")
        self.assertEqual((parsed.rows, parsed.notes), (self.ROWS - 1, []))
        first = hashlib.sha256(file.read_bytes()).hexdigest()
        again = b.post(f"api/live/sessions/{sid}/rebuild")
        self.assertEqual((again.status, again.json()["session"]["rebuilds"], again.json()["warnings"]), (200, 2, []))
        self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), first, "a second rebuild gives the same file")
        self.assertEqual(b.get("api/live/sessions").json()["sessions"][0]["state"], "closed")

    def test_the_warning_about_another_window_is_there_for_30_seconds_and_gone_after(self):
        sid, image, a = self.image_of_a_recording_that_was_cut_off()
        for age, warned in ((0, True), (29, True), (30, True), (31, False), (3600, False)):
            with self.subTest(age):
                b = self.other_pc(image, "age")
                b.clock.advance(age)
                s = b.get("api/live/sessions").json()["sessions"][0]
                self.assertEqual((s["state"], s["maybe_running"]), ("interrupted", warned))
                r = b.post(f"api/live/sessions/{sid}/rebuild")
                self.assertEqual((r.status, bool(r.json()["warnings"])), (200, warned))

    def test_the_session_that_this_program_is_recording_cannot_be_rebuilt_and_two_rebuilds_at_once_are_refused(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        sid = live_.post("api/live/record/start").json()["recording"]["id"]
        gate_ok(live_.post(f"api/live/sessions/{sid}/rebuild"), 409, "session_active")
        live_.produce("demo", 0.1)
        live_.post("api/live/record/stop")
        svc = live_.service()
        svc.rebuilding.add(sid)                                         # a rebuild of this session is going on
        gate_ok(live_.post(f"api/live/sessions/{sid}/rebuild"), 409, "rebuild_running")
        svc.rebuilding.discard(sid)
        r = live_.post(f"api/live/sessions/{sid}/rebuild")
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(svc.rebuilding, set(), "the rebuild was not forgotten when it was over")

    def test_a_damaged_summary_is_listed_as_damaged_and_cannot_be_rebuilt(self):
        sid, image, a = self.image_of_a_recording_that_was_cut_off()
        (image / "sessions" / sid / "session.json").write_bytes(b"not json at all")
        b = self.other_pc(image)
        d = b.get("api/live/sessions").json()
        contract.assert_ok(cl.check_sessions(d))
        self.assertEqual([(s["id"], s["state"]) for s in d["sessions"]], [(sid, "damaged")])
        one = b.get(f"api/live/sessions/{sid}")
        contract.assert_ok(cl.check_session_answer(one.json()))
        self.assertEqual((one.json()["session"]["state"], one.json()["replay"]["ready"]), ("damaged", False))
        gate_ok(b.post(f"api/live/sessions/{sid}/rebuild"), 409, "session_damaged")

    def test_a_session_folder_that_is_not_a_session_is_not_listed_and_a_name_with_dots_is_a_400(self):
        live_ = self.make([DEMO])
        (live_.home / "live" / "sessions" / "notes").mkdir(parents=True)
        (live_.home / "live" / "sessions" / "20231114-221320").mkdir()
        self.assertEqual(live_.get("api/live/sessions").json()["sessions"][0]["state"], "damaged")
        self.assertEqual(len(live_.get("api/live/sessions").json()["sessions"]), 1, "only a folder with the name of a session is a session")
        gate_ok(live_.get("api/live/sessions/notes"), 400, "bad_session_id")


class Replay(unittest.TestCase):
    def summary(self, kind="simulated", parts=1, stem=None, rows=10, sid="demo"):
        stem = stem or (f"simulated_{sid}" if kind == "simulated" else f"untested_{kind}_{sid}")
        return {"streams": [{"id": sid, "label": "L", "simulated": kind == "simulated", "verification": live.verification(kind), "parts": parts, "exported_rows": rows, "channels": 2, "stem": stem}]}

    def test_one_file_for_every_part_named_from_the_stem_and_the_group_the_viewer_will_show(self):
        r = api_live.replay_info(self.summary(parts=3))
        contract.assert_ok(cl.check_replay(r))
        self.assertEqual([f["name"] for f in r["sources"][0]["files"]], ["simulated_demo_p001.csv", "simulated_demo_p002.csv", "simulated_demo_p003.csv"])
        self.assertEqual([f["group"] for f in r["sources"][0]["files"]], ["Imported: simulated_demo_p001", "Imported: simulated_demo_p002", "Imported: simulated_demo_p003"])
        self.assertTrue(r["ready"])
        r = api_live.replay_info(self.summary(parts=1))
        self.assertEqual(r["sources"][0]["files"], [{"name": "simulated_demo.csv", "group": "Imported: simulated_demo"}])
        r = api_live.replay_info(self.summary("serial", parts=2, sid="belt"))
        self.assertEqual([f["group"] for f in r["sources"][0]["files"]], ["Imported: untested_serial_belt_p001", "Imported: untested_serial_belt_p002"])
        self.assertEqual(r["sources"][0]["verification"], "unverified")

    def test_nothing_to_replay_is_said_and_a_name_the_importer_would_cut_is_not_offered(self):
        for parts in (0, None):
            r = api_live.replay_info(self.summary(parts=parts))
            self.assertEqual((r["ready"], r["sources"][0]["files"], r["notes"]), (False, [], ["This session has no files for the viewer yet. If it was interrupted, use Rebuild."]))
        r = api_live.replay_info(self.summary(parts=2, stem="simulated_" + "a" * 30))               # 40 characters and a part suffix: longer than the importer keeps
        self.assertEqual((r["ready"], r["sources"][0]["files"]), (False, []))
        self.assertEqual(api_live.replay_info({"streams": []})["ready"], False)

    def test_the_shift_limit_and_the_sentence_are_the_programs(self):
        r = api_live.replay_info(self.summary())
        self.assertEqual(r["shift_limit_s"], alignment.MAX_SHIFT_S)
        self.assertIn("3,600", r["how"])
        self.assertEqual(contract.check_banned_words(r["how"]), [])


# =====================================================================================================================
# reload, the exit hook, the ticker, and what the module may do
# =====================================================================================================================
class Plumbing(Lives):
    def test_a_reload_reads_live_json_again_only_when_nothing_runs_and_never_writes_it(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        gate_ok(live_.post("api/live/reload"), 409, "busy")
        live_.produce("demo", 0)
        live_.post("api/live/record/start")
        live_.stop("demo")
        gate_ok(live_.post("api/live/reload"), 409, "busy")             # a recording is still there
        live_.post("api/live/record/stop")
        path = live_.home / "live.json"
        path.write_text(json.dumps({"version": 1, "sources": [DEMO, SECOND]}), encoding="utf-8")
        written = (path.read_bytes(), path.stat().st_mtime_ns)
        r = live_.post("api/live/reload")
        self.assertEqual(r.status, 200, r.body)
        contract.assert_ok(cl.check_status(r.json(), config_state="ok", sources=["demo", "other"]))
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), written)
        self.assertEqual(r.json()["last_session"], None, "a new service starts with nothing behind it")
        self.assertEqual(live_.start("other")["run"], 1)

    def test_the_exit_hook_stops_the_sources_first_and_then_the_recording_and_says_it_was_the_end_of_the_program(self):
        live_ = self.make([DEMO, SECOND])
        live_.start("demo")
        live_.start("other")
        live_.produce("demo", 0)
        live_.produce("other", 0)
        sid = live_.post("api/live/record/start").json()["recording"]["id"]
        live_.produce("demo", 0.3)
        runners = [live_.runner("demo"), live_.runner("other")]
        api_live._exit_hook()
        self.assertEqual([r.state for r in runners], ["stopped", "stopped"])
        s = live_recorder.session_summary(live_.home, sid, owned=(), now_ns=live_.clock.t)
        self.assertEqual((s["state"], s["stopped_reason"], s["signals_state"], s["streams"][0]["rows"]), ("closed", "exit", "ready", 30))
        gate_ok(live_.post("api/live/sources/demo/start"), 409, "hub_closed")
        api_live._exit_hook()                                           # a second call does no harm

    def test_the_exit_hook_is_registered_once_and_only_when_something_starts(self):
        before = dict(api_live._EXIT)
        api_live._EXIT["registered"] = False
        self.addCleanup(api_live._EXIT.update, before)
        with mock.patch.object(api_live.atexit, "register") as register:
            live_ = self.make([DEMO, SECOND])
            live_.status()
            live_.poll({"demo": {}})
            live_.get("api/live/sessions")
            live_.post("api/live/reload")
            self.assertEqual(register.call_count, 0, "something was registered before anything ran")
            live_.start("demo")
            live_.start("other")
            live_.post("api/live/record/start")
            self.assertEqual([c.args for c in register.call_args_list], [(api_live._exit_hook,)])

    def test_configure_replaces_the_service_and_closes_the_old_one(self):
        live_ = self.make([DEMO])
        live_.start("demo")
        runner = live_.runner("demo")
        old = live_.service()
        api_live.configure(hub={"clock": ManualClock(), "wait": no_wait}, threads=False)
        self.assertEqual((runner.state, runner.done), ("stopped", True))
        self.assertIsNot(api_live.current(), old)

    def test_the_module_prints_nothing_opens_no_file_or_socket_starts_nothing_at_import_and_makes_a_thread_only_in_the_ticker(self):
        import ast
        tree = ast.parse((ROOT / "gazewake" / "api_live.py").read_text(encoding="utf-8"))

        def name_of(call):
            return call.func.id if isinstance(call.func, ast.Name) else call.func.attr if isinstance(call.func, ast.Attribute) else ""
        calls = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                calls.setdefault(name_of(node), []).append(node.lineno)
        for forbidden in ("print", "open", "mkdir", "makedirs", "write_text", "write_bytes", "socket", "create_connection", "urlopen", "Popen", "system", "remove", "unlink", "rename", "replace", "sleep"):
            self.assertNotIn(forbidden, calls, f"the module calls {forbidden}")
        ticker = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "_Ticker")
        self.assertTrue(calls.get("Thread") and all(ticker.lineno <= line <= ticker.end_lineno for line in calls["Thread"]), calls.get("Thread"))
        for node in tree.body:                                          # what runs when the module is imported: the feature name, the table of settings and a lock; nothing is started or read
            if isinstance(node, (ast.Expr, ast.Assign, ast.AnnAssign)):
                for call in (c for c in ast.walk(node) if isinstance(c, ast.Call)):
                    self.assertIn(name_of(call), {"feature", "make_settings", "Lock", "enumerate", "list", "dict"}, (name_of(call), node.lineno))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = ["gazewake"] if node.level else [(node.module or "").split(".")[0]]
            else:
                continue
            for name in names:
                self.assertTrue(name == "gazewake" or name in sys.stdlib_module_names, f"{name} is not the standard library")


class Blocking(live_sources.Source):
    """A source with nothing to say: read() waits a little on an event that nobody sets, then comes back with nothing (a real thread, no busy loop)."""

    def __init__(self):
        self.gate = threading.Event()

    def read(self, max_wait_s):
        self.gate.wait(min(max_wait_s, 0.05))
        return []

    def counters(self):
        return {}


class Threads(Lives):
    """With real threads (sources that only wait): the ticker exists only while a recording runs, is one thread, and nothing is left when the service is closed."""

    @staticmethod
    def ours():
        return sorted(t.name for t in threading.enumerate() if t.name.startswith("gazewake-live-"))

    def test_the_ticker_lives_only_while_a_recording_runs_and_every_thread_ends_with_the_service(self):
        live_ = self.make([DEMO, SECOND], threads=True, hub={"factory": lambda cfg, ctx: Blocking(), "poll_s": 0.05})
        self.assertEqual(self.ours(), [], "the service was made: no thread yet")
        live_.status()
        live_.get("api/live/sessions")
        self.assertEqual(self.ours(), [])
        live_.start("demo")
        live_.start("other")
        self.assertEqual(sorted(n for n in self.ours() if n != "gazewake-live-tick"), ["gazewake-live-1", "gazewake-live-1"], "one thread for every started source")
        self.assertNotIn("gazewake-live-tick", self.ours(), "no ticker without a recording")
        self.assertEqual(live_.post("api/live/record/start").status, 200)
        self.assertEqual(self.ours().count("gazewake-live-tick"), 1)
        gate_ok(live_.post("api/live/record/start"), 409, "recording_running")
        self.assertEqual(self.ours().count("gazewake-live-tick"), 1, "a refused start made another ticker")
        self.assertEqual(live_.post("api/live/record/stop").status, 200)
        self.assertEqual(self.ours().count("gazewake-live-tick"), 0)
        self.assertEqual(live_.post("api/live/record/start", {"sources": ["demo"]}).status, 200)
        self.assertEqual(self.ours().count("gazewake-live-tick"), 1, "a second recording has a ticker of its own")
        live_.stop("other")
        self.assertEqual(sorted(n for n in self.ours() if n != "gazewake-live-tick"), ["gazewake-live-1"])
        live_.mod.close_all()
        self.assertEqual(self.ours(), [], "a thread outlived the service")
        self.assertEqual([x["state"] for x in live_recorder.list_sessions(live_.home, now_ns=live_.clock.t)], ["closed", "closed"])


class ServiceTimers(Lives):
    """The periods and the calls that the service makes by itself: the recorder's promise (flush every second) holds only if the ticker that calls it is quicker than that, and a
    source whose thread is stuck can only be seen as silent by the calls that the status, the poll and the tick make."""

    def test_the_ticker_period_is_shorter_than_the_flush_period_and_is_the_default_that_the_service_uses(self):
        self.assertLess(api_live.TICK_S, live_recorder.FLUSH_S)
        self.assertEqual(api_live.TICK_S, 0.5)
        self.assertEqual(inspect.signature(api_live._Ticker.__init__).parameters["interval"].default, api_live.TICK_S)
        waits = []
        t = api_live._Ticker(lambda: None, wait=lambda stop, seconds: waits.append(seconds) or len(waits) > 2)
        t.start()
        t.thread.join(10)
        self.assertEqual(waits, [api_live.TICK_S] * 3, "every wait of the ticker is one TICK_S")
        made = []

        class Spy(api_live._Ticker):
            def __init__(self, tick, **kw):
                made.append(kw)
                super().__init__(tick, **kw)

            def start(self):
                made.append("started")

        with mock.patch.object(api_live, "_Ticker", Spy):
            live_ = self.make([DEMO], threads=True, hub={"factory": lambda cfg, ctx: Blocking(), "poll_s": 0.05})
            live_.start("demo")
            self.assertEqual(live_.post("api/live/record/start").status, 200)
            live_.post("api/live/record/stop")
        self.assertEqual(made, [{}, "started"], "the service gives the ticker no period of its own: the default, TICK_S, is the one that is used, once per recording")

    def _stalled_by(self, call):
        live_ = self.make([DEMO])
        live_.start("demo")
        live_.produce("demo", 0)
        live_.produce("demo", 0.1)
        self.assertEqual(live_.runner("demo").state, "receiving")
        live_.clock.advance(30)                                          # far beyond the silence that a source may keep; nobody calls step(): the thread is stuck in a read
        self.assertEqual(live_.runner("demo").state, "receiving", "nothing has looked yet")
        return live_, call(live_)

    def test_the_status_sees_a_stuck_source_as_stalled(self):
        live_, doc = self._stalled_by(lambda l: l.status())
        self.assertEqual(doc["sources"][0]["state"], "stalled")

    def test_a_poll_sees_a_stuck_source_as_stalled(self):
        live_, doc = self._stalled_by(lambda l: l.poll({"demo": {}}).json())
        self.assertEqual(doc["streams"]["demo"]["source"]["state"], "stalled")

    def test_the_tick_sees_a_stuck_source_as_stalled(self):
        live_, _ = self._stalled_by(lambda l: l.service().tick())
        self.assertEqual(live_.runner("demo").state, "stalled")

    def test_a_folder_problem_is_a_plain_500_that_never_quotes_the_text_of_the_error(self):
        live_ = self.make([DEMO])
        secret = "/hidden/somebody/folder with a name"
        with mock.patch.object(live_recorder, "list_sessions", side_effect=annotations.StoreError(f"Cannot read {secret}")):
            r = live_.get("api/live/sessions")
        self.assertEqual(r.status, 500)
        self.assertEqual(r.json(), {"error": api_live.NOT_READABLE_TEXT, "code": "not_readable"})
        self.assertNotIn("somebody", r.body.decode("utf-8"))


class Ticker(unittest.TestCase):
    def test_the_ticker_ticks_once_for_every_wait_that_does_not_say_stop_and_ends_when_it_does(self):
        ticks, answers = [], iter([False, False, False, True])
        t = api_live._Ticker(lambda: ticks.append(1), wait=lambda stop, seconds: next(answers))
        t.start()
        t.thread.join(10)
        self.assertEqual((len(ticks), t.thread.is_alive()), (3, False))
        self.assertEqual(t.thread.name, "gazewake-live-tick")
        self.assertTrue(t.thread.daemon)

    def test_a_tick_that_fails_does_not_end_the_ticker(self):
        calls, answers = [], iter([False, False, True])

        def tick():
            calls.append(1)
            raise RuntimeError("a tick that fails")
        t = api_live._Ticker(tick, wait=lambda stop, seconds: next(answers))
        t.start()
        t.thread.join(10)
        self.assertEqual(len(calls), 2)

    def test_it_is_started_once_however_often_it_is_asked_and_stopped_at_once(self):
        t = api_live._Ticker(lambda: None, interval=3600)               # with the real wait: stop() wakes it, nothing waits for an hour
        t.start()
        first = t.thread
        t.start()
        self.assertIs(t.thread, first)
        self.assertEqual(sum(1 for x in threading.enumerate() if x.name == "gazewake-live-tick"), 1)
        t.stop()
        self.assertFalse(first.is_alive())
        self.assertEqual(sum(1 for x in threading.enumerate() if x.name == "gazewake-live-tick"), 0)
        t.stop()                                                        # stopping twice does no harm


# =====================================================================================================================
# the central checks can fail: a mutated copy of the module api_live.py (never the real file) must fail the check named for it
# =====================================================================================================================
SOURCE = (ROOT / "gazewake" / "api_live.py").read_text(encoding="utf-8")

# (check that must fail, the text to change (it must occur once in the source), what it is changed to)
MUTATIONS = [
    ("guards", 'body = _body(req, {"label", "sources"})', 'body = {}'),
    ("guards", 'def start_source(req: Request) -> Response:\n    _body(req, set())', 'def start_source(req: Request) -> Response:\n    pass'),
    ("guards", 'def stop_source(req: Request) -> Response:\n    _body(req, set())', 'def stop_source(req: Request) -> Response:\n    pass'),
    ("guards", 'def record_stop(req: Request) -> Response:\n    _body(req, set())', 'def record_stop(req: Request) -> Response:\n    pass'),
    ("guards", 'def post_reload(req: Request) -> Response:\n    _body(req, set())', 'def post_reload(req: Request) -> Response:\n    pass'),
    ("guards", 'def rebuild_session(req: Request) -> Response:\n    _body(req, set())', 'def rebuild_session(req: Request) -> Response:\n    pass'),
    ("guards", 'asks, mx = parse_poll(_body(req))', 'asks, mx = parse_poll({"streams": {}})'),
    ("guards", 'def stop_source(req: Request) -> Response:\n    _body(req, set())\n    with _mapped():\n        return Response.json({"version": 1, "source": current().stop_source(req.params["sid"])})',
     'def stop_source(req: Request) -> Response:\n    with _mapped():\n        out = current().stop_source(req.params["sid"])\n    _body(req, set())\n    return Response.json({"version": 1, "source": out})'),
    ("guards", 'def record_stop(req: Request) -> Response:\n    _body(req, set())\n    with _mapped():\n        summary = current().record_stop("user")\n        return Response.json({"version": 1, "session": summary, "replay": replay_info(summary)})',
     'def record_stop(req: Request) -> Response:\n    with _mapped():\n        summary = current().record_stop("user")\n    _body(req, set())\n    return Response.json({"version": 1, "session": summary, "replay": replay_info(summary)})'),
    ("refusal_statuses", '"source_running": 409, "hub_closed": 409,', '"source_running": 403, "hub_closed": 409,'),
    ("refusal_statuses", 'return _refuse(STATUS_OF_CODE.get(code, 400), str(e), code)', 'return _refuse(404, str(e), code)'),
    ("refusal_statuses", 'return _refuse(e.status, str(e), e.code)', 'return _refuse(404, str(e), e.code)'),
    ("refusal_statuses", 'return HttpError(status, text, fields={"code": code, **more})', 'return HttpError(status, text)'),
    ("refusal_statuses", 'raise _refuse(409, RECORDING_RUNNING_TEXT, "recording_running")', 'pass'),
    ("refusal_statuses", 'if not all(self._running(sid) for sid in ids):', 'if False:'),
    ("refusal_statuses", 'if len(set(ids)) != len(ids):', 'if False:'),
    ("poll_cursors", 'got = hub.read(sid, ask.cursor, rows, run=ask.run)', 'got = hub.read(sid, ask.cursor, rows)'),
    ("poll_cursors", '"dropped_before": r.dropped_before,', '"dropped_before": 0,'),
    ("poll_cursors", '"next": r.next,', '"next": r.next + 1,'),
    ("poll_cursors", '"reset": r.reset,', '"reset": False,'),
    ("poll_cursors", 'return (t_ns - self.t0_ns) / 1e6', 'return (t_ns - self.t0_ns) / 1e3'),
    ("poll_cursors", '"v": [[s.values[c] for s in items] for c in range(nch)]', '"v": [[s.values[0] for s in items] for c in range(nch)]'),
    ("poll_row_limits", 'rows = max(1, min(max_rows, POLL_VALUES_MAX // max(1, nch)))', 'rows = max_rows'),
    ("poll_row_limits", 'rows = max(1, min(max_rows, POLL_VALUES_MAX // max(1, nch)))', 'rows = max(1, min(max_rows, POLL_VALUES_MAX // max(1, nch) - 1))'),
    ("flags_and_gaps", '"flags": [s.flags for s in items]', '"flags": [0 for s in items]'),
    ("flags_and_gaps", 'gaps = hub.read_gaps(sid, ask.gaps, GAPS_PER_POLL, run=ask.run).read', 'gaps = hub.read_gaps(sid, 0, GAPS_PER_POLL, run=ask.run).read'),
    ("flags_and_gaps", 'rec.append_gaps(ev.source_id, ev.gaps, ev.at_ns)', 'pass'),
    ("verification", '"verification": live.verification(cfg.kind)["status"],', '"verification": "synthetic",'),
    ("verification", '"banner": self.hub.banner(),', '"banner": None,'),
    ("no_leaks", 'st["in_recording"] = feed is not None and sid in feed[1]',
     'st["in_recording"] = feed is not None and sid in feed[1]\n        st["label"] += " " + str(self.hub.config(sid).settings.get("host", ""))'),
    ("no_leaks", 'st["in_recording"] = feed is not None and sid in feed[1]',
     'st["in_recording"] = feed is not None and sid in feed[1]\n        st["settings"] = dict(self.hub.config(sid).settings)'),
    ("record_glue", 'owned=self.owned_ids(), now_ns=self.now_ns(), files=self.settings.files)\n        return {"version": 1, "sessions": listing', 'owned=(), now_ns=self.now_ns(), files=self.settings.files)\n        return {"version": 1, "sessions": listing'),
    ("record_glue", 's = live_recorder.session_summary(self._need_home(), xid, owned=self.owned_ids(),', 's = live_recorder.session_summary(self._need_home(), xid, owned=(),'),
    ("record_glue", 'rec.new_run(ev.source_id)', 'pass'),
    ("record_glue", 'rec.append_samples(ev.source_id, ev.samples, ev.at_ns)', 'pass'),
    ("record_glue", 'self._feed = (rec, frozenset(ids))', 'self._feed = (rec, frozenset())'),
    ("stop_closes_the_open_gap", 'summary = rec.stop(reason, streams={sid: self.hub.finisher(sid) for sid in ids})', 'summary = rec.stop(reason)'),
    ("disk", 'clock=_Clock(self), files=self.settings.files,', 'clock=_Clock(self), files=None,'),
]


def run_on_mutant(needle: str, replacement: str, check) -> None:
    """Put the routes of a mutated copy in place of the real ones, run `check` with Lives made of the mutated module, and put the real ones back whatever happens."""
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    saved, names = list(routes._ROUTES), set(routes.FEATURES)
    made = []
    try:
        routes._ROUTES[:] = [r for r in saved if "api/live/" not in r.regex.pattern]
        module = types.ModuleType("gazewake.api_live_mutant")
        module.__dict__["__package__"] = "gazewake"
        exec(compile(SOURCE.replace(needle, replacement), "api_live_mutant.py", "exec"), module.__dict__)

        def make(*args, **kw):
            made.append(Live(*args, module=module, **kw))
            return made[-1]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)            # a mutant that starts two recordings leaves a file open: that is the fault, not news
            check(make)
            gc.collect()
    finally:
        for one in made:
            with contextlib.suppress(Exception):
                one.close()
        routes._ROUTES[:] = saved
        routes.FEATURES.clear()
        routes.FEATURES.update(names)


class Mutations(unittest.TestCase):
    """The checks of the routes are worth something only if they can fail."""

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CHECKS), {name for name, _, _ in MUTATIONS} - set(CHECKS))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]}"):
                with self.assertRaises(AssertionError, msg=f"the check {name!r} did not notice the change {replacement[:60]!r} (or it broke on something else than a failed check)"):
                    run_on_mutant(needle, replacement, CHECKS[name])

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CHECKS) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")

    def test_the_mutated_copy_is_cut_from_the_real_file_and_the_real_routes_are_back_afterwards(self):
        self.assertEqual(SOURCE, (ROOT / "gazewake" / "api_live.py").read_text(encoding="utf-8"))
        self.assertEqual(Path(api_live.__file__).resolve(), (ROOT / "gazewake" / "api_live.py").resolve())
        before = sorted(r.regex.pattern for r in routes._ROUTES)
        with self.assertRaises(Exception):
            run_on_mutant('"dropped_before": r.dropped_before,', '"dropped_before": 0,', chk_poll_cursors)
        self.assertEqual(sorted(r.regex.pattern for r in routes._ROUTES), before)
        self.assertIn("live", routes.FEATURES)

    def test_the_validators_of_the_contract_find_what_they_are_made_to_find(self):
        live_ = Live(fresh("contract"), [DEMO, *REAL])
        try:
            live_.start("demo")
            live_.produce("demo", 0)
            live_.produce("demo", 0.1)
            status, poll = live_.status(), live_.poll({"demo": {}}).json()
            self.assertEqual((cl.check_status(status), cl.check_poll(poll, {"demo": 2})), ([], []))
            for label, word, bad in (("a missing key", "keys", {**status, "extra": 1}), ("a wrong version", "version", {**status, "version": 2}),
                                     ("limits that changed", "limits", {**status, "limits": {**status["limits"], "poll_max": 5}}),
                                     ("a banner that is gone", "banner", {**status, "banner": None}), ("t0 as a number", "t0_ns", {**status, "t0_ns": 5})):
                with self.subTest(label):
                    expect_problem(self, cl.check_status(bad), word)
            src = copy.deepcopy(status["sources"][0])
            for label, word, change in (("an id with capitals", "id must look", lambda s: s.update(id="Demo")), ("a state that does not exist", "state must be", lambda s: s.update(state="running")),
                                        ("a problem without a sentence", "go together", lambda s: s.update(problem="lost")), ("a rate that is a text", "rate_hz", lambda s: s.update(rate_hz="100")),
                                        ("a never-started source with a run", "never started", lambda s: s.update(state="idle", run=2)),
                                        ("a channel with a wrong id", "id c1", lambda s: s["channels"][0].update(id="x")), ("a key of a setting", "keys", lambda s: s.update(host="x"))):
                with self.subTest(label):
                    bad = copy.deepcopy(src)
                    change(bad)
                    expect_problem(self, cl.check_source(bad), word)
            a = poll["streams"]["demo"]
            for label, word, change in (("next that is not seq0 + n", "next must be", lambda x: x.update(next=x["next"] + 1)), ("a column that is too short", "v[0]", lambda x: x["v"][0].pop()),
                                        ("times that go back", "never go back", lambda x: x["t_ms"].reverse()), ("flags above 15", "flags must be", lambda x: x["flags"].__setitem__(0, 16)),
                                        ("a reset with dropped rows", "reset read", lambda x: x.update(reset=True, dropped_before=3)),
                                        ("a value that is a text", "numbers or null", lambda x: x["v"][0].__setitem__(0, "1")), ("a NaN", "numbers or null", lambda x: x["v"][0].__setitem__(0, float("nan"))),
                                        ("another source", "that stream", lambda x: x["source"].update(id="other")), ("a gap that ends before it starts", "t0_ms must be before",
                                         lambda x: x["gaps"].update(items=[{"kind": "stall", "t0_ms": 5.0, "t1_ms": 1.0, "missing": None, "text": "A sentence of words."}], next=1))):
                with self.subTest(label):
                    bad = copy.deepcopy(a)
                    change(bad)
                    expect_problem(self, cl.check_stream("demo", bad, 2), word)
            expect_problem(self, cl.check_poll({**poll, "streams": {}}, {"demo": 2}), "expected")
            self.assertEqual(cl.check_no_leaks({"a": "a sentence"}), [])
            for label, text in (("a path", "see C:" + "\\" + "Users" + "\\" + "x" + "\\" + "y"), ("a folder of the program", "/".join(["", "ho" + "me", "x", "y"])), ("an IPv4 address", "at 10.1.2.3 now"),
                                ("an IPv6 address", "at fe80::1 now"), ("a long IPv6 address", "at 2001:db8:0:0:0:0:0:1 now"), ("a MAC address", "at " + ":".join(["AA", "BB", "CC", "DD", "EE", "01"])),
                                ("a COM port", "on COM3 now"), ("a UUID", "id " + "-".join(["12345678", "1234", "1234", "1234", "123456789abc"])), ("a variable of Windows", "in %LOCALAPPDATA% now")):
                with self.subTest(label):
                    self.assertTrue(cl.check_no_leaks({"t": text}), label)
            self.assertTrue(cl.check_no_leaks({"host": "x"}))
            self.assertTrue(cl.check_no_leaks({"t": "the Secret text"}, secrets=["secret"]))
            self.assertEqual(cl.check_no_leaks({"t": "started 2023-11-14T22:13:20Z at 12:30:40"}), [], "a time of day is no address")
            self.assertTrue(cl.check_wording_of({"t": "The person was stressed out."}))
            self.assertTrue(cl.check_wording_of({"t": "This is because of the effort."}))
        finally:
            live_.close()


# =====================================================================================================================
# a REAL server in a process of its own: real threads, real clocks, loopback sockets
# =====================================================================================================================
DRIVER = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
options = json.loads(sys.argv[2])
from gazewake import routes, server
if "live" not in routes.FEATURES:
    print(json.dumps({"error": "the feature is not loaded"}), flush=True)
    sys.exit(3)
if options.get("ring_capacity"):
    from gazewake import api_live
    api_live.configure(hub={"ring_capacity": options["ring_capacity"]})        # the only change: a small ring, so that a few rows overflow it
srv = server.GazeWakeServer([], annotations_dir=options["notes"])
srv.start_in_thread()
print(json.dumps({"port": srv.server_address[1], "token": srv.token}), flush=True)
sys.stdin.read()                                                                 # until the test closes the pipe: then the program ends as it does when it is closed
srv.shutdown()
srv.server_close()
'''
FAST = {"id": "fast", "kind": "simulated", "label": "Fast wave", "rate_hz": 200, "channels": [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 2, "amplitude": 1.5, "offset": 0.25}]}


def wait_for(condition, what: str, timeout: float = 90.0):
    """Asks `condition` again and again until it gives something, for at most `timeout` seconds (a bounded wait on a condition, not a pause of a fixed length)."""
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"gave up waiting for {what} after {timeout:g} s")
        time.sleep(0.02)


class Process:
    """The program's server in a fresh `python -I` process, the feature switched on by the environment variable, a home folder of its own; talked to over HTTP."""

    def __init__(self, case: unittest.TestCase, home: Path, ring_capacity: int | None = None):
        import queue
        self.home = home
        env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_") and k != "LOCALAPPDATA"}
        env.update({"GAZEWAKE_FEATURES": "live", "GAZEWAKE_HOME": str(home)})
        self.proc = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", DRIVER, str(ROOT), json.dumps({"notes": str(home.parent / "notes"), "ring_capacity": ring_capacity})],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(home.parent))
        self.lines: "queue.Queue" = queue.Queue()
        self.errors: list = []
        threading.Thread(target=lambda: [self.lines.put(x) for x in self.proc.stdout], daemon=True).start()
        threading.Thread(target=lambda: [self.errors.append(x) for x in self.proc.stderr], daemon=True).start()
        case.addCleanup(self.kill)
        try:
            info = json.loads(self.lines.get(timeout=120).decode("utf-8"))
        except queue.Empty:
            raise AssertionError("the server did not say where it is: " + b"".join(self.errors).decode("utf-8", "replace")[:500]) from None
        assert "port" in info, info
        self.port, self.prefix = info["port"], f"/t/{info['token']}/"
        self.origin = f"http://127.0.0.1:{self.port}"

    def call(self, method: str, rel: str, body=None, headers=None) -> Reply:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            c.request(method, self.prefix + rel, body=body, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
            r = c.getresponse()
            return Reply(r.status, r.read(), dict(r.getheaders()))
        finally:
            c.close()

    def get(self, rel: str) -> Reply:
        return self.call("GET", rel)

    def post(self, rel: str, obj=None, raw=None, headers=None) -> Reply:
        body = raw if raw is not None else json.dumps({} if obj is None else obj, separators=(",", ":"))
        return self.call("POST", rel, body=body, headers={"Content-Type": "application/json", "Origin": self.origin, **(headers or {})})

    def poll(self, streams: dict, **more) -> dict:
        r = self.post("api/live/poll", {"streams": streams, **more})
        assert r.status == 200, r.body
        return r.json()

    def status(self) -> dict:
        r = self.get("api/live/status")
        assert r.status == 200, r.body
        return r.json()

    def source(self, sid: str) -> dict:
        return next(s for s in self.status()["sources"] if s["id"] == sid)

    def close(self) -> int:
        """Ends the program the way a closed console does at the end of a normal run: the pipe closes, the server stops, the exit hook runs. Returns the exit code."""
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(60)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(30)
        return self.proc.returncode

    def kill(self) -> None:
        """What a closed window does: the process is gone at once, nothing at its end runs."""
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(30)
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            with contextlib.suppress(Exception):
                pipe.close()

    def stderr(self) -> str:
        return b"".join(self.errors).decode("utf-8", "replace")


class RealServer(unittest.TestCase):
    def home(self, sources, *, raw: bytes | None = None) -> Path:
        base = W["root"] / fresh("real")
        (base / "home").mkdir(parents=True)
        (base / "home" / "live.json").write_bytes(raw if raw is not None else json.dumps({"version": 1, "sources": sources}).encode("utf-8"))
        return base / "home"

    def test_the_poll_cursor_and_dropped_before_over_http_with_real_threads_and_a_small_ring(self):
        home = self.home([FAST])
        srv = Process(self, home, ring_capacity=25)
        contract.assert_ok(cl.check_status(srv.status(), config_state="ok", sources=["fast"]))
        self.assertEqual(srv.post("api/live/sources/fast/start").status, 200)
        wait_for(lambda: srv.source("fast")["next_seq"] > 80, "more rows than the ring holds")
        self.assertEqual(srv.post("api/live/sources/fast/stop").json()["source"]["state"], "stopped")          # frozen: nothing changes from here on
        s = srv.source("fast")
        n = s["next_seq"]
        self.assertEqual((s["capacity"], s["counters"]["rows"], s["run"]), (25, n, 1))
        a = srv.poll({"fast": {"cursor": 0}})
        contract.assert_ok(cl.check_poll(a, {"fast": 1}))
        a = a["streams"]["fast"]
        self.assertEqual((a["seq0"], a["dropped_before"], a["n"], a["next"], a["reset"], a["run"]), (n - 25, n - 25, 25, n, False, 1))
        for i, k in enumerate(range(n - 25, n)):                         # the rows are the ones of the plan, by number (a made-up wave depends on the row, not on the time)
            self.assertAlmostEqual(a["v"][0][i], oracle.sine_at(k, 2, 200, 1.5, 0.25), places=9)
        self.assertEqual(a["t_ms"], sorted(a["t_ms"]))
        for cursor, want in ((n - 3, (n - 3, 0, 3, n, False)), (n, (n, 0, 0, n, False)), (n + 5, (n - 25, 0, 25, n, True)), (n - 25, (n - 25, 0, 25, n, False)), (n - 26, (n - 25, 1, 25, n, False))):
            b = srv.poll({"fast": {"cursor": cursor}})["streams"]["fast"]
            self.assertEqual((b["seq0"], b["dropped_before"], b["n"], b["next"], b["reset"]), want, cursor)
        again = srv.poll({"fast": {"run": 1, "cursor": n - 10}}, max=4)["streams"]["fast"]
        self.assertEqual((again["seq0"], again["n"], again["next"], again["dropped_before"]), (n - 10, 4, n - 6, 0))
        srv.post("api/live/sources/fast/start")                         # a new run: the page that still names run 1 is told
        wait_for(lambda: srv.source("fast")["next_seq"] > 3, "rows of the second run")
        c = srv.poll({"fast": {"run": 1, "cursor": n - 10}})["streams"]["fast"]
        self.assertEqual((c["run"], c["reset"], c["seq0"], c["dropped_before"]), (2, True, 0, 0))
        srv.post("api/live/sources/fast/stop")
        for doc in (srv.status(), srv.poll({"fast": {}})):
            self.assertEqual(cl.check_no_leaks(doc, secrets=[str(home), W["root"].name]), [])
        self.assertEqual(srv.close(), 0)
        self.assertEqual(srv.stderr(), "", "the program printed something on the console")
        self.assertEqual(sorted(p.name for p in home.iterdir()), ["live.json"], "a source that only runs makes nothing on the disk")

    def test_a_source_of_the_kind_lines_over_the_network_receives_from_a_listener_of_this_test_and_sends_nothing(self):
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind((PLANT["loop"], 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        public = ".".join(["8", "8", "8", "8"])
        home = self.home([{"id": "lines", "kind": "tcp_lines", "label": "Numbers over the network", "host": PLANT["loop"], "port": port, "rate_hz": 10,
                           "channels": [{"label": "Temperature", "unit": "degC"}, {"label": "Humidity", "unit": "%"}]},
                          {"id": "pub", "kind": "tcp_lines", "label": "Public", "host": public, "port": 9000, "rate_hz": 10, "channels": ["x"]}])
        srv = Process(self, home)
        d = srv.status()
        contract.assert_ok(cl.check_status(d, config_state="ok", sources=["lines"]))
        self.assertEqual(len(d["config"]["problems"]), 1, "the address that is not on the local network is left out and said")
        self.assertTrue(d["config"]["problems"][0].startswith("Source 2:"), d["config"]["problems"])
        gate_ok(srv.post("api/live/sources/pub/start"), 400, "source_unknown")                   # it never existed: no socket to it can be made
        accepted = []
        t = threading.Thread(target=lambda: accepted.append(listener.accept()[0]), daemon=True)
        t.start()
        self.assertEqual(srv.post("api/live/sources/lines/start").status, 200)
        t.join(60)
        self.assertTrue(accepted, "the source did not connect to the listener")
        conn = accepted[0]
        self.addCleanup(conn.close)
        conn.sendall(b"1.5,10.5\n2.5,20.5\n3.5,30.5\n")
        wait_for(lambda: srv.source("lines")["counters"]["rows"] >= 3, "three rows")
        s = srv.source("lines")
        self.assertEqual((s["state"], s["kind"], s["kind_info"]["verification"]["status"], s["kind_info"]["verification"]["verified"]), ("receiving", "tcp_lines", "unverified", False))
        a = srv.poll({"lines": {}})
        contract.assert_ok(cl.check_poll(a, {"lines": 2}))
        self.assertEqual(a["streams"]["lines"]["v"], [[1.5, 2.5, 3.5], [10.5, 20.5, 30.5]])
        self.assertEqual(a["streams"]["lines"]["verification"], "unverified")
        self.assertEqual(cl.check_no_leaks(a, secrets=[PLANT["loop"], str(port), public]), [])
        self.assertEqual(cl.check_no_leaks(srv.status(), secrets=[PLANT["loop"], str(port), public]), [])
        conn.setblocking(False)
        with self.assertRaises(BlockingIOError):                         # nothing was sent to the device: there is nothing to read on this side
            conn.recv(1)
        conn.setblocking(True)
        conn.close()                                                      # the device goes away: the source says so and tries again (it was not stopped)
        wait_for(lambda: srv.source("lines")["state"] in ("reconnecting", "connecting"), "the lost connection")
        self.assertEqual(srv.post("api/live/sources/lines/stop").json()["source"]["state"], "stopped")
        self.assertEqual(srv.close(), 0)
        self.assertEqual(srv.stderr(), "")

    def test_a_recording_over_http_is_stopped_listed_and_rebuilt(self):
        home = self.home([FAST])
        srv = Process(self, home)
        self.assertEqual(srv.post("api/live/sources/fast/start").status, 200)
        wait_for(lambda: srv.source("fast")["next_seq"] > 20, "rows")
        r = srv.post("api/live/record/start", {"label": "P01"})
        self.assertEqual(r.status, 200, r.body)
        contract.assert_ok(cl.check_record_start_answer(r.json()))
        sid = r.json()["recording"]["id"]
        wait_for(lambda: srv.poll({"fast": {}})["recording"]["streams"]["fast"]["rows"] >= 40, "recorded rows")
        listing = srv.get("api/live/sessions").json()
        self.assertEqual([(s["id"], s["state"]) for s in listing["sessions"]], [(sid, "recording")])
        r = srv.post("api/live/record/stop")
        self.assertEqual(r.status, 200, r.body)
        contract.assert_ok(cl.check_session_answer(r.json(), record_stop=True))
        s = r.json()["session"]
        self.assertEqual((s["state"], s["label"], s["stopped_reason"], s["signals_state"]), ("closed", "P01", "user", "ready"))
        self.assertGreaterEqual(s["streams"][0]["rows"], 40)
        self.assertEqual(srv.status()["last_session"], sid)
        self.assertEqual(srv.source("fast")["state"], "receiving", "stopping the recording does not stop the source")
        parsed = signals.parse_signals(home / "live" / "sessions" / sid / "signals" / "simulated_fast.csv", "UTC")
        self.assertEqual((parsed.rows, parsed.notes), (s["streams"][0]["exported_rows"], []))
        rebuilt = srv.post(f"api/live/sessions/{sid}/rebuild")
        self.assertEqual((rebuilt.status, rebuilt.json()["session"]["rebuilds"], rebuilt.json()["session"]["streams"][0]["rows"]), (200, 1, s["streams"][0]["rows"]))
        srv.post("api/live/sources/fast/stop")
        self.assertEqual(srv.close(), 0)
        self.assertEqual(srv.stderr(), "")
        self.assertEqual(sorted(p.name for p in home.iterdir()), ["live", "live.json"])

    def test_a_program_that_is_closed_while_it_records_leaves_a_session_that_the_next_one_lists_as_interrupted_and_rebuilds(self):
        home = self.home([FAST])
        first = Process(self, home)
        first.post("api/live/sources/fast/start")
        wait_for(lambda: first.source("fast")["next_seq"] > 10, "rows")
        sid = first.post("api/live/record/start", {"label": "P01"}).json()["recording"]["id"]
        raw = home / "live" / "sessions" / sid / "streams" / "simulated_fast.raw.csv"
        wait_for(lambda: raw.is_file() and raw.read_bytes().count(b"\n") >= 21, "twenty rows on the disk")       # written by the ticker (nobody asked the program to stop)
        first.kill()                                                       # a closed window: no exit hook, no stop, no files for the viewer
        complete = raw.read_bytes().count(b"\n") - 1                       # the complete lines of the raw record (a line that was cut has no end): the rows that a rebuild must give
        self.assertGreaterEqual(complete, 20)
        self.assertFalse((home / "live" / "sessions" / sid / "signals").exists() and any((home / "live" / "sessions" / sid / "signals").iterdir()))
        second = Process(self, home)
        listing = second.get("api/live/sessions").json()
        contract.assert_ok(cl.check_sessions(listing))
        self.assertEqual([(s["id"], s["state"], s["signals_state"]) for s in listing["sessions"]], [(sid, "interrupted", "none")])
        r = second.post(f"api/live/sessions/{sid}/rebuild")
        self.assertEqual(r.status, 200, r.body)
        contract.assert_ok(cl.check_session_answer(r.json(), rebuild=True))
        s = r.json()["session"]
        self.assertEqual((s["state"], s["recovered"], s["signals_state"], s["streams"][0]["rows"], s["label"]), ("closed", True, "ready", complete, "P01"))
        parsed = signals.parse_signals(home / "live" / "sessions" / sid / "signals" / "simulated_fast.csv", "UTC")
        self.assertEqual((parsed.rows, parsed.notes), (s["streams"][0]["exported_rows"], []))
        self.assertEqual(second.close(), 0)
        self.assertEqual(second.stderr(), "")

    def test_the_guards_and_the_methods_on_the_real_server(self):
        home = self.home([FAST])
        srv = Process(self, home)
        self.assertEqual(srv.call("GET", "api/live/status", headers={"Host": "evil.example"}).status, 403)
        self.assertEqual(srv.call("POST", "api/live/poll", body=b'{"streams": {}}', headers={"Content-Type": "application/json", "Origin": "http://evil.example"}).status, 403)
        self.assertEqual(srv.call("POST", "api/live/poll", body=b'{"streams": {}}', headers={"Content-Type": "text/plain", "Origin": srv.origin}).status, 415)
        self.assertEqual(srv.call("POST", "api/live/poll", headers={"Origin": srv.origin}).status, 415)
        wrong = srv.get("api/live/poll")
        self.assertEqual((wrong.status, wrong.headers["allow"]), (405, "POST"))
        wrong = srv.post("api/live/status")
        self.assertEqual((wrong.status, wrong.headers["allow"]), (405, "GET, HEAD"))
        self.assertEqual(srv.call("GET", "api/live/status", headers={"Host": f"localhost:{srv.port}"}).status, 200)
        for rel in ("api/live/sources/nothere/start", "api/live/sources/nothere/stop"):
            gate_ok(srv.post(rel), 400, "source_unknown")
        gate_ok(srv.get("api/live/sessions/nothere"), 400, "bad_session_id")
        gate_ok(srv.post("api/live/record/stop"), 409, "not_recording")
        gate_ok(srv.post("api/live/record/start"), 409, "no_running_source")
        self.assertEqual(srv.call("GET", "api/live/nothing").status, 404)
        self.assertEqual(srv.close(), 0)
        self.assertEqual(srv.stderr(), "")
        self.assertEqual(sorted(p.name for p in home.iterdir()), ["live.json"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
