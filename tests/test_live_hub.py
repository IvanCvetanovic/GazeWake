"""Tests of gazewake/live_hub.py: the runner of one source (driven by hand with a manual clock: step() does one unit of work), the back-off, the watchdog, the stop sequence, the rings
and the run numbers, the listeners, and a few tests with real threads (start, stop, join, nothing left behind). Synthetic data only; no real clock except where a test says so, no
sleep, no absolute time limit: a wait is a wait for a condition, with a generous bound that only a failing test reaches.
The fault plan of tests/live_oracle.py (a dropped block, a stall of 3 s, duplicates, a reversed trio, values that are not numbers, a disconnect) goes through the hub as a scripted
source and is judged against the answers that the oracle worked out from the plan with plain set arithmetic. The central checks also run on MUTATED copies of the module source
(class Mutations): each must fail on its mutant.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_live_hub.py
"""
import ast
import collections
import json
import math
import re
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import live_oracle as O  # noqa: E402
from gazewake import live as L, live_hub as H0, live_sources as S, signals  # noqa: E402

SOURCE = (ROOT / "gazewake" / "live_hub.py").read_text(encoding="utf-8")
NS, T0, P = O.NS, O.START, O.PERIOD
BOUND = 60.0                                     # seconds: the longest a test waits for a condition (only a failing test gets there)


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------------------------------------
class Manual:
    """The hub's clock, moved only by the test."""

    def __init__(self, t=T0):
        self.t, self.drift = t, 0

    def now_ns(self):
        return self.t

    def drift_ns(self):
        return self.drift


class Waits:
    """The hub's wait function for tests that drive the runner by hand: it records what it was asked and never waits."""

    def __init__(self):
        self.calls = []

    def __call__(self, stop, seconds):
        self.calls.append(seconds)
        return stop.is_set()


class Resolver:
    """Answers per call (a list of lists; the last one repeats) and remembers every name it was asked."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, name):
        self.calls.append(name)
        return self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]


def source_dict(sid="demo", kind="simulated", rate=200, n=2, **kw):
    base = {"id": sid, "kind": kind, "rate_hz": rate, "channels": [{"label": f"Ch{i}", **({"frequency_hz": 0.1} if kind == "simulated" else {})} for i in range(1, n + 1)]}
    if kind == "tcp_lines":
        base.update({"host": "10.77.66.55", "port": 48213})
    if kind == "lsl":
        base.update({"stream_name": "x"})
    base.update(kw)
    return base


def make_cfgs(*sources):
    r = L.parse_config(json.dumps({"version": 1, "sources": list(sources)}))
    assert r.state == "ok" and not r.problems, r.problems
    return r.sources


def make_cfg(**kw):
    return make_cfgs(source_dict(**kw))[0]


class Fn(S.Source):
    """A source made of functions of the test: on_open(), on_read(max_wait_s), on_close(). Without on_read it waits for the hub's wait and returns nothing."""

    def __init__(self, on_open=None, on_read=None, on_close=None, ctx=None):
        self.on_open, self.on_read, self.on_close, self.ctx = on_open, on_read, on_close, ctx
        self.opens = self.reads = self.closes = 0

    def open(self):
        self.opens += 1
        if self.on_open:
            self.on_open()

    def read(self, max_wait_s):
        self.reads += 1
        if self.on_read:
            return self.on_read(max_wait_s)
        if self.ctx is not None:
            self.ctx.wait(max_wait_s)
        return []

    def close(self):
        self.closes += 1
        if self.on_close:
            self.on_close()


def refuse():
    raise S.SourceProblem("refused")


def lose():
    raise S.SourceProblem("lost")


class Scripted(S.Source):
    """A source that does what a list of events says (see live_oracle.fault_plan_events): a batch at its arrival time, a loss of the connection, and the device coming back. The
    manual clock is moved to the time of the event before it is delivered, as the arrival of a real batch would be stamped. When the next event is far away the source answers
    with timeouts, one wait at a time, so the watchdog has its chance. on_backoff() is what the test calls when the hub is told to wait: the device comes back."""

    def __init__(self, clock, events):
        self.clock, self.events, self.i, self.opens, self.exhausted = clock, list(events), 0, 0, False

    def open(self):
        self.opens += 1
        if self.i < len(self.events) and self.events[self.i][0] == "resumed":
            self.clock.t = max(self.clock.t, self.events[self.i][1])
            self.i += 1
        elif self.opens > 1:
            raise S.SourceProblem("refused")

    def on_backoff(self):
        if self.i < len(self.events) and self.events[self.i][0] == "resumed":
            self.clock.t = max(self.clock.t, self.events[self.i][1])

    def read(self, max_wait_s):
        if self.i >= len(self.events):
            self.exhausted = True
            return []
        ev = self.events[self.i]
        wait = round(max_wait_s * NS)
        if ev[1] - self.clock.t > wait:
            self.clock.t += wait
            return []
        self.clock.t = max(self.clock.t, ev[1])
        self.i += 1
        if ev[0] == "lost":
            raise S.SourceProblem("lost")
        return [L.Reading(values, seq) for values, seq in ev[2]]


def drive(runner, src, max_steps=200_000):
    """Calls step() until the script is used up: (the states seen after each step, the waits the hub asked for)."""
    seen, delays = collections.Counter(), []
    for _ in range(max_steps):
        if src.exhausted:
            break
        d = runner.step()
        seen[runner.state] += 1
        if d is None:
            break
        if d > 0:
            delays.append(d)
            src.on_backoff()
    return seen, delays


def new_hub(M, cfgs, clock=None, **kw):
    kw.setdefault("wait", Waits())
    kw.setdefault("atexit_hook", False)
    return M.Hub(cfgs, clock=clock or Manual(), **kw)


def with_source(M, cfg, src, clock=None, **kw):
    """A hub with ONE source whose object is `src` (the factory hands it out), a manual clock, a collecting listener; returns (hub, runner started by hand, events)."""
    hub = new_hub(M, [cfg], clock, factory=lambda c, ctx: src, **kw)
    events = []
    hub.add_listener(events.append)
    return hub, hub.start(cfg.id, thread=False), events


def wait_for(event, what="a condition"):
    assert event.wait(BOUND), f"gave up waiting for {what}"


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks: each is run on the real module (it must pass) and on mutated copies of the source (each mutant must fail one; class Mutations)
# ---------------------------------------------------------------------------------------------------------------------------------
def run_plan(M, counter):
    clock = Manual(T0)
    cfg = make_cfg(sid="plan", rate=200, stall_s=2.0)
    src = Scripted(clock, O.fault_plan_events(counter=counter))
    hub, runner, events = with_source(M, cfg, src, clock)
    seen, delays = drive(runner, src)
    hub.stop("plan")
    return hub, runner, events, seen, delays


def chk_fault_plan(M):
    for counter in (True, False):
        hub, runner, events, seen, delays = run_plan(M, counter)
        truth = O.fault_plan_truth(counter=counter)
        samples = [s for e in events for s in e.samples]
        gaps = [g for e in events for g in e.gaps]
        c = runner.status()["counters"]
        assert len(samples) == truth["raw_rows"] == c["rows"], (counter, len(samples), truth["raw_rows"], c)
        assert (c["duplicate"], c["late"], c["nonfinite"], c["repaired"], c["rejected"]) == (truth["duplicates"], truth["late"], truth["nonfinite_cells"], truth["repaired"], 0), (counter, c)
        assert [(g.kind, g.t_start_ns, g.t_end_ns, g.missing) for g in gaps] == truth["gaps"], (counter, [(g.kind, g.missing) for g in gaps])
        assert c["gaps"] == len(truth["gaps"]) and c["missing"] == truth["missing_total"], c
        rows = list(L.export_rows(samples, gaps))
        assert len(rows) == truth["export_rows"], (counter, len(rows), truth["export_rows"])
        assert {int(-v[1]) for _, v in rows if v is not None} == truth["present"], "the rows of the signals file are the readings that the plan lets through"
        assert all(b[0] > a[0] for a, b in zip(rows, rows[1:])), "strictly increasing times"
        assert hub.read_gaps("plan").read.items == gaps, "the ring of gaps holds the same gaps"
        assert delays == [1.0], delays
        assert seen["stalled"] == 5, seen                                                # silent from 2.0 s to 3.0 s after the last row, in steps of 0.25 s: 5 steps
        assert seen["reconnecting"] == 1 and seen["connecting"] == 0, seen
        kinds = [e.kind for e in events]
        assert kinds[0] == "start" and kinds[-1] == "end" and kinds.count("start") == kinds.count("end") == 1, kinds[:3]


def chk_gaps_first(M):
    """A poll must never see the row after a hole before it can see the hole: the ring of gaps is written before the ring of rows in the same step."""
    cfg = make_cfg(sid="g", rate=200)
    batches = [[L.Reading((1.0, 1.0), 0)], [L.Reading((2.0, 2.0), 5)]]                     # the second batch jumps from number 0 to 5: a seq_gap of four
    hub = new_hub(M, [cfg], Manual(), factory=lambda c, x: Fn(on_read=lambda w: batches.pop(0) if batches else []))
    r = hub.start("g", thread=False)
    order = []
    for ring, name in ((r._ring, "rows"), (r._gap_ring, "gaps")):
        ring.extend = lambda items, real=ring.extend, name=name: (order.append(name), real(items))[1]
    for _ in range(3):
        r.step()                                                                           # open, the first batch, the second batch
    assert order == ["rows", "gaps", "rows"], order
    assert [(g.kind, g.missing) for g in hub.read_gaps("g").read.items] == [("seq_gap", 4)]


def chk_backoff(M):
    assert [M.backoff_seconds(i) for i in range(8)] == [1.0, 2.0, 4.0, 8.0, 10.0, 10.0, 10.0, 10.0]
    assert M.backoff_seconds(0, (0.5, 1.5)) == 0.5 and M.backoff_seconds(1, (0.5, 1.5)) == 1.5 and M.backoff_seconds(99, (0.5, 1.5)) == 1.5
    cfg = make_cfg()
    # a device that cannot be reached: the waits grow to the limit and stay there
    clock = Manual()
    hub, r, ev = with_source(M, cfg, Fn(on_open=refuse), clock)
    delays = [r.step() for _ in range(8)]
    assert delays == [1.0, 2.0, 4.0, 8.0, 10.0, 10.0, 10.0, 10.0], delays
    st = r.status()
    assert (st["state"], st["problem"], st["attempt"], st["retry_in_s"]) == ("reconnecting", "refused", 8, 10.0), st
    clock.t += 4 * NS
    assert abs(r.status()["retry_in_s"] - 6.0) < 1e-9, "the time that is left of the wait"
    clock.t += 60 * NS
    assert r.status()["retry_in_s"] == 0.0
    # a connection that opens and drops at once (no rows): the waits go on growing
    hub, r, ev = with_source(M, cfg, Fn(on_read=lambda w: lose()), Manual())
    delays = []
    for _ in range(5):
        assert r.step() == 0.0
        delays.append(r.step())
    assert delays == [1.0, 2.0, 4.0, 8.0, 10.0], delays
    # a connection that gives rows: the waits start again from the shortest
    state = {"n": 0}

    def flaky(w):
        state["n"] += 1
        if state["n"] % 2:
            return [(1.0, 2.0)]
        lose()

    hub, r, ev = with_source(M, cfg, Fn(on_read=flaky), Manual())
    out = []
    for _ in range(4):
        r.step()
        r.step()
        out.append(r.step())
    assert out == [1.0, 1.0, 1.0, 1.0], out
    # a reading of the wrong length is no row: it does not count as "data came"
    state["n"] = 0

    def garbage(w):
        state["n"] += 1
        if state["n"] % 2:
            return [(1.0,)]
        lose()

    hub, r, ev = with_source(M, cfg, Fn(on_read=garbage), Manual())
    out = []
    for _ in range(4):
        r.step()
        r.step()
        out.append(r.step())
    assert out == [1.0, 2.0, 4.0, 8.0] and r.status()["counters"]["rejected"] == 4, (out, r.status()["counters"])
    # the table is the hub's own when it is given
    hub, r, ev = with_source(M, cfg, Fn(on_open=refuse), Manual(), backoff=(0.5, 1.5))
    assert [r.step() for _ in range(3)] == [0.5, 1.5, 1.5]


