"""Tests of gazewake/live_sources.py: the simulated source (exact counts of what is due at a nanosecond), the line parser (the same answer however the bytes are cut up), the
tcp_lines source (the connection goes to the address that the guard checked and to no other, receive-only, fixed sentences only) on a fake socket and on a real loopback
listener, and the registry of kinds. Synthetic data only; no real clock, no sleep, no absolute time limit: every wait is a wait for a condition with a generous bound that
only a failing test reaches. Servers are bound to 127.0.0.1 (never 0.0.0.0) on a port the system picks, and every socket is closed again.
Expectations are written out by hand (the arithmetic is in a comment), or come from independent code in this file (a hand-written number parser and a line splitter that
share nothing with the module). The central checks also run on MUTATED copies of the module source (class Mutations): each must fail on its mutant.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_live_sources.py
"""
import ast
import json
import math
import os
import random
import re
import socket
import struct
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import live_oracle as O  # noqa: E402
from gazewake import live as L, live_sources as S  # noqa: E402

SOURCE = (ROOT / "gazewake" / "live_sources.py").read_text(encoding="utf-8")
NS, T0 = O.NS, O.START


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------------------------------------
class Manual:
    """A clock that only the test moves, and the wait a source is given: it records what it was asked and moves the clock only when told to."""

    def __init__(self, t=T0, advance=False):
        self.t, self.waits, self.stopping, self.advance = t, [], False, advance

    def now_ns(self):
        return self.t

    def wait(self, seconds):
        self.waits.append(seconds)
        if self.advance:
            self.t += round(seconds * NS)
        return self.stopping

    def ctx(self, module=S, resolver=None):
        return module.Context(self.now_ns, self.wait, resolver)


def make_cfg(source):
    r = L.parse_config(json.dumps({"version": 1, "sources": [source]}))
    assert r.state == "ok", r.problems
    return r.sources[0]


def sim_cfg(rate=50, channels=None, **kw):
    channels = channels or [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 1.0, "amplitude": 2.0, "offset": 0.5}]
    return make_cfg({"id": "demo", "kind": "simulated", "rate_hz": rate, "channels": channels, **kw})


def tcp_cfg(host="127.0.0.1", port=9000, sep="comma", n=2, **kw):
    return make_cfg({"id": "lines", "kind": "tcp_lines", "host": host, "port": port, "separator": sep, "channels": [{"label": f"Ch{i}"} for i in range(1, n + 1)], **kw})


class FakeSock:
    """What recv answers, in order: bytes, an exception (raised), or nothing left (a timeout). It records every timeout and size it was given, and it refuses to send."""

    def __init__(self, script=()):
        self.script, self.timeouts, self.sizes, self.closed = list(script), [], [], 0

    def settimeout(self, t):
        self.timeouts.append(t)

    def recv(self, n):
        self.sizes.append(n)
        item = self.script.pop(0) if self.script else TimeoutError("timed out")
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self):
        self.closed += 1

    def send(self, *a, **k):
        raise AssertionError("a source must never send anything")

    sendall = sendto = sendmsg = sendfile = send


class Connector:
    def __init__(self, sock=None, error=None):
        self.sock, self.error, self.calls = sock, error, []

    def __call__(self, ip, port, timeout):
        self.calls.append((ip, port, timeout))
        if self.error is not None:
            raise self.error
        return self.sock


