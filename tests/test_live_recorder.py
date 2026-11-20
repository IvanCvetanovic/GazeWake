"""Tests of gazewake/live_recorder.py: the folder of a live session, the raw record, how it is flushed and forced to the disk, a crash at any byte, the list of sessions
('interrupted'), rebuild, the files for the viewer cut into parts that the importer reads whole, the low-disk stops, and the guarantee that nothing is written outside the live
folder. Synthetic data only: no real device, no real clock (the clock is a plain object that the test moves by hand: NO sleeps and NO absolute timing thresholds), no network,
nothing below the pilot folder.
Expectations are written out by hand (the arithmetic is in a comment) or built by the independent oracle of tests/live_oracle.py (csv_text writes the signals file the long way
round); a result is never judged by the code that made it. The signals files are judged by the importer itself (signals.parse_signals, under the same patched limits).
The central checks (chk_*) are run on the real module and then on MUTATED copies of its source (class Mutations; never the real file): each mutant must fail the check named for it,
and every check has a mutant.
The round trip through the viewer (Session.open, the shift, node and web/js/tracks.js) is in tests/test_live_roundtrip.py.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_live_recorder.py
Set GAZEWAKE_LIVE_BIG=1 to add the two sessions of real size (a million rows; 60 channels at the importer's own limit): about a minute.
"""
import ast
import contextlib
import errno
import json
import os
import re
import shutil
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
from gazewake import live as L, live_recorder as R, signals  # noqa: E402

SOURCE = (ROOT / "gazewake" / "live_recorder.py").read_text(encoding="utf-8")
NS, START, P = O.NS, O.START, O.PERIOD
MIB = 1024 * 1024
BIG = os.environ.get("GAZEWAKE_LIVE_BIG") == "1"


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers: a clock, a disk that keeps a log, made-up sources and samples
# ---------------------------------------------------------------------------------------------------------------------------------
class Clock:
    """The clock of the recording, moved by hand. now_ns() is the anchored PC time; drift_ns() what the wall clock says more."""

    def __init__(self, t=START):
        self.t, self.drift = t, 0

    def now_ns(self):
        return self.t

    def drift_ns(self):
        return self.drift


class _LoggedAppend:
    def __init__(self, inner, path, owner):
        self.inner, self.path, self.owner = inner, str(path), owner

    @property
    def size(self):
        return self.inner.size

    def write(self, data):
        o = self.owner
        o.log.append(("write", Path(self.path).name, len(data), o.clock.t))
        if o.fail_write is not None and o.fail_write(self.path):
            raise o.fail_write_error
        self.inner.write(data)

    def sync(self):
        o = self.owner
        o.log.append(("sync", Path(self.path).name, self.inner.size, o.clock.t))
        if o.sync_gate is not None:
            o.sync_gate()
        self.inner.sync()
        o.durable[self.path] = self.inner.size

    def close(self):
        self.inner.close()


class LoggedFiles(R.RealFiles):
    """The real disk (in a throw-away folder) with a log of every call, a free-space figure that the test sets, faults on demand, and the length of every file at its last fsync (for
    the image of a power cut)."""

    def __init__(self, clock, free=10 ** 12):
        self.clock, self.log, self.free = clock, [], free
        self.durable: dict[str, int] = {}
        self.fail_write = None                                              # a function path -> bool
        self.fail_write_error = OSError(errno.ENOSPC, "no space")
        self.fail_open_append = None                                        # a function path -> bool
        self.fail_replace = False
        self.sync_gate = None

    def ops(self, op, name=None):
        return [e for e in self.log if e[0] == op and (name is None or e[1] == name)]

    def makedirs(self, path):
        self.log.append(("makedirs", Path(path).name, 0, self.clock.t))
        super().makedirs(path)

    def mkdir(self, path):
        self.log.append(("mkdir", Path(path).name, 0, self.clock.t))
        super().mkdir(path)

    def open_append(self, path):
        if self.fail_open_append is not None and self.fail_open_append(str(path)):
            raise OSError(errno.EACCES, "no")
        self.log.append(("open", Path(path).name, 0, self.clock.t))
        return _LoggedAppend(super().open_append(path), path, self)

    def write_atomic(self, path, data):
        self.log.append(("atomic", Path(path).name, len(data), self.clock.t))
        super().write_atomic(path, data)

    def replace(self, src, dst):
        if self.fail_replace:
            raise OSError(errno.ENOSPC, "no space")
        self.log.append(("replace", Path(dst).name, 0, self.clock.t))
        super().replace(src, dst)

    def free_bytes(self, path):
        self.log.append(("free", "", 0, self.clock.t))
        return self.free if self.free is not None else super().free_bytes(path)


class Tripwire:
    """A disk that must never be touched."""

    def __getattr__(self, name):
        def boom(*a, **k):
            raise AssertionError(f"the disk was touched: {name}")
        return boom


EXTRA = {"simulated": {}, "tcp_lines": {"host": "127.0.0.1", "port": 9000}, "lsl": {"stream_name": "x"}, "pupil_realtime": {}, "serial": {"port_name": "COM3"},
         "ble": {"address": "AA:BB:CC:DD:EE:FF"}}


def source(sid="sine", kind="simulated", labels=("Sine",), unit="a.u.", rate=200):
    """A validated SourceConfig, made by the real live.json reader."""
    doc = {"version": 1, "sources": [{"id": sid, "kind": kind, "channels": [{"label": x, "unit": unit} for x in labels], **({"rate_hz": rate} if rate is not None else {}), **EXTRA[kind]}]}
    res = L.parse_config(json.dumps(doc))
    assert res.state == "ok", res.problems
    return res.sources[0]


def samples(count, n=1, first=0, base=START, period=P, flags=0):
    """Samples k = first .. first+count-1 at base + (k+1) x period; channel j holds float(k+1) x (j+1) (whole numbers, so that the text is easy to write down)."""
    out = []
    for k in range(first, first + count):
        t = base + (k + 1) * period
        out.append(L.Sample(t, tuple(float(k + 1) * (j + 1) for j in range(n)), flags, t))
    return out


def gap(kind, t0, t1, missing=1):
    return L.Gap(kind, t0, t1, missing, L.GAP_TEXT[kind])


def header(sources_or_labels=("Sine",), unit="a.u."):
    return ["timestamp [ns]"] + [f"{x} [{unit}]" for x in sources_or_labels]


def expected_csv(labels, rows, unit="a.u."):
    """The signals file the oracle writes (CRLF, repr of the floats)."""
    return O.csv_text(header(labels, unit), rows).encode("utf-8")


def rows_of(sample_list, n):
    return [(s.t_ns, s.values) for s in sample_list]


@contextlib.contextmanager
def temp_home(make=False):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        home = Path(d) / "home"                                              # does not exist yet: the first run
        if make:
            home.mkdir()
        yield home


class Rig:
    """A recorder on a real disk in a throw-away home folder, with the clock and the logging disk. Used as a context manager: the files are closed at the end."""

    def __init__(self, M=R, sources=None, label="", limits=None, free=10 ** 12, make_home=False, time_bases=None):
        self.M = M
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.home = Path(self._tmp.name) / "home"
        if make_home:
            self.home.mkdir()
        self.clock = Clock()
        self.files = LoggedFiles(self.clock, free)
        self.sources = sources or [source()]
        self.rec = M.Recorder.start(self.home, self.sources, label=label, clock=self.clock, files=self.files, limits=limits, time_bases=time_bases)
        self.dir = self.home / "live" / "sessions" / self.rec.id
        self.files.log.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.rec.abandon()
        self._tmp.cleanup()

    def at(self, seconds=0.0, ns=0):
        self.clock.t = START + int(round(seconds * NS)) + ns
        return self.clock.t

    def raw(self, sid=None):
        return self.dir / "streams" / f"{self.stem(sid or self.sources[0].id)}.raw.csv"

    def stem(self, sid):
        return next(s.stem for s in self.sources if s.id == sid)

    def raw_bytes(self, sid=None):
        return self.raw(sid).read_bytes()

    def gaps_bytes(self):
        return (self.dir / "gaps.csv").read_bytes()

    def signal_names(self):
        d = self.dir / "signals"
        return sorted(p.name for p in d.iterdir()) if d.exists() else []


def parse_file(path, name=None):
    return signals.parse_signals(Path(path), "UTC")


def lines_of(data: bytes):
    return data.split(b"\n")


def count_nan(sf, j=0):
    return [i for i, x in enumerate(sf[j].v) if x != x]


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks: each runs on the real module (must pass) and on mutated copies of the source (each mutant must fail one)
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_schedule(M):
    """Rows are written at the first call that is >= FLUSH_S after the last write, forced to the disk at >= SYNC_S after the last fsync; the summary every 5 s; the free space every 5 s."""
    with Rig(M) as r:
        file = r.stem("sine") + ".raw.csv"
        head = len(M.raw_header(1))
        lines = lambda: r.raw_bytes().count(b"\n")                                       # noqa: E731
        r.at(0.4)
        r.rec.append_samples("sine", samples(3))
        assert len(r.raw_bytes()) == head, "0.4 s: nothing is written yet"
        r.at(0.999999999)
        r.rec.append_samples("sine", samples(1, first=3))
        assert len(r.raw_bytes()) == head, "one nanosecond before the second: still nothing"
        r.at(1.0)
        r.rec.append_samples("sine", samples(1, first=4))
        assert lines() == 1 + 5, "at 1.000 s all five rows are written"
        assert [(e[1], e[3]) for e in r.files.ops("write")] == [(file, START + NS)], r.files.ops("write")
        r.at(1.999999999)
        r.rec.append_samples("sine", samples(1, first=5))
        assert lines() == 6, "a row added at 1.999999999 s waits"
        r.at(2.0)
        r.rec.tick()
        assert lines() == 7, "tick() alone writes what is due, with nothing new added"
        assert r.files.ops("sync") == [], "nothing was forced to the disk in the first two seconds"
        for t in (3.0, 4.0, 4.999999999):
            r.at(t)
            r.rec.append_samples("sine", samples(1, first=6))
        assert r.files.ops("sync") == [], "no fsync before the fifth second"
        r.at(5.0)
        r.rec.append_samples("sine", samples(1, first=7))
        syncs = r.files.ops("sync")
        assert [(e[1], e[3]) for e in syncs] == [(file, START + 5 * NS)], syncs
        assert syncs[0][2] == r.raw().stat().st_size, "the fsync covers everything that was written"
        # the summary and the check of the free space come at the fifth second as well, not before
        assert [e[3] for e in r.files.ops("atomic", "session.json")] == [START + 5 * NS], r.files.ops("atomic")
        assert [e[3] for e in r.files.ops("free")] == [START + 5 * NS], r.files.ops("free")
        r.rec.tick(START + 9 * NS + 999_999_999)
        assert len(r.files.ops("sync")) == 1 and len(r.files.ops("atomic")) == 1 and len(r.files.ops("free")) == 1, "the next fsync, summary and disk check come at 10 s"
        r.rec.tick(START + 10 * NS)
        assert len(r.files.ops("atomic")) == 2 and len(r.files.ops("free")) == 2
        assert len(r.files.ops("sync")) == 1, "there was nothing new to force to the disk: an idle recorder does not fsync"
        r.rec.append_samples("sine", samples(1, first=8), START + 10 * NS + 1)
        r.rec.tick(START + 11 * NS)
        assert len(r.files.ops("sync")) == 1
        r.rec.tick(START + 15 * NS)
        assert len(r.files.ops("sync")) == 2


def chk_early_write(M):
    """Rows that take WRITE_EARLY_BYTES of memory are written at once, without waiting for the second."""
    labels = tuple(f"C{i}" for i in range(1, 61))
    with Rig(M, [source(labels=labels, rate=100)]) as r:
        r.at(0.01)
        r.rec.append_samples("sine", samples(100, n=60))                                  # about 40 KB: they wait
        assert r.raw_bytes().count(b"\n") == 1
        r.rec.append_samples("sine", samples(700, n=60, first=100))                       # about 330 KB in all: more than WRITE_EARLY_BYTES, written at once
        assert r.raw_bytes().count(b"\n") == 1 + 800, "more than 256 KB are written at once"


def chk_lines(M):
    """A line is complete when it ends in a newline and every cell reads back; the cut tail is left out."""
    n = 2
    good = b"1,1700000000012000000,7,123456,1700000000010000000,repaired;nonfinite,,0.1"
    s = M.parse_raw_line(good, n)
    assert s == L.Sample(1700000000010000000, (None, 0.1), 9, 1700000000012000000, 7, 123456), s
    assert M.parse_raw_line(b"2,5,,,6,,1e-05,1e+16", n).values == (1e-05, 1e16)
    bad = [b"", b"1,2,3", good + b",1", good[:-4], b"x,1700000000012000000,,,1,,1,2", b"1,1,,,1,bogus,1,2", b"1,1,,,1,late;late,1,2", b"1,1,,,1,,nan,2", b"1,1,,,1,,inf,2",
           b"1,1,,,1,,1e999,2", b"1,1,,,1,,1.5.5,2", b"1,1,,,1,,1 ,2", b"1,1,,,1,,0x10,2", b"1,1,,,1,,1,\xc3\xa4", b"1,-1,,,1,,1,2x", b"1,1,,,1.5,,1,2", b"-1,1,,,1,,1,2",
           b"1,1,a,,1,,1,2", b"1,1,,b,1,,1,2", b"1,1,,,1,,1,2" + b"9" * 9000, b"1,1,,,99999999999999999999,,1,2"]
    for line in bad:
        assert M.parse_raw_line(line, n) is None, line[:60]
    import io
    head = M.raw_header(n)
    body = good + b"\n"
    for cut in range(len(body) + 1):                          # the file is cut at every byte of the last line
        data = head + body + body[:cut]
        st = {}
        got = list(M.read_raw(io.BytesIO(data), n, st))
        expect = 2 if cut == len(body) else 1
        assert len(got) == expect, (cut, len(got))
        assert st["cut"] == (0 < cut < len(body)), (cut, st)
        assert st["damaged"] == 0 and st["header_ok"], (cut, st)
    for cut in range(len(head) + 1):                          # ... and inside the header: nothing is read
        st = {}
        got = list(M.read_raw(io.BytesIO(head[:cut]), n, st))
        assert got == [] and st["header_ok"] == (cut == len(head)), cut
    st = {}
    got = list(M.read_raw(io.BytesIO(head + body + b"garbage\n" + body + b"\x00" * 40), n, st))
    assert len(got) == 2 and st["damaged"] == 1 and st["cut"] is True, st
    assert list(M.read_raw(io.BytesIO(b"seq,other\n" + body), n)) == []


def chk_gaps_csv(M):
    """gaps.csv: csv quoting (the sentences hold commas), every kind reads back, a torn or foreign line is left out."""
    import io
    gs = [gap(k, 100 + i, 200 + i, None if i == 0 else i) for i, k in enumerate(L.GAP_KINDS)]
    blob = M.gap_lines("w", gs)
    text = blob.decode("utf-8")
    assert text.count("\n") == 5 and all(line.startswith("w,") for line in text.splitlines())
    assert '"The source\'s own counter started again from a low number, so the source may have been restarted."' in text, "a sentence with a comma is quoted"
    head = (",".join(L.GAP_COLUMNS) + "\n").encode("ascii")
    st = {}
    got = M.read_gaps(io.BytesIO(head + blob), ["w", "v"], st)
    assert got == {"w": gs, "v": []} and st["lines"] == 5 and st["damaged"] == 0, (got, st)
    for cut in range(len(blob)):                             # cut inside any line: only whole lines come back
        got = M.read_gaps(io.BytesIO(head + blob[:cut]), ["w"])
        assert got["w"] == gs[:blob[:cut].count(b"\n")], cut
    other = M.gap_lines("zz", gs[:1])
    st = {}
    got = M.read_gaps(io.BytesIO(head + other + blob), ["w"], st)
    assert got == {"w": gs} and st["damaged"] == 1, st


def run_session(M, sample_list, gap_list=(), n=1, limits=None, labels=None, finish=True, rate=200):
    """A Rig that has recorded and stopped (the caller closes it): returns (rig, summary)."""
    if labels is None:
        labels = ("Sine",) if n == 1 else tuple(f"C{i}" for i in range(1, n + 1))
    r = Rig(M, [source(labels=labels, rate=rate)], limits=limits)
    r.rec.append_samples("sine", sample_list)
    r.rec.append_gaps("sine", list(gap_list))
    summary = r.rec.stop("user")
    return r, summary


@contextlib.contextmanager
def patched_limits(rows=None, cells=None, size=None):
    with contextlib.ExitStack() as st:
        for name, v in (("MAX_ROWS", rows), ("MAX_CELLS", cells), ("MAX_BYTES", size)):
            if v is not None:
                st.enter_context(mock.patch.object(signals, name, v))
        yield


def read_parts(r):
    out = []
    for name in r.signal_names():
        sf = parse_file(r.dir / "signals" / name)
        out.append((name, sf))
    return out


def chk_parts_rows(M):
    lim = M.PartLimits(max_rows=10, max_cells=10 ** 9, max_bytes=10 ** 9)
    with patched_limits(rows=10):
        for count, expected in ((10, [10]), (11, [10, 1]), (25, [10, 10, 5])):
            r, s = run_session(M, samples(count), limits=lim)
            with r:
                parts = read_parts(r)
                assert [sf.rows for _, sf in parts] == expected, (count, [sf.rows for _, sf in parts])
                assert all(sf.notes == [] for _, sf in parts)
                names = [n for n, _ in parts]
                assert names == (["simulated_sine.csv"] if len(expected) == 1 else [f"simulated_sine_p{k:03d}.csv" for k in range(1, len(expected) + 1)]), names