def chk_watchdog(M):
    cfg = make_cfg(sid="x", rate=200, stall_s=2.0)
    clock = Manual()
    src = Fn(on_read=lambda w: [])
    hub, r, ev = with_source(M, cfg, src, clock)
    assert r.step() == 0.0 and r.state == "connected"
    for dt in (0, NS, 2 * NS - 1):
        clock.t = T0 + dt
        r.step()
        assert r.state == "connected" and hub.watchdog() == [], (dt, r.state)
    assert hub.watchdog(T0 + 2 * NS - 1) == [] and r.state == "connected"
    clock.t = T0 + 2 * NS
    assert hub.watchdog() == ["x"] and r.state == "stalled", "exactly stall_s of silence is a stall"
    assert hub.status("x")["state"] == "stalled" and hub.status("x")["silence_s"] == 2.0 and hub.status("x")["state_text"] == "Connected, but no values have arrived for a while."
    # rows: not stalled any more; the silence that was closed by the row is ONE gap, of the kind stall
    src.on_read = lambda w: [(1.0, 2.0)]
    clock.t = T0 + 2 * NS
    r.step()
    assert r.state == "receiving" and hub.watchdog() == []
    src.on_read = lambda w: []
    clock.t = T0 + 4 * NS - 1
    assert hub.watchdog() == [] and r.state == "receiving"
    clock.t = T0 + 4 * NS
    assert hub.watchdog() == ["x"] and r.state == "stalled"
    src.on_read = lambda w: [(3.0, 4.0)]
    clock.t = T0 + 5 * NS
    r.step()
    gaps = [g for e in ev for g in e.gaps]
    assert len(gaps) == 1, gaps
    (gap,) = gaps
    assert (gap.kind, gap.t_start_ns, gap.t_end_ns, gap.missing) == ("stall", T0 + 2 * NS, T0 + 5 * NS, 599), gap
    assert r.state == "receiving"
    # a connection that is down is never a stall, however long it lasts; nor is one that is still being made
    clock = Manual()
    hub, r, ev = with_source(M, cfg, Fn(on_open=refuse), clock)
    for _ in range(3):
        r.step()
        clock.t += 100 * NS
        assert hub.watchdog() == [] and r.state == "reconnecting", r.state
    # a connection that comes back: the silence is counted from the return, not from the last row before the loss
    clock = Manual()
    k = {"n": 0}

    def row_then_loss(w):
        k["n"] += 1
        if k["n"] == 1:
            return [(1.0, 2.0)]
        if k["n"] == 2:
            lose()
        return []

    hub, r, ev = with_source(M, cfg, Fn(on_read=row_then_loss), clock)
    r.step()
    r.step()
    clock.t = T0 + NS
    assert r.step() == 1.0 and r.state == "reconnecting"
    clock.t = T0 + 100 * NS
    assert r.step() == 0.0 and r.state == "connected"
    assert hub.watchdog(T0 + 102 * NS - 1) == [] and hub.watchdog(T0 + 102 * NS) == ["x"] and r.state == "stalled"
    # a run that has not connected yet is never a stall either: it is "connecting" until the source says it is open
    hub, r, ev = with_source(M, cfg, Fn(on_read=lambda w: []), Manual())
    assert r.state == "connecting" and hub.watchdog(T0 + 100 * NS) == [] and r.state == "connecting"
    # a finished run is never reported
    r.step()
    hub.stop("x")
    assert hub.watchdog(T0 + 99 * NS) == []


def chk_stop_sequence(M):
    cfg = make_cfg(sid="s", rate=200, stall_s=2.0)
    # stopped while the connection is down: the hole becomes a disconnect gap that ends at the stop time, and is published before the end
    clock = Manual()
    state = {"n": 0}

    def read(w):
        state["n"] += 1
        if state["n"] == 1:
            return [(1.0, 2.0)]
        lose()

    hub, r, ev = with_source(M, cfg, Fn(on_read=read, on_open=None), clock)
    r.step()
    r.step()
    clock.t = T0 + 1 * NS
    assert r.step() == 1.0 and r.state == "reconnecting"
    clock.t = T0 + 5 * NS
    during = []

    def at_end(e):
        if e.kind == "end":
            try:
                hub.start("s", thread=False)
                started = True
            except L.LiveError as err:
                started = err.code
            during.append((r.done, started, hub.status("s")["state"]))

    hub.add_listener(at_end)
    assert hub.stop("s") is True
    assert during == [(False, "source_running", "stopped")], "while the end event is told the run is not over yet: no new run may start, so the events of two runs never interleave"
    assert r.done
    gaps = [g for e in ev for g in e.gaps]
    assert len(gaps) == 1, gaps
    (gap,) = gaps
    assert (gap.kind, gap.t_start_ns, gap.t_end_ns, gap.missing) == ("disconnect", T0, T0 + 5 * NS, 999), gap
    assert [e.kind for e in ev][-2:] == ["batch", "end"] and ev[-1].state == "stopped" and ev[-2].gaps == (gap,) and ev[-2].samples == ()
    assert hub.read_gaps("s").read.items == [gap] and hub.status("s")["state"] == "stopped" and hub.status("s")["running"] is False
    n = len(ev)
    assert hub.stop("s") is True and r.step() is None and len(ev) == n, "stopping twice changes nothing, and a finished run does no more steps"
    r.finish()
    assert len(ev) == n, "finish() is idempotent: no second gap, no second end"
    # a run that could not be made stays 'failed' when it is stopped
    hub = new_hub(M, [cfg], factory=lambda c, x: (_ for _ in ()).throw(S.SourceProblem("not_set_up")))
    hub.start("s", thread=False)
    assert hub.status("s")["state"] == "failed" and hub.stop("s") is True and hub.status("s")["state"] == "failed"
    # a silence of stall_s or more at the stop: a stall gap; a shorter one: no gap
    for silence, kinds in ((2 * NS - 1, []), (2 * NS, ["stall"])):
        clock = Manual()
        hub, r, ev = with_source(M, cfg, Fn(on_read=lambda w: [(1.0, 2.0)]), clock)
        r.step()
        r.step()
        r._source.on_read = lambda w: []
        clock.t = T0 + silence
        hub.stop("s")
        assert [g.kind for e in ev for g in e.gaps] == kinds, (silence, [g.kind for e in ev for g in e.gaps])


def chk_rings_and_runs(M):
    cfg = make_cfg(sid="r", rate=200)
    clock = Manual()
    k = {"n": 0}

    def read(w):
        k["n"] += 1
        clock.t = T0 + k["n"] * P
        return [(float(k["n"]), 0.0)]

    hub = new_hub(M, [cfg], clock, factory=lambda c, x: Fn(on_read=read), ring_capacity=100)
    r1 = hub.start("r", thread=False)
    for _ in range(251):
        r1.step()                                                                          # the first step opens: 250 rows
    assert r1.status()["next_seq"] == 250 and hub.status("r")["run"] == 1
    rd = hub.read("r", 0)
    assert (rd.run, rd.read.seq0, rd.read.dropped_before, rd.read.next, rd.read.reset, len(rd.read.items)) == (1, 150, 150, 250, False, 100)
    assert [s.values[0] for s in rd.read.items] == [float(i + 1) for i in range(150, 250)]
    rd = hub.read("r", 200, 10)
    assert (rd.read.seq0, rd.read.dropped_before, rd.read.next, len(rd.read.items)) == (200, 0, 210, 10)
    rd = hub.read("r", 251)
    assert (rd.read.reset, rd.read.seq0, rd.read.dropped_before) == (True, 150, 0), "a cursor ahead of everything: a reader of another run"
    # a read with the run the caller knows
    assert hub.read("r", 200, run=1).read.reset is False
    hub.stop("r")
    # a new start is a new run: new rings, new counters, a number that is one higher; the poll of the old run is told
    r2 = hub.start("r", thread=False)
    assert r2.run == 2 and hub.status("r")["next_seq"] == 0 and hub.status("r")["counters"]["rows"] == 0
    for _ in range(11):
        r2.step()
    rd = hub.read("r", 5, run=1)
    assert (rd.run, rd.read.reset, rd.read.dropped_before, rd.read.seq0, len(rd.read.items)) == (2, True, 0, 0, 10), "the cursor of run 1 is not applied to run 2"
    rd = hub.read("r", 3, run=2)
    assert (rd.run, rd.read.reset, rd.read.seq0, len(rd.read.items)) == (2, False, 3, 7)
    rd = hub.read_gaps("r", 7, run=1)
    assert (rd.run, rd.read.reset, rd.read.next) == (2, True, 0)
    for _ in range(150):
        r2.step()                                                                          # 160 rows in a ring of 100: the oldest still there is number 60
    rd = hub.read("r", 5, run=1)
    assert (rd.run, rd.read.reset, rd.read.seq0, rd.read.dropped_before, len(rd.read.items)) == (2, True, 60, 0, 100), "the reader of another run did not ask for these: nothing was lost for it"
    rd = hub.read("r", 5, run=2)
    assert (rd.read.reset, rd.read.seq0, rd.read.dropped_before) == (False, 60, 55), "a reader of this run that asked for 5 has lost 55"
    hub.stop("r")
    # the answer is never longer than the limit of a poll
    big = new_hub(M, [cfg], clock, factory=lambda c, x: Fn(on_read=lambda w: [(float(i), 0.0) for i in range(2500)]), ring_capacity=5000)
    rr = big.start("r", thread=False)
    rr.step()
    rr.step()
    assert len(big.read("r", 0).read.items) == L.POLL_MAX == 2000 and len(big.read("r", 0, 10**6).read.items) == 2000 and len(big.read("r", 0, 5).read.items) == 5
    big.stop("r")


def chk_listeners(M):
    cfg = make_cfg(sid="l", rate=200)
    clock = Manual()
    k = {"n": 0}

    def read(w):
        k["n"] += 1
        clock.t = T0 + k["n"] * P
        return [(1.0, 2.0)]

    hub = new_hub(M, [cfg], clock, factory=lambda c, x: Fn(on_read=read))
    got, order = [], []

    def boom(event):
        order.append("boom")
        raise RuntimeError("SENTINEL 10.9.8.7:6543")

    def collect(event):
        order.append("collect")
        got.append(event)

    def safely(fn, *a):
        try:
            return fn(*a)
        except RuntimeError as e:
            if "SENTINEL" in str(e):
                raise AssertionError("the exception of a listener came out of the hub") from None
            raise

    hub.add_listener(boom)
    hub.add_listener(collect)
    hub.add_listener(collect)                                                              # the same function twice is one listener
    r = safely(lambda: hub.start("l", thread=False))
    for _ in range(11):
        safely(r.step)
    assert r.state == "receiving" and r.status()["counters"]["rows"] == 10 and r.status()["problem"] is None, "a listener that fails does not stop the run"
    assert [e.kind for e in got] == ["start"] + ["batch"] * 10, [e.kind for e in got]
    assert hub.listener_errors == 11 and order[:4] == ["boom", "collect", "boom", "collect"], (hub.listener_errors, order[:4])
    hub.remove_listener(boom)
    hub.remove_listener(boom)
    safely(r.step)
    assert hub.listener_errors == 11 and len(got) == 12
    # the rings are up to date when a listener is told
    seen = []
    hub.add_listener(lambda e: seen.append((hub.read("l", 0, 2000).read.next, hub.status("l")["next_seq"])) if e.kind == "batch" else None)
    r.step()
    assert seen == [(12, 12)], seen
    hub.stop("l")
    assert got[-1].kind == "end" and got[-1].state == "stopped"
    try:
        hub.add_listener("not a function")
    except L.LiveError as e:
        assert e.code == "sources_invalid"
    else:
        raise AssertionError("a listener that cannot be called was accepted")


def chk_no_leak(M):
    sentinel = "SENTINEL 10.77.66.55:48213 C:\\secret\\name"
    cfg = make_cfg(sid="lines", kind="tcp_lines", rate=10, label="Chest strap A")
    logged = []
    for how in ("open_oserror", "read_oserror", "read_runtime", "factory_runtime"):
        clock = Manual()
        conn = {"open_oserror": lambda ip, port, timeout: (_ for _ in ()).throw(ConnectionRefusedError(10061, sentinel)),
                "read_oserror": lambda ip, port, timeout: _Sock(OSError(10054, sentinel)),
                "read_runtime": lambda ip, port, timeout: _Sock(RuntimeError(sentinel)),
                "factory_runtime": None}[how]

        def factory(c, ctx, conn=conn, how=how):
            if how == "factory_runtime":
                raise RuntimeError(sentinel)
            return S.TcpLinesSource(c, ctx, connector=conn)

        hub = new_hub(M, [cfg], clock, factory=factory, log=logged.append)
        events = []
        hub.add_listener(events.append)
        r = hub.start("lines", thread=False)
        for _ in range(4):
            r.step()
        hub.stop("lines")
        dump = json.dumps([hub.statuses(), [e._asdict() for e in events], logged], default=str, allow_nan=False)
        for secret in ("10.77.66.55", "48213", "SENTINEL", "C:\\\\secret", "secret", "Errno", "WinError", "Traceback"):
            assert secret not in dump, (how, secret)
        st = hub.status("lines")
        assert st["last_error"] in S.PROBLEM_TEXT.values() and st["problem"] in S.PROBLEM_TEXT, (how, st["last_error"])
        assert st["label"] == "Chest strap A" and st["kind_info"]["verification"]["verified"] is False and st["kind_info"]["verification"]["status"] == "unverified"


