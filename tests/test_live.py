"""Tests of gazewake/live.py (the pure core of the Live feature): the table of kinds that says nothing is verified except made-up data, the anchored clock and the repair of
stamps, the rules for gaps (one hole, one gap), the ring buffer with cursors, live.json, the guard for private addresses, the limits of the importer, and the wording of every
sentence the module can say. Synthetic data only; no server, no real clock, no real network, no sleep.
Expectations are written out or worked out by hand (the arithmetic is in a comment), or come from the independent oracles of tests/live_oracle.py (fake clocks, a fault plan
for a 60 second source, jitter, integer ranges for addresses, a ring written as a list, a search for the rows that fit in a part). A result is never judged by the code that
made it. The central checks are also run on MUTATED copies of the module source (class Mutations): each must fail on its mutant. A decision that depends on the viewer (the
row that breaks a line at a gap) is judged by the viewer's own code: signals.parse_signals and web/js/tracks.js under node (skipped when node is not installed).
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_live.py
"""
import ast
import inspect
import json
import math
import random
import re
import shutil
import socket
import subprocess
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
from gazewake import live as L, signals  # noqa: E402

SOURCE = (ROOT / "gazewake" / "live.py").read_text(encoding="utf-8")
NODE = shutil.which("node")
NS, START, P = O.NS, O.START, O.PERIOD
PLAN_COUNTER, PLAN_PLAIN = True, False


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def raises_live(fn, *args, code=None, **kw):
    """The LiveError that fn(*args) raises (the test fails if it raises another kind or nothing); `code` is checked when given."""
    try:
        fn(*args, **kw)
    except L.LiveError as e:
        assert e.code in L.CODES, e.code
        if code is not None:
            assert e.code == code, (e.code, str(e))
        return e
    raise AssertionError(f"{fn.__name__}{args!r} did not raise LiveError")


def drive(M, events, *, counter=True, n_channels=2, rate_hz=200, stall_s=2.0, **kw):
    """Feeds the events of live_oracle.fault_plan_events into a Stream of module M; returns (stream, samples, gaps)."""
    s = M.Stream(n_channels, rate_hz=rate_hz, stall_s=stall_s, **kw)
    samples = []
    for ev in events:
        if ev[0] == "batch":
            samples += s.feed([M.Reading(v, seq) for v, seq in ev[2]], ev[1])
        elif ev[0] == "lost":
            s.lost(ev[1])
        else:
            s.resumed(ev[1])
    return s, samples, s.take_gaps()


def gap_tuples(gaps):
    return [(g.kind, g.t_start_ns, g.t_end_ns, g.missing) for g in gaps]


def one(M, seq, t, **kw):
    """A fresh one-channel stream, rate 200, stall 2 s, that has taken a reading (seq given) at time t."""
    s = M.Stream(1, rate_hz=200, stall_s=2.0, **kw)
    s.feed([M.Reading((1.0,), seq)], t)
    return s


def parse_text(text, name="simulated_x"):
    return signals.parse_signals(text.encode("utf-8"), "UTC", name=name)


def sample_rows(M, rows):
    """[(t_ns, values)] -> Samples (flags 0)."""
    return [M.Sample(t, v) for t, v in rows]


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks: each is run on the real module (it must pass) and on mutated copies of the source (each mutant must fail one; class Mutations)
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_verified_table(M):
    assert set(M.VERIFIED) == set(M.KINDS), "the table must list every kind and nothing else"
    assert {k for k, v in M.VERIFIED.items() if v} == {"simulated"}, "only made-up data may be called verified (hard-coded expectation)"
    for kind in M.KINDS:
        v = M.verification(kind)
        assert v["status"] == ("synthetic" if kind == "simulated" else "unverified"), (kind, v)
        assert v["verified"] is (kind == "simulated")
        assert M.stem_for(kind, "x").startswith("simulated_" if kind == "simulated" else f"untested_{kind}_"), kind
    assert M.banner_text(["tcp_lines"]) == M.BANNER_TEXT and M.banner_text(["simulated"]) == M.BANNER_TEXT and M.banner_text([]) is None


def chk_anchor_edge(M):
    for phase in (0, 1_000_000, 7_000_000, 15_624_000):                       # where in a tick of the wall clock the program starts
        c = O.FakeClocks(tick=O.TICK, wall_zero=O.START + phase)
        clock = M.AnchoredClock(c.wall, c.perf)
        assert clock.exact
        err = clock.now_ns() - c.true_wall()
        assert abs(err) <= 1_000_000, (phase, err)
        c.t += 10 * NS                                                          # ten seconds go by
        assert abs(clock.now_ns() - c.true_wall()) <= 1_000_000
    # the control: anchoring on ONE reading of the coarse wall clock (what a program that does not wait for the tick would do) is wrong by up to a whole tick
    c = O.FakeClocks(tick=O.TICK, wall_zero=O.START + 3_000_000)
    w, p = c.wall(), c.perf()
    assert abs(c.perf() + (w - p) - c.true_wall()) > 1_000_000, "the control must be worse than 1 ms, or the test shows nothing"


def chk_repair_strict(M):
    s = M.Stream(1)                                                             # rate unknown
    a = s.feed([(1.0,)], START)[0]
    b = s.feed([(2.0,)], START)[0]                                              # the same arrival time again
    c = s.feed([(3.0,)], START - 5)[0]                                          # a clock that went back
    assert (a.t_ns, b.t_ns, c.t_ns) == (START, START + 1, START + 2), (a.t_ns, b.t_ns, c.t_ns)
    assert (a.flags, b.flags, c.flags) == (0, M.FLAG_REPAIRED, M.FLAG_REPAIRED)
    assert s.counters()["repaired"] == 2 and s.counters()["rows"] == 3


def chk_repaired_counts(M):
    # 2,000 readings every 5 ms, in batches of 7 that arrive together (285 batches of 7 and one of 5): all but the last of each batch are spread back: 285 x 6 + 4 = 1714
    for rate in (200, None):
        s = M.Stream(1, rate_hz=rate)
        out, k = [], 0
        for size in O.batch_sizes(2000, 7):
            out += s.feed([(float(k + j),) for j in range(size)], START + (k + size) * P)
            k += size
        assert len(out) == 2000 and all(b.t_ns > a.t_ns for a, b in zip(out, out[1:]))
        assert s.counters()["repaired"] == O.repaired_in_batches(O.batch_sizes(2000, 7)) == 1714, (rate, s.counters())
        if rate:
            assert all(abs(x.t_ns - (START + (i + 1) * P)) == 0 for i, x in enumerate(out)), "the rows are spread back onto their true times"
    # stamps from a clock that steps every 15.625 ms: 2,000 rows, 641 different stamps, so 1,359 rows are moved up by the repair
    s = M.Stream(1, rate_hz=200)
    out = []
    for k in range(1, 2001):
        out += s.feed([(float(k),)], O.quantised(START + k * P, O.TICK))
    assert len(out) == 2000 and all(b.t_ns > a.t_ns for a, b in zip(out, out[1:]))
    assert s.counters()["repaired"] == O.quantised_stamps_repaired(2000) == 1359, s.counters()


def chk_time_gap_boundary(M):
    for hz, P_ in ((200, 5_000_000), (300, 3_333_333)):
        edge = (5 * P_) // 2 if P_ % 2 == 0 else (5 * P_ - 1) // 2                  # the largest dt that is not more than 2.5 periods
        s = M.Stream(1, rate_hz=hz, stall_s=60.0)
        s.feed([(1.0,)], START)
        s.feed([(1.0,)], START + edge)
        assert s.take_gaps() == [], (hz, edge)
        s.feed([(1.0,)], START + edge + edge + 1)                                   # exactly one nanosecond more than 2.5 periods after the row before
        gaps = s.take_gaps()
        assert [g.kind for g in gaps] == ["time_gap"], (hz, gaps)
    # an explicit max_gap_s wins over the periods
    s = M.Stream(1, rate_hz=200, max_gap_s=1.0, stall_s=60.0)
    s.feed([(1.0,)], START)
    s.feed([(1.0,)], START + NS)
    assert s.take_gaps() == []
    s.feed([(1.0,)], START + 2 * NS + 1)
    assert [g.kind for g in s.take_gaps()] == ["time_gap"]


def chk_stall_boundary(M):
    s = M.Stream(1, rate_hz=200, stall_s=2.0)
    s.feed([(1.0,)], START)
    s.feed([(1.0,)], START + 2 * NS - 1)
    assert [g.kind for g in s.take_gaps()] == ["time_gap"]                       # one nanosecond short of the stall limit
    s.feed([(1.0,)], START + 2 * NS - 1 + 2 * NS)
    assert [g.kind for g in s.take_gaps()] == ["stall"]                          # exactly stall_s
    s = M.Stream(1, rate_hz=200, stall_s=2.0, start_ns=START)
    assert not s.check_stall(START + 2 * NS - 1) and s.check_stall(START + 2 * NS) and s.stalled
    s.feed([(1.0,)], START + 3 * NS)
    assert not s.stalled and not s.check_stall(START + 3 * NS + 1)


def chk_rate_missing(M):
    s = M.Stream(1, rate_hz=200, stall_s=60.0)
    s.feed([(1.0,)], START)
    s.feed([(1.0,)], START + 17_499_999)                                            # 3.4999998 periods: round -> 3, minus the row that did arrive: 2
    s.feed([(1.0,)], START + 17_499_999 + 17_500_000)                               # exactly 3.5 periods: rounds up to 4, minus 1: 3
    assert [(g.kind, g.missing) for g in s.take_gaps()] == [("time_gap", 2), ("time_gap", 3)]
    s = M.Stream(1, stall_s=60.0, max_gap_s=1.0)                                    # no rate: no estimate
    s.feed([(1.0,)], START)
    s.feed([(1.0,)], START + 3 * NS)
    assert [(g.kind, g.missing) for g in s.take_gaps()] == [("time_gap", None)]


def chk_precedence(M):
    T0 = START
    s = one(M, 0, T0)                                                                # a lost connection beats a stall and a jump of the counter: ONE gap
    s.lost(T0 + P)
    s.resumed(T0 + 2 * NS)
    s.feed([M.Reading((1.0,), 50)], T0 + 3 * NS)
    assert gap_tuples(s.take_gaps()) == [("disconnect", T0, T0 + 3 * NS, 599)]
    s = one(M, 0, T0)                                                                # a stall beats a jump of the counter, and the counter gives the exact number
    s.feed([M.Reading((1.0,), 50)], T0 + 3 * NS)
    assert gap_tuples(s.take_gaps()) == [("stall", T0, T0 + 3 * NS, 49)]
    s = one(M, 0, T0)                                                                # a jump of one: two periods, below the limit of 2.5: only the counter sees it
    s.feed([M.Reading((1.0,), 2)], T0 + 2 * P)
    assert gap_tuples(s.take_gaps()) == [("seq_gap", T0, T0 + 2 * P, 1)]
    s = one(M, 0, T0)                                                                # a jump of two is also a time gap: the counter's name wins
    s.feed([M.Reading((1.0,), 3)], T0 + 3 * P)
    assert gap_tuples(s.take_gaps()) == [("seq_gap", T0, T0 + 3 * P, 2)]
    s = one(M, 1000, T0)                                                             # a counter that falls far: the source restarted (not a stall, not a jump)
    s.feed([M.Reading((1.0,), 3)], T0 + 3 * NS)
    assert gap_tuples(s.take_gaps()) == [("restart", T0, T0 + 3 * NS, None)]
    s = M.Stream(1, rate_hz=200, stall_s=2.0, start_ns=T0)                           # the watchdog saw the stall, the next row closes it: one gap, not two
    s.feed([(1.0,)], T0)
    assert not s.check_stall(T0 + 2 * NS - 1) and s.check_stall(T0 + 2 * NS)
    s.feed([(1.0,)], T0 + 3 * NS)
    assert gap_tuples(s.take_gaps()) == [("stall", T0, T0 + 3 * NS, 599)]


def chk_hole_after_repeat(M):
    """A repeat or a late row that is the FIRST row after a hole ends the hole: it must not hide it from the good row after it (hand-worked: a silence of 3 s is 600 periods of
    5 ms, so 599 values are missing in between)."""
    T0 = START
    s = M.Stream(1, rate_hz=200, stall_s=2.0)
    for i in range(10):
        s.feed([M.Reading((1.0,), i)], T0 + i * P)
    t9 = T0 + 9 * P
    s.feed([M.Reading((1.0,), 9)], t9 + 3 * NS)                                      # the number 9 again, 3 s later: a repeat
    s.feed([M.Reading((1.0,), 10)], t9 + 3 * NS + P)
    assert gap_tuples(s.take_gaps()) == [("stall", t9, t9 + 3 * NS, 599)], "the repeat hid the hole"
    c = s.counters()
    assert (c["rows"], c["duplicate"], c["gaps"], c["missing"]) == (12, 1, 1, 599), c
    s = M.Stream(1, rate_hz=200, stall_s=2.0)                                        # a late row first: 0..8, then 10 (one missing), 3 s, then 9 (late), then 11
    for i in range(9):
        s.feed([M.Reading((1.0,), i)], T0 + i * P)
    t10 = T0 + 10 * P
    s.feed([M.Reading((1.0,), 10)], t10)
    s.feed([M.Reading((1.0,), 9)], t10 + 3 * NS)
    s.feed([M.Reading((1.0,), 11)], t10 + 3 * NS + P)
    assert gap_tuples(s.take_gaps()) == [("seq_gap", T0 + 8 * P, t10, 1), ("stall", t10, t10 + 3 * NS, 599)], "the late row hid the hole"
    assert s.counters()["late"] == 1
    s = M.Stream(1, rate_hz=200, stall_s=60.0)                                       # a repeat 20 ms after its row (4 periods) is a time gap of its own; one a period later is none
    for i in range(10):
        s.feed([M.Reading((1.0,), i)], T0 + i * P)
    s.feed([M.Reading((1.0,), 9)], t9 + P)
    assert s.take_gaps() == []
    s.feed([M.Reading((1.0,), 9)], t9 + P + 3 * P)
    assert gap_tuples(s.take_gaps()) == [("time_gap", t9 + P, t9 + 4 * P, 2)]


def chk_counter_rules(M):
    T0 = START
    s = M.Stream(1, rate_hz=200, stall_s=60.0)
    for n in range(300):
        s.feed([M.Reading((float(n),), n)], T0 + n * P)
    t = T0 + 299 * P + 1_000_000
    dup = s.feed([M.Reading((9.0,), 44)], t)[0]                                      # 299 - 255: the oldest number the stream still remembers: a repeat
    assert dup.flags & M.FLAG_DUPLICATE and not dup.flags & M.FLAG_LATE and s.take_gaps() == []
    again = s.feed([M.Reading((9.0,), 299)], t + 1_000_000)[0]
    assert again.flags & M.FLAG_DUPLICATE
    far = s.feed([M.Reading((9.0,), 43)], t + 2_000_000)[0]                          # 299 - 256: not remembered, 256 below the highest: a restart
    assert not far.flags & (M.FLAG_DUPLICATE | M.FLAG_LATE)
    assert [g.kind for g in s.take_gaps()] == ["restart"]
    s = one(M, 1000, T0)                                                             # late: below the highest by up to 255, never seen
    late = s.feed([M.Reading((1.0,), 745)], T0 + P)[0]
    assert late.flags & M.FLAG_LATE and s.take_gaps() == []
    s.feed([M.Reading((1.0,), 744)], T0 + 2 * P)
    assert [g.kind for g in s.take_gaps()] == ["restart"]
    c = s.counters()
    assert (c["late"], c["duplicate"], c["rows"]) == (1, 0, 3), c
    s = M.Stream(1, rate_hz=200, stall_s=60.0)                                       # after a restart the NEW numbers count: 44 is the next one, not a late reading
    for n, seq in enumerate((299, 43, 44, 45)):
        out = s.feed([M.Reading((1.0,), seq)], T0 + n * P)[0]
    assert out.flags == 0 and [g.kind for g in s.take_gaps()] == ["restart"]
    s = one(M, 300, T0)                                                              # a device that comes back and counts from 100, not from 301: not a late reading
    s.lost(T0 + P)
    r = s.feed([M.Reading((1.0,), 100)], T0 + 10 * P)[0]
    assert r.flags == 0 and gap_tuples(s.take_gaps()) == [("disconnect", T0, T0 + 10 * P, 9)]
    assert s.feed([M.Reading((1.0,), 101)], T0 + 11 * P)[0].flags == 0 and s.take_gaps() == []


def chk_fault_plan(M):
    for counter in (True, False):
        truth = O.fault_plan_truth(counter=counter)
        s, samples, gaps = drive(M, O.fault_plan_events(counter=counter), counter=counter)
        assert gap_tuples(gaps) == truth["gaps"], (counter, gap_tuples(gaps))
        c = s.counters()
        assert (c["rows"], c["duplicate"], c["late"], c["nonfinite"], c["repaired"], c["gaps"], c["missing"]) == \
            (truth["raw_rows"], truth["duplicates"], truth["late"], truth["nonfinite_cells"], truth["repaired"], len(truth["gaps"]), truth["missing_total"]), c
        rows = list(M.export_rows(samples, gaps))
        assert len(rows) == truth["export_rows"]
        assert {int(-r[1][1]) for r in rows if r[1] is not None} == truth["present"]
        assert all(b[0] > a[0] for a, b in zip(rows, rows[1:])), "times of the signals file strictly increase"


def chk_gap_rows(M):
    s = M.Stream(1, rate_hz=200, stall_s=60.0)
    out = []
    for n in range(100):
        if n != 50:
            out += s.feed([M.Reading((float(n),), n)], START + n * P)
    gaps = s.take_gaps()
    rows = list(M.export_rows(out, gaps))                                           # the default: with the gap row
    assert len(rows) == 100 and rows[50] == (START + 49 * P + 1, None), rows[49:52]
    assert len(list(M.export_rows(out, gaps, gap_rows=False))) == 99
    assert M.GAP_ROWS is True
    g = M.Gap("seq_gap", 1000, 1001, 1, "x")                                        # a gap row never takes the time of a real row, and is left out when there is no room
    assert [t for t, _ in M.export_rows(sample_rows(M, [(1000, (1.0,)), (1001, (2.0,))]), [g])] == [1000, 1001]
    g = M.Gap("seq_gap", 1000, 1002, 1, "x")
    assert [t for t, _ in M.export_rows(sample_rows(M, [(1000, (1.0,)), (1002, (2.0,))]), [g])] == [1000, 1001, 1002]
    assert [t for t, _ in M.export_rows(sample_rows(M, [(1000, (1.0,)), (1000, (2.0,)), (999, (3.0,)), (1001, (4.0,))]), [])] == [1000, 1001], "a time that is not after the row before is skipped"
    g = M.Gap("seq_gap", 1000, 1001, 1, "x")                                        # the gap says it ends at 1001, but the next real row is at 1500 (the row at 1001 was not exported): no room, no row
    assert [t for t, _ in M.export_rows(sample_rows(M, [(1000, (1.0,)), (1500, (2.0,))]), [g])] == [1000, 1500]


def chk_ring_dropped(M):
    r = M.Ring(1000)
    for i in range(5000):
        r.append(i)
    a = r.read(0)
    assert (a.seq0, a.dropped_before, len(a.items), a.items[0], a.items[-1], a.next, a.reset) == (4000, 4000, 1000, 4000, 4999, 5000, False)
    b = r.read(4500)
    assert (b.seq0, b.dropped_before, len(b.items), b.items[0], b.next) == (4500, 0, 500, 4500, 5000)
    c = r.read(3999, 10)                                                             # one before the oldest: exactly one lost
    assert (c.seq0, c.dropped_before, c.items, c.next) == (4000, 1, list(range(4000, 4010)), 4010)
    d = r.read(5001)
    assert (d.reset, d.items, d.dropped_before, d.seq0) == (True, list(range(4000, 5000)), 0, 4000)
    e = r.read(5000)
    assert (e.items, e.next, e.dropped_before, e.reset) == ([], 5000, 0, False)


def chk_guard_table(M):
    ok = {"127.0.0.1": "127.0.0.1", "10.255.255.255": "10.255.255.255", "172.16.0.1": "172.16.0.1", "172.31.255.255": "172.31.255.255", "192.168.1.20": "192.168.1.20",
          "169.254.1.1": "169.254.1.1", "::1": "::1", "[::1]": "::1", "fe80::1": "fe80::1", "fd12:3456:789a::1": "fd12:3456:789a::1", "::ffff:192.168.1.5": "192.168.1.5"}
    for host, ip in ok.items():
        assert M.check_private_host(host) == ip, host
    for host in ("8.8.8.8", "172.15.255.255", "172.32.0.1", "100.64.0.1", "169.253.1.1", "0.0.0.0", "224.0.0.1", "2001:4860:4860::8888", "::ffff:8.8.8.8", "::"):
        raises_live(M.check_private_host, host, code="host_public")
    for host in ("2130706433", "0177.0.0.1", "0x7f.0.0.1", "127.1", "10.0.0.1:80", "user@10.0.0.1", "10.0.0.1."):
        calls = []
        raises_live(M.check_private_host, host, lambda name: calls.append(name) or ["10.0.0.1"], code="host_invalid")
        assert calls == [], (host, "an odd number is refused before any look-up")
    seen = []
    resolver = lambda name: seen.append(name) or ["10.9.8.7", "93.184.216.34"]       # noqa: E731
    raises_live(M.check_private_host, "Mixed.Local.", resolver, code="host_public")  # one public address refuses the whole name
    assert seen == ["mixed.local"], seen
    assert M.check_private_host("box", lambda n: ["192.168.0.9", "10.0.0.2"]) == "192.168.0.9", "the first checked address is the one to connect to"
    assert M.check_private_host("box", lambda n: ["::ffff:10.0.0.2"]) == "10.0.0.2"


def chk_config_labels(M):
    base = {"id": "a", "kind": "serial", "port_name": "COM3", "channels": [{"label": "Heart rate", "unit": "bpm"}]}
    ok = M.parse_config(json.dumps({"sources": [base]}))
    assert ok.state == "ok" and ok.sources[0].channels[0].label == "Heart rate", ok
    for label, unit in (("time", ""), ("Time", ""), ("timestamp", "ns"), ("unix_s", ""), ("TIME_UTC", ""), ("time", "s"), ("Heart rate (bpm)", ""), ("a[b]", ""), ("=x", "")):
        src = dict(base, channels=[{"label": label, "unit": unit}])
        r = M.parse_config(json.dumps({"sources": [src]}))
        assert r.state == "invalid" and r.problems, (label, unit, r)
    assert M.parse_config(json.dumps({"sources": [dict(base, channels=[{"label": "Heart rate (bpm)", "unit": "bpm"}])]})).state == "ok"