def chk_parts_cells(M):
    lim = M.PartLimits(max_rows=10 ** 9, max_cells=12, max_bytes=10 ** 9)               # 3 channels: 4 rows per part
    with patched_limits(cells=12):
        for count, expected in ((4, [4]), (5, [4, 1]), (8, [4, 4]), (9, [4, 4, 1])):
            r, s = run_session(M, samples(count, n=3), limits=lim, n=3)
            with r:
                parts = read_parts(r)
                assert [sf.rows for _, sf in parts] == expected, (count, [sf.rows for _, sf in parts])
                assert all(sf.notes == [] for _, sf in parts)


def chk_parts_bytes(M):
    # one channel 'Sine [a.u.]': header "timestamp [ns],Sine [a.u.]\r\n" = 14 + 1 + 11 + 2 = 28 bytes; a row "1700000000005000000,1.0\r\n" = 19 + 1 + 3 + 2 = 25 bytes (values 1.0 .. 9.0)
    head, row = 28, 25
    assert len(b"timestamp [ns],Sine [a.u.]\r\n") == head and len(b"1700000000005000000,1.0\r\n") == row
    lim = M.PartLimits(max_rows=10 ** 9, max_cells=10 ** 9, max_bytes=head + 4 * row)       # exactly four rows fit
    with patched_limits(size=head + 4 * row):
        for count, expected in ((4, [4]), (5, [4, 1]), (8, [4, 4]), (9, [4, 4, 1])):
            r, s = run_session(M, samples(count), limits=lim)
            with r:
                parts = read_parts(r)
                assert [sf.rows for _, sf in parts] == expected, (count, [sf.rows for _, sf in parts])
                assert all(sf.notes == [] for _, sf in parts)
                assert max((r.dir / "signals" / n).stat().st_size for n, _ in parts) <= head + 4 * row
                if count >= 4:
                    assert (r.dir / "signals" / parts[0][0]).stat().st_size == head + 4 * row, "the first part is exactly at the limit"
    with patched_limits(size=head + 4 * row - 1):                                           # the control: the same limit minus one byte refuses a part of four rows
        r, s = run_session(M, samples(4), limits=M.PartLimits(max_rows=10 ** 9, max_cells=10 ** 9, max_bytes=head + 4 * row))
        with r:
            try:
                parse_file(r.dir / "signals" / "simulated_sine.csv")
            except signals.SignalError:
                pass
            else:
                raise AssertionError("a file one byte over the importer's limit was read: the control shows nothing")


def chk_gap_row_edges(M):
    """A gap row is written only between two rows of values of ONE part; a gap on the cut stays in gaps.csv; a trailing gap has no row."""
    ss = samples(12)
    g = gap("time_gap", ss[5].t_ns, ss[6].t_ns)
    # data rows 0..5, a gap, data rows 6..11. A part counts its gap row as a row. cap 6 and 7: the pair (gap row, row 6) does not fit after six rows, so the part is cut and the gap
    # row dropped; cap 8: 6 + gap + row 6 = 8 rows, then row 7 does not fit (8 + 1 > 8): [8, 5]; cap 12: 12 rows, the last row alone in a second part; cap 13: all in one.
    for cap, want_parts, want_gap_row in ((6, [6, 6], False), (7, [6, 6], False), (8, [8, 5], True), (12, [12, 1], True), (13, [13], True)):
        lim = M.PartLimits(max_rows=cap, max_cells=10 ** 9, max_bytes=10 ** 9)
        with patched_limits(rows=cap):
            r, s = run_session(M, ss, [g], limits=lim)
            with r:
                parts = read_parts(r)
                got = [sf.rows for _, sf in parts]
                assert got == want_parts, (cap, got)
                assert all(sf.notes == [] for _, sf in parts), [sf.notes for _, sf in parts]
                holes = [count_nan(sf) for _, sf in parts]
                assert (sum(len(h) for h in holes) == 1) == want_gap_row, (cap, holes)
                for (_, sf), h in zip(parts, holes):
                    assert 0 not in h and sf.rows - 1 not in h, "no part begins or ends with a gap row"
                assert b"time_gap" in r.gaps_bytes(), "the gap is in gaps.csv whatever happens to its row"
                assert s["streams"][0]["gaps"] == 1
    # a gap at the very end (a connection lost at the end of the session) has no row: nothing follows it
    r, s = run_session(M, ss, [gap("disconnect", ss[-1].t_ns, ss[-1].t_ns + NS)])
    with r:
        (name, sf), = read_parts(r)
        assert sf.rows == 12 and count_nan(sf) == [], "the file ends with the last row of values"


def chk_empty_channel(M):
    """A channel with no number in a part is named in the notes (the importer would leave it out with a note of its own)."""
    ss = [L.Sample(s.t_ns, (s.values[0], None), 8, s.arrival_ns) for s in samples(5)]
    r, s = run_session(M, ss, n=2, labels=("A", "B"))
    with r:
        (name, sf), = read_parts(r)
        assert [t.label for t in sf] == ["A"] and any("has no numbers" in x for x in sf.notes), sf.notes
        assert s["streams"][0]["notes"] == ["Channel 2 had no numbers in the file, so the viewer leaves it out."], s["streams"][0]["notes"]
    lim = M.PartLimits(max_rows=3, max_cells=10 ** 9, max_bytes=10 ** 9)
    ss = samples(5, n=2)
    ss = ss[:3] + [L.Sample(x.t_ns, (x.values[0], None), 8, x.arrival_ns) for x in ss[3:]]
    with patched_limits(rows=3):
        r, s = run_session(M, ss, n=2, labels=("A", "B"), limits=lim)
        with r:
            assert s["streams"][0]["notes"] == ["Channel 2 had no numbers in the file simulated_sine_p002.csv, so the viewer leaves it out."], s["streams"][0]["notes"]


def chk_stale_parts(M):
    """An export replaces the earlier one of the same source (no part left over, nothing of another name removed)."""
    lim = M.PartLimits(max_rows=2, max_cells=10 ** 9, max_bytes=10 ** 9)
    r, s = run_session(M, samples(5), limits=lim)
    with r:
        d = r.dir / "signals"
        assert r.signal_names() == ["simulated_sine_p001.csv", "simulated_sine_p002.csv", "simulated_sine_p003.csv"]
        for other in ("simulated_sinex.csv", "simulated_sine_p1.csv", "simulated_sine_p001.csv.bak", "notes.txt", "simulated_sin.csv", "simulated_sine_x.csv"):
            (d / other).write_bytes(b"keep")
        M.rebuild(r.home, r.rec.id, files=r.files)                                       # default limits: one part
        names = r.signal_names()
        assert "simulated_sine.csv" in names, names
        assert not [n for n in names if re.fullmatch(r"simulated_sine_p[0-9]{3}\.csv", n)], f"parts of the earlier export are left over: {names}"
        assert all((d / n).read_bytes() == b"keep" for n in ("simulated_sinex.csv", "simulated_sine_p1.csv", "simulated_sine_p001.csv.bak", "notes.txt", "simulated_sin.csv", "simulated_sine_x.csv"))


def chk_ids(M):
    for bad in ("", "..", "../x", "20261116-101500/..", "20261116-1015", "20261116-101500\n", "20261116-101500 ", "\uff12\uff10\uff12\uff16\uff11\uff11\uff11\uff16-101500", "\u0662\u0660\u0662\u0666\u0661\u0661\u0661\u0666-\u0661\u0660\u0661\u0665\u0660\u0660", "20261116-101500-1", "20261116-101500-100",
                "20261116-101500-0", "20261116-101500-2-3", "x", None, 5, b"20261116-101500", "20261116-101500\x00", "C:\\x", "20261116_101500", "\ud800", "20261116-10150\ud800"):
        try:
            M.check_session_id(bad)
        except M.RecorderError as e:
            assert (e.code, e.status) == ("bad_session_id", 400), (bad, e.code)
        else:
            raise AssertionError(f"accepted: {bad!r}")
    for good in ("20261116-101500", "20261116-101500-2", "20261116-101500-9", "20261116-101500-10", "20261116-101500-99"):
        assert M.check_session_id(good) == good


def chk_listing(M):
    """'recording' only for the session of a recorder in this program; any other whose summary says so is 'interrupted'; maybe_running while the heartbeat is at most 30 s old."""
    with Rig(M) as live_one:
        live_one.at(1.0)
        live_one.rec.append_samples("sine", samples(3))
        live_one.rec.tick(START + 5 * NS)                                                 # a heartbeat at 5 s
        sid = live_one.rec.id
        home = live_one.home
        got = M.list_sessions(home, owned=[sid], now_ns=START + 6 * NS, files=live_one.files)
        assert [(e["id"], e["state"], e["maybe_running"]) for e in got] == [(sid, "recording", False)], got
        for now, running in ((START + 5 * NS + 30 * NS - 1_000_000, True), (START + 5 * NS + 30 * NS, True), (START + 5 * NS + 30 * NS + 1, False), (START + 5 * NS, True)):
            e = M.list_sessions(home, now_ns=now, files=live_one.files)[0]
            assert (e["state"], e["maybe_running"]) == ("interrupted", running), (now - START - 5 * NS, e["state"], e["maybe_running"])
        assert M.list_sessions(home, now_ns=None, files=live_one.files)[0]["maybe_running"] is False
        assert M.session_summary(home, sid, owned=[sid], files=live_one.files)["state"] == "recording"
        assert M.session_summary(home, sid, files=live_one.files)["state"] == "interrupted"
        live_one.rec.stop("user")
        e = M.list_sessions(home, now_ns=START + 7 * NS, files=live_one.files)[0]
        assert (e["state"], e["maybe_running"]) == ("closed", False), e["state"]


def chk_active(M):
    with Rig(M) as r:
        r.rec.append_samples("sine", samples(3))
        r.rec.tick(START + 2 * NS)
        before = (r.dir / "session.json").read_bytes()
        try:
            M.rebuild(r.home, r.rec.id, owned=[r.rec.id], files=r.files)
        except M.RecorderError as e:
            assert (e.code, e.status) == ("session_active", 409)
        else:
            raise AssertionError("a session that is being recorded was rebuilt")
        assert (r.dir / "session.json").read_bytes() == before and r.signal_names() == []


def chk_disk(M):
    # before the start: 500 MB
    for free, ok in ((500 * MIB - 1, False), (500 * MIB, True), (499 * MIB, False), (10 ** 12, True)):
        with temp_home() as home:
            clock = Clock()
            files = LoggedFiles(clock, free)
            try:
                rec = M.Recorder.start(home, [source()], clock=clock, files=files)
            except M.RecorderError as e:
                assert not ok and (e.code, e.status) == ("disk_low", 412), (free, e.code)
                assert str(e) == L.disk_problem(free), str(e)
                assert not home.exists(), "a recording that did not start leaves no folder"
            else:
                rec.abandon()
                assert ok, free
    # while recording: 200 MB, looked at every 5 s
    for free, halts in ((200 * MIB - 1, True), (200 * MIB, False), (150 * MIB, True)):
        with Rig(M) as r:
            r.files.free = free
            r.at(4.999999999)
            r.rec.append_samples("sine", samples(2))
            assert r.rec.state == "recording", "the free space is looked at every five seconds, not before"
            r.rec.tick(START + 5 * NS)
            assert (r.rec.state == "halted") == halts, (free, r.rec.state)
            if halts:
                assert r.rec.problem == L.disk_problem(free, recording=True), r.rec.problem
                assert r.rec.append_samples("sine", samples(1, first=2)) is False
                assert r.rec.status()["rows_not_saved"] == 1
                assert r.raw_bytes().count(b"\n") == 1 + 2, "what waited was written before the recording stopped itself"
                s = r.rec.stop("user")
                assert (s["stopped_reason"], s["stopped_text"], s["state"]) == ("disk_low", L.disk_problem(free, recording=True), "closed"), s["stopped_reason"]
            else:
                assert r.rec.problem is None and r.rec.append_samples("sine", samples(1, first=2)) is True