class Resolver:
    """Answers per call (a list of lists; the last one repeats) and remembers every name it was asked."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, name):
        self.calls.append(name)
        a = self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]
        if isinstance(a, BaseException):
            raise a
        return a


def ref_number(field: bytes):
    """The number in a field, by a hand-written state machine (nothing shared with the module): a plain finite number, or None."""
    try:
        t = field.strip(b" \t").decode("ascii")
    except UnicodeDecodeError:
        return None
    i, n = 0, len(t)
    if i < n and t[i] in "+-":
        i += 1
    d0 = i
    while i < n and t[i] in "0123456789":
        i += 1
    digits = i - d0
    if i < n and t[i] == ".":
        i += 1
        f0 = i
        while i < n and t[i] in "0123456789":
            i += 1
        digits += i - f0
    if digits == 0:
        return None
    if i < n and t[i] in "eE":
        i += 1
        if i < n and t[i] in "+-":
            i += 1
        e0 = i
        while i < n and t[i] in "0123456789":
            i += 1
        if i == e0:
            return None
    if i != n:
        return None
    v = float(t)
    return v if math.isfinite(v) else None


def ref_lines(data: bytes, sep: str, mx: int):
    """The rows and the counts that a whole stream gives when it ends after `data` (a plain splitter written from the rules in the class text)."""
    counts = {"lines": 0, "blank_lines": 0, "long_lines": 0, "cut_lines": 0}
    rows = []
    *complete, tail = data.split(b"\n")
    for raw in complete:
        line = raw[:-1] if raw.endswith(b"\r") else raw
        if len(line) > mx:
            counts["long_lines"] += 1
            continue
        fields = line.split() if sep == " " else line.split(sep.encode())
        if all(not f.strip(b" \t") for f in fields) and (sep == " " or len(fields) == 1):
            counts["blank_lines"] += 1
            continue
        counts["lines"] += 1
        rows.append(tuple(ref_number(f) for f in fields))
    if len(tail) > mx + 1 or (len(tail) == mx + 1 and not tail.endswith(b"\r")):
        counts["long_lines"] += 1
    elif tail.strip(b" \t\r"):
        counts["cut_lines"] += 1
    return rows, counts


def run_parser(M, data, sep=",", mx=S.MAX_LINE_BYTES, cuts=()):
    """Feeds `data` cut at the given places, then closes: (rows, counts)."""
    p = M.LineParser(sep, mx)
    rows, last = [], 0
    for c in sorted(set(cuts)) + [len(data)]:
        rows += p.feed(data[last:c])
        last = c
    p.close()
    return rows, p.counts


def sine(k, f=1.0, rate=50, a=2.0, off=0.5):
    return O.sine_at(k, f, rate, a, off)


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks: each is run on the real module (it must pass) and on mutated copies of the source (each mutant must fail one; class Mutations)
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_due_counts(M):
    # reading k is due at ceil(k x 1e9 / rate) ns after open: worked out by hand for three rates
    #   200 Hz: 5,000,000 ns apart.  3 Hz: 333,333,333.33 -> 333,333,334 / 666,666,667 / 1,000,000,000.  12.5 Hz: 80,000,000 ns apart.
    table = {200: [(0, 1), (4_999_999, 1), (5_000_000, 2), (9_999_999, 2), (10_000_000, 3), (10 * NS, 2001), (10 * NS - 1, 2000)],
             3: [(0, 1), (333_333_333, 1), (333_333_334, 2), (666_666_666, 2), (666_666_667, 3), (999_999_999, 3), (1_000_000_000, 4)],
             12.5: [(79_999_999, 1), (80_000_000, 2), (159_999_999, 2), (160_000_000, 3), (NS, 13)]}
    for rate, edges in table.items():
        c = Manual()
        src = M.SimulatedSource(sim_cfg(rate, [{"label": "A", "frequency_hz": 0.5}]), c.ctx(M))
        assert src.due_count(T0) == 0, "nothing is due before open()"
        src.open()
        assert src.due_count(T0 - 1) == 0
        for elapsed, count in edges:
            assert src.due_count(T0 + elapsed) == count, (rate, elapsed, src.due_count(T0 + elapsed), count)
        for k in range(1, 60):
            t = src.due_time_ns(k)
            assert src.due_count(t) == k + 1 and src.due_count(t - 1) == k, (rate, k)
    # through read(): one reading on the boundary, none one nanosecond before it
    c = Manual()
    src = M.SimulatedSource(sim_cfg(200), c.ctx(M))
    src.open()
    assert len(src.read(0.25)) == 1, "reading 0 is due at once"
    c.t = T0 + 4_999_999
    assert src.read(0.25) == [] and c.waits[-1] == 1e-9, (c.waits, "waits for exactly the time to the next reading")
    c.t = T0 + 5_000_000
    got = src.read(0.25)
    assert len(got) == 1 and abs(got[0].values[0] - sine(1, rate=200)) < 1e-9, got


def chk_catch_up(M):
    c = Manual()
    src = M.SimulatedSource(sim_cfg(100), c.ctx(M), catch_up_s=10.0)
    src.open()
    src.read(0.25)                                                              # reading 0
    c.t = T0 + 3600 * NS                                                        # the PC slept for an hour: 360,001 readings are due, 1 was made
    got = src.read(0.25)
    assert len(got) == 1000, len(got)                                           # 10 s x 100 Hz
    assert abs(got[0].values[0] - sine(360_001 - 1000, rate=100)) < 1e-6, "the numbering goes on: the newest readings are the ones made"
    assert src.counters() == {"made": 1001, "skipped": 360_001 - 1 - 1000}, src.counters()


def chk_line_parser(M):
    p = M.LineParser(",", 8192)
    assert p.feed(b"1.5,2") == [] and p.feed(b"5\n") == [(1.5, 25.0)], "a line is complete only at its end"
    p = M.LineParser(",", 8192)
    assert p.feed(b"1,2\r") == [] and p.feed(b"\n3,4\r\n") == [(1.0, 2.0), (3.0, 4.0)], "CRLF may be cut between the two bytes"
    p = M.LineParser(",", 5)                                                    # the limit counts the content, not the line end
    rows = p.feed(b"12345\n123456\n1234\r\n12345\r\n123456\r\n")
    assert rows == [(12345.0,), (1234.0,), (12345.0,)] and p.counts["long_lines"] == 2, (rows, p.counts)
    p = M.LineParser(",", 5)                                                    # the limit also holds for a line that arrives in pieces: a held CR may still be the line end
    assert p.feed(b"12345\r") == [] and p.feed(b"\n") == [(12345.0,)] and p.counts["long_lines"] == 0
    assert p.feed(b"123456") == [] and p.feed(b"\n") == [] and p.counts["long_lines"] == 1, p.counts
    p = M.LineParser(",", 5)                                                    # an overlong line over several pieces: dropped once, the next line is read
    got = p.feed(b"1111") + p.feed(b"1111") + p.feed(b"1111") + p.feed(b"11\n7\n")
    assert got == [(7.0,)] and p.counts["long_lines"] == 1, (got, p.counts)
    p = M.LineParser(",", 8192)                                                 # the end of the connection drops a last line that has no end
    assert p.feed(b"1,2\n3,") == [(1.0, 2.0)] and p.close() is True and p.counts["cut_lines"] == 1 and p.counts["lines"] == 1
    for text, want in ((b"1_0", None), (b"nan", None), (b"inf", None), (b"1e400", None), (b"-1e400", None), (b"1,5", None), (b"", None), (b" 7 ", 7.0), (b".5", 0.5), (b"5.", 5.0),
                       (b"+2", 2.0), (b"1E-3", 0.001), (b"\xef\xbc\x91", None), (b"\xd9\xa3", None), (b"0x10", None), (b"1e", None)):
        assert M.parse_field(text) == want, (text, M.parse_field(text), want)
    assert M.split_fields(b"1  2\t3 ", " ") == [b"1", b"2", b"3"] and M.split_fields(b"1,,2", ",") == [b"1", b"", b"2"]


def chk_connect_target(M):
    # a private address is connected to as it is; a name is looked up once and the connector gets the ADDRESS, never the name
    conn = Connector(FakeSock())
    src = M.TcpLinesSource(tcp_cfg("device.example.test", 4321), Manual().ctx(M, Resolver(["192.168.1.7"], ["8.8.8.8"])), connector=conn)
    try:
        src.open()
    except M.SourceProblem as e:
        raise AssertionError(f"a name that resolves to a private address was refused: {e.code}") from None
    assert [c[:2] for c in conn.calls] == [("192.168.1.7", 4321)], conn.calls
    # a name that resolves to a public address never reaches a socket, and the problem is final
    conn = Connector(FakeSock())
    res = Resolver(["8.8.8.8"])
    src = M.TcpLinesSource(tcp_cfg("device.example.test", 4321), Manual().ctx(M, res), connector=conn)
    try:
        src.open()
    except M.SourceProblem as e:
        assert e.code == "not_local" and e.retry is False and conn.calls == [], (e.code, conn.calls)
    else:
        raise AssertionError("a public address was accepted")
    # a name that is not found is tried again later, and no socket is made
    conn = Connector(FakeSock())
    src = M.TcpLinesSource(tcp_cfg("device.example.test", 4321), Manual().ctx(M, Resolver(OSError("no such host"))), connector=conn)
    try:
        src.open()
    except M.SourceProblem as e:
        assert e.code == "name_not_found" and e.retry is True and conn.calls == [], (e.code, conn.calls)
    else:
        raise AssertionError("a name that was not found was accepted")
    # one public address among private ones refuses the name too
    conn = Connector(FakeSock())
    src = M.TcpLinesSource(tcp_cfg("device.example.test", 4321), Manual().ctx(M, Resolver(["10.0.0.5", "1.1.1.1"])), connector=conn)
    try:
        src.open()
    except M.SourceProblem as e:
        assert e.code == "not_local" and conn.calls == []
    else:
        raise AssertionError("a mixed answer was accepted")
    # nothing is ever sent
    sock = FakeSock([b"1,2\n"])
    src = M.TcpLinesSource(tcp_cfg("127.0.0.1", 4321), Manual().ctx(M), connector=Connector(sock))
    src.open()
    assert src.read(0.1) == [(1.0, 2.0)]
    src.close()
    assert sock.closed >= 1


def chk_read_errors(M):
    def source(*script):
        sock = FakeSock(script)
        src = M.TcpLinesSource(tcp_cfg("127.0.0.1", 4321), Manual().ctx(M), connector=Connector(sock))
        src.open()
        return src, sock

    src, sock = source()
    try:
        got = src.read(0.05)
    except M.SourceProblem as e:
        raise AssertionError(f"a timeout was reported as a problem: {e.code}") from None
    assert got == [] and sock.timeouts == [0.05] and sock.sizes == [M.MAX_READ_BYTES], (sock.timeouts, sock.sizes)
    src, sock = source(ConnectionResetError("SENTINEL 10.1.2.3:99"))
    for exc, code in ((ConnectionResetError("SENTINEL 10.1.2.3:99"), "reset"), (OSError("SENTINEL"), "lost"), (b"", "closed")):
        src, sock = source(exc)
        try:
            src.read(0.05)
        except M.SourceProblem as e:
            assert e.code == code and e.retry is True and "SENTINEL" not in str(e) and sock.closed >= 1, (code, e.code)
        else:
            raise AssertionError(f"{code} was not reported")
    src, sock = source(b"1,2\n3,")                                              # a partial line at the end of the connection is dropped, and counted
    assert src.read(0.05) == [(1.0, 2.0)]
    src._sock.script.append(b"")
    try:
        src.read(0.05)
    except M.SourceProblem as e:
        assert e.code == "closed"
    assert src.counters()["cut_lines"] == 1 and src.counters()["bytes"] == 6, src.counters()


CENTRAL = {"due_counts": chk_due_counts, "catch_up": chk_catch_up, "line_parser": chk_line_parser, "connect_target": chk_connect_target, "read_errors": chk_read_errors}

# (central check, text in the source, what to put in its place): each change is a mistake that a plausible edit could make
MUTATIONS = [
    ("due_counts", "(now_ns - self._t0) * self._num // (NS * self._den) + 1", "(now_ns - self._t0) * self._num // (NS * self._den)"),
    ("due_counts", "(now_ns - self._t0) * self._num // (NS * self._den) + 1", "round((now_ns - self._t0) * self._num / (NS * self._den)) + 1"),
    ("due_counts", "return self._t0 + -(-(k * NS * self._den) // self._num)", "return self._t0 + (k * NS * self._den) // self._num"),
    ("due_counts", "if self._t0 is None or now_ns < self._t0:", "if self._t0 is None or now_ns <= self._t0:"),
    ("due_counts", "(self.due_time_ns(self._next) - now) / NS)", "(self.due_time_ns(self._next) - now) / NS * 2)"),
    ("catch_up", "if due - first > self._cap:", "if False:"),
    ("catch_up", "first = due - self._cap", "first = first + self._cap"),
    ("line_parser", "self._hold(data[pos:])", "self._complete(data[pos:], out)"),
    ("line_parser", "if line.endswith(b\"\\r\"):\n            line = line[:-1]", "if False:\n            line = line[:-1]"),
    ("line_parser", "if len(line) > self._max:", "if len(line) >= self._max:"),
    ("line_parser", "if len(buf) > self._max + 1 or (len(buf) == self._max + 1 and buf[-1] != 13):", "if len(buf) > self._max:"),
    ("line_parser", "self._skipping = False                                      # the end of an overlong line, already counted", "pass"),
    ("line_parser", "rb\"[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?\"", "rb\"[+-]?(?:[0-9_]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?\""),
    ("line_parser", "return f if math.isfinite(f) else None", "return f"),
    ("line_parser", "raw = raw.strip(b\" \\t\")\n    if not _NUMBER", "if not _NUMBER"),
    ("line_parser", "cut = bool(self._buf.strip(b\" \\t\\r\"))", "cut = False"),
    ("connect_target", "self._sock = (self._connector or _connect)(ip, port, per_try)", "self._sock = (self._connector or _connect)(self._host, port, per_try)"),
    ("connect_target", "targets = live.connect_targets(self._host, self._port, self._ctx.resolver)", "targets = [(self._host, self._port)]"),
    ("connect_target", "self._connects += 1\n        self._parser.reset()", "self._connects += 1\n        self._sock.sendall(b\"hello\")\n        self._parser.reset()"),
    ("connect_target", "raise SourceProblem(_LIVE_TO_PROBLEM.get(e.code, \"bad_settings\")) from None", "targets = [(self._host, self._port)]"),
    ("read_errors", "except TimeoutError:\n            return []", "except TimeoutError:\n            raise SourceProblem(\"lost\") from None"),
    ("read_errors", "        except ConnectionResetError:\n            self._drop_connection()\n            raise SourceProblem(\"reset\") from None", "        except ConnectionResetError:\n            return []"),
    ("read_errors", "        if not data:\n            self._drop_connection()\n            raise SourceProblem(\"closed\")", "        if not data:\n            return []"),
    ("read_errors", "sock.settimeout(max(MIN_WAIT_S, min(_seconds(max_wait_s), 60.0)))", "sock.settimeout(10.0)"),
    ("read_errors", "data = sock.recv(self._max_read)", "data = sock.recv(1 << 20)"),
    ("read_errors", "            self._drop_connection()\n            raise SourceProblem(\"lost\") from None\n        if not data:", "            raise SourceProblem(\"lost\") from None\n        if not data:"),
]


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.live_sources_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module
    try:
        exec(compile(SOURCE.replace(needle, replacement), "live_sources_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


class Mutations(unittest.TestCase):
    """The checks are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(S)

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
# the fixed sentences
# ---------------------------------------------------------------------------------------------------------------------------------
PATH_LIKE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private|dev)/)")
IP_LIKE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\b[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){3,}\b|:\d{2,5}\b")
UUID_LIKE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DEVICE_CLAIM = re.compile(r"(?<!not yet )(?<!not )\b(?:works?\s+with|supports?|supported|compatible|tested\s+with|certified|verified|validated|guaranteed|approved)\b", re.IGNORECASE)
PRODUCTS = re.compile(r"\b(?:neon|pupil|empatica|polar|garmin|fitbit|apple|samsung|shimmer|muse|emotiv|openbci|arduino|esp32|raspberry|tobii|biopac|e4|h10|companion|labrecorder)\b", re.IGNORECASE)