class _Sock:
    """A socket that fails in recv with the given error."""

    def __init__(self, error):
        self.error = error

    def settimeout(self, t):
        pass

    def recv(self, n):
        raise self.error

    def close(self):
        pass


def chk_stop_joins(M):
    """A source that does not come back from read() cannot be stopped: stop() says so, within the bound it was given, and the run ends when the source comes back."""
    cfg = make_cfg(sid="j", rate=50)
    release, entered = threading.Event(), threading.Event()

    def stuck(w):
        entered.set()
        release.wait(BOUND)
        return []

    hub = M.Hub([cfg], clock=Manual(), factory=lambda c, x: Fn(on_read=stuck), atexit_hook=False)
    r = hub.start("j")
    try:
        wait_for(entered, "the source to be read")
        assert hub.stop("j", join_s=0.05) is False, "a thread that has not ended is not reported as ended"
        assert hub.status("j")["state"] == "stopping" and hub.status("j")["running"] is True
        assert hub.stop_all(join_s=0.05) == ["j"]
    finally:
        release.set()
        r._stop.set()
        r.join(BOUND)                                                                      # also when a check above failed: no thread is left behind
    assert hub.status("j")["state"] == "stopped" and hub.status("j")["running"] is False
    assert not [t for t in threading.enumerate() if t.name.startswith(M.THREAD_PREFIX) and t.is_alive()]


def chk_thread_ends(M):
    cfg = make_cfg(sid="t", rate=50)
    started = threading.Event()
    hub = M.Hub([cfg], clock=Manual(), factory=lambda c, ctx: Fn(on_open=started.set, ctx=ctx), atexit_hook=False)
    r = hub.start("t")
    try:
        wait_for(started, "the source to open")
        assert hub.stop("t", join_s=5.0) is True, "the stop signal ends the thread"
        assert r.thread is not None and not r.thread.is_alive() and hub.status("t")["state"] == "stopped"
    finally:
        r._stop.set()
        r.join(BOUND)
    assert not [t for t in threading.enumerate() if t.name.startswith(M.THREAD_PREFIX) and t.is_alive()]


def chk_closing_gaps(M):
    cfg = make_cfg(sid="c", rate=200, stall_s=2.0)
    clock = Manual()
    n = {"i": 0}

    def read(w):
        n["i"] += 1
        if n["i"] == 1:
            return [(1.0, 2.0)]
        if n["i"] == 2:
            lose()
        clock.t = T0 + 7 * NS
        return [(3.0, 4.0)]

    hub, r, ev = with_source(M, cfg, Fn(on_read=read), clock)
    fin = hub.finisher("c")
    assert fin.finish(T0) == [], "nothing is open before there is a row"
    r.step()
    r.step()
    assert fin.finish(T0 + 2 * NS - 1) == [] and [g.kind for g in fin.finish(T0 + 2 * NS)] == ["stall"], "a silence of stall_s is open at the end of a recording, a shorter one is not"
    clock.t = T0 + NS
    assert r.step() == 1.0 and r.state == "reconnecting"
    gaps = fin.finish(T0 + 5 * NS)
    assert [(g.kind, g.t_start_ns, g.t_end_ns, g.missing) for g in gaps] == [("disconnect", T0, T0 + 5 * NS, 999)], gaps
    assert fin.finish(T0 + 5 * NS) == gaps, "asking does not use anything up"
    assert r.status()["counters"]["gaps"] == 0 and hub.read_gaps("c").read.items == [] and r.state == "reconnecting" and not [e for e in ev if e.gaps], "the run is not changed"
    r.step()
    r.step()
    real = [g for e in ev for g in e.gaps]
    assert [(g.kind, g.t_start_ns, g.t_end_ns) for g in real] == [("disconnect", T0, T0 + 7 * NS)], "the run goes on and makes its own gap when the connection is back"
    hub.stop("c")
    assert fin.finish(T0 + 99 * NS) == [], "a run that is over has told its closing gaps in its events"
    assert H_never(M).finish(T0) == []


def H_never(M):
    return M.Hub([make_cfg(sid="n")], clock=Manual(), atexit_hook=False).finisher("n")


CENTRAL = {"closing_gaps": chk_closing_gaps, "fault_plan": chk_fault_plan, "backoff": chk_backoff, "watchdog": chk_watchdog, "stop_sequence": chk_stop_sequence, "rings_and_runs": chk_rings_and_runs,
           "gaps_first": chk_gaps_first, "listeners": chk_listeners, "no_leak": chk_no_leak, "stop_joins": chk_stop_joins, "thread_ends": chk_thread_ends}