def chk_containment(M):
    """Everything the recorder writes, moves or removes lies below <home>/live; reading and listing create nothing."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as world:
        world = Path(world)
        (world / "other.txt").write_text("x")
        home = world / "home"
        live = home / "live"
        clock = Clock()
        files = LoggedFiles(clock)
        assert M.list_sessions(home, files=files) == [] and not home.exists(), "listing creates nothing"
        failure = None
        rec = None
        with watching() as events:
            try:
                rec = M.Recorder.start(home, [source(), source("belt", "serial", ("Heart rate",), "bpm", 10)], label="P07", clock=clock, files=files, limits=M.PartLimits(max_rows=3))
                for k in range(1, 12):
                    clock.t = START + k * NS
                    rec.append_samples("sine", samples(2, first=2 * k))
                    rec.append_samples("belt", samples(1, first=k))
                    rec.append_gaps("belt", [gap("time_gap", START + k, START + k + 5)])
                    rec.tick()
                summary = rec.stop("user")
                M.rebuild(home, rec.id, files=files, limits=M.PartLimits(max_rows=5))
                M.list_sessions(home, files=files)
                M.signal_files(home, rec.id, files=files)
            except Exception as e:                                                  # noqa: BLE001 - what the watch saw is judged first, then this is raised
                failure = e
            finally:
                if rec is not None:
                    rec.abandon()
        problems = containment_problems(events, live)
        assert problems == [], problems
        if failure is not None:
            raise failure
        assert len(events) > 50, "the watch saw the writes"
        assert (world / "other.txt").read_text() == "x"
        assert sorted(p.name for p in world.iterdir()) == ["home", "other.txt"]
        assert sorted(p.name for p in home.iterdir()) == ["live"]
        assert sorted(p.name for p in live.iterdir()) == ["sessions"]
        assert summary["state"] == "closed"


def chk_stems(M):
    """File names: 'simulated_<id>' for made-up data, 'untested_<kind>_<id>' for every real kind, within 40 characters, worked out again from kind and id."""
    cases = [("sine", "simulated", "simulated_sine"), ("lab_lines", "tcp_lines", "untested_tcp_lines_lab_lines"), ("belt", "serial", "untested_serial_belt"),
             ("stream_a", "lsl", "untested_lsl_stream_a"), ("eye", "pupil_realtime", "untested_pupil_realtime_eye"), ("hr", "ble", "untested_ble_hr")]
    for sid, kind, stem in cases:
        with Rig(M, [source(sid, kind)]) as r:
            r.rec.append_samples(sid, samples(3))
            s = r.rec.stop("user")
            assert r.signal_names() == [stem + ".csv"] and (r.dir / "streams" / f"{stem}.raw.csv").exists(), (kind, r.signal_names())
            assert s["streams"][0]["stem"] == stem and len(stem) <= 40
            assert parse_file(r.dir / "signals" / f"{stem}.csv").stem == stem
    long_id = "ghijklmnopqrstuv"[:L.max_id_length("tcp_lines")]                       # the longest id that is allowed, with the ending of a part (no run of hex digits: that would look like an identifier)
    assert len(long_id) == 16
    with Rig(M, [source(long_id, "tcp_lines")], limits=M.PartLimits(max_rows=1)) as r:
        r.rec.append_samples(long_id, samples(3))
        r.rec.stop("user")
        assert r.signal_names() == [f"untested_tcp_lines_{long_id}_p00{k}.csv" for k in (1, 2, 3)] and all(len(n) - 4 <= 40 for n in r.signal_names()), r.signal_names()
    cfg = source("sine")._replace(id="x/../y")                                         # an id that did not come from live.json
    with temp_home() as home:
        try:
            M.Recorder.start(home, [cfg], clock=Clock(), files=Tripwire())
        except M.RecorderError as e:
            assert e.code == "source_invalid"
        else:
            raise AssertionError("an id with a path in it was accepted")
    cfg = source("sine", "tcp_lines")._replace(id="ghijklmnopqrstuvwxyz")                  # 20 characters: its stem would fit, the ending of a part would not
    with temp_home() as home:
        try:
            M.Recorder.start(home, [cfg], clock=Clock(), files=Tripwire())
        except M.RecorderError as e:
            assert e.code == "source_invalid"
        else:
            raise AssertionError("an id that is too long for its kind was accepted")
    a, b = source("a"), source("a_p001")
    with temp_home() as home:
        try:
            M.Recorder.start(home, [a, b], clock=Clock(), files=Tripwire())
        except M.RecorderError as e:
            assert (e.code, e.status) == ("name_clash", 400), e.code
        else:
            raise AssertionError("two sources whose file names could be the same were accepted")


def chk_label(M):
    for bad in ("x" * 61, "a\nb", "a\x00b", "\ud800", "a\u2028b", 5, None, b"x", ["x"]):
        with temp_home() as home:
            try:
                M.Recorder.start(home, [source()], label=bad, clock=Clock(), files=Tripwire())
            except M.RecorderError as e:
                assert (e.code, e.status) == ("bad_label", 400), (bad, e.code)
            else:
                raise AssertionError(f"accepted: {bad!r}")
    for good in ("", "P07", "x" * 60, "Pr\u00f6be 07", "a b"):
        with Rig(M, label=good) as r:
            assert r.rec.summary()["label"] == good


def chk_summary_checked(M):
    """A summary file of another session, or one that is not what the recorder writes, is 'damaged' (still listed), and rebuild refuses it."""
    with Rig(M) as r:
        r.rec.append_samples("sine", samples(3))
        r.rec.stop("user")
        good = (r.dir / "session.json").read_bytes()
        doc = json.loads(good)
        variants = {"other id": {**doc, "id": "20990101-000000"}, "bad kind": {**doc, "streams": [{**doc["streams"][0], "kind": "../x"}]},
                    "bad id": {**doc, "streams": [{**doc["streams"][0], "id": "x/../../y"}]}, "bad state": {**doc, "state": "weird"}, "no streams": {**doc, "streams": []},
                    "bad label": {**doc, "label": "a\nb"}, "bad channel": {**doc, "streams": [{**doc["streams"][0], "channels": [{"id": "c1", "label": "=x", "unit": ""}]}]}}
        for name, bad in variants.items():
            (r.dir / "session.json").write_text(json.dumps(bad), encoding="utf-8")
            e = M.list_sessions(r.home, files=r.files)[0]
            assert e["state"] == "damaged" and e["id"] == r.rec.id, (name, e["state"])
            try:
                M.rebuild(r.home, r.rec.id, files=r.files)
            except M.RecorderError as err:
                assert (err.code, err.status) == ("session_damaged", 409), (name, err.code)
            else:
                raise AssertionError(name)
        (r.dir / "session.json").write_bytes(good)
        assert M.list_sessions(r.home, files=r.files)[0]["state"] == "closed"


def chk_new_run(M):
    """A source that is started again inside a recording: the hole between the runs is a 'disconnect' gap (the stream cannot see it: the hub makes a new one for every start)."""
    first = samples(5)
    for rate, missing in ((200, 995), (None, None)):
        with Rig(M, [source("belt", "tcp_lines", rate=rate)]) as r:
            r.rec.new_run("belt")                                                       # no row before: no gap
            r.rec.append_samples("belt", first, START + NS)
            assert r.rec.status()["streams"]["belt"]["gaps"] == 0
            r.rec.new_run("belt")
            r.rec.append_samples("belt", samples(5, first=1000), START + NS)             # the next row is 996 periods after the last one (5 ms)
            r.rec.append_samples("belt", samples(5, first=2000), START + NS)             # the flag is used up
            s = r.rec.stop("user")
            st = s["streams"][0]
            assert (st["gaps"], st["gap_kinds"], st["missing"]) == (1, {"disconnect": 1}, missing or 0), st
            rows = [(x.t_ns, x.values) for x in first] + [(first[-1].t_ns + 1, None)] + [(x.t_ns, x.values) for x in samples(5, first=1000) + samples(5, first=2000)]
            assert (r.dir / "signals" / "untested_tcp_lines_belt.csv").read_bytes() == expected_csv(("Sine",), rows)
            text = r.gaps_bytes().decode("utf-8").split("\n")[1]
            expect = f"belt,disconnect,{first[-1].t_ns},{samples(1, first=1000)[0].t_ns},{'' if missing is None else missing},The connection to the source was lost; no values arrived in between."
            assert text == expect, text
    with Rig(M) as r:                                                                   # a row that is not later than the last one: no gap (and no broken line)
        r.rec.append_samples("sine", samples(5), START + NS)
        r.rec.new_run("sine")
        r.rec.append_samples("sine", [L.Sample(samples(5)[-1].t_ns, (9.0,), 0, 0)], START + NS)
        assert r.rec.status()["streams"]["sine"]["gaps"] == 0
        try:
            r.rec.new_run("nope")
        except M.RecorderError as e:
            assert e.code == "unknown_stream"
        else:
            raise AssertionError("an unknown source")


def chk_pump_flag(M):
    """With pump_on_append=False an append never touches the disk; tick() does what is due."""
    for flag in (True, False):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        try:
            clock = Clock()
            files = LoggedFiles(clock)
            rec = M.Recorder.start(Path(tmp.name) / "home", [source()], clock=clock, files=files, pump_on_append=flag)
            try:
                files.log.clear()
                clock.t = START + 10 * NS
                rec.append_samples("sine", samples(3))
                rec.append_gaps("sine", [gap("time_gap", 1, 2)])
                disk_ops = [e for e in files.log if e[0] in ("write", "sync", "atomic", "free")]
                if flag:
                    assert [e[0] for e in disk_ops].count("write") >= 1, disk_ops
                else:
                    assert disk_ops == [], disk_ops
                    assert rec.status()["bytes_waiting"] > 100
                    rec.tick()
                    assert [e[0] for e in files.log if e[0] == "write"] == ["write", "write"], files.log
                    assert rec.status()["bytes_waiting"] == 0
            finally:
                rec.abandon()
        finally:
            tmp.cleanup()


def chk_temp_files(M):
    """A rebuild removes the temporary files of a summary that was being written when the program stopped, and nothing else of that kind."""
    r, s = run_session(M, samples(3))
    with r:
        (r.dir / "session.json.ab12_cd.tmp").write_bytes(b"x")
        (r.dir / "other.tmp").write_bytes(b"x")
        (r.dir / "session.json.bak").write_bytes(b"x")
        M.rebuild(r.home, r.rec.id, files=r.files)
        names = sorted(p.name for p in r.dir.iterdir() if p.is_file())
        assert names == ["gaps.csv", "other.tmp", "session.json", "session.json.bak"], names


def make_junction(link: Path, target: Path) -> bool:
    """A Windows junction (what a sync program or a tool may leave) from `link` to `target`; False when this system cannot make one."""
    import subprocess
    if os.name != "nt":
        return False
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    return r.returncode == 0 and link.exists()


def chk_junction(M):
    """A junction (or a link) that has the name of a session is not a session: not listed, not summarised, not rebuilt, no files given out."""
    with Rig(M) as r:
        r.rec.append_samples("sine", samples(3))
        r.rec.stop("user")
        link = r.home / "live" / "sessions" / "20991231-235959"
        if not make_junction(link, r.dir):
            raise unittest.SkipTest("this system cannot make a junction: the check of links is NOT run")
        try:
            assert [e["id"] for e in M.list_sessions(r.home, files=r.files)] == [r.rec.id], [e["id"] for e in M.list_sessions(r.home)]
            for call in (M.session_summary, M.rebuild):
                try:
                    call(r.home, link.name)
                except M.RecorderError as e:
                    assert (e.code, e.status) == ("unknown_session", 400), e.code
                else:
                    raise AssertionError("a junction was taken for a session")
            assert M.signal_files(r.home, link.name) == [] and len(M.signal_files(r.home, r.rec.id)) == 1
            assert (r.dir / "signals" / "simulated_sine.csv").exists()
        finally:
            os.rmdir(link)                                                              # removes the junction, not the folder it leads to


CENTRAL = {"schedule": chk_schedule, "early_write": chk_early_write, "lines": chk_lines, "gaps_csv": chk_gaps_csv, "parts_rows": chk_parts_rows, "parts_cells": chk_parts_cells,
           "parts_bytes": chk_parts_bytes, "gap_row_edges": chk_gap_row_edges, "empty_channel": chk_empty_channel, "stale_parts": chk_stale_parts, "ids": chk_ids,
           "listing": chk_listing, "active": chk_active, "disk": chk_disk, "containment": chk_containment, "stems": chk_stems, "label": chk_label,
           "summary_checked": chk_summary_checked, "new_run": chk_new_run, "pump_flag": chk_pump_flag, "temp_files": chk_temp_files,
           "junction": chk_junction}


# ---------------------------------------------------------------------------------------------------------------------------------
# the watch on the file system: what the program writes, moves or removes, seen by Python itself (independent of the recorder's own shim)
# ---------------------------------------------------------------------------------------------------------------------------------
_WATCH = {"on": False, "events": []}


def _hook(event, args):
    if not _WATCH["on"]:
        return
    ev = _WATCH["events"]
    try:
        if event == "open":
            path, mode, flags = args
            if not isinstance(path, (str, bytes, os.PathLike)):
                return
            writes = any(c in mode for c in "wax+") if isinstance(mode, str) else bool(isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC))
            if writes:
                ev.append(("write", os.fsdecode(path)))
        elif event == "os.mkdir":
            ev.append(("mkdir", os.fsdecode(args[0])))
        elif event == "os.rename":
            ev.append(("rename-from", os.fsdecode(args[0])))
            ev.append(("rename-to", os.fsdecode(args[1])))
        elif event in ("os.remove", "os.rmdir"):
            ev.append(("remove", os.fsdecode(args[0])))
    except (TypeError, ValueError):
        ev.append(("odd", repr(args)))


sys.addaudithook(_hook)


@contextlib.contextmanager
def watching():
    _WATCH["events"] = []
    _WATCH["on"] = True
    try:
        yield _WATCH["events"]
    finally:
        _WATCH["on"] = False


def containment_problems(events, live_dir):
    """Every event that is not below live_dir. A folder may be made on the way to live_dir (the home folder on a first run): it is an ancestor of live_dir or lies inside it."""
    live = os.path.normcase(os.path.abspath(live_dir))
    out = []
    for kind, path in events:
        p = os.path.normcase(os.path.abspath(path))
        inside = p == live or p.startswith(live + os.sep)
        ancestor = live.startswith(p + os.sep)
        if kind == "mkdir":
            ok = inside or ancestor
        else:
            ok = inside
        if not ok:
            out.append((kind, path))
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# mutants
# ---------------------------------------------------------------------------------------------------------------------------------
MUTATIONS = [
    ("schedule", "FLUSH_S = 1 ", "FLUSH_S = 2 "),
    ("schedule", "SYNC_S = 5 ", "SYNC_S = 10 "),
    ("schedule", "if now - self._t_flush >= FLUSH_S * NS", "if now - self._t_flush > FLUSH_S * NS"),
    ("schedule", "if now - self._t_sync >= SYNC_S * NS:", "if now - self._t_sync > SYNC_S * NS:"),
    ("schedule", "if now - self._t_beat >= HEARTBEAT_S * NS:", "if now - self._t_beat > HEARTBEAT_S * NS:"),
    ("schedule", "if now - self._t_disk >= DISK_CHECK_S * NS:", "if now - self._t_disk > DISK_CHECK_S * NS:"),
    ("schedule", "            if out.unsynced:\n                out.handle.sync()\n                out.unsynced = False", "            if True:\n                out.handle.sync()\n                out.unsynced = False"),
    ("early_write", " or self._pending_total() >= WRITE_EARLY_BYTES:", " or False:"),
    ("lines", "        self.cut = bool(buf) or skipping", "        self.cut = False\n        if buf and not skipping:\n            yield buf"),
    ("lines", "    if len(cells) != len(RAW_COLUMNS) + n_channels:\n        return None", "    if False:\n        return None"),
    ("lines", "        if x - x != 0.0:                                    # inf or nan\n            return None", "        if False:\n            return None"),
    ("lines", "    except live.LiveError:\n        return None\n    values = []", "    except live.LiveError:\n        f = 0\n    values = []"),
    ("lines", "if len(c) > 32 or not _FLOAT.fullmatch(c):", "if len(c) > 32:"),
    ("gaps_csv", "        w.writerow(live.gap_row(stream_id, g))", "        buf.write(\",\".join(live.gap_row(stream_id, g)) + \"\\n\")"),
    ("gaps_csv", "            if row[0] not in known:\n                raise ValueError(\"stream\")", "            if False:\n                raise ValueError(\"stream\")"),
    ("parts_rows", "max_rows=limits.max_rows, max_cells=limits.max_cells, max_bytes=limits.max_bytes)\n    except live.LiveError", "max_rows=10 ** 15, max_cells=limits.max_cells, max_bytes=limits.max_bytes)\n    except live.LiveError"),
    ("parts_rows", "or cur.rows + (2 if pending_gap is not None else 1) > cap or", "or cur.rows + (2 if pending_gap is not None else 1) >= cap or"),
    ("parts_cells", "max_rows=limits.max_rows, max_cells=limits.max_cells, max_bytes=limits.max_bytes)\n    except live.LiveError", "max_rows=limits.max_rows, max_cells=10 ** 15, max_bytes=limits.max_bytes)\n    except live.LiveError"),
    ("parts_bytes", " or cur.bytes + extra + len(line) > limits.max_bytes:", " or False:"),
    ("parts_bytes", " or cur.bytes + extra + len(line) > limits.max_bytes:", " or cur.bytes + extra + len(line) >= limits.max_bytes:"),
    ("parts_bytes", "    self.bytes = len(header)\n", "    self.bytes = 0\n"),
    ("gap_row_edges", "                parts.append(cur)\n                pending_gap = None\n", "                parts.append(cur)\n"),
    ("gap_row_edges", "        if cur is not None:\n            cur.close()\n    except BaseException:", "        if cur is not None:\n            if pending_gap is not None:\n                cur.add(pending_gap, None)\n            cur.close()\n    except BaseException:"),
    ("gap_row_edges", "or cur.rows + (2 if pending_gap is not None else 1) > cap or", "or cur.rows + 1 > cap or"),
    ("empty_channel", "            for j, v in enumerate(values):\n                if v is not None:\n                    self.has_number[j] = True", "            for j, v in enumerate(values):\n                self.has_number[j] = True"),
    ("stale_parts", "    _remove_old(files, signals_dir, spec.stem, keep=())     # the parts of an earlier export of this source go first, so that none is left over", "    pass"),
    ("stale_parts", 're.escape(stem) + r"(?:_p[0-9]{3})?\\.csv"', 're.escape(stem) + r".*\\.csv"'),
    ("ids", '_SESSION_ID = re.compile(r"[0-9]{8}-[0-9]{6}(?:-(?:[2-9]|[1-9][0-9]))?")', '_SESSION_ID = re.compile(r".*")'),
    ("ids", '_SESSION_ID = re.compile(r"[0-9]{8}-[0-9]{6}(?:-(?:[2-9]|[1-9][0-9]))?")', '_SESSION_ID = re.compile(r"\\d{8}-\\d{6}(?:-(?:[2-9]|[1-9][0-9]))?")'),
    ("ids", '_SESSION_ID = re.compile(r"[0-9]{8}-[0-9]{6}(?:-(?:[2-9]|[1-9][0-9]))?")', '_SESSION_ID = re.compile(r"[0-9]{8}-[0-9]{6}(?:-[0-9]+)?")'),
    ("ids", "    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):", "    if not isinstance(session_id, str) or not _SESSION_ID.match(session_id):"),
    ("listing", "abs(now_ns - beat) <= RUNNING_S * NS)", "abs(now_ns - beat) < RUNNING_S * NS)"),
    ("listing", "abs(now_ns - beat) <= RUNNING_S * NS)", "abs(now_ns - beat) <= RUNNING_S * NS * 2)"),
    ("listing", '    state = "recording" if owned and on_disk == "recording" else "interrupted" if on_disk == "recording" else "closed"', '    state = "recording" if on_disk == "recording" else "closed"'),
    ("listing", '    state = "recording" if owned and on_disk == "recording" else "interrupted" if on_disk == "recording" else "closed"', '    state = "recording" if (owned or maybe) and on_disk == "recording" else "interrupted" if on_disk == "recording" else "closed"'),
    ("active", '    if sid in set(owned):\n        raise RecorderError("session_active", TEXT_ACTIVE, 409)', "    if False:\n        raise RecorderError(\"session_active\", TEXT_ACTIVE, 409)"),
    ("disk", "problem = live.disk_problem(free, recording=False)", "problem = live.disk_problem(free, recording=True)"),
    ("disk", "problem = live.disk_problem(free, recording=True)\n        if problem:\n            self._halt", "problem = live.disk_problem(free, recording=False)\n        if problem:\n            self._halt"),
    ("disk", "        if problem:\n            self._halt(\"disk_low\", problem, now)", "        if problem and False:\n            self._halt(\"disk_low\", problem, now)"),
    ("containment", "self._files.write_atomic(self._dir / MANIFEST, _dumps(self._doc()))", "self._files.write_atomic(self._dir.parent.parent.parent / MANIFEST, _dumps(self._doc()))"),
    ("containment", "        files.replace(p.path, signals_dir / (name + \".csv\"))", "        files.replace(p.path, session_dir.parent.parent.parent / (name + \".csv\"))"),
    ("containment", "    files.makedirs(signals_dir)\n", "    files.makedirs(signals_dir.parent.parent.parent / 'x')\n    files.makedirs(signals_dir)\n"),
    ("stems", "    stem = live.stem_for(kind, sid)\n    if len(stem)", "    stem = sid\n    if len(stem)"),
    ("stems", "or re.fullmatch(re.escape(a.stem) + r\"_p[0-9]{3}\", b.stem)", ""),
    ("stems", "or len(sid) > live.max_id_length(kind):", ":"),
    ("label", "        value.encode(\"utf-8\")                               # a lone surrogate cannot be written to a file", "        pass"),
    ("label", "or len(value) > max_chars or _CONTROL.search(value):", "or len(value) > max_chars + 1 or _CONTROL.search(value):"),
    ("summary_checked", '    if not isinstance(doc, dict) or doc.get("version") != FORMAT_VERSION or doc.get("id") != session_id or', '    if not isinstance(doc, dict) or doc.get("version") != FORMAT_VERSION or'),
    ("summary_checked", "    if kind not in live.KINDS or not isinstance(sid, str) or not _ID.fullmatch(sid) or len(sid) > live.max_id_length(kind):", "    if kind not in live.KINDS:"),
    ("junction", '                    if getattr(st, "st_file_attributes", 0) & _REPARSE or stat.S_ISLNK(st.st_mode):', "                    if False:"),
    ("junction", "        if sid not in files.list_dirs(sessions):", "        if False:"),
    ("new_run", "            if st.new_run and not lines:\n", "            if False:\n"),
    ("new_run", "        if last is None or first_t <= last:\n            return None", "        if last is None:\n            return None"),
    ("new_run", "        missing = live.missing_values(first_t - last, live.period_ns(st.spec.rate_hz))", "        missing = live.missing_values(first_t - last, live.period_ns(st.spec.rate_hz)) + 1"),
    ("new_run", "        if lines:\n            st.new_run = False\n", "        if lines:\n"),
    ("new_run", 'return live.Gap("disconnect", last, first_t, missing, live.GAP_TEXT["disconnect"])', 'return live.Gap("stall", last, first_t, missing, live.GAP_TEXT["stall"])'),
    ("pump_flag", "            kept = self._accepting and self._add_gaps(st, batch)\n        if self._pump_on_append:", "            kept = self._accepting and self._add_gaps(st, batch)\n        if True:"),
    ("pump_flag", "                    self._not_saved_total += len(batch)\n        if self._pump_on_append:", "                    self._not_saved_total += len(batch)\n        if True:"),
    ("temp_files", 're.fullmatch(r"session\\.json\\.[A-Za-z0-9_]+\\.tmp", name)', 're.fullmatch(r".*\\.tmp", name)'),
    ("temp_files", "    _clean_summary_temp(files, session_dir)\n", "    pass\n"),
]


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:80]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.live_recorder_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module                                        # a NamedTuple looks its module up by name
    try:
        exec(compile(SOURCE.replace(needle, replacement), "live_recorder_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


class Mutations(unittest.TestCase):
    """The checks are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                try:
                    fn(R)
                except unittest.SkipTest as e:
                    print(f"NOTE: the check {name!r} was not run: {e}", file=sys.stderr)
                    self.skipTest(str(e))

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL), {name for name, _, _ in MUTATIONS} - set(CENTRAL))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]!r}"):
                mutant = load_mutant(needle, replacement)
                with self.assertRaises(Exception, msg=f"the check {name!r} did not notice the change {replacement[:80]!r}") as cm:
                    CENTRAL[name](mutant)
                if isinstance(cm.exception, unittest.SkipTest):
                    self.skipTest(f"the check {name!r} could not run here: {cm.exception}")

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CENTRAL) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")