def chk_device_clock(M):
    rs = O.device_readings(5, 600)
    dc = M.DeviceClock(64)
    delays = [r[3] for r in rs]
    want = O.sliding_min(delays, 64)
    for (d, arrival, true, delay), w in zip(rs, want):
        assert dc.map(d, arrival) - true == w, "mapped time = true time + the smallest delay of the window"
    # batches: readings that arrive together are mapped with ONE offset, the smallest delay of the batch's newest reading (written out here with plain loops: the batch counts once, at
    # the place of its newest reading, in a window of 64 readings)
    for size in (1, 2, 7, 20):
        batches = []
        for k in range(0, len(rs) - size + 1, size):
            group = rs[k:k + size]
            batches.append(([g[0] for g in group], max(g[1] for g in group)))
        dc = M.DeviceClock(64)
        history, i = [], 0
        for devs, arrival in batches:
            last = i + len(devs) - 1
            history.append((last, arrival - max(devs)))
            i += len(devs)
            want = min(d for idx, d in history if idx > last - 64)
            got = dc.observe(devs, arrival)
            assert got == want, (size, got, want)
            assert all(dev + got <= arrival for dev in devs), "a reading is never mapped later than the batch arrived"
    # a batch stays in the window until its NEWEST reading has left it: five readings with a delay of 10 ns, then single readings with a delay of 50 ns, in a window of 5 readings
    dc = M.DeviceClock(5)
    assert dc.observe([100, 101, 102, 103, 104], 114) == 10
    offsets = [dc.observe([200 + 10 * k], 250 + 10 * k) for k in range(5)]
    assert offsets == [10, 10, 10, 10, 50], offsets                       # the four readings after the batch still have it in their window; the fifth does not


def chk_rows_per_part(M):
    for n in (1, 2, 3, 7, 10, 59, 60):
        for rb, hb in ((None, 0), (30, 100), (9 * n + 21, 0), (1583, 5000)):
            for limits in ((M.PART_MAX_ROWS, M.PART_MAX_CELLS, M.PART_MAX_BYTES), (50, 1000, 10_000), (10 ** 9, 1000, 10 ** 9), (10 ** 9, 10 ** 9, 5000)):
                want = O.most_rows_in_part(n, rb if rb is not None else 19 + n * 25 + 2, hb, *limits)
                if want < 1:
                    continue
                assert M.rows_per_part(n, rb, hb, max_rows=limits[0], max_cells=limits[1], max_bytes=limits[2]) == want, (n, rb, hb, limits)


def chk_part_stems(M):
    assert M.PART_SUFFIX_WIDTH == 5 and M.MAX_PARTS == 999
    assert M.part_stem("simulated_demo", 7, 12) == "simulated_demo_p007" and M.part_stem("simulated_demo", 1, 1) == "simulated_demo"
    for kind in M.KINDS:
        stem = M.stem_for(kind, "z" * M.max_id_length(kind))
        names = {M.part_stem(stem, n, 999) for n in (1, 2, 9, 10, 99, 100, 998, 999)}
        assert len(names) == 8 and all(len(x) <= 40 and signals.display_stem(x) == x for x in names), kind
        if M.max_id_length(kind) < M.ID_MAX:
            assert len(M.stem_for(kind, "z" * (M.max_id_length(kind) + 1)) + "_p999") == 41
    for too_long, n, total in (("z" * 36, 1, 2), ("z" * 41, 1, 1), ("deadbeef", 1, 1)):                 # a name that the importer would cut or replace is refused, never made
        try:
            M.part_stem(too_long, n, total)
        except M.LiveError as e:
            assert e.code == "part_invalid"
        else:
            raise AssertionError("a stem that the importer would change was accepted")


def chk_disk(M):
    mb = 1024 * 1024
    assert M.disk_problem(500 * mb) is None and M.disk_problem(500 * mb - 1) and M.disk_problem(200 * mb, True) is None and M.disk_problem(200 * mb - 1, True)


CENTRAL = {"verified_table": chk_verified_table, "anchor_edge": chk_anchor_edge, "repair_strict": chk_repair_strict, "repaired_counts": chk_repaired_counts,
           "time_gap_boundary": chk_time_gap_boundary, "stall_boundary": chk_stall_boundary, "rate_missing": chk_rate_missing, "precedence": chk_precedence,
           "counter_rules": chk_counter_rules, "hole_after_repeat": chk_hole_after_repeat, "fault_plan": chk_fault_plan, "gap_rows": chk_gap_rows, "ring_dropped": chk_ring_dropped, "guard_table": chk_guard_table,
           "config_labels": chk_config_labels, "device_clock": chk_device_clock, "part_stems": chk_part_stems, "rows_per_part": chk_rows_per_part, "disk": chk_disk}

# (check, text in the source that must occur once, what to put there instead)
MUTATIONS = [
    ("verified_table", '"serial": False, "ble": False}', '"serial": True, "ble": False}'),
    ("verified_table", 'return f"untested_{kind}_{sid}" if not VERIFIED[kind] else f"{kind}_{sid}"', 'return f"{kind}_{sid}"'),
    ("verified_table", "if verification(kind)[\"status\"] in STATUSES:\n            return BANNER_TEXT", "if verification(kind)[\"status\"] == \"unverified\":\n            return BANNER_TEXT"),
    ("anchor_edge", "                if w != w0:\n                    exact = True\n                    break", "                if True:\n                    exact = True\n                    break"),
    ("repair_strict", "t = cand if prev is None or cand > prev else prev + 1", "t = cand if prev is None or cand > prev else prev"),
    ("repaired_counts", "        if t != own:\n            flags |= FLAG_REPAIRED", "        if t != cand:\n            flags |= FLAG_REPAIRED"),
    ("repaired_counts", "cand = arrival - (k - 1 - j) * self._period if self._period else arrival", "cand = arrival"),
    ("time_gap_boundary", "return self._period is not None and 2 * dt > 5 * self._period", "return self._period is not None and 2 * dt >= 5 * self._period"),
    ("time_gap_boundary", "return dt > self._max_gap_ns", "return dt >= self._max_gap_ns"),
    ("stall_boundary", "elif dt >= self._stall_ns:", "elif dt > self._stall_ns:"),
    ("stall_boundary", "self._stalled = now_ns - self._life_ns >= self._stall_ns", "self._stalled = now_ns - self._life_ns > self._stall_ns"),
    ("rate_missing", "return max(0, (silence_ns + period // 2) // period - 1)", "return max(0, silence_ns // period - 1)"),
    ("precedence", "            if self._lost_pending:\n                self._record(\"disconnect\"", "            if False:\n                self._record(\"disconnect\""),
    ("precedence", "            elif dt >= self._stall_ns:\n                self._record(\"stall\", prev, t, missing_seq if missing_seq > 0 else self._rate_missing(dt))",
     "            elif dt >= self._stall_ns:\n                self._record(\"stall\", prev, t, self._rate_missing(dt))"),
    ("precedence", "            elif restart:\n                self._record(\"restart\", prev, t, None)", "            elif False:\n                self._record(\"restart\", prev, t, None)"),
    ("hole_after_repeat", "        else:\n            self._decide_gap(prev, t, 0, False)", "        else:\n            pass"),
    ("counter_rules", "elif seq in self._seen_set:", "elif False:"),
    ("counter_rules", "elif self._max_seq - seq < LATE_WINDOW:", "elif self._max_seq - seq <= LATE_WINDOW:"),
    ("counter_rules", "while len(self._seen) > LATE_WINDOW:", "while len(self._seen) > LATE_WINDOW + 1:"),
    ("counter_rules", "        self._lost_pending = True\n        self._max_seq = None\n", "        self._lost_pending = True\n"),
    ("fault_plan", "    return not flags & EXCLUDED_FLAGS", "    return not flags & FLAG_DUPLICATE"),
    ("counter_rules", "            self._max_seq = seq\n            self._seen.append(seq)", "            self._max_seq = max(seq, self._max_seq or 0)\n            self._seen.append(seq)"),
    ("gap_rows", "GAP_ROWS = True ", "GAP_ROWS = False "),
    ("gap_rows", "            if at < end and (last is None or at > last):\n                last = at\n                yield at, None\n        if last is None or s.t_ns > last:",
     "            if (last is None or at > last):\n                last = at\n                yield at, None\n        if last is None or s.t_ns > last:"),
    ("gap_rows", "        if last is None or s.t_ns > last:\n            last = s.t_ns", "        if True:\n            last = s.t_ns"),
    ("ring_dropped", "dropped = 0 if reset else seq0 - cursor", "dropped = 0 if reset else seq0 - cursor + (1 if seq0 > cursor else 0)"),
    ("ring_dropped", "oldest = max(0, end - cap)\n            reset", "oldest = max(0, end - cap + 1)\n            reset"),
    ("ring_dropped", "reset = cursor > end", "reset = cursor >= end"),
    ("guard_table", '"172.16.0.0/12"', '"172.16.0.0/13"'),
    ("guard_table", '"192.168.0.0/16", "169.254.0.0/16"', '"192.168.0.0/16"'),
    ("guard_table", "    if _NUMBERISH.fullmatch(labels[-1]):", "    if False:"),
    ("guard_table", "if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:", "if False:"),
    ("guard_table", "    for answer in answers:\n        if not isinstance(answer, str):", "    for answer in answers[:1]:\n        if not isinstance(answer, str):"),
    ("guard_table", "    return check_private_hosts(host, resolver)[0]", "    return check_private_hosts(host, resolver)[-1]"),
    ("guard_table", "    return list(dict.fromkeys(checked))", "    return sorted(set(checked))"),
    ("config_labels", "if _fold(label) in signals.TIME_NAMES or _fold(cell) in signals.TIME_NAMES:", "if _fold(label) in signals.TIME_NAMES:"),
    ("config_labels", "if signals._split_header(cell, i) != (label, unit):", "if False:"),
    ("config_labels", "        if label[0] in \"=+-@\":", "        if False:"),
    ("device_clock", "        return dq[0][1]", "        return d"),
    ("device_clock", "while dq[0][0] <= last - self._window:", "while dq[0][0] < last - self._window:"),
    ("device_clock", "d = arrival_ns - max(times)", "d = arrival_ns - min(times)"),
    ("device_clock", "        last = self._i + len(times) - 1                                       # the place of the newest reading of the batch", "        last = self._i                                                        # the place of the newest reading of the batch"),
    ("device_clock", "        self._i += len(times)\n", "        self._i += 1\n"),
    ("rows_per_part", "n = min(max_rows, max_cells // n_channels, (max_bytes - header_bytes) // rb)", "n = min(max_rows, (max_bytes - header_bytes) // rb)"),
    ("rows_per_part", "n = min(max_rows, max_cells // n_channels, (max_bytes - header_bytes) // rb)", "n = min(max_rows, max_cells // n_channels, max_bytes // rb)"),
    ("part_stems", "PART_SUFFIX_WIDTH = 5 ", "PART_SUFFIX_WIDTH = 4 "),
    ("part_stems", 'out = stem if total == 1 else f"{stem}_p{n:03d}"', 'out = stem if total == 1 else f"{stem}_p{n}"'),
    ("part_stems", "    if len(out) > STEM_MAX or signals.display_stem(out) != out:", "    if False:"),
    ("disk", "if mb < DISK_STOP_MB else None)", "if mb <= DISK_STOP_MB else None)"),
    ("disk", "if mb < DISK_MIN_START_MB else None)", "if mb <= DISK_MIN_START_MB else None)"),
]


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.live_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module                                        # a NamedTuple looks its module up by name
    try:
        exec(compile(SOURCE.replace(needle, replacement), "live_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


class Mutations(unittest.TestCase):
    """The checks are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(L)

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL), {name for name, _, _ in MUTATIONS} - set(CENTRAL))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]!r}"):
                mutant = load_mutant(needle, replacement)
                with self.assertRaises(Exception, msg=f"the check {name!r} did not notice the change {replacement!r}"):
                    CENTRAL[name](mutant)

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CENTRAL) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")


# ---------------------------------------------------------------------------------------------------------------------------------
# kinds, the table of what is verified, stems
# ---------------------------------------------------------------------------------------------------------------------------------
class KindsAndVerification(unittest.TestCase):
    def test_nothing_is_verified_except_made_up_data(self):
        chk_verified_table(L)
        self.assertEqual(L.KINDS, ("simulated", "tcp_lines", "lsl", "pupil_realtime", "serial", "ble"), "the kinds are the owner's decision: a new one needs this line edited")
        self.assertEqual(L.STATUSES, ("synthetic", "unverified"), "there is no 'checked' status in this module")
        self.assertNotIn("csv_tail", L.KINDS)

    def test_the_guard_notices_a_kind_that_is_marked_verified(self):
        for kind in L.KINDS[1:]:
            with mock.patch.dict(L.VERIFIED, {kind: True}):
                with self.assertRaises(AssertionError, msg=kind):
                    chk_verified_table(L)
        with mock.patch.dict(L.VERIFIED, {"simulated": False}):
            with self.assertRaises(AssertionError):
                chk_verified_table(L)
        with mock.patch.dict(L.VERIFIED, {"banana": False}):
            with self.assertRaises(AssertionError):
                chk_verified_table(L)

    def test_a_real_kind_is_unverified_in_the_status_whatever_the_table_says(self):
        for kind in L.KINDS[1:]:
            self.assertEqual(L.verification(kind)["status"], "unverified")
            self.assertEqual(L.describe_kind(kind)["verification"]["text"], L.VERIFICATION_TEXT["unverified"])
        d = L.describe_kind("simulated")
        self.assertEqual((d["simulated"], d["verification"]["status"]), (True, "synthetic"))
        self.assertTrue(set(d) == {"kind", "title", "simulated", "verification", "network"})

    def test_unknown_kinds_are_refused_with_the_modules_own_error(self):
        for bad in ("csv_tail", "", None, 3, "SIMULATED", ["simulated"], b"simulated"):
            raises_live(L.verification, bad, code="kind_invalid")
            raises_live(L.stem_for, bad, "x", code="kind_invalid")
            raises_live(L.is_simulated, bad, code="kind_invalid")

    def test_stems_say_simulated_or_untested_and_fit_in_forty_characters(self):
        self.assertEqual([L.stem_for(k, "x1") for k in L.KINDS], ["simulated_x1", "untested_tcp_lines_x1", "untested_lsl_x1", "untested_pupil_realtime_x1", "untested_serial_x1", "untested_ble_x1"])
        self.assertEqual({k: L.max_id_length(k) for k in L.KINDS}, {"simulated": 24, "tcp_lines": 16, "lsl": 22, "pupil_realtime": 11, "serial": 19, "ble": 22},
                         "40 characters of stem, less 5 for the part ('_p007'), less the words in front of the id")
        for kind in L.KINDS:
            n = L.max_id_length(kind)
            stem = L.stem_for(kind, "z" * n)
            self.assertLessEqual(len(stem) + L.PART_SUFFIX_WIDTH, signals.STEM_MAX)
            self.assertEqual(signals.display_stem(stem), stem, "the viewer shows the stem as it is (so 'simulated' and 'untested' reach the group name)")
            if n < L.ID_MAX:
                longer = L.stem_for(kind, "z" * (n + 1)) + "_p999"
                self.assertEqual(len(longer), 41, "one more character and the viewer would cut the stem of the last part")
                self.assertNotEqual(signals.display_stem(longer), longer)
        self.assertEqual(L.stem_for("serial", "x"), "untested_serial_x")

    def test_the_stems_of_the_parts_of_a_session_stay_apart_for_the_longest_id_of_every_kind(self):
        self.assertEqual((L.PART_SUFFIX_WIDTH, L.MAX_PARTS), (5, 999))
        self.assertEqual([L.part_stem("simulated_demo", n, 3) for n in (1, 2, 3)], ["simulated_demo_p001", "simulated_demo_p002", "simulated_demo_p003"])
        self.assertEqual(L.part_stem("simulated_demo", 1, 1), "simulated_demo", "a session in one part has the plain stem")
        for kind in L.KINDS:
            stem = L.stem_for(kind, "z" * L.max_id_length(kind))
            names = {n: L.part_stem(stem, n, 999) for n in (1, 2, 9, 10, 99, 100, 998, 999)}
            self.assertEqual(len(set(names.values())), len(names), kind)
            for name in names.values():
                self.assertLessEqual(len(name), signals.STEM_MAX, name)
                self.assertEqual(signals.display_stem(name), name, name)
            self.assertEqual(names[999], stem + "_p999")
            self.assertEqual(L.part_stem(stem, 1, 1), stem)
        for bad in (("", 1, 1), (None, 1, 1), ("a", 0, 1), ("a", 2, 1), ("a", 1, 1000), ("a", 1, 0), ("a", True, 1), ("a", 1, True), ("a", 1.0, 1), ("z" * 41, 1, 1), ("z" * 36, 1, 2), ("deadbeef", 1, 1)):
            raises_live(L.part_stem, *bad, code="part_invalid")
        self.assertEqual(len(L.part_stem("z" * 35, 7, 9)), 40)
        with tempfile.TemporaryDirectory() as tmp:                                      # the importer, reading three parts of a session of the longest id, gives three groups
            text = O.csv_text(["timestamp [ns]", "Wave [a.u.]"], [(START + k * P, (float(k),)) for k in range(1, 6)])
            stem = L.stem_for("pupil_realtime", "z" * L.max_id_length("pupil_realtime"))
            groups = []
            for n in (1, 2, 3):
                path = Path(tmp) / (L.part_stem(stem, n, 3) + ".csv")
                path.write_text(text, encoding="utf-8")
                groups.append({t.group for t in signals.parse_signals(path, "UTC")}.pop())
            self.assertEqual(groups, [f"Imported: {stem}_p00{n}" for n in (1, 2, 3)])
            self.assertTrue(all(len(g) == len("Imported: ") + 40 for g in groups), "the longest stem of a part is exactly the 40 characters that the importer keeps")

    def test_the_group_of_a_replayed_simulated_file_says_simulated(self):
        text = O.csv_text(["timestamp [ns]", "Wave [a.u.]"], [(START + k * P, (float(k),)) for k in range(1, 6)])
        with tempfile.TemporaryDirectory() as tmp:
            for kind, sid, group in (("simulated", "demo", "Imported: simulated_demo"), ("serial", "belt", "Imported: untested_serial_belt"),
                                     ("pupil_realtime", "z" * 11, "Imported: untested_pupil_realtime_" + "z" * 11)):
                path = Path(tmp) / (L.stem_for(kind, sid) + ".csv")
                path.write_text(text, encoding="utf-8")
                parsed = signals.parse_signals(path, "UTC")
                self.assertEqual({t.group for t in parsed}, {group})
                self.assertEqual({t.id.split("_")[1] for t in parsed}, {group.split(": ")[1].split("_")[0]})

    def test_kind_tables_cover_exactly_the_kinds(self):
        for table in (L.KIND_TITLES, L.NETWORK_TEXT, L.KIND_SETTINGS, L._DEFAULTS):
            self.assertEqual(set(table), set(L.KINDS))
        self.assertEqual(set(L.VERIFICATION_TEXT), set(L.STATUSES))
        self.assertIn("No connection", L.NETWORK_TEXT["simulated"])
        for kind in ("lsl", "pupil_realtime"):
            self.assertIn("listen", L.NETWORK_TEXT[kind], "the two libraries that open their own sockets and listen on the local network say so")
            self.assertIn("does not check them", L.NETWORK_TEXT[kind])
        self.assertIn("checks the address itself", L.NETWORK_TEXT["tcp_lines"])
        for kind in ("serial", "ble"):
            self.assertTrue(L.NETWORK_TEXT[kind].startswith("No network connection"))


# ---------------------------------------------------------------------------------------------------------------------------------
# clocks
# ---------------------------------------------------------------------------------------------------------------------------------
class Clocks(unittest.TestCase):
    def test_the_anchor_is_found_on_the_edge_of_a_tick(self):
        chk_anchor_edge(L)

    def test_the_wall_clock_alone_would_repeat_times_and_the_viewer_would_drop_rows(self):
        """Exit criterion 1, the negative control: stamps from a clock that steps every 15.625 ms, written to a file as they are."""
        stamps = [O.quantised(START + k * P, O.TICK) for k in range(1, 2001)]
        text = O.csv_text(["timestamp [ns]", "Wave [a.u.]"], [(t, (float(k),)) for k, t in enumerate(stamps)])
        parsed = parse_text(text)
        self.assertEqual(parsed.rows, 641, "641 different stamps (10 s / 15.625 ms, plus the first)")
        self.assertEqual(parsed.notes, ["1359 rows had the same time as an earlier row; only the first row of each time was kept."])

    def test_200_hz_for_ten_seconds_on_a_wall_clock_that_steps_every_15_ms(self):
        """Exit criterion 1: 2,000 rows in, 2,000 rows out, strictly increasing, exact counts of repaired rows, the viewer's parser keeps all of them."""
        for size, repaired in ((1, 0), (7, 1714)):
            for rate in (200, None):
                if size == 1 and rate is None:
                    continue
                with self.subTest(batch=size, rate=rate):
                    c = O.FakeClocks(tick=O.TICK, wall_zero=START + 4_000_000)
                    clock = L.AnchoredClock(c.wall, c.perf)
                    t0 = c.t
                    s = L.Stream(1, rate_hz=rate)
                    out, k = [], 0
                    for n in O.batch_sizes(2000, size):
                        c.t = t0 + (k + n) * P                                    # the last reading of the batch is made now; the batch arrives with it
                        out += s.feed([(float(k + j),) for j in range(n)], clock.now_ns())
                        k += n
                    self.assertEqual(len(out), 2000)
                    self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(out, out[1:])))
                    self.assertEqual(s.counters()["repaired"], repaired if rate else (0 if size == 1 else 1714))
                    if rate:                                                     # with the rate known, every row is back at its true time (to within the anchor's 1 ms)
                        for i, x in enumerate(out):
                            self.assertLessEqual(abs(x.t_ns - (c.wall_zero + t0 + (i + 1) * P)), 1_000_000, i)
                    text = O.csv_text(["timestamp [ns]", "Wave [a.u.]"], [(x.t_ns, x.values) for x in out])
                    parsed = parse_text(text)
                    self.assertEqual((parsed.rows, parsed.notes), (2000, []))

    def test_stamps_from_the_stepping_clock_fed_straight_in_are_repaired_not_lost(self):
        chk_repaired_counts(L)
        s = L.Stream(1, rate_hz=200)
        out = []
        for k in range(1, 2001):
            out += s.feed([(float(k),)], O.quantised(k * P, O.TICK) + START)
        text = O.csv_text(["timestamp [ns]", "Wave [a.u.]"], [(x.t_ns, x.values) for x in out])
        parsed = parse_text(text)
        self.assertEqual((parsed.rows, parsed.notes), (2000, []))
        self.assertEqual(s.counters()["repaired"], 1359)

    def test_a_jump_of_the_pc_clock_later_does_not_move_the_times_and_is_reported(self):
        c = O.FakeClocks(tick=None, wall_zero=START)
        clock = L.AnchoredClock(c.wall, c.perf)
        c.t += 10 * NS
        before = clock.now_ns()
        c.step = 2 * NS                                                           # NTP puts the PC clock two seconds forward
        self.assertLessEqual(abs(clock.now_ns() - (before + c.cost)), 10_000)
        self.assertLessEqual(abs(clock.drift_ns() - 2 * NS), 1_000_000)
        c.step = -3 * NS
        self.assertLessEqual(abs(clock.drift_ns() + 3 * NS), 1_000_000)

    def test_the_wait_for_the_tick_is_bounded(self):
        calls = []
        frozen = lambda: calls.append("w") or START                                # noqa: E731 - a wall clock that never moves
        c = O.FakeClocks(tick=None)
        clock = L.AnchoredClock(frozen, c.perf)
        self.assertFalse(clock.exact)
        self.assertLessEqual(len(calls), 50_000_000 // 1000 + 4, "it stops when the perf clock says SPIN_LIMIT_NS has gone by")
        calls.clear()
        still = lambda: calls.append("p") or 5                                     # noqa: E731 - a perf clock that never moves either
        clock = L.AnchoredClock(frozen, still, spin_calls=1000)
        self.assertFalse(clock.exact)
        self.assertLessEqual(len(calls), 2 * 1000 + 6)
        zero = L.AnchoredClock(frozen, c.perf, spin_limit_ns=0)
        self.assertFalse(zero.exact)

    def test_clocks_that_cannot_be_used_are_refused(self):
        good = O.FakeClocks().perf

        def broken():
            raise OSError("the clock failed")

        for wall, perf in ((None, good), (good, None), (lambda: "5", good), (good, lambda: 1.5), (lambda: True, good), (good, lambda: 1 << 70), (broken, good), (good, broken),
                           (good, lambda: None)):
            raises_live(L.AnchoredClock, wall, perf, code="clock_invalid")
        for kw in ({"spin_limit_ns": -1}, {"spin_limit_ns": 1.5}, {"spin_calls": 0}, {"spin_calls": True}):
            raises_live(L.AnchoredClock, good, good, code="clock_invalid", **kw)

    def test_a_device_clock_is_mapped_to_within_the_delay_that_was_put_in(self):
        chk_device_clock(L)
        L_, J = 20_000_000, 30_000_000
        for seed, drift in ((1, 0.0), (2, 50.0), (3, -50.0)):
            rs = O.device_readings(seed, 3000, latency_ns=L_, jitter_ns=J, drift_ppm=drift)
            dc = L.DeviceClock(256)
            slack = int(255 * P * abs(drift) * 1e-6) + 1                          # the offset moves by this much within the window
            for d, arrival, true, _ in rs:
                mapped = dc.map(d, arrival)
                self.assertLessEqual(mapped, arrival, "a reading is never mapped to after it arrived")
                self.assertTrue(L_ - slack <= mapped - true <= L_ + J + slack, (seed, mapped - true))

    def test_the_window_of_the_device_clock_and_its_reset(self):
        dc = L.DeviceClock(3)
        self.assertIsNone(dc.offset_ns)
        # (device, arrival) -> arrival - device: (0, 10) 10; (1, 10) 9; (2, 15) 13; (3, 20) 17; (4, 30) 26. The smallest of the last three: 10, 9, 9, 9, 13. Mapped = device + that.
        self.assertEqual([dc.map(0, 10), dc.map(1, 10), dc.map(2, 15), dc.map(3, 20), dc.map(4, 30)], [10, 10, 11, 12, 17])
        self.assertEqual(dc.offset_ns, 13)
        dc.reset()
        self.assertIsNone(dc.offset_ns)
        for bad in (0, -1, True, 1.5, "3", None, 2_000_000):
            raises_live(L.DeviceClock, bad, code="device_invalid")
        raises_live(dc.map, "1", 2, code="device_invalid")
        raises_live(dc.map, 1, 2.5, code="device_invalid")


# ---------------------------------------------------------------------------------------------------------------------------------
# the stream: time, flags, gaps
# ---------------------------------------------------------------------------------------------------------------------------------
class StreamTime(unittest.TestCase):
    def test_a_batch_is_spread_back_from_its_arrival_and_the_spread_rows_are_repaired(self):
        s = L.Stream(1, rate_hz=200)
        A = START + NS
        out = s.feed([(1.0,), (2.0,), (3.0,)], A)
        self.assertEqual([x.t_ns for x in out], [A - 2 * P, A - P, A])
        self.assertEqual([x.flags for x in out], [L.FLAG_REPAIRED, L.FLAG_REPAIRED, 0])
        self.assertEqual([x.arrival_ns for x in out], [A, A, A], "the raw record keeps the arrival time of the batch")
        out = s.feed([(4.0,), (5.0,), (6.0,)], A + 3 * P)
        self.assertEqual([x.t_ns for x in out], [A + P, A + 2 * P, A + 3 * P])
        self.assertEqual(s.take_gaps(), [])

    def test_a_burst_that_arrives_at_once_cannot_go_back_before_the_rows_already_made(self):
        s = L.Stream(1, rate_hz=200, stall_s=60.0)
        A = START
        s.feed([(0.0,)], A)
        out = s.feed([(float(j),) for j in range(500)], A + P)
        self.assertEqual([x.t_ns for x in out[:3]], [A + 1, A + 2, A + 3])
        self.assertEqual(out[498].t_ns, A + 499)
        self.assertEqual(out[499].t_ns, A + P)
        self.assertEqual(sum(1 for x in out if x.flags & L.FLAG_REPAIRED), 499)
        self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(out, out[1:])))
        self.assertEqual(s.take_gaps(), [], "the rows fill the time: no hole")

    def test_the_repair_keeps_times_strictly_increasing(self):
        chk_repair_strict(L)

    def test_repaired_counts_are_exact(self):
        chk_repaired_counts(L)

    def test_a_batch_of_readings_keeps_the_spacing_that_the_device_gave_it(self):
        """The first batch of a connection: 20 readings 5 ms apart on the device's own clock, read together 40 ms after the newest was made. Mapping each reading on its own put
        them all on the arrival time, 1 ns apart (and 'repaired'); one offset for the batch keeps the 5 ms. Hand-worked: the newest reading lands on the arrival time (the smallest
        delay is its own), the others 5 ms, 10 ms ... earlier."""
        dev0 = 9_000_000_000_000
        devs = [dev0 + k * P for k in range(20)]
        arrival = START + 777 * NS
        s = L.Stream(1, rate_hz=200, time_basis="device_mapped", device_clock=L.DeviceClock())
        rows = s.feed([L.Reading((float(k),), None, d) for k, d in enumerate(devs)], arrival)
        self.assertEqual([r.t_ns for r in rows], [arrival - (19 - k) * P for k in range(20)])
        self.assertEqual([r.flags for r in rows], [0] * 20, "no row was moved: the times are the device's own")
        self.assertEqual(s.counters()["repaired"], 0)
        # the next batch arrives with a longer delay (30 ms more): the offset does not grow (the smallest delay of the window is kept), the spacing is the device's again
        devs2 = [devs[-1] + (k + 1) * P for k in range(20)]
        rows2 = s.feed([L.Reading((float(k),), None, d) for k, d in enumerate(devs2)], arrival + 20 * P + 30_000_000)
        self.assertEqual([r.t_ns for r in rows2], [arrival + (k + 1) * P for k in range(20)])
        self.assertEqual(s.take_gaps(), [])
        # a batch of readings where some come without a device time: those are stamped on arrival and flagged, the others keep the device's spacing
        s = L.Stream(1, rate_hz=200, time_basis="device_mapped", device_clock=L.DeviceClock())
        rows = s.feed([L.Reading((1.0,), None, devs[0]), L.Reading((2.0,), None, None), L.Reading((3.0,), None, devs[2])], arrival)
        self.assertEqual([r.t_ns for r in rows], [arrival - 2 * P, arrival - P, arrival], "the one without a time is placed by the rate, between its neighbours")
        self.assertEqual([bool(r.flags & L.FLAG_REPAIRED) for r in rows], [False, True, False])

    def test_a_device_clock_mapped_onto_the_pc_time(self):
        A = START
        dc = L.DeviceClock(4)
        s = L.Stream(1, rate_hz=100, time_basis="device_mapped", device_clock=dc, stall_s=60.0)
        ms = 1_000_000
        # arrival - device: A-1000+5, A-1000+3, A-1000+9: the smallest so far is 5, 3, 3
        a = s.feed([L.Reading((1.0,), None, 1000)], A + 5)
        b = s.feed([L.Reading((1.0,), None, 1000 + 10 * ms)], A + 10 * ms + 3)
        c = s.feed([L.Reading((1.0,), None, 1000 + 20 * ms)], A + 20 * ms + 9)
        self.assertEqual([x[0].t_ns for x in (a, b, c)], [A + 5, A + 10 * ms + 3, A + 20 * ms + 3])
        self.assertEqual([x[0].flags for x in (a, b, c)], [0, 0, 0])
        d = s.feed([L.Reading((1.0,), None, None)], A + 30 * ms)                  # no device time in a device basis: the arrival time, and it says so
        self.assertEqual((d[0].t_ns, d[0].flags), (A + 30 * ms, L.FLAG_REPAIRED))
        self.assertEqual(s.take_gaps(), [])

    def test_a_remote_clock_is_used_as_given_plus_the_stored_offset(self):
        s = L.Stream(1, time_basis="remote_unix", offset_ns=100, rate_hz=100)
        a = s.feed([L.Reading((1.0,), None, 5000)], START)[0]
        b = s.feed([L.Reading((1.0,), None, 5000)], START)[0]                     # the device repeats its time: moved up by one
        c = s.feed([L.Reading((1.0,), None, 4000)], START)[0]                     # and goes back: moved up again
        self.assertEqual([(x.t_ns, x.flags) for x in (a, b, c)], [(5100, 0), (5101, L.FLAG_REPAIRED), (5102, L.FLAG_REPAIRED)])
        self.assertEqual([x.device_t_ns for x in (a, b, c)], [5000, 5000, 4000])

    def test_values_that_are_not_numbers_become_empty_cells_and_the_row_stays(self):
        s = L.Stream(7)
        out = s.feed([(math.nan, math.inf, -math.inf, 1e400, 10 ** 400, "1.5", True)], START)[0]
        self.assertEqual(out.values, (None,) * 7)
        self.assertEqual(out.flags, L.FLAG_NONFINITE)
        out = s.feed([(None, 3, 2.5, Fraction_(1, 4), b"1", [1], object())], START + 1)[0]
        self.assertEqual(out.values, (None, 3.0, 2.5, 0.25, None, None, None))
        self.assertTrue(all(v is None or type(v) is float for v in out.values))
        self.assertEqual(s.counters()["nonfinite"], 7 + 4)

    def test_a_reading_of_the_wrong_shape_is_counted_and_makes_no_row(self):
        s = L.Stream(2)
        out = s.feed([(1.0, 2.0), (1.0,), "ab", b"ab", {1: 2, 3: 4}, None, 5, (1.0, 2.0, 3.0), {"a", "b"}, L.Reading((1.0,), 1, 1), L.Reading((3.0, 4.0), 7, 8)], START)
        self.assertEqual([x.values for x in out], [(1.0, 2.0), (3.0, 4.0)])
        self.assertEqual(s.counters()["rejected"], 9)
        self.assertEqual(s.counters()["rows"], 2)
        self.assertEqual([(x.device_seq, x.device_t_ns) for x in out], [(None, None), (7, 8)])
        out = s.feed([L.Reading((1.0, 2.0), True, 1.5)], START + 10 * P)          # a counter that is not a whole number is ignored, not an error
        self.assertEqual((out[0].device_seq, out[0].device_t_ns), (None, None))
        self.assertEqual(s.feed([], START + 11 * P), [])
        self.assertEqual(s.feed(iter([(1.0, 2.0)]), START + 12 * P)[0].values, (1.0, 2.0))

    def test_what_is_wrong_with_the_call_is_the_modules_own_error(self):
        s = L.Stream(1)
        for bad in (None, 1.5, "5", True, 1 << 70):
            raises_live(s.feed, [], bad, code="arrival_invalid")
            raises_live(s.lost, bad, code="arrival_invalid")
            raises_live(s.resumed, bad, code="arrival_invalid")
            raises_live(s.check_stall, bad, code="arrival_invalid")
            raises_live(s.finish, bad, code="arrival_invalid")
        raises_live(s.feed, 5, START, code="readings_invalid")
        for kw in ({"n_channels": 0}, {"n_channels": 61}, {"n_channels": True}, {"n_channels": 1, "rate_hz": 0}, {"n_channels": 1, "rate_hz": 1001}, {"n_channels": 1, "rate_hz": math.nan},
                   {"n_channels": 1, "rate_hz": True}, {"n_channels": 1, "max_gap_s": 0}, {"n_channels": 1, "stall_s": -1}, {"n_channels": 1, "time_basis": "x"},
                   {"n_channels": 1, "time_basis": "device_mapped"}, {"n_channels": 1, "offset_ns": 1.5}, {"n_channels": 1, "start_ns": "0"}):
            raises_live(L.Stream, code="stream_invalid", **kw)
        self.assertEqual(L.Stream(60, rate_hz=1000).n_channels, 60, "the limits themselves are fine")