# (central check, text in the source, what to put in its place): each change is a mistake that a plausible edit could make
MUTATIONS = [
    ("fault_plan", "            self._stream.lost(now)\n", "            pass\n"),
    ("fault_plan", "        now = self._clock.now_ns()                               # the arrival time of the batch", "        now = self._life_ns                                      # stale"),
    ("fault_plan", "if self._stream.check_stall(now):\n                    self._state = \"stalled\"", "if self._stream.check_stall(now):\n                    pass"),
    ("watchdog", "            self._stream.resumed(now)\n", "            pass\n"),
    ("backoff", "return float(table[min(attempt, len(table) - 1)])", "return float(table[attempt % len(table)])"),
    ("backoff", "            self._attempt += 1\n", "            self._attempt += 0\n"),
    ("backoff", "self._problem, self._retry_at = None, None", "self._problem, self._retry_at, self._attempt = None, None, 0"),
    ("backoff", "                if samples:\n                    self._attempt = 0                            # rows arrived: the next loss starts the waits again from the shortest\n",
     "                self._attempt = 0\n                if samples:\n"),
    ("backoff", "                if samples:\n                    self._attempt = 0                            # rows arrived: the next loss starts the waits again from the shortest\n",
     "                if samples:\n"),
    ("backoff", "self._retry_at = now + round(delay * NS)", "self._retry_at = now + round(delay)"),
    ("backoff", "delay = backoff_seconds(self._attempt, self._backoff)", "delay = backoff_seconds(0, self._backoff)"),
    ("watchdog", "return [r.cfg.id for r in runners if not r.done and r.check_stall(now_ns)]", "return [r.cfg.id for r in runners if not r.done]"),
    ("watchdog", "            if self._finishing or self._done or self._stream is None or self._phase != \"read\":\n                return False", "            if self._finishing or self._done or self._stream is None:\n                return False"),
    ("watchdog", "            if stalled and self._state in (\"connected\", \"receiving\"):\n                self._state = \"stalled\"", "            if stalled and self._state in (\"connected\", \"receiving\"):\n                pass"),
    ("watchdog", "            stalled = self._stream.check_stall(now)\n            if stalled", "            stalled = False\n            if stalled"),
    ("stop_sequence", "                    self._stream.finish(now)\n", "                    pass\n"),
    ("stop_sequence", "            self._state = \"failed\" if self._failed else \"stopped\"", "            self._state = \"stopped\""),
    ("stop_sequence", "            self._emit(Event(\"end\", self.cfg.id, self.run, now, (), (), state))", "            pass"),
    ("stop_sequence", "            if self._finishing or self._done:\n                return\n            self._finishing = True", "            self._finishing = True"),
    ("stop_sequence", "            self._finishing = True\n        try:\n            try:\n                now = self._clock.now_ns()", "            self._finishing = self._done = True\n        try:\n            try:\n                now = self._clock.now_ns()"),
    ("closing_gaps", "            twin = copy.deepcopy(self._stream)", "            twin = self._stream"),
    ("rings_and_runs", "if run is not None and run != runner.run:", "if False:"),
    ("rings_and_runs", "return HubRead(runner.run, r._replace(dropped_before=0, reset=True))", "return HubRead(runner.run, r._replace(dropped_before=0))"),
    ("rings_and_runs", "return HubRead(runner.run, r._replace(dropped_before=0, reset=True))", "return HubRead(runner.run, r._replace(reset=True))"),
    ("gaps_first", "        if gaps:\n            self._gap_ring.extend(gaps)                          # gaps first: a page never sees the row after a hole before it knows about the hole\n        if samples:\n            self._ring.extend(samples)\n",
     "        if samples:\n            self._ring.extend(samples)\n        if gaps:\n            self._gap_ring.extend(gaps)\n"),
    ("rings_and_runs", "run = self._runs.get(source_id, 0) + 1", "run = 1"),
    ("rings_and_runs", "limit = live.POLL_MAX if max_items is None else min(max_items, live.POLL_MAX)", "limit = live.POLL_MAX if max_items is None else max_items"),
    ("rings_and_runs", "capacity = self._ring_capacity or live.ring_capacity(cfg.rate_hz)", "capacity = live.ring_capacity(cfg.rate_hz)"),
    ("listeners", "            except Exception:                                    # noqa: BLE001 - a listener that fails must not stop the run", "            except KeyError:"),
    ("listeners", "            if fn not in self._listeners:\n                self._listeners = self._listeners + (fn,)", "            self._listeners = self._listeners + (fn,)"),
    ("listeners", "        if samples:\n            self._ring.extend(samples)\n", "        if False:\n            self._ring.extend(samples)\n"),
    ("no_leak", "\"source_counters\": dict(source_counters or {}),", "\"source_counters\": dict(source_counters or {}), \"host\": getattr(cfg, \"settings\", {}).get(\"host\"),"),
    ("no_leak", "self._log(f\"Live source {self.cfg.id}: {problem.text}\")", "self._log(f\"Live source {self.cfg.id}: {problem.text} {self.cfg.settings}\")"),
    ("stop_joins", "return runner.join(self._join_s if join_s is None else join_s)", "return True"),
    ("stop_joins", "            elif not r.join(max(0.0, deadline - time.monotonic())):\n                left.append(r.cfg.id)", "            else:\n                r.join(0.0)"),
    ("thread_ends", "                self._state = \"stopping\"\n        self._stop.set()\n", "                self._state = \"stopping\"\n"),
]


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.live_hub_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module
    try:
        exec(compile(SOURCE.replace(needle, replacement), "live_hub_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


class Mutations(unittest.TestCase):
    """The checks are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(H0)

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]!r}"):
                mutant = load_mutant(needle, replacement)
                with self.assertRaises(AssertionError, msg=f"the check {name!r} did not notice the change {replacement!r}"):
                    CENTRAL[name](mutant)

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CENTRAL) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")


# ---------------------------------------------------------------------------------------------------------------------------------
# the plain parts
# ---------------------------------------------------------------------------------------------------------------------------------
PATH_LIKE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private|dev)/)")
IP_LIKE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\b[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){3,}\b|:\d{2,5}\b")
DEVICE_CLAIM = re.compile(r"(?<!not yet )(?<!not )\b(?:works?\s+with|supports?|supported|compatible|tested\s+with|certified|verified|validated|guaranteed|approved)\b", re.IGNORECASE)
PRODUCTS = re.compile(r"\b(?:neon|pupil|empatica|polar|garmin|fitbit|apple|samsung|shimmer|muse|emotiv|openbci|arduino|esp32|raspberry|tobii|biopac|e4|h10|companion|labrecorder)\b", re.IGNORECASE)

PINNED_STATES = {
    "idle": "Not started.",
    "connecting": "Connecting to the source.",
    "connected": "Connected. No values have arrived yet.",
    "receiving": "Receiving values.",
    "stalled": "Connected, but no values have arrived for a while.",
    "reconnecting": "The connection is down. GazeWake tries again after a short wait.",
    "stopping": "Stopping.",
    "stopped": "Stopped.",
    "failed": "This source could not be started, or it can no longer go on.",
}


class Plain(unittest.TestCase):
    def test_the_names_and_numbers(self):
        self.assertEqual(H0.STATES, ("idle", "connecting", "connected", "receiving", "stalled", "reconnecting", "stopping", "stopped", "failed"))
        self.assertEqual(H0.EVENT_KINDS, ("start", "batch", "end"))
        self.assertEqual(H0.BACKOFF_S, (1.0, 2.0, 4.0, 8.0, 10.0))
        self.assertEqual((H0.POLL_S, H0.GAP_RING), (0.25, 1000))
        self.assertEqual(H0.HUB_CODES, ("source_unknown", "source_running", "hub_closed", "sources_invalid", "run_invalid"))
        self.assertTrue(set(H0.HUB_CODES).isdisjoint(L.CODES), "the hub's codes are its own: live.CODES is not the hub's to extend")
        for code in H0.HUB_CODES:
            self.assertRegex(code, contract.CODE_RE)

    def test_the_backoff_function(self):
        chk_backoff(H0)
        for bad in (-1, 1.5, "1", None, True):
            with self.assertRaises(L.LiveError) as cm:
                H0.backoff_seconds(bad)
            self.assertEqual(cm.exception.code, "run_invalid")

    def test_every_state_sentence_is_pinned_and_plain(self):
        self.assertEqual(H0.STATE_TEXT, PINNED_STATES, "a deliberate change of wording needs the literals of this test edited too")
        self.assertEqual(set(H0.STATE_TEXT), set(H0.STATES))
        texts = list(H0.STATE_TEXT.values()) + [H0._UNKNOWN]
        contract.assert_ok(contract.check_banned_words(texts, where="hub text"))
        contract.assert_ok(contract.check_hedged(texts, where="hub text"))
        for t in texts:
            for rx in (PATH_LIKE, IP_LIKE, DEVICE_CLAIM, PRODUCTS):
                self.assertIsNone(rx.search(t), t)
            self.assertTrue(t[0].isupper() and t.endswith(".") and t.isascii(), t)

    def test_the_text_constants_of_the_module_have_no_banned_word_and_no_device_claim(self):
        tree = ast.parse(SOURCE)
        texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value.split()) >= 4]
        self.assertGreater(len(texts), 8)
        contract.assert_ok(contract.check_banned_words(texts, where="live_hub.py"))
        for t in texts:
            self.assertIsNone(DEVICE_CLAIM.search(t), t)

    def test_the_hub_refuses_what_it_cannot_use(self):
        cfgs = make_cfgs(source_dict("a"), source_dict("b"))
        for bad in (5, [object()], [cfgs[0], cfgs[0]], list(cfgs) * 5, [dict(id="a")], None):
            with self.assertRaises(L.LiveError) as cm:
                H0.Hub(bad)
            self.assertEqual(cm.exception.code, "sources_invalid", bad)
        for kw in ({"backoff": ()}, {"backoff": [1.0]}, {"backoff": (-1.0,)}, {"backoff": (True,)}, {"backoff": (1.0, float("nan"))}, {"poll_s": 0}, {"poll_s": 61}, {"poll_s": True}, {"join_s": -1},
                   {"join_s": 601}, {"ring_capacity": 0}, {"ring_capacity": True}, {"ring_capacity": L.MAX_RING_CAPACITY + 1}):
            with self.assertRaises(L.LiveError, msg=kw) as cm:
                H0.Hub(cfgs, **kw)
            self.assertEqual(cm.exception.code, "sources_invalid")
        hub = H0.Hub([], atexit_hook=False)
        self.assertEqual((hub.ids(), hub.statuses(), hub.banner(), hub.clock, hub.drift_ns(), hub.stop_all(), hub.watchdog()), ((), [], None, None, None, [], []))

    def test_the_limits_of_the_settings_are_inclusive_on_both_sides(self):
        cfgs = make_cfgs(source_dict("a"))
        for kw in ({"poll_s": 60}, {"poll_s": 0.001}, {"join_s": 0}, {"join_s": 600}, {"ring_capacity": 1}, {"ring_capacity": L.MAX_RING_CAPACITY}, {"backoff": (0,)}, {"backoff": (3600,)},
                   {"backoff": (1, 2.5)}):
            H0.Hub(cfgs, atexit_hook=False, **kw)
        for kw in ({"poll_s": 60.0001}, {"poll_s": 0}, {"join_s": 600.0001}, {"join_s": -0.0001}, {"ring_capacity": L.MAX_RING_CAPACITY + 1}, {"backoff": (3600.0001,)}, {"backoff": (-0.0001,)}):
            with self.assertRaises(L.LiveError):
                H0.Hub(cfgs, atexit_hook=False, **kw)
        H0.Hub(make_cfgs(*[source_dict(f"s{i}", rate=10) for i in range(L.MAX_SOURCES)]), atexit_hook=False)
        with self.assertRaises(L.LiveError):
            H0.Hub(make_cfgs(*[source_dict(f"s{i}", rate=10) for i in range(L.MAX_SOURCES)]) + make_cfgs(source_dict("extra")), atexit_hook=False)

    def test_the_sentences_of_the_refusals_are_pinned_word_for_word(self):
        cfgs = make_cfgs(source_dict("a"))
        hub = new_hub(H0, cfgs)

        def message(fn, *args, **kw):
            with self.assertRaises(L.LiveError) as cm:
                fn(*args, **kw)
            return cm.exception.code, str(cm.exception)

        self.assertEqual(message(H0.Hub, 5), ("sources_invalid", "The list of sources is not usable."))
        self.assertEqual(message(hub.add_listener, 5), ("sources_invalid", "A listener must be a function."))
        self.assertEqual(message(H0.backoff_seconds, -1), ("run_invalid", "The number of the attempt is not usable."))
        self.assertEqual(message(hub.start, "zz"), ("source_unknown", "That source is not in live.json."))
        hub.start("a", thread=False)
        self.assertEqual(message(hub.start, "a"), ("source_running", "This source is already running."))
        self.assertEqual(message(hub.read, "a", 0, run="x"), ("run_invalid", "The number of the run is not usable."))
        self.assertEqual(message(hub.read, "a", -1), ("cursor_invalid", "The place to read from is not a whole number of zero or more."))
        self.assertEqual(message(hub.read, "a", 0, 1.5), ("cursor_invalid", "The place to read from is not a whole number of zero or more."))
        hub.close()
        self.assertEqual(message(hub.start, "a"), ("hub_closed", "Live input has been shut down."))
        for _, text in [message(hub.start, "a"), message(hub.start, "zz")]:
            self.assertNotIn("a'", text)

    def test_hostile_values_from_a_browser_give_a_live_error_and_nothing_else(self):
        hub = new_hub(H0, make_cfgs(source_dict("a")))
        ids = ["\ud800", "\x00", "x" * 10_000, "a\n", " a", "A", "a" * 25, "\u202e", "a\u0000", b"a", ("a",), {"a": 1}, float("nan"), 10 ** 30, None, True]
        for fn in (hub.start, hub.stop, hub.status, hub.read, hub.read_gaps, hub.runner, hub.config, hub.finisher):
            for bad in ids:
                with self.assertRaises(L.LiveError, msg=(fn.__name__, bad)) as cm:
                    fn(bad)
                self.assertEqual((cm.exception.code, str(cm.exception)), ("source_unknown", H0._UNKNOWN))
        cursors = [10 ** 30, float("inf"), float("-inf"), float("nan"), -1, 1.5, "1", None, True, [0], {"a": 1}, 2 ** 62 + 1, -(2 ** 62), "\ud800", b"0"]
        maxes = [0, -1, 1.5, float("inf"), float("nan"), "5", True, [1], b"1", "\ud800"]
        runs = ["1", True, 1.0, float("nan"), float("inf"), [1], b"1", "\ud800"]
        for started in (False, True):
            if started:
                hub.start("a", thread=False)
            for fn in (hub.read, hub.read_gaps):
                for cur in cursors:
                    with self.assertRaises(L.LiveError, msg=(started, fn.__name__, cur)) as cm:
                        fn("a", cur)
                    self.assertEqual(cm.exception.code, "cursor_invalid")
                for mx in maxes:
                    with self.assertRaises(L.LiveError, msg=(started, fn.__name__, mx)) as cm:
                        fn("a", 0, mx)
                    self.assertEqual(cm.exception.code, "cursor_invalid")
                for run in runs:
                    with self.assertRaises(L.LiveError, msg=(started, fn.__name__, run)) as cm:
                        fn("a", 0, 10, run=run)
                    self.assertEqual(cm.exception.code, "run_invalid")
                self.assertEqual(len(fn("a", 0, 10 ** 30).read.items), 0, "a limit that is too large is cut down, not refused")
                self.assertEqual(fn("a", 0, 5, run=10 ** 30).read.reset, started, "a run number that does not exist is a stale run (only when a run exists)")
        with self.assertRaises(L.LiveError):
            hub.start("a", thread=False)

    def test_unknown_ids_are_a_refusal_with_a_code_and_a_fixed_sentence(self):
        hub = new_hub(H0, make_cfgs(source_dict("a")))
        for call in (lambda i: hub.start(i), lambda i: hub.stop(i), lambda i: hub.status(i), lambda i: hub.read(i), lambda i: hub.read_gaps(i), lambda i: hub.config(i), lambda i: hub.runner(i)):
            for bad in ("zzz", "", None, 5, ["a"], "A"):
                with self.assertRaises(L.LiveError) as cm:
                    call(bad)
                self.assertEqual((cm.exception.code, str(cm.exception)), ("source_unknown", H0._UNKNOWN))

    def test_a_source_that_was_never_started_is_idle(self):
        cfgs = make_cfgs(source_dict("a"), source_dict("b", kind="tcp_lines", rate=10, label="Strap"))
        hub = new_hub(H0, cfgs)
        self.assertEqual(hub.ids(), ("a", "b"))
        st = hub.statuses()
        self.assertEqual([s["id"] for s in st], ["a", "b"])
        for s in st:
            self.assertEqual((s["state"], s["state_text"], s["running"], s["run"], s["next_seq"], s["last_error"], s["problem"], s["silence_s"], s["retry_in_s"]),
                             ("idle", "Not started.", False, 0, 0, None, None, None, None))
            self.assertEqual(s["counters"], dict.fromkeys(("rows", "repaired", "duplicate", "late", "nonfinite", "rejected", "gaps", "missing"), 0))
            json.dumps(s, allow_nan=False)
        self.assertEqual(st[0]["kind_info"]["verification"], {"status": "synthetic", "verified": True, "text": L.VERIFICATION_TEXT["synthetic"]})
        self.assertEqual(st[1]["kind_info"]["verification"], {"status": "unverified", "verified": False, "text": L.VERIFICATION_TEXT["unverified"]})
        self.assertEqual(hub.banner(), L.BANNER_TEXT)
        self.assertEqual((st[1]["label"], st[1]["rate_hz"], [c["label"] for c in st[1]["channels"]]), ("Strap", 10.0, ["Ch1", "Ch2"]))
        rd = hub.read("a", 0)
        self.assertEqual((rd.run, rd.read), (0, L.RingRead(0, [], 0, 0, False)))
        for bad in (-1, 1.5, "0", True):
            with self.assertRaises(L.LiveError) as cm:
                hub.read("a", bad)
            self.assertEqual(cm.exception.code, "cursor_invalid")
        with self.assertRaises(L.LiveError):
            hub.read("a", 0, 0)
        self.assertEqual(hub.stop("a"), True)

    def test_importing_the_hub_does_not_read_a_clock_and_a_hub_without_a_start_creates_nothing(self):
        hub = H0.Hub(make_cfgs(source_dict("a")), atexit_hook=True)
        self.assertEqual((hub.clock, hub._atexit_set, hub.drift_ns()), (None, False, None))
        with mock.patch("atexit.register") as reg:
            self.assertEqual(hub.close(), [])
        reg.assert_not_called()

    def test_atexit_is_registered_at_the_first_start_only_and_removed_by_close(self):
        cfgs = make_cfgs(source_dict("a"), source_dict("b"))
        with mock.patch("atexit.register") as reg, mock.patch("atexit.unregister") as unreg:
            hub = new_hub(H0, cfgs, atexit_hook=True)
            reg.assert_not_called()
            hub.start("a", thread=False)
            hub.start("b", thread=False)
            self.assertEqual(reg.call_count, 1)
            self.assertEqual(reg.call_args.args[0], hub.close)
            self.assertEqual(hub.close(), [])
            unreg.assert_called_once_with(hub.close)
            with self.assertRaises(L.LiveError) as cm:
                hub.start("a", thread=False)
            self.assertEqual(cm.exception.code, "hub_closed")
        with mock.patch("atexit.register") as reg:
            hub = new_hub(H0, cfgs, atexit_hook=False)
            hub.start("a", thread=False)
            reg.assert_not_called()

    def test_the_hub_has_no_clock_sleep_print_socket_or_file_of_its_own(self):
        tree = ast.parse(SOURCE)
        names = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        attrs = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        for forbidden in ("print", "open", "exec", "eval", "__import__"):
            self.assertNotIn(forbidden, names, forbidden)
        for forbidden in ("sleep", "mkdir", "write_text", "write_bytes", "socket", "connect", "recv", "send", "sendall", "import_module", "getenv", "system", "Popen",
                          "perf_counter", "time", "time_ns", "perf_counter_ns"):
            self.assertNotIn(forbidden, attrs, forbidden)
        imported = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imported |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.level == 0:
                imported.add((n.module or "").split(".")[0])
        self.assertEqual(imported - {"__future__"}, {"atexit", "copy", "threading", "time", "typing"})
        self.assertTrue(imported <= set(sys.stdlib_module_names))
        text_calls = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "time"]
        self.assertEqual(sorted({n.attr for n in text_calls}), ["monotonic", "perf_counter_ns", "time_ns"], "the hub reads the clocks of the PC in three places only (defaults, and the join deadline)")
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == "time":
                self.assertEqual(n.func.attr, "monotonic", "only the deadline of a join is a call")


# ---------------------------------------------------------------------------------------------------------------------------------
# a run, driven by hand
# ---------------------------------------------------------------------------------------------------------------------------------
class FaultPlan(unittest.TestCase):
    """Exit criterion 2 through the hub: the faults of a 60 s, 200 Hz source, judged against the answers that live_oracle worked out from the plan."""

    def test_the_plan_with_a_counter_and_without(self):
        chk_fault_plan(H0)

    def test_the_numbers_of_the_plan_are_the_ones_of_the_specification(self):
        truth = O.fault_plan_truth(counter=True)
        self.assertEqual([(g[0], g[3]) for g in truth["gaps"]], [("seq_gap", 50), ("stall", 600), ("seq_gap", 2), ("disconnect", 800)])
        self.assertEqual((truth["raw_rows"], truth["export_rows"]), (10_555, 10_552), "10,555 raw rows; 5 duplicates and 2 late rows stay out of the file; four gap rows are in it")
        truth = O.fault_plan_truth(counter=False)
        self.assertEqual([g[0] for g in truth["gaps"]], ["time_gap", "stall", "disconnect"])
        self.assertEqual((truth["raw_rows"], truth["export_rows"]), (10_550, 10_553))

    def test_a_loss_gives_one_disconnect_gap_that_ends_with_the_first_row_after_the_return(self):
        hub, runner, events, seen, delays = run_plan(H0, True)
        gaps = [g for e in events for g in e.gaps]
        (gap,) = [g for g in gaps if g.kind == "disconnect"]
        self.assertEqual((gap.t_start_ns, gap.t_end_ns, gap.missing), (T0 + 9999 * P, T0 + 10800 * P, 800))
        batch = [e for e in events if gap in e.gaps][0]
        self.assertEqual(len(batch.samples), 1, "the gap and the row that closed it are told in one event")
        self.assertEqual(batch.samples[0].t_ns, gap.t_end_ns)

    def test_the_gap_rows_break_the_line_in_the_exported_file(self):
        hub, runner, events, seen, delays = run_plan(H0, True)
        samples = [s for e in events for s in e.samples]
        gaps = [g for e in events for g in e.gaps]
        text = O.csv_text(L.signals_header(make_cfg(rate=200).channels), list(L.export_rows(samples, gaps)))
        sf = signals.parse_signals(text.encode("utf-8"), "UTC", name="simulated_plan")
        self.assertFalse([n for n in sf.notes if "same time" in n or "skipped" in n.lower()], sf.notes)
        track = sf[0]
        self.assertEqual(len(track.t_ns), O.fault_plan_truth(counter=True)["export_rows"])
        self.assertEqual(sum(1 for v in track.v if math.isnan(v)), 4 + 4, "four gap rows and the four values that were not numbers")

    def test_a_loss_of_four_seconds_is_no_stall_and_a_stall_is_no_loss(self):
        hub, runner, events, seen, delays = run_plan(H0, True)
        self.assertEqual(seen["stalled"], 5)
        self.assertEqual(runner.status()["state"], "stopped")


class Jitter(unittest.TestCase):
    def test_a_fifth_of_a_period_of_jitter_makes_no_gap_and_a_burst_of_the_same_rows_none_either(self):
        for seed in (1, 2, 3):
            clock = Manual(T0)
            arrivals = O.jitter_arrivals(seed, 2000, fraction=0.2)
            it = iter(arrivals)

            def read(w):
                clock.t = max(clock.t, next(it))
                return [(1.0, 2.0)]

            hub, r, ev = with_source(H0, make_cfg(rate=200), Fn(on_read=read), clock)
            for _ in range(2001):
                r.step()
            c = r.status()["counters"]
            self.assertEqual((c["rows"], c["gaps"], c["repaired"]), (2000, 0, 0), seed)

    def test_the_control_a_silence_of_three_periods_is_a_gap(self):
        clock = Manual(T0)
        times = iter([T0 + P, T0 + 2 * P, T0 + 5 * P, T0 + 6 * P])

        def read(w):
            clock.t = next(times)
            return [(1.0, 2.0)]

        hub, r, ev = with_source(H0, make_cfg(rate=200), Fn(on_read=read), clock)
        for _ in range(5):
            r.step()
        self.assertEqual([(g.kind, g.missing) for e in ev for g in e.gaps], [("time_gap", 2)])


class Clocks(unittest.TestCase):
    """Exit criterion 1 through the hub: a wall clock that changes every 15.625 ms and a performance counter of 100 ns."""

    def run_hub(self, steps):
        fc = O.FakeClocks(tick=O.TICK)
        hub = H0.Hub([make_cfg(sid="sim", rate=200)], wall_ns=fc.wall, perf_ns=fc.perf, wait=Waits(), atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        r = hub.start("sim", thread=False)
        self.assertTrue(hub.clock.exact)
        base = (fc.t // 100 + 1) * 100
        fc.t = base
        r.step()                                                                           # connects: the source's start is this time
        for k in steps:
            fc.t = base + k * P
            r.step()
        return hub, r, events

    def test_2000_rows_strictly_increasing_none_repaired_in_batches_of_one(self):
        hub, r, events = self.run_hub(range(2000))
        samples = [s for e in events for s in e.samples]
        self.assertEqual(len(samples), 2000)
        self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(samples, samples[1:])))
        self.assertEqual(r.status()["counters"]["repaired"], 0)
        self.assertEqual(len({s.t_ns for s in samples}), 2000, "no two rows have the same time (the stamps of the 15.625 ms clock would repeat 1,359 times)")
        self.assertIn(len({O.quantised(s.t_ns) for s in samples}), (640, 641), "the same rows read off the coarse wall clock would have about 640 different stamps: the hub does not use it")
        self.assertGreater(O.quantised_stamps_repaired(2000, first=0, base=samples[0].t_ns - 1000), 1300, "the control: stamps from the coarse clock would have needed that many repairs")

    def test_2000_rows_in_batches_of_seven_and_exact_repaired_counts(self):
        steps = list(range(0, 1996, 7)) + [1999]                                           # 0, 7, ... 1995, then 1999: batches of 1, 7 x 285, 4
        hub, r, events = self.run_hub(steps)
        sizes = [len(e.samples) for e in events if e.kind == "batch"]
        self.assertEqual(sizes, [1] + [7] * 285 + [4])
        samples = [s for e in events for s in e.samples]
        self.assertEqual(len(samples), 2000)
        self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(samples, samples[1:])))
        self.assertEqual(r.status()["counters"]["repaired"], O.repaired_in_batches(sizes))
        self.assertEqual(O.repaired_in_batches(sizes), 285 * 6 + 3)
        self.assertTrue(all(b.t_ns - a.t_ns == P for a, b in zip(samples, samples[1:])), "the rows of a batch are spread back onto their periods")

    def test_the_times_follow_the_anchored_clock_not_the_wall_clock(self):
        fc = O.FakeClocks(tick=O.TICK)
        hub = H0.Hub([make_cfg(sid="sim", rate=200)], wall_ns=fc.wall, perf_ns=fc.perf, wait=Waits(), atexit_hook=False)
        r = hub.start("sim", thread=False)
        fc.t += 3600 * NS
        fc.step = 7 * NS                                                                   # the PC clock is set 7 s forward while the program runs (NTP)
        r.step()
        r.step()
        first = hub.read("sim").read.items[0]
        self.assertAlmostEqual(first.t_ns, fc.true_wall(), delta=2_000_000, msg="the row is where the anchor says, not where the stepped wall clock says")
        self.assertAlmostEqual(hub.drift_ns(), 7 * NS, delta=2_000_000)


class Watchdog(unittest.TestCase):
    def test_the_watchdog(self):
        chk_watchdog(H0)

    def test_silence_before_the_first_row_is_counted_from_the_connect(self):
        clock = Manual()
        hub, r, ev = with_source(H0, make_cfg(sid="x", rate=200, stall_s=5.0), Fn(on_read=lambda w: []), clock)
        r.step()
        self.assertEqual(hub.watchdog(T0 + 5 * NS - 1), [])
        self.assertEqual(hub.watchdog(T0 + 5 * NS), ["x"])

    def test_the_default_stall_time_follows_the_rate(self):
        for rate, limit in ((200, 2.0), (1, 10.0)):
            cfg = make_cfg(sid="x", rate=rate)
            self.assertEqual(cfg.stall_s, limit)
            clock = Manual()
            hub, r, ev = with_source(H0, cfg, Fn(on_read=lambda w: []), clock)
            r.step()
            self.assertEqual(hub.watchdog(T0 + round(limit * NS) - 1), [])
            self.assertEqual(hub.watchdog(T0 + round(limit * NS)), ["x"])


class Backoff(unittest.TestCase):
    def test_the_waits(self):
        chk_backoff(H0)

    def test_the_hub_only_returns_the_wait_and_the_thread_does_the_waiting(self):
        hub, r, ev = with_source(H0, make_cfg(), Fn(on_open=refuse), Manual())
        waits = hub._wait
        self.assertEqual([r.step() for _ in range(2)], [1.0, 2.0])
        self.assertEqual(waits.calls, [], "step() never waits by itself")

    def test_a_loss_after_rows_starts_again_from_one_second_and_the_gap_is_closed_by_the_next_row(self):
        clock = Manual()
        n = {"i": 0}

        def read(w):
            n["i"] += 1
            if n["i"] in (3, 4):
                lose()
            clock.t += P
            return [(float(n["i"]), 0.0)]

        hub, r, ev = with_source(H0, make_cfg(rate=200, stall_s=60.0), Fn(on_read=read), clock)
        out = [r.step() for _ in range(7)]
        self.assertEqual(out, [0.0, 0.0, 0.0, 1.0, 0.0, 2.0, 0.0], "the second loss comes before any row: the wait grows (open, row, row, LOST, open, LOST, open)")
        self.assertEqual([x.kind for x in ev if x.gaps], [])
        r.step()
        self.assertEqual([(g.kind, g.t_start_ns, g.t_end_ns) for x in ev for g in x.gaps], [("disconnect", T0 + 2 * P, T0 + 3 * P)])


class Failures(unittest.TestCase):
    def test_a_public_name_is_a_final_failure_and_no_socket_is_made(self):
        cfg = make_cfg(sid="lines", kind="tcp_lines", rate=10, host="device.example.test", port=4321)
        hub = new_hub(H0, [cfg], resolver=lambda name: ["8.8.8.8"])
        events = []
        hub.add_listener(events.append)
        with mock.patch("socket.socket", side_effect=AssertionError("a socket was made")), mock.patch("socket.create_connection", side_effect=AssertionError("connected")):
            r = hub.start("lines", thread=False)
            self.assertEqual(r.step(), None)
        st = hub.status("lines")
        self.assertEqual((st["state"], st["problem"], st["last_error"], st["running"]), ("failed", "not_local", S.PROBLEM_TEXT["not_local"], False))
        self.assertEqual([e.kind for e in events], ["start", "end"])
        self.assertEqual(events[-1].state, "failed")
        self.assertIsNone(r.step(), "a finished run does nothing more")
        self.assertEqual(hub.stop("lines"), True)
        self.assertEqual(hub.status("lines")["state"], "failed", "stopping a failed run does not turn it into a quiet 'stopped'")

    def test_a_kind_that_is_not_set_up_is_a_failed_run_not_an_exception(self):
        cfg = make_cfg(sid="strap", kind="lsl", rate=10)
        with mock.patch.dict(sys.modules, {"gazewake.live_adapters": None}):
            hub = new_hub(H0, [cfg], atexit_hook=False)
            events = []
            hub.add_listener(events.append)
            r = hub.start("strap")                                                         # with a thread requested: none is started for a run that cannot be made
            self.assertIsNone(r.thread)
        st = hub.status("strap")
        self.assertEqual((st["state"], st["problem"], st["last_error"], st["running"]), ("failed", "not_set_up", S.PROBLEM_TEXT["not_set_up"], False))
        self.assertEqual([e.kind for e in events], ["start", "end"])
        self.assertEqual(st["kind_info"]["verification"]["status"], "unverified")
        r2 = hub.start("strap", thread=False)                                              # the failed run is over: a new start is allowed (and fails the same way)
        self.assertEqual(r2.run, 2)

    def test_a_factory_that_fails_or_returns_a_strange_object(self):
        cfg = make_cfg()
        for factory, code in ((lambda c, x: (_ for _ in ()).throw(RuntimeError("SENTINEL")), "unexpected"), (lambda c, x: object(), "unexpected"),
                              (lambda c, x: (_ for _ in ()).throw(S.SourceProblem("bad_settings")), "bad_settings"), (lambda c, x: (_ for _ in ()).throw(L.LiveError("x", "kind_invalid")), "bad_settings")):
            hub = new_hub(H0, [cfg], factory=factory)
            r = hub.start("demo", thread=False)
            st = hub.status("demo")
            self.assertEqual((st["state"], st["problem"], r.done), ("failed", code, True), code)
            self.assertNotIn("SENTINEL", json.dumps(st))
            self.assertEqual(st["counters"]["rows"], 0)

    def test_an_exception_of_any_kind_in_open_or_read_is_a_fixed_sentence_and_a_state(self):
        for where in ("open", "read"):
            clock = Manual()
            err = RuntimeError("SENTINEL 10.9.8.7:1234 C:\\secret")
            src = Fn(on_open=(lambda: (_ for _ in ()).throw(err)) if where == "open" else None, on_read=(lambda w: (_ for _ in ()).throw(err)) if where == "read" else None)
            hub, r, ev = with_source(H0, make_cfg(), src, clock)
            out = [r.step() for _ in range(4)]
            st = hub.status("demo")
            self.assertEqual((st["state"], st["problem"], st["last_error"]), ("reconnecting", "unexpected", S.PROBLEM_TEXT["unexpected"]), where)
            self.assertNotIn("SENTINEL", json.dumps(st))
            self.assertEqual(out, {"open": [1.0, 2.0, 4.0, 8.0], "read": [0.0, 1.0, 0.0, 2.0]}[where], where)

    def test_a_source_that_cannot_be_closed_is_not_a_reason_to_stop(self):
        def bad_close():
            raise RuntimeError("SENTINEL")

        hub, r, ev = with_source(H0, make_cfg(), Fn(on_read=lambda w: lose(), on_close=bad_close), Manual())
        r.step()
        self.assertEqual(r.step(), 1.0)
        self.assertEqual(hub.stop("demo"), True)
        self.assertEqual(hub.status("demo")["state"], "stopped")

    def test_a_log_hook_that_fails_is_ignored_and_what_it_gets_is_a_fixed_sentence(self):
        lines = []

        def log(text):
            lines.append(text)
            raise RuntimeError("the log is broken")

        hub, r, ev = with_source(H0, make_cfg(sid="w"), Fn(on_open=refuse), Manual(), log=log)
        r.step()
        self.assertEqual(lines, ["Live source w: " + S.PROBLEM_TEXT["refused"]])

    def test_status_never_holds_what_the_owner_wrote_in_the_settings(self):
        chk_no_leak(H0)
        hub = new_hub(H0, [make_cfg(sid="lines", kind="tcp_lines", rate=10, label="Strap")])
        dump = json.dumps(hub.statuses())
        for secret in ("10.77.66.55", "48213"):
            self.assertNotIn(secret, dump)


class Stopping(unittest.TestCase):
    def test_the_stop_sequence(self):
        chk_stop_sequence(H0)

    def test_stopping_a_quiet_run_makes_no_gap_and_ends_with_the_end_event(self):
        hub, r, ev = with_source(H0, make_cfg(), Fn(on_read=lambda w: [(1.0, 2.0)]), Manual())
        r.step()
        r.step()
        hub.stop("demo")
        self.assertEqual([e.kind for e in ev], ["start", "batch", "end"])
        self.assertEqual(hub.read_gaps("demo").read.items, [])
        self.assertEqual((ev[-1].samples, ev[-1].gaps, ev[-1].state), ((), (), "stopped"))

    def test_the_source_is_closed_once_at_the_end_and_a_started_hub_can_start_it_again(self):
        src = Fn(on_read=lambda w: [])
        hub, r, ev = with_source(H0, make_cfg(), src, Manual())
        r.step()
        hub.stop("demo")
        hub.stop("demo")
        self.assertEqual((src.opens, src.closes), (1, 1))
        r2 = hub.start("demo", thread=False)
        self.assertEqual((r2.run, r2.state), (2, "connecting"))
        with self.assertRaises(L.LiveError) as cm:
            hub.start("demo", thread=False)
        self.assertEqual((cm.exception.code, str(cm.exception)), ("source_running", "This source is already running."))

    def test_stop_all_ends_every_run_and_close_refuses_new_ones(self):
        cfgs = make_cfgs(source_dict("a"), source_dict("b"), source_dict("c"))
        hub = new_hub(H0, cfgs, factory=lambda c, x: Fn(on_read=lambda w: []))
        self.addCleanup(hub.close)
        runners = [hub.start(i, thread=False) for i in ("a", "b")]
        for r in runners:
            r.step()
        self.assertEqual(hub.stop_all(), [])
        self.assertEqual([hub.status(i)["state"] for i in ("a", "b", "c")], ["stopped", "stopped", "idle"])
        self.assertEqual(hub.close(), [])
        with self.assertRaises(L.LiveError) as cm:
            hub.start("c", thread=False)                                                   # no thread: a regression that lets this start must not leave one spinning behind
        self.assertEqual(cm.exception.code, "hub_closed")
        self.assertEqual(hub.close(), [])


class StatusBeforeStart(unittest.TestCase):
    def test_a_source_that_was_never_started_says_the_time_basis_of_its_kind(self):
        """Before the first start the card already says how the times of a kind are made: the device clock for lsl and the eye tracker, the arrival time for the others."""
        cfgs = make_cfgs(source_dict("sim"), source_dict("lines", "tcp_lines"), source_dict("lab", "lsl", rate=50, n=1), source_dict("eye", "pupil_realtime", rate=30, n=2),
                         source_dict("belt", "serial", rate=20, n=1, port_name="COM3"), source_dict("heart", "ble", rate=1, n=1, address="AA:BB:CC:DD:EE:FF"))
        hub = new_hub(H0, cfgs, Manual())
        self.assertEqual({st["id"]: (st["state"], st["time_basis"]) for st in hub.statuses()},
                         {"sim": ("idle", "arrival"), "lines": ("idle", "arrival"), "lab": ("idle", "device_mapped"), "eye": ("idle", "device_mapped"),
                          "belt": ("idle", "arrival"), "heart": ("idle", "arrival")})

    def test_a_run_says_the_basis_its_stream_uses(self):
        class Device(Fn):
            time_basis = "device_mapped"
            device_clock = L.DeviceClock()

        hub = new_hub(H0, make_cfgs(source_dict("lab", "lsl", rate=50, n=1)), Manual(), factory=lambda c, x: Device(on_read=lambda w: []))
        r = hub.start("lab", thread=False)
        self.assertEqual(hub.status("lab")["time_basis"], "device_mapped")
        r.step()
        self.assertEqual(hub.status("lab")["time_basis"], "device_mapped")
        hub.stop("lab")


class RingsAndRuns(unittest.TestCase):
    def test_exact_dropped_before_cursors_and_run_numbers(self):
        chk_rings_and_runs(H0)

    def test_a_poll_is_never_longer_than_the_limit_and_the_rest_is_the_next_poll(self):
        for total, first, second in ((1999, 1999, 0), (2000, 2000, 0), (2001, 2000, 1)):
            hub = new_hub(H0, [make_cfg(rate=200)], Manual(), factory=lambda c, x, total=total: Fn(on_read=lambda w: [(float(i), 0.0) for i in range(total)]), ring_capacity=5000)
            r = hub.start("demo", thread=False)
            r.step()
            r.step()
            a = hub.read("demo", 0).read
            b = hub.read("demo", a.next).read
            self.assertEqual((len(a.items), len(b.items), b.dropped_before), (first, second, 0), total)

    def test_the_ring_of_samples_is_sized_from_the_rate(self):
        hub = new_hub(H0, make_cfgs(source_dict("a", rate=200), source_dict("b", rate=1)))
        self.assertEqual(hub.start("a", thread=False).status()["capacity"], 24_000)
        self.assertEqual(hub.start("b", thread=False).status()["capacity"], L.MIN_RING)

    def test_the_samples_are_the_rows_of_the_stream(self):
        clock = Manual()
        hub, r, ev = with_source(H0, make_cfg(rate=200), Fn(on_read=lambda w: (setattr(clock, "t", clock.t + P), [(1.0, float("nan"))])[1]), clock)
        for _ in range(4):
            r.step()
        items = hub.read("demo", 0).read.items
        self.assertEqual([s.t_ns for s in items], [T0 + P, T0 + 2 * P, T0 + 3 * P])
        self.assertTrue(all(isinstance(s, L.Sample) and s.values == (1.0, None) and s.flags == L.FLAG_NONFINITE for s in items))
        self.assertEqual(items, [s for e in ev for s in e.samples])


class Listeners(unittest.TestCase):
    def test_events_and_isolation(self):
        chk_listeners(H0)

    def test_a_listener_may_call_the_hub_without_a_deadlock(self):
        hub, r, ev = with_source(H0, make_cfg(), Fn(on_read=lambda w: [(1.0, 2.0)]), Manual())
        calls = []

        def nosy(e):
            calls.append((e.kind, hub.status("demo")["state"], hub.statuses()[0]["id"], hub.read("demo", 0).run, hub.watchdog(), hub.runner("demo") is r))
            hub.add_listener(lambda e2: None)                                              # even changing the list of listeners

        hub.add_listener(nosy)
        r.step()
        r.step()
        hub.stop("demo")
        self.assertEqual([c[0] for c in calls], ["batch", "end"])
        self.assertTrue(all(c[2:] == ("demo", 1, [], True) for c in calls))

    def test_a_listener_never_sees_a_raw_exception_text_or_a_mutable_list(self):
        hub, r, ev = with_source(H0, make_cfg(), Fn(on_read=lambda w: [(1.0, 2.0)]), Manual())
        r.step()
        r.step()
        batch = ev[1]
        self.assertIsInstance(batch.samples, tuple)
        self.assertIsInstance(batch.gaps, tuple)
        self.assertEqual((batch.kind, batch.source_id, batch.run, batch.state), ("batch", "demo", 1, "receiving"))
        self.assertEqual(ev[0], H0.Event("start", "demo", 1, T0, (), (), "connecting"))


class Simulated(unittest.TestCase):
    """The real simulated source through the hub on the manual clock: the rows, their times, the file that the importer reads."""

    def test_a_sine_through_the_hub_and_the_importer(self):
        cfg = make_cfgs({"id": "sine", "kind": "simulated", "rate_hz": 50, "channels": [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 0.5, "amplitude": 1.0, "offset": 0.0}]})[0]
        clock = Manual(T0)
        hub = new_hub(H0, [cfg], clock)
        events = []
        hub.add_listener(events.append)
        r = hub.start("sine", thread=False)
        r.step()                                                                           # connects at T0
        for k in range(1000):
            clock.t = T0 + k * 20_000_000
            r.step()
        hub.stop("sine")
        samples = [s for e in events for s in e.samples]
        gaps = [g for e in events for g in e.gaps]
        self.assertEqual((len(samples), gaps), (1000, []))
        self.assertEqual([s.t_ns for s in samples], [T0 + k * 20_000_000 for k in range(1000)])
        self.assertEqual(r.status()["counters"]["repaired"], 0)
        text = O.csv_text(L.signals_header(cfg.channels), list(L.export_rows(samples, gaps)))
        sf = signals.parse_signals(text.encode("utf-8"), "UTC", name=cfg.stem)
        self.assertEqual(cfg.stem, "simulated_sine")
        track = sf[0]
        self.assertEqual(len(track.t_ns), 1000)
        for k in (0, 1, 499, 999):
            self.assertAlmostEqual(track.v[k], O.sine_at(k, 0.5, 50.0), places=9)
            self.assertEqual(track.t_ns[k] - track.t_ns[0], 20_000_000 * k)
        self.assertEqual([n for n in sf.notes if "skipped" in n.lower() or "same time" in n], [])

    def test_a_sine_opened_with_a_real_session_next_to_a_recording(self):
        import synthetic
        from gazewake.session import Session
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            info = synthetic.build_export_zip(d / "recording.zip", seconds=30, start_ns=synthetic.START_NS)
            start = info["start_ns"]
            cfg = make_cfgs({"id": "sine", "kind": "simulated", "rate_hz": 50, "channels": [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 0.5}]})[0]
            clock = Manual(start + 10 * NS)
            hub = new_hub(H0, [cfg], clock)
            events = []
            hub.add_listener(events.append)
            r = hub.start("sine", thread=False)
            r.step()                                                                       # connects at 10 s after the start of the recording
            for k in range(1000):
                clock.t = start + 10 * NS + k * 20_000_000
                r.step()
            hub.stop("sine")
            samples = [s for e in events for s in e.samples]
            self.assertEqual(len(samples), 1000)
            path = d / (cfg.stem + ".csv")
            path.write_text(O.csv_text(L.signals_header(cfg.channels), list(L.export_rows(samples, []))), encoding="utf-8")
            sess = Session.open(d / "recording.zip", signals=[path], tz="Europe/Vienna")
            (track,) = [t for t in sess.tracks if t.source.startswith("imported")]
            self.assertEqual((track.group, track.id), ("Imported: simulated_sine", "sig_simulated_sine_sine"))
            self.assertEqual(len(track.t_ms), 1000)
            self.assertTrue(all(abs(t - (10_000 + 20 * i)) < 1e-6 for i, t in enumerate(track.t_ms)))
            sess.set_offsets({"imported: simulated_sine": 2.5})
            (shifted,) = [t for t in sess.effective_tracks() if t.source == "imported: simulated_sine"]
            self.assertTrue(all(abs(t - (12_500 + 20 * i)) < 1e-6 for i, t in enumerate(shifted.t_ms)))

    def test_four_sources_for_two_minutes_on_an_accelerated_clock_use_bounded_memory_and_lose_no_row(self):
        cfgs = make_cfgs(*[source_dict(f"s{i}", rate=200, n=3) for i in range(4)])
        clock = Manual(T0)
        hub = new_hub(H0, cfgs, clock)
        counts = collections.Counter()
        hub.add_listener(lambda e: counts.update({e.source_id: len(e.samples)}))
        runners = [hub.start(c.id, thread=False) for c in cfgs]
        for r in runners:
            r.step()
        for k in range(24_000):                                                            # 120 s in steps of one period; the readings of all four sources are due at each step
            clock.t = T0 + k * P
            for r in runners:
                r.step()
        for c in cfgs:
            st = hub.status(c.id)
            self.assertEqual((counts[c.id], st["counters"]["rows"], st["counters"]["gaps"], st["counters"]["repaired"]), (24_000, 24_000, 0, 0), c.id)
            ring = hub._current[c.id]._ring
            self.assertEqual((len(ring), ring.next_seq, ring.capacity), (24_000, 24_000, 24_000))
        for k in range(24_000, 24_100):                                                    # more than the ring holds: it keeps the newest, the numbers go on
            clock.t = T0 + k * P
            for r in runners:
                r.step()
        rd = hub.read("s0", 0)
        self.assertEqual((rd.read.dropped_before, rd.read.seq0), (100, 100))
        self.assertEqual(len(hub._current["s0"]._ring), 24_000)
        hub.stop_all()


# ---------------------------------------------------------------------------------------------------------------------------------
# real threads
# ---------------------------------------------------------------------------------------------------------------------------------
def leftovers(prefix=H0.THREAD_PREFIX):
    return [t for t in threading.enumerate() if t.name.startswith(prefix) and t.is_alive()]


_STUCK: list[str] = []                                                                      # the threads that did not end within the bound once


def settle():
    """The threads of the hub that are still alive after joining each of them (a thread of an earlier test that is only just ending is waited for, within the bound). A thread that
    did not end within the bound once is not waited for again by the tests after it: they fail at once ('left a thread behind') instead of waiting for it, one bound each."""
    for t in leftovers():
        if _STUCK:
            break
        t.join(BOUND)
        if t.is_alive():
            _STUCK.append(t.name)
    return leftovers()


class Threads(unittest.TestCase):
    def setUp(self):
        self.assertEqual(settle(), [], "an earlier test left a thread behind")
        self.addCleanup(lambda: self.assertEqual(settle(), [], "the test left a thread behind"))

    def test_a_thread_per_started_source_and_nothing_left_after_stop(self):
        chk_thread_ends(H0)

    def test_the_stop_signal_reaches_a_thread_that_is_waiting_for_a_source(self):
        chk_stop_joins(H0)

    def test_a_stop_that_comes_in_while_the_thread_is_being_started_ends_the_run_and_raises_nothing(self):
        """The stop arrives after the thread object exists and before it has started: joining a thread that has not started raises RuntimeError. The hook runs inside
        Thread.start (as a second client's stop request could), so there is no timing to guess."""
        hub = new_hub(H0, [make_cfg()], Manual(), factory=lambda c, x: Fn(on_read=lambda w: []))
        self.addCleanup(hub.close)
        events = []
        hub.add_listener(events.append)
        real_start, answers = threading.Thread.start, []

        def slow_start(thread):
            if thread.name.startswith(H0.THREAD_PREFIX) and not answers:
                answers.append(hub.stop("demo"))                                           # the stop request, before the real start
            return real_start(thread)

        with mock.patch.object(threading.Thread, "start", slow_start):
            r = hub.start("demo")
        self.assertEqual(answers, [True])
        self.assertTrue(r.join(BOUND))
        self.assertEqual([e.kind for e in events], ["start", "end"])
        self.assertEqual((hub.status("demo")["state"], hub.status("demo")["running"]), ("stopped", False))
        self.assertEqual(hub.stop_all(), [])

    def test_stop_all_while_a_thread_is_being_started_raises_nothing(self):
        hub = new_hub(H0, make_cfgs(source_dict("a"), source_dict("b")), Manual(), factory=lambda c, x: Fn(on_read=lambda w: []))
        self.addCleanup(hub.close)
        real_start, answers = threading.Thread.start, []

        def slow_start(thread):
            if thread.name.startswith(H0.THREAD_PREFIX) and not answers:
                answers.append(hub.stop_all())
            return real_start(thread)

        with mock.patch.object(threading.Thread, "start", slow_start):
            hub.start("a")
            hub.start("b")
        self.assertEqual(answers, [[]])
        self.assertTrue(hub.stop("b", BOUND))
        self.assertEqual(hub.stop_all(), [])

    def test_stop_during_the_wait_before_a_new_attempt(self):
        waiting = threading.Event()
        waits = []

        def gate(stop, seconds):
            waits.append(seconds)
            waiting.set()
            return stop.wait(BOUND)                                                         # the wait of the back-off: it ends when the hub is told to stop

        hub = H0.Hub([make_cfg()], clock=Manual(), factory=lambda c, ctx: Fn(on_open=refuse), wait=gate, atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        r = hub.start("demo")
        wait_for(waiting, "the thread to wait before its next attempt")
        st = hub.status("demo")
        self.assertEqual((st["state"], st["problem"], st["running"], st["attempt"]), ("reconnecting", "refused", True, 1))
        self.assertEqual(waits, [1.0])
        self.assertTrue(hub.stop("demo", join_s=BOUND))
        self.assertEqual(hub.status("demo")["state"], "stopped")
        self.assertEqual([e.kind for e in events], ["start", "end"])
        self.assertFalse(r.thread.is_alive())

    def test_stop_during_a_reconnect_closes_the_hole_as_a_disconnect_gap(self):
        clock = Manual()
        n = {"i": 0}
        waiting = threading.Event()

        def read(w):
            n["i"] += 1
            if n["i"] == 1:
                return [(1.0, 2.0)]
            clock.t = T0 + 7 * NS
            lose()

        def gate(stop, seconds):
            waiting.set()
            return stop.wait(BOUND)

        hub = H0.Hub([make_cfg(rate=200, stall_s=60.0)], clock=clock, factory=lambda c, ctx: Fn(on_read=read), wait=gate, atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        hub.start("demo")
        wait_for(waiting, "the thread to wait for a new attempt")
        clock.t = T0 + 9 * NS
        self.assertTrue(hub.stop("demo", join_s=BOUND))
        gaps = [g for e in events for g in e.gaps]
        self.assertEqual([(g.kind, g.t_start_ns, g.t_end_ns) for g in gaps], [("disconnect", T0, T0 + 9 * NS)])
        self.assertEqual([e.kind for e in events][-2:], ["batch", "end"])

    def test_an_unexpected_exception_in_the_thread_is_a_state_and_the_thread_ends(self):
        with mock.patch.object(H0.Runner, "step", side_effect=RuntimeError("SENTINEL 10.1.1.1:99")):
            hub = H0.Hub([make_cfg()], clock=Manual(), wait=Waits(), atexit_hook=False)
            events = []
            hub.add_listener(events.append)
            r = hub.start("demo")
            self.assertTrue(r.join(BOUND))
        st = hub.status("demo")
        self.assertEqual((st["state"], st["problem"], st["last_error"], st["running"]), ("failed", "unexpected", S.PROBLEM_TEXT["unexpected"], False))
        self.assertEqual([e.kind for e in events], ["start", "end"])
        self.assertNotIn("SENTINEL", json.dumps(st) + repr(events))

    def test_a_source_that_raises_in_its_thread_is_tried_again_with_a_state_on_the_page(self):
        waiting = threading.Event()
        boom = Fn(on_read=lambda w: (_ for _ in ()).throw(ValueError("SENTINEL")))

        def gate(stop, seconds):
            waiting.set()
            return stop.wait(BOUND)

        hub = H0.Hub([make_cfg()], clock=Manual(), factory=lambda c, ctx: boom, wait=gate, atexit_hook=False)
        hub.start("demo")
        wait_for(waiting, "the thread to wait")
        st = hub.status("demo")
        self.assertEqual((st["state"], st["problem"], st["last_error"], st["running"]), ("reconnecting", "unexpected", S.PROBLEM_TEXT["unexpected"], True))
        self.assertTrue(hub.stop("demo", join_s=BOUND))

    def test_four_threads_and_a_shared_deadline(self):
        cfgs = make_cfgs(*[source_dict(f"s{i}", rate=50) for i in range(4)])
        opened = [threading.Event() for _ in cfgs]
        made = iter(range(4))

        def factory(c, ctx):
            i = next(made)
            return Fn(on_open=opened[i].set, ctx=ctx)

        hub = H0.Hub(cfgs, clock=Manual(), factory=factory, atexit_hook=False)
        for c in cfgs:
            hub.start(c.id)
        for e in opened:
            wait_for(e, "a source to open")
        self.assertEqual(len(leftovers()), 4)
        self.assertEqual(hub.stop_all(join_s=BOUND), [])
        self.assertEqual(leftovers(), [])
        self.assertEqual({s["state"] for s in hub.statuses()}, {"stopped"})

    def test_four_runner_threads_fill_their_rings_without_loss_or_crosstalk(self):
        rows_each = 3000
        cfgs = make_cfgs(*[source_dict(f"s{i}", rate=200, n=2) for i in range(4)])
        clock, lock = Manual(), threading.Lock()
        finished = [threading.Event() for _ in cfgs]
        made = iter(range(4))
        counts = collections.Counter()

        def make_read(i, ctx):
            state = {"n": 0}

            def read(w):
                if state["n"] >= rows_each:
                    finished[i].set()
                    ctx.wait(w)
                    return []
                with lock:
                    clock.t += 10 * P
                batch = [(float(state["n"] + j), float(i)) for j in range(10)]
                state["n"] += 10
                return batch
            return read

        hub = H0.Hub(cfgs, clock=clock, factory=lambda c, ctx: Fn(on_read=make_read(next(made), ctx)), atexit_hook=False)
        hub.add_listener(lambda e: counts.update({e.source_id: len(e.samples)}))
        for c in cfgs:
            hub.start(c.id)
        for e in finished:
            wait_for(e, "a source to finish its rows")
        self.assertEqual(hub.stop_all(join_s=BOUND), [])
        for i, c in enumerate(cfgs):
            got, cursor = [], 0
            while True:
                rd = hub.read(c.id, cursor, 2000).read
                self.assertEqual(rd.dropped_before, 0)
                if not rd.items:
                    break
                got += rd.items
                cursor = rd.next
            self.assertEqual(len(got), rows_each, c.id)
            self.assertEqual([s.values[0] for s in got], [float(k) for k in range(rows_each)], c.id)
            self.assertEqual({s.values[1] for s in got}, {float(i)}, "no row of another source")
            self.assertEqual((counts[c.id], hub.status(c.id)["counters"]["rows"], hub.status(c.id)["next_seq"]), (rows_each, rows_each, rows_each))

    def test_a_reader_polling_while_the_thread_writes_sees_every_sample_once_in_order(self):
        total = 3000
        clock = Manual()
        k = {"n": 0}
        done = threading.Event()

        def read(w, ctx):
            if k["n"] >= total:
                done.set()
                ctx.wait(w)
                return []
            batch = [(float(k["n"] + j), 0.0) for j in range(10)]
            k["n"] += 10
            clock.t += 10 * P
            return batch

        hub = H0.Hub([make_cfg(rate=200)], clock=clock, factory=lambda c, ctx: Fn(on_read=lambda w: read(w, ctx)), ring_capacity=100_000, atexit_hook=False)
        hub.start("demo")
        got, cursor = [], 0
        for _ in range(2_000_000):
            rd = hub.read("demo", cursor, 500).read
            self.assertEqual(rd.dropped_before, 0)
            got += rd.items
            cursor = rd.next
            if done.is_set() and len(got) >= total:
                break
        self.assertTrue(hub.stop("demo", join_s=BOUND))
        rd = hub.read("demo", cursor, 500).read
        got += rd.items
        self.assertEqual([s.values[0] for s in got], [float(i) for i in range(total)])
        self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(got, got[1:])))

    def test_the_real_clock_and_the_real_wait_with_the_made_up_source(self):
        import time
        enough = threading.Event()
        rows = []

        def listener(e):
            rows.extend(e.samples)
            if len(rows) >= 20:
                enough.set()

        hub = H0.Hub([make_cfg(sid="sim", rate=200, n=1)], atexit_hook=False)
        hub.add_listener(listener)
        hub.start("sim")
        wait_for(enough, "twenty rows from the made-up source")
        self.assertTrue(hub.stop("sim", join_s=BOUND))
        self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(rows, rows[1:])), "strictly increasing, whatever the resolution of the PC's clock")
        self.assertLess(abs(rows[0].t_ns - time.time_ns()), 3600 * NS, "the rows are stamped in the PC's time (a sanity check of the anchor, not a measurement)")
        self.assertIsInstance(hub.drift_ns(), int)
        self.assertEqual(hub.status("sim")["state"], "stopped")

    def test_a_listener_that_calls_the_hub_from_the_thread(self):
        got = threading.Event()

        def nosy(e):
            if e.kind == "batch":
                hub.status("demo")
                hub.read("demo", 0)
                hub.watchdog()
                got.set()

        hub = H0.Hub([make_cfg(rate=200)], clock=Manual(), factory=lambda c, ctx: Fn(on_read=lambda w: [(1.0, 2.0)] if not got.is_set() else (ctx.wait(w), [])[1]), atexit_hook=False)
        hub.add_listener(nosy)
        hub.start("demo")
        wait_for(got, "a batch")
        self.assertTrue(hub.stop("demo", join_s=BOUND))


class Status(unittest.TestCase):
    def test_the_measured_rate_and_the_silence(self):
        clock = Manual(T0)
        hub = new_hub(H0, [make_cfg(sid="sim", rate=200)], clock)
        r = hub.start("sim", thread=False)
        r.step()
        self.assertEqual((hub.status("sim")["measured_hz"], hub.status("sim")["silence_s"]), (None, 0.0))
        for k in range(0, 601):                                                             # 3 s in steps of one period
            clock.t = T0 + k * P
            r.step()
        st = hub.status("sim")
        self.assertEqual(st["measured_hz"], 200.0, "rows between two marks one second apart, divided by the time between them")
        clock.t += 1_500_000_000
        self.assertEqual(hub.status("sim")["silence_s"], 1.5)
        self.assertEqual((st["rate_hz"], st["time_basis"], st["stall_s"], st["state"]), (200.0, "arrival", 2.0, "receiving"))

    def test_every_status_is_plain_json_and_its_sentences_pass_the_lint(self):
        cfgs = make_cfgs(source_dict("a"), source_dict("b", kind="tcp_lines", rate=10, label="Strap"))
        clock = Manual(T0)
        hub = new_hub(H0, cfgs, clock, factory=lambda c, ctx: Fn(on_open=refuse) if c.id == "b" else Fn(on_read=lambda w: [(1.0, 2.0)]))
        seen = [hub.statuses()]
        for i in ("a", "b"):
            hub.start(i, thread=False)
        for _ in range(3):
            for i in ("a", "b"):
                hub.runner(i).step()
            seen.append(hub.statuses())
        hub.stop_all()
        seen.append(hub.statuses())
        states = {s["state"] for statuses in seen for s in statuses}
        self.assertTrue({"idle", "receiving", "reconnecting", "stopped"} <= states, states)
        keys = set(H0.build_status(cfgs[0]))
        for statuses in seen:
            for s in statuses:
                json.dumps(s, allow_nan=False)
                self.assertIn(s["state"], H0.STATES)
                self.assertEqual(s["state_text"], H0.STATE_TEXT[s["state"]])
                texts = [v for v in contract.strings_of(s) if " " in v]
                contract.assert_ok(contract.check_banned_words(texts, where="status"))
                self.assertEqual(set(s), keys, "every status has the same keys")
                for v in contract.strings_of(s):
                    self.assertIsNone(PATH_LIKE.search(v), v)
                    self.assertIsNone(IP_LIKE.search(v), v)

    def test_the_anchor_is_made_when_the_first_run_starts_and_again_after_every_run_has_ended(self):
        fc = O.FakeClocks(tick=O.TICK)
        hub = H0.Hub(make_cfgs(source_dict("a"), source_dict("b")), wall_ns=fc.wall, perf_ns=fc.perf, wait=Waits(), atexit_hook=False)
        self.assertIsNone(hub.clock)
        r1 = hub.start("a", thread=False)
        first = hub.clock
        self.assertIsNotNone(first)
        hub.start("b", thread=False)
        self.assertIs(hub.clock, first, "a second run during a session shares the anchor of the session")
        hub.stop_all()
        hub.start("a", thread=False)
        self.assertIsNot(hub.clock, first, "when every run has ended the next one makes a new anchor")
        self.assertTrue(r1.done)

    def test_an_injected_clock_is_the_only_clock(self):
        clock = Manual()
        hub = new_hub(H0, make_cfgs(source_dict("a")), clock)
        hub.start("a", thread=False)
        hub.stop_all()
        hub.start("a", thread=False)
        self.assertIs(hub.clock, clock)
        self.assertEqual(hub.drift_ns(), 0)
        clock.drift = 123
        self.assertEqual(hub.drift_ns(), 123)

    def test_a_clock_that_fails_is_a_refusal_in_the_hubs_words(self):
        hub = H0.Hub(make_cfgs(source_dict("a")), wall_ns=lambda: "not a time", perf_ns=lambda: 1, atexit_hook=False)
        with self.assertRaises(L.LiveError) as cm:
            hub.start("a", thread=False)
        self.assertEqual(cm.exception.code, "clock_invalid")


class OwnThread(unittest.TestCase):
    def setUp(self):
        self.assertEqual(settle(), [])
        self.addCleanup(lambda: self.assertEqual(settle(), []))

    def test_a_listener_that_stops_its_own_source_does_not_wait_for_itself(self):
        results = []

        def listener(e):
            if e.kind == "batch" and not results:
                results.append(hub.stop("demo", join_s=1.0))

        hub = H0.Hub([make_cfg()], clock=Manual(), factory=lambda c, ctx: Fn(on_read=lambda w: [(1.0, 2.0)]), atexit_hook=False)
        hub.add_listener(listener)
        r = hub.start("demo")
        self.assertTrue(r.join(BOUND))
        self.assertEqual(results, [False], "stop() called from the run's own thread says that it could not wait")
        self.assertEqual(hub.status("demo")["state"], "stopped")

    def test_a_thread_is_started_once(self):
        hub = H0.Hub([make_cfg()], clock=Manual(), factory=lambda c, ctx: Fn(ctx=ctx), atexit_hook=False)
        r = hub.start("demo")
        try:
            with self.assertRaises(L.LiveError) as cm:
                r.start_thread()
            self.assertEqual(cm.exception.code, "source_running")
            with self.assertRaises(L.LiveError):
                hub.start("demo")
        finally:
            self.assertTrue(hub.stop("demo", join_s=BOUND))


class Listener:
    """A listening socket on 127.0.0.1 (the system picks the port); connect() completes through the queue of the listener before accept() is called."""

    def __init__(self, test):
        import socket
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.srv.settimeout(20)
        self.port = self.srv.getsockname()[1]
        self.conns = []
        test.addCleanup(self.close)

    def accept(self):
        c, _ = self.srv.accept()
        c.settimeout(20)
        self.conns.append(c)
        return c

    def close(self):
        for s in self.conns + [self.srv]:
            try:
                s.close()
            except OSError:
                pass


def step_until(runner, done, tries=400):
    for _ in range(tries):
        if done():
            return
        runner.step()
    raise AssertionError("the condition was not reached")


class TcpThroughHub(unittest.TestCase):
    """The tcp_lines source on a real loopback listener, run by the hub: a clean close, a back-off, a reconnect, one disconnect gap."""

    def setUp(self):
        self.assertEqual(settle(), [])
        self.addCleanup(lambda: self.assertEqual(settle(), []))

    def cfg(self, port, host="127.0.0.1", rate=10, **kw):
        return make_cfgs({"id": "lines", "kind": "tcp_lines", "host": host, "port": port, "rate_hz": rate, "stall_s": 60, "channels": [{"label": "A"}, {"label": "B"}], **kw})[0]

    def test_a_clean_close_a_wait_a_reconnect_and_one_gap_with_exact_numbers(self):
        lst = Listener(self)
        clock = Manual(T0)
        hub = new_hub(H0, [self.cfg(lst.port)], clock)
        self.addCleanup(hub.close)
        events = []
        hub.add_listener(events.append)
        r = hub.start("lines", thread=False)
        r.step()                                                                            # connects (through the queue of the listener)
        peer = lst.accept()
        self.assertEqual(hub.status("lines")["state"], "connected")
        peer.sendall(b"1,2\n3,4\n")
        clock.t = T0 + 100_000_000
        step_until(r, lambda: hub.status("lines")["counters"]["rows"] >= 2)
        rows = [s for e in events for s in e.samples]
        self.assertEqual([(s.t_ns, s.values, s.flags) for s in rows], [(T0, (1.0, 2.0), L.FLAG_REPAIRED), (T0 + 100_000_000, (3.0, 4.0), 0)],
                         "two lines in one write arrive together: the first is spread back one period")
        peer.close()                                                                        # the device closes the connection cleanly
        step_until(r, lambda: hub.status("lines")["state"] == "reconnecting")
        st = hub.status("lines")
        self.assertEqual((st["problem"], st["last_error"], st["attempt"], st["retry_in_s"]), ("closed", S.PROBLEM_TEXT["closed"], 1, 1.0))
        clock.t = T0 + 6 * NS                                                               # 5.9 s later the device is back
        r.step()                                                                            # the next attempt connects to the same listener
        peer2 = lst.accept()
        peer2.sendall(b"5,6\n")
        step_until(r, lambda: hub.status("lines")["counters"]["rows"] >= 3)
        (gap,) = [g for e in events for g in e.gaps]
        self.assertEqual((gap.kind, gap.t_start_ns, gap.t_end_ns, gap.missing), ("disconnect", T0 + 100_000_000, T0 + 6 * NS, 58))
        self.assertEqual(gap.t_end_ns - gap.t_start_ns, 5_900_000_000, "the gap is at least as long as the outage: from the last row to the first row after it")
        self.assertEqual(hub.status("lines")["source_counters"]["connects"], 2)
        self.assertEqual(hub.status("lines")["state"], "receiving")
        hub.stop("lines")
        peer2.settimeout(20)
        got = b""
        while True:
            chunk = peer2.recv(100)
            if not chunk:
                break
            got += chunk
        self.assertEqual(got, b"", "nothing was ever sent to the device")

    def test_a_name_that_now_points_outside_ends_the_run_at_the_reconnect(self):
        lst = Listener(self)
        res = Resolver(["127.0.0.1"], ["8.8.8.8"])
        clock = Manual(T0)
        hub = new_hub(H0, [self.cfg(lst.port, host="device.example.test")], clock, resolver=res)
        self.addCleanup(hub.close)
        r = hub.start("lines", thread=False)
        r.step()
        peer = lst.accept()
        peer.sendall(b"1,2\n")
        step_until(r, lambda: hub.status("lines")["counters"]["rows"] >= 1)
        peer.close()
        step_until(r, lambda: hub.status("lines")["state"] == "reconnecting")
        self.assertIsNone(r.step(), "the second look-up answers with a public address: the run ends")
        st = hub.status("lines")
        self.assertEqual((st["state"], st["problem"], st["source_counters"]["connects"], res.calls), ("failed", "not_local", 1, ["device.example.test"] * 2))

    def test_threads_read_a_loopback_device_and_a_made_up_source_side_by_side_and_stop_cleanly(self):
        lst = Listener(self)
        cfgs = (self.cfg(lst.port, rate=100), make_cfg(sid="sim", rate=200, n=1))
        got = {"lines": [], "sim": []}
        enough = {"lines": threading.Event(), "sim": threading.Event()}

        def listener(e):
            got[e.source_id].extend(e.samples)
            if len(got[e.source_id]) >= 50:
                enough[e.source_id].set()

        hub = H0.Hub(cfgs, atexit_hook=False)
        hub.add_listener(listener)
        hub.start("lines")
        peer = lst.accept()
        hub.start("sim")
        self.assertEqual(len(leftovers()), 2)
        peer.sendall(b"".join(f"{i},{-i}\n".encode() for i in range(50)))
        for k in enough:
            wait_for(enough[k], f"50 rows of {k}")
        self.assertEqual(hub.stop_all(join_s=BOUND), [])
        self.assertEqual([s.values for s in got["lines"][:50]], [(float(i), float(-i)) for i in range(50)])
        for rows in got.values():
            self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(rows, rows[1:])))
        self.assertEqual(sorted((s["id"], s["state"]) for s in hub.statuses()), [("lines", "stopped"), ("sim", "stopped")])
        peer.settimeout(20)
        self.assertEqual(peer.recv(10), b"", "the hub closed its end and sent nothing")


if __name__ == "__main__":
    unittest.main()