# ---------------------------------------------------------------------------------------------------------------------------------
# the files, byte for byte
# ---------------------------------------------------------------------------------------------------------------------------------
GAP_RESTART = L.Gap("restart", 100, 200, None, L.GAP_TEXT["restart"])
GAP_SEQ = L.Gap("seq_gap", 300, 400, 5, L.GAP_TEXT["seq_gap"])


class RawFormat(unittest.TestCase):
    A = L.Sample(1700000000005000000, (1.5, -2.0), 0, 1700000000005000000)
    B = L.Sample(1700000000010000000, (None, 0.1), 9, 1700000000012000000, 7, 123456)
    C = L.Sample(1700000000015000001, (1e-05, 1e16), 4, 1700000000015000000)

    def test_the_raw_file_the_gaps_file_and_the_signals_file_have_exactly_these_bytes(self):
        with Rig(sources=[source(labels=("A", "B"))]) as r:
            r.rec.append_samples("sine", [self.A, self.B, self.C], START + NS)
            r.rec.append_gaps("sine", [GAP_RESTART, GAP_SEQ], START + 2 * NS)                 # a second after the write of the rows: the gaps go out now
            self.assertEqual(r.raw_bytes(), (
                "seq,arrival_ns,device_seq,device_t_ns,t_ns,flags,c1,c2\n"
                "0,1700000000005000000,,,1700000000005000000,,1.5,-2.0\n"
                "1,1700000000012000000,7,123456,1700000000010000000,repaired;nonfinite,,0.1\n"
                "2,1700000000015000000,,,1700000000015000001,late,1e-05,1e+16\n").encode("ascii"))
            self.assertEqual(r.gaps_bytes().decode("utf-8"), (
                "stream,kind,t_start_ns,t_end_ns,missing_estimate,note\n"
                "sine,restart,100,200,,\"The source's own counter started again from a low number, so the source may have been restarted.\"\n"
                "sine,seq_gap,300,400,5,Some numbered values did not arrive: the source's own counter skipped.\n"))
            summary = r.rec.stop("user")
            # the late row stays in the raw record and is left out of the file; the two gaps lie before the first row (no row of values is on both sides): no gap row
            self.assertEqual((r.dir / "signals" / "simulated_sine.csv").read_bytes(),
                             expected_csv(("A", "B"), [(1700000000005000000, (1.5, -2.0)), (1700000000010000000, (None, 0.1))]))
            st = summary["streams"][0]
            self.assertEqual((st["rows"], st["exported_rows"], st["duplicates"], st["late"], st["gaps"], st["missing"], st["parts"], st["notes"]), (3, 2, 0, 1, 2, 5, 1, []))
            self.assertEqual((st["first_ms"], st["last_ms"]), (1700000000005, 1700000000010))
            sf = parse_file(r.dir / "signals" / "simulated_sine.csv")
            self.assertEqual((sf.rows, sf.notes), (2, []))

    def test_a_gap_between_two_rows_is_one_row_with_a_time_and_empty_cells(self):
        ss = samples(4, n=2)
        g = gap("time_gap", ss[1].t_ns, ss[2].t_ns)
        r, summary = run_session(R, ss, [g], n=2, labels=("A", "B"))
        with r:
            self.assertEqual((r.dir / "signals" / "simulated_sine.csv").read_bytes(),
                             expected_csv(("A", "B"), [(ss[0].t_ns, ss[0].values), (ss[1].t_ns, ss[1].values), (ss[1].t_ns + 1, None), (ss[2].t_ns, ss[2].values), (ss[3].t_ns, ss[3].values)]))
            self.assertEqual((summary["streams"][0]["exported_rows"], summary["streams"][0]["gap_kinds"]), (5, {"time_gap": 1}))

    def test_every_kind_of_gap_reads_back_and_a_flag_text_and_a_number_text_are_the_viewers(self):
        chk_gaps_csv(R)
        for flags in range(16):
            s = L.Sample(1, (0.5, None), flags, 1)
            self.assertEqual(R.parse_raw_line(R.raw_line(3, s)[:-1], 2), s)
        for x in (0.1, 1e-05, 1e16, -0.0, 123456789.12345679, 5e-324, 1.7976931348623157e308, 100.0):
            s = L.Sample(1, (x,), 0, 1)
            self.assertEqual(R.parse_raw_line(R.raw_line(0, s)[:-1], 1).values, (x,), "a value reads back as the same double")
        line = R.raw_line(0, L.Sample(1, (float("nan"),), 0, 1))
        self.assertEqual(line, b"0,1,,,1,,\n", "a value that is not a number is an empty cell")


class Lines(unittest.TestCase):
    def test_a_line_is_complete_when_it_ends_in_a_newline_and_reads_back(self):
        chk_lines(R)

    def test_an_overlong_line_is_one_damaged_line_and_reading_goes_on(self):
        import io
        n = 1
        good = b"0,1,,,2,,1.5\n"
        data = R.raw_header(n) + good + b"1" * (R.MAX_LINE_BYTES + 5) + b"\n" + good + b"1" * 50_000 + b"\n" + good + b"5" * 20_000
        st = {}
        got = list(R.read_raw(io.BytesIO(data), n, st))
        self.assertEqual((len(got), st["damaged"], st["cut"]), (3, 2, True))


# ---------------------------------------------------------------------------------------------------------------------------------
# a crash at any byte
# ---------------------------------------------------------------------------------------------------------------------------------
def image_of(rig, dest: Path) -> Path:
    """A copy of the live folder as the disk holds it now (the recorder's files stay open: what a crash would leave). Returns the home folder of the copy."""
    home = dest / "home"
    shutil.copytree(rig.home / "live", home / "live")
    return home