PINNED = {
    "refused": "The device did not accept the connection. Check that it is switched on and sending.",
    "timed_out": "The device did not answer in time.",
    "unreachable": "The device could not be reached on the network.",
    "closed": "The device closed the connection.",
    "reset": "The connection to the device was reset.",
    "lost": "The connection to the device was lost.",
    "name_not_found": "The name of the device could not be found on this network.",
    "not_local": "That address is not on this PC or its local network, so GazeWake does not connect to it.",
    "not_set_up": "This kind of source is not set up on this PC.",
    "bad_settings": "The settings of this source are not usable.",
    "unexpected": "The source stopped after a problem that GazeWake did not expect.",
}


class Sentences(unittest.TestCase):
    def test_every_sentence_is_pinned_word_for_word(self):
        self.assertEqual(S.PROBLEM_TEXT, PINNED, "a deliberate change of wording needs the literals of this test edited too")

    def test_every_sentence_is_plain_and_safe(self):
        texts = list(S.PROBLEM_TEXT.values())
        contract.assert_ok(contract.check_banned_words(texts, where="source problem"))
        contract.assert_ok(contract.check_hedged(texts, where="source problem"))
        for t in texts:
            self.assertIsNone(PATH_LIKE.search(t), t)
            self.assertIsNone(IP_LIKE.search(t), t)
            self.assertIsNone(UUID_LIKE.search(t), t)
            self.assertIsNone(DEVICE_CLAIM.search(t), t)
            self.assertIsNone(PRODUCTS.search(t), t)
            self.assertTrue(t[0].isupper() and t.endswith(".") and t.isascii() and "Traceback" not in t, t)
        self.assertTrue(contract.check_banned_words(["The belt shows how stressed the person felt."]), "the lint finds what it is for")

    def test_retry_rules(self):
        self.assertEqual(set(S.PROBLEM_RETRY), set(S.PROBLEM_TEXT))
        self.assertEqual({k for k, v in S.PROBLEM_RETRY.items() if not v}, {"not_local", "not_set_up", "bad_settings"}, "only what waiting cannot cure is final")
        for code in S.PROBLEM_TEXT:
            e = S.SourceProblem(code)
            self.assertEqual((str(e), e.text, e.code, e.retry), (PINNED[code], PINNED[code], code, S.PROBLEM_RETRY[code]))
        self.assertTrue(S.SourceProblem("lost", retry=False).retry is False)
        with self.assertRaises(ValueError):
            S.SourceProblem("a code nobody knows")

    def test_the_text_constants_of_the_module_have_no_banned_word_and_no_device_claim(self):
        tree = ast.parse(SOURCE)
        texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value.split()) >= 4]
        self.assertGreater(len(texts), 12)
        contract.assert_ok(contract.check_banned_words(texts, where="live_sources.py"))
        for t in texts:
            self.assertIsNone(UUID_LIKE.search(t), t)