def Fraction_(a, b):
    from fractions import Fraction
    return Fraction(a, b)


class StreamGaps(unittest.TestCase):
    def test_fault_plan_with_a_counter(self):
        """Exit criterion 2: a dropped block, a stall of 3 s, duplicates, a reversed trio, values that are not numbers and a disconnect give the exact gap list and row counts."""
        truth = O.fault_plan_truth(counter=True)
        self.assertEqual((truth["raw_rows"], truth["export_rows"], truth["missing_total"]), (10555, 10552, 1452), "worked out by hand in live_oracle: 12,000 - 50 - 600 - 800 + 5; minus 7; plus 4 gap rows")
        s, samples, gaps = drive(L, O.fault_plan_events(counter=True))
        chk_fault_plan(L)
        self.assertEqual(len(samples), 10555)
        flags = {n: sum(1 for x in samples if x.flags & (1 << i)) for i, n in enumerate(L.FLAG_NAMES)}
        self.assertEqual(flags, {"repaired": 0, "duplicate": 5, "late": 2, "nonfinite": 4})
        for g in gaps:
            self.assertEqual(g.note, L.GAP_TEXT[g.kind])
        # the late rows are 7001 and 7000 (they arrive after 7002), the repeats are the second copies of 6000 .. 6004
        late = sorted(int(x.values[0]) for x in samples if x.flags & L.FLAG_LATE)
        dup = sorted(int(x.values[0]) for x in samples if x.flags & L.FLAG_DUPLICATE)
        self.assertEqual((late, dup), ([7000, 7001], [6000, 6001, 6002, 6003, 6004]))
        empty = [x.device_seq for x in samples if x.values[0] is None]
        self.assertEqual(empty, [8000, 8001, 8002, 8003], "the four readings whose first value is not a number are rows with an empty cell, in their place")
        self.assertTrue(all(x.values[1] == -float(x.device_seq) for x in samples if x.device_seq in (8000, 8001, 8002, 8003)), "and their other value is there")

    def test_fault_plan_without_a_counter(self):
        truth = O.fault_plan_truth(counter=False)
        self.assertEqual(gap_tuples(drive(L, O.fault_plan_events(counter=False), counter=False)[2]), truth["gaps"])
        s, samples, gaps = drive(L, O.fault_plan_events(counter=False), counter=False)
        self.assertEqual([g.kind for g in gaps], ["time_gap", "stall", "disconnect"], "without a counter the dropped block is found by the time")
        self.assertEqual(len(samples), 10550)

    def test_the_watchdog_changes_nothing_in_the_gap_list(self):
        """check_stall is called in every silence, as the hub's watchdog would: it says 'stalled' exactly stall_s after the last sign of life (and not before), only while the
        connection is up, and the gap list is still the one of the plan: one gap for the stall, not two."""
        s = L.Stream(2, rate_hz=200, stall_s=2.0, start_ns=START)
        last, stalls = START, []
        for ev in O.fault_plan_events(counter=True):
            if ev[0] == "batch":
                t = ev[1]
                if s.connected and t - last > 30 * P:                                  # a silence: ask the watchdog just before and just at the limit
                    self.assertFalse(s.check_stall(min(t, last + 2 * NS - 1)))
                    if t - last >= 2 * NS:
                        self.assertTrue(s.check_stall(last + 2 * NS))
                        stalls.append(last + 2 * NS)
                s.feed([L.Reading(v, seq) for v, seq in ev[2]], t)
                self.assertFalse(s.stalled, "a row ends the stall")
                last = t
            elif ev[0] == "lost":
                s.lost(ev[1])
                self.assertFalse(s.check_stall(ev[1] + 100 * NS), "no stall while the connection is down")
            else:
                s.resumed(ev[1])
                last = ev[1]                                                           # the watchdog counts from the reconnect
        self.assertEqual(gap_tuples(s.take_gaps()), O.fault_plan_truth(counter=True)["gaps"])
        self.assertEqual(stalls, [O.tick_time(3999) + 2 * NS], "the stall of 3 s is seen exactly stall_s after the last row; the disconnect is not a stall")

    def test_jitter_of_twenty_percent_creates_no_gap(self):
        for seed in (1, 2, 3):
            for fraction in (0.2, 0.4):
                s = L.Stream(1, rate_hz=200)
                out = []
                for k, t in enumerate(O.jitter_arrivals(seed, 2000, fraction=fraction)):
                    out += s.feed([(float(k),)], t)
                self.assertEqual((len(out), s.take_gaps(), s.counters()["repaired"]), (2000, [], 0), (seed, fraction))
                self.assertTrue(all(b.t_ns > a.t_ns for a, b in zip(out, out[1:])))

    def test_the_limit_of_a_time_gap_is_two_and_a_half_periods(self):
        chk_time_gap_boundary(L)

    def test_the_limit_of_a_stall_is_stall_s(self):
        chk_stall_boundary(L)

    def test_the_estimate_of_missing_values_rounds_to_the_nearest_whole_number(self):
        chk_rate_missing(L)

    def test_one_hole_gives_one_gap_and_the_first_rule_that_fits_names_it(self):
        chk_precedence(L)

    def test_the_counters_of_the_device(self):
        chk_counter_rules(L)

    def test_the_counter_is_forgotten_after_a_lost_connection(self):
        s = one(L, 5000, START)
        s.lost(START + P)
        s.feed([L.Reading((1.0,), 3)], START + 10 * P)                              # a device that comes back and counts from the start is not a restart, not a repeat
        self.assertEqual(gap_tuples(s.take_gaps()), [("disconnect", START, START + 10 * P, 9)])
        out = s.feed([L.Reading((1.0,), 4)], START + 11 * P)
        self.assertEqual((out[0].flags, s.take_gaps()), (0, []))

    def test_a_stream_without_rate_has_no_time_gap_unless_it_is_told_the_limit(self):
        s = L.Stream(1, stall_s=60.0)
        s.feed([(1.0,)], START)
        s.feed([(1.0,)], START + 30 * NS)
        self.assertEqual(s.take_gaps(), [])
        s = L.Stream(1)                                                             # the default stall limit still finds a long silence, and cannot say how many are missing
        s.feed([(1.0,)], START)
        s.feed([(1.0,)], START + 3 * NS)
        self.assertEqual(gap_tuples(s.take_gaps()), [("stall", START, START + 3 * NS, None)])

    def test_finish_closes_a_hole_that_is_still_open(self):
        end = START + 5 * NS
        s = one(L, None, START)
        s.lost(START + P)
        self.assertEqual(gap_tuples(s.finish(end)), [("disconnect", START, end, 999)])
        self.assertEqual(s.finish(end + NS), [], "a second call makes nothing")
        self.assertEqual(len(s.take_gaps()), 1)
        s = one(L, None, START)
        self.assertEqual(gap_tuples(s.finish(START + 3 * NS)), [("stall", START, START + 3 * NS, 599)])
        s = one(L, None, START)
        self.assertEqual(s.finish(START + 2 * NS - 1), [], "a silence shorter than stall_s at the end is no gap")
        s = L.Stream(1, rate_hz=200)
        self.assertEqual(s.finish(END_ := START), [], "a stream that never had a row has no gap")
        s = L.Stream(1, rate_hz=200)
        s.lost(START)
        s.feed([(1.0,)], START + NS)
        self.assertEqual(s.take_gaps(), [], "a loss before the first row has no row before it to start from")

    def test_the_watchdog_counts_from_the_start_the_reconnect_and_the_last_batch(self):
        s = L.Stream(1, rate_hz=200, stall_s=2.0)
        self.assertFalse(s.check_stall(START))                                       # the first call starts the clock of a source that was never heard from
        self.assertFalse(s.check_stall(START + 2 * NS - 1))
        self.assertTrue(s.check_stall(START + 2 * NS))
        s.lost(START + 3 * NS)
        self.assertFalse(s.check_stall(START + 100 * NS), "a connection that is down is not 'connected but silent'")
        self.assertFalse(s.connected)
        s.resumed(START + 200 * NS)
        self.assertTrue(s.connected)
        self.assertFalse(s.check_stall(START + 202 * NS - 1))
        self.assertTrue(s.check_stall(START + 202 * NS))
        s.feed([(1.0,)], START + 203 * NS)
        self.assertEqual(gap_tuples(s.take_gaps()), [], "no row before: nothing to start a gap from")
        self.assertEqual(s.last_t_ns, START + 203 * NS)

    def test_the_number_of_values_in_a_silence_is_worked_out_in_one_place(self):
        """Hand-worked: a period of 5 ms; a silence is counted in whole periods (halves round up) and the row at its end is not missing."""
        self.assertEqual((L.period_ns(200), L.period_ns(3), L.period_ns(1e9), L.period_ns(None), L.period_ns(0)), (5_000_000, 333_333_333, 1, None, None))
        p = 5_000_000
        for silence, missing in ((3 * NS, 599), (3 * NS + p, 600), (12_500_000, 2), (12_499_999, 1), (7_500_000, 1), (7_499_999, 0), (2_500_000, 0), (2_499_999, 0), (0, 0), (-p, 0)):
            self.assertEqual(L.missing_values(silence, p), missing, silence)
        self.assertIsNone(L.missing_values(3 * NS, None))
        self.assertIsNone(L.missing_values(3 * NS, 0))
        # a stream and the function agree
        s = L.Stream(1, rate_hz=200, stall_s=60.0)
        s.feed([(1.0,)], START)
        s.feed([(1.0,)], START + 3 * NS)
        self.assertEqual(gap_tuples(s.take_gaps()), [("time_gap", START, START + 3 * NS, L.missing_values(3 * NS, L.period_ns(200)))])

    def test_a_hole_that_is_said_twice_is_one_gap(self):
        g = lambda kind, a, b, m: L.Gap(kind, a, b, m, L.GAP_TEXT[kind])         # noqa: E731
        stall, disconnect, other = g("stall", 100, 300, 3), g("disconnect", 100, 900, 9), g("seq_gap", 1000, 1100, 2)
        self.assertEqual(L.merge_gaps([stall, other, disconnect]), [disconnect, other], "the one that reaches furthest, at the place of the first")
        self.assertEqual(L.merge_gaps([disconnect, stall]), [disconnect])
        self.assertEqual(L.merge_gaps([stall, g("time_gap", 100, 300, 4)]), [stall], "the same end: the first stays")
        self.assertEqual(L.merge_gaps([]), [])
        self.assertEqual(L.merge_gaps(iter([other, stall])), [other, stall], "different holes stay, in order")
        self.assertEqual(L.merge_gaps([g("time_gap", 1, 2, 1), g("time_gap", 2, 3, 1)]), [g("time_gap", 1, 2, 1), g("time_gap", 2, 3, 1)], "neighbours are not the same hole")

    def test_take_gaps_hands_over_each_gap_once(self):
        s = one(L, 0, START)
        s.feed([L.Reading((1.0,), 3)], START + 3 * P)
        self.assertEqual(len(s.take_gaps()), 1)
        self.assertEqual(s.take_gaps(), [])
        self.assertEqual(s.counters()["gaps"], 1)

    def test_from_config_takes_the_channels_rate_and_limits_of_a_source(self):
        cfg = L.parse_config(json.dumps({"sources": [{"id": "w", "kind": "serial", "port_name": "COM4", "rate_hz": 50, "stall_s": 7, "max_gap_s": 0.5,
                                                      "channels": ["A", "B", "C"]}]})).sources[0]
        s = L.Stream.from_config(cfg)
        self.assertEqual((s.n_channels, s._period, s._stall_ns, s._max_gap_ns), (3, 20_000_000, 7 * NS, NS // 2))


# ---------------------------------------------------------------------------------------------------------------------------------
# the signals file as the viewer reads it
# ---------------------------------------------------------------------------------------------------------------------------------
class Replay(unittest.TestCase):
    HEADER = ["timestamp [ns]", "Value [a.u.]"]

    def series_with_a_hole(self, missing_at=50, width=1, n=100):
        s = L.Stream(1, rate_hz=200, stall_s=60.0)
        out = []
        for k in range(n):
            if not missing_at <= k < missing_at + width:
                out += s.feed([L.Reading((float(k),), k)], START + k * P)
        return out, s.take_gaps()

    def lineruns_in_node(self, parsed):
        """The runs that web/js/tracks.js (makeSeries -> lineRuns) draws for the first track of a parsed file: the viewer's own code, copied to a temp folder."""
        track = parsed[0]
        t_ms = [(ns - START) / 1e6 for ns in parsed.t_ns]
        v = [None if x != x else x for x in track.v]
        with tempfile.TemporaryDirectory() as d:
            for name in ("tracks.js", "units.js"):
                shutil.copy(ROOT / "gazewake" / "web" / "js" / name, Path(d) / name)
            (Path(d) / "package.json").write_text('{"type":"module"}', encoding="utf-8")
            script = ("import { makeSeries } from './tracks.js';\nimport { readFileSync } from 'node:fs';\n"
                      "const d = JSON.parse(readFileSync(0, 'utf8'));\n"
                      "const s = makeSeries({ id: 'x', kind: 'line', label: 'x', unit: '', dt_ms: null }, { t_ms: d.t, v: d.v }, 0);\n"
                      "console.log(JSON.stringify(Array.from(s.runs)));\n")
            r = subprocess.run([NODE, "--input-type=module", "-e", script], input=json.dumps({"t": t_ms, "v": v}), capture_output=True, text=True, cwd=d, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        return json.loads(r.stdout)

    def test_the_gap_row_is_a_row_with_a_time_and_empty_cells_that_the_importer_keeps(self):
        out, gaps = self.series_with_a_hole()
        self.assertEqual(gap_tuples(gaps), [("seq_gap", START + 49 * P, START + 51 * P, 1)])
        rows = list(L.export_rows(out, gaps))
        parsed = parse_text(O.csv_text(self.HEADER, rows))
        self.assertEqual(parsed.rows, 100, "99 values and the gap row")
        self.assertEqual(parsed.notes, [])
        v = list(parsed[0].v)
        self.assertTrue(math.isnan(v[50]) and not any(math.isnan(x) for i, x in enumerate(v) if i != 50), "the gap row is a missing value, and nothing else is")
        self.assertEqual(list(parsed.t_ns)[50], START + 49 * P + 1)
        self.assertEqual(parsed[0].kind, "line")
        plain = parse_text(O.csv_text(self.HEADER, list(L.export_rows(out, gaps, gap_rows=False))))
        self.assertEqual((plain.rows, plain.notes), (99, []))

    @unittest.skipUnless(NODE, "node is not installed")
    def test_the_viewer_breaks_the_line_at_the_gap_row_and_only_because_of_it(self):
        """The decision GAP_ROWS = True: with one value missing the two neighbours are 2 periods apart, less than the 2.5 that the viewer takes for a break, so without the
        row the line is drawn straight across the hole; with it, the line is cut."""
        out, gaps = self.series_with_a_hole()
        with_row = parse_text(O.csv_text(self.HEADER, list(L.export_rows(out, gaps))))
        without = parse_text(O.csv_text(self.HEADER, list(L.export_rows(out, gaps, gap_rows=False))))
        self.assertEqual(self.lineruns_in_node(with_row), [0, 50, 51, 100])
        self.assertEqual(self.lineruns_in_node(without), [0, 99], "the control: no row, no break")
        # a wide hole is cut by the viewer anyway (so the row does no harm there): 4 missing values
        out, gaps = self.series_with_a_hole(width=4)
        self.assertEqual(self.lineruns_in_node(parse_text(O.csv_text(self.HEADER, list(L.export_rows(out, gaps))))), [0, 50, 51, 97])
        self.assertEqual(self.lineruns_in_node(parse_text(O.csv_text(self.HEADER, list(L.export_rows(out, gaps, gap_rows=False))))), [0, 50, 50, 96])

    @unittest.skipUnless(NODE, "node is not installed")
    def test_a_value_that_is_not_a_number_breaks_the_line_too(self):
        s = L.Stream(1, rate_hz=200)
        out = []
        for k in range(20):
            out += s.feed([(math.nan if k == 7 else float(k),)], START + k * P)
        parsed = parse_text(O.csv_text(self.HEADER, list(L.export_rows(out, s.take_gaps()))))
        self.assertEqual(parsed.rows, 20)
        self.assertEqual(self.lineruns_in_node(parsed), [0, 7, 8, 20])

    def test_the_rows_of_the_signals_file_are_strictly_increasing_whatever_goes_in(self):
        g = [L.Gap("seq_gap", 100, 105, 3, "x"), L.Gap("stall", 100, 200, 9, "y"), L.Gap("time_gap", 300, 301, None, "z")]
        samples = sample_rows(L, [(50, (1.0,)), (100, (2.0,)), (100, (3.0,)), (90, (4.0,)), (200, (5.0,)), (400, (6.0,))])
        samples.insert(2, L.Sample(150, (9.0,), L.FLAG_DUPLICATE))
        samples.insert(3, L.Sample(160, (9.0,), L.FLAG_LATE))
        rows = list(L.export_rows(samples, g))
        self.assertEqual([t for t, _ in rows], [50, 100, 101, 200, 400], "the 3 gaps give rows at 101 (once) and none at 101 for the second; 301 would sit beyond the gap's end")
        self.assertEqual([v for _, v in rows], [(1.0,), (2.0,), None, (5.0,), (6.0,)])
        self.assertEqual(list(L.export_rows([], [L.Gap("stall", 10, 20, None, "x")])), [(11, None)], "a gap at the end of the data is a row too")
        self.assertEqual(list(L.export_rows([], [])), [])

    def test_a_gap_row_never_takes_the_time_of_a_real_row(self):
        chk_gap_rows(L)
        for end in (1001, 1002):
            rows = list(L.export_rows(sample_rows(L, [(1000, (1.0,)), (end, (2.0,))]), [L.Gap("time_gap", 1000, end, None, "x")]))
            times = [t for t, _ in rows]
            self.assertEqual(len(times), len(set(times)))
        out, gaps = self.series_with_a_hole(width=1)
        rows = list(L.export_rows(out, gaps * 3))
        self.assertEqual(len(rows), len({t for t, _ in rows}), "repeated gaps make one row")

    def test_the_header_and_the_number_text(self):
        ch = [L.Channel("c1", "Heart rate", "bpm"), L.Channel("c2", "Level", "")]
        self.assertEqual(L.signals_header(ch), ["timestamp [ns]", "Heart rate [bpm]", "Level"])
        self.assertEqual(L.TIME_HEADER, "timestamp [ns]")
        self.assertEqual([L.format_value(x) for x in (None, 1, 0.1, -2.5e-7, 1e22, 12345678901234567.0)], ["", "1.0", "0.1", "-2.5e-07", "1e+22", "1.2345678901234568e+16"])
        for bad in (math.nan, math.inf, "1", True, object(), [1]):
            raises_live(L.format_value, bad, code="value_invalid")
        self.assertEqual(signals.TIME_NAMES.count("timestamp [ns]"), 1, "the header cell is a name the importer takes for the time")

    def test_the_longest_value_text_and_the_longest_row_fit_the_bound(self):
        rng = random.Random(7)
        longest = 0
        for _ in range(20000):
            x = rng.choice((rng.uniform(-1, 1) * 10 ** rng.randint(-320, 308), rng.random(), -rng.random() * 1e-5))
            if math.isfinite(x):
                longest = max(longest, len(L.format_value(x)))
        self.assertLessEqual(longest, 24)
        self.assertEqual(len(L.format_value(-1.7976931348623157e308)), 24)
        for n in (1, 2, 17, 60):
            row = ",".join([str(1_700_000_000_123_456_789)] + [L.format_value(-1.7976931348623157e308)] * n)
            self.assertEqual(len((row + "\r\n").encode()), L.row_bytes_bound(n), n)
            self.assertEqual(L.row_bytes_bound(n), 19 + 25 * n + 2)

    def test_the_importers_limits_and_ours(self):
        self.assertEqual(L.MAX_CHANNELS, signals.MAX_NUMERIC_COLUMNS)
        self.assertLess(L.PART_MAX_ROWS, signals.MAX_ROWS)
        self.assertLess(L.PART_MAX_CELLS, signals.MAX_CELLS)
        self.assertLess(L.PART_MAX_BYTES, signals.MAX_BYTES)
        self.assertEqual((L.PART_MAX_ROWS, L.PART_MAX_CELLS, L.PART_MAX_BYTES), (1_000_000, 3_500_000, 40 * 1024 * 1024))
        self.assertLessEqual(L.RECOMMENDED_MAX_CELLS, L.PART_MAX_CELLS)
        self.assertEqual((L.LABEL_MAX, L.STEM_MAX), (signals.LABEL_MAX, signals.STEM_MAX))

    def test_rows_per_part_is_the_most_that_fits(self):
        chk_rows_per_part(L)
        self.assertEqual(L.rows_per_part(60), min(1_000_000, 3_500_000 // 60, 40 * 1024 * 1024 // (19 + 25 * 60 + 2)))
        self.assertEqual(L.rows_per_part(1, 40), 1_000_000)
        self.assertEqual(L.rows_per_part(60, 30), 58_333, "3,500,000 cells / 60")
        for bad in ((0,), (61,), (True,), (1.5,), (1, 0), (1, True), (1, 10 ** 12), (1, None, -1)):
            raises_live(L.rows_per_part, *bad, code="part_invalid")
        raises_live(L.rows_per_part, 1, 100, 0, max_bytes=99, code="part_invalid")
        raises_live(L.rows_per_part, 1, 100, 50, max_bytes=149, code="part_invalid")
        self.assertEqual(L.rows_per_part(1, 100, 50, max_bytes=150), 1)

    def parse_with_limits(self, n_channels, rows, rb, limits):
        """A file of `rows` rows of one fixed width, parsed by the REAL importer under the given (small) limits."""
        header = ["timestamp [ns]"] + [f"C{i} [u]" for i in range(n_channels)]
        lines = [",".join(header)] + [",".join([str(1_700_000_000_000_000_000 + k)] + ["0.5"] * n_channels) for k in range(rows)]
        text = "\r\n".join(lines) + "\r\n"
        hb = len((lines[0] + "\r\n").encode())
        with mock.patch.object(signals, "MAX_ROWS", limits[0]), mock.patch.object(signals, "MAX_CELLS", limits[1]), mock.patch.object(signals, "MAX_BYTES", limits[2]):
            return text, hb, signals.parse_signals(text.encode(), "UTC", name="simulated_x")

    def test_a_part_of_exactly_the_planned_size_parses_and_one_row_more_does_not(self):
        """Both sides of each of the three limits, against the real parse_signals with its limits set to the numbers given to rows_per_part."""
        cases = [(3, (50, 10 ** 9, 10 ** 9), "rows"), (4, (10 ** 9, 100, 10 ** 9), "cells"), (2, (10 ** 9, 10 ** 9, None), "bytes")]
        for n, limits, which in cases:
            with self.subTest(which):
                row_bytes = 19 + 1 + 4 * n + 2 - 1 + 0                              # 19 digits, then ',0.5' per channel (4 characters) and a CRLF: 19 + 4 n + 2
                row_bytes = 19 + 4 * n + 2
                header_bytes = len((",".join(["timestamp [ns]"] + [f"C{i} [u]" for i in range(n)]) + "\r\n").encode())
                limits = (limits[0], limits[1], limits[2] if limits[2] is not None else header_bytes + 37 * row_bytes)
                planned = L.rows_per_part(n, row_bytes, header_bytes, max_rows=limits[0], max_cells=limits[1], max_bytes=limits[2])
                self.assertEqual(planned, {"rows": 50, "cells": 25, "bytes": 37}[which])
                text, hb, parsed = self.parse_with_limits(n, planned, row_bytes, limits)
                self.assertEqual((parsed.rows, parsed.notes, hb), (planned, [], header_bytes))
                self.assertLessEqual(len(text.encode()), limits[2])
                with self.assertRaises(signals.SignalError, msg=which):
                    self.parse_with_limits(n, planned + 1, row_bytes, limits)

    def test_a_wide_session_and_a_long_one_split_into_parts_that_all_parse_without_a_note(self):
        """Exit criterion 4: cut a session by rows_per_part and read every part with the importer (limits scaled down so the test is fast)."""
        for n_channels, total_rows, limits in ((60, 700, (10 ** 9, 60 * 100, 10 ** 9)), (1, 340, (120, 10 ** 9, 10 ** 9)), (5, 330, (10 ** 9, 10 ** 9, 2500))):
            with self.subTest(channels=n_channels):
                header = ["timestamp [ns]"] + [f"C{i} [u]" for i in range(n_channels)]
                hb = len((",".join(header) + "\r\n").encode())
                rb = 19 + 4 * n_channels + 2
                per = L.rows_per_part(n_channels, rb, hb, max_rows=limits[0], max_cells=limits[1], max_bytes=limits[2])
                parts = [list(range(i, min(i + per, total_rows))) for i in range(0, total_rows, per)]
                self.assertGreater(len(parts), 1)
                self.assertEqual(sum(len(p) for p in parts), total_rows)
                with mock.patch.object(signals, "MAX_ROWS", limits[0]), mock.patch.object(signals, "MAX_CELLS", limits[1]), mock.patch.object(signals, "MAX_BYTES", limits[2]):
                    for part in parts:
                        text = O.csv_text(header, [(1_700_000_000_000_000_000 + k, (0.5,) * n_channels) for k in part])
                        parsed = signals.parse_signals(text.encode(), "UTC", name="simulated_x")
                        self.assertEqual((parsed.rows, parsed.notes, len(parsed)), (len(part), [], n_channels))

    def test_a_plan_that_cannot_work_with_the_real_limits_is_refused_not_cut_wrong(self):
        self.assertEqual(L.rows_per_part(60, max_bytes=60 * 25 + 21 + 100, header_bytes=100), 1)
        raises_live(L.rows_per_part, 60, max_bytes=60 * 25 + 20 + 100, header_bytes=100, code="part_invalid")

    def test_the_note_about_the_size_for_the_page(self):
        self.assertIsNone(L.browser_size_note(10_000, 60))
        self.assertIsNone(L.browser_size_note(L.RECOMMENDED_MAX_CELLS, 1))
        note = L.browser_size_note(L.RECOMMENDED_MAX_CELLS + 1, 1)
        self.assertIn("1,000,001 numbers", note)
        self.assertIn("may be slow", note)
        self.assertIn("1,200,000 numbers", L.browser_size_note(20_000, 60))
        for bad in ((-1, 1), (1.5, 1), (1, 0), (1, 61), (True, 1)):
            raises_live(L.browser_size_note, *bad, code="part_invalid")

    def test_gap_rows_of_gaps_csv_and_back(self):
        g = L.Gap("seq_gap", 1_700_000_000_000_000_000, 1_700_000_000_040_000_000, 1, L.GAP_TEXT["seq_gap"])
        cells = L.gap_row("belt", g)
        self.assertEqual(cells, ["belt", "seq_gap", "1700000000000000000", "1700000000040000000", "1", L.GAP_TEXT["seq_gap"]])
        self.assertEqual(L.gap_from_row(cells[1:]), g)
        self.assertEqual(L.gap_from_row(L.gap_row("b", L.Gap("stall", 5, 9, None, L.GAP_TEXT["stall"]))[1:]), L.Gap("stall", 5, 9, None, L.GAP_TEXT["stall"]))
        for kind in L.GAP_KINDS:
            gap = L.Gap(kind, -5, 9, 0, L.GAP_TEXT[kind])
            self.assertEqual(L.gap_from_row(L.gap_row("b", gap)[1:]), gap)
        for torn in (cells[1:5], cells[1:5] + [L.GAP_TEXT["seq_gap"][:20]], ["x"] + cells[2:], [cells[1], "17x", cells[3], "1", cells[5]], [cells[1], cells[3], cells[2], "1", cells[5]],
                     [cells[1], cells[2], cells[3], "-1", cells[5]], [cells[1], cells[2], cells[2], "1", cells[5]], cells[1:] + ["more"], "a;b", None, [1, 2, 3, 4, 5], []):
            raises_live(L.gap_from_row, torn, code="gap_invalid")

    def test_what_the_page_can_load(self):
        self.assertEqual([L.recommended_max_rows(n) for n in (1, 2, 3, 60)], [1_000_000, 500_000, 333_333, 16_666])
        self.assertEqual(L.recommended_max_seconds(200, 1), 5000.0)
        self.assertAlmostEqual(L.recommended_max_seconds(200, 10), 500.0)
        self.assertAlmostEqual(L.recommended_max_seconds(0.5, 60), 33_332.0)
        for bad in ((0, 1), (-1, 1), (True, 1), (1001, 1), (10, 0), (10, 61), (math.nan, 1), ("10", 1)):
            raises_live(L.recommended_max_seconds, *bad, code="part_invalid")
        for bad in (0, 61, True, 1.5, None):
            raises_live(L.recommended_max_rows, bad, code="part_invalid")

    def test_low_disk_sentences(self):
        chk_disk(L)
        mb = 1024 * 1024
        self.assertIn("499 MB", L.disk_problem(499 * mb + 5))
        self.assertIn("at least 500 MB", L.disk_problem(10 * mb))
        self.assertIn("stopped", L.disk_problem(199 * mb, True))
        self.assertIsNone(L.disk_problem(10 ** 12))
        for bad in (-1, 1.5, None, True, "5"):
            raises_live(L.disk_problem, bad, code="value_invalid")

    def test_made_up_waves(self):
        for n in (0, 1, 7, 99, 100_000):
            self.assertAlmostEqual(L.simulated_value("sine", 0.5, 2.0, 10.0, n, 50.0), O.sine_at(n, 0.5, 50.0, 2.0, 10.0), places=9)
            self.assertAlmostEqual(L.simulated_value("ramp", 0.5, 2.0, 10.0, n, 50.0), O.ramp_at(n, 0.5, 50.0, 2.0, 10.0), places=9)
            self.assertEqual(L.simulated_value("square", 0.5, 2.0, 10.0, n, 50.0), O.square_at(n, 0.5, 50.0, 2.0, 10.0))
            self.assertEqual(L.simulated_value("constant", 0.5, 2.0, 10.0, n, 50.0), 12.0)
        self.assertEqual([L.simulated_value("square", 1.0, 1.0, 0.0, n, 4.0) for n in range(8)], [1, 1, -1, -1, 1, 1, -1, -1])
        self.assertEqual(L.simulated_value("sine", 1.0, 1.0, 0.0, 0, 4.0), 0.0)
        self.assertAlmostEqual(L.simulated_value("sine", 1.0, 1.0, 0.0, 1, 4.0), 1.0, places=12)
        self.assertEqual([L.simulated_value("ramp", 1.0, 1.0, 0.0, n, 4.0) for n in range(5)], [-1.0, -0.5, 0.0, 0.5, -1.0])
        for bad in (("saw", 1, 1, 0, 0, 1), ("sine", math.nan, 1, 0, 0, 1), ("sine", 1, 1, 0, -1, 1), ("sine", 1, 1, 0, 0, 0), ("sine", 1, "1", 0, 0, 1), ("sine", 1, 1, math.inf, 0, 1)):
            raises_live(L.simulated_value, *bad, code="value_invalid")


class SessionRoundTrip(unittest.TestCase):
    """Exit criterion 5 (the part that this module decides): a made-up sine wave goes through the stream and the export rules, is written as a signals file, and is opened
    with the real Session next to a made-up Neon export. The count of samples, the times, the group text, the shift and the gap row are judged by what the Session says."""

    @classmethod
    def setUpClass(cls):
        import synthetic
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.zip = cls.dir / "recording.zip"
        cls.info = synthetic.build_export_zip(cls.zip, seconds=30, start_ns=synthetic.START_NS)
        cls.start = cls.info["start_ns"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def make_file(self, kind, sid, skip=()):
        """1,000 samples of a 0.5 Hz sine at 50 Hz, the first one 10 s after the start of the recording; the readings in `skip` never arrive. Returns (path, the stream's gaps)."""
        s = L.Stream(1, rate_hz=50, stall_s=2.0)
        out = []
        for n in range(1000):
            if n not in skip:
                out += s.feed([L.Reading((L.simulated_value("sine", 0.5, 1.0, 0.0, n, 50.0),), n)], self.start + 10 * NS + n * 20_000_000)
        gaps = s.take_gaps()
        path = self.dir / (L.stem_for(kind, sid) + ".csv")
        path.write_text(O.csv_text(L.signals_header([L.Channel("c1", "Sine", "a.u.")]), list(L.export_rows(out, gaps))), encoding="utf-8")
        return path, gaps

    def open_session(self, path):
        from gazewake.session import Session
        return Session.open(self.zip, signals=[path], tz="Europe/Vienna")

    def test_no_gap_1000_rows_at_their_times_in_a_group_that_says_simulated(self):
        path, gaps = self.make_file("simulated", "sine")
        self.assertEqual(gaps, [])
        sess = self.open_session(path)
        (track,) = [t for t in sess.tracks if t.source.startswith("imported")]
        self.assertEqual((track.id, track.group, track.source, track.label, track.unit, track.kind), ("sig_simulated_sine_sine", "Imported: simulated_sine", "imported: simulated_sine", "Sine", "a.u.", "line"))
        self.assertEqual(len(track.t_ms), 1000)
        self.assertTrue(all(abs(t - (10_000 + 20 * i)) < 1e-6 for i, t in enumerate(track.t_ms)))
        self.assertTrue(all(abs(v - O.sine_at(i, 0.5, 50.0)) < 1e-9 for i, v in enumerate(track.v)), "the values are the oracle's sine")
        self.assertTrue(all(v == L.simulated_value("sine", 0.5, 1.0, 0.0, i, 50.0) for i, v in enumerate(track.v)), "and exactly what was written: the number text reads back as the same double")
        self.assertIn('Signals imported from the file "simulated_sine": 1 signal, 1000 rows. Their times are used as given; use the Alignment tab to shift them.', sess._notes)
        self.assertEqual([n for n in sess._notes if "simulated_sine" in n and "could not" in n], [])
        self.assertIn("simulated", track.group)

    def test_the_shift_applies_exactly_and_up_to_an_hour(self):
        path, _ = self.make_file("simulated", "sine")
        sess = self.open_session(path)
        source = "imported: simulated_sine"
        self.assertIn(source, {a["source"] for a in sess.alignment_sources()})
        for shift in (2.5, -7.25, 3600.0, -3600.0):
            sess.set_offsets({source: shift})
            (track,) = [t for t in sess.effective_tracks() if t.source == source]
            self.assertTrue(all(abs(t - (10_000 + 20 * i + shift * 1000)) < 1e-6 for i, t in enumerate(track.t_ms)), shift)
            sent = sess.tracks_json()[track.id]
            self.assertEqual(len(sent["t_ms"]), 1000)
            self.assertAlmostEqual(sent["t_ms"][3], 10_060 + shift * 1000, places=6)
        for too_far in (3600.001, -3601, math.nan):
            with self.assertRaises(ValueError):
                sess.set_offsets({source: too_far})

    def test_one_missing_value_gives_the_gap_row_as_a_missing_value_at_the_right_place(self):
        path, gaps = self.make_file("simulated", "sine", skip={500})
        self.assertEqual([(g.kind, g.missing) for g in gaps], [("seq_gap", 1)])
        sess = self.open_session(path)
        (track,) = [t for t in sess.tracks if t.source.startswith("imported")]
        self.assertEqual(len(track.t_ms), 1000, "999 values and the gap row")
        self.assertTrue(math.isnan(track.v[500]) and not any(math.isnan(x) for i, x in enumerate(track.v) if i != 500))
        self.assertAlmostEqual(track.t_ms[500], 10_000 + 20 * 499 + 1e-6, places=6)
        self.assertAlmostEqual(track.t_ms[501], 10_000 + 20 * 501, places=6)
        sent = sess.tracks_json()[track.id]
        self.assertIsNone(sent["v"][500], "the page gets a missing value there")
        self.assertEqual([n for n in sess._notes if "simulated_sine" in n and "same time" in n], [])

    def test_a_file_of_an_untested_kind_says_so_in_its_group(self):
        path, _ = self.make_file("serial", "belt")
        sess = self.open_session(path)
        (track,) = [t for t in sess.tracks if t.source.startswith("imported")]
        self.assertEqual((track.group, track.source), ("Imported: untested_serial_belt", "imported: untested_serial_belt"))
        self.assertEqual(track.id, "sig_untested_serial_belt_sine")


# ---------------------------------------------------------------------------------------------------------------------------------
# the ring
# ---------------------------------------------------------------------------------------------------------------------------------
class RingBuffer(unittest.TestCase):
    def test_dropped_before_is_exact(self):
        chk_ring_dropped(L)

    def test_every_reader_sees_what_the_oracle_says(self):
        rng = random.Random(11)
        for cap, total in [(1, 0), (1, 1), (1, 2), (5, 4), (5, 5), (5, 6), (5, 11), (1000, 1000), (1000, 1001), (1000, 5000), (7, 3), (3, 0)] + [(rng.randint(1, 30), rng.randint(0, 100)) for _ in range(60)]:
            r = L.Ring(cap)
            self.assertEqual(r.extend(range(total)), 0)
            self.assertEqual((r.next_seq, r.oldest_seq, len(r)), (total, max(0, total - cap), min(total, cap)))
            cursors = {0, 1, total, total + 1, max(0, total - cap), max(0, total - cap - 1), total // 2, rng.randint(0, total + 3)}
            for cursor in cursors:
                for max_items in (None, 1, 2, cap, cap + 5):
                    seq0, items, nxt, dropped, reset = O.ring_expected(total, cap, cursor, max_items)
                    got = r.read(cursor, max_items)
                    self.assertEqual((got.seq0, got.items, got.next, got.dropped_before, got.reset), (seq0, items, nxt, dropped, reset), (cap, total, cursor, max_items))

    def test_one_by_one_and_all_at_once_make_the_same_ring(self):
        a, b = L.Ring(10), L.Ring(10)
        for i in range(37):
            self.assertEqual(a.append(i), i)
        self.assertEqual(b.extend(range(37)), 0)
        self.assertEqual(a.read(0), b.read(0))
        self.assertEqual(b.extend([]), 37)
        self.assertEqual(b.extend(iter([100, 101])), 37)
        self.assertEqual(b.read(37).items, [100, 101])
        self.assertEqual((L.Ring(3).extend([1, 2, 3, 4, 5]), L.Ring(3).read(0).items), (0, []))
        r = L.Ring(3)
        r.extend([1, 2, 3, 4, 5])
        self.assertEqual((r.read(0).items, r.read(0).dropped_before, r.read(0).seq0), ([3, 4, 5], 2, 2))

    def test_exactly_the_capacity_and_one_more(self):
        r = L.Ring(4)
        for i in range(4):
            r.append(i)
        self.assertEqual((r.read(0).dropped_before, r.read(0).items), (0, [0, 1, 2, 3]))
        r.append(4)
        self.assertEqual((r.read(0).dropped_before, r.read(0).items, r.read(0).seq0), (1, [1, 2, 3, 4], 1))

    def test_bad_arguments_are_the_modules_own_error(self):
        for cap in (0, -1, True, 1.5, "10", None, 10 ** 9, [3]):
            raises_live(L.Ring, cap, code="capacity_invalid")
        r = L.Ring(3)
        for cursor in (-1, 1.5, "1", True, None, 1 << 63, [0]):
            raises_live(r.read, cursor, code="cursor_invalid")
        for mx in (0, -3, 1.5, True, "2"):
            raises_live(r.read, 0, mx, code="cursor_invalid")
        for bad in (5, None, 1.5):
            raises_live(r.extend, bad, code="items_invalid")
        self.assertEqual(L.Ring(L.MAX_RING_CAPACITY).capacity, L.MAX_RING_CAPACITY)
        self.assertEqual([L.ring_capacity(x) for x in (None, 0, 200, 1000, 0.5, True, math.nan)], [2000, 2000, 24000, 120000, 2000, 2000, 2000])
        self.assertEqual(L.ring_capacity(200, 10), 2000)
        self.assertEqual(L.ring_capacity(1000, 3600), 1_000_000, "an hour at 1000 Hz would be 3,600,000: the ring is capped")
        self.assertEqual(L.ring_capacity(1000, 1000), 1_000_000)
        self.assertEqual(L.ring_capacity(1000, 999), 999_000)

    def test_four_writer_threads_lose_nothing_and_keep_the_order_of_each(self):
        writers, each = 4, 4000
        for batches in (False, True):
            ring = L.Ring(writers * each + 10)
            gate = threading.Barrier(writers)

            def work(w):
                gate.wait(30)
                if batches:
                    for i in range(0, each, 10):
                        ring.extend([(w, i + j) for j in range(10)])
                else:
                    for i in range(each):
                        ring.append((w, i))

            threads = [threading.Thread(target=work, args=(w,), daemon=True) for w in range(writers)]       # daemon: a failed test cannot keep the process alive
            old = sys.getswitchinterval()
            sys.setswitchinterval(1e-6)
            try:
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(60)
            finally:
                sys.setswitchinterval(old)
            self.assertFalse([t for t in threads if t.is_alive()], "a writer did not finish")
            got = ring.read(0)
            self.assertEqual((got.seq0, len(got.items), got.dropped_before, got.next), (0, writers * each, 0, writers * each))
            self.assertEqual(sorted(got.items), [(w, i) for w in range(writers) for i in range(each)], "every item exactly once")
            for w in range(writers):
                mine = [i for (x, i) in got.items if x == w]
                self.assertEqual(mine, list(range(each)), "the items of one writer are in the order that it wrote them")
            if batches:
                for k in range(0, writers * each, 10):
                    chunk = got.items[k:k + 10]
                    self.assertEqual({x for x, _ in chunk}, {chunk[0][0]})
                    self.assertEqual([i for _, i in chunk], list(range(chunk[0][1], chunk[0][1] + 10)), "a batch is never split by another writer")

    def test_a_reader_while_writers_write_gets_every_item_or_is_told_how_many_it_missed(self):
        ring = L.Ring(50)
        done = threading.Event()
        total = 3000

        def write():
            try:
                for i in range(total):
                    ring.append(i)
            finally:
                done.set()                                                            # also when the writer dies: the reader below must not wait for ever

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        cursor, seen, missed, last = 0, 0, 0, -1
        for _ in range(10_000_000):                                                   # a bound, not a clock: no timing assumption
            finished = done.is_set()
            r = ring.read(cursor, 20)
            self.assertFalse(r.reset)
            self.assertEqual(r.seq0, cursor + r.dropped_before)
            self.assertEqual(r.items, list(range(r.seq0, r.seq0 + len(r.items))))
            if r.items:
                self.assertGreater(r.items[0], last)
                last = r.items[-1]
            seen += len(r.items)
            missed += r.dropped_before
            cursor = r.next
            if finished and not r.items:
                break
        else:
            self.fail("the reader never caught up")
        writer.join(30)
        self.assertFalse(writer.is_alive())
        self.assertEqual(seen + missed, total, "every item was either read or counted as missed")


# ---------------------------------------------------------------------------------------------------------------------------------
# live.json
# ---------------------------------------------------------------------------------------------------------------------------------
def base_source(**kw):
    src = {"id": "belt", "kind": "serial", "label": "Chest belt", "port_name": "COM3", "rate_hz": 20, "channels": [{"label": "Heart rate", "unit": "bpm"}]}
    src.update(kw)
    return src


def cfg_of(*sources, **top):
    return json.dumps({"version": 1, "sources": list(sources), **top}, ensure_ascii=False)


class Config(unittest.TestCase):
    def test_the_example_is_valid_and_complete(self):
        r = L.parse_config(json.dumps(L.EXAMPLE_CONFIG))
        self.assertEqual((r.state, r.problems), ("ok", ()))
        self.assertEqual(r.text, "Live input lists 2 sources.")
        a, b = r.sources
        self.assertEqual((a.id, a.kind, a.label, a.rate_hz, a.stall_s, a.max_gap_s, a.stem, a.simulated, a.verified),
                         ("demo_wave", "simulated", "Made-up test wave", 50.0, 2.0, None, "simulated_demo_wave", True, True))
        self.assertEqual(a.channels, (L.Channel("c1", "Sine", "a.u."),))
        self.assertEqual(a.settings["waves"], ({"wave": "sine", "frequency_hz": 0.5, "amplitude": 1.0, "offset": 0.0},))
        self.assertEqual((b.id, b.kind, b.stem, b.simulated, b.verified, b.rate_hz), ("lab_lines", "tcp_lines", "untested_tcp_lines_lab_lines", False, False, 10.0))
        self.assertEqual(dict(b.settings), {"host": "192.168.1.50", "port": 9000, "separator": ","})
        self.assertEqual([c.id for c in b.channels], ["c1", "c2"])
        text = json.dumps(L.EXAMPLE_CONFIG)
        self.assertNotRegex(text, r"[A-Za-z]:\\\\|[0-9a-f]{8}-[0-9a-f]{4}")
        with self.assertRaises(TypeError):
            a.settings["x"] = 1
        with self.assertRaises(TypeError):
            a.settings["waves"][0]["wave"] = "square"

    def test_every_kind_with_its_settings(self):
        full = {
            "simulated": {"id": "s", "kind": "simulated", "rate_hz": 100, "channels": [{"label": "A", "wave": "square", "frequency_hz": 50, "amplitude": 2, "offset": -1}, "B"]},
            "tcp_lines": {"id": "t", "kind": "tcp_lines", "host": "Lab-Box.local", "port": 65535, "separator": "tab", "rate_hz": 10, "channels": ["A"]},
            "lsl": {"id": "l", "kind": "lsl", "stream_type": "Gaze", "channels": ["A"]},
            "pupil_realtime": {"id": "p", "kind": "pupil_realtime", "channels": ["A"]},
            "serial": {"id": "r", "kind": "serial", "port_name": "/dev/ttyUSB0", "baud": 9600, "separator": "semicolon", "rate_hz": 10, "channels": ["A"]},
            "ble": {"id": "b", "kind": "ble", "address": "AA:BB:CC:DD:EE:FF", "rate_hz": 1, "channels": ["A"]},
        }
        r = L.parse_config(cfg_of(*full.values()))
        self.assertEqual((r.state, r.problems), ("ok", ()), r.problems)
        by = {s.kind: s for s in r.sources}
        self.assertEqual(dict(by["simulated"].settings), {"waves": ({"wave": "square", "frequency_hz": 50.0, "amplitude": 2.0, "offset": -1.0},
                                                                  {"wave": "sine", "frequency_hz": 1.0, "amplitude": 1.0, "offset": 0.0})})
        self.assertEqual(dict(by["tcp_lines"].settings), {"host": "lab-box.local", "port": 65535, "separator": "\t"})
        self.assertEqual(dict(by["lsl"].settings), {"stream_name": None, "stream_type": "Gaze"})
        self.assertEqual(dict(by["pupil_realtime"].settings), {"host": None, "port": None})
        self.assertEqual(dict(by["serial"].settings), {"port_name": "/dev/ttyUSB0", "baud": 9600, "separator": ";"})
        self.assertEqual(dict(by["ble"].settings), {"profile": "heart_rate", "address": "AA:BB:CC:DD:EE:FF"})
        for kind, src in by.items():
            self.assertEqual((src.verified, src.simulated, src.label), (kind == "simulated", kind == "simulated", src.id), kind)
            self.assertEqual(src.stem, L.stem_for(kind, src.id))
        self.assertEqual(L.parse_config(cfg_of({"id": "p", "kind": "pupil_realtime", "host": "10.1.1.1", "port": 1, "channels": ["A"]})).sources[0].settings["host"], "10.1.1.1")
        self.assertEqual(L.KIND_SETTINGS["tcp_lines"], (("host", "port"), ("separator",)))

    def test_what_makes_a_config_missing_empty_or_invalid(self):
        for data, state in ((b"", "empty"), (b"  \r\n\t ", "empty"), (b"\xef\xbb\xbf", "empty"), ('{"sources": []}', "empty"), ("{}", "invalid"), ("[]", "invalid"), ("5", "invalid"),
                            ("null", "invalid"), ('"x"', "invalid"), ("{", "invalid"), ('{"sources": 5}', "invalid"), ('{"sources": {}}', "invalid"), ('{"sources": [5]}', "invalid"),
                            ('{"version": 2, "sources": []}', "invalid"), ('{"version": true, "sources": []}', "invalid"), ('{"version": "1", "sources": []}', "invalid"),
                            ('{"sources": [], "sources": []}', "invalid"), ('{"sources": [NaN]}', "invalid"), ('{"x": Infinity}', "invalid"), ('{"sources": [-Infinity]}', "invalid"),
                            ("[" * 100_000, "invalid"), ('{"a":' * 100_000, "invalid"), (b"\x80\x81", "invalid"), (b"{\x00}", "invalid"), (bytes(range(256)), "invalid"),
                            ("\ufeff{\"sources\": []}", "empty"), (None, "invalid"), (5, "invalid"), (["x"], "invalid")):
            r = L.parse_config(data)
            self.assertEqual(r.state, state, (str(data)[:30], r))
            self.assertEqual(r.sources, ())
            self.assertTrue(r.text.endswith("."))
        self.assertTrue(L.parse_config(b"").text.startswith("Live input is switched on, but live.json lists no sources"))
        utf16 = json.dumps({"sources": [base_source()]}).encode("utf-16")
        self.assertEqual(L.parse_config(utf16).state, "ok", "Notepad's 'Unicode'")
        self.assertEqual(L.parse_config(b"\xef\xbb\xbf" + json.dumps({"sources": [base_source()]}).encode("utf-8")).state, "ok")
        self.assertEqual(L.parse_config(bytearray(json.dumps({"sources": [base_source()]}).encode())).state, "ok")

    def test_the_size_limit_is_exact(self):
        body = cfg_of(base_source())
        for extra, state in ((L.MAX_CONFIG_BYTES - len(body), "ok"), (L.MAX_CONFIG_BYTES - len(body) + 1, "invalid")):
            data = (body + " " * extra).encode()
            self.assertEqual(len(data), L.MAX_CONFIG_BYTES + (0 if state == "ok" else 1))
            self.assertEqual(L.parse_config(data).state, state)
            self.assertEqual(L.parse_config(data.decode()).state, state)

    def test_problems_are_plain_sentences_that_repeat_nothing_from_the_file(self):
        marker = "ZQXJ"                                                                 # a made-up word that must never come back in a sentence
        bad = {
            "kind unknown": base_source(kind=marker + "kind"), "kind missing": {k: v for k, v in base_source().items() if k != "kind"}, "kind number": base_source(kind=5),
            "id upper": base_source(id="Belt" + marker), "id digit": base_source(id="1" + marker), "id long": base_source(id="a" + "b" * 24), "id empty": base_source(id=""),
            "id number": base_source(id=5), "id path": base_source(id="a/" + marker), "id hex": base_source(id="deadbeef"), "id hex2": base_source(id="x" + "a1b2c3d4e5f6"),
            "id long for kind": {"id": "z" * 12, "kind": "pupil_realtime", "channels": ["A"]}, "label control": base_source(label="a\nb" + marker), "label long": base_source(label=marker * 20),
            "label number": base_source(label=7), "label lone surrogate": base_source(label="a\ud800" + marker),
            "rate zero": base_source(rate_hz=0), "rate bool": base_source(rate_hz=True), "rate text": base_source(rate_hz="20" + marker), "rate huge": base_source(rate_hz=1001),
            "rate 1e400": '{"sources": [{"id": "r", "kind": "serial", "port_name": "COM3", "rate_hz": 1e400, "channels": ["A"]}]}', "gap bad": base_source(max_gap_s=-1), "stall bad": base_source(stall_s="x" + marker),
            "unknown key": base_source(**{marker.lower(): 1}), "channels missing": {k: v for k, v in base_source().items() if k != "channels"}, "channels empty": base_source(channels=[]),
            "channels text": base_source(channels="A" + marker), "channels 61": base_source(rate_hz=1, channels=[f"L{i}" for i in range(61)]), "channel number": base_source(channels=[5]),
            "channel no label": base_source(channels=[{"unit": "x"}]), "channel unknown key": base_source(channels=[{"label": "A", marker.lower(): 1}]),
            "channel bracket": base_source(channels=["A[" + marker + "]"]), "channel formula": base_source(channels=["=" + marker]), "channel plus": base_source(channels=["+x"]),
            "channel comma": base_source(channels=["A," + marker]), "channel quote": base_source(channels=['A"' + marker]), "channel semicolon": base_source(channels=["A;" + marker]),
            "unit long": base_source(channels=[{"label": "A", "unit": "u" * 21}]), "unit bracket": base_source(channels=[{"label": "A", "unit": "[" + marker + "]"}]),
            "channel same": base_source(channels=["A", "a"]), "channel paren": base_source(channels=["A (" + marker + ")"]), "channel time": base_source(channels=["Time"]),
            "channel timestamp ns": base_source(channels=[{"label": "timestamp", "unit": "ns"}]), "channel long": base_source(channels=["x" * 61]),
            "rate x channels": base_source(rate_hz=251, channels=[f"L{i}" for i in range(40)]), "serial port": base_source(port_name="LPT1" + marker), "serial baud": base_source(baud=299),
            "serial baud 2": base_source(baud=4_000_001), "serial baud float": base_source(baud=9600.5), "separator": base_source(separator=marker),
            "tcp public": {"id": "t", "kind": "tcp_lines", "host": "8.8.8.8", "port": 80, "channels": ["A"]}, "tcp odd": {"id": "t", "kind": "tcp_lines", "host": "2130706433", "port": 80, "channels": ["A"]},
            "tcp userinfo": {"id": "t", "kind": "tcp_lines", "host": "x@10.0.0.1", "port": 80, "channels": ["A"]}, "tcp no port": {"id": "t", "kind": "tcp_lines", "host": "10.0.0.1", "channels": ["A"]},
            "tcp no host": {"id": "t", "kind": "tcp_lines", "port": 80, "channels": ["A"]}, "tcp port 0": {"id": "t", "kind": "tcp_lines", "host": "10.0.0.1", "port": 0, "channels": ["A"]},
            "tcp port text": {"id": "t", "kind": "tcp_lines", "host": "10.0.0.1", "port": "80", "channels": ["A"]}, "tcp port float": {"id": "t", "kind": "tcp_lines", "host": "10.0.0.1", "port": 80.0, "channels": ["A"]},
            "lsl nothing": {"id": "l", "kind": "lsl", "channels": ["A"]}, "lsl long": {"id": "l", "kind": "lsl", "stream_name": "n" * 81, "channels": ["A"]},
            "ble address": {"id": "b", "kind": "ble", "address": "AA:BB" + marker, "channels": ["A"]}, "ble profile": {"id": "b", "kind": "ble", "address": "AA:BB:CC:DD:EE:FF", "profile": "x" + marker, "channels": ["A"]},
            "ble missing": {"id": "b", "kind": "ble", "channels": ["A"]}, "sim rate missing": {"id": "s", "kind": "simulated", "channels": ["A"]},
            "sim wave": {"id": "s", "kind": "simulated", "rate_hz": 10, "channels": [{"label": "A", "wave": marker}]}, "sim freq": {"id": "s", "kind": "simulated", "rate_hz": 10, "channels": [{"label": "A", "frequency_hz": 5.01}]},
            "sim freq zero": {"id": "s", "kind": "simulated", "rate_hz": 10, "channels": [{"label": "A", "frequency_hz": 0}]}, "sim amplitude": {"id": "s", "kind": "simulated", "rate_hz": 10, "channels": [{"label": "A", "amplitude": True}]},
            "sim key on serial": base_source(channels=[{"label": "A", "wave": "sine"}]), "host on serial": base_source(host="10.0.0.1"),
        }
        sentences = []
        for name, src in bad.items():
            text = src if isinstance(src, str) else json.dumps({"sources": [src]}, ensure_ascii=True)
            r = L.parse_config(text)
            with self.subTest(name):
                self.assertEqual((r.state, r.sources), ("invalid", ()), r)
                self.assertTrue(r.problems, name)
                for p in r.problems:
                    self.assertTrue(p.startswith("Source 1: ") and p.endswith("."), p)
                    self.assertNotIn(marker, p)
                    self.assertNotIn(marker.lower(), p)
                sentences += list(r.problems)
        self.assertGreater(len(set(sentences)), 30)
        self.assertEqual([L.parse_config(json.dumps({"sources": [base_source(id="z" * n)]})).state for n in (19, 20)], ["ok", "invalid"], "19 is the longest id for a serial source")

    def test_particular_sentences_say_what_to_do(self):
        def problems(src):
            return L.parse_config(json.dumps({"sources": [src]})).problems

        self.assertIn("Source 1: 'rate_hz' must be a number above 0 and at most 1000 (samples per second).", problems(base_source(rate_hz=0)))
        self.assertTrue(any("looks like an identifier of a person or a recording" in p for p in problems(base_source(id="deadbeef"))))
        self.assertTrue(any("would be taken for the time column" in p for p in problems(base_source(channels=["time"]))))
        self.assertTrue(any("would be taken for the time column" in p for p in problems(base_source(channels=[{"label": "timestamp", "unit": "ns"}]))))
        self.assertTrue(any("ends with a bracket or a parenthesis" in p for p in problems(base_source(channels=["Heart rate (bpm)"]))))
        self.assertTrue(any("spreadsheet would read it as a formula" in p for p in problems(base_source(channels=["=A1"]))))
        self.assertTrue(any("not on this PC or its local network" in p for p in problems({"id": "t", "kind": "tcp_lines", "host": "1.1.1.1", "port": 5, "channels": ["A"]})))
        self.assertTrue(any("at most 11 characters" in p for p in problems({"id": "z" * 12, "kind": "pupil_realtime", "channels": ["A"]})))
        self.assertTrue(any("at most 16 characters" in p for p in problems({"id": "z" * 17, "kind": "tcp_lines", "host": "10.0.0.1", "port": 5, "channels": ["A"]})))
        self.assertEqual(L.parse_config(json.dumps({"sources": [{"id": "z" * 11, "kind": "pupil_realtime", "channels": ["A"]}, {"id": "z" * 16, "kind": "tcp_lines", "host": "10.0.0.1", "port": 5, "rate_hz": 5, "channels": ["A"]}]})).problems, ())
        self.assertTrue(any("these settings are missing: host, port" in p for p in problems({"id": "t", "kind": "tcp_lines", "channels": ["A"]})))
        self.assertTrue(any("needs 'stream_name' or 'stream_type'" in p for p in problems({"id": "l", "kind": "lsl", "channels": ["A"]})))
        self.assertIn("The file live.json writes the same setting twice in one block. Keep one of them.", L.parse_config('{"sources": [], "sources": []}').problems)
        self.assertEqual(L.parse_config('{"sources": [}').problems, ("The file live.json is not valid JSON (line 1, column 14). Look for a missing comma, quote or bracket.",))
        self.assertEqual(L.parse_config('{"enabled": true, "sources": []}').problems, ("The setting 'enabled' in live.json is not used. Live input is switched on in features.txt, not in live.json.",),
                         "the sentence must say that the setting is IGNORED, not that it is missing (it is there)")
        self.assertTrue(any("does not know" in p for p in L.parse_config('{"sources": [], "zz": 1}').problems))

    def test_channel_labels_the_importer_can_read_back(self):
        chk_config_labels(L)

    def test_a_label_that_starts_like_a_formula_is_refused_but_the_same_signs_inside_are_fine(self):
        for sign in "=+-@":
            r = L.parse_config(cfg_of(base_source(channels=[f"{sign}1"])))
            self.assertEqual((r.state, len(r.problems)), ("invalid", 1), sign)
            self.assertIn("a label cannot start with = + - or @ (a spreadsheet would read it as a formula).", r.problems[0], sign)
            self.assertEqual(L.parse_config(cfg_of(base_source(channels=[f"A{sign}1"]))).state, "ok", f"the sign inside the label ({sign})")
            r = L.parse_config(cfg_of(base_source(channels=[{"label": "Heart rate", "unit": f"{sign}x"}])))
            self.assertEqual(r.state, "ok", "the unit goes into brackets in the header: it cannot start a cell")

    def test_the_limits_that_the_adapters_apply_are_checked_in_live_json(self):
        """A source that an adapter would refuse after Start is refused here, with a plain sentence (hand-written: the fixed value lists are 5 for the eye tracker and 4 for the
        heart-rate profile)."""
        def result(src):
            r = L.parse_config(json.dumps({"sources": [src]}))
            return r.state, r.problems

        labels = lambda n: [f"V{i}" for i in range(n)]                                # noqa: E731
        eye = {"id": "e", "kind": "pupil_realtime", "rate_hz": 30}
        self.assertEqual(result({**eye, "channels": labels(5)}), ("ok", ()), "five is the most the eye-tracker list has")
        state, problems = result({**eye, "channels": labels(6)})
        self.assertEqual((state, problems), ("invalid", ("Source 1: this kind of source fills its channels from the fixed list of values that the device gives, which has 5 entries. List at most 5 channels.",)))
        belt = {"id": "b", "kind": "ble", "address": "AA:BB:CC:DD:EE:FF", "rate_hz": 1}
        self.assertEqual(result({**belt, "channels": labels(4)}), ("ok", ()))
        self.assertEqual(result({**belt, "channels": labels(5)}), ("invalid", ("Source 1: this kind of source fills its channels from the fixed list of values that the device gives, which has 4 entries. List at most 4 channels.",)))
        other = {"id": "t", "kind": "tcp_lines", "host": "10.0.0.1", "port": 5, "rate_hz": 5}
        self.assertEqual(result({**other, "channels": labels(6)}), ("ok", ()), "a kind without a list takes any number of channels up to the importer's limit")
        # a host without a port: the library asks for one and GazeWake guesses none
        sentence = "Source 1: a 'host' needs a 'port' as well (GazeWake does not guess one). Write both, or leave both out to let the device library search for the device."
        self.assertEqual(result({**eye, "host": "192.168.1.9", "channels": labels(1)}), ("invalid", (sentence,)))
        self.assertEqual(result({**eye, "host": "192.168.1.9", "port": 8080, "channels": labels(1)}), ("ok", ()))
        self.assertEqual(result({**eye, "channels": labels(1)}), ("ok", ()), "neither host nor port: the library searches")
        self.assertEqual(result({**eye, "port": 8080, "channels": labels(1)}), ("ok", ()), "a port alone changes nothing (no host to use it with)")

    def test_a_source_that_is_stamped_on_arrival_without_a_rate_gets_a_calm_note(self):
        """Without rate_hz the values of one batch cannot be spread, so they sit 1 ns apart (the viewer draws steps): the source stays, and the tab's notes box says what to write."""
        note = ("Source {n}: no 'rate_hz' is given. Values that arrive together then get times only a billionth of a second apart, which the viewer draws as steps. "
                "Write 'rate_hz' as the number of values per second that the device sends.")
        for n, src in ((1, {"id": "t", "kind": "tcp_lines", "host": "10.0.0.1", "port": 5}), (1, {"id": "r", "kind": "serial", "port_name": "COM3"}),
                       (1, {"id": "b", "kind": "ble", "address": "AA:BB:CC:DD:EE:FF"})):
            r = L.parse_config(json.dumps({"sources": [{**src, "channels": ["A"]}]}))
            self.assertEqual((r.state, len(r.sources), r.problems), ("ok", 1, (note.format(n=n),)), src["kind"])
            r = L.parse_config(json.dumps({"sources": [{**src, "rate_hz": 10, "channels": ["A"]}]}))
            self.assertEqual((r.state, r.problems), ("ok", ()), "with a rate there is nothing to say")
        for src in ({"id": "l", "kind": "lsl", "stream_name": "x"}, {"id": "p", "kind": "pupil_realtime"}, {"id": "s", "kind": "simulated", "rate_hz": 5}):
            self.assertEqual(L.parse_config(json.dumps({"sources": [{**src, "channels": ["A"]}]})).problems, (), f"{src['kind']} has its own clock or its own rate")
        r = L.parse_config(json.dumps({"sources": [{"id": "a", "kind": "serial", "port_name": "COM3", "channels": ["A"]}, {"id": "b", "kind": "serial", "port_name": "COM4", "channels": ["A"], "rate_hz": 5},
                                                   {"id": "c", "kind": "serial", "port_name": "COM5", "channels": ["A"]}]}))
        self.assertEqual(r.problems, (note.format(n=1), note.format(n=3)), "the note names the source by its place in the file")

    def test_time_basis_and_channel_limit_tables_agree_with_the_kinds(self):
        self.assertEqual(set(L.KIND_TIME_BASIS), set(L.KINDS))
        self.assertTrue(set(L.KIND_TIME_BASIS.values()) <= set(L.TIME_BASES))
        self.assertEqual({k: v for k, v in L.KIND_TIME_BASIS.items() if v != "arrival"}, {"lsl": "device_mapped", "pupil_realtime": "device_mapped"})
        self.assertTrue(set(L.KIND_MAX_CHANNELS) <= set(L.KINDS) and all(1 <= v <= L.MAX_CHANNELS for v in L.KIND_MAX_CHANNELS.values()))
        for label, unit in (("Heart rate", "bpm"), ("Heart  rate", " bpm "), ("x" * 60, "u" * 20), ("A (b)", "c"), ("Time", "s"), ("a", ""), ("\u00e9 \u00fc", "\u00b0C"), ("Level 2", "%")):
            r = L.parse_config(json.dumps({"sources": [base_source(channels=[{"label": label, "unit": unit}])]}))
            if label == "Time":
                self.assertEqual(r.state, "invalid")
                continue
            self.assertEqual(r.state, "ok", (label, unit, r.problems))
            ch = r.sources[0].channels[0]
            header = L.header_cell(ch.label, ch.unit)
            parsed = parse_text(O.csv_text(["timestamp [ns]", header], [(START + k, (1.0,)) for k in range(1, 4)]))
            self.assertEqual((parsed[0].label, parsed[0].unit), (ch.label, ch.unit), f"the importer reads back exactly what was written: {label!r} {unit!r}")
        r = L.parse_config(json.dumps({"sources": [base_source(channels=[{"label": " Heart   rate ", "unit": "  bpm"}])]}))
        self.assertEqual((r.sources[0].channels[0].label, r.sources[0].channels[0].unit), ("Heart rate", "bpm"))

    def test_every_header_that_the_importer_would_take_for_time_is_refused(self):
        """Every time name of the importer, bare, with a unit, in other letters and with extra spaces."""
        for name in signals.TIME_NAMES:
            label = name.split(" [")[0]
            for unit in ("", "ns", "s", "ms"):
                for shown in (label, label.upper(), label.title()):
                    src = base_source(channels=[{"label": shown, "unit": unit}])
                    r = L.parse_config(json.dumps({"sources": [src]}))
                    cell = signals_fold(L.header_cell(" ".join(shown.split()), unit))
                    if cell in signals.TIME_NAMES or " ".join(shown.lower().split()) in signals.TIME_NAMES:
                        self.assertEqual(r.state, "invalid", (shown, unit))
                    else:
                        self.assertEqual(r.state, "ok", (shown, unit, r.problems))
                    if r.state == "ok":                                                    # whatever is allowed must not vanish as a time column in the importer
                        parsed = parse_text(O.csv_text(["timestamp [ns]", L.header_cell(shown, unit)], [(START + k, (1.0,)) for k in range(1, 4)]))
                        self.assertEqual(len(parsed), 1, (shown, unit))

    def test_the_limits_on_both_sides(self):
        ok = lambda n: L.parse_config(json.dumps({"sources": [base_source(rate_hz=1, channels=[f"L{i}" for i in range(n)])]}))      # noqa: E731
        self.assertEqual((ok(60).state, ok(61).state, ok(1).state), ("ok", "invalid", "ok"))
        def rate(hz, n):
            return L.parse_config(json.dumps({"sources": [base_source(rate_hz=hz, channels=[f"L{i}" for i in range(n)])]})).state
        self.assertEqual([rate(250, 40), rate(250, 41), rate(1000, 10), rate(1000, 11), rate(1001, 1), rate(1000, 1)], ["ok", "invalid", "ok", "invalid", "invalid", "ok"])
        self.assertEqual([rate(10000 / 60, 60), rate(10000.0 / 60 + 0.01, 60)], ["ok", "invalid"])
        def many(n):
            return L.parse_config(json.dumps({"sources": [base_source(id=f"s{i}", rate_hz=1) for i in range(n)]}))
        self.assertEqual((len(many(8).sources), many(8).problems), (8, ()))
        r = many(9)
        self.assertEqual(len(r.sources), 8)
        self.assertEqual(r.problems, ("The file live.json lists more than 8 sources. Only the first 8 are used.",))
        # together: two sources of 10,000 values per second are the most
        big = lambda i, hz=1000: base_source(id=f"b{i}", rate_hz=hz, channels=[f"L{j}" for j in range(10)])        # noqa: E731
        r = L.parse_config(json.dumps({"sources": [big(1), big(2)]}))
        self.assertEqual((len(r.sources), r.problems), (2, ()))
        r = L.parse_config(json.dumps({"sources": [big(1), big(2), base_source(id="c", rate_hz=1)]}))
        self.assertEqual([s.id for s in r.sources], ["b1", "b2"])
        self.assertEqual(r.problems, ("Source 3: together the sources would send more than 20,000 values per second, so this one is left out.",))
        r = L.parse_config(json.dumps({"sources": [big(1), big(2), base_source(id="c", rate_hz=None)]}))               # a source without a rate adds nothing to the sum
        self.assertEqual(len(r.sources), 3)
        self.assertEqual(L.MAX_SOURCES, 8)

    def test_a_source_that_is_wrong_is_dropped_and_the_others_stay(self):
        good = base_source(id="good")
        r = L.parse_config(json.dumps({"sources": [base_source(id="bad", rate_hz=0), good, base_source(id="good"), "x"]}))
        self.assertEqual((r.state, [s.id for s in r.sources]), ("ok", ["good"]))
        self.assertEqual(len(r.problems), 3)
        self.assertEqual([p.split(":")[0] for p in r.problems], ["Source 1", "Source 3", "Source 4"])
        self.assertIn("another source already uses this 'id'", r.problems[1])
        r = L.parse_config(json.dumps({"sources": [base_source(rate_hz=0)]}))
        self.assertEqual((r.state, r.text), ("invalid", "Live input is switched on, but live.json could not be used, so no sources are listed. The problems are listed below."))

    def test_simulated_frequency_is_at_most_half_the_rate(self):
        def f(hz):
            return L.parse_config(json.dumps({"sources": [{"id": "s", "kind": "simulated", "rate_hz": 10, "channels": [{"label": "A", "frequency_hz": hz}]}]})).state
        self.assertEqual([f(5), f(5.0000001), f(0.001), f(1e-9)], ["ok", "invalid", "ok", "ok"])

    def test_reading_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "GazeWake"
            for h in (home, str(home), Path(tmp) / "a" / "b" / "c", None):
                r = L.read_config(h)
                self.assertEqual((r.state, r.sources, r.problems), ("missing", (), ()), h)
            self.assertFalse(home.exists() or (Path(tmp) / "a").exists(), "reading creates nothing, not even a folder that is not there yet")
            home.mkdir()
            self.assertEqual(L.config_path(home), home / "live.json")
            self.assertEqual(L.read_config(home).state, "missing")
            self.assertEqual(list(home.iterdir()), [])
            (home / "live.json").write_bytes(b"")
            self.assertEqual(L.read_config(home).state, "empty")
            path = home / "live.json"
            path.write_text(cfg_of(base_source()), encoding="utf-8")
            before = (path.read_bytes(), path.stat().st_mtime_ns, sorted(p.name for p in home.iterdir()))
            r = L.read_config(home)
            self.assertEqual((r.state, [s.id for s in r.sources]), ("ok", ["belt"]))
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns, sorted(p.name for p in home.iterdir())), before, "GazeWake never writes live.json")
            path.write_bytes(b"x" * (L.MAX_CONFIG_BYTES + 5000))
            self.assertEqual(L.read_config(home).state, "invalid")
            path.unlink()
            path.mkdir()                                                              # a folder called live.json: cannot be opened as a file
            r = L.read_config(home)
            self.assertEqual((r.state, r.sources), ("invalid", ()))
            self.assertEqual(r.problems, ("The file live.json could not be opened. Another program may be using it, or it may not be a file.",))
            for odd in (5, "a\x00b", b"x", 1.5, ["a"]):
                self.assertIn(L.read_config(odd).state, ("missing", "invalid"))

    def test_a_folder_on_a_network_is_not_opened(self):
        with mock.patch("builtins.open", side_effect=AssertionError("must not open anything")):
            r = L.read_config("\\\\network-host\\share\\GazeWake")
        self.assertEqual(r.state, "invalid")
        self.assertEqual(r.problems, ("GazeWake's folder is on a network, so live.json is not read from there.",))
        self.assertNotIn("network-host", " ".join(r.problems))

    def test_it_is_read_when_asked_not_when_imported(self):
        """Importing the module reads nothing (the dormancy test below runs it in a clean process); a second call sees a change of the file."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "live.json").write_text(cfg_of(base_source()), encoding="utf-8")
            self.assertEqual(L.read_config(home).state, "ok")
            (home / "live.json").write_text("{", encoding="utf-8")
            self.assertEqual(L.read_config(home).state, "invalid")

    def test_ids_that_look_like_identifiers_are_refused_but_words_are_not(self):
        def state(i):
            return L.parse_config(json.dumps({"sources": [base_source(id=i)]})).state
        self.assertEqual([state(i) for i in ("deadbeef", "a1b2c3d4", "abcdef12", "x00000000", "x20270720", "decade", "facade", "belt_1", "z" * 19)],
                         ["invalid", "invalid", "invalid", "invalid", "ok", "ok", "ok", "ok", "ok"], "8 or more of 0-9 a-f in a row is an identifier, except a plain date")


def signals_fold(text):
    return " ".join(text.lower().split())


# ---------------------------------------------------------------------------------------------------------------------------------
# the guard for private addresses
# ---------------------------------------------------------------------------------------------------------------------------------
def spy(answers, calls):
    def resolver(name):
        calls.append(name)
        if isinstance(answers, Exception):
            raise answers
        return answers
    return resolver


TABLE = [
    # (host, what the resolver says (None: it must not be asked), expected: the IP to connect to, or the code of the refusal)
    ("127.0.0.1", None, "127.0.0.1"), ("127.255.255.254", None, "127.255.255.254"), ("10.0.0.1", None, "10.0.0.1"), ("10.255.255.255", None, "10.255.255.255"),
    ("172.16.0.1", None, "172.16.0.1"), ("172.31.255.255", None, "172.31.255.255"), ("192.168.1.20", None, "192.168.1.20"), ("169.254.1.1", None, "169.254.1.1"),
    ("::1", None, "::1"), ("[::1]", None, "::1"), ("fe80::1", None, "fe80::1"), ("FE80::ABCD", None, "fe80::abcd"), ("fd12:3456:789a::1", None, "fd12:3456:789a::1"),
    ("fc00::1", None, "fc00::1"), ("::ffff:192.168.1.5", None, "192.168.1.5"), ("::ffff:127.0.0.1", None, "127.0.0.1"), ("[::ffff:10.1.2.3]", None, "10.1.2.3"),
    ("printer.local", ["192.168.1.7"], "192.168.1.7"), ("LOCALHOST", ["127.0.0.1", "::1"], "127.0.0.1"), ("dev-box", ["10.1.2.3"], "10.1.2.3"), ("Box.Local.", ["fe80::1%12"], "fe80::1%12"),
    ("host.lan", ["::ffff:10.0.0.9"], "10.0.0.9"),
    ("8.8.8.8", None, "host_public"), ("1.1.1.1", None, "host_public"), ("172.15.255.255", None, "host_public"), ("172.32.0.1", None, "host_public"), ("100.64.0.1", None, "host_public"),
    ("169.253.1.1", None, "host_public"), ("192.169.0.1", None, "host_public"), ("0.0.0.0", None, "host_public"), ("255.255.255.255", None, "host_public"),
    ("224.0.0.1", None, "host_public"), ("2001:4860:4860::8888", None, "host_public"), ("::ffff:8.8.8.8", None, "host_public"), ("::", None, "host_public"), ("fe7f::1", None, "host_public"),
    ("fec0::1", None, "host_public"), ("64:ff9b::a00:1", None, "host_public"), ("2002:a00:1::", None, "host_public"), ("::10.0.0.1", None, "host_public"),
    ("2130706433", None, "host_invalid"), ("0177.0.0.1", None, "host_invalid"), ("0x7f.0.0.1", None, "host_invalid"), ("0x7f000001", None, "host_invalid"), ("127.1", None, "host_invalid"),
    ("10.1", None, "host_invalid"), ("127.0.0.1.", None, "host_invalid"), ("1.2.3.4.5", None, "host_invalid"), ("256.1.1.1", None, "host_invalid"), ("10.0.0.01", None, "host_invalid"),
    ("user@10.0.0.1", None, "host_invalid"), ("10.0.0.1@8.8.8.8", None, "host_invalid"), ("http://10.0.0.1", None, "host_invalid"), ("10.0.0.1:80", None, "host_invalid"),
    ("10.0.0.1/", None, "host_invalid"), ("10.0.0.1#x", None, "host_invalid"), ("10.0.0.1?x", None, "host_invalid"), ("10.0.0.1\\x", None, "host_invalid"), ("fe80::1%eth0", None, "host_invalid"),
    ("[10.0.0.1]", None, "host_invalid"), ("[::1", None, "host_invalid"), ("::1]", None, "host_invalid"), ("[[::1]]", None, "host_invalid"), ("", None, "host_invalid"), ("   ", None, "host_invalid"),
    (" 10.0.0.1", None, "host_invalid"), ("10.0.0.1 ", None, "host_invalid"), ("10.0.0.\t1", None, "host_invalid"), ("\uff11\uff10.0.0.1", None, "host_invalid"), ("b\u00fccher.local", None, "host_invalid"),
    ("a_b.local", None, "host_invalid"), ("-a.local", None, "host_invalid"), ("a..local", None, "host_invalid"), (".local", None, "host_invalid"), ("a" * 64 + ".local", None, "host_invalid"),
    (("a" * 60 + ".") * 5, None, "host_invalid"), ("1:2:3:4:5:6:7:8:9", None, "host_invalid"), ("1.2.3.4:5", None, "host_invalid"), ("::g", None, "host_invalid"),
    ("evil.example.com", ["8.8.8.8"], "host_public"), ("mixed.local", ["10.0.0.1", "93.184.216.34"], "host_public"), ("rebind.local", ["93.184.216.34", "10.0.0.1"], "host_public"),
    ("mapped.local", ["::ffff:8.8.8.8"], "host_public"), ("none.local", [], "host_unresolved"), ("boom.local", OSError("no such host"), "host_unresolved"),
    ("junk.local", ["not-an-ip"], "host_unresolved"), ("junk2.local", [None], "host_unresolved"), ("junk3.local", [5], "host_unresolved"), ("scope.local", ["fe80::1%a b"], "host_unresolved"),
    ("none2.local", 5, "host_unresolved"), ("tuple.local", ("10.0.0.5",), "10.0.0.5"),
]


class NetworkGuard(unittest.TestCase):
    def test_the_table(self):
        self.assertGreaterEqual(len(TABLE), 30)
        with mock.patch.object(socket, "socket", side_effect=AssertionError("a socket was opened")), \
                mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("the system was asked")), \
                mock.patch.object(socket, "create_connection", side_effect=AssertionError("a connection was made")):
            for host, answers, expected in TABLE:
                calls = []
                resolver = spy(answers, calls) if answers is not None else (lambda name: calls.append(name) or ["10.0.0.1"])
                with self.subTest(host=host[:40]):
                    if expected in L.CODES:
                        e = raises_live(L.check_private_host, host, resolver, code=expected)
                        for piece in {host.strip("[].")[:12], host[:12]}:
                            if len(piece) > 3:
                                self.assertNotIn(piece, str(e), "the sentence never repeats the host")
                        self.assertTrue(str(e).endswith("."))
                    else:
                        self.assertEqual(L.check_private_host(host, resolver), expected)
                    if answers is None:
                        self.assertEqual(calls, [], "an address written out, or an odd number, is judged without any look-up")
                    else:
                        self.assertEqual(calls, [host.strip().lower().rstrip(".")], "a name is looked up exactly once, in lower case, without a trailing dot: the injected resolver is the only one asked")

    def test_a_name_is_looked_up_once_and_the_connection_goes_to_the_address_that_was_checked(self):
        answers = [["10.1.1.1"], ["93.184.216.34"]]                                    # a name that answers differently the second time (DNS rebinding)
        calls = []

        def resolver(name):
            calls.append(name)
            return answers[len(calls) - 1]

        self.assertEqual(L.connect_target("Device.Local", 4242, resolver), ("10.1.1.1", 4242))
        self.assertEqual(calls, ["device.local"], "once, in lower case, without a trailing dot")
        self.assertEqual(L.connect_target("device.local.", 1, lambda n: ["::1"]), ("::1", 1))
        raises_live(L.connect_target, "device.local", 4242, resolver, code="host_public")
        raises_live(L.connect_target, "10.0.0.1", 0, code="port_invalid")
        raises_live(L.connect_target, "8.8.8.8", 80, code="host_public")

    def test_every_checked_address_is_returned_in_the_order_given_and_one_public_one_refuses_all(self):
        calls = []
        self.assertEqual(L.check_private_hosts("localhost", spy(["::1", "127.0.0.1"], calls)), ["::1", "127.0.0.1"])
        self.assertEqual(calls, ["localhost"], "one look-up")
        self.assertEqual(L.check_private_host("localhost", spy(["::1", "127.0.0.1"], [])), "::1", "the one-address form is the first of them")
        self.assertEqual(L.check_private_hosts("x", lambda n: ["10.0.0.1", "10.0.0.1", "10.0.0.2", "10.0.0.1"]), ["10.0.0.1", "10.0.0.2"], "an address that is given twice is one address")
        self.assertEqual(L.check_private_hosts("10.1.2.3", lambda n: 1 / 0), ["10.1.2.3"], "an address written out is not looked up")
        self.assertEqual(L.check_private_hosts("[::1]", lambda n: 1 / 0), ["::1"])
        raises_live(L.check_private_hosts, "x", lambda n: ["10.0.0.1", "8.8.8.8"], code="host_public")
        raises_live(L.check_private_hosts, "x", lambda n: ["8.8.8.8", "10.0.0.1"], code="host_public")
        raises_live(L.check_private_hosts, "x", lambda n: [], code="host_unresolved")
        many = ["10.0.0.%d" % i for i in range(1, 8)]
        self.assertEqual(L.connect_targets("x", 99, lambda n: many), [("10.0.0.%d" % i, 99) for i in range(1, L.MAX_CONNECT_ADDRESSES + 1)])
        self.assertEqual(L.MAX_CONNECT_ADDRESSES, 4)
        raises_live(L.connect_targets, "x", 99, lambda n: many[:2] + ["1.1.1.1"], code="host_public")       # beyond the four that would be tried: still one public address refuses
        raises_live(L.connect_targets, "10.0.0.1", 0, code="port_invalid")
        self.assertEqual(L.connect_targets("fe80::1", 5), [("fe80::1", 5)])
        self.assertEqual(L.connect_target("localhost", 5, lambda n: ["::1", "127.0.0.1"]), ("::1", 5))

    def test_a_host_of_253_characters_is_a_name_and_one_of_254_is_not(self):
        name = lambda n: ".".join(["a" * 63, "a" * 63, "a" * 63, "a" * (n - 3 * 64)])        # noqa: E731
        ok, too_long = name(253), name(254)
        self.assertEqual((len(ok), len(too_long)), (253, 254))
        self.assertEqual(L.classify_host(ok), ("name", ok))
        raises_live(L.classify_host, too_long, code="host_invalid")
        self.assertEqual(L.check_private_host(ok, lambda n: ["10.0.0.9"]), "10.0.0.9")
        calls = []
        raises_live(L.check_private_host, too_long, spy(["10.0.0.9"], calls), code="host_invalid")
        self.assertEqual(calls, [], "a host that is too long is refused before any look-up")

    def test_a_name_that_only_becomes_plain_text_in_lower_case_is_refused(self):
        """'K' with a Kelvin sign (U+212A) lowercases to the plain letter k: without the test for plain characters it would be looked up as 'kitchen'."""
        host = "\u212aitchen"
        self.assertEqual(host.lower(), "kitchen")
        calls = []
        raises_live(L.check_private_host, host, spy(["10.0.0.9"], calls), code="host_invalid")
        raises_live(L.classify_host, "kitchen.\u0131local", code="host_invalid")
        self.assertEqual(calls, [])

    def test_the_resolver_gets_the_name_and_nothing_else(self):
        for host in ("x", "a.b.c", "A-1.Local", "xn--bcher-kva.example"):
            calls = []
            raises_live(L.check_private_host, host, spy([], calls), code="host_unresolved")
            self.assertEqual(calls, [host.lower()])

    def test_every_edge_of_the_allowed_ranges_against_the_integer_oracle(self):
        addresses = O.boundary_addresses(seed=3, extra=600)
        yes = no = 0
        for text in addresses:
            expected = O.address_allowed(text)
            self.assertEqual(L.is_allowed_ip(text), expected, text)
            try:
                got = L.check_private_host(text)
                self.assertTrue(expected, text)
                yes += 1
                self.assertTrue(O.address_allowed(got), got)
                if "::ffff:" not in text:
                    self.assertEqual(got, str(__import__("ipaddress").ip_address(text)))
            except L.LiveError as e:
                self.assertFalse(expected and e.code == "host_public", text)
                no += 1
        self.assertGreater(yes, 40)
        self.assertGreater(no, 400)
        self.assertEqual([L.is_allowed_ip(x) for x in (None, 5, "", "x", "10.0.0.1%1", b"10.0.0.1")], [False] * 6)

    def test_ports(self):
        for ok in (1, 80, 65535):
            self.assertEqual(L.check_port(ok), ok)
        for bad in (0, 65536, -1, True, False, 80.0, "80", None, [80], 1 << 40, math.nan):
            raises_live(L.check_port, bad, code="port_invalid")

    def test_not_text_is_refused(self):
        for bad in (None, 5, b"10.0.0.1", ["10.0.0.1"], object(), 10 ** 30):
            raises_live(L.check_private_host, bad, code="host_invalid")
            raises_live(L.classify_host, bad, code="host_invalid")

    def test_classify_reads_nothing(self):
        self.assertEqual([L.classify_host(h) for h in ("Box.LOCAL", "box.", "192.168.0.1", "[::1]")], [("name", "box.local"), ("name", "box"), ("ip", "192.168.0.1"), ("ip", "::1")])
        raises_live(L.classify_host, "8.8.8.8", code="host_public")

    def test_the_guard_is_the_same_on_every_python(self):
        """is_private differs between Python versions for some of these; the explicit list does not."""
        ip = __import__("ipaddress")
        for text in ("100.64.0.1", "192.0.0.1", "192.0.2.1", "198.18.0.1", "240.0.0.1", "::ffff:100.64.0.1"):
            self.assertFalse(L.is_allowed_ip(text), text)
        self.assertEqual(ip.ip_address("10.0.0.1").is_private, True)


# ---------------------------------------------------------------------------------------------------------------------------------
# wording, imports and dormancy
# ---------------------------------------------------------------------------------------------------------------------------------
def string_constants():
    """Every text constant of the module that is not a docstring, with its line number."""
    tree = ast.parse(SOURCE)
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


PATH_LIKE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/)")
IP_LIKE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\b[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){3,}\b")
UUID_LIKE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DEVICE_CLAIM = re.compile(r"(?<!not yet )(?<!not )\b(?:works?\s+with|supports?|supported|compatible|tested\s+with|certified|verified\s+with|validated|guaranteed|approved)\b", re.IGNORECASE)
PRODUCTS = re.compile(r"\b(?:neon|pupil|empatica|polar|garmin|fitbit|apple|samsung|shimmer|muse|emotiv|openbci|arduino|esp32|raspberry|tobii|biopac|e4|h10|companion|labrecorder)\b", re.IGNORECASE)


def all_sentences():
    """Every sentence the module can say that is a table entry, plus what the checks of this file can make it say."""
    out = []
    out += list(L.GAP_TEXT.values()) + list(L.VERIFICATION_TEXT.values()) + [L.BANNER_TEXT] + list(L.NETWORK_TEXT.values())
    out += [L._headline(s, n) for s in ("missing", "empty", "invalid", "ok") for n in (0, 1, 2)]
    for kind in L.KINDS:
        out += [L.describe_kind(kind)["verification"]["text"]]
    mb = 1024 * 1024
    out += [L.disk_problem(10 * mb), L.disk_problem(10 * mb, True), L.browser_size_note(10 ** 7, 60), L.browser_size_note(1_000_001, 1)]
    for host, answers, expected in TABLE:
        if expected in L.CODES:
            try:
                L.check_private_host(host, spy(answers, []) if answers is not None else (lambda n: ["10.0.0.1"]))
            except L.LiveError as e:
                out.append(str(e))
    for bad in ((L.Ring, 0), (L.AnchoredClock, None, None), (L.DeviceClock, 0), (L.check_port, 0), (L.flags_to_text, 99), (L.flags_from_text, "x"), (L.verification, "x"),
                (L.rows_per_part, 0), (L.rows_per_part, 1, 100, 0), (L.format_value, math.nan), (L.simulated_value, "x", 1, 1, 0, 0, 1), (L.disk_problem, "x"), (L.browser_size_note, -1, 1)):
        try:
            bad[0](*bad[1:])
        except L.LiveError as e:
            out.append(str(e))
    s = L.Stream(1)
    for call in (lambda: s.feed([], None), lambda: s.feed(5, 1), lambda: s.lost("x"), lambda: L.Stream(0)):
        try:
            call()
        except L.LiveError as e:
            out.append(str(e))
    out += config_problem_sentences()
    return out


def config_problem_sentences():
    out = []
    corpus = ["", "{", "[]", '{"sources": 5}', '{"sources": [5]}', '{"sources": [], "sources": []}', '{"sources": [NaN]}', "[" * 5000, '{"version": 2, "sources": []}', '{"enabled": 1, "x": 1, "sources": []}',
              b"\x80", b"x" * 70000, '{"sources": [{"kind": 1}]}', '{"note": 5, "sources": []}']
    for data in corpus:
        out += list(L.parse_config(data).problems) + [L.parse_config(data).text]
    for src in (base_source(id="Bad"), base_source(kind="x"), base_source(rate_hz=0), base_source(channels=["time"]), base_source(channels=["a (b)"]), base_source(baud=1), base_source(label="\n"),
                {"id": "t", "kind": "tcp_lines", "host": "8.8.8.8", "port": 0, "channels": ["A"]}, {"id": "b", "kind": "ble", "address": "x", "channels": ["A"]},
                {"id": "l", "kind": "lsl", "channels": ["A"]}, {"id": "s", "kind": "simulated", "channels": [{"label": "A", "wave": "x"}]}, base_source(rate_hz=999, channels=["A"] * 3 + [f"L{i}" for i in range(30)]),
                base_source(channels=["A"] * 2)):
        out += list(L.parse_config(json.dumps({"sources": [src]})).problems)
    out += list(L.parse_config(json.dumps({"sources": [base_source(id=f"s{i}", rate_hz=1000, channels=[f"L{j}" for j in range(10)]) for i in range(9)]})).problems)
    out.append(L.read_config("\\\\x\\y").problems[0])
    return out


class Wording(unittest.TestCase):
    def test_no_sentence_has_a_banned_word_a_path_an_address_or_an_identifier(self):
        sentences = [t for t in all_sentences() if isinstance(t, str)]
        self.assertGreater(len(set(sentences)), 60)
        contract.assert_ok(contract.check_banned_words(sentences + list(L.KIND_TITLES.values()), where="live sentence"))
        contract.assert_ok(contract.check_hedged(sentences, where="live sentence"))
        for text in sentences:
            self.assertIsNone(PATH_LIKE.search(text), text)
            self.assertIsNone(IP_LIKE.search(text), text)
            self.assertIsNone(UUID_LIKE.search(text), text)
            self.assertNotIn("Traceback", text)
            self.assertNotRegex(text, r"\b(?:nan|None|undefined|null|NaN)\b")
            self.assertTrue(text[0].isupper() and text[-1] in ".!?", text)
            self.assertLessEqual(len(text), 400, text)
            self.assertTrue(text.isascii() or text, text)

    def test_every_text_constant_of_the_source_passes_the_same_lint(self):
        texts = [t for _, t in string_constants() if len(t.split()) >= 4 and " " in t]
        self.assertGreater(len(texts), 80)
        contract.assert_ok(contract.check_banned_words(texts, where="live.py text"))
        for text in texts:
            self.assertIsNone(UUID_LIKE.search(text), text)
            self.assertIsNone(re.search(r"[A-Za-z]:\\\\Users|/Users/|/home/", text), text)

    def test_no_sentence_says_or_implies_that_a_device_works_with_GazeWake(self):
        texts = [t for t in all_sentences() if isinstance(t, str)] + [t for _, t in string_constants() if " " in t and len(t.split()) >= 4]
        for text in texts:
            self.assertIsNone(DEVICE_CLAIM.search(text), text)
            self.assertIsNone(PRODUCTS.search(text), text)
        self.assertIsNotNone(DEVICE_CLAIM.search("GazeWake works with the Foo 3"))
        self.assertIsNotNone(DEVICE_CLAIM.search("Tested with a Foo."))
        self.assertIsNone(DEVICE_CLAIM.search(L.VERIFICATION_TEXT["unverified"]), "the one sentence that says 'tested with' says that it has NOT been")
        self.assertIsNotNone(PRODUCTS.search("Neon Companion"))
        self.assertIn("not yet tested with a real device", L.BANNER_TEXT.lower())
        self.assertIn("not yet tested with a real device", L.VERIFICATION_TEXT["unverified"].lower())

    def test_the_lint_finds_what_it_is_for(self):
        self.assertTrue(contract.check_banned_words(["The belt shows how stressed the person felt."]))
        self.assertEqual(contract.check_banned_words(["The source stayed connected but sent nothing for a while."]), [])
        self.assertTrue(IP_LIKE.search("Connect to 192.168.1.20 now."))
        self.assertTrue(IP_LIKE.search("Connect to fe80::1:2:3 now."))
        self.assertIsNone(IP_LIKE.search(L.NETWORK_TEXT["tcp_lines"]))

    def test_the_text_of_the_banner_and_the_badge_is_calm_and_complete(self):
        self.assertEqual(L.BANNER_TEXT, "Some sources here are made-up or not yet tested with a real device. Timing and values may be wrong. "
                                        "Do not rely on them for a real study until the owner has checked them.")
        self.assertEqual(L.VERIFICATION_TEXT["unverified"], "Not yet tested with a real device. Timing and values may be wrong.")
        self.assertEqual(L.VERIFICATION_TEXT["synthetic"], "Made-up data from GazeWake's own test generator. It stands for no real device.")
        self.assertEqual(L.GAP_TEXT["disconnect"], "The connection to the source was lost; no values arrived in between.")
        self.assertEqual(set(L.GAP_TEXT), set(L.GAP_KINDS))
        self.assertEqual(L.GAP_KINDS, ("disconnect", "restart", "stall", "seq_gap", "time_gap"))
        self.assertEqual(L.GAP_COLUMNS, ("stream", "kind", "t_start_ns", "t_end_ns", "missing_estimate", "note"))
        self.assertEqual(L.gap_row("w", L.Gap("stall", 5, 9, None, "n")), ["w", "stall", "5", "9", "", "n"])
        self.assertEqual(L.gap_row("w", L.Gap("seq_gap", 5, 9, 0, "n"))[4], "0")

    def test_the_names_of_the_kinds_and_of_the_labels_come_from_the_owner_only(self):
        r = L.parse_config(json.dumps({"sources": [base_source(label="My Polar H10 belt", channels=[{"label": "Heart rate", "unit": "bpm"}])]}))
        self.assertEqual(r.sources[0].label, "My Polar H10 belt", "a device may be named in a label that the owner typed")
        for title in L.KIND_TITLES.values():
            self.assertIsNone(PRODUCTS.search(title))


class Imports(unittest.TestCase):
    def test_standard_library_and_the_program_only_and_nothing_is_called_at_import(self):
        tree = ast.parse(SOURCE)
        stdlib = set(sys.stdlib_module_names)
        top, inner = [], []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = ["gazewake" if node.level else (node.module or "").split(".")[0]]
            else:
                continue
            for name in names:
                self.assertTrue(name in stdlib or name == "gazewake", name)
                (top if node in tree.body else inner).append(name)
        self.assertEqual(sorted(set(inner)), ["socket"], "the only import inside a function is the one in the default resolver")
        self.assertNotIn("socket", top)
        for forbidden in ("time", "datetime", "os", "subprocess", "asyncio", "select", "ssl", "urllib", "http", "multiprocessing", "ctypes", "random", "sched", "signal"):
            self.assertNotIn(forbidden, top + inner)

    def test_no_real_clock_no_thread_no_file_except_one_function(self):
        tree = ast.parse(SOURCE)
        names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        for clock in ("time_ns", "perf_counter", "perf_counter_ns", "monotonic", "monotonic_ns", "sleep", "now", "utcnow", "today", "process_time", "Thread", "Timer", "start_new_thread", "fork", "Popen"):
            self.assertNotIn(clock, names)
        opens = []
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for call in ast.walk(fn):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in ("open", "exec", "eval", "__import__", "compile", "input", "print"):
                    opens.append((fn.name, call.func.id))
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in ("write", "write_text", "write_bytes", "mkdir", "makedirs", "unlink", "rename", "remove", "touch", "open"):
                    opens.append((fn.name, call.func.attr))
        self.assertEqual(sorted(set(opens)), [("read_config", "open")], "the only file access is the read of live.json")
        self.assertFalse([n for n in tree.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)], "nothing is called at the top level")

    def test_every_error_is_raised_with_a_code_from_the_table(self):
        tree = ast.parse(SOURCE)
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "LiveError":
                self.assertEqual(len(node.args), 2, node.lineno)
                self.assertIsInstance(node.args[1], ast.Constant, node.lineno)
                self.assertIn(node.args[1].value, L.CODES, node.lineno)
                used.add(node.args[1].value)
        self.assertEqual(used, set(L.CODES), "a code in the table that nothing raises, or the other way round")
        self.assertTrue(all(re.fullmatch(r"[a-z][a-z0-9_]{1,59}", c) for c in L.CODES))
        e = L.LiveError("Sentence.", "kind_invalid")
        self.assertEqual((str(e), e.code, isinstance(e, ValueError)), ("Sentence.", "kind_invalid", True))

    def test_importing_the_module_leaves_no_trace(self):
        """In a fresh interpreter with -I: no thread, no socket module, no adapter package, no output, no file in the folder it runs in."""
        with tempfile.TemporaryDirectory() as work:
            code = ("import sys, threading\nsys.path.insert(0, %r)\nbefore = set(sys.modules)\nn = threading.active_count()\nimport gazewake.live as L\n"
                    "new = set(sys.modules) - before\nbad = sorted(m for m in new if m.split('.')[0] in ('socket', 'pylsl', 'serial', 'bleak', 'numpy', 'pupil_labs', 'asyncio', 'ssl', 'select', 'subprocess'))\n"
                    "assert not bad, bad\nassert threading.active_count() == n\nassert L.parse_config('').state == 'empty'\nprint('fine')\n") % str(ROOT)
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, cwd=work, timeout=120)
            self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "fine", ""), r.stderr[-400:])
            self.assertEqual(list(Path(work).iterdir()), [])


class Flags(unittest.TestCase):
    def test_flags_to_text_and_back(self):
        self.assertEqual([L.flags_to_text(i) for i in (0, 1, 2, 4, 8, 5, 15)], ["", "repaired", "duplicate", "late", "nonfinite", "repaired;late", "repaired;duplicate;late;nonfinite"])
        for i in range(16):
            self.assertEqual(L.flags_from_text(L.flags_to_text(i)), i)
        for bad in ("x", "repaired;repaired", "late;", ";late", "Late", " late", None, 5, "repaired,late"):
            raises_live(L.flags_from_text, bad, code="flags_invalid")
        for bad in (-1, 16, True, 1.0, "1", None):
            raises_live(L.flags_to_text, bad, code="flags_invalid")
        self.assertEqual((L.FLAG_REPAIRED, L.FLAG_DUPLICATE, L.FLAG_LATE, L.FLAG_NONFINITE), (1, 2, 4, 8))
        self.assertEqual([L.is_exportable(f) for f in (0, 1, 2, 4, 8, 6, 9)], [True, True, False, False, True, False, True])
        self.assertTrue(L.is_exportable(L.Sample(1, (1.0,), 1)) and not L.is_exportable(L.Sample(1, (1.0,), 2)))

    def test_the_types_are_immutable_tuples(self):
        s = L.Sample(1, (1.0,))
        for obj, field in ((s, "t_ns"), (L.Channel("c1", "a", ""), "label"), (L.Gap("stall", 1, 2, None, "n"), "kind"), (L.Reading((1.0,)), "values")):
            with self.assertRaises(AttributeError):
                setattr(obj, field, 5)
        self.assertEqual(s, L.Sample(1, (1.0,), 0, 0, None, None))
        self.assertEqual(L.Reading((1.0,)).device_seq, None)


# ---------------------------------------------------------------------------------------------------------------------------------
# fuzz: whatever goes in, a result or the module's own error
# ---------------------------------------------------------------------------------------------------------------------------------
JUNK = [None, True, False, 0, 1, -1, 2 ** 31, 2 ** 63, -2 ** 63, 10 ** 400, 1.5, -0.0, math.nan, math.inf, -math.inf, 1e400, "", " ", "a", "10.0.0.1", "\ud800", "\x00", "\u00e9" * 50, b"", b"\xff", bytearray(b"x"),
        [], [1], [[]], (), (1, 2), {}, {"a": 1}, {1, 2}, object(), range(3), lambda: 1, L.Reading((1.0,)), L.Sample(1, ()), float, int, "COM3", "1" * 5000, [None] * 70, [0.5] * 61]


def junk(rng):
    kind = rng.random()
    if kind < 0.6:
        return rng.choice(JUNK)
    if kind < 0.8:
        return "".join(rng.choice("0123456789abcdefx.:[]@%/ -_\\\u00e9\x00\t") for _ in range(rng.randint(0, 30)))
    return [rng.choice(JUNK) for _ in range(rng.randint(0, 6))]


def only_ours(testcase, fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except L.LiveError as e:
        testcase.assertIn(e.code, L.CODES)
        testcase.assertTrue(str(e).endswith("."), str(e))
        return None


class Fuzz(unittest.TestCase):
    def test_functions_given_anything_return_or_raise_the_modules_own_error(self):
        rng = random.Random(2026)
        pure = [L.verification, L.describe_kind, L.is_simulated, L.stem_for, L.max_id_length, L.flags_to_text, L.flags_from_text, L.is_exportable, L.banner_text, L.gap_from_row,
                L.check_port, L.classify_host, L.check_private_host, L.connect_target, L.is_allowed_ip, L.format_value, L.rows_per_part, L.browser_size_note, L.recommended_max_rows,
                L.recommended_max_seconds, L.disk_problem, L.simulated_value, L.ring_capacity, L.default_stall_s, L.parse_config, L.read_config, L.DeviceClock, L.Ring, L.AnchoredClock]
        calls = {fn: 0 for fn in pure}
        for _ in range(6000):
            fn = rng.choice(pure)
            params = [p for p in inspect.signature(fn).parameters.values() if p.kind is p.POSITIONAL_OR_KEYWORD]
            low = sum(p.default is p.empty for p in params)
            args = [junk(rng) for _ in range(rng.randint(low, len(params)))]
            if fn in (L.check_private_host, L.connect_target) and len(args) == len(params):
                args[-1] = rng.choice([lambda n: rng.choice(JUNK), lambda n: [rng.choice(JUNK) for _ in range(rng.randint(0, 3))], lambda n: 1 / 0])      # a resolver that answers junk or fails
            with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("the system was asked")):
                try:
                    out = fn(*args)
                except L.LiveError as e:
                    self.assertIn(e.code, L.CODES)
                    self.assertTrue(str(e).endswith("."))
                else:
                    if fn is L.read_config:
                        self.assertIsInstance(out, L.ConfigResult)
                    if fn is L.parse_config:
                        self.assertIsInstance(out, L.ConfigResult)
            calls[fn] += 1
        self.assertTrue(all(n > 50 for n in calls.values()), calls)

    def test_a_ring_given_anything(self):
        rng = random.Random(3)
        ring = L.Ring(5)
        for _ in range(800):
            what = rng.choice((ring.read, ring.extend, ring.append))
            args = [junk(rng) for _ in range(1 if what is not ring.read else rng.randint(0, 2))]
            out = only_ours(self, what, *args)
            if what is ring.read and out is not None:
                self.assertIsInstance(out, L.RingRead)
                self.assertEqual(out.next, out.seq0 + len(out.items))

    def test_config_given_random_changes_of_a_valid_file_always_gives_a_result(self):
        rng = random.Random(5)
        base = json.loads(json.dumps(L.EXAMPLE_CONFIG))

        def mutate(obj, depth=0):
            if isinstance(obj, dict) and obj and rng.random() < 0.9:
                key = rng.choice(list(obj))
                roll = rng.random()
                if roll < 0.3:
                    obj[key] = rng.choice(JUNK[:30])
                elif roll < 0.4:
                    del obj[key]
                elif roll < 0.5:
                    obj[rng.choice(["id", "kind", "x", "port", "host", "label", "rate_hz", "channels"])] = rng.choice(JUNK[:30])
                else:
                    mutate(obj[key], depth + 1)
            elif isinstance(obj, list) and obj:
                i = rng.randrange(len(obj))
                if rng.random() < 0.3:
                    obj[i] = rng.choice(JUNK[:30])
                elif rng.random() < 0.2:
                    obj.append(obj[i])
                else:
                    mutate(obj[i], depth + 1)

        states = set()
        for _ in range(1500):
            doc = json.loads(json.dumps(base))
            for _ in range(rng.randint(1, 3)):
                mutate(doc)
            try:
                text = json.dumps(doc)
            except (ValueError, TypeError):
                continue
            r = L.parse_config(text)
            states.add(r.state)
            self.assertIn(r.state, ("ok", "invalid", "empty"))
            self.assertEqual(r.state == "ok", bool(r.sources))
            for s in r.sources:
                self.assertEqual(s.stem, L.stem_for(s.kind, s.id))
                self.assertEqual(signals.display_stem(s.stem), s.stem)
                self.assertTrue(1 <= len(s.channels) <= 60)
                for c in s.channels:
                    self.assertEqual(signals._split_header(L.header_cell(c.label, c.unit), 1), (c.label, c.unit))
            for p in r.problems:
                self.assertTrue(p.endswith("."), p)
        self.assertEqual(states, {"ok", "invalid", "empty"} & states)
        self.assertIn("ok", states)
        self.assertIn("invalid", states)

    def test_the_stream_given_anything_never_raises_anything_else(self):
        rng = random.Random(9)
        for _ in range(300):
            kw = {k: junk(rng) for k in rng.sample(["rate_hz", "max_gap_s", "stall_s", "time_basis", "offset_ns", "start_ns"], rng.randint(0, 3))}
            s = only_ours(self, L.Stream, rng.choice([1, 2, 3, junk(rng)]), **kw)
            if s is None:
                continue
            t = START
            for _ in range(60):
                action = rng.random()
                t += rng.choice([1, P, 3 * P, NS, 5 * NS, 0])
                if action < 0.6:
                    batch = [rng.choice([(1.0,) * s.n_channels, L.Reading((1.0,) * s.n_channels, rng.choice([None, 0, 1, 5, 700, 70000, 1.5, "x", True]), rng.choice([None, 5, t, "x"])),
                                         junk(rng), (math.nan,) * s.n_channels, (10 ** 400,) * s.n_channels]) for _ in range(rng.randint(0, 5))]
                    out = only_ours(self, s.feed, batch, rng.choice([t, t, junk(rng)]))
                    for x in out or []:
                        self.assertIsInstance(x, L.Sample)
                        self.assertTrue(all(v is None or (type(v) is float and math.isfinite(v)) for v in x.values))
                elif action < 0.7:
                    only_ours(self, s.lost, rng.choice([t, junk(rng)]))
                elif action < 0.8:
                    only_ours(self, s.resumed, rng.choice([t, junk(rng)]))
                elif action < 0.9:
                    only_ours(self, s.check_stall, rng.choice([t, junk(rng)]))
                else:
                    only_ours(self, s.finish, rng.choice([t, junk(rng)]))
                for g in s.take_gaps():
                    self.assertIn(g.kind, L.GAP_KINDS)
                    self.assertGreater(g.t_end_ns, g.t_start_ns)
            c = s.counters()
            self.assertTrue(all(isinstance(v, int) and v >= 0 for v in c.values()), c)

    def test_rows_made_by_a_stream_always_export_as_a_file_the_importer_reads_whole(self):
        rng = random.Random(77)
        for seed in range(25):
            s = L.Stream(2, rate_hz=rng.choice([None, 50, 200]), stall_s=rng.choice([0.5, 2.0]), max_gap_s=rng.choice([None, 0.3]))
            t, n, out = START, 0, []
            for _ in range(rng.randint(5, 150)):
                t += rng.choice([P, P, P, 3 * P, 10 * P, NS, 0])
                size = rng.choice([1, 1, 2, 7])
                seq = n if rng.random() < 0.5 else None
                batch = [L.Reading((float(n + j) if rng.random() > 0.1 else rng.choice([math.nan, None, math.inf]), -float(n + j)),
                                   (n + j if seq is not None and rng.random() > 0.05 else (rng.randint(0, n + 3) if seq is not None else None))) for j in range(size)]
                n += size
                if rng.random() < 0.05:
                    s.lost(t)
                if rng.random() < 0.05:
                    s.resumed(t)
                out += s.feed(batch, t)
            out_gaps = s.take_gaps() + s.finish(t + 3 * NS)
            rows = list(L.export_rows(out, out_gaps))
            self.assertTrue(all(b[0] > a[0] for a, b in zip(rows, rows[1:])))
            if not any(r[1] is not None and r[1][1] is not None for r in rows):
                continue
            parsed = parse_text(O.csv_text(["timestamp [ns]", "A [u]", "B [u]"], rows))
            self.assertEqual(parsed.rows, len(rows), seed)
            self.assertFalse([note for note in parsed.notes if "same time" in note or "not in time order" in note], parsed.notes)


# Every fixed sentence of the module, word for word: a change of meaning ('lost' for 'found') must be a change that someone made on purpose and approved.
PINNED = {
    'gap': {
        'disconnect': 'The connection to the source was lost; no values arrived in between.',
        'restart': "The source's own counter started again from a low number, so the source may have been restarted.",
        'stall': 'The source stayed connected but sent nothing for a while.',
        'seq_gap': "Some numbered values did not arrive: the source's own counter skipped.",
        'time_gap': 'Values arrived later than expected, and some may be missing.',
    },
    'titles': {
        'simulated': 'Made-up test data',
        'tcp_lines': 'Lines of numbers over the local network',
        'lsl': 'Lab streaming connection',
        'pupil_realtime': 'Real-time connection to an eye tracker',
        'serial': 'Serial cable connection',
        'ble': 'Bluetooth heart-rate connection',
    },
    'net': {
        'simulated': 'No connection of any kind.',
        'tcp_lines': 'GazeWake connects only to an address on this PC or its local network, and checks the address itself before it connects.',
        'lsl': 'The streaming library opens its own network connections and listens on the local network to find streams. GazeWake does not check them.',
        'pupil_realtime': 'The device library opens its own network connections and may listen for devices on the local network. GazeWake does not check them.',
        'serial': 'No network connection: the cable port of this PC is used.',
        'ble': 'No network connection: the Bluetooth radio of this PC is used.',
    },
    'head': {
        'missing': "Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed. The person who set up GazeWake can add one.",
        'empty': 'Live input is switched on, but live.json lists no sources yet. The person who set up GazeWake can add them.',
        'invalid': 'Live input is switched on, but live.json could not be used, so no sources are listed. The problems are listed below.',
        'ok': 'Live input lists 2 sources.',
    },
    'host_invalid': ('host_invalid', 'The host is not a plain address or name. Write the address as four numbers with dots between them, or as the short name of the device.'),
    'host_public': ('host_public', 'That address is not on this PC or its local network. GazeWake connects only to such addresses, so a device on the internet cannot be used.'),
    'host_unresolved': ('host_unresolved', 'The name of the device could not be found on this network. Check that the device is on and connected, or write its address.'),
    'host_garbage': ('host_unresolved', 'The name of the device gave an answer that could not be understood.'),
    'port': ('port_invalid', 'The port must be a whole number from 1 to 65535.'),
    'disk_start': 'The disk has only about 10 MB free. A recording needs at least 500 MB; free some space and try again.',
    'disk_run': 'The disk has only about 10 MB free, so the recording was stopped to keep the files safe. Free some space and start again.',
    'browser': 'This file holds about 2,000,000 numbers. The page may be slow to open files this large; shorter sessions or fewer channels load faster (up to about 1,000,000 numbers per file is comfortable).',
    'kind': ('kind_invalid', 'This kind of source is not one GazeWake knows.'),
    'ring': ('capacity_invalid', 'The size of the buffer is not usable.'),
    'cursor': ('cursor_invalid', 'The place to read from is not a whole number of zero or more.'),
    'items': ('items_invalid', 'The items to add are not a list.'),
    'flags': ('flags_invalid', 'The flags of a row are not a known combination.'),
    'clock': ('clock_invalid', 'The clocks of the live input are not usable.'),
    'stream': ('stream_invalid', 'The settings of this stream are not usable.'),
    'arrival': ('arrival_invalid', 'The arrival time of a batch is not a whole number of nanoseconds.'),
    'readings': ('readings_invalid', 'The readings of a batch are not a list.'),
    'device': ('device_invalid', 'The window of the device clock is not usable.'),
    'part': ('part_invalid', 'The size of a part of a session is not usable.'),
    'part2': ('part_invalid', 'Not even one row fits in a part of a session.'),
    'value': ('value_invalid', 'A value that is not a finite number cannot be written to a file.'),
    'wave': ('value_invalid', 'The settings of a made-up channel are not usable.'),
    'gap_invalid': ('gap_invalid', 'A row of the gaps file is not complete.'),
}


class Messages(unittest.TestCase):
    def test_every_fixed_sentence_is_pinned_word_for_word(self):
        def msg(fn, *args):
            with self.assertRaises(L.LiveError) as caught:
                fn(*args)
            return caught.exception.code, str(caught.exception)

        self.assertEqual(L.GAP_TEXT, PINNED["gap"])
        self.assertEqual(L.KIND_TITLES, PINNED["titles"])
        self.assertEqual(L.NETWORK_TEXT, PINNED["net"])
        self.assertEqual({s: L._headline(s, 2) for s in ("missing", "empty", "invalid", "ok")}, PINNED["head"])
        self.assertEqual(msg(L.check_private_host, ""), PINNED["host_invalid"])
        self.assertEqual(msg(L.check_private_host, "8.8.8.8"), PINNED["host_public"])
        self.assertEqual(msg(L.check_private_host, "x.local", lambda n: []), PINNED["host_unresolved"])
        self.assertEqual(msg(L.check_private_host, "x.local", lambda n: ["zz"]), PINNED["host_garbage"])
        self.assertEqual(msg(L.check_port, 0), PINNED["port"])
        self.assertEqual(L.disk_problem(10 * 1024 * 1024), PINNED["disk_start"])
        self.assertEqual(L.disk_problem(10 * 1024 * 1024, True), PINNED["disk_run"])
        self.assertEqual(L.browser_size_note(2_000_000, 1), PINNED["browser"])
        self.assertEqual(msg(L.verification, "x"), PINNED["kind"])
        self.assertEqual(msg(L.Ring, 0), PINNED["ring"])
        self.assertEqual(msg(L.Ring(3).read, -1), PINNED["cursor"])
        self.assertEqual(msg(L.Ring(3).extend, 5), PINNED["items"])
        self.assertEqual(msg(L.flags_to_text, 99), PINNED["flags"])
        self.assertEqual(msg(L.AnchoredClock, None, None), PINNED["clock"])
        self.assertEqual(msg(L.Stream, 0), PINNED["stream"])
        self.assertEqual(msg(L.Stream(1).feed, [], None), PINNED["arrival"])
        self.assertEqual(msg(L.Stream(1).feed, 5, 1), PINNED["readings"])
        self.assertEqual(msg(L.DeviceClock, 0), PINNED["device"])
        self.assertEqual(msg(L.rows_per_part, 0), PINNED["part"])
        with self.assertRaises(L.LiveError) as caught:
            L.rows_per_part(1, 100, 0, max_bytes=99)
        self.assertEqual((caught.exception.code, str(caught.exception)), PINNED["part2"])
        self.assertEqual(msg(L.format_value, math.nan), PINNED["value"])
        self.assertEqual(msg(L.simulated_value, "x", 1, 1, 0, 0, 1), PINNED["wave"])
        self.assertEqual(msg(L.gap_from_row, []), PINNED["gap_invalid"])

    def test_the_sentences_of_a_bad_config_are_pinned_too(self):
        def problems(src):
            return list(L.parse_config(json.dumps({"sources": [src]})).problems)

        self.assertEqual(problems(base_source(id="Bad")), ["Source 1: 'id' must be 1 to 24 characters: lower-case letters, digits and underscores, starting with a letter."])
        self.assertEqual(problems(base_source(kind="x")), ["Source 1: 'kind' must be one of: simulated, tcp_lines, lsl, pupil_realtime, serial, ble."])
        self.assertEqual(problems(base_source(channels=[])), ["Source 1: 'channels' must be a list of 1 to 60 channels, each with a label."])
        self.assertEqual(problems(base_source(baud=1)), ["Source 1: The 'baud' setting must be a whole number from 300 to 4000000."])
        self.assertEqual(problems(base_source(port_name="x")), ["Source 1: The 'port_name' setting must be a serial port name such as COM3, or a device name that starts with /dev/."])
        self.assertEqual(problems({"id": "t", "kind": "tcp_lines", "host": "8.8.8.8", "port": 5, "channels": ["A"]}),
                         ["Source 1: The 'host' setting cannot be used. That address is not on this PC or its local network. GazeWake connects only to such addresses, so a device on the internet cannot be used."])
        self.assertEqual(problems(base_source(rate_hz=251, channels=[f"L{i}" for i in range(40)])),
                         ["Source 1: The rate times the number of channels is more than the 10,000 values per second GazeWake takes from one source. Lower 'rate_hz' or list fewer channels."])
        self.assertEqual(problems(base_source(channels=["time"])), ["Source 1: Channel 1: this label (with its unit) would be taken for the time column of a signals file. Choose another label."])
        self.assertEqual(problems(base_source(channels=["a (b)"])),
                         ["Source 1: Channel 1: the label ends with a bracket or a parenthesis, which a signals file would read as a unit. Put the unit in the 'unit' setting and take it out of the label."])
        self.assertEqual(problems(base_source(channels=["a", "A"])), ["Source 1: Channel 2: two channels have the same label."])
        self.assertEqual(problems(base_source(id="deadbeef")),
                         ["Source 1: this 'id' looks like an identifier of a person or a recording (a long run of letters a to f and digits). Choose a plain word."])


class Misc(unittest.TestCase):
    def test_default_stall_and_the_settings_that_the_rest_of_the_program_reads(self):
        self.assertEqual([L.default_stall_s(x) for x in (None, 200, 5, 1, 0.5, 0, True, "x")], [2.0, 2.0, 2.0, 10.0, 20.0, 2.0, 2.0, 2.0])
        self.assertEqual({k: getattr(L, k) for k in ("MAX_SOURCES", "MAX_CHANNELS", "LABEL_MAX", "UNIT_MAX", "ID_MAX", "STEM_MAX", "MAX_CONFIG_BYTES", "MAX_SAMPLE_RATE_HZ", "MAX_VALUES_PER_SECOND",
                                                      "MAX_TOTAL_VALUES_PER_SECOND", "LATE_WINDOW", "GAP_FACTOR", "POLL_MAX", "RING_SECONDS", "DISK_MIN_START_MB", "DISK_STOP_MB")},
                         {"MAX_SOURCES": 8, "MAX_CHANNELS": 60, "LABEL_MAX": 60, "UNIT_MAX": 20, "ID_MAX": 24, "STEM_MAX": 40, "MAX_CONFIG_BYTES": 65536, "MAX_SAMPLE_RATE_HZ": 1000,
                          "MAX_VALUES_PER_SECOND": 10000, "MAX_TOTAL_VALUES_PER_SECOND": 20000, "LATE_WINDOW": 256, "GAP_FACTOR": 2.5, "POLL_MAX": 2000, "RING_SECONDS": 120,
                          "DISK_MIN_START_MB": 500, "DISK_STOP_MB": 200})
        self.assertEqual((L.CONFIG_FILE, L.SEPARATORS), ("live.json", {"comma": ",", "semicolon": ";", "tab": "\t", "space": " "}))
        self.assertEqual(L.WAVES, ("sine", "square", "ramp", "constant"))
        self.assertEqual(L.TIME_BASES, ("arrival", "device_mapped", "remote_unix"))

    def test_every_public_name_exists_and_is_documented(self):
        for name in L.__all__:
            self.assertTrue(hasattr(L, name), name)
        doc = L.__doc__
        for name in ("Stream", "Ring", "AnchoredClock", "read_config", "check_private_host", "export_rows", "rows_per_part", "VERIFIED", "LiveError"):
            self.assertIn(name, doc)
        for cls in (L.Stream, L.Ring, L.AnchoredClock, L.DeviceClock, L.LiveError):
            self.assertTrue(cls.__doc__, cls)


if __name__ == "__main__":
    unittest.main(verbosity=1)