class CrashImages(unittest.TestCase):
    def test_a_copy_taken_while_recording_holds_what_was_written_and_nothing_else(self):
        with Rig() as r, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            r.at(0.4)
            r.rec.append_samples("sine", samples(10))
            r.at(1.0)
            r.rec.append_samples("sine", samples(10, first=10))                            # flush at 1.0: 20 rows are on the disk
            r.at(1.6)
            r.rec.append_samples("sine", samples(10, first=20))                            # 10 more wait in memory
            home = image_of(r, Path(d) / "a")
            (entry,) = R.list_sessions(home, now_ns=START + 100 * NS)
            self.assertEqual(entry["state"], "interrupted", "no recorder of this program owns it")
            s = R.rebuild(home, entry["id"], now_ns=START + 100 * NS)
            self.assertEqual((s["state"], s["streams"][0]["rows"]), ("closed", 20))
            r.at(2.0)
            r.rec.tick()                                                                    # one second after the last write: the 10 rows go out
            home = image_of(r, Path(d) / "b")
            self.assertEqual(R.rebuild(home, r.rec.id)["streams"][0]["rows"], 30)

    def test_a_power_cut_keeps_what_was_forced_to_the_disk_and_a_closed_window_what_was_written(self):
        # ten rows every half second from 0.5 s to 6.0 s (12 batches, rows 0 .. 119). Writes at 1, 2, 3, 4, 5 and 6 s; the first fsync at 5.0 s covers the batches up to 5.0 s: 100 rows.
        with Rig() as r, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            for k in range(1, 13):
                r.at(k * 0.5)
                r.rec.append_samples("sine", samples(10, first=10 * (k - 1)))
            self.assertEqual([(e[1], e[3]) for e in r.files.ops("sync")], [("simulated_sine.raw.csv", START + 5 * NS)])
            self.assertEqual(r.raw_bytes().count(b"\n"), 1 + 120, "everything up to the write at 6.0 s is in the file")
            home = image_of(r, Path(d) / "process")
            self.assertEqual(R.rebuild(home, r.rec.id)["streams"][0]["rows"], 120, "a closed window loses nothing here: the last write was at 6.0 s")
            home = image_of(r, Path(d) / "power")
            raw = home / "live" / "sessions" / r.rec.id / "streams" / "simulated_sine.raw.csv"
            durable = r.files.durable[str(r.raw())]
            with open(raw, "r+b") as f:
                f.truncate(durable)
            self.assertEqual(R.rebuild(home, r.rec.id)["streams"][0]["rows"], 100, "a power cut keeps what the fsync at 5.0 s forced to the disk")

    def test_the_file_cut_at_every_byte_gives_exactly_the_complete_lines(self):
        ss = samples(6, n=2)
        g = gap("time_gap", ss[2].t_ns, ss[3].t_ns)                                           # a gap between row 2 and row 3
        with Rig(sources=[source(labels=("A", "B"))]) as r, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            r.at(1.0)
            r.rec.append_samples("sine", ss)
            r.rec.append_gaps("sine", [g])
            r.at(2.0)
            r.rec.tick()                                                                    # one second after the write: the gap line goes out too
            whole = r.raw_bytes()
            self.assertEqual(whole.count(b"\n"), 7)
            home = image_of(r, Path(d))
            session = home / "live" / "sessions" / r.rec.id
            raw = session / "streams" / "simulated_sine.raw.csv"
            manifest = (session / "session.json").read_bytes()
            for cut in range(len(whole) + 1):
                raw.write_bytes(whole[:cut])
                (session / "session.json").write_bytes(manifest)
                k = max(0, whole[:cut].count(b"\n") - 1)                                       # complete lines after the header line
                (entry,) = R.list_sessions(home, now_ns=START + 100 * NS)
                self.assertEqual(entry["state"], "interrupted", cut)
                s = R.rebuild(home, r.rec.id)
                self.assertEqual(s["streams"][0]["rows"], k, cut)
                rows = [(x.t_ns, x.values) for x in ss[:k]]
                if k >= 4:                                                                        # row 3 is there: the gap row sits between row 2 and row 3
                    rows.insert(3, (ss[2].t_ns + 1, None))
                out = session / "signals" / "simulated_sine.csv"
                if k:
                    self.assertEqual(out.read_bytes(), expected_csv(("A", "B"), rows), cut)
                else:
                    self.assertFalse(out.exists(), cut)
                    self.assertIn(R.NOTE_NO_VALUES if cut >= len(R.raw_header(2)) else R.NOTE_RAW_UNREADABLE, s["streams"][0]["notes"], cut)
                if 0 < cut < len(whole) and not whole[:cut].endswith(b"\n") and cut >= len(R.raw_header(2)):
                    self.assertIn(R.NOTE_CUT, s["streams"][0]["notes"], cut)
                self.assertEqual((s["state"], s["stopped_reason"], s["recovered"]), ("closed", "interrupted", True))

    def test_zeros_at_the_end_a_damaged_line_in_the_middle_and_a_torn_gaps_file(self):
        ss = samples(6)
        with Rig() as r, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            r.at(1.0)
            r.rec.append_samples("sine", ss)
            r.rec.append_gaps("sine", [gap("time_gap", ss[1].t_ns, ss[2].t_ns), gap("time_gap", ss[3].t_ns, ss[4].t_ns)])
            r.at(2.0)
            r.rec.tick()
            home = image_of(r, Path(d))
            session = home / "live" / "sessions" / r.rec.id
            raw, gaps = session / "streams" / "simulated_sine.raw.csv", session / "gaps.csv"
            good_raw, good_gaps = raw.read_bytes(), gaps.read_bytes()
            raw.write_bytes(good_raw + b"\x00" * 64)                                           # what a power cut may leave on a disk
            s = R.rebuild(home, r.rec.id)
            self.assertEqual((s["streams"][0]["rows"], s["streams"][0]["notes"]), (6, [R.NOTE_CUT]))
            lines = good_raw.split(b"\n")
            lines[3] = lines[3].replace(b",3.0", b",3.x")                                       # the row of the value 3.0 is damaged
            raw.write_bytes(b"\n".join(lines))
            s = R.rebuild(home, r.rec.id)
            self.assertEqual((s["streams"][0]["rows"], s["streams"][0]["notes"]), (5, ["1 line of the raw record could not be read and was left out."]))
            # rows 0, 1, 3, 4, 5 are left. The gap after row 1 (to row 2) and the gap after row 3 (to row 4) each keep their row: it sits after the row where the gap starts
            r1, r3 = ss[1].t_ns + 1, ss[3].t_ns + 1
            rows = [(ss[0].t_ns, ss[0].values), (ss[1].t_ns, ss[1].values), (r1, None), (ss[3].t_ns, ss[3].values), (r3, None), (ss[4].t_ns, ss[4].values), (ss[5].t_ns, ss[5].values)]
            self.assertEqual((session / "signals" / "simulated_sine.csv").read_bytes(), expected_csv(("Sine",), rows))
            raw.write_bytes(good_raw)
            gaps.write_bytes(good_gaps[:-7])                                                    # the last line of the gaps file is cut
            s = R.rebuild(home, r.rec.id)
            self.assertEqual((s["streams"][0]["gaps"], s["notes"]), (1, ["The last line of the list of gaps was cut off and left out."]))
            gaps.write_bytes(good_gaps + b"junk\n")
            s = R.rebuild(home, r.rec.id)
            self.assertEqual((s["streams"][0]["gaps"], s["notes"]), (2, ["1 line of the list of gaps could not be read and was left out."]))
            gaps.write_bytes(b"")
            s = R.rebuild(home, r.rec.id)
            self.assertEqual((s["streams"][0]["gaps"], s["notes"]), (0, ["The list of gaps could not be read, so the gaps are not marked in the files for the viewer."]))
            gaps.unlink()
            s = R.rebuild(home, r.rec.id)
            self.assertEqual((s["streams"][0]["gaps"], s["notes"]), (0, ["The list of gaps could not be read, so the gaps are not marked in the files for the viewer."]))

    def test_a_session_that_was_never_stopped_is_listed_interrupted_and_rebuild_closes_it(self):
        with Rig() as r:
            ss = samples(40)
            r.at(2.0)
            r.rec.append_samples("sine", ss)
            r.rec.tick()
            sid = r.rec.id
            r.rec.abandon()                                                                     # the program is gone
            (e,) = R.list_sessions(r.home, now_ns=START + 500 * NS)
            self.assertEqual((e["id"], e["state"], e["stopped_reason"], e["stopped_text"], e["signals_state"], e["maybe_running"]), (sid, "interrupted", None, None, "none", False))
            self.assertEqual(R.signal_files(r.home, sid), [])
            s = R.rebuild(r.home, sid, now_ns=START + 500 * NS)
            self.assertEqual((s["state"], s["stopped_reason"], s["recovered"], s["rebuilds"], s["signals_state"]), ("closed", "interrupted", True, 1, "ready"))
            self.assertEqual(s["stopped_text"], "The recording was cut off, for example by a power cut or a closed window. GazeWake rebuilt the files from the lines that were saved.")
            self.assertEqual((s["streams"][0]["rows"], s["ended_ms"]), (40, ss[-1].t_ns // 1_000_000))
            files = R.signal_files(r.home, sid)
            self.assertEqual([p.name for p in files], ["simulated_sine.csv"])
            first = files[0].read_bytes()
            self.assertEqual(first, expected_csv(("Sine",), rows_of(ss, 1)))
            s2 = R.rebuild(r.home, sid)
            self.assertEqual((s2["rebuilds"], s2["recovered"], s2["stopped_reason"]), (2, True, "interrupted"))
            self.assertEqual(files[0].read_bytes(), first, "a second rebuild gives the same bytes")
            self.assertEqual(R.list_sessions(r.home)[0]["state"], "closed")

    def test_stop_and_rebuild_make_the_same_files(self):
        ss = samples(30, n=2)
        g = gap("seq_gap", ss[10].t_ns, ss[11].t_ns)
        r, s = run_session(R, ss, [g], n=2, labels=("A", "B"), limits=R.PartLimits(max_rows=8))
        with r:
            before = {n: (r.dir / "signals" / n).read_bytes() for n in r.signal_names()}
            self.assertEqual(len(before), 4)
            r2 = R.rebuild(r.home, r.rec.id, limits=R.PartLimits(max_rows=8))
            self.assertEqual({n: (r.dir / "signals" / n).read_bytes() for n in r.signal_names()}, before)
            self.assertEqual(r2["streams"][0]["parts"], 4)
            self.assertEqual((r2["state"], r2["stopped_reason"], r2["recovered"], r2["rebuilds"]), ("closed", "user", False, 1), "a clean session stays what it was")
            total = sum(parse_file(r.dir / "signals" / n).rows for n in before)
            self.assertEqual(total, 31, "30 rows and the gap row (the cut of the parts fell elsewhere)")


# ---------------------------------------------------------------------------------------------------------------------------------
# the Stream and the recorder together: the fault plan of tests/live_oracle.py
# ---------------------------------------------------------------------------------------------------------------------------------
class FaultPlan(unittest.TestCase):
    def run_plan(self, counter):
        events = O.fault_plan_events(counter=counter)
        truth = O.fault_plan_truth(counter=counter)
        r = Rig(sources=[source("belt", "serial", ("A", "B"), "a.u.", 200)])
        stream = L.Stream(2, rate_hz=200, stall_s=2.0)
        for ev in events:
            if ev[0] == "batch":
                out = stream.feed([L.Reading(v, seq) for v, seq in ev[2]], ev[1])
                r.clock.t = ev[1]
                r.rec.append_samples("belt", out, ev[1])
                r.rec.append_gaps("belt", stream.take_gaps(), ev[1])
            elif ev[0] == "lost":
                stream.lost(ev[1])
            else:
                stream.resumed(ev[1])
        summary = r.rec.stop("user", streams={"belt": stream}, end_ns=O.tick_time(O.N_PLAN) + 1)
        return r, summary, truth

    def test_the_recorded_session_is_what_the_plan_says_through_the_importer(self):
        for counter in (True, False):
            r, summary, truth = self.run_plan(counter)
            with r:
                st = summary["streams"][0]
                self.assertEqual((st["rows"], st["duplicates"], st["late"], st["gaps"], st["missing"]), (truth["raw_rows"], truth["duplicates"], truth["late"], len(truth["gaps"]), truth["missing_total"]))
                self.assertEqual(st["exported_rows"], truth["export_rows"])
                kinds = {}
                for g in truth["gaps"]:
                    kinds[g[0]] = kinds.get(g[0], 0) + 1
                self.assertEqual(st["gap_kinds"], kinds)
                sf = parse_file(r.dir / "signals" / "untested_serial_belt.csv")
                self.assertEqual(sf.notes, [])
                self.assertEqual(sf.rows, truth["export_rows"])
                b = [x for x in sf[1].v if x == x]                                             # channel B is -n for every row that arrived (a gap row has none)
                self.assertEqual(sorted(-v for v in b), sorted(float(n) for n in truth["present"]))
                self.assertEqual(len(count_nan(sf, 1)), len(truth["gaps"]), "channel B is empty only at the gap rows")
                self.assertEqual(len(count_nan(sf, 0)), len(truth["gaps"]) + truth["nonfinite_cells"], "channel A is also empty where the value was not a number")
                self.assertEqual(r.raw_bytes().count(b"\n"), 1 + truth["raw_rows"])
                self.assertEqual(r.gaps_bytes().count(b"\n"), 1 + len(truth["gaps"]))
                times = list(sf.t_ns)
                self.assertTrue(all(b > a for a, b in zip(times, times[1:])))

    def test_a_connection_lost_at_the_end_is_a_gap_without_a_row(self):
        r = Rig(sources=[source("belt", "serial", ("A",), "a.u.", 200)])
        with r:
            stream = L.Stream(1, rate_hz=200, stall_s=2.0)
            for k in range(1, 11):
                r.rec.append_samples("belt", stream.feed([L.Reading((float(k),), k)], START + k * P), START + k * P)
            stream.lost(START + 11 * P)
            summary = r.rec.stop("user", streams={"belt": stream}, end_ns=START + 5 * NS)
            self.assertEqual(summary["streams"][0]["gap_kinds"], {"disconnect": 1})
            self.assertEqual(summary["streams"][0]["gaps"], 1)
            self.assertEqual(r.gaps_bytes().count(b"\n"), 2)
            sf = parse_file(r.dir / "signals" / "untested_serial_belt.csv")
            self.assertEqual((sf.rows, count_nan(sf)), (10, []))
            # finish() twice must not make the gap twice: the recorder stops once
            self.assertEqual(r.rec.stop("user", streams={"belt": stream})["streams"][0]["gaps"], 1)


# ---------------------------------------------------------------------------------------------------------------------------------
# starting, naming, refusing
# ---------------------------------------------------------------------------------------------------------------------------------
class Starting(unittest.TestCase):
    def test_a_first_run_makes_the_folders_and_looking_creates_nothing(self):
        with temp_home() as home:
            files = LoggedFiles(Clock())
            self.assertEqual(R.list_sessions(home, files=files), [])
            self.assertEqual(R.list_sessions(home, owned=["20260101-000000"], now_ns=START), [])
            for call in (lambda: R.session_summary(home, "20260101-000000"), lambda: R.rebuild(home, "20260101-000000")):
                with self.assertRaises(R.RecorderError) as cm:
                    call()
                self.assertEqual((cm.exception.code, cm.exception.status, str(cm.exception)), ("unknown_session", 400, "GazeWake has no live session like that. Choose one from the list."))
            self.assertEqual(R.signal_files(home, "20260101-000000"), [])
            self.assertFalse(home.exists(), "nothing was made by looking")
            with Rig() as r:
                self.assertTrue((r.home / "live" / "sessions" / r.rec.id / "session.json").is_file())
                self.assertTrue(r.home.is_dir())

    def test_two_starts_in_the_same_second_get_different_folders_that_say_nothing_about_the_person(self):
        with temp_home() as home:
            clock = Clock()
            recs = [R.Recorder.start(home, [source()], label="P07 walk", clock=clock) for _ in range(3)]
            try:
                self.assertEqual([r.id for r in recs], ["20231114-221320", "20231114-221320-2", "20231114-221320-3"])
                self.assertEqual(R.session_id_for(START), "20231114-221320")
                walk = [p.name for p in (home / "live").rglob("*")]
                self.assertFalse([n for n in walk if "P07" in n or "walk" in n], walk)
                self.assertEqual([e["label"] for e in R.list_sessions(home, owned=[r.id for r in recs])], ["P07 walk"] * 3)
                self.assertEqual([e["id"] for e in R.list_sessions(home)], ["20231114-221320-3", "20231114-221320-2", "20231114-221320"], "newest first")
                self.assertEqual([r.owned_ids for r in recs], [(r.id,) for r in recs])
            finally:
                for r in recs:
                    r.abandon()
            self.assertEqual(recs[0].owned_ids, ())

    def test_the_hundredth_start_in_one_second_finds_no_name_and_leaves_nothing_behind(self):
        with temp_home() as home:
            sessions = home / "live" / "sessions"
            sid = R.session_id_for(START)
            names = [sid] + [f"{sid}-{n}" for n in range(2, 99)]                              # 98 names are taken: the 99th is free
            for name in names:
                (sessions / name).mkdir(parents=True)
            rec = R.Recorder.start(home, [source()], clock=Clock())
            self.assertEqual(rec.id, f"{sid}-99")
            rec.abandon()
            before = sorted(p.name for p in sessions.iterdir())
            with self.assertRaises(R.RecorderError) as cm:
                R.Recorder.start(home, [source()], clock=Clock())
            self.assertEqual((cm.exception.code, cm.exception.status), ("not_saved", 500))
            self.assertEqual(sorted(p.name for p in sessions.iterdir()), before)

    def test_a_start_that_fails_part_way_leaves_nothing_and_says_so(self):
        for name, setup in (("gaps file", lambda f: setattr(f, "fail_open_append", lambda p: p.endswith("gaps.csv"))),
                            ("raw file", lambda f: setattr(f, "fail_open_append", lambda p: p.endswith(".raw.csv"))),
                            ("summary", lambda f: setattr(f, "write_atomic", mock.Mock(side_effect=OSError(errno.ENOSPC, "x")))),
                            ("write of the header", lambda f: (setattr(f, "fail_write", lambda p: True), setattr(f, "fail_write_error", OSError(errno.EIO, "x"))))):
            with temp_home() as home:
                files = LoggedFiles(Clock())
                setup(files)
                with self.assertRaises(R.RecorderError, msg=name) as cm:
                    R.Recorder.start(home, [source(), source("belt", "serial")], clock=files.clock, files=files)
                self.assertEqual((cm.exception.code, cm.exception.status, str(cm.exception)), ("not_saved", 500, R.TEXT_NOT_SAVED), name)
                self.assertEqual(list((home / "live" / "sessions").iterdir()), [], f"the folder of a start that failed is removed ({name})")

    def test_a_home_that_is_a_file_and_a_home_that_cannot_be_used(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            home = Path(d) / "home"
            home.write_text("not a folder", encoding="utf-8")
            with self.assertRaises(R.RecorderError) as cm:
                R.Recorder.start(home, [source()], clock=Clock())
            self.assertEqual((cm.exception.code, cm.exception.status), ("not_saved", 500))
            self.assertEqual(home.read_text(encoding="utf-8"), "not a folder")
        # a network folder: nothing is asked of the disk at all (the Tripwire fails the test on any call); the name is a made-up host
        for home in (r"\\made-up-host-for-test\share\gw", "//made-up-host-for-test/share/gw", r"\\?\UNC\made-up-host-for-test\share\gw", ROOT / "not-made-by-a-test"):
            for call in (lambda h=home: R.Recorder.start(h, [source()], clock=Clock(), files=Tripwire()), lambda h=home: R.live_folder(h)):
                with self.assertRaises(R.RecorderError) as cm:
                    call()
                self.assertEqual((cm.exception.code, cm.exception.status, str(cm.exception)), ("folder_invalid", 412, R.TEXT_FOLDER), str(home))
            for call in (lambda h=home: R.list_sessions(h, files=Tripwire()), lambda h=home: R.rebuild(h, "20260101-000000", files=Tripwire()),
                         lambda h=home: R.signal_files(h, "20260101-000000", files=Tripwire())):
                with self.assertRaises(R.RecorderError) as cm:
                    call()
                self.assertEqual(cm.exception.code, "folder_invalid", str(home))
        self.assertFalse((ROOT / "not-made-by-a-test").exists())

    def test_sources_the_label_the_clock_and_the_limits_are_checked_before_anything_is_made(self):
        s = source()
        cases = [([], "no_sources"), (None, "source_invalid"), ([s, s], "duplicate_source"), ([object()], "source_invalid"), ([s._replace(kind="csv_tail")], "source_invalid"),
                 ([s._replace(channels=())], "source_invalid"), ([s._replace(channels=(L.Channel("c2", "A", ""),))], "source_invalid"),
                 ([s._replace(channels=(L.Channel("c1", "time", ""),))], "source_invalid"), ([s._replace(channels=(L.Channel("c1", "=A", ""),))], "source_invalid"),
                 ([s._replace(channels=(L.Channel("c1", "A,B", ""),))], "source_invalid"), ([s._replace(channels=(L.Channel("c1", "A [x]", ""),))], "source_invalid"),
                 ([s._replace(channels=(L.Channel("c1", "A", "a;b"),))], "source_invalid"), ([s._replace(channels=(L.Channel("c1", "A", "u"), L.Channel("c2", "a", "u")))], "source_invalid"),
                 ([s._replace(label="")], "source_invalid"), ([s._replace(label="x" * 61)], "source_invalid"), ([s._replace(rate_hz=0.0)], "source_invalid"),
                 ([s._replace(rate_hz=1001.0)], "source_invalid"), ([s._replace(rate_hz="fast")], "source_invalid"),
                 ([source(f"s{i}") for i in range(L.MAX_SOURCES + 1)], "too_many_sources")]
        for sources, code in cases:
            with temp_home() as home:
                with self.assertRaises(R.RecorderError, msg=str(code)) as cm:
                    R.Recorder.start(home, sources, clock=Clock(), files=Tripwire())
                self.assertEqual((cm.exception.code, cm.exception.status), (code, 400), code)
        with temp_home() as home:
            for bad in (object(), None, types.SimpleNamespace(now_ns=lambda: START)):
                with self.assertRaises(R.RecorderError) as cm:
                    R.Recorder.start(home, [s], clock=bad, files=Tripwire())
                self.assertEqual((cm.exception.code, str(cm.exception)), ("clock_invalid", "The clock of the recording is not usable."))
            for t in (1.5, "1", None, -1, True, 1 << 63):
                with self.assertRaises(R.RecorderError) as cm:
                    R.Recorder.start(home, [s], clock=types.SimpleNamespace(now_ns=lambda t=t: t, drift_ns=lambda: 0), files=Tripwire())
                self.assertEqual(cm.exception.code, "clock_invalid", t)
            for bad in (R.PartLimits(0, 1, 1), R.PartLimits(1, 1, True), (1, 2, 3), "x", R.PartLimits(1.5, 1, 1)):
                with self.assertRaises(R.RecorderError) as cm:
                    R.Recorder.start(home, [s], clock=Clock(), files=Tripwire(), limits=bad)
                self.assertEqual((cm.exception.code, cm.exception.status), ("limits_invalid", 400))
            for ok in (R.PartLimits(1, 1, 1 << 40), None):
                R.Recorder.start(home, [s], clock=Clock(), limits=ok).abandon()
        with Rig() as r:
            for call, code in ((lambda: r.rec.append_samples("nope", []), "unknown_stream"), (lambda: r.rec.append_gaps(5, []), "unknown_stream"),
                               (lambda: r.rec.stop("bogus"), "bad_reason"), (lambda: r.rec.stop("disk_low"), "bad_reason"), (lambda: r.rec.stop("interrupted"), "bad_reason")):
                with self.assertRaises(R.RecorderError) as cm:
                    call()
                self.assertEqual((cm.exception.code, cm.exception.status), (code, 400))

    def test_a_label_may_be_a_participant_code_and_is_never_part_of_a_name(self):
        chk_label(R)
        with Rig(label="P07") as r:
            self.assertEqual(R.session_summary(r.home, r.rec.id, owned=[r.rec.id])["label"], "P07")
            self.assertEqual(json.loads((r.dir / "session.json").read_text(encoding="ascii"))["label"], "P07")
            names = [p.name for p in (r.home / "live").rglob("*")]
            self.assertFalse([n for n in names if "P07" in n])

    def test_the_session_ids_the_page_may_send(self):
        chk_ids(R)
        with Rig() as r:
            for bad in ("..", "../sessions", r.rec.id + "/..", "20990101-000000"):
                for call in (R.session_summary, R.rebuild, R.signal_files):
                    if call is R.signal_files and bad == "20990101-000000":
                        self.assertEqual(R.signal_files(r.home, bad), [], "a well-formed id of no session has no files")
                        continue
                    with self.assertRaises(R.RecorderError) as cm:
                        call(r.home, bad)
                    self.assertEqual(cm.exception.status, 400)
                    self.assertIn(cm.exception.code, ("bad_session_id", "unknown_session"))

    def test_a_link_or_a_stray_folder_is_not_a_session(self):
        with Rig() as r:
            sessions = r.home / "live" / "sessions"
            (sessions / "notes").mkdir()
            (sessions / "20991231-235959").write_text("a file", encoding="utf-8")            # a file with the shape of a session name
            (sessions / "20991231-235958").mkdir()                                            # a folder without a summary
            self.assertEqual([(e["id"], e["state"]) for e in R.list_sessions(r.home, owned=[r.rec.id])], [("20991231-235958", "damaged"), (r.rec.id, "recording")])
            with self.assertRaises(R.RecorderError) as cm:
                R.rebuild(r.home, "20991231-235958")
            self.assertEqual((cm.exception.code, cm.exception.status), ("session_damaged", 409))
            with self.assertRaises(R.RecorderError) as cm:
                R.rebuild(r.home, "20991231-235959")
            self.assertEqual(cm.exception.code, "unknown_session")


# ---------------------------------------------------------------------------------------------------------------------------------
# the disk fails
# ---------------------------------------------------------------------------------------------------------------------------------
class Failures(unittest.TestCase):
    def test_a_full_disk_stops_the_recording_without_raising_into_the_source(self):
        err_winerror = OSError(errno.EIO, "x")
        err_winerror.winerror = 112                                                           # what Windows says for a full disk
        for err, text in ((OSError(errno.ENOSPC, "x"), R.TEXT_DISK_FULL), (OSError(errno.EIO, "x"), R.TEXT_WRITE_FAILED), (err_winerror, R.TEXT_DISK_FULL)):
            with Rig() as r:
                r.at(0.5)
                r.rec.append_samples("sine", samples(2))
                r.files.fail_write, r.files.fail_write_error = (lambda p: p.endswith(".raw.csv")), err
                r.at(1.0)
                self.assertTrue(r.rec.append_samples("sine", samples(3, first=2)), "the rows were accepted; the write at 1.0 s fails")
                self.assertEqual((r.rec.state, r.rec.problem, r.rec.halted, r.rec.recording), ("halted", text, True, False))
                self.assertEqual(r.rec.status()["rows_not_saved"], 5, "the two that waited and the three that came with the failed write")
                self.assertFalse(r.rec.append_samples("sine", samples(2, first=5)))
                self.assertFalse(r.rec.append_gaps("sine", [gap("time_gap", 1, 2)]))
                st = r.rec.status()
                self.assertEqual((st["state"], st["problem"], st["rows_not_saved"]), ("halted", text, 7))

    def test_what_the_status_and_the_stop_say_after_a_failed_write(self):
        with Rig() as r:
            r.at(0.5)
            r.rec.append_samples("sine", samples(2))
            r.files.fail_write = lambda p: p.endswith(".raw.csv")
            r.at(1.0)
            r.rec.append_samples("sine", samples(3, first=2))                              # 5 rows wait at the failed write: all 5 are lost
            r.rec.append_samples("sine", samples(2, first=5))                              # 2 more are offered to a recording that has stopped
            self.assertEqual(r.rec.status()["rows_not_saved"], 7)
            self.assertEqual(r.rec.status()["streams"]["sine"]["rows_not_saved"], 7)
            summary = r.rec.stop("user")
            self.assertEqual((summary["state"], summary["stopped_reason"], summary["stopped_text"], summary["signals_state"]), ("closed", "write_error", R.TEXT_DISK_FULL, "none"))
            self.assertIn("7 rows could not be saved, because the disk was too slow or the recording had stopped.", summary["notes"])
            self.assertEqual(r.raw_bytes(), R.raw_header(1), "the raw file holds what was written before the failure: the header")
            self.assertEqual(R.list_sessions(r.home)[0]["state"], "closed")

    def test_a_failing_fsync_or_summary_stops_the_recording_too(self):
        with Rig() as r:
            r.rec.append_samples("sine", samples(2), START + NS)
            r.files.sync_gate = mock.Mock(side_effect=OSError(errno.EIO, "x"))
            r.rec.tick(START + 5 * NS)
            self.assertEqual((r.rec.state, r.rec.problem), ("halted", R.TEXT_WRITE_FAILED))
            self.assertEqual(r.raw_bytes().count(b"\n"), 3, "the rows written before the failure are in the file")
        with Rig() as r:
            r.files.write_atomic = mock.Mock(side_effect=OSError(errno.ENOSPC, "x"))
            r.rec.tick(START + 5 * NS)
            self.assertEqual((r.rec.state, r.rec.problem), ("halted", R.TEXT_DISK_FULL))
            r.files.write_atomic = lambda path, data: R.RealFiles.write_atomic(r.files, path, data)
            s = r.rec.stop("user")
            self.assertEqual((s["state"], s["stopped_reason"]), ("closed", "write_error"))

    def test_the_stop_never_fails_when_the_files_for_the_viewer_cannot_be_made(self):
        ss = samples(5)
        r = Rig()
        with r:
            r.rec.append_samples("sine", ss)
            r.files.fail_replace = True
            s = r.rec.stop("user")
            self.assertEqual((s["state"], s["signals_state"], s["stopped_reason"]), ("closed", "failed", "user"))
            self.assertIn(R.NOTE_SIGNALS_FAILED, s["notes"])
            self.assertEqual(R.NOTE_SIGNALS_FAILED, "The files for the viewer could not be made (the disk may be full). The raw record is safe: use Rebuild on the session after freeing some space.")
            self.assertEqual(r.raw_bytes().count(b"\n"), 6, "the raw record is whole")
            self.assertEqual([n for n in r.signal_names() if n.endswith(".tmp")], [], "no temporary file is left")
            self.assertEqual(r.signal_names(), [])
            r.files.fail_replace = False
            s2 = R.rebuild(r.home, r.rec.id, files=r.files)
            self.assertEqual((s2["signals_state"], s2["notes"]), ("ready", []))
            self.assertEqual(r.signal_names(), ["simulated_sine.csv"])

    def test_a_summary_that_cannot_be_saved_at_the_end_leaves_a_session_that_rebuild_finishes(self):
        with Rig() as r:
            r.rec.append_samples("sine", samples(4))
            r.files.write_atomic = mock.Mock(side_effect=OSError(errno.ENOSPC, "x"))
            s = r.rec.stop("user")
            self.assertEqual((s["state"], s["stopped_text"]), ("closed", R.TEXT_SUMMARY_NOT_SAVED))
            self.assertEqual(R.TEXT_SUMMARY_NOT_SAVED, "GazeWake could not save the summary of the recording. The recorded values are safe; use Rebuild on the session to finish it.")
            r.files.write_atomic = lambda path, data: R.RealFiles.write_atomic(r.files, path, data)
            self.assertEqual(R.list_sessions(r.home)[0]["state"], "interrupted")
            s2 = R.rebuild(r.home, r.rec.id, files=r.files)
            self.assertEqual((s2["state"], s2["streams"][0]["rows"], s2["signals_state"]), ("closed", 4, "ready"))

    def test_rows_that_wait_for_a_slow_disk_are_bounded_and_counted(self):
        with mock.patch.object(R, "MAX_PENDING_BYTES", 400), Rig() as r:
            one = len(R.raw_line(0, samples(1)[0]))
            fit = 400 // one
            r.at(0.1)
            self.assertTrue(r.rec.append_samples("sine", samples(fit)))
            self.assertEqual(r.rec.status()["bytes_waiting"], fit * one)
            self.assertFalse(r.rec.append_samples("sine", samples(2, first=fit)), "no room: not even one of the two is kept")
            self.assertEqual(r.rec.status()["rows_not_saved"], 2)
            r.at(1.1)
            r.rec.tick()
            self.assertEqual(r.raw_bytes().count(b"\n"), 1 + fit)
            self.assertTrue(r.rec.append_samples("sine", samples(1, first=fit + 2)), "after the write there is room again")
            r.rec.tick(START + 3 * NS)
            rows = [x.split(b",")[0] for x in r.raw_bytes().split(b"\n")[1:-1]]
            self.assertEqual(rows, [str(i).encode() for i in range(fit + 1)], "the numbers of the rows have no hole: a row that was not kept took none")
            s = r.rec.stop("user")
            self.assertIn("2 rows could not be saved, because the disk was too slow or the recording had stopped.", s["notes"])

    def test_rows_that_are_not_samples_are_left_out_without_a_hole_in_the_numbers(self):
        with Rig(sources=[source(labels=("A", "B"))]) as r:
            good = samples(2, n=2)
            odd = [None, "x", (1, 2), L.Sample(5, (1.0,), 0, 5), L.Sample(1 << 70, (1.0, 2.0), 0, 5)]
            self.assertTrue(r.rec.append_samples("sine", [good[0], *odd, good[1]], START + NS))
            seqs = [x.split(b",")[0] for x in r.raw_bytes().split(b"\n")[1:-1]]
            self.assertEqual(seqs, [b"0", b"1"])
            self.assertTrue(r.rec.append_samples("sine", [], START + NS))
            self.assertTrue(r.rec.append_gaps("sine", [], START + NS))

    def test_after_the_stop_nothing_is_taken_and_nothing_raises(self):
        with Rig() as r:
            r.rec.append_samples("sine", samples(2))
            s = r.rec.stop("user")
            self.assertEqual(r.rec.state, "closed")
            self.assertFalse(r.rec.append_samples("sine", samples(2, first=2)))
            self.assertFalse(r.rec.append_gaps("sine", [gap("time_gap", 1, 2)]))
            r.rec.tick(START + 99 * NS)
            self.assertEqual(r.rec.stop("exit"), s, "a second stop changes nothing")
            self.assertEqual(r.raw_bytes().count(b"\n"), 3)
            r.rec.abandon()
            self.assertEqual(r.rec.status()["state"], "closed")

    def test_exit_is_a_reason_a_person_can_read(self):
        with Rig() as r:
            r.rec.append_samples("sine", samples(2))
            s = r.rec.stop("exit")
            self.assertEqual((s["stopped_reason"], s["stopped_text"]), ("exit", "GazeWake was closed while recording. The recording was saved."))
        with Rig() as r:
            s = r.rec.stop("user")
            self.assertEqual((s["stopped_reason"], s["stopped_text"], s["signals_state"], s["streams"][0]["rows"], s["streams"][0]["notes"]),
                             ("user", "You stopped the recording.", "none", 0, ["No values arrived from this source, so there is no file for the viewer."]))
            self.assertEqual(r.signal_names(), [])


# ---------------------------------------------------------------------------------------------------------------------------------
# threads
# ---------------------------------------------------------------------------------------------------------------------------------
class Threads(unittest.TestCase):
    def test_four_sources_append_at_once_and_no_row_is_lost_or_mixed_up(self):
        ids = ["s1", "s2", "s3", "s4"]
        sources = [source(i) for i in ids]
        counter = iter(range(1, 10 ** 9))
        clock = types.SimpleNamespace(now_ns=lambda: START + next(counter) * 1000, drift_ns=lambda: 0)
        with temp_home() as home:
            rec = R.Recorder.start(home, sources, clock=clock)
            try:
                def work(sid, off):
                    for k in range(400):
                        rec.append_samples(sid, samples(5, first=off + 5 * k))
                        if k % 50 == 0:
                            rec.tick()
                threads = [threading.Thread(target=work, args=(sid, 100_000 * i)) for i, sid in enumerate(ids)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                s = rec.stop("user")
            finally:
                rec.abandon()
            for i, sid in enumerate(ids):
                raw = (home / "live" / "sessions" / rec.id / "streams" / f"simulated_{sid}.raw.csv").read_bytes().split(b"\n")[1:-1]
                self.assertEqual(len(raw), 2000, sid)
                self.assertEqual([x.split(b",")[0] for x in raw], [str(k).encode() for k in range(2000)], "the numbers of the rows run 0 .. 1999 in order")
                self.assertEqual([x.split(b",")[6] for x in raw][:3], [str(float(100_000 * i + k + 1)).encode() for k in range(3)], "and the values are this source's own")
            self.assertEqual([st["rows"] for st in s["streams"]], [2000] * 4)

    def test_a_thread_that_waits_for_the_disk_does_not_hold_up_the_others(self):
        gate, inside = threading.Event(), threading.Event()
        with Rig() as r:
            def slow():
                inside.set()
                self.assertTrue(gate.wait(60))
            r.rec.append_samples("sine", samples(2), START + NS)
            r.files.sync_gate = slow
            t = threading.Thread(target=r.rec.tick, args=(START + 5 * NS,))
            t.start()
            self.assertTrue(inside.wait(60), "the first thread is inside the fsync")
            done = []
            u = threading.Thread(target=lambda: done.append(r.rec.append_samples("sine", samples(3, first=2), START + 6 * NS)))
            u.start()
            u.join(60)
            self.assertEqual(done, [True], "an append does not wait for the fsync of another thread")
            gate.set()
            t.join(60)
            self.assertEqual(r.rec.state, "recording")
            r.files.sync_gate = None
            r.rec.tick(START + 8 * NS)
            self.assertEqual(r.raw_bytes().count(b"\n"), 1 + 5)


# ---------------------------------------------------------------------------------------------------------------------------------
# what the page gets: honest, JSON-safe, no path
# ---------------------------------------------------------------------------------------------------------------------------------
PATH_LIKE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/|\.\.[\\/])")
IP_LIKE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\b[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){3,}\b")
UUID_LIKE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DEVICE_CLAIM = re.compile(r"(?<!not yet )(?<!not )\b(?:works?\s+with|supports?|supported|compatible|tested\s+with|certified|verified\s+with|validated|guaranteed|approved)\b", re.IGNORECASE)
PRODUCTS = re.compile(r"\b(?:neon|pupil|empatica|polar|garmin|fitbit|apple|samsung|shimmer|muse|emotiv|openbci|arduino|esp32|raspberry|tobii|biopac|e4|h10|companion|labrecorder)\b", re.IGNORECASE)


def all_kinds_session():
    """A Rig with one source of every kind (made-up data), stopped."""
    ids = {"simulated": "sine", "tcp_lines": "lines", "lsl": "stream", "pupil_realtime": "eye", "serial": "belt", "ble": "heart"}
    sources = [source(i, k) for k, i in ids.items()]
    r = Rig(sources=sources)
    for k, i in ids.items():
        r.rec.append_samples(i, samples(5))
    return r, r.rec.stop("user")


class Summary(unittest.TestCase):
    def test_only_made_up_data_is_called_synthetic_and_every_real_kind_is_unverified(self):
        r, s = all_kinds_session()
        with r:
            by_kind = {st["kind"]: st for st in s["streams"]}
            self.assertEqual(set(by_kind), set(L.KINDS))
            for kind, st in by_kind.items():
                want = "synthetic" if kind == "simulated" else "unverified"
                self.assertEqual(st["verification"]["status"], want, kind)
                self.assertEqual(st["verification"]["text"], L.VERIFICATION_TEXT[want])
                self.assertEqual(st["simulated"], kind == "simulated")
                self.assertEqual(st["stem"], ("simulated_" if kind == "simulated" else f"untested_{kind}_") + st["id"])
                self.assertEqual(st["title"], L.KIND_TITLES[kind])
            self.assertEqual((s["contains_simulated"], s["all_simulated"]), (True, False))
            self.assertEqual(s["banner"], L.BANNER_TEXT)
            on_disk = json.loads((r.dir / "session.json").read_text(encoding="ascii"))
            self.assertEqual([x["verification"]["status"] for x in on_disk["streams"]], ["synthetic" if x["kind"] == "simulated" else "unverified" for x in on_disk["streams"]])
            self.assertIs(on_disk["contains_simulated"], True)
            listed = R.list_sessions(r.home)[0]
            self.assertEqual([x["verification"]["status"] for x in listed["streams"]], [x["verification"]["status"] for x in s["streams"]])
            self.assertEqual(sorted(p.name for p in R.signal_files(r.home, r.rec.id)), sorted(f"{st['stem']}.csv" for st in s["streams"]))

    def test_the_recorder_has_no_table_of_its_own_about_what_is_verified(self):
        """The one table is live.VERIFIED (a guard in tests/test_live.py fails when a real kind is marked). The recorder only repeats live.verification(kind)."""
        self.assertFalse(hasattr(R, "VERIFIED"))
        for _, text in string_constants():
            self.assertNotIn("unverified", text.lower())
            self.assertNotIn("synthetic", text.lower())
        with mock.patch.object(L, "verification", lambda kind: {"status": "unverified", "verified": False, "text": "T"}):
            r, s = all_kinds_session()
            with r:
                self.assertEqual({st["verification"]["text"] for st in s["streams"]}, {"T"}, "what the summary says comes from live.verification")

    def test_the_summary_is_plain_json_that_a_page_can_hold_and_has_no_path_or_address(self):
        with Rig(label="P07") as r:
            r.at(1.0)
            r.rec.append_samples("sine", samples(10))
            running = r.rec.summary()
            status = r.rec.status()
            listed = R.list_sessions(r.home, owned=[r.rec.id], now_ns=START + NS)
            closed = r.rec.stop("user")
            for doc in (running, status, listed, closed, R.list_sessions(r.home), R.session_summary(r.home, r.rec.id)):
                text = json.dumps(doc, allow_nan=False)
                self.assertNotIn(str(r.home), text)
                self.assertNotIn(r.home.name + os.sep, text)
                self.assertIsNone(PATH_LIKE.search(text), text[:200])
                self.assertIsNone(UUID_LIKE.search(text))
                self.assertTrue(all(abs(v) < 2 ** 53 for v in _numbers(doc)), "no number is too big for a page")
                self.assertTrue(all(not (isinstance(k, str) and k.endswith("_ns")) for k in _keys(doc)), "no field in nanoseconds reaches the page")
            self.assertEqual((running["state"], status["state"], listed[0]["state"], closed["state"]), ("recording", "recording", "recording", "closed"))
            self.assertEqual((closed["started_utc"], closed["started_ms"], closed["ended_ms"], closed["duration_s"]), ("2023-11-14T22:13:20Z", 1700000000000, 1700000001000, 1.0))

    def test_the_numbers_of_a_running_recording(self):
        ten = samples(10)
        with Rig() as r:
            r.at(1.0)
            r.rec.append_samples("sine", ten)                                                   # written at once: a second has passed since the start
            r.at(1.5)
            r.rec.append_samples("sine", samples(2, first=10))                                  # these wait
            st = r.rec.status()
            self.assertEqual((st["state"], st["elapsed_s"], st["streams"]["sine"]["rows"], st["streams"]["sine"]["gaps"], st["problem"], st["label"]), ("recording", 1.5, 12, 0, None, ""))
            self.assertEqual(st["bytes_saved"], len(R.raw_header(1)) + sum(len(R.raw_line(i, s)) for i, s in enumerate(ten)) + len(",".join(L.GAP_COLUMNS)) + 1)
            self.assertEqual(st["bytes_waiting"], sum(len(R.raw_line(10 + i, s)) for i, s in enumerate(samples(2, first=10))))
            self.assertEqual(st["free_mb"], 10 ** 12 // MIB)
            self.assertEqual(st["streams"]["sine"]["last_ms"], samples(12)[-1].t_ns // 1_000_000)
            self.assertEqual((st["id"], st["started_ms"]), (r.rec.id, START // 1_000_000))
            self.assertEqual(R.TEXT_NOT_RECORDING, "No live recording is running.")

    def test_the_clock_that_moved_during_the_recording_is_said_at_the_end_only_when_it_matters(self):
        for drift, note in ((49_999_999, None), (50_000_000, "The PC clock changed by 50 ms during this recording; the times in the files are as at the start."),
                            (-120_400_000, "The PC clock changed by 120 ms during this recording; the times in the files are as at the start."), (-49_000_000, None)):
            with Rig() as r:
                r.rec.append_samples("sine", samples(3))
                r.clock.drift = drift
                s = r.rec.stop("user")
                self.assertEqual(s["notes"], [note] if note else [], drift)
                self.assertEqual(s["drift_ms"], round(drift / 1e6))
                self.assertEqual(R.list_sessions(r.home)[0]["notes"], s["notes"])

    def test_a_clock_that_cannot_say_its_drift_does_not_stop_the_recording(self):
        with Rig() as r:
            r.clock.drift_ns = mock.Mock(side_effect=RuntimeError("x"))
            s = r.rec.stop("user")
            self.assertEqual((s["state"], s["drift_ms"], s["notes"]), ("closed", None, []))

    def test_the_size_of_a_file_for_the_browser_is_said_when_it_is_large(self):
        with mock.patch.object(L, "RECOMMENDED_MAX_CELLS", 30):
            r, s = run_session(R, samples(31))
            with r:
                self.assertEqual(s["streams"][0]["notes"], [L.browser_size_note(31, 1)])
                self.assertIn("This file holds about 31 numbers.", s["streams"][0]["notes"][0])
            r, s = run_session(R, samples(30))
            with r:
                self.assertEqual(s["streams"][0]["notes"], [])

    def test_a_summary_the_program_did_not_write_is_not_trusted(self):
        chk_summary_checked(R)
        with Rig() as r:
            r.rec.append_samples("sine", samples(3))
            r.rec.stop("user")
            good = (r.dir / "session.json").read_bytes()
            for name, bad in (("garbage", b"\xff\xfe nonsense"), ("empty", b""), ("list", b"[]"), ("nan", good.replace(b'"drift_ns": 0', b'"drift_ns": NaN')),
                              ("too big", b" " * (R.MAX_MANIFEST_BYTES + 1)), ("not json", b"{"), ("deep", b"[" * 100_000), ("big number", good.replace(b'"started_ns": 1700000000000000000', b'"started_ns": 1e999'))):
                self.assertNotEqual(bad, good, name)
                (r.dir / "session.json").write_bytes(bad)
                e = R.list_sessions(r.home, files=r.files)[0]
                self.assertEqual((e["state"], e["stopped_text"], e["streams"]), ("damaged", R.TEXT_DAMAGED, []), name)
                self.assertEqual(R.TEXT_DAMAGED, "The summary file of this session is damaged, so GazeWake cannot rebuild it.")
                with self.assertRaises(R.RecorderError) as cm:
                    R.rebuild(r.home, r.rec.id)
                self.assertEqual((cm.exception.code, cm.exception.status), ("session_damaged", 409), name)
            (r.dir / "session.json").write_bytes(good)
            self.assertEqual(R.list_sessions(r.home)[0]["state"], "closed")
            fast = good.replace(b'"rate_hz": 200.0', b'"rate_hz": "fast"')
            self.assertNotEqual(fast, good)
            (r.dir / "session.json").write_bytes(fast)
            self.assertEqual(R.list_sessions(r.home)[0]["state"], "damaged")


def _numbers(obj):
    if isinstance(obj, bool):
        return []
    if isinstance(obj, (int, float)):
        return [obj]
    if isinstance(obj, dict):
        return [n for v in obj.values() for n in _numbers(v)]
    if isinstance(obj, (list, tuple)):
        return [n for v in obj for n in _numbers(v)]
    return []


def _keys(obj):
    if isinstance(obj, dict):
        return list(obj) + [k for v in obj.values() for k in _keys(v)]
    if isinstance(obj, (list, tuple)):
        return [k for v in obj for k in _keys(v)]
    return []


# ---------------------------------------------------------------------------------------------------------------------------------
# the words
# ---------------------------------------------------------------------------------------------------------------------------------
class Runs(unittest.TestCase):
    def test_a_source_started_again_leaves_a_gap_with_the_numbers_of_the_hole(self):
        chk_new_run(R)

    def test_a_recorder_that_is_told_not_to_pump_leaves_the_disk_to_tick(self):
        chk_pump_flag(R)

    def test_a_rebuild_clears_away_what_an_interrupted_write_of_the_summary_left(self):
        chk_temp_files(R)

    def test_a_time_that_is_not_a_whole_number_is_a_plain_400_and_never_a_500(self):
        with Rig() as r:
            for bad in (float("nan"), float("inf"), 1e400, 1.5, "5", True, -1, 1 << 63, [1], {}):
                for call in (lambda b=bad: R.list_sessions(r.home, now_ns=b), lambda b=bad: R.session_summary(r.home, r.rec.id, now_ns=b), lambda b=bad: R.rebuild(r.home, r.rec.id, now_ns=b)):
                    with self.assertRaises(R.RecorderError) as cm:
                        call()
                    self.assertEqual((cm.exception.code, cm.exception.status), ("clock_invalid", 400), repr(bad))
            for bad in ("\ud800", "20261116-10150\ud800", "\U0001f600", "\x00", "a" * 10_000, 5, None, 1e400, float("nan")):
                for call in (R.session_summary, R.rebuild, R.signal_files):
                    with self.assertRaises(R.RecorderError) as cm:
                        call(r.home, bad)
                    self.assertEqual((cm.exception.code, cm.exception.status), ("bad_session_id", 400))
            for bad in ("\ud800", "x" * 61, 5, 1e400, float("nan"), None, [], {}):
                with self.assertRaises(R.RecorderError) as cm:
                    R.Recorder.start(r.home, [source()], label=bad, clock=Clock(), files=Tripwire())
                self.assertEqual((cm.exception.code, cm.exception.status), ("bad_label", 400))
            for bad in ("\ud800", None, 1e400, ["user"], {"a": 1}, 5):
                with self.assertRaises(R.RecorderError) as cm:
                    r.rec.stop(bad)
                self.assertEqual((cm.exception.code, cm.exception.status), ("bad_reason", 400))
            self.assertEqual(R.list_sessions(r.home, limit="x")[0]["id"], r.rec.id)
            self.assertEqual(R.list_sessions(r.home, limit=0), [])
            self.assertEqual(R.list_sessions(r.home, limit=-1)[0]["id"], r.rec.id, "an odd limit means the usual one")
            self.assertEqual(r.rec.append_samples("sine", 5), False, "readings that are not a list are not kept, and nothing is raised")
            self.assertEqual(r.rec.append_gaps("sine", None), False)


PINNED = {
    "TEXT_NO_SOURCES": "Choose at least one source to record.",
    "TEXT_TOO_MANY": "A recording can hold at most 8 sources.",
    "TEXT_BAD_SOURCE": "A source of the recording is not usable. Check it in live.json.",
    "TEXT_DUPLICATE": "Two sources have the same id, so nothing was started.",
    "TEXT_CLASH": "Two sources would write files with the same name, so nothing was started. Change one of the ids in live.json.",
    "TEXT_BAD_LABEL": "The label must be text of at most 60 characters, without line breaks.",
    "TEXT_BAD_CLOCK": "The clock of the recording is not usable.",
    "TEXT_UNKNOWN_STREAM": "That source is not part of this recording.",
    "TEXT_BAD_ID": "That is not the name of a live session. Choose one from the list.",
    "TEXT_NO_SESSION": "GazeWake has no live session like that. Choose one from the list.",
    "TEXT_BAD_LIMITS": "The sizes of a part of a session are not usable.",
    "TEXT_BAD_REASON": "That way of stopping is not one GazeWake knows.",
    "TEXT_NOT_RECORDING": "No live recording is running.",
    "TEXT_ACTIVE": "This session is still recording. Stop it first.",
    "TEXT_DAMAGED": "The summary file of this session is damaged, so GazeWake cannot rebuild it.",
    "TEXT_FOLDER": "GazeWake cannot keep live recordings in its own folder (it may be on a network drive, or inside the program folder).",
    "TEXT_DISK_UNKNOWN": "GazeWake could not find out how much space is free on the disk, so the recording was not started.",
    "TEXT_NOT_SAVED": "GazeWake could not save the live recording (the folder may be read-only, full, or on a drive that was disconnected).",
    "TEXT_NOT_READABLE": "The saved live sessions cannot be read (no permission, or the drive is not there).",
    "TEXT_WRITE_FAILED": "GazeWake could not save to the disk, so the recording was stopped. What was saved before is safe.",
    "TEXT_DISK_FULL": "The disk is full, so the recording was stopped. What was saved before is safe. Free some space, then rebuild the session or start a new one.",
    "TEXT_SUMMARY_NOT_SAVED": "GazeWake could not save the summary of the recording. The recorded values are safe; use Rebuild on the session to finish it.",
    "NOTE_NO_VALUES": "No values arrived from this source, so there is no file for the viewer.",
    "NOTE_CUT": "The last line of the raw record was cut off and left out.",
    "NOTE_CUT_GAPS": "The last line of the list of gaps was cut off and left out.",
    "NOTE_GAPS_UNREADABLE": "The list of gaps could not be read, so the gaps are not marked in the files for the viewer.",
    "NOTE_RAW_UNREADABLE": "The raw record of this source could not be read, so there is no file for the viewer.",
    "NOTE_SIGNALS_FAILED": "The files for the viewer could not be made (the disk may be full). The raw record is safe: use Rebuild on the session after freeing some space.",
    "NOTE_TOO_MANY_PARTS": "The session would need more than 999 files for the viewer, so none was made. Record shorter sessions.",
}


def every_sentence():
    out = [getattr(R, name) for name in PINNED] + [v for v in R.STOP_TEXT.values() if v]
    out += [R.note_damaged(1), R.note_damaged(2), R.note_damaged(5, "list of gaps"), R.note_empty_channel(3, None), R.note_empty_channel(3, "simulated_sine_p002.csv"),
            R.note_not_saved(1), R.note_not_saved(9), R.note_drift(120), R.note_unordered(1), R.note_unordered(1359), L.disk_problem(10 * MIB), L.disk_problem(10 * MIB, True), L.browser_size_note(10 ** 7, 60)]
    return out


def string_constants():
    tree = ast.parse(SOURCE)
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


class Wording(unittest.TestCase):
    def test_every_fixed_sentence_is_pinned_word_for_word(self):
        for name, text in PINNED.items():
            self.assertEqual(getattr(R, name), text, name)
        names = {n for n in dir(R) if (n.startswith("TEXT_") or n.startswith("NOTE_")) and isinstance(getattr(R, n), str)}
        self.assertEqual(names, set(PINNED), "a sentence of the module that this test does not pin")
        self.assertEqual(R.STOP_TEXT, {"user": "You stopped the recording.", "exit": "GazeWake was closed while recording. The recording was saved.", "disk_low": None,
                                       "write_error": R.TEXT_WRITE_FAILED, "interrupted": "The recording was cut off, for example by a power cut or a closed window. GazeWake rebuilt the files from the lines that were saved."})
        self.assertEqual(set(R.STOP_TEXT), set(R.STOP_REASONS))
        self.assertEqual(R.note_damaged(1), "1 line of the raw record could not be read and was left out.")
        self.assertEqual(R.note_damaged(3), "3 lines of the raw record could not be read and were left out.")
        self.assertEqual(R.note_empty_channel(2, None), "Channel 2 had no numbers in the file, so the viewer leaves it out.")
        self.assertEqual(R.note_empty_channel(2, "x_p001.csv"), "Channel 2 had no numbers in the file x_p001.csv, so the viewer leaves it out.")
        self.assertEqual(R.note_not_saved(1), "1 row could not be saved, because the disk was too slow or the recording had stopped.")
        self.assertEqual(R.note_not_saved(2), "2 rows could not be saved, because the disk was too slow or the recording had stopped.")
        self.assertEqual(R.note_drift(120), "The PC clock changed by 120 ms during this recording; the times in the files are as at the start.")
        self.assertEqual(R.note_unordered(1), "1 row had a time that was not later than the row before, so it was left out of the files for the viewer.")
        self.assertEqual(R.note_unordered(2), "2 rows had a time that was not later than the row before, so they were left out of the files for the viewer.")
        self.assertEqual(R.CODES, ("no_sources", "too_many_sources", "source_invalid", "duplicate_source", "name_clash", "bad_label", "clock_invalid", "unknown_stream", "bad_session_id",
                                   "unknown_session", "limits_invalid", "bad_reason", "not_recording", "session_active", "session_damaged", "folder_invalid", "disk_low", "disk_unknown",
                                   "not_saved", "not_readable"))

    def test_no_sentence_has_a_banned_word_a_path_an_address_an_identifier_or_a_claim_about_a_device(self):
        sentences = every_sentence()
        self.assertGreater(len(set(sentences)), 30)
        contract.assert_ok(contract.check_banned_words(sentences, where="recorder sentence"))
        contract.assert_ok(contract.check_hedged(sentences, where="recorder sentence"))
        for text in sentences:
            self.assertIsNone(PATH_LIKE.search(text), text)
            self.assertIsNone(IP_LIKE.search(text), text)
            self.assertIsNone(UUID_LIKE.search(text), text)
            self.assertIsNone(DEVICE_CLAIM.search(text), text)
            self.assertIsNone(PRODUCTS.search(text), text)
            self.assertTrue((text[0].isupper() or text[0].isdigit()) and text[-1] in ".!?" and text.isascii() and len(text) <= 400, text)
            self.assertNotRegex(text, r"\b(?:nan|None|undefined|null|NaN|Traceback)\b")
        texts = [t for _, t in string_constants() if len(t.split()) >= 4 and " " in t]
        self.assertGreater(len(texts), 20)
        contract.assert_ok(contract.check_banned_words(texts, where="live_recorder.py text"))
        for t in texts:
            self.assertIsNone(DEVICE_CLAIM.search(t), t)
            self.assertIsNone(PRODUCTS.search(t), t)
        self.assertTrue(contract.check_banned_words(["The belt shows how stressed the person felt."]))

    def test_every_error_of_the_module_has_its_own_sentence_and_a_status_the_pages_can_show(self):
        seen = {}
        tree = ast.parse(SOURCE)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "RecorderError" and node.args and isinstance(node.args[0], ast.Constant):
                status = 400
                if len(node.args) > 2 and isinstance(node.args[2], ast.Constant):
                    status = node.args[2].value
                seen.setdefault(node.args[0].value, set()).add(status)
        self.assertEqual(set(seen), set(R.CODES), "every code is raised somewhere in the module (not_recording by the helper that a route uses)")
        for code, statuses in seen.items():
            self.assertTrue(statuses <= {400, 409, 412, 500}, (code, statuses))
            self.assertNotIn(403, statuses)
            self.assertNotIn(404, statuses)
        self.assertEqual({c: sorted(s) for c, s in seen.items() if c in ("disk_low", "disk_unknown", "folder_invalid")}, {"disk_low": [412], "disk_unknown": [412], "folder_invalid": [412]})
        self.assertEqual({c: sorted(s) for c, s in seen.items() if c in ("not_saved", "not_readable")}, {"not_saved": [500], "not_readable": [500]})
        self.assertEqual({c: sorted(s) for c, s in seen.items() if c in ("session_active", "session_damaged")}, {"session_active": [409], "session_damaged": [409]})
        e = R.RecorderError("x", "A sentence.", 409)
        self.assertIsInstance(e, ValueError)
        self.assertEqual((e.code, e.status, str(e)), ("x", 409, "A sentence."))
        e = R.not_recording()
        self.assertEqual((e.code, e.status, str(e)), ("not_recording", 409, "No live recording is running."))

    def test_a_disk_that_cannot_be_asked_refuses_the_start_in_plain_words(self):
        with temp_home() as home:
            files = LoggedFiles(Clock())
            files.free_bytes = mock.Mock(side_effect=OSError(errno.EIO, "x"))
            with self.assertRaises(R.RecorderError) as cm:
                R.Recorder.start(home, [source()], clock=files.clock, files=files)
            self.assertEqual((cm.exception.code, cm.exception.status, str(cm.exception)), ("disk_unknown", 412, R.TEXT_DISK_UNKNOWN))
            self.assertFalse(home.exists())


# ---------------------------------------------------------------------------------------------------------------------------------
# the source file: nothing at import, standard library, the disk only through the shim
# ---------------------------------------------------------------------------------------------------------------------------------
class Imports(unittest.TestCase):
    def test_standard_library_and_the_program_only_and_nothing_is_called_at_import(self):
        tree = ast.parse(SOURCE)
        stdlib = set(sys.stdlib_module_names)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = ["gazewake" if node.level else (node.module or "").split(".")[0]]
            else:
                continue
            for name in names:
                self.assertTrue(name in stdlib or name == "gazewake", name)
        banned = {"time", "socket", "ssl", "subprocess", "urllib", "http", "ftplib", "smtplib", "ctypes", "multiprocessing", "random", "secrets", "uuid", "tempfile", "sqlite3", "pickle"}
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and not n.level}
        self.assertEqual(imported & banned, set())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                self.assertNotIn(name, {"print", "input", "exit", "quit", "Thread", "Timer", "sleep", "time_ns", "perf_counter", "perf_counter_ns", "monotonic", "now", "utcnow", "today", "eval", "exec", "__import__"}, name)
        for node in tree.body:                                                         # at import: only definitions, constants and regexes
            if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.AnnAssign)):
                continue
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue
            self.assertIsInstance(node, ast.Assign)
            for sub in ast.walk(node.value):
                if isinstance(sub, ast.Call):
                    f = sub.func
                    self.assertIn(ast.unparse(f), {"re.compile", "getattr", "','.join", "tuple", "NamedTuple"}, ast.unparse(sub)[:80])

    def test_the_disk_is_reached_only_through_the_two_classes_that_a_test_can_replace(self):
        tree = ast.parse(SOURCE)
        allowed = {"RealFiles", "AppendFile"}
        io_attrs = {"exists", "is_dir", "is_file", "stat", "iterdir", "mkdir", "makedirs", "open", "read_bytes", "write_bytes", "unlink", "rmdir", "resolve", "glob", "rglob", "read_text",
                    "write_text", "touch", "rename", "replace", "remove", "rmtree", "scandir", "listdir", "fsync", "fstat", "disk_usage"}
        outside = []
        for top in tree.body:
            owner = top.name if isinstance(top, (ast.ClassDef, ast.FunctionDef)) else None
            for node in ast.walk(top):
                if owner in allowed:
                    continue
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in {"os", "shutil", "tempfile", "socket", "Path"} and node.attr not in {"fspath"}:
                    outside.append((owner, ast.unparse(node)))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"open", "atomic_write", "_replace_file", "check_folder"} and owner not in ("live_folder",):
                    outside.append((owner, node.func.id))
                if isinstance(node, ast.Attribute) and node.attr in io_attrs and ast.unparse(node.value) not in {"files", "self._files"}:
                    outside.append((owner, ast.unparse(node)))
        self.assertEqual(outside, [], "the recorder touches the disk only through RealFiles (and asks check_folder, which only reads, before it makes anything)")

    def test_importing_starts_nothing_and_makes_nothing(self):
        import subprocess
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            home = Path(d) / "never-made"
            work = Path(d) / "cwd"
            work.mkdir()
            code = ("import sys, threading\nsys.path.insert(0, sys.argv[1])\nfrom gazewake import live\nbefore = set(sys.modules)\nn = threading.active_count()\n"
                    "from gazewake import live_recorder\nafter = set(sys.modules) - before\nprint(threading.active_count() - n, sorted(m for m in after if m.split('.')[0] in ('socket', 'ssl', 'urllib', 'http', 'subprocess')))\n")
            env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE")}
            env["GAZEWAKE_HOME"] = str(home)
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code, str(ROOT)], capture_output=True, text=True, cwd=work, env=env, timeout=120)
            self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "0 []", ""))
            self.assertFalse(home.exists())
            self.assertEqual(list(work.iterdir()), [])