# ---------------------------------------------------------------------------------------------------------------------------------
# the simulated source
# ---------------------------------------------------------------------------------------------------------------------------------
class Simulated(unittest.TestCase):
    def test_the_values_are_the_waves_of_the_independent_oracle(self):
        chans = [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 1.0, "amplitude": 2.0, "offset": 0.5},
                 {"label": "Ramp", "wave": "ramp", "frequency_hz": 2.0, "amplitude": 3.0, "offset": -1.0},
                 {"label": "Square", "wave": "square", "frequency_hz": 1.0, "amplitude": 1.5, "offset": 0.0},
                 {"label": "Flat", "wave": "constant", "amplitude": 4.0, "offset": 1.0}]
        c = Manual()
        src = S.SimulatedSource(sim_cfg(50, chans), c.ctx())
        src.open()
        got = []
        for k in range(300):
            c.t = T0 + k * 20_000_000
            got += src.read(0.25)
        self.assertEqual(len(got), 300)
        for k, r in enumerate(got):
            self.assertIsInstance(r, L.Reading)
            self.assertIsNone(r.device_seq)
            self.assertAlmostEqual(r.values[0], O.sine_at(k, 1.0, 50, 2.0, 0.5), places=9)
            self.assertAlmostEqual(r.values[1], O.ramp_at(k, 2.0, 50, 3.0, -1.0), places=9)
            self.assertEqual(r.values[2], O.square_at(k, 1.0, 50, 1.5, 0.0))
            self.assertEqual(r.values[3], 5.0)
        self.assertEqual(src.counters(), {"made": 300, "skipped": 0})

    def test_what_is_due_at_the_edge_of_a_period(self):
        chk_due_counts(S)

    def test_ten_seconds_at_200_hz_in_steps_of_one_millisecond(self):
        # reading k is due at 5 ms x k: after exactly 10 s that is readings 0 .. 2000 = 2001; one nanosecond sooner: 2000
        c = Manual()
        src = S.SimulatedSource(sim_cfg(200), c.ctx())
        src.open()
        total = 0
        for ms in range(0, 10_000):
            c.t = T0 + ms * 1_000_000
            total += len(src.read(0.25))
        self.assertEqual(total, 2000, "the elapsed time of the last step is 9.999 s")
        c.t = T0 + 10 * NS - 1
        self.assertEqual(len(src.read(0.25)), 0)
        c.t = T0 + 10 * NS
        self.assertEqual(len(src.read(0.25)), 1)
        self.assertEqual(src.counters()["made"], 2001)

    def test_it_waits_for_the_time_to_the_next_reading_and_no_longer_than_it_is_told(self):
        c = Manual()
        src = S.SimulatedSource(sim_cfg(200), c.ctx())
        src.open()
        self.assertEqual(len(src.read(0.25)), 1)
        c.t = T0 + 1_000_000                                                    # 1 ms into a period of 5 ms: 4 ms to wait
        self.assertEqual(src.read(0.25), [])
        self.assertEqual(c.waits, [0.004])
        self.assertEqual(src.read(0.002), [])                                   # told to wait at most 2 ms
        self.assertEqual(c.waits, [0.004, 0.002])
        c.waits.clear()
        for junk in (0, -1, float("nan"), float("inf"), None, True, "1"):       # nothing usable: it does not wait at all (and never raises)
            self.assertEqual(src.read(junk), [], junk)
        self.assertEqual(c.waits, [])

    def test_a_wait_that_ends_the_period_gives_the_reading_and_a_stop_gives_nothing(self):
        c = Manual(advance=True)
        src = S.SimulatedSource(sim_cfg(200), c.ctx())
        src.open()
        src.read(0.25)
        got = src.read(0.25)                                                    # the wait moves the manual clock by the 5 ms it was asked for
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0].values[0], sine(1, rate=200), places=9)
        c.stopping = True
        c.advance = False
        before = c.t
        self.assertEqual(src.read(0.25), [])
        self.assertEqual(c.t, before)
        self.assertEqual(src.counters()["made"], 2)

    def test_a_pc_that_slept_makes_only_the_newest_readings(self):
        chk_catch_up(S)

    def test_the_default_cap_of_a_catch_up_is_ten_seconds(self):
        """The cap that a source gets when nobody names one (what the hub uses): 10 s of readings, at 100 Hz 1,000 readings, after a PC that slept for an hour."""
        self.assertEqual(S.CATCH_UP_S, 10.0)
        c = Manual()
        src = S.SimulatedSource(sim_cfg(100), c.ctx())
        src.open()
        self.assertEqual(len(src.read(0.25)), 1)
        c.t = T0 + 3600 * NS
        self.assertEqual(len(src.read(0.25)), 1000)
        self.assertEqual(src.counters(), {"made": 1001, "skipped": 360_001 - 1 - 1000})

    def test_the_cap_of_a_catch_up_is_exact_on_both_sides(self):
        # 100 Hz and a catch-up of 10 s: at most 1,000 readings in one read. Reading 0 is made at once; then `jump` readings are due (reading k is due at 10 ms x k)
        for jump, returned, skipped in ((999, 999, 0), (1000, 1000, 0), (1001, 1000, 1), (1002, 1000, 2)):
            c = Manual()
            src = S.SimulatedSource(sim_cfg(100), c.ctx(), catch_up_s=10.0)
            src.open()
            self.assertEqual(len(src.read(0.25)), 1)
            c.t = T0 + jump * 10_000_000 + 1
            got = src.read(0.25)
            self.assertEqual((len(got), src.counters()["skipped"]), (returned, skipped), jump)
            self.assertEqual(src.counters()["made"], 1 + returned)
            self.assertAlmostEqual(got[-1].values[0], sine(jump, rate=100), places=9, msg="the newest reading is always the one that is due")

    def test_open_starts_the_numbering_again_and_a_closed_source_is_lost(self):
        c = Manual()
        src = S.SimulatedSource(sim_cfg(50), c.ctx())
        with self.assertRaises(S.SourceProblem) as cm:
            src.read(0.25)
        self.assertEqual((cm.exception.code, cm.exception.retry), ("lost", True))
        src.open()
        a = src.read(0.25)
        c.t += 3 * NS
        src.close()
        with self.assertRaises(S.SourceProblem):
            src.read(0.25)
        src.open()                                                              # a reconnect: numbering from 0 at the new open time
        b = src.read(0.25)
        self.assertEqual([r.values for r in a], [r.values for r in b])
        self.assertEqual(src.due_count(c.t), 1)

    def test_a_source_that_cannot_be_made_says_so_in_a_fixed_sentence(self):
        c = Manual()
        good = sim_cfg(50)
        for bad in (tcp_cfg(), good._replace(rate_hz=None), good._replace(settings={}), good._replace(settings={"waves": ()})):
            with self.assertRaises(S.SourceProblem) as cm:
                S.SimulatedSource(bad, c.ctx())
            self.assertEqual(cm.exception.code, "bad_settings")
        for catch in (0, -1, 3601):
            with self.assertRaises(S.SourceProblem):
                S.SimulatedSource(good, c.ctx(), catch_up_s=catch)

    def test_the_time_basis_is_arrival_and_there_is_no_device_clock(self):
        src = S.SimulatedSource(sim_cfg(50), Manual().ctx())
        self.assertEqual((src.time_basis, src.device_clock, src.offset_ns), ("arrival", None, 0))


# ---------------------------------------------------------------------------------------------------------------------------------
# the number grammar and the line parser
# ---------------------------------------------------------------------------------------------------------------------------------
class Numbers(unittest.TestCase):
    TABLE = [
        (b"0", 0.0), (b"1", 1.0), (b"-1.5", -1.5), (b"+2", 2.0), (b".5", 0.5), (b"5.", 5.0), (b"1e3", 1000.0), (b"1E-3", 0.001), (b"1e+2", 100.0), (b"  7  ", 7.0), (b"\t7\t", 7.0),
        (b"0007", 7.0), (b"1e-400", 0.0), (b"123456789012345678901234567890", 1.2345678901234568e29),
        (b"", None), (b" ", None), (b".", None), (b"+", None), (b"-", None), (b"e5", None), (b"1e", None), (b"1e+", None), (b"--1", None), (b"+-1", None), (b"1.2.3", None),
        (b"nan", None), (b"NaN", None), (b"inf", None), (b"-inf", None), (b"Infinity", None), (b"1_0", None), (b"1,5", None), (b"0x10", None), (b"1 2", None), (b"1e5.5", None),
        (b"1e400", None), (b"-1e400", None), (b"9" * 400, None), (b"abc", None), (b"1.5abc", None), (b"1.5\x00", None),
        ("\uff11\uff12".encode("utf-8"), None), ("\u0663".encode("utf-8"), None), (b"\xef\xbb\xbf1.5", None), (b"\xff", None), (b"1\xe2\x82\xac", None),
    ]

    def test_the_grammar_table(self):
        for raw, want in self.TABLE:
            with self.subTest(raw=raw[:30]):
                self.assertEqual(S.parse_field(raw), want)
                self.assertEqual(ref_number(raw), want, "the hand-written state machine of this test agrees")

    def test_the_decisions_are_the_ones_the_module_text_names(self):
        # nan, inf, a number too large for a float, an empty field and anything with other characters become an empty value; underflow is a legitimate 0.0
        for raw in (b"nan", b"inf", b"1e400", b"", b"x"):
            self.assertIsNone(S.parse_field(raw))
        self.assertEqual(S.parse_field(b"1e-400"), 0.0)
        self.assertEqual(S.parse_field(b" -0 "), 0.0)
        self.assertTrue(math.copysign(1.0, S.parse_field(b"-0")) < 0)

    def test_the_fields_of_a_line(self):
        self.assertEqual(S.split_fields(b"1,,2,", ","), [b"1", b"", b"2", b""])
        self.assertEqual(S.split_fields(b"1;2", ";"), [b"1", b"2"])
        self.assertEqual(S.split_fields(b"1\t\t2", "\t"), [b"1", b"", b"2"])
        self.assertEqual(S.split_fields(b"  1 \t 2   3  ", " "), [b"1", b"2", b"3"], "a run of spaces and tabs is ONE separator for the space")
        self.assertEqual(S.split_fields(b"", ","), [b""])
        self.assertEqual(S.split_fields(b"   ", " "), [])

    def test_the_separators_of_live_json_are_the_ones_the_parser_takes(self):
        for name, ch in L.SEPARATORS.items():
            p = S.LineParser(ch)
            line = {"comma": b"1,2\n", "semicolon": b"1;2\n", "tab": b"1\t2\n", "space": b"1 2\n"}[name]
            self.assertEqual(p.feed(line), [(1.0, 2.0)], name)
        for bad in (";;", "", "x", None, 1, "\n"):
            with self.assertRaises(S.SourceProblem):
                S.LineParser(bad)
        for bad in (0, -1, True, 1 << 21, 1.5):
            with self.assertRaises(S.SourceProblem):
                S.LineParser(",", bad)