# ---------------------------------------------------------------------------------------------------------------------------------
# sizes at the importer's own limits
# ---------------------------------------------------------------------------------------------------------------------------------
class RealLimits(unittest.TestCase):
    def test_the_limits_of_a_part_are_the_importers_limits_with_room_to_spare(self):
        d = R.PartLimits()
        self.assertEqual((d.max_rows, d.max_cells, d.max_bytes), (L.PART_MAX_ROWS, L.PART_MAX_CELLS, L.PART_MAX_BYTES))
        self.assertLess(d.max_rows, signals.MAX_ROWS)
        self.assertLess(d.max_cells, signals.MAX_CELLS)
        self.assertLess(d.max_bytes, signals.MAX_BYTES)
        self.assertEqual(L.rows_per_part(60, 1, 100), 58_333, "3,500,000 numbers / 60 channels")

    def test_a_wide_session_at_the_limit_of_numbers_is_cut_in_two_and_both_parts_parse(self):
        n = 60
        labels = tuple(f"C{i}" for i in range(1, n + 1))
        cap = L.PART_MAX_CELLS // n
        self.assertEqual(cap, 58_333)
        with Rig(sources=[source(labels=labels, rate=100)]) as r:
            total = cap + 1
            for start in range(0, total, 2000):
                r.rec.append_samples("sine", samples(min(2000, total - start), n=n, first=start), START + NS)
                r.rec.tick(START + 100 * NS)
            s = r.rec.stop("user")
            self.assertEqual(r.signal_names(), ["simulated_sine_p001.csv", "simulated_sine_p002.csv"])
            first = parse_file(r.dir / "signals" / "simulated_sine_p001.csv")
            second = parse_file(r.dir / "signals" / "simulated_sine_p002.csv")
            self.assertEqual((first.rows, second.rows, first.notes, second.notes), (cap, 1, [], []))
            self.assertEqual((len(first), len(second)), (60, 60))
            self.assertEqual(s["streams"][0]["parts"], 2)
            self.assertLessEqual(first.rows * 60, signals.MAX_CELLS)

    @unittest.skipUnless(BIG, "set GAZEWAKE_LIVE_BIG=1 for the session of a million rows")
    def test_a_long_session_of_more_than_a_million_rows_is_cut_in_two_and_both_parts_parse(self):
        with Rig() as r:
            total = L.PART_MAX_ROWS + 1
            for start in range(0, total, 5000):
                r.rec.append_samples("sine", samples(min(5000, total - start), first=start), START + NS)
                r.rec.tick(START + 100 * NS)
            s = r.rec.stop("user")
            sizes = [(r.dir / "signals" / n).stat().st_size for n in r.signal_names()]
            self.assertEqual(r.signal_names(), ["simulated_sine_p001.csv", "simulated_sine_p002.csv"])
            parts = [parse_file(r.dir / "signals" / n) for n in r.signal_names()]
            self.assertEqual([p.rows for p in parts], [L.PART_MAX_ROWS, 1])
            self.assertTrue(all(p.notes == [] for p in parts))
            self.assertLessEqual(max(sizes), L.PART_MAX_BYTES)
            self.assertEqual(s["streams"][0]["parts"], 2)