class Lines(unittest.TestCase):
    def test_the_central_cases(self):
        chk_line_parser(S)

    def test_blank_lines_and_wrong_numbers_of_fields(self):
        p = S.LineParser(",")
        rows = p.feed(b"\n\r\n  \n1,2\n,\n\n3,4,5\n")
        self.assertEqual(rows, [(1.0, 2.0), (None, None), (3.0, 4.0, 5.0)])
        self.assertEqual(p.counts, {"lines": 3, "blank_lines": 4, "long_lines": 0, "cut_lines": 0})
        # the number of fields is the stream's business: a wrong number is refused and counted there
        s = L.Stream(2)
        out = s.feed(rows, T0)
        self.assertEqual(len(out), 2)
        self.assertEqual(s.counters()["rejected"], 1)
        self.assertEqual(s.counters()["nonfinite"], 2)
        self.assertTrue(out[1].flags & L.FLAG_NONFINITE)

    def test_a_multibyte_character_cut_in_the_middle_makes_one_empty_value(self):
        euro = "\u20ac".encode("utf-8")                                           # three bytes
        for cut in range(1, len(euro)):
            p = S.LineParser(",")
            rows = p.feed(b"1,2" + euro[:cut]) + p.feed(euro[cut:] + b"\n")
            self.assertEqual(rows, [(1.0, None)], cut)

    def test_lines_at_the_limit_on_both_sides_however_they_are_cut(self):
        for mx in (5, 20):
            for ending in (b"\n", b"\r\n"):
                ok, long_ = b"1" * mx, b"1" * (mx + 1)
                data = ok + ending + long_ + ending + ok + ending
                want_rows, want_counts = ref_lines(data, ",", mx)
                self.assertEqual(want_counts["long_lines"], 1)
                self.assertEqual(len(want_rows), 2)
                for cuts in [()] + [(i,) for i in range(1, len(data))] + [tuple(range(1, len(data)))]:
                    with self.subTest(mx=mx, ending=ending, cuts=cuts if len(cuts) < 3 else "every byte"):
                        rows, counts = run_parser(S, data, ",", mx, cuts)
                        self.assertEqual((rows, counts), (want_rows, want_counts))

    def test_the_default_limit_is_a_line_of_8192_bytes(self):
        ok = b"1," * 4096                                                          # 8192 bytes: 4097 fields, the last one empty
        rows, counts = run_parser(S, ok + b"\n", ",")
        self.assertEqual((len(rows), len(rows[0]), counts["long_lines"]), (1, 4097, 0))
        rows, counts = run_parser(S, ok + b"1\n", ",")
        self.assertEqual((rows, counts["long_lines"]), ([], 1))
        self.assertEqual(S.MAX_LINE_BYTES, 8192)

    def test_an_overlong_line_is_never_held(self):
        p = S.LineParser(",", 100)
        for _ in range(500):
            p.feed(b"1234567890" * 100)
            self.assertLessEqual(len(p._buf), 102)
        self.assertEqual(p.counts["long_lines"], 1)
        self.assertEqual(p.feed(b"\n5,6\n"), [(5.0, 6.0)])

    def test_the_end_of_the_connection(self):
        p = S.LineParser(",")
        p.feed(b"1,2\n3,")
        self.assertTrue(p.close())
        self.assertFalse(p.close(), "closing twice counts nothing twice")
        self.assertEqual(p.counts["cut_lines"], 1)
        p = S.LineParser(",")
        p.feed(b"1,2\r")                                                         # a line end that never completed: the line is cut, not read
        self.assertTrue(p.close())
        p = S.LineParser(",")
        p.feed(b"\r")
        self.assertFalse(p.close(), "a lone CR is not a line")
        p = S.LineParser(",")
        p.feed(b"  \t")
        self.assertFalse(p.close())
        p = S.LineParser(",", 4)
        p.feed(b"123456789")                                                     # the overlong line was counted when it passed the limit, not again at the end
        self.assertFalse(p.close())
        self.assertEqual(p.counts, {"lines": 0, "blank_lines": 0, "long_lines": 1, "cut_lines": 0})
        p = S.LineParser(",")
        p.feed(b"1,")
        p.reset()                                                                # a new connection starts clean
        self.assertEqual(p.feed(b"2,3\n"), [(2.0, 3.0)])

    def test_the_same_answer_however_the_bytes_are_cut(self):
        rng = random.Random(20260101)
        pieces = [b"0", b"1", b"7", b"9", b".", b",", b",", b"\n", b"\n", b"\r", b" ", b"\t", b"e", b"-", b"+", b"x", b";", "\u20ac".encode(), b"\xff", b"1.5", b"22,3", b"\r\n", b"nan"]
        for case in range(400):
            sep = rng.choice(list(L.SEPARATORS.values()))
            mx = rng.choice((3, 6, 12, 40, 8192))
            data = b"".join(rng.choice(pieces) for _ in range(rng.randint(0, 120)))
            want = ref_lines(data, sep, mx)
            cuts = tuple(rng.randint(0, len(data)) for _ in range(rng.choice((0, 1, 3, 10, 40))))
            for how in (cuts, tuple(range(len(data)))):
                got = run_parser(S, data, sep, mx, how)
                self.assertEqual(got, want, (case, sep, mx, data, how if len(how) < 12 else "every byte"))

    def test_a_reader_that_reads_bytes_one_at_a_time_gets_every_line_once(self):
        data = b"1,2\r\n3,4\n\n5,6\r\n"
        p = S.LineParser(",")
        rows = []
        for i in range(len(data)):
            rows += p.feed(data[i:i + 1])
        self.assertEqual(rows, [(1.0, 2.0), (3.0, 4.0), (5.0, 6.0)])