# ---------------------------------------------------------------------------------------------------------------------------------
# one hole, one gap; a recording that stopped itself; the fsyncs; a reader that meets a replaced file; the limits to the byte
# ---------------------------------------------------------------------------------------------------------------------------------
class OneHoleOneGap(unittest.TestCase):
    def test_a_source_stopped_and_started_again_after_a_loss_or_a_stall_is_one_gap(self):
        """The source's stream closes its hole at the stop (T to the stop, 10.5 s); the next run then finds the same hole (T to its first row, 60.5 s). The file keeps both lines
        (it is only ever added to), but the viewer's file and the numbers count the hole once, with the whole length: 12,100 periods of 5 ms, 12,099 values missing."""
        for lost in (True, False):
            with self.subTest(lost=lost), Rig() as r:
                first = samples(10)
                t_last = first[-1].t_ns
                stream = L.Stream(1, rate_hz=200, stall_s=2.0)
                for x in first:
                    stream.feed([x.values], x.t_ns)
                if lost:
                    stream.lost(t_last + P)
                end = t_last + 10 * NS + 500_000_000                                          # stopped 10.5 s after the last row: 2,100 periods
                closing = stream.finish(end)
                self.assertEqual([(g.kind, g.t_start_ns, g.t_end_ns, g.missing) for g in closing], [("disconnect" if lost else "stall", t_last, end, 2099)])
                r.rec.append_samples("sine", first)
                r.rec.append_gaps("sine", closing)
                r.rec.new_run("sine")
                again = samples(5, first=12109)                                                # its first row is 12,100 periods after the last one
                self.assertEqual(again[0].t_ns - t_last, 12100 * P)
                r.rec.append_samples("sine", again)
                s = r.rec.stop("user")
                st = s["streams"][0]
                self.assertEqual((s["gap_count"], st["gaps"], st["gap_kinds"], st["missing"]), (1, 1, {"disconnect": 1}, 12099))
                self.assertEqual(r.gaps_bytes().count(b"\n"), 1 + 2, "the record of the gaps says it twice: it is never changed")
                sf = parse_file(r.dir / "signals" / "simulated_sine.csv")
                self.assertEqual((sf.rows, len(count_nan(sf))), (10 + 5 + 1, 1), "15 rows and one gap row")
                again_summary = R.rebuild(r.home, r.rec.id, now_ns=START + 5000 * NS)
                self.assertEqual((again_summary["gap_count"], again_summary["streams"][0]["missing"]), (1, 12099), "a rebuild gives the same numbers")

    def test_two_gaps_either_side_of_a_repeat_inside_one_hole_make_one_empty_row_in_the_file(self):
        """A repeat (left out of the file) sits in the middle of a silence: the stream says two holes, 15 ms to 515 ms and 515 ms to 985 ms. The viewer's file has ONE hole there, and
        one empty row marks it (the importer reads the file without a note); the list of gaps keeps both."""
        first = samples(3)                                                                   # 5, 10, 15 ms
        t_rep, t_next = START + 515_000_000, START + 985_000_000
        repeat = L.Sample(t_rep, (3.0,), L.FLAG_DUPLICATE, t_rep, 2)
        after = [L.Sample(t_next + k * P, (float(10 + k),), 0, t_next + k * P, 6 + k) for k in range(3)]
        g1, g2 = gap("time_gap", first[-1].t_ns, t_rep, 99), gap("seq_gap", t_rep, t_next, 3)
        r, s = run_session(R, [*first, repeat, *after], [g1, g2])
        with r:
            st = s["streams"][0]
            self.assertEqual((st["rows"], st["duplicates"], st["gaps"], st["gap_kinds"], st["exported_rows"]), (7, 1, 2, {"time_gap": 1, "seq_gap": 1}, 7))
            sf = parse_file(r.dir / "signals" / "simulated_sine.csv")
            self.assertEqual((sf.rows, sf.notes, count_nan(sf)), (7, [], [3]), "six rows of values and one empty row, in the place of the hole")
            self.assertEqual(r.gaps_bytes().count(b"\n"), 1 + 2)

    def test_the_run_gap_takes_its_count_from_the_same_function_as_the_stream(self):
        for rate, period in ((200, 5_000_000), (3, 333_333_333), (1000, 1_000_000)):
            with Rig(sources=[source(rate=rate)]) as r:
                a = L.Sample(START + NS, (1.0,), 0, START + NS)
                r.rec.append_samples("sine", [a])
                r.rec.new_run("sine")
                b = L.Sample(START + 40 * NS + 123, (2.0,), 0, START + 40 * NS)
                r.rec.append_samples("sine", [b])
                s = r.rec.stop("user")
                self.assertEqual(s["streams"][0]["missing"], L.missing_values(b.t_ns - a.t_ns, period), rate)
        with Rig(sources=[source("belt", "serial", ("Heart rate",), "bpm", rate=None)]) as r:
            r.rec.append_samples("belt", [L.Sample(START + NS, (1.0,), 0, START + NS)])
            r.rec.new_run("belt")
            r.rec.append_samples("belt", [L.Sample(START + 9 * NS, (2.0,), 0, START + 9 * NS)])
            s = r.rec.stop("user")
            self.assertEqual((s["gap_count"], s["streams"][0]["missing"]), (1, 0), "a source without a rate cannot say how many values are missing: a hole, counted as no number")
            self.assertEqual(r.gaps_bytes().splitlines()[1].split(b",")[:2], [b"belt", b"disconnect"])