# ---------------------------------------------------------------------------------------------------------------------------------
# tcp_lines on a fake socket: what is connected to, what is said when it fails
# ---------------------------------------------------------------------------------------------------------------------------------
class Sequence:
    """A connector that answers its calls from a list: an exception is raised, anything else is the socket."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def __call__(self, ip, port, timeout):
        self.calls.append((ip, port, timeout))
        out = self.outcomes[min(len(self.calls) - 1, len(self.outcomes) - 1)]
        if isinstance(out, BaseException):
            raise out
        return out


class TcpFake(unittest.TestCase):
    def test_the_connection_goes_to_the_checked_address(self):
        chk_connect_target(S)

    def test_a_name_with_several_addresses_is_tried_on_each_in_the_order_given(self):
        """On Windows 'localhost' answers '::1' first; a device that listens on 127.0.0.1 is reached on the second address (the first is refused)."""
        sock = FakeSock([b"1,2\n"])
        conn = Sequence(ConnectionRefusedError(10061, "SENTINEL"), sock)
        src = S.TcpLinesSource(tcp_cfg("localhost", 4321), Manual().ctx(S, Resolver(["::1", "127.0.0.1"])), connector=conn, connect_timeout_s=3.0)
        src.open()
        self.assertEqual(conn.calls, [("::1", 4321, 1.5), ("127.0.0.1", 4321, 1.5)], "each try gets its share of the wait: the whole wait stays one connect timeout")
        self.assertEqual(src.read(0.1), [(1.0, 2.0)])
        self.assertEqual(src.counters()["connects"], 1, "one connection, however many tries it took")
        # the first address works: the second is never tried
        conn = Sequence(FakeSock(), FakeSock())
        S.TcpLinesSource(tcp_cfg("localhost", 4321), Manual().ctx(S, Resolver(["::1", "127.0.0.1"])), connector=conn).open()
        self.assertEqual([c[:2] for c in conn.calls], [("::1", 4321)])

    def test_when_every_address_fails_the_problem_is_the_first_one_and_no_text_comes_out(self):
        for outcomes, code in (((ConnectionRefusedError(10061, "SENTINEL"),), "refused"), ((TimeoutError("SENTINEL"), ConnectionRefusedError("SENTINEL")), "timed_out"),
                               ((ConnectionRefusedError("SENTINEL"), OSError(10051, "SENTINEL")), "refused")):
            conn = Sequence(*outcomes)
            src = S.TcpLinesSource(tcp_cfg("localhost", 4321), Manual().ctx(S, Resolver(["::1", "127.0.0.1"])), connector=conn)
            with self.assertRaises(S.SourceProblem) as cm:
                src.open()
            e = cm.exception
            self.assertEqual((e.code, e.retry, str(e)), (code, True, PINNED[code]))
            self.assertEqual(len(conn.calls), 2, "both addresses were tried")
            self.assertNotIn("SENTINEL", repr(e) + str(e))
            self.assertIsNone(e.__cause__)
            self.assertTrue(e.__suppress_context__)
            self.assertEqual(src.counters()["connects"], 0)

    def test_at_most_four_addresses_are_tried_and_a_public_one_among_them_stops_everything(self):
        many = ["10.0.0.%d" % i for i in range(1, 7)]
        conn = Sequence(ConnectionRefusedError("x"))
        src = S.TcpLinesSource(tcp_cfg("device.example.test", 7), Manual().ctx(S, Resolver(many)), connector=conn, connect_timeout_s=2.0)
        with self.assertRaises(S.SourceProblem):
            src.open()
        self.assertEqual(conn.calls, [("10.0.0.%d" % i, 7, 0.5) for i in range(1, 5)], "four tries, each with a quarter of the wait")
        conn = Sequence(FakeSock())
        src = S.TcpLinesSource(tcp_cfg("device.example.test", 7), Manual().ctx(S, Resolver(["10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4", "8.8.8.8"])), connector=conn)
        with self.assertRaises(S.SourceProblem) as cm:
            src.open()
        self.assertEqual((cm.exception.code, cm.exception.retry, conn.calls), ("not_local", False, []), "one public answer refuses the name, also beyond the four that would be tried")

    def test_the_address_that_is_about_to_be_used_is_checked_once_more(self):
        """If the look-up layer ever handed back a public address, the source must still refuse it and never call the connector (the one line that stands between the name and
        the internet)."""
        for answer in ([("8.8.8.8", 5000)], [("10.0.0.1", 5000), ("8.8.8.8", 5000)], [("fe80::1%5", 5000), ("2001:db8::1", 5000)]):
            conn = Sequence(FakeSock())
            with mock.patch.object(S.live, "connect_targets", return_value=answer):
                src = S.TcpLinesSource(tcp_cfg("10.0.0.1", 5000), Manual().ctx(S), connector=conn)
                with self.assertRaises(S.SourceProblem) as cm:
                    src.open()
            self.assertEqual((cm.exception.code, cm.exception.retry, conn.calls), ("not_local", False, []), answer)

    def test_an_address_written_out_is_connected_to_as_it_is(self):
        for host, port in (("127.0.0.1", 9000), ("192.168.1.50", 1), ("10.255.255.255", 65535), ("172.16.0.1", 80), ("169.254.1.1", 5), ("::1", 7), ("fd00::5", 8)):
            conn = Connector(FakeSock())
            res = Resolver(["8.8.8.8"])
            src = S.TcpLinesSource(tcp_cfg(host, port), Manual().ctx(resolver=res), connector=conn)
            src.open()
            self.assertEqual(conn.calls, [(host, port, S.CONNECT_TIMEOUT_S)])
            self.assertEqual(res.calls, [], "an address is not looked up")

    def test_a_name_is_looked_up_once_in_lower_case_and_the_first_answer_is_used(self):
        conn = Connector(FakeSock())
        res = Resolver(["192.168.1.7", "192.168.1.8"], ["8.8.8.8"])
        src = S.TcpLinesSource(tcp_cfg("Lab-Box.Local", 4321), Manual().ctx(resolver=res), connector=conn)
        src.open()
        self.assertEqual(res.calls, ["lab-box.local"])
        self.assertEqual([c[:2] for c in conn.calls], [("192.168.1.7", 4321)], "never the name, and not the address of a second look-up")

    def test_a_reconnect_checks_the_address_again(self):
        # the second look-up answers with a public address: the second open() must refuse it (a name that now points outside is not trusted)
        conn = Connector(FakeSock())
        res = Resolver(["192.168.1.7"], ["8.8.8.8"])
        src = S.TcpLinesSource(tcp_cfg("lab-box.local", 4321), Manual().ctx(resolver=res), connector=conn)
        src.open()
        with self.assertRaises(S.SourceProblem) as cm:
            src.open()
        self.assertEqual((cm.exception.code, cm.exception.retry), ("not_local", False))
        self.assertEqual(len(conn.calls), 1)

    def test_a_public_name_never_reaches_a_socket_even_if_the_connector_is_the_real_one(self):
        for answers in (["8.8.8.8"], ["2001:4860:4860::8888"], ["100.64.0.1"], ["10.0.0.1", "8.8.4.4"], ["::ffff:8.8.8.8"], ["0.0.0.0"], ["224.0.0.1"], ["192.0.2.1"]):
            res = Resolver(answers)
            src = S.TcpLinesSource(tcp_cfg("device.example.test", 4321), Manual().ctx(resolver=res))
            with mock.patch("socket.socket", side_effect=AssertionError("a socket was made")), mock.patch("socket.create_connection", side_effect=AssertionError("connected")), \
                    mock.patch("socket.getaddrinfo", side_effect=AssertionError("looked up")):
                with self.assertRaises(S.SourceProblem) as cm:
                    src.open()
            self.assertEqual((cm.exception.code, cm.exception.retry), ("not_local", False), answers)

    def test_a_name_that_is_not_found_is_tried_again_later(self):
        for res in (Resolver(OSError("SENTINEL no such host 10.9.8.7")), Resolver([]), Resolver(["not an address"]), Resolver([None])):
            conn = Connector(FakeSock())
            src = S.TcpLinesSource(tcp_cfg("device.example.test", 4321), Manual().ctx(resolver=res), connector=conn)
            with self.assertRaises(S.SourceProblem) as cm:
                src.open()
            self.assertEqual((cm.exception.code, cm.exception.retry), ("name_not_found", True))
            self.assertEqual(conn.calls, [])
            self.assertNotIn("SENTINEL", str(cm.exception))

    def test_what_goes_wrong_in_the_connector_becomes_a_fixed_sentence(self):
        sentinel = "SENTINEL 10.9.8.7:6543 C:\\secret\\name"
        for error, code in ((ConnectionRefusedError(10061, sentinel), "refused"), (TimeoutError(sentinel), "timed_out"), (socket.timeout(sentinel), "timed_out"),
                            (OSError(10051, sentinel), "unreachable"), (ConnectionAbortedError(sentinel), "unreachable"), (PermissionError(sentinel), "unreachable")):
            src = S.TcpLinesSource(tcp_cfg("192.168.1.9", 4321), Manual().ctx(), connector=Connector(error=error))
            with self.assertRaises(S.SourceProblem) as cm:
                src.open()
            e = cm.exception
            self.assertEqual((e.code, e.retry, e.text), (code, True, PINNED[code]))
            self.assertEqual(str(e), PINNED[code])
            self.assertNotIn("SENTINEL", repr(e) + str(e) + repr(e.args))
            self.assertIsNone(e.__cause__)
            self.assertTrue(e.__suppress_context__, "the original error is not chained to the problem")
        src = S.TcpLinesSource(tcp_cfg("192.168.1.9", 4321), Manual().ctx(), connector=Connector(error=ValueError("a mistake in the program")))
        with self.assertRaises(ValueError):                                      # not an OSError: not turned into a sentence about the device (the hub says "unexpected")
            src.open()

    def test_settings_that_the_source_cannot_use(self):
        good = tcp_cfg()
        for bad in (sim_cfg(), good._replace(settings={"host": "127.0.0.1"}), good._replace(settings={"port": 5})):
            with self.assertRaises(S.SourceProblem) as cm:
                S.TcpLinesSource(bad, Manual().ctx())
            self.assertEqual(cm.exception.code, "bad_settings")
        for kw in ({"connect_timeout_s": 0}, {"connect_timeout_s": 61}, {"max_read_bytes": 0}, {"max_read_bytes": 1 << 25}, {"max_line_bytes": 0}):
            with self.assertRaises(S.SourceProblem):
                S.TcpLinesSource(good, Manual().ctx(), **kw)
        # settings that the guard refuses at connect time (a hand-made config that live.json would not have passed)
        for host, port, code, retry in (("8.8.8.8", 80, "not_local", False), ("127.0.0.1", 0, "bad_settings", False), ("127.0.0.1", "80", "bad_settings", False),
                                        ("http://127.0.0.1", 80, "bad_settings", False), ("2130706433", 80, "bad_settings", False)):
            conn = Connector(FakeSock())
            cfg = good._replace(settings={"host": host, "port": port, "separator": ","})
            src = S.TcpLinesSource(cfg, Manual().ctx(), connector=conn)
            with self.assertRaises(S.SourceProblem) as cm:
                src.open()
            self.assertEqual((cm.exception.code, cm.exception.retry, conn.calls), (code, retry, []), (host, port))

    def test_reading(self):
        chk_read_errors(S)

    def test_every_read_sets_a_timeout_that_is_neither_zero_nor_endless(self):
        sock = FakeSock()
        src = S.TcpLinesSource(tcp_cfg("127.0.0.1", 1), Manual().ctx(), connector=Connector(sock))
        src.open()
        for asked in (0.25, 0, -3, float("nan"), float("inf"), 1000, None, True):
            src.read(asked)
        self.assertEqual(sock.timeouts, [0.25, S.MIN_WAIT_S, S.MIN_WAIT_S, S.MIN_WAIT_S, S.MIN_WAIT_S, 60.0, S.MIN_WAIT_S, S.MIN_WAIT_S])
        self.assertTrue(all(t > 0 for t in sock.timeouts), "a timeout of 0 would turn the socket non-blocking")

    def test_one_read_takes_at_most_the_cap_and_keeps_the_rest_for_the_next(self):
        sock = FakeSock([b"1,2\n" * 3])
        src = S.TcpLinesSource(tcp_cfg("127.0.0.1", 1), Manual().ctx(), connector=Connector(sock), max_read_bytes=8)
        src.open()
        src.read(0.1)
        self.assertEqual(sock.sizes, [8])

    def test_a_read_before_open_and_after_close_is_a_lost_connection(self):
        src = S.TcpLinesSource(tcp_cfg("127.0.0.1", 1), Manual().ctx(), connector=Connector(FakeSock()))
        for _ in range(2):
            with self.assertRaises(S.SourceProblem) as cm:
                src.read(0.1)
            self.assertEqual(cm.exception.code, "lost")
            src.open()
            src.close()
            src.close()

    def test_a_reconnect_closes_the_old_socket_and_starts_the_lines_clean(self):
        first, second = FakeSock([b"1,2\n3,"]), FakeSock([b"4,5\n"])
        socks = [first, second]
        conn = types.SimpleNamespace(calls=0)

        def connector(ip, port, timeout):
            conn.calls += 1
            return socks.pop(0)

        src = S.TcpLinesSource(tcp_cfg("127.0.0.1", 1), Manual().ctx(), connector=connector)
        src.open()
        self.assertEqual(src.read(0.1), [(1.0, 2.0)])
        src.open()                                                               # without a close() in between
        self.assertEqual(first.closed, 1)
        self.assertEqual(src.read(0.1), [(4.0, 5.0)], "the half line of the first connection is not glued to the second")
        self.assertEqual(src.counters(), {"bytes": 10, "connects": 2, "lines": 2, "blank_lines": 0, "long_lines": 0, "cut_lines": 1})

    def test_it_has_no_call_that_sends(self):
        tree = ast.parse(SOURCE)
        names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        for forbidden in ("send", "sendall", "sendto", "sendmsg", "sendfile", "sendmsg_afalg", "write", "writelines", "sleep", "print", "open", "listen", "bind", "accept"):
            self.assertNotIn(forbidden, names, f"live_sources.py must not use {forbidden}")
        self.assertEqual(sorted(n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in ("connect", "recv", "settimeout", "socket")), ["connect", "recv", "settimeout", "settimeout", "socket"])


# ---------------------------------------------------------------------------------------------------------------------------------
# tcp_lines on a real loopback listener
# ---------------------------------------------------------------------------------------------------------------------------------
class Listener:
    """A listening socket on 127.0.0.1 (port chosen by the system). connect() completes through the queue of the listener before accept() is called, so a test can open the source and
    accept in one thread."""

    def __init__(self, test, family=socket.AF_INET, host="127.0.0.1"):
        self.srv = socket.socket(family, socket.SOCK_STREAM)
        self.srv.bind((host, 0))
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


def collect(src, want, tries=300, wait=1.0):
    """Reads until `want` readings are in (each read returns as soon as bytes arrive); fails after `tries` reads (only a failing test gets that far)."""
    rows = []
    for _ in range(tries):
        rows += src.read(wait)
        if len(rows) >= want:
            return rows
    raise AssertionError(f"only {len(rows)} of {want} readings arrived")


class Loopback(unittest.TestCase):
    def open(self, host="127.0.0.1", family=socket.AF_INET, sep="comma", n=2, **kw):
        lst = Listener(self, family, host)
        src = S.TcpLinesSource(tcp_cfg(host, lst.port, sep, n), Manual().ctx(), **kw)
        self.addCleanup(src.close)
        src.open()
        return lst, lst.accept(), src

    def test_partial_lines_are_put_together(self):
        lst, peer, src = self.open()
        peer.sendall(b"1.5,2")
        self.assertEqual(src.read(20.0), [], "bytes came, but no line is complete")
        peer.sendall(b"5\n3,4\r")
        self.assertEqual(src.read(20.0), [(1.5, 25.0)])
        peer.sendall(b"\n")
        self.assertEqual(collect(src, 1), [(3.0, 4.0)])

    def test_a_burst_of_500_lines_in_one_write(self):
        lst, peer, src = self.open()
        peer.sendall(b"".join(f"{i},{-i}\n".encode() for i in range(500)))
        rows = collect(src, 500)
        self.assertEqual(rows, [(float(i), float(-i)) for i in range(500)])
        self.assertEqual(src.counters()["lines"], 500)

    def test_a_slow_peer_one_byte_at_a_time(self):
        lst, peer, src = self.open()
        data = b"12,34\r\n5,6\n"
        rows = []
        for i in range(len(data)):
            peer.sendall(data[i:i + 1])
            rows += src.read(20.0)
        self.assertEqual(rows, [(12.0, 34.0), (5.0, 6.0)])

    def test_a_timeout_returns_an_empty_list(self):
        lst, peer, src = self.open()
        self.assertEqual(src.read(0.05), [])                                    # nothing was sent: the read comes back with nothing (no assertion on how long it took)
        peer.sendall(b"1,2\n")
        self.assertEqual(collect(src, 1), [(1.0, 2.0)])

    def test_a_huge_line_is_dropped_and_the_next_line_is_read(self):
        lst, peer, src = self.open()
        sender_done = []

        def sender():
            peer.sendall(b"7" * 1_000_000)
            peer.sendall(b"\n8,9\n")
            sender_done.append(True)

        import threading
        t = threading.Thread(target=sender, daemon=True)
        t.start()
        rows = collect(src, 1)
        t.join(30)
        self.assertEqual(rows, [(8.0, 9.0)])
        self.assertEqual(src.counters()["long_lines"], 1)
        self.assertLessEqual(len(src._parser._buf), S.MAX_LINE_BYTES + 2)
        self.assertEqual(sender_done, [True])

    def test_the_peer_closes_cleanly(self):
        lst, peer, src = self.open()
        peer.sendall(b"1,2\n3,")
        self.assertEqual(collect(src, 1), [(1.0, 2.0)])
        peer.close()
        with self.assertRaises(S.SourceProblem) as cm:
            for _ in range(50):
                src.read(5.0)
        self.assertEqual((cm.exception.code, cm.exception.retry), ("closed", True))
        self.assertEqual(src.counters()["cut_lines"], 1)

    def test_the_peer_resets_the_connection(self):
        lst, peer, src = self.open()
        peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        peer.close()
        with self.assertRaises(S.SourceProblem) as cm:
            for _ in range(50):
                src.read(5.0)
        self.assertIn(cm.exception.code, ("reset", "lost"), "the system reports an abrupt close as a reset (or, on some systems, as a lost connection)")
        self.assertTrue(cm.exception.retry)
        self.assertNotIn("127.0.0.1", str(cm.exception))

    def test_a_reconnect_to_the_same_listener(self):
        lst, peer, src = self.open()
        peer.sendall(b"1,2\n")
        self.assertEqual(collect(src, 1), [(1.0, 2.0)])
        peer.close()
        with self.assertRaises(S.SourceProblem):
            for _ in range(50):
                src.read(5.0)
        src.open()                                                              # what the hub does after its back-off
        peer2 = lst.accept()
        peer2.sendall(b"3,4\n")
        self.assertEqual(collect(src, 1), [(3.0, 4.0)])
        self.assertEqual(src.counters()["connects"], 2)

    def test_nothing_is_ever_sent_to_the_device(self):
        lst, peer, src = self.open()
        peer.sendall(b"1,2\n")
        collect(src, 1)
        src.close()
        peer.settimeout(20)
        got = b""
        while True:
            chunk = peer.recv(100)
            if not chunk:
                break
            got += chunk
        self.assertEqual(got, b"", "the peer received nothing before the connection ended")

    def test_a_connection_that_is_refused(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()                                                            # nothing listens on this port any more
        src = S.TcpLinesSource(tcp_cfg("127.0.0.1", port), Manual().ctx(), connect_timeout_s=10.0)
        with self.assertRaises(S.SourceProblem) as cm:
            src.open()
        self.assertEqual((cm.exception.code, cm.exception.retry), ("refused", True))
        self.assertNotIn(str(port), str(cm.exception))

    @unittest.skipUnless(socket.has_ipv6, "no IPv6 on this PC")
    def test_the_loopback_address_of_ipv6(self):
        try:
            lst = Listener(self, socket.AF_INET6, "::1")
        except OSError:
            self.skipTest("IPv6 loopback is not usable here")
        src = S.TcpLinesSource(tcp_cfg("::1", lst.port), Manual().ctx())
        self.addCleanup(src.close)
        src.open()
        peer = lst.accept()
        peer.sendall(b"1,2\n")
        self.assertEqual(collect(src, 1), [(1.0, 2.0)])

    def test_a_name_is_looked_up_once_and_the_connection_goes_to_the_answer(self):
        lst = Listener(self)
        res = Resolver(["127.0.0.1"], ["8.8.8.8"])
        src = S.TcpLinesSource(tcp_cfg("device.example.test", lst.port), Manual().ctx(resolver=res))
        self.addCleanup(src.close)
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("the name was looked up by the system")):
            src.open()
        peer = lst.accept()
        peer.sendall(b"1,2\n")
        self.assertEqual(collect(src, 1), [(1.0, 2.0)])
        self.assertEqual(res.calls, ["device.example.test"])


# ---------------------------------------------------------------------------------------------------------------------------------
# which kinds can be made
# ---------------------------------------------------------------------------------------------------------------------------------
class Registry(unittest.TestCase):
    def setUp(self):
        saved = dict(S._FACTORIES)
        self.addCleanup(lambda: (S._FACTORIES.clear(), S._FACTORIES.update(saved)))

    def test_the_two_built_in_kinds_are_made(self):
        c = Manual()
        self.assertIsInstance(S.create_source(sim_cfg(), c.ctx()), S.SimulatedSource)
        self.assertIsInstance(S.create_source(tcp_cfg(), c.ctx()), S.TcpLinesSource)
        self.assertEqual(S.BUILTIN_KINDS, ("simulated", "tcp_lines"))
        self.assertEqual(S.ADAPTER_KINDS, ("lsl", "pupil_realtime", "serial", "ble"))
        self.assertEqual(S.registered_kinds(), ("simulated", "tcp_lines"))
        self.assertEqual(set(S.BUILTIN_KINDS) | set(S.ADAPTER_KINDS), set(L.KINDS))
        self.assertNotIn("csv_tail", S._FACTORIES, "csv_tail is not built")

    def test_a_kind_without_a_factory_is_not_set_up_and_no_error_escapes(self):
        with mock.patch.dict(sys.modules, {"gazewake.live_adapters": None}):                   # sys.modules[name] = None makes the import fail
            for kind in S.ADAPTER_KINDS:
                with self.assertRaises(S.SourceProblem) as cm:
                    S.create_source(types.SimpleNamespace(kind=kind), Manual().ctx())
                self.assertEqual((cm.exception.code, cm.exception.retry), ("not_set_up", False))
        for odd in (types.SimpleNamespace(kind="csv_tail"), types.SimpleNamespace(kind=None), object()):
            with self.assertRaises(S.SourceProblem) as cm:
                S.create_source(odd, Manual().ctx())
            self.assertEqual(cm.exception.code, "not_set_up")

    def test_an_adapter_module_that_fails_to_import_is_not_set_up_whatever_it_raises(self):
        class Boom:
            def find_spec(self, name, path=None, target=None):
                if name == "gazewake.live_adapters":
                    raise RuntimeError("SENTINEL boom 10.1.2.3")
                return None
        sys.meta_path.insert(0, Boom())
        try:
            with self.assertRaises(S.SourceProblem) as cm:
                S.create_source(types.SimpleNamespace(kind="lsl"), Manual().ctx())
        finally:
            sys.meta_path.pop(0)
        self.assertEqual(cm.exception.code, "not_set_up")
        self.assertNotIn("SENTINEL", str(cm.exception))

    def test_a_registered_factory_is_used_and_the_built_ins_cannot_be_replaced(self):
        made = []

        def factory(cfg, ctx):
            made.append(cfg.kind)
            return S.Source()

        S.register_factory("serial", factory)
        S.register_factory("serial", factory)                                    # the same factory again is harmless
        self.assertIsInstance(S.create_source(types.SimpleNamespace(kind="serial"), Manual().ctx()), S.Source)
        self.assertEqual(made, ["serial"])
        self.assertEqual(S.registered_kinds(), ("simulated", "tcp_lines", "serial"))
        for kind, f in (("simulated", factory), ("tcp_lines", factory), ("serial", lambda cfg, ctx: None), ("csv_tail", factory), ("lsl", None), ("lsl", "not callable"), (5, factory)):
            with self.assertRaises(L.LiveError) as cm:
                S.register_factory(kind, f)
            self.assertEqual(cm.exception.code, "kind_invalid", (kind, f))
        self.assertEqual(S.registered_kinds(), ("simulated", "tcp_lines", "serial"))

    def test_the_adapters_are_not_imported_for_the_built_in_kinds(self):
        sys.modules.pop("gazewake.live_adapters", None)
        S.create_source(sim_cfg(), Manual().ctx())
        S.create_source(tcp_cfg(), Manual().ctx())
        self.assertNotIn("gazewake.live_adapters", sys.modules)


# ---------------------------------------------------------------------------------------------------------------------------------
# nothing happens at import; what the module may use
# ---------------------------------------------------------------------------------------------------------------------------------
class Imports(unittest.TestCase):
    def test_importing_starts_nothing(self):
        code = ("import sys, threading, os\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "before = (threading.active_count(), sorted(os.listdir('.')))\n"
                "import gazewake.live_sources, gazewake.live_hub\n"
                "after = (threading.active_count(), sorted(os.listdir('.')))\n"
                "assert before == after, (before, after)\n"
                "bad = [m for m in ('socket', 'ssl', 'select', 'selectors', 'serial', 'pylsl', 'bleak', 'pupil_labs', 'gazewake.live_adapters', 'gazewake.live_recorder', 'gazewake.api_live') if m in sys.modules]\n"
                "assert not bad, bad\n"
                "print('ok')\n")
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], cwd=d, capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr.strip()), (0, "ok", ""), r.stderr)

    def test_the_standard_library_only_and_the_socket_module_only_inside_the_one_function(self):
        tree = ast.parse(SOURCE)
        stdlib = set(sys.stdlib_module_names)
        top_imports, inner_imports = [], []
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                if isinstance(child, (ast.Import, ast.ImportFrom)):
                    inside = isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef))
                    names = [a.name.split(".")[0] for a in child.names] if isinstance(child, ast.Import) else ([child.module.split(".")[0]] if child.module else ["."])
                    (inner_imports if inside else top_imports).append((parent.name if inside else "", names, getattr(child, "level", 0)))
        for _, names, level in top_imports + inner_imports:
            for name in names:
                self.assertTrue(name in stdlib or name == "." or level > 0, name)
        self.assertEqual([(f, n) for f, n, _ in inner_imports if "socket" in n], [("_connect", ["socket"])], "the socket module is imported in one place: the function that connects")
        self.assertFalse([n for _, n, _ in top_imports if "socket" in n])

    def test_no_clock_no_thread_no_file_no_output(self):
        tree = ast.parse(SOURCE)
        called = {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "") for n in ast.walk(tree) if isinstance(n, ast.Call)}
        for forbidden in ("print", "open", "sleep", "time", "time_ns", "perf_counter", "perf_counter_ns", "monotonic", "Thread", "Timer", "Event", "mkdir", "write_text", "write_bytes",
                          "exec", "eval", "__import__", "import_module", "getenv", "system", "Popen", "run"):
            self.assertNotIn(forbidden, called)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                self.assertFalse(node.value.id == "os" or (node.value.id == "time"), "no os and no clock")


if __name__ == "__main__":
    unittest.main()