class HaltedRecording(unittest.TestCase):
    def _halt(self, how):
        r = Rig()
        if how == "disk":
            r.files.free = 150 * MIB
        else:
            r.files.fail_write = lambda p: p.endswith(".raw.csv")
        r.rec.append_samples("sine", samples(2), START + 5 * NS)                                  # the first pump after 5 s: the disk check, or the write that fails
        self.assertEqual(r.rec.state, "halted")
        return r

    def test_a_recording_that_stopped_itself_ends_where_it_stopped_not_when_the_person_presses_stop(self):
        for how in ("disk", "write"):
            with self.subTest(how):
                r = self._halt(how)
                with r:
                    stream = L.Stream(1, rate_hz=200, stall_s=2.0)                               # a source whose last row is long before the stop: its hole must not be closed up to the stop
                    stream.feed([(1.0,)], START + P)
                    r.at(683)                                                                    # ten minutes later, the window is still open
                    self.assertEqual((r.rec.status()["state"], r.rec.status()["elapsed_s"]), ("halted", 5.0))
                    self.assertEqual(r.rec.summary()["duration_s"], 5.0, "the summary of a halted recording, from memory")
                    s = r.rec.stop("user", streams={"sine": stream})
                    self.assertEqual((s["duration_s"], s["ended_ms"], s["gap_count"], s["state"]), (5.0, (START + 5 * NS) // 1_000_000, 0, "closed"))
                    self.assertEqual(r.gaps_bytes().count(b"\n"), 1, "no gap was written for the time after the recording had stopped")
                    self.assertEqual(r.rec.status()["streams"]["sine"]["gaps"], 0, "and none is counted either")
                    self.assertEqual(R.list_sessions(r.home)[0]["duration_s"], 5.0, "and so says the list of sessions")
                    self.assertEqual(R.session_summary(r.home, r.rec.id)["duration_s"], 5.0)

    def test_a_recording_that_runs_counts_its_time_to_now(self):
        with Rig() as r:
            r.at(12.5)
            self.assertEqual(r.rec.status()["elapsed_s"], 12.5)
            r.at(100)
            self.assertEqual(r.rec.status()["elapsed_s"], 100.0)
            s = r.rec.stop("user")
            self.assertEqual((s["duration_s"], s["ended_ms"]), (100.0, (START + 100 * NS) // 1_000_000))

    def test_what_a_halting_recording_still_writes_is_forced_to_the_disk(self):
        with Rig() as r:
            r.files.free = 150 * MIB
            r.rec.append_samples("sine", samples(2), START + 4 * NS + 500_000_000)                # written (a second has passed since the start)
            r.rec.append_samples("sine", samples(2, first=2), START + 5 * NS)                     # waits (half a second): the disk check at 5 s halts the recording
            self.assertEqual(r.rec.state, "halted")
            self.assertEqual(r.raw_bytes().count(b"\n"), 1 + 4, "the rows that waited were written when the recording stopped itself")
            syncs = r.files.ops("sync", r.stem("sine") + ".raw.csv")
            self.assertEqual(syncs[-1][2], r.raw().stat().st_size, "and forced to the disk: the last fsync covers the whole file")


class Fsync(unittest.TestCase):
    def test_every_file_is_forced_to_the_disk_when_it_is_made(self):
        clock = Clock()
        files = LoggedFiles(clock)
        with temp_home() as home:
            rec = R.Recorder.start(home, [source(), source("belt", "serial", ("Heart rate",), "bpm", 10)], clock=clock, files=files)
            try:
                made = sorted((name, size) for _, name, size, _ in files.ops("sync"))
                self.assertEqual(made, sorted([("simulated_sine.raw.csv", len(R.raw_header(1))), ("untested_serial_belt.raw.csv", len(R.raw_header(1))),
                                               ("gaps.csv", len(R._GAPS_HEADER) + 1)]), "the header of every file is on the disk before the first row")
            finally:
                rec.abandon()


class ReadRetries(unittest.TestCase):
    def test_a_file_that_is_being_replaced_is_read_after_a_short_wait_up_to_five_tries(self):
        real_open = open
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            path = Path(d) / "session.json"
            path.write_bytes(b"{}")
            for refusals, tries, outcome in ((0, 1, b"{}"), (2, 3, b"{}"), (4, 5, b"{}"), (5, 5, PermissionError), (9, 5, PermissionError)):
                for method in ("read_bytes", "open_read"):
                    calls, pauses = [], []

                    def flaky(p, mode="r", *a, **k):
                        calls.append(1)
                        if len(calls) <= refusals:
                            raise PermissionError(errno.EACCES, "in use")
                        return real_open(p, mode, *a, **k)

                    files = R.RealFiles()

                    def read_all():
                        handle = files.open_read(path)
                        try:
                            return handle.read()
                        finally:
                            handle.close()

                    with mock.patch.object(R, "open", flaky, create=True), mock.patch.object(R, "_pause", pauses.append):
                        call = (lambda: files.read_bytes(path, 100)) if method == "read_bytes" else read_all                                      # noqa: E731
                        if outcome is PermissionError:
                            with self.assertRaises(PermissionError):
                                call()
                        else:
                            self.assertEqual(call(), outcome)
                    self.assertEqual(len(calls), tries, (refusals, method))
                    self.assertEqual([round(x, 9) for x in pauses], [0.02, 0.04, 0.06, 0.08][:tries - 1], (refusals, method))
            calls, pauses = [], []
            with mock.patch.object(R, "_pause", pauses.append):
                self.assertIsNone(R.RealFiles().read_bytes(Path(d) / "none.json", 10))
                self.assertIsNone(R.RealFiles().open_read(Path(d) / "none.json"))
            self.assertEqual(pauses, [], "a file that is not there is not waited for")

    def test_a_session_that_is_read_while_its_summary_is_replaced_is_still_listed(self):
        with Rig() as r:
            real_open, state = open, {"refused": 0}

            def flaky(p, mode="r", *a, **k):
                if str(p).endswith("session.json") and state["refused"] < 2:
                    state["refused"] += 1
                    raise PermissionError(errno.EACCES, "in use")
                return real_open(p, mode, *a, **k)

            with mock.patch.object(R, "open", flaky, create=True), mock.patch.object(R, "_pause", lambda s: None):
                entries = R.list_sessions(r.home, owned=r.rec.owned_ids, now_ns=START + NS)
            self.assertEqual([(e["id"], e["state"]) for e in entries], [(r.rec.id, "recording")])
            self.assertEqual(state["refused"], 2)


class LimitsToTheByte(unittest.TestCase):
    def test_rows_that_wait_are_written_at_once_when_they_reach_exactly_the_early_limit(self):
        rows = samples(4)
        size = sum(len(R.raw_line(i, s)) for i, s in enumerate(rows))
        for limit, written in ((size, True), (size + 1, False), (size - 1, True)):
            with mock.patch.object(R, "WRITE_EARLY_BYTES", limit), Rig() as r:
                r.at(0.1)                                                                       # a tenth of a second: not due by time
                r.rec.append_samples("sine", rows)
                self.assertEqual(r.raw_bytes().count(b"\n"), 1 + (4 if written else 0), (limit, size))

    def test_a_gap_row_counts_for_the_bytes_of_a_part_and_a_gap_on_the_cut_stays_in_the_list(self):
        src = source()
        ss = samples(3)
        head = len((",".join(L.signals_header(src.channels)) + "\r\n").encode("utf-8"))
        line = lambda s: len((",".join([str(s.t_ns)] + [L.format_value(v) for v in s.values]) + "\r\n").encode("utf-8"))       # noqa: E731
        gap_row = len((str(ss[1].t_ns + 1) + ",\r\n").encode("utf-8"))
        g = gap("time_gap", ss[1].t_ns, ss[2].t_ns)
        whole = head + line(ss[0]) + line(ss[1]) + gap_row + line(ss[2])
        for limit, parts, rows in ((whole, 1, [3 + 1]), (whole - 1, 2, [2, 1])):
            with self.subTest(limit=limit):
                r, s = run_session(R, ss, [g], limits=R.PartLimits(max_rows=10 ** 9, max_cells=10 ** 9, max_bytes=limit))
                with r:
                    st = s["streams"][0]
                    self.assertEqual(st["parts"], parts)
                    names = r.signal_names()
                    sizes = [(r.dir / "signals" / n).stat().st_size for n in names]
                    self.assertTrue(all(x <= limit for x in sizes), (sizes, limit))
                    self.assertEqual([parse_file(r.dir / "signals" / n).rows for n in names], rows)
                    self.assertEqual(r.gaps_bytes().count(b"\n"), 2, "the gap is in the list in every case")

    def test_the_most_parts_is_allowed_and_one_more_is_refused_with_a_note(self):
        with mock.patch.object(L, "MAX_PARTS", 3):
            for n_rows, ok in ((6, True), (7, False)):
                with self.subTest(rows=n_rows):
                    r, s = run_session(R, samples(n_rows), limits=R.PartLimits(max_rows=2, max_cells=10 ** 9, max_bytes=10 ** 9))
                    with r:
                        st = s["streams"][0]
                        if ok:
                            self.assertEqual((st["parts"], st["notes"], r.signal_names()), (3, [], ["simulated_sine_p001.csv", "simulated_sine_p002.csv", "simulated_sine_p003.csv"]))
                        else:
                            self.assertEqual((st["parts"], st["notes"], r.signal_names()), (0, [R.NOTE_TOO_MANY_PARTS], []))

    def test_a_time_or_a_number_of_a_raw_line_is_read_up_to_two_to_the_62nd_on_each_side(self):
        big = 1 << 62
        makers = {"time": lambda v: L.Sample(v, (1.0,), 0, 5), "arrival": lambda v: L.Sample(5, (1.0,), 0, v), "device time": lambda v: L.Sample(5, (1.0,), 0, 5, None, v)}
        for name, make in makers.items():
            for value, ok in ((big, True), (big + 1, False), (-big, True), (-big - 1, False)):
                line = R.raw_line(0, make(value))[:-1]
                self.assertEqual(R.parse_raw_line(line, 1) is not None, ok, (name, value))
        self.assertTrue(R.parse_raw_line(R.raw_line(0, L.Sample(5, (1.0,), 0, 5, 10 ** 15 - 1, None))[:-1], 1) is not None)
        self.assertIsNone(R.parse_raw_line(R.raw_line(0, L.Sample(5, (1.0,), 0, 5, 10 ** 15, None))[:-1], 1), "a counter of 16 digits is not one of ours")


if __name__ == "__main__":
    unittest.main()
