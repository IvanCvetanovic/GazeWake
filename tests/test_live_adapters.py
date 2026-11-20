"""Tests of gazewake/live_adapters.py: the four thin shims (lsl, pupil_realtime, serial, ble) over packages that the owner installs. NO real package is installed or imported here:
every library is a stand-in module written in this file and put into sys.modules for the length of one test (a stand-in for a library records each call it receives; a call that a
receive-only shim must never make raises `Forbidden`, which is a BaseException so that the shim's own `except Exception` cannot hide it). Nothing here says that a real device
or a real package behaves like a stand-in: only that the shim maps what a stand-in gives, in the way the module text says.
No sleep and no absolute time limit: a wait is a wait for a condition (a flushed event loop, a queue), with a bound that only a failing test reaches.
Expectations are written out by hand (the arithmetic is in a comment) or come from independent code in this file (a byte encoder for the standard heart-rate packet, an exact
fraction for the seconds-to-nanoseconds conversion). The central checks also run on MUTATED copies of the module source (class Mutations): each must fail its mutant.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_live_adapters.py
"""
import ast
import asyncio
import contextlib
import functools
import importlib.abc
import importlib.machinery
import io
import json
import math
import random
import re
import struct
import subprocess
import sys
import tempfile
import threading
import tokenize
import types
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import test_stdlib_guard as G  # noqa: E402
from gazewake import live as L, live_adapters as A, live_hub as H, live_sources as S  # noqa: E402

PATH = ROOT / "gazewake" / "live_adapters.py"
SOURCE = PATH.read_text(encoding="utf-8")
NS = L.NS
T0 = 1_700_000_000 * NS
BOUND = 60.0                                             # seconds: the longest a test waits for something (only a failing test gets there)
KINDS = ("lsl", "pupil_realtime", "serial", "ble")
PACKAGES = {"lsl": "pylsl", "pupil_realtime": "pupil_labs.realtime_api.simple", "serial": "serial", "ble": "bleak"}
SENTINEL = "SENTINEL-HOST-9"                             # text that must never come out of a shim, a status answer or an event
MAC = ":".join(["0A"] * 6)                               # built here: no address-shaped literal in the file
HR_UUID = "0000" + "2a37" + "-0000-1000-8000-" + "00805f9b34fb"          # the standard characteristic inside Bluetooth's base, built from parts


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers: a context, configurations, a record of calls
# ---------------------------------------------------------------------------------------------------------------------------------
class Manual:
    """The anchored clock of the hub, moved only by the test; also the context (clock and wait) that a source is given."""

    def __init__(self, t=T0):
        self.t, self.waits, self.stopping = t, [], False

    def now_ns(self):
        return self.t

    def drift_ns(self):
        return 0

    def wait(self, seconds):
        self.waits.append(seconds)
        return self.stopping

    def ctx(self, resolver=None):
        return S.Context(self.now_ns, self.wait, resolver)


class Resolver:
    """Answers per call (a list of lists; the last one repeats) and remembers every name it was asked."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, name):
        self.calls.append(name)
        answer = self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]
        if isinstance(answer, BaseException):
            raise answer
        return answer


def make_cfg(source):
    r = L.parse_config(json.dumps({"version": 1, "sources": [source]}))
    assert r.state == "ok", r.problems
    return r.sources[0]


def channels(n):
    return [{"label": f"Ch{i}", "unit": "u"} for i in range(1, n + 1)]


def build(base, **kw):
    d = {**base, **kw}
    return make_cfg({k: v for k, v in d.items() if v is not None})


def lsl_cfg(n=2, **kw):
    return build({"id": "belt", "kind": "lsl", "stream_name": "chest", "channels": channels(n)}, **kw)


def pupil_cfg(n=5, **kw):
    return build({"id": "gaze", "kind": "pupil_realtime", "channels": channels(n)}, **kw)


def serial_cfg(n=2, **kw):
    return build({"id": "cable", "kind": "serial", "port_name": "COM7", "baud": 9600, "channels": channels(n)}, **kw)


def ble_cfg(n=4, **kw):
    return build({"id": "belt", "kind": "ble", "address": MAC, "channels": channels(n)}, **kw)


def over(cfg, n=None, **settings):
    """A config that live.json now refuses (more channels than the kind has fields, or a host without a port), made by hand from a valid one: the shim checks these once more
    when the source is made, because it must not trust that a caller validated anything."""
    if n is not None:
        cfg = cfg._replace(channels=tuple(L.Channel(f"c{i}", f"Ch{i}", "u") for i in range(1, n + 1)))
    return cfg._replace(settings={**cfg.settings, **settings})


class Forbidden(BaseException):
    """A call that a receive-only shim must never make. A BaseException: `except Exception` in the shim does not catch it."""


class Log:
    def __init__(self):
        self.calls = []

    def add(self, name, *args, **kw):
        self.calls.append((name, args, kw))

    def of(self, name):
        return [(a, k) for n, a, k in self.calls if n == name]

    def count(self, name):
        return len(self.of(name))

    def names(self):
        return {n for n, _, _ in self.calls}


def forbidden(log, owner):
    """A __getattr__ for a stand-in: any name that the stand-in does not define is a call the shim has no business making."""
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        log.add("forbidden." + owner + "." + name)
        raise Forbidden(f"{owner}.{name}")
    return __getattr__


def forbidden_module(log, owner):
    """The same for a stand-in module (PEP 562: the function takes the name only)."""
    def __getattr__(name):
        if name.startswith("__"):
            raise AttributeError(name)
        log.add("forbidden." + owner + "." + name)
        raise Forbidden(f"{owner}.{name}")
    return __getattr__


def guarded(fn):
    """A central check: a forbidden call or a refusal that the check did not expect is a failed check (an AssertionError), so that a mutant of any kind is judged the same way."""
    @functools.wraps(fn)
    def wrapper(M):
        try:
            return fn(M)
        except Forbidden as e:
            raise AssertionError(f"a call that must never be made: {e}") from None
        except S.SourceProblem as e:
            raise AssertionError(f"a problem that was not expected: {e.code}") from None
        except AssertionError:
            raise
        except Exception as e:                                                  # noqa: BLE001 - a crash inside the module is a failed check, whatever its type
            raise AssertionError(f"the module crashed: {type(e).__name__}") from e
    return wrapper


def problem_of(fn, *args):
    """The SourceProblem that fn(*args) raises. Anything else (no exception, another exception) is a failed check."""
    try:
        fn(*args)
    except S.SourceProblem as e:
        return e
    except Forbidden:
        raise
    except Exception as e:                                                      # noqa: BLE001
        raise AssertionError(f"{type(e).__name__} came out instead of a SourceProblem") from None
    raise AssertionError("no problem was raised")


@contextlib.contextmanager
def installed(modules=None, **named):
    """Stand-in modules in sys.modules for the length of the block (a value None makes `import name` fail, as an uninstalled package does). A dict gives dotted names; for a
    keyword a double underscore stands for a dot."""
    merged = {**(modules or {}), **{name.replace("__", "."): m for name, m in named.items()}}
    with mock.patch.dict(sys.modules, merged):
        yield


class ImportSpy(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Stands in for the import system for some names: answers with a prepared module and writes down every name it was asked for. An import that happens too early (or
    at all) shows up in `asked`. A name in `fail` raises that exception when it is asked for (a library whose native part cannot be loaded)."""

    def __init__(self, modules, fail=None):
        self.modules, self.fail, self.asked = dict(modules), dict(fail or {}), []

    def find_spec(self, name, path=None, target=None):
        if name in self.fail:
            self.asked.append(name)
            raise self.fail[name]
        if name in self.modules:
            self.asked.append(name)
            return importlib.machinery.ModuleSpec(name, self, is_package=hasattr(self.modules[name], "__path__"))
        return None

    def create_module(self, spec):
        return self.modules[spec.name]

    def exec_module(self, module):
        pass


@contextlib.contextmanager
def spying(modules, fail=None):
    spy = ImportSpy(modules, fail)
    names = [n for n in list(modules) + list(fail or {})]
    with mock.patch.dict(sys.modules):
        for n in names:
            sys.modules.pop(n, None)
        sys.meta_path.insert(0, spy)
        try:
            yield spy
        finally:
            sys.meta_path.remove(spy)


# ---------------------------------------------------------------------------------------------------------------------------------
# stand-ins for the four libraries
# ---------------------------------------------------------------------------------------------------------------------------------
class FakeInfo:
    def __init__(self, log, name="chest", type_="EEG", channels=2, fmt=1):
        self._log, self._name, self._type, self._channels, self._fmt = log, name, type_, channels, fmt

    def type(self):
        self._log.add("StreamInfo.type")
        return self._type

    def channel_count(self):
        self._log.add("StreamInfo.channel_count")
        return self._channels

    def channel_format(self):
        self._log.add("StreamInfo.channel_format")
        return self._fmt


LSL_ALLOWED = {"resolve_byprop", "StreamInlet", "pull_sample", "pull_chunk", "close_stream", "StreamInfo.type", "StreamInfo.channel_count", "StreamInfo.channel_format"}


def make_lsl(log, infos=(), script=(), clock=None, resolve_error=None):
    """A stand-in for pylsl. script: one item per pull_sample call: ("data", sample, timestamp, chunk, stamps[, arrival_ns]) (the chunk is what the next pull_chunk returns;
    arrival_ns moves `clock`), ("none",) (a timeout), ("raise", exception). An empty script answers with timeouts."""
    mod = types.ModuleType("pylsl")
    mod.cf_float32, mod.cf_string, mod.cf_undefined = 1, 3, 0
    script = list(script)
    mod.script, mod.inlets = script, []

    def resolve_byprop(prop, value, minimum=1, timeout=None):
        log.add("resolve_byprop", prop, value, minimum, timeout)
        if resolve_error is not None:
            raise resolve_error
        return [i for i in infos if getattr(i, "_" + prop) == value]

    class StreamInlet:
        __getattr__ = forbidden(log, "StreamInlet")

        def __init__(self, info, max_buflen=360, max_chunklen=0, recover=True, processing_flags=0, as_numpy=False):
            log.add("StreamInlet", info._name, max_buflen=max_buflen, max_chunklen=max_chunklen, recover=recover, flags=processing_flags)
            self._chunk = ([], [])
            mod.inlets.append(self)

        def pull_sample(self, timeout=None, sample=None):
            log.add("pull_sample", timeout=timeout)
            event = script.pop(0) if script else ("none",)
            if event[0] == "raise":
                raise event[1]
            if event[0] == "none":
                return None, None
            if len(event) > 5 and clock is not None:
                clock.t = event[5]
            self._chunk = (event[3], event[4])
            return event[1], event[2]

        def pull_chunk(self, timeout=0.0, max_samples=1024, dest_obj=None, min_samples=None, as_numpy=None):
            log.add("pull_chunk", timeout=timeout, max_samples=max_samples)
            out, self._chunk = self._chunk, ([], [])
            return out

        def close_stream(self):
            log.add("close_stream")

    mod.resolve_byprop, mod.StreamInlet = resolve_byprop, StreamInlet
    mod.__getattr__ = forbidden_module(log, "pylsl")
    return mod


PUPIL_ALLOWED = {"discover_one_device", "Device", "receive_gaze_datum", "close"}


def make_pupil(log, script=(), discovered=True, device_error=None):
    """A stand-in for pupil_labs.realtime_api.simple (and its parent packages, which the import system needs). script: one item per receive_gaze_datum call: a datum (an object
    with fields), None (a timeout) or an exception (raised). An empty script answers with timeouts. Returns the three modules, to be installed together."""
    script = list(script)
    parent = types.ModuleType("pupil_labs")
    parent.__path__ = []
    middle = types.ModuleType("pupil_labs.realtime_api")
    middle.__path__ = []
    simple = types.ModuleType("pupil_labs.realtime_api.simple")
    simple.script, simple.devices = script, []

    class Base:
        __getattr__ = forbidden(log, "Device")

        def receive_gaze_datum(self, timeout_seconds=None):
            log.add("receive_gaze_datum", timeout_seconds=timeout_seconds)
            item = script.pop(0) if script else None
            if isinstance(item, BaseException):
                raise item
            return item

        def close(self):
            log.add("close")

    class Device(Base):
        def __init__(self, address, port, full_name=None, dns_name=None, start_streaming_by_default=False, suppress_decoding_warnings=True):
            log.add("Device", address=address, port=port)
            if device_error is not None:
                raise device_error
            simple.devices.append(self)

    def discover_one_device(max_search_duration_seconds=10.0):
        log.add("discover_one_device", max_search_duration_seconds=max_search_duration_seconds)
        if not discovered:
            return None
        found = Base()
        simple.devices.append(found)
        return found

    simple.Device, simple.discover_one_device = Device, discover_one_device
    simple.__getattr__ = forbidden_module(log, "pupil_labs")
    parent.realtime_api, middle.simple = middle, simple
    return {"pupil_labs": parent, "pupil_labs.realtime_api": middle, "pupil_labs.realtime_api.simple": simple}


def datum(**kw):
    return SimpleNamespace(**kw)


SERIAL_ALLOWED = {"Serial", "read", "in_waiting", "set_timeout", "close"}


def make_serial(log, chunks=(), open_error=None, fail_on_read=None):
    """A stand-in for pyserial. chunks: the bytes that arrive, one chunk per time the port is asked while nothing is waiting. read(size) answers from what has arrived (b"" when
    nothing has: a timeout). Setting any attribute except `timeout`, and any call except the ones in SERIAL_ALLOWED, is forbidden."""
    mod = types.ModuleType("serial")
    chunks = list(chunks)

    class SerialException(OSError):
        pass

    class Serial:
        __getattr__ = forbidden(log, "Serial")

        def __init__(self, port=None, baudrate=9600, *, timeout=None, **extra):
            log.add("Serial", port=port, baudrate=baudrate, timeout=timeout, extra=extra)
            if open_error is not None:
                raise SerialException(open_error)
            self._buf = bytearray()
            self.timeout = timeout
            mod.ports.append(self)

        def __setattr__(self, name, value):
            if name == "timeout":
                log.add("set_timeout", value)
            elif not name.startswith("_"):
                log.add("forbidden.Serial.set." + name)
                raise Forbidden("Serial." + name)
            object.__setattr__(self, name, value)

        @property
        def in_waiting(self):
            log.add("in_waiting")
            return len(self._buf)

        def read(self, size=1):
            log.add("read", size)
            if fail_on_read is not None and log.count("read") >= fail_on_read:
                raise SerialException(SENTINEL)
            if not self._buf and chunks:
                self._buf += chunks.pop(0)
            out, self._buf = bytes(self._buf[:size]), self._buf[size:]
            return out

        def close(self):
            log.add("close")

    mod.Serial, mod.SerialException, mod.ports, mod.chunks = Serial, SerialException, [], chunks
    mod.__getattr__ = forbidden_module(log, "serial")
    return mod


BLE_ALLOWED = {"BleakClient", "connect", "start_notify", "disconnect"}


def make_bleak(log, connect_error=None, connect_hangs=False):
    """A stand-in for bleak with an asynchronous client. push(data) delivers a notification the way the library does (in the loop's thread); drop() calls the disconnect callback;
    flush() returns when everything delivered before it has been handled."""
    mod = types.ModuleType("bleak")
    mod.clients = []
    mod.started = threading.Event()                                             # set when a client has switched its notifications on

    class BleakClient:
        __getattr__ = forbidden(log, "BleakClient")

        def __init__(self, address_or_ble_device, disconnected_callback=None, services=None, *, timeout=30, **kw):
            log.add("BleakClient", address_or_ble_device, timeout=timeout, callback=disconnected_callback is not None, extra=kw)
            self._cb, self._notify, self._loop = disconnected_callback, None, None
            mod.clients.append(self)

        async def connect(self, **kw):
            log.add("connect")
            self._loop = asyncio.get_running_loop()
            if connect_hangs:
                await asyncio.sleep(3600)
            if connect_error is not None:
                raise connect_error

        async def start_notify(self, char_specifier, callback, **kw):
            log.add("start_notify", char_specifier)
            self._notify = callback
            mod.started.set()

        async def disconnect(self):
            log.add("disconnect")

        def push(self, data):
            self._loop.call_soon_threadsafe(self._notify, "characteristic", bytearray(data))

        def drop(self):
            self._loop.call_soon_threadsafe(self._cb, self)

        def flush(self):
            async def nothing():
                return None
            asyncio.run_coroutine_threadsafe(nothing(), self._loop).result(BOUND)

    mod.BleakClient = BleakClient
    mod.__getattr__ = forbidden_module(log, "bleak")
    return mod


def ble_threads():
    return [t for t in threading.enumerate() if t.name.startswith("gazewake-live-ble")]


# ---------------------------------------------------------------------------------------------------------------------------------
# independent oracles: the standard heart-rate packet written byte by byte, and seconds as an exact fraction
# ---------------------------------------------------------------------------------------------------------------------------------
def encode_hr(rate, *, wide=False, support=False, detected=False, energy=None, rr_raw=(), reserved=0):
    """The bytes of a Heart Rate Measurement value (little-endian), built from the fields with struct (nothing shared with the module)."""
    flags = (1 if wide else 0) | (2 if detected else 0) | (4 if support else 0) | (8 if energy is not None else 0) | (16 if rr_raw else 0) | reserved
    out = bytes([flags]) + (struct.pack("<H", rate) if wide else bytes([rate]))
    if energy is not None:
        out += struct.pack("<H", energy)
    return out + b"".join(struct.pack("<H", r) for r in rr_raw)


def decode_hr(data):
    """A second decoder, written from the flags up with struct.unpack_from: (rate, contact, energy, rr_ms) or None."""
    if len(data) < 2 or data[0] & 0xE0:
        return None
    flags, pos = data[0], 1
    if flags & 1:
        if len(data) < 3:
            return None
        (rate,), pos = struct.unpack_from("<H", data, pos), pos + 2
    else:
        rate, pos = data[1], 2
    contact = None
    if flags & 4:
        contact = bool(flags & 2)
    energy = None
    if flags & 8:
        if len(data) < pos + 2:
            return None
        (energy,), pos = struct.unpack_from("<H", data, pos), pos + 2
    rr = []
    if flags & 16:
        if len(data) - pos < 2 or (len(data) - pos) % 2:
            return None
        while pos < len(data):
            (raw,), pos = struct.unpack_from("<H", data, pos), pos + 2
            rr.append(float(Fraction(raw * 1000, 1024)))
    return (rate, contact, energy, tuple(rr)) if pos == len(data) else None


def exact_ns(seconds):
    """Seconds (a float) as nanoseconds by exact arithmetic on the float's own value, rounded to the nearest."""
    return round(Fraction(seconds) * NS)


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks: each is run on the real module (it must pass) and on mutated copies of the source (each mutant must fail one; class Mutations)
# ---------------------------------------------------------------------------------------------------------------------------------
def parsed(M, raw):
    try:
        got = M.parse_heart_rate(raw)
    except Exception as e:                                                      # noqa: BLE001
        raise AssertionError(f"parse_heart_rate crashed on {bytes(raw).hex()!r}: {type(e).__name__}") from None
    return None if got is None else tuple(got)


@guarded
def chk_heart_rate(M):
    # (bytes, rate, contact, energy, rr_ms) worked out by hand from the layout: flags, rate, [energy], [RR]; RR raw / 1024 s x 1000 ms
    table = [
        (b"\x00\x48", 72, None, None, ()),                                   # flags 0: 8-bit rate 0x48 = 72
        (b"\x01\x2c\x01", 300, None, None, ()),                              # bit 0: 16-bit rate 0x012C = 300
        (b"\x01\xff\xff", 65535, None, None, ()),
        (b"\x06\x50", 80, True, None, ()),                                   # bits 2 and 1: contact supported and detected
        (b"\x04\x50", 80, False, None, ()),                                  # bit 2 only: supported, no contact
        (b"\x02\x50", 80, None, None, ()),                                   # bit 1 only: the feature is not supported, so 'detected' means nothing
        (b"\x08\x3c\x10\x00", 60, None, 16, ()),                             # bit 3: energy 0x0010 = 16
        (b"\x08\x3c\xff\xff", 60, None, 65535, ()),
        (b"\x10\x3c\x00\x04", 60, None, None, (1000.0,)),                    # bit 4: RR 0x0400 = 1024 -> 1024 / 1024 s = 1000 ms
        (b"\x10\x3c\x20\x03\x00\x04", 60, None, None, (781.25, 1000.0)),     # 0x0320 = 800 -> 800 x 1000 / 1024 = 781.25 ms, then 1000 ms
        (b"\x1f\x2c\x01\x10\x00\x00\x04", 300, True, 16, (1000.0,)),         # every field: 16-bit rate 300, contact, energy 16, one RR
        (b"\x1d\x2c\x01\x10\x00\x00\x04", 300, False, 16, (1000.0,)),        # the same with bit 1 clear: supported, no contact
        (b"\x19\x2c\x01\x10\x00\x00\x04", 300, None, 16, (1000.0,)),         # the same with bits 1 and 2 clear: contact is not supported
    ]
    for raw, rate, contact, energy, rr in table:
        got = parsed(M, raw)
        assert got == (rate, contact, energy, rr), (raw.hex(), got, (rate, contact, energy, rr))
    assert parsed(M, bytearray(b"\x00\x48")) == (72, None, None, ()) and parsed(M, memoryview(b"\x00\x48")) == (72, None, None, ())
    cut_or_wrong = [b"", b"\x00", b"\x01\x2c", b"\x08\x3c\x10", b"\x08\x3c", b"\x10\x3c", b"\x10\x3c\x20", b"\x10\x3c\x20\x03\x00", b"\x00\x48\x00", b"\x08\x3c\x10\x00\x00",
                    b"\xe0\x10", b"\x20\x48", b"\x80\x48", b"\x40\x48"]                      # empty, cut in every field, left over, reserved bits
    for raw in cut_or_wrong:
        assert parsed(M, raw) is None, raw.hex()
    for junk in (None, 5, "00", [0, 72], 3.5):
        assert parsed(M, junk) is None, junk
    # the values that a notification gives to the channels (worked out by hand)
    beat = M.HeartRate(300, True, 16, (1000.0, 781.25))
    assert M.heart_rate_rows(beat, 4) == [(300.0, 1000.0, 16.0, 1.0), (300.0, 781.25, 16.0, 1.0)], "one row per RR interval when the RR channel is listed"
    assert M.heart_rate_rows(beat, 2) == [(300.0, 1000.0), (300.0, 781.25)]
    assert M.heart_rate_rows(beat, 1) == [(300.0,)], "no RR channel: one row for the notification, not one per interval"
    assert M.heart_rate_rows(M.HeartRate(72, None, None, ()), 4) == [(72.0, None, None, None)], "nothing to report is an empty value"
    assert M.heart_rate_rows(M.HeartRate(72, False, None, ()), 4) == [(72.0, None, None, 0.0)] and M.heart_rate_rows(M.HeartRate(72, True, None, ()), 4)[0][3] == 1.0


@guarded
def chk_seconds(M):
    table = [(12.5, 12_500_000_000), (-12.5, -12_500_000_000), (0.0, 0), (0, 0), (3, 3_000_000_000), (100.25, 100_250_000_000), (1700000000.5, 1_700_000_000_500_000_000),
             (4.0e9, 4_000_000_000_000_000_000), (-4.0e9, -4_000_000_000_000_000_000)]
    for seconds, want in table:
        assert M.seconds_to_ns(seconds) == want, (seconds, M.seconds_to_ns(seconds), want)
    x = 1700000000.1234567                                                       # a Unix time with all the digits a float has; its exact value is ...12345671653747559 s
    assert M.seconds_to_ns(x) == exact_ns(x) == 1_700_000_000_123_456_717, (M.seconds_to_ns(x), exact_ns(x))
    assert int(x * 1e9) != exact_ns(x), "the plain product is off at this size (it is the reason for the function)"
    for junk in (float("nan"), float("inf"), -float("inf"), 4.0000001e9, -4.0000001e9, 1e300, 10 ** 400, True, False, None, "1", b"1", [1], 1j):
        assert M.seconds_to_ns(junk) is None, junk
    rng = random.Random(20261116)
    for _ in range(500):
        v = rng.uniform(1.6e9, 1.8e9)
        assert M.seconds_to_ns(v) == exact_ns(v), v


def all_stubs_none():
    return {"pylsl": None, "pupil_labs": None, "pupil_labs.realtime_api": None, "pupil_labs.realtime_api.simple": None, "serial": None, "bleak": None}


TOP = {"lsl": "pylsl", "pupil_realtime": "pupil_labs", "serial": "serial", "ble": "bleak"}
CONFIGS = {"lsl": lsl_cfg, "pupil_realtime": pupil_cfg, "serial": serial_cfg, "ble": ble_cfg}


def new_source(M, kind, cfg=None):
    cfg = cfg or CONFIGS[kind]()
    cls = {"lsl": M.LslSource, "pupil_realtime": M.PupilSource, "serial": M.SerialSource, "ble": M.BleSource}[kind]
    return cls(cfg, Manual().ctx())


class Logs:
    """Every Log of one check, so that the last line of the check can look at the calls of all of them."""

    def __init__(self):
        self.all = []

    def new(self):
        log = Log()
        self.all.append(log)
        return log

    def names(self):
        return set().union(*(log.names() for log in self.all)) if self.all else set()


@guarded
def chk_not_set_up(M):
    text = S.PROBLEM_TEXT["not_set_up"]
    leaks = (ImportError("C:\\secret\\folder\\lib.dll " + SENTINEL), OSError("could not load " + SENTINEL), RuntimeError(SENTINEL))      # an uninstalled package, a native part that will not load, ...
    for kind in KINDS:
        with installed(all_stubs_none()):
            e = problem_of(new_source(M, kind).open)
            assert e.code == "not_set_up" and e.retry is False and str(e) == text and SENTINEL not in str(e), (kind, e.code)
        for failure in leaks:                                                   # whatever the import raises, the answer is the same fixed sentence
            with spying({}, {TOP[kind]: failure}) as spy:
                e = problem_of(new_source(M, kind).open)
                assert e.code == "not_set_up" and e.retry is False and str(e) == text and SENTINEL not in repr(e.args) + str(e), (kind, type(failure).__name__, e.code)
                assert spy.asked == [TOP[kind]], (kind, spy.asked)


@guarded
def chk_lazy(M):
    logs = Logs()
    log = logs.new()
    modules = {"pylsl": make_lsl(log), "serial": make_serial(log), "bleak": make_bleak(log), **make_pupil(log)}
    with spying(modules) as spy:
        sources = {kind: new_source(M, kind) for kind in KINDS}
        assert spy.asked == [], f"a package was imported before any source was opened: {spy.asked}"
        for kind in KINDS:
            spy.asked.clear()
            with contextlib.suppress(S.SourceProblem):
                sources[kind].open()                                            # whatever it makes of the empty stand-ins, it has to import its package first
            assert TOP[kind] in {n.split(".")[0] for n in spy.asked}, (kind, spy.asked)
            assert {"lsl": "resolve_byprop", "pupil_realtime": "discover_one_device", "serial": "Serial", "ble": "BleakClient"}[kind] in log.names(), \
                f"the import worked, but the stand-in was not used: {kind}"
            sources[kind].close()


@guarded
def chk_lsl(M):
    logs = Logs()
    log = logs.new()
    infos = [FakeInfo(log, "chest", "EEG", 2, 1), FakeInfo(log, "chest", "ECG", 2, 1)]
    # one sample 1.0, 2.0 stamped 12.5 s, and a chunk of two more (3.0, 4.0 at 12.505 s and 5.0, 6.0 at 12.51 s): 12.505 s = 12,505,000,000 ns
    script = [("data", [1.0, 2.0], 12.5, [[3.0, 4.0], [5.0, 6.0]], [12.505, 12.51]), ("none",), ("raise", RuntimeError(SENTINEL))]
    lsl = make_lsl(log, infos, script)
    with installed(pylsl=lsl):
        src = M.LslSource(lsl_cfg(2, stream_type="ECG"), Manual().ctx())                 # name and type: the stream that has both
        assert src.time_basis == "device_mapped" and isinstance(src.device_clock, L.DeviceClock)
        src.open()
        assert log.of("resolve_byprop") == [(("name", "chest", 1, A.LSL_RESOLVE_S), {})] and A.LSL_RESOLVE_S == 3.0, log.of("resolve_byprop")
        assert log.of("StreamInlet") == [(("chest",), {"max_buflen": 30, "max_chunklen": 0, "recover": False, "flags": 0})], log.of("StreamInlet")
        got = src.read(0.25)
        assert got == [L.Reading((1.0, 2.0), None, 12_500_000_000), L.Reading((3.0, 4.0), None, 12_505_000_000), L.Reading((5.0, 6.0), None, 12_510_000_000)], got
        assert log.of("pull_sample") == [((), {"timeout": 0.25})] and log.of("pull_chunk") == [((), {"timeout": 0.0, "max_samples": 1024})], (log.of("pull_sample"), log.of("pull_chunk"))
        assert src.read(0.25) == [] and src.counters() == {"samples": 3, "bad_samples": 0, "connects": 1}, src.counters()
        e = problem_of(src.read, 0.25)                                          # the library's exception is not passed on
        assert e.code == "lost" and e.retry is True and SENTINEL not in str(e) and log.count("close_stream") == 1, (e.code, log.count("close_stream"))
        assert problem_of(src.read, 0.25).code == "lost", "after a loss there is nothing to read until open() is called again"
        src.close()
        src.close()
        assert log.count("close_stream") == 1, "closing twice closes once"
    # by name alone (two streams called 'chest' differ only in type: not enough), by type alone, and what is not found
    for kwargs, want_prop, want_value, code in ((dict(), "name", "chest", "bad_settings"), (dict(stream_name=None, stream_type="ECG"), "type", "ECG", None),
                                                (dict(stream_name="absent"), "name", "absent", "name_not_found"), (dict(stream_type="EMG"), "name", "chest", "name_not_found")):
        log = logs.new()
        lsl = make_lsl(log, [FakeInfo(log, "chest", "EEG", 2, 1), FakeInfo(log, "chest", "ECG", 2, 1)])
        with installed(pylsl=lsl):
            src = M.LslSource(lsl_cfg(2, **kwargs), Manual().ctx())
            if code is None:
                src.open()
            else:
                e = problem_of(src.open)
                assert e.code == code and e.retry is (code != "bad_settings"), (kwargs, e.code, e.retry)
            assert log.of("resolve_byprop")[0][0][:2] == (want_prop, want_value), (kwargs, log.of("resolve_byprop"))
            assert log.count("StreamInlet") == (1 if code is None else 0), "no inlet unless exactly one stream matches"
    # the stream's own description must fit live.json: the number of channels, and numbers (not text)
    for kind, kw in (("channels", dict(channels=3)), ("text", dict(fmt=3)), ("undefined", dict(fmt=0))):
        log = logs.new()
        with installed(pylsl=make_lsl(log, [FakeInfo(log, **kw)])):
            e = problem_of(M.LslSource(lsl_cfg(2), Manual().ctx()).open)
            assert e.code == "bad_settings" and e.retry is False and log.count("StreamInlet") == 0, kind
    for fmt in (1, 2, 4, 5, 6, 7):                                              # the number formats of the C interface
        log = logs.new()
        with installed(pylsl=make_lsl(log, [FakeInfo(log, channels=2, fmt=fmt)])):
            M.LslSource(lsl_cfg(2), Manual().ctx()).open()
            assert log.count("StreamInlet") == 1, fmt
    with installed(pylsl=make_lsl(logs.new(), resolve_error=RuntimeError(SENTINEL))):
        e = problem_of(M.LslSource(lsl_cfg(2), Manual().ctx()).open)
        assert e.code == "unexpected" and SENTINEL not in str(e), e.code
    broken = make_lsl(logs.new())
    del broken.resolve_byprop
    broken.__getattr__ = lambda name: (_ for _ in ()).throw(AttributeError(name))
    with installed(pylsl=broken):
        assert problem_of(M.LslSource(lsl_cfg(2), Manual().ctx()).open).code == "not_set_up", "an installed package that lacks a call is not set up"
    assert logs.names() <= LSL_ALLOWED, sorted(logs.names() - LSL_ALLOWED)


@guarded
def chk_lsl_text_and_odd_samples(M):
    log = Log()
    info = FakeInfo(log, channels=2, fmt=1)
    odd_time = ("data", [1.0, 2.0], float("nan"), [(3.0, 4.0), "ab", None, [5.0]], [1.0, 2.0, 3.0, 4.0])
    lsl = make_lsl(log, [info], [odd_time])
    with installed(pylsl=lsl):
        src = M.LslSource(lsl_cfg(2), Manual().ctx())
        src.open()
        got = src.read(0.1)
        # a time that is not a number: no device time (the hub then stamps the row with its arrival); a tuple is a sample; text and None are not samples; a short sample is handed on
        assert got == [L.Reading((1.0, 2.0), None, None), L.Reading((3.0, 4.0), None, 1_000_000_000), L.Reading((5.0,), None, 4_000_000_000)], got
        assert src.counters()["bad_samples"] == 2 and src.counters()["samples"] == 3, src.counters()


@guarded
def chk_pupil(M):
    logs = Logs()
    log = logs.new()
    t = 1700000000.5                                                            # exactly representable: 1,700,000,000,500,000,000 ns
    full = datum(x=1.5, y=2.5, worn=True, pupil_diameter_left=3.25, pupil_diameter_right=3.5, timestamp_unix_seconds=t)
    no_pupil = datum(x=0.5, y=0.25, worn=False, timestamp_unix_seconds=12.5)         # no pupil fields: empty values
    script = [full, no_pupil, None, TimeoutError(), full, RuntimeError(SENTINEL)]
    full_reading = L.Reading((1.5, 2.5, 1.0, 3.25, 3.5), None, 1_700_000_000_500_000_000)
    with installed(make_pupil(log, script)):
        src = M.PupilSource(pupil_cfg(5), Manual().ctx())
        assert src.time_basis == "device_mapped" and isinstance(src.device_clock, L.DeviceClock)
        src.open()
        assert log.of("discover_one_device") == [((), {"max_search_duration_seconds": A.PUPIL_DISCOVER_S})] and A.PUPIL_DISCOVER_S == 3.0 and log.count("Device") == 0, log.calls
        got = src.read(0.25)
        # the first call waits (0.25), the others are taken only if they are already there (the shortest wait): full, then no_pupil, then the None ends it
        assert got == [full_reading, L.Reading((0.5, 0.25, 0.0, None, None), None, 12_500_000_000)], got
        assert [k["timeout_seconds"] for _, k in log.of("receive_gaze_datum")] == [0.25, S.MIN_WAIT_S, S.MIN_WAIT_S], log.of("receive_gaze_datum")
        assert src.read(0.25) == [], "a library that raises on a timeout is not a problem"
        # the datum is handed over, and the failure right after it is the next call's: the port is let go at once
        assert src.read(0.25) == [full_reading] and log.count("close") == 1, (log.count("close"))
        e = problem_of(src.read, 0.25)
        assert e.code == "lost" and SENTINEL not in str(e) and src.counters() == {"datums": 3, "connects": 1}, (e.code, src.counters())
        src.close()
        assert log.count("close") == 1
    log = logs.new()                                                            # fewer channels: the first fields only
    with installed(make_pupil(log, [full])):
        src = M.PupilSource(pupil_cfg(3), Manual().ctx())
        src.open()
        assert src.read(0.25) == [L.Reading((1.5, 2.5, 1.0), None, 1_700_000_000_500_000_000)]
    log = logs.new()                                                            # a search that finds nothing
    with installed(make_pupil(log, discovered=False)):
        e = problem_of(M.PupilSource(pupil_cfg(3), Manual().ctx()).open)
        assert e.code == "unreachable" and e.retry is True
    # a host: the checked address goes to the library (never the name) with the port of live.json; a host without a port is not guessed at
    e = problem_of(M.PupilSource, over(pupil_cfg(3), host="192.168.1.5"), Manual().ctx())
    assert e.code == "bad_settings" and e.retry is False, e.code
    for cfg, ctx, want in ((pupil_cfg(3, host="192.168.1.5", port=9100), Manual().ctx(), ("192.168.1.5", 9100)), (pupil_cfg(3, host="192.168.1.5", port=8081), Manual().ctx(), ("192.168.1.5", 8081)),
                           (pupil_cfg(3, host="phone.example.test", port=9100), Manual().ctx(Resolver(["10.7.7.7"])), ("10.7.7.7", 9100))):
        log = logs.new()
        with installed(make_pupil(log)):
            M.PupilSource(cfg, ctx).open()
            assert log.of("Device") == [((), {"address": want[0], "port": want[1]})] and log.count("discover_one_device") == 0, (want, log.calls)
    # a public address, or a name that resolves to one, never reaches the package
    for resolver in (Resolver(["8.8.8.8"]), Resolver(["10.1.1.1", "1.1.1.1"])):
        log = logs.new()
        with spying(make_pupil(log)) as spy:
            e = problem_of(M.PupilSource(pupil_cfg(3, host="phone.example.test", port=9100), Manual().ctx(resolver)).open)
            assert e.code == "not_local" and e.retry is False and spy.asked == [] and log.calls == [], (e.code, spy.asked, log.calls)
    log = logs.new()
    with spying(make_pupil(log)) as spy:                                        # a name that is not found
        e = problem_of(M.PupilSource(pupil_cfg(3, host="phone.example.test", port=9100), Manual().ctx(Resolver(OSError(SENTINEL)))).open)
        assert e.code == "name_not_found" and spy.asked == [] and SENTINEL not in str(e), e.code
    with mock.patch.object(L, "check_private_hosts", return_value=["8.8.8.8"]):    # the second look at the address that is about to be used
        log = logs.new()
        with spying(make_pupil(log)) as spy:
            e = problem_of(M.PupilSource(pupil_cfg(3, host="192.168.1.5", port=9100), Manual().ctx()).open)
            assert e.code == "not_local" and spy.asked == [] and log.calls == []
    log = logs.new()                                                            # a failure inside the library: a fixed sentence
    with installed(make_pupil(log, device_error=RuntimeError(SENTINEL))):
        e = problem_of(M.PupilSource(pupil_cfg(3, host="192.168.1.5", port=9100), Manual().ctx()).open)
        assert e.code == "unreachable" and SENTINEL not in str(e)
    assert logs.names() <= PUPIL_ALLOWED, sorted(logs.names() - PUPIL_ALLOWED)


@guarded
def chk_serial(M):
    logs = Logs()
    log = logs.new()
    # "1.5,2\n3," arrives in one chunk (its first byte is read, then the 7 that wait), then "4\n5,6\n" (1 + 5)
    serial = make_serial(log, [b"1.5,2\n3,", b"4\n5,6\n"])
    with installed(serial=serial):
        src = M.SerialSource(serial_cfg(2, baud=9600), Manual().ctx())
        assert src.time_basis == "arrival"
        src.open()
        assert log.of("Serial") == [((), {"port": "COM7", "baudrate": 9600, "timeout": A.SERIAL_FIRST_TIMEOUT_S, "extra": {}})], log.of("Serial")
        assert src.read(0.25) == [(1.5, 2.0)] and log.of("read") == [((1,), {}), ((7,), {})], (log.of("read"))
        assert src.read(0.25) == [(3.0, 4.0), (5.0, 6.0)], "the first line was cut in two reads"
        assert src.read(0.5) == [] and serial.ports[0].timeout == 0.5, serial.ports[0].timeout
        assert log.of("set_timeout") == [((0.25,), {}), ((0.5,), {})], "the timeout of the port follows the wait the hub asks for, and is set only when it changes"
        serial.chunks.append(b"9,")                                             # a line that is cut by the end of the connection ...
        assert src.read(0.25) == []
        assert src.counters() == {"bytes": 16, "connects": 1, "lines": 3, "blank_lines": 0, "long_lines": 0, "cut_lines": 0}, src.counters()
        src.close()
        assert log.count("close") == 1 and src.counters()["cut_lines"] == 1, "... is dropped and counted"
        assert problem_of(src.read, 0.25).code == "lost"
        serial.chunks.append(b"7,8\n")                                          # ... and does not stick to the first line of the next connection
        src.open()
        assert src.read(0.25) == [(7.0, 8.0)] and src.counters()["connects"] == 2 and len(serial.ports) == 2, src.counters()
        src.close()
    log = logs.new()                                                            # the separator of live.json, the baud rate, text that is not a number
    serial = make_serial(log, [b"1;x\n2;3\r\n"])
    with installed(serial=serial):
        src = M.SerialSource(serial_cfg(2, baud=115200, separator="semicolon"), Manual().ctx())
        src.open()
        assert log.of("Serial")[0][1]["baudrate"] == 115200
        assert src.read(0.25) == [(1.0, None), (2.0, 3.0)]
    log = logs.new()                                                            # a port that cannot be opened, a read that fails
    with installed(serial=make_serial(log, open_error=SENTINEL + " COM7")):
        e = problem_of(M.SerialSource(serial_cfg(2), Manual().ctx()).open)
        assert e.code == "refused" and e.retry is True and SENTINEL not in str(e) and "COM7" not in str(e)
    log = logs.new()
    serial = make_serial(log, [b"1,2\n"], fail_on_read=2)
    with installed(serial=serial):
        src = M.SerialSource(serial_cfg(2), Manual().ctx())
        src.open()
        e = problem_of(src.read, 0.25)                                         # the first read(1) is fine, the read of the rest fails
        assert e.code == "lost" and SENTINEL not in str(e) and log.count("close") == 1, (e.code, log.count("close"))
    assert logs.names() <= SERIAL_ALLOWED, sorted(logs.names() - SERIAL_ALLOWED)


@guarded
def chk_ble(M):
    logs = Logs()
    log = logs.new()
    bleak = make_bleak(log)
    before = set(ble_threads())                                                 # threads of other runs (a mutant may leave one behind) are not ours

    def mine():
        return [t for t in ble_threads() if t not in before]
    with installed(bleak=bleak):
        src = M.BleSource(ble_cfg(4), Manual().ctx())
        assert src.time_basis == "arrival" and src.device_clock is None
        src.open()
        assert len(mine()) == 1
        assert log.of("BleakClient") == [((MAC,), {"timeout": A.BLE_CONNECT_S, "callback": True, "extra": {}})] and A.BLE_CONNECT_S == 8.0, log.of("BleakClient")
        assert log.of("start_notify") == [((HR_UUID,), {})] and A.HEART_RATE_MEASUREMENT == HR_UUID, log.of("start_notify")
        client = bleak.clients[0]
        assert src.read(0.01) == [], "nothing arrived: an empty answer, not a problem"
        client.push(b"\x1f\x2c\x01\x10\x00\x00\x04")                              # 300 bpm, contact, energy 16, one RR of 1000 ms
        client.push(b"\x10\x3c\x20\x03\x00\x04")                                  # 60 bpm, two RR: 781.25 ms and 1000 ms
        client.push(b"\x00")                                                      # cut: bad
        client.push(b"\x00\x48")                                                  # 72 bpm, nothing else: empty values
        client.flush()
        got = src.read(0.01)
        assert got == [L.Reading((300.0, 1000.0, 16.0, 1.0)), L.Reading((60.0, 781.25, None, None)), L.Reading((60.0, 1000.0, None, None)), L.Reading((72.0, None, None, None))], got
        assert src.counters() == {"packets": 3, "bad_packets": 1, "dropped_packets": 0, "connects": 1}, src.counters()
        client.push(b"\x00\x50")
        client.flush()
        client.drop()
        client.flush()
        assert src.read(0.01) == [L.Reading((80.0, None, None, None))], "what arrived before the loss is handed over first"
        e = problem_of(src.read, 0.01)
        assert e.code == "lost" and e.retry is True, e.code
        src.close()
        src.close()
        assert log.count("disconnect") == 1 and mine() == [], (log.count("disconnect"), mine())
        # open again after a loss: a fresh client, a fresh queue, no stale 'lost'
        src.open()
        assert len(bleak.clients) == 2 and len(mine()) == 1 and src.counters()["connects"] == 2
        bleak.clients[1].push(b"\x00\x41")
        bleak.clients[1].flush()
        assert src.read(0.01) == [L.Reading((65.0, None, None, None))]
        src.close()
        assert mine() == []
    # only the first channels; only the heart rate: one row per notification
    log = logs.new()
    bleak = make_bleak(log)
    with installed(bleak=bleak):
        src = M.BleSource(ble_cfg(1), Manual().ctx())
        src.open()
        bleak.clients[0].push(b"\x10\x3c\x20\x03\x00\x04")
        bleak.clients[0].flush()
        assert src.read(0.01) == [L.Reading((60.0,))]
        src.close()
    # a queue that is full: the newest notifications are counted as dropped, not held
    log = logs.new()
    bleak = make_bleak(log)
    with installed(bleak=bleak), mock.patch.object(M, "BLE_QUEUE", 3):
        src = M.BleSource(ble_cfg(1), Manual().ctx())
        src.open()
        for rate in (61, 62, 63, 64, 65):
            bleak.clients[0].push(bytes([0, rate]))
        bleak.clients[0].flush()
        assert src.read(0.01) == [L.Reading((61.0,)), L.Reading((62.0,)), L.Reading((63.0,))] and src.counters()["dropped_packets"] == 2, src.counters()
        src.close()
    # a connection that cannot be made, or never answers: a fixed sentence, and no thread left
    log = logs.new()
    with installed(bleak=make_bleak(log, connect_error=RuntimeError(SENTINEL + " " + MAC))):
        src = M.BleSource(ble_cfg(2), Manual().ctx())
        e = problem_of(src.open)
        assert e.code == "refused" and e.retry is True and SENTINEL not in str(e) and MAC not in str(e) and mine() == [], (e.code, mine())
        assert log.count("disconnect") == 1, "a client that did not connect is let go"
    with installed(bleak=make_bleak(logs.new(), connect_error=AttributeError("x"))):
        assert problem_of(M.BleSource(ble_cfg(2), Manual().ctx()).open).code == "not_set_up", "a library that lacks what the shim needs is not set up"
    log = logs.new()
    with installed(bleak=make_bleak(log, connect_hangs=True)):
        src = M.BleSource(ble_cfg(2), Manual().ctx(), connect_s=0.05)
        e = problem_of(src.open)
        assert e.code == "timed_out" and e.retry is True and mine() == [], (e.code, mine())
        assert problem_of(src.read, 0.01).code == "lost"
    assert logs.names() <= BLE_ALLOWED, sorted(logs.names() - BLE_ALLOWED)


CENTRAL = {"heart_rate": chk_heart_rate, "seconds": chk_seconds, "not_set_up": chk_not_set_up, "lazy": chk_lazy, "lsl": chk_lsl, "lsl_odd": chk_lsl_text_and_odd_samples,
           "pupil": chk_pupil, "serial": chk_serial, "ble": chk_ble}


def after(anchor, old, new):
    """An edit: `old` -> `new` at its first place after `anchor` (which must occur once)."""
    def edit(src):
        assert src.count(anchor) == 1, f"the anchor must occur once, found {src.count(anchor)}: {anchor[:60]!r}"
        i = src.index(anchor)
        j = src.index(old, i)
        return src[:j] + new + src[j + len(old):]
    return edit


# (central check, text in the source, what to put in its place) or (central check, an edit function): each change is a mistake that a plausible edit could make
MUTATIONS = [
    ("heart_rate", "rate = b[1] | (b[2] << 8) if flags & 0x01 else b[1]", "rate = b[1]"),
    ("heart_rate", "contact = bool(flags & 0x02) if flags & 0x04 else None", "contact = bool(flags & 0x02)"),
    ("heart_rate", "contact = bool(flags & 0x02) if flags & 0x04 else None", "contact = bool(flags & 0x04) if flags & 0x02 else None"),
    ("heart_rate", "* 1000 / 1024 for i in range(pos, n, 2))", "* 1000 / 1000 for i in range(pos, n, 2))"),
    ("heart_rate", "* 1000 / 1024 for i in range(pos, n, 2))", "/ 1024 for i in range(pos, n, 2))"),
    ("heart_rate", "if n < 2 or b[0] & 0xE0:", "if n < 2:"),
    ("heart_rate", "if rest < 2 or rest % 2:", "if rest < 2:"),
    ("heart_rate", "return HeartRate(rate, contact, energy, rr) if pos == n else None", "return HeartRate(rate, contact, energy, rr)"),
    ("heart_rate", "energy = b[pos] | (b[pos + 1] << 8)", "energy = b[pos]"),
    ("heart_rate", "if n < pos + 2:", "if n < pos + 1:"),
    ("heart_rate", "if n < pos:\n        return None", "if False:\n        return None"),
    ("heart_rate", "intervals = beat.rr_ms if n_channels >= 2 and beat.rr_ms else (None,)", "intervals = beat.rr_ms or (None,)"),
    ("heart_rate", "contact = None if beat.contact is None else (1.0 if beat.contact else 0.0)", "contact = 1.0 if beat.contact else 0.0"),
    ("heart_rate", "if not isinstance(data, (bytes, bytearray, memoryview)):", "if False:"),
    ("seconds", "fraction, whole = math.modf(value)", "whole, fraction = math.modf(value)"),
    ("seconds", "return int(whole) * NS + round(fraction * NS)", "return int(value * 1e9)"),
    ("seconds", "if not math.isfinite(value) or abs(value) > MAX_ABS_DEVICE_S:", "if not math.isfinite(value):"),
    ("seconds", "if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):", "if not isinstance(seconds, (int, float)):"),
    ("not_set_up", after("importlib.import_module(\"bleak\")", "raise SourceProblem(\"not_set_up\") from None", "raise SourceProblem(\"unexpected\") from None"), None),
    ("not_set_up", after("importlib.import_module(\"pylsl\")", "except Exception:", "except ImportError:"), None),
    ("not_set_up", after("importlib.import_module(\"serial\")", "except Exception:", "except ImportError:"), None),
    ("not_set_up", after("importlib.import_module(\"pupil_labs.realtime_api.simple\")", "except Exception:", "except ImportError:"), None),
    ("lazy", "self._resolve_s = resolve_s\n", "self._resolve_s = resolve_s\n        _load_pylsl()\n"),
    ("lazy", "self._max_read = max_read_bytes\n        self._port = None", "self._max_read = max_read_bytes\n        _load_pyserial()\n        self._port = None"),
    ("lazy", "self._discover_s, self._max_batch = discover_s, max_batch\n", "self._discover_s, self._max_batch = discover_s, max_batch\n        _load_eye_tracker_client()\n"),
    ("lsl", "\"name\", self._name, 1, self._resolve_s", "\"type\", self._name, 1, self._resolve_s"),
    ("lsl", "if len(found) > 1:", "if len(found) > 2:"),
    ("lsl", "if info.channel_count() != len(self._cfg.channels) or info.channel_format() in text_formats:", "if info.channel_format() in text_formats:"),
    ("lsl", "if info.channel_count() != len(self._cfg.channels) or info.channel_format() in text_formats:", "if info.channel_count() != len(self._cfg.channels):"),
    ("lsl", "out.append(live.Reading(values, None, seconds_to_ns(stamp)))", "out.append(live.Reading(values, None, None))"),
    ("lsl", "recover=False)", "recover=True)"),
    ("lsl", "pairs.extend(zip(chunk or [], stamps or []))", "pass"),
    ("lsl", "inlet.close_stream()", "pass"),
    ("lsl", "inlet.pull_sample(timeout=timeout_s)", "inlet.pull_sample(timeout=0.0)"),
    ("lsl", "found = [info for info in found if info.type() == self._type]", "found = [info for info in found if info.type() != self._type]"),
    ("lsl", "raise SourceProblem(\"name_not_found\")", "raise SourceProblem(\"unreachable\")"),
    ("lsl", after("pairs = self._pull(inlet, _timeout(max_wait_s))", "raise SourceProblem(\"lost\") from None", "raise"), None),
    ("lsl", "inlet.close_stream()", "inlet.push_sample([0.0])"),
    ("lsl_odd", "if not isinstance(sample, (str, bytes, bytearray)):", "if True:"),
    ("lsl_odd", "except TypeError:\n                    values = None", "except TypeError:\n                    values = ()"),
    ("pupil", "targets = self._check_host()\n        client = _load_eye_tracker_client()", "targets = None if self._host is None else [(self._host, self._port)]\n        client = _load_eye_tracker_client()"),
    ("pupil", "targets = self._check_host()\n        client = _load_eye_tracker_client()", "client = _load_eye_tracker_client()\n        targets = self._check_host()"),
    ("pupil", "PUPIL_FIELDS = (\"x\", \"y\", \"worn\",", "PUPIL_FIELDS = (\"y\", \"x\", \"worn\","),
    ("pupil", "return 1.0 if x else 0.0", "return None"),
    ("pupil", "datum = self._receive(device, MIN_WAIT_S)", "datum = None"),
    ("pupil", after("# a library may raise instead of returning None", "pass", "raise SourceProblem(\"lost\") from None"), None),
    ("pupil", "getattr(datum, \"timestamp_unix_seconds\", None)", "getattr(datum, \"timestamp_seconds\", None)"),
    ("pupil", "max_search_duration_seconds=self._discover_s", "max_search_duration_seconds=0"),
    ("pupil", "return client.Device(address=target[0], port=target[1])", "return client.Device(address=target[0], port=8080)"),
    ("pupil", "if not live.is_allowed_ip(ip.partition(\"%\")[0]):", "if False:"),
    ("pupil", after("device = self._connect(client, target)", "if device is None:", "if False:"), None),
    ("pupil", "device.close()", "device.send_event(\"x\")"),
    ("pupil", "targets = live.connect_targets(self._host, self._port, self._ctx.resolver)", "targets = [(ip, 8080) for ip, _ in live.connect_targets(self._host, self._port, self._ctx.resolver)]"),
    ("pupil", "if self._host is not None and self._port is None:", "if False:"),
    ("serial", "baudrate=self._baud", "baudrate=115200"),
    ("serial", "raise SourceProblem(\"refused\") from None", "raise SourceProblem(\"lost\") from None"),
    ("serial", "data = port.read(1)", "data = port.read(self._max_read)"),
    ("serial", "if timeout_s != self._timeout_s:", "if False:"),
    ("serial", "return self._parser.feed(data)", "return []"),
    ("serial", "self._bytes += len(data)\n        return self._parser.feed(data)", "self._bytes += len(data)\n        self._port.write(b\"x\")\n        return self._parser.feed(data)"),
    ("serial", "more = port.read(min(waiting, self._max_read - 1))", "more = b\"\""),
    ("serial", "self._parser = LineParser(s.get(\"separator\", \",\"), max_line_bytes)", "self._parser = LineParser(\",\", max_line_bytes)"),
    ("serial", after("data = self._read_bytes(port, _timeout(max_wait_s))", "raise SourceProblem(\"lost\") from None", "return []"), None),
    ("serial", "port.close()", "pass"),
    ("ble", "f\"{0x2A37:08x}\"", "f\"{0x2A38:08x}\""),
    ("ble", "def _on_disconnect(self, _client) -> None:\n        self._lost.set()", "def _on_disconnect(self, _client) -> None:\n        pass"),
    ("ble", "disconnected_callback=self._on_disconnect, ", ""),
    ("ble", "await client.start_notify(HEART_RATE_MEASUREMENT, self._on_notify)", "await client.start_notify(HEART_RATE_MEASUREMENT, self._on_notify)\n            await client.write_gatt_char(HEART_RATE_MEASUREMENT, b\"\\x01\")"),
    ("ble", "raise SourceProblem(\"timed_out\") from None", "raise SourceProblem(\"refused\") from None"),
    ("ble", "link.close()", "pass"),
    ("ble", after("beat = parse_heart_rate(packet)", "self._bad += 1", "pass"), None),
    ("ble", "out.extend(live.Reading(values) for values in heart_rate_rows(beat, n))", "out.append(live.Reading(heart_rate_rows(beat, n)[0]))"),
    ("ble", "except queue.Full:\n            self._dropped += 1", "except queue.Full:\n            pass"),
    ("ble", "if beat is None:", "if False:"),
    ("ble", "return importlib.import_module(\"bleak\")", "return importlib.import_module(\"bleak_x\")"),
    ("ble", "raise SourceProblem(\"not_set_up\" if isinstance(e, AttributeError) else \"refused\") from None", "raise SourceProblem(\"refused\") from None"),
    ("ble", "await client.connect()", "await client.connect()\n            await client.pair()"),
    ("ble", after("def _on_notify(self, _characteristic, data)", "q.put_nowait(bytes(data))", "q.put_nowait(bytes(data)[:1])"), None),
    ("ble", "link.run(self._disconnect(client), BLE_CLOSE_S)", "pass"),
]


def apply_edit(src, edit, replacement):
    if callable(edit):
        return edit(src)
    assert src.count(edit) == 1, f"the text to change must occur once in the source, found {src.count(edit)}: {edit[:70]!r}"
    assert edit != replacement
    return src.replace(edit, replacement)


def load_mutant(edit, replacement=None):
    mutated = apply_edit(SOURCE, edit, replacement)
    assert mutated != SOURCE
    module = types.ModuleType("gazewake.live_adapters_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module
    try:
        with mock.patch.dict(S._FACTORIES):                                     # the mutant registers its kinds in a copy of the registry; the real ones come back afterwards
            for kind in S.ADAPTER_KINDS:
                S._FACTORIES.pop(kind, None)
            exec(compile(mutated, "live_adapters_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


class Mutations(unittest.TestCase):
    """The checks are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(A)

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL))
        for name, edit, replacement in MUTATIONS:
            label = f"{name}: {(edit if isinstance(edit, str) else 'edit')[:50]!r} -> {(replacement or '')[:40]!r}"
            with self.subTest(label):
                mutant = load_mutant(edit, replacement)
                with self.assertRaises(AssertionError, msg=f"the check {name!r} did not notice the change"):
                    CENTRAL[name](mutant)

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CENTRAL) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")


# ---------------------------------------------------------------------------------------------------------------------------------
# the packet decoder against independent code
# ---------------------------------------------------------------------------------------------------------------------------------
class HeartRatePacket(unittest.TestCase):
    def test_every_combination_of_flags_decodes_to_what_the_encoder_put_in(self):
        count = 0
        for wide in (False, True):
            for support in (False, True):
                for detected in (False, True):
                    for energy in (None, 0, 16, 65535):
                        for rr in ((), (1024,), (800, 1024), (1, 65535, 2)):
                            rate = 300 if wide else 72
                            data = encode_hr(rate, wide=wide, support=support, detected=detected, energy=energy, rr_raw=rr)
                            want = (rate, detected if support else None, energy, tuple(r * 1000 / 1024 for r in rr))
                            self.assertEqual(tuple(A.parse_heart_rate(data)), want, data.hex())
                            self.assertEqual(decode_hr(data), want, data.hex())
                            count += 1
        self.assertEqual(count, 2 * 2 * 2 * 4 * 4)

    def test_a_packet_cut_anywhere_or_with_a_byte_too_many_is_refused_and_never_crashes(self):
        for wide in (False, True):
            for energy in (None, 7):
                for rr in ((), (1024,), (800, 1024)):
                    data = encode_hr(300 if wide else 72, wide=wide, support=True, detected=True, energy=energy, rr_raw=rr)
                    self.assertIsNotNone(A.parse_heart_rate(data))
                    fixed = 1 + (2 if wide else 1) + (2 if energy is not None else 0)           # the flags, the rate, the energy: what comes before the RR values
                    whole_values = {fixed + 2 * k for k in range(1, len(rr))}                  # a cut between two RR values leaves a packet with fewer values: it is complete
                    for cut in range(len(data)):
                        short = data[:cut]
                        if cut in whole_values:
                            self.assertEqual(len(A.parse_heart_rate(short).rr_ms), (cut - fixed) // 2, short.hex())
                        else:
                            self.assertIsNone(A.parse_heart_rate(short), short.hex())
                    self.assertIsNone(A.parse_heart_rate(data + b"\x00"), data.hex())
                    if rr:
                        self.assertIsNone(A.parse_heart_rate(data[:-1] + b"\x00\x00"), "an odd number of bytes in the RR field is cut")

    def test_the_reserved_bits_make_a_packet_unreadable(self):
        for reserved in (0x20, 0x40, 0x80, 0xE0):
            self.assertIsNone(A.parse_heart_rate(encode_hr(72, reserved=reserved)), hex(reserved))

    def test_random_bytes_agree_with_the_second_decoder_and_never_raise(self):
        rng = random.Random(7)
        seen_ok = 0
        for _ in range(20000):
            n = rng.choice((0, 1, 2, 3, 4, 5, 6, 7, 8, 9))
            data = bytes(rng.choice((0, 1, 2, 3, 4, 8, 16, 0x1F, 0xFF, rng.randrange(256))) if i == 0 else rng.randrange(256) for i in range(n))
            got = A.parse_heart_rate(data)
            want = decode_hr(data)
            self.assertEqual(None if got is None else tuple(got), want, data.hex())
            seen_ok += got is not None
        self.assertGreater(seen_ok, 500, "the random cases must include many valid packets")

    def test_the_uuid_is_the_standard_number_in_the_base_and_is_not_written_out_in_the_file(self):
        self.assertEqual(A.HEART_RATE_MEASUREMENT, HR_UUID)
        self.assertIsNone(re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", SOURCE), "an identifier-shaped literal in the source")

    def test_the_channel_table_and_the_other_tables_are_pinned(self):
        self.assertEqual(A.HEART_RATE_FIELDS, ("heart_rate", "rr_interval_ms", "energy_expended", "sensor_contact"))
        self.assertEqual(A.PUPIL_FIELDS, ("x", "y", "worn", "pupil_diameter_left", "pupil_diameter_right"))
        self.assertEqual((A.BLE_CONNECT_S, A.LSL_RESOLVE_S, A.PUPIL_DISCOVER_S, A.MAX_ABS_DEVICE_S), (8.0, 3.0, 3.0, 4.0e9))


class Seconds(unittest.TestCase):
    def test_the_plain_product_is_wrong_and_the_function_is_exact_at_the_size_of_a_unix_time(self):
        rng = random.Random(11)
        values = [rng.uniform(1.6e9, 1.8e9) for _ in range(2000)]
        naive = sum(int(v * 1e9) != exact_ns(v) for v in values)
        ours = sum(A.seconds_to_ns(v) != exact_ns(v) for v in values)
        self.assertGreater(naive, 1000, "the plain product is off for most Unix times: this is why the function exists")
        self.assertEqual(ours, 0)

    def test_small_times_and_the_two_edges(self):
        for v in (0.001, 0.000000001, 1e-9 * 3, 99.999999999, 123456.789):
            self.assertEqual(A.seconds_to_ns(v), exact_ns(v), v)
        self.assertEqual(A.seconds_to_ns(A.MAX_ABS_DEVICE_S), 4_000_000_000 * NS)
        self.assertIsNone(A.seconds_to_ns(math.nextafter(A.MAX_ABS_DEVICE_S, math.inf)))
        self.assertLess(A.MAX_ABS_DEVICE_S * NS, 1 << 62, "every accepted time is one that live.DeviceClock takes")


# ---------------------------------------------------------------------------------------------------------------------------------
# the four shims on their stand-ins
# ---------------------------------------------------------------------------------------------------------------------------------
class Lsl(unittest.TestCase):
    def test_the_stream_is_found_and_read(self):
        chk_lsl(A)
        chk_lsl_text_and_odd_samples(A)

    def test_a_stream_called_by_type_only_and_the_timeouts_are_bounded(self):
        log = Log()
        with installed(pylsl=make_lsl(log, [FakeInfo(log, "chest", "EEG", 2, 1)], [("none",)])):
            src = A.LslSource(lsl_cfg(2, stream_name=None, stream_type="EEG"), Manual().ctx())
            src.open()
            for bad in (0, -1, float("nan"), float("inf"), None, True, "1"):
                src.read(bad)
            src.read(1e9)
        waits = [k["timeout"] for _, k in log.of("pull_sample")]
        self.assertEqual(waits, [S.MIN_WAIT_S] * 7 + [60.0], "a wait that makes no sense is the shortest one, a huge one is cut at 60 s")

    def test_the_source_has_its_own_device_clock_and_the_hub_maps_the_times_with_it(self):
        # four samples at 100.000, 100.005, 100.010, 100.015 s on the device clock. The PC's anchored clock reads T0 + 50 s when the device reads 100 s, and each reading is
        # seen 10, 13, 17 and 12 ms late. The smallest delay (10 ms) is the offset, so every row is its device time + (T0 - 50 s) + 10 ms, whatever the delay of that
        # reading: T0 + 50.010 s, + 50.015, + 50.020, + 50.025
        clock = Manual(T0)
        dev_ns = [exact_ns(100.0 + 0.005 * i) for i in range(4)]
        delay_ms = [10, 13, 17, 12]
        arrivals = [T0 + 50 * NS + (dev_ns[i] - 100 * NS) + delay_ms[i] * 1_000_000 for i in range(4)]
        script = [("data", [float(i), 0.0], 100.0 + 0.005 * i, [], [], arrivals[i]) for i in range(4)]
        log = Log()
        cfg = lsl_cfg(2)
        hub = H.Hub([cfg], clock=clock, wait=lambda stop, seconds: stop.is_set(), atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        with installed(pylsl=make_lsl(log, [FakeInfo(log, "chest", "EEG", 2, 1)], script, clock)):
            runner = hub.start("belt", thread=False)
            for _ in range(6):
                runner.step()
            status = hub.status("belt")
            hub.stop("belt")
        samples = [s for e in events if e.kind == "batch" for s in e.samples]
        self.assertEqual([s.t_ns for s in samples], [T0 + 50 * NS + 10_000_000 + (dev_ns[i] - 100 * NS) for i in range(4)])
        self.assertEqual([s.t_ns - T0 - 50 * NS for s in samples], [10_000_000, 15_000_000, 20_000_000, 25_000_000], "hand-computed: 5 ms apart")
        self.assertEqual([s.flags for s in samples], [0, 0, 0, 0])
        self.assertEqual([s.values for s in samples], [(float(i), 0.0) for i in range(4)])
        self.assertEqual((status["time_basis"], status["kind_info"]["verification"]["status"], status["kind_info"]["verification"]["verified"]), ("device_mapped", "unverified", False))
        self.assertEqual(log.count("close_stream"), 1, "the hub's stop closes the inlet")

    def test_a_loss_gives_one_disconnect_gap_and_the_new_connection_starts_a_new_device_clock(self):
        # at 2 Hz. Connection 1: the device reads 10.0 s and 10.5 s when the PC reads T0 + 60 s and T0 + 60.5 s (offset T0 + 50 s). Then the read fails. The device is
        # restarted: its clock reads 5.0 s when the PC reads T0 + 70 s (offset T0 + 65 s). The hub resets the device clock at the new connection, so the first row of the
        # new connection is exactly its arrival time, T0 + 70 s. Without the reset the smallest offset of the old connection (T0 + 50 s) would put it at T0 + 55 s.
        clock = Manual(T0)
        script = [("data", [1.0], 10.0, [], [], T0 + 60 * NS), ("data", [2.0], 10.5, [], [], T0 + 60 * NS + 500_000_000), ("raise", RuntimeError(SENTINEL)),
                  ("data", [3.0], 5.0, [], [], T0 + 70 * NS), ("none",)]
        log = Log()
        cfg = lsl_cfg(1, rate_hz=2)
        hub = H.Hub([cfg], clock=clock, wait=lambda stop, seconds: stop.is_set(), atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        with installed(pylsl=make_lsl(log, [FakeInfo(log, "chest", "EEG", 1, 1)], script, clock)):
            runner = hub.start("belt", thread=False)
            delays = [runner.step() for _ in range(3)]                          # connect, sample 1, sample 2
            self.assertEqual(delays, [0.0, 0.0, 0.0])
            self.assertEqual(runner.step(), 1.0, "the read fails: the first back-off is one second")
            status_lost = hub.status("belt")
            clock.t = T0 + 69 * NS                                              # the back-off has passed
            runner.step()                                                       # reconnect
            runner.step()                                                       # sample 3
            hub.stop("belt")
        samples = [s for e in events if e.kind == "batch" for s in e.samples]
        self.assertEqual([s.t_ns for s in samples], [T0 + 60 * NS, T0 + 60 * NS + 500_000_000, T0 + 70 * NS])
        gaps = [g for e in events for g in e.gaps]
        self.assertEqual([g.kind for g in gaps], ["disconnect"])
        # from the last row before the loss to the first row after it: 9.5 s = 19 periods of 0.5 s, so 18 values are missing
        self.assertEqual((gaps[0].t_start_ns, gaps[0].t_end_ns, gaps[0].missing), (T0 + 60 * NS + 500_000_000, T0 + 70 * NS, 18))
        self.assertEqual((status_lost["state"], status_lost["problem"], status_lost["last_error"]), ("reconnecting", "lost", S.PROBLEM_TEXT["lost"]))
        self.assertNotIn(SENTINEL, json.dumps(status_lost) + repr(events))
        self.assertEqual(log.count("StreamInlet"), 2, "a new inlet after the loss")


class Pupil(unittest.TestCase):
    def test_the_gaze_data_are_mapped_to_the_channels_in_order(self):
        chk_pupil(A)

    def test_a_name_with_several_addresses_is_tried_on_each_in_turn(self):
        """The first address does not answer (the library raises), the second does: the library is asked for both, in the order given, and the source ends up connected."""
        log = Log()
        stubs = make_pupil(log)
        simple = stubs["pupil_labs.realtime_api.simple"]
        real = simple.Device

        def device(address, port, **kw):
            if address == "::1":
                log.add("Device", address=address, port=port)
                raise RuntimeError(SENTINEL)
            return real(address=address, port=port, **kw)

        simple.Device = device
        with installed(stubs):
            src = A.PupilSource(pupil_cfg(3, host="phone.example.test", port=9100), Manual().ctx(Resolver(["::1", "127.0.0.1"])))
            src.open()
        self.assertEqual([k["address"] for _, k in log.of("Device")], ["::1", "127.0.0.1"])
        self.assertEqual(src.counters()["connects"], 1)
        log = Log()
        stubs = make_pupil(log, device_error=RuntimeError(SENTINEL))
        with installed(stubs):
            e = problem_of(A.PupilSource(pupil_cfg(3, host="phone.example.test", port=9100), Manual().ctx(Resolver(["::1", "127.0.0.1"]))).open)
        self.assertEqual((e.code, e.retry, [k["address"] for _, k in log.of("Device")]), ("unreachable", True, ["::1", "127.0.0.1"]))
        self.assertNotIn(SENTINEL, str(e))

    def test_a_run_through_the_hub_maps_the_unix_times_of_the_device(self):
        # the phone's clock is 7 s behind the PC; the readings are seen 9, 12 and 10 ms late: the smallest delay (9 ms) is the offset, so every row is its device time + 7.009 s
        clock = Manual(T0)
        stamps = [1700000000.25, 1700000000.255, 1700000000.26]
        dev_ns = [exact_ns(s) for s in stamps]
        arrivals = [dev_ns[0] + 7 * NS + 9_000_000, dev_ns[1] + 7 * NS + 12_000_000, dev_ns[2] + 7 * NS + 10_000_000]
        log = Log()
        stubs = make_pupil(log)
        script = stubs["pupil_labs.realtime_api.simple"].script                  # the list the stand-in reads from: what is appended is what the device 'sends' next
        cfg = pupil_cfg(2, host="192.168.1.5", port=9100)
        hub = H.Hub([cfg], clock=clock, wait=lambda stop, seconds: stop.is_set(), atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        with installed(stubs):
            runner = hub.start("gaze", thread=False)
            runner.step()                                                       # connect
            for s, arrival in zip(stamps, arrivals):
                clock.t = arrival
                script.append(datum(x=1.5, y=2.5, worn=True, timestamp_unix_seconds=s))
                runner.step()
            status = hub.status("gaze")
            hub.stop("gaze")
        samples = [s for e in events if e.kind == "batch" for s in e.samples]
        self.assertEqual([s.t_ns for s in samples], [d + 7 * NS + 9_000_000 for d in dev_ns])
        self.assertEqual([s.values for s in samples], [(1.5, 2.5)] * 3)
        self.assertEqual((status["time_basis"], status["kind_info"]["verification"]["status"]), ("device_mapped", "unverified"))
        self.assertEqual(log.of("Device"), [((), {"address": "192.168.1.5", "port": 9100})])
        self.assertNotIn("192.168.1.5", json.dumps(status), "no address in a status answer")
        self.assertEqual(log.count("close"), 1)


class Serial(unittest.TestCase):
    def test_lines_of_numbers_are_read_and_nothing_is_written(self):
        chk_serial(A)

    def test_a_serial_source_is_stamped_on_arrival_and_the_rows_of_a_chunk_are_spread_back(self):
        # a chunk of three lines arrives at A; at 100 Hz the rows are 10 ms apart, the last one stamped A: A - 20 ms, A - 10 ms, A (the first two are 'repaired')
        clock = Manual(T0)
        log = Log()
        cfg = serial_cfg(2, rate_hz=100)
        hub = H.Hub([cfg], clock=clock, wait=lambda stop, seconds: stop.is_set(), atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        with installed(serial=make_serial(log, [b"1,10\n2,20\n3,30\n"])):
            runner = hub.start("cable", thread=False)
            runner.step()
            clock.t = T0 + 5 * NS
            runner.step()
            status = hub.status("cable")
            hub.stop("cable")
        samples = [s for e in events if e.kind == "batch" for s in e.samples]
        self.assertEqual([s.t_ns for s in samples], [T0 + 5 * NS - 20_000_000, T0 + 5 * NS - 10_000_000, T0 + 5 * NS])
        self.assertEqual([s.flags for s in samples], [L.FLAG_REPAIRED, L.FLAG_REPAIRED, 0])
        self.assertEqual([s.values for s in samples], [(1.0, 10.0), (2.0, 20.0), (3.0, 30.0)])
        self.assertEqual((status["time_basis"], status["source_counters"]["lines"]), ("arrival", 3))
        self.assertNotIn("COM7", json.dumps(status))


class Ble(unittest.TestCase):
    def test_the_standard_packet_is_mapped_and_the_link_is_handled(self):
        chk_ble(A)

    def test_a_real_hub_thread_runs_a_bluetooth_source_and_stop_joins_both_threads(self):
        before = set(ble_threads())
        log = Log()
        bleak = make_bleak(log)
        hub = H.Hub([ble_cfg(2)], atexit_hook=False)
        arrived, events = threading.Event(), []

        def listener(event):
            if event.kind == "batch" and event.samples:
                events.append(event)
                arrived.set()
        hub.add_listener(listener)
        with installed(bleak=bleak):
            hub.start("belt")
            self.assertTrue(bleak.started.wait(BOUND), "the link was made")
            bleak.clients[0].push(b"\x00\x48")
            self.assertTrue(arrived.wait(BOUND), "a notification became a row")
            self.assertTrue(hub.stop("belt"), "stop() returned because the run ended")
        self.assertEqual([s.values for e in events for s in e.samples], [(72.0, None)])
        self.assertEqual([t for t in ble_threads() if t not in before], [])
        self.assertEqual(hub.status("belt")["state"], "stopped")
        self.assertEqual(log.count("disconnect"), 1)
        hub.close()

    def test_a_run_through_the_hub_gives_rows_and_closes_the_thread(self):
        # one notification with two RR intervals at A, with rate_hz 1: the two rows are A - 1 s and A (the first 'repaired'); then the link drops: a disconnect gap
        clock = Manual(T0)
        log = Log()
        bleak = make_bleak(log)
        before = set(ble_threads())
        cfg = ble_cfg(2, rate_hz=1)
        hub = H.Hub([cfg], clock=clock, wait=lambda stop, seconds: stop.is_set(), atexit_hook=False)
        events = []
        hub.add_listener(events.append)
        with installed(bleak=bleak):
            runner = hub.start("belt", thread=False)
            runner.step()
            self.assertEqual(len([t for t in ble_threads() if t not in before]), 1)
            clock.t = T0 + 10 * NS
            bleak.clients[0].push(b"\x10\x3c\x20\x03\x00\x04")
            bleak.clients[0].flush()
            runner.step()
            status = hub.status("belt")
            bleak.clients[0].drop()
            bleak.clients[0].flush()
            clock.t = T0 + 12 * NS
            delay = runner.step()
            status_after = hub.status("belt")
            hub.stop("belt")
        samples = [s for e in events if e.kind == "batch" for s in e.samples]
        self.assertEqual([s.t_ns for s in samples], [T0 + 9 * NS, T0 + 10 * NS])
        self.assertEqual([s.values for s in samples], [(60.0, 781.25), (60.0, 1000.0)])
        self.assertEqual([s.flags for s in samples], [L.FLAG_REPAIRED, 0])
        self.assertEqual((status["time_basis"], status["kind_info"]["verification"]["status"], status["kind_info"]["verification"]["verified"]), ("arrival", "unverified", False))
        self.assertEqual((delay, status_after["state"], status_after["last_error"]), (1.0, "reconnecting", S.PROBLEM_TEXT["lost"]))
        self.assertNotIn(MAC, json.dumps(status) + json.dumps(status_after))
        self.assertEqual([t for t in ble_threads() if t not in before], [], "stopping the hub leaves no thread of the Bluetooth link")
        self.assertEqual(log.names() - BLE_ALLOWED, set())


# ---------------------------------------------------------------------------------------------------------------------------------
# not set up, and nothing is imported before it is needed
# ---------------------------------------------------------------------------------------------------------------------------------
class NotSetUp(unittest.TestCase):
    def test_a_missing_or_broken_package_is_the_fixed_sentence_for_every_kind(self):
        chk_not_set_up(A)

    def test_the_sentence_is_plain_and_has_no_path(self):
        text = S.PROBLEM_TEXT["not_set_up"]
        self.assertEqual(text, "This kind of source is not set up on this PC.")
        for kind in KINDS:
            with installed(all_stubs_none()):
                e = problem_of(new_source(A, kind).open)
            self.assertEqual((e.code, e.retry, str(e), e.text), ("not_set_up", False, text, text))
            self.assertIsNone(re.search(r"[A-Za-z]:[\\/]|/(?:usr|home|opt)/|\.dll|\.so\b|site-packages", str(e) + repr(e.args)))

    def test_the_parent_package_alone_is_not_enough_for_the_eye_tracker_client(self):
        with installed(pupil_labs=types.ModuleType("pupil_labs"), pupil_labs__realtime_api__simple=None):
            self.assertEqual(problem_of(new_source(A, "pupil_realtime").open).code, "not_set_up")


class Laziness(unittest.TestCase):
    def test_no_package_is_imported_before_open(self):
        chk_lazy(A)

    def test_a_source_is_made_without_importing_its_package(self):
        log = Log()
        modules = {"pylsl": make_lsl(log), "serial": make_serial(log), "bleak": make_bleak(log), **make_pupil(log)}
        with spying(modules) as spy:
            for kind in KINDS:
                S.create_source({"lsl": lsl_cfg, "pupil_realtime": pupil_cfg, "serial": serial_cfg, "ble": ble_cfg}[kind](), Manual().ctx())
            self.assertEqual(spy.asked, [])

    def test_the_text_of_the_file_has_no_import_of_the_packages_at_load_time(self):
        tree = ast.parse(SOURCE)
        packages = {"pylsl", "pupil_labs", "serial", "bleak", "asyncio"}
        at_load = []

        def visit(node, inside_function):
            for child in ast.iter_child_nodes(node):
                function = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                if not (inside_function or function):
                    if isinstance(child, ast.Import):
                        at_load.extend(a.name for a in child.names)
                    elif isinstance(child, ast.ImportFrom):
                        at_load.append(child.module or "")
                    elif isinstance(child, ast.Call) and getattr(child.func, "attr", getattr(child.func, "id", "")) in ("import_module", "__import__", "find_spec"):
                        at_load.append("a call that imports")
                visit(child, inside_function or function)

        visit(tree, False)
        self.assertEqual([m for m in at_load if m.split(".")[0] in packages or m == "a call that imports"], [], at_load)
        self.assertIn("importlib", at_load)                                     # the walk does see imports at load time
        # the imports inside functions: the four packages, written out (so that tests/test_stdlib_guard.py can read them), and asyncio in the loop thread's constructor only
        inner = sorted(n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "import_module")
        self.assertEqual(inner, ["bleak", "pupil_labs.realtime_api.simple", "pylsl", "serial"])
        asyncio_imports = [n for n in ast.walk(tree) if isinstance(n, ast.Import) and any(a.name == "asyncio" for a in n.names)]
        self.assertEqual(len(asyncio_imports), 1)
        owners = [f.name for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and asyncio_imports[0] in ast.walk(f)]
        self.assertEqual(owners, ["__init__"], "asyncio is imported by the constructor of the loop thread, which open() makes")

    def test_a_fresh_interpreter_imports_the_file_without_a_thread_a_socket_a_package_or_output(self):
        code = ("import sys, threading, json\nsys.path.insert(0, %r)\nbefore = sorted(sys.modules)\nimport gazewake.live_adapters as A\nfrom gazewake import live_sources as S\n"
                "print(json.dumps({'threads': threading.active_count(), 'kinds': list(S.registered_kinds()), 'asyncio': 'asyncio' in sys.modules, 'socket': 'socket' in sys.modules,"
                " 'packages': [m for m in ('pylsl', 'serial', 'bleak', 'pupil_labs') if m in sys.modules], 'pre': 'gazewake.live_adapters' in before}))\n") % str(ROOT)
        out = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, timeout=BOUND)
        self.assertEqual((out.returncode, out.stderr), (0, ""), out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result, {"threads": 1, "kinds": ["simulated", "tcp_lines", "lsl", "pupil_realtime", "serial", "ble"], "asyncio": False, "socket": False, "packages": [], "pre": False})

    def test_create_source_finds_the_adapters_by_itself_in_a_fresh_interpreter(self):
        code = ("import sys, json\nsys.path.insert(0, %r)\nsys.modules['pylsl'] = None\nfrom gazewake import live, live_sources as S\n"
                "cfg = live.parse_config(json.dumps({'version': 1, 'sources': [{'id': 'belt', 'kind': 'lsl', 'stream_name': 'x', 'channels': ['a']}]})).sources[0]\n"
                "before = list(S.registered_kinds())\nsrc = S.create_source(cfg, S.Context(lambda: 0, lambda s: False))\n"
                "try:\n    src.open()\n    problem = None\nexcept S.SourceProblem as e:\n    problem = [e.code, e.retry, str(e)]\n"
                "print(json.dumps({'before': before, 'after': list(S.registered_kinds()), 'class': type(src).__name__, 'problem': problem, 'asyncio': 'asyncio' in sys.modules,"
                " 'socket': 'socket' in sys.modules}))\n") % str(ROOT)
        out = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, timeout=BOUND)
        self.assertEqual((out.returncode, out.stderr), (0, ""), out.stderr)
        r = json.loads(out.stdout)
        self.assertEqual(r["before"], ["simulated", "tcp_lines"])
        self.assertEqual(r["after"], ["simulated", "tcp_lines", "lsl", "pupil_realtime", "serial", "ble"])
        self.assertEqual(r["class"], "LslSource")
        self.assertEqual(r["problem"], ["not_set_up", False, S.PROBLEM_TEXT["not_set_up"]])
        self.assertFalse(r["asyncio"] or r["socket"])

    def test_the_stdlib_guard_accepts_the_file_once_it_is_listed_and_names_exactly_the_four_packages_before(self):
        # tests/test_stdlib_guard.py lists the files that may import outside packages (LAZY_ADAPTERS; this file is listed there). Judged here on a copy of the file in a
        # tree of its own, with the entry this file needs and without it.
        with tempfile.TemporaryDirectory(prefix="gw_adapters_") as tmp:
            tree = Path(tmp)
            G.write(tree, "gazewake/live_adapters.py", SOURCE)
            without = G.scan(tree, {}, G.DYNAMIC_CODE_FILES)
            self.assertEqual(sorted(h.module for h in without), ["bleak", "pupil_labs.realtime_api.simple", "pylsl", "serial"], without)
            self.assertTrue(all(h.why == "not the standard library" for h in without), without)
            allowed = {"gazewake/live_adapters.py": frozenset({"pylsl", "pupil_labs", "serial", "bleak"})}
            self.assertEqual(G.scan(tree, allowed, G.DYNAMIC_CODE_FILES), [])
            self.assertEqual(len(G.scan(tree, {"gazewake/live_adapters.py": frozenset({"pylsl", "serial", "bleak"})}, G.DYNAMIC_CODE_FILES)), 1, "the list must name pupil_labs too")
            # and the same file with one of the imports moved to the top is refused even when it is listed
            moved = SOURCE.replace("import importlib\n", "import importlib\nimport serial\n", 1)
            G.write(tree, "gazewake/live_adapters.py", moved)
            self.assertEqual([h.module for h in G.scan(tree, allowed, G.DYNAMIC_CODE_FILES)], ["serial"])


# ---------------------------------------------------------------------------------------------------------------------------------
# receive-only, honesty and wording
# ---------------------------------------------------------------------------------------------------------------------------------
DENY = frozenset({"write", "writelines", "send", "sendall", "sendto", "send_event", "write_gatt_char", "write_gatt_descriptor", "send_break", "flush", "reset_output_buffer",
                  "reset_input_buffer", "pair", "unpair", "streaming_start", "streaming_stop", "recording_start", "recording_stop_and_save", "recording_cancel", "post_template_data",
                  "set_camera_state", "estimate_time_offset", "stop_notify", "dtr", "rts", "setDTR", "setRTS", "StreamOutlet", "push_sample", "push_chunk", "outlet", "post",
                  "request", "urlopen", "connect_ex", "bind", "listen", "accept", "sendmsg", "sendfile"})


class ReceiveOnly(unittest.TestCase):
    def test_no_name_of_a_call_that_sends_appears_in_the_file(self):
        tree = ast.parse(SOURCE)
        names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertEqual(sorted(names & DENY), [])
        probe = ast.parse("x.write(b'1')\nlib.send_event('a')")
        probe_names = {n.attr for n in ast.walk(probe) if isinstance(n, ast.Attribute)}
        self.assertEqual(sorted(probe_names & DENY), ["send_event", "write"], "the list finds what it is for")

    def test_the_calls_that_the_module_text_lists_are_the_ones_the_stand_ins_allow(self):
        for name in ("resolve_byprop", "StreamInlet", "pull_sample", "pull_chunk", "close_stream", "discover_one_device", "Device", "receive_gaze_datum", "Serial", "BleakClient", "connect",
                     "start_notify", "disconnect"):
            self.assertIn(name, A.__doc__)
        allowed = " ".join(sorted(LSL_ALLOWED | PUPIL_ALLOWED | SERIAL_ALLOWED | BLE_ALLOWED))
        for name in ("send_event", "write_gatt_char", "push_sample", "StreamOutlet", "stop_notify", "write"):
            self.assertNotIn(name, allowed)

    def test_a_library_object_that_offers_a_send_is_never_asked_for_it(self):
        # the stand-ins answer an unknown attribute with Forbidden and a note in the log; a whole run of every kind leaves no such note
        log = Log()
        modules = {"pylsl": make_lsl(log, [FakeInfo(log, channels=2)], [("data", [1.0, 2.0], 1.0, [], [])]), "serial": make_serial(log, [b"1,2\n"]), "bleak": make_bleak(log), **make_pupil(log, [datum(x=1.0, y=2.0, worn=True, timestamp_unix_seconds=1.0)])}
        with installed(modules):
            lsl, ser, ble, pupil = (new_source(A, "lsl"), new_source(A, "serial"), new_source(A, "ble"), A.PupilSource(pupil_cfg(2), Manual().ctx()))
            for src in (lsl, ser, ble, pupil):
                src.open()
            lsl.read(0.1)
            ser.read(0.1)
            pupil.read(0.1)
            modules["bleak"].clients[0].push(b"\x00\x48")
            modules["bleak"].clients[0].flush()
            ble.read(0.1)
            for src in (lsl, ser, ble, pupil):
                src.close()
        self.assertEqual([n for n in log.names() if n.startswith("forbidden")], [])
        self.assertEqual(log.names() - (LSL_ALLOWED | PUPIL_ALLOWED | SERIAL_ALLOWED | BLE_ALLOWED | {"close"}), set())


class Honesty(unittest.TestCase):
    def test_no_adapter_kind_is_marked_as_checked_and_every_status_says_unverified(self):
        for kind in KINDS:
            self.assertIs(L.VERIFIED[kind], False, kind)
            v = L.verification(kind)
            self.assertEqual((v["status"], v["verified"], v["text"]), ("unverified", False, L.VERIFICATION_TEXT["unverified"]), kind)
            self.assertEqual(L.describe_kind(kind)["simulated"], False)
            self.assertTrue(L.stem_for(kind, "x").startswith(f"untested_{kind}_"))
        self.assertEqual([k for k, v in L.VERIFIED.items() if v], ["simulated"])
        self.assertTrue(L.banner_text(KINDS))

    def test_the_module_text_says_that_nothing_is_checked(self):
        doc = A.__doc__
        self.assertIn("NOTHING HERE IS CHECKED AGAINST A DEVICE", doc)
        self.assertIn("unverified", doc)
        for name in ("pylsl", "pupil_labs.realtime_api", "pyserial", "bleak"):
            self.assertIn(name, doc)
        for fact in ("multicast", "mDNS", "inbound", "LAN-wide"):
            self.assertIn(fact, doc, "the network facts of lsl and the eye-tracker client belong in the text")

    def test_the_labels_come_from_live_json_only(self):
        # a channel is Channel(id, label, unit) from the config; the shims never see or make a label: no device name enters a Reading
        log = Log()
        info = FakeInfo(log, "DEVICE-NAME-IN-THE-STREAM", "EEG", 2, 1)
        cfg = lsl_cfg(2, stream_name="DEVICE-NAME-IN-THE-STREAM")
        with installed(pylsl=make_lsl(log, [info], [("data", [1.0, 2.0], 1.0, [], [])])):
            src = A.LslSource(cfg, Manual().ctx())
            src.open()
            got = src.read(0.1)
        self.assertEqual([c.label for c in cfg.channels], ["Ch1", "Ch2"])
        self.assertNotIn("DEVICE", repr(got) + repr(src.counters()))

    def test_every_problem_a_shim_raises_is_one_of_the_fixed_sentences(self):
        tree = ast.parse(SOURCE)
        raised = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Raise) and node.exc is not None:
                self.assertIsInstance(node.exc, ast.Call, ast.dump(node))
                call = node.exc
                self.assertEqual(getattr(call.func, "id", None), "SourceProblem", ast.dump(call))
                arg = call.args[0]
                if isinstance(arg, ast.Constant):
                    raised.append(arg.value)
                elif isinstance(arg, ast.IfExp):                                # the one conditional: "not_set_up" if ... else "refused"
                    raised.extend([arg.body.value, arg.orelse.value])
                else:                                                           # the table that maps the guard's refusals
                    self.assertEqual(ast.unparse(arg), "_LIVE_TO_PROBLEM.get(e.code, 'bad_settings')")
                    raised.extend(A._LIVE_TO_PROBLEM.values())
        self.assertTrue(set(raised) <= set(S.PROBLEM_TEXT), sorted(set(raised) - set(S.PROBLEM_TEXT)))
        self.assertTrue({"not_set_up", "refused", "lost", "timed_out", "unreachable", "name_not_found", "bad_settings", "not_local", "unexpected"} <= set(raised))
        # no message is built from data anywhere: no f-string reaches a raise, and nothing prints or logs
        self.assertNotIn("print(", SOURCE)
        self.assertNotIn("logging", SOURCE)
        self.assertNotIn("str(e)", SOURCE)

    def test_the_exception_text_of_a_library_never_comes_out_of_any_shim(self):
        # a failure with a path, an address and a device name in its text, at every step of every kind
        leak = SENTINEL + r" C:\x\y.dll 10.9.8.7:1234 " + MAC
        runs = []
        log = Log()
        with installed(pylsl=make_lsl(log, resolve_error=RuntimeError(leak))):
            runs.append(problem_of(new_source(A, "lsl").open))
        with installed(pylsl=make_lsl(log, [FakeInfo(log, channels=2)], [("raise", RuntimeError(leak))])):
            src = new_source(A, "lsl")
            src.open()
            runs.append(problem_of(src.read, 0.1))
        with installed(make_pupil(log, device_error=RuntimeError(leak))):
            runs.append(problem_of(A.PupilSource(pupil_cfg(2, host="192.168.1.5", port=9100), Manual().ctx()).open))
        with installed(make_pupil(log, [RuntimeError(leak)])):
            src = A.PupilSource(pupil_cfg(2), Manual().ctx())
            src.open()
            runs.append(problem_of(src.read, 0.1))
        with installed(serial=make_serial(log, open_error=leak)):
            runs.append(problem_of(new_source(A, "serial").open))
        with installed(bleak=make_bleak(log, connect_error=RuntimeError(leak))):
            runs.append(problem_of(new_source(A, "ble").open))
        self.assertEqual([e.code for e in runs], ["unexpected", "lost", "unreachable", "lost", "refused", "refused"])
        for e in runs:
            self.assertEqual(str(e), S.PROBLEM_TEXT[e.code])
            self.assertNotIn(SENTINEL, str(e) + repr(e.args))
            self.assertIsNone(e.__cause__)
            self.assertTrue(e.__suppress_context__, "the library's exception is not chained either")


def comments_of(source):
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            out.append(tok.string.lstrip("# "))
    return out


def docstrings_of(source):
    tree = ast.parse(source)
    return [d for node in ast.walk(tree) if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) for d in [ast.get_docstring(node)] if d]


DEVICE_CLAIM = re.compile(r"(?<!not yet )(?<!not )\b(?:works?\s+with|supports?|supported|compatible|tested\s+with|certified|verified|validated|guaranteed|approved)\b", re.IGNORECASE)
PRODUCTS = re.compile(r"\b(?:neon|pupil|empatica|polar|garmin|fitbit|apple|samsung|shimmer|muse|emotiv|openbci|arduino|esp32|raspberry|tobii|biopac|e4|h10|companion|labrecorder)\b", re.IGNORECASE)
PATH_LIKE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private|dev)/)")
IP_LIKE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")


class Wording(unittest.TestCase):
    def test_the_prose_of_the_file_has_no_banned_word_no_claim_about_a_device_and_no_product_name(self):
        prose = docstrings_of(SOURCE) + comments_of(SOURCE)
        self.assertGreater(len(prose), 40)
        contract.assert_ok(contract.check_banned_words(prose, where="live_adapters.py"))
        for text in prose:
            self.assertIsNone(DEVICE_CLAIM.search(text), text[:120])
            self.assertIsNone(PRODUCTS.search(text), text[:120])
            self.assertIsNone(IP_LIKE.search(text), text[:120])
        self.assertTrue(DEVICE_CLAIM.search("It works with the Foo."), "the lint finds what it is for")
        self.assertTrue(PRODUCTS.search("the Empatica belt"))
        self.assertTrue(contract.check_banned_words(["The belt shows how stressed the person felt."]))

    def test_every_string_constant_that_is_a_sentence_is_plain(self):
        tree = ast.parse(SOURCE)
        docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body
                and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}
        texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]
        sentences = [t for t in texts if len(t.split()) >= 3]
        self.assertEqual(sentences, [], "the file builds no sentence of its own: every problem is one of live_sources.PROBLEM_TEXT")


class CreateSource(unittest.TestCase):
    def test_the_factories_are_registered_once_and_make_the_right_class(self):
        self.assertEqual(S.registered_kinds(), tuple(L.KINDS))
        for kind in KINDS:
            cfg = {"lsl": lsl_cfg, "pupil_realtime": pupil_cfg, "serial": serial_cfg, "ble": ble_cfg}[kind]()
            src = S.create_source(cfg, Manual().ctx())
            self.assertIs(type(src), A.KIND_CLASSES[kind])
            self.assertEqual(S._FACTORIES[kind].__name__, f"make_{kind}")
            S.register_factory(kind, S._FACTORIES[kind])                       # the same factory again is allowed
            with self.assertRaises(L.LiveError) as caught:
                S.register_factory(kind, lambda cfg, ctx: None)
            self.assertEqual(caught.exception.code, "kind_invalid")

    def test_the_tables_of_live_agree_with_the_classes(self):
        """live.json is checked against live.KIND_TIME_BASIS and live.KIND_MAX_CHANNELS before any class exists: the classes must say the same, or the card and the file would disagree."""
        for kind, cls in A.KIND_CLASSES.items():
            self.assertEqual(cls.time_basis, L.KIND_TIME_BASIS[kind], kind)
            self.assertEqual(cls.max_channels(), L.KIND_MAX_CHANNELS.get(kind, L.MAX_CHANNELS), kind)
        self.assertEqual((S.SimulatedSource.time_basis, S.TcpLinesSource.time_basis), (L.KIND_TIME_BASIS["simulated"], L.KIND_TIME_BASIS["tcp_lines"]))
        self.assertEqual((len(A.PUPIL_FIELDS), len(A.HEART_RATE_FIELDS)), (L.KIND_MAX_CHANNELS["pupil_realtime"], L.KIND_MAX_CHANNELS["ble"]))
        self.assertEqual(set(L.KIND_MAX_CHANNELS), {"pupil_realtime", "ble"}, "a new kind with a fixed list of fields needs its limit in live.json too")

    def test_what_a_shim_cannot_use_is_bad_settings_when_the_source_is_made(self):
        for kind, cfg in (("ble", over(ble_cfg(4), 5)), ("pupil_realtime", over(pupil_cfg(5), 6)), ("lsl", tcp_cfg()), ("serial", lsl_cfg(2)), ("ble", serial_cfg(2)), ("pupil_realtime", ble_cfg(2))):
            with self.assertRaises(S.SourceProblem, msg=kind) as caught:
                A.KIND_CLASSES[kind](cfg, Manual().ctx())
            self.assertEqual((caught.exception.code, caught.exception.retry), ("bad_settings", False))
        for kind, cfg in (("ble", ble_cfg(4)), ("ble", ble_cfg(1)), ("pupil_realtime", pupil_cfg(5)), ("pupil_realtime", pupil_cfg(1))):
            A.KIND_CLASSES[kind](cfg, Manual().ctx())                           # exactly at the limit is fine
        with self.assertRaises(S.SourceProblem):
            A.BleSource(ble_cfg(2, profile="heart_rate"), Manual().ctx(), connect_s=0)
        with self.assertRaises(S.SourceProblem):
            A.LslSource(lsl_cfg(2), Manual().ctx(), resolve_s=0)
        with self.assertRaises(S.SourceProblem):
            A.PupilSource(pupil_cfg(2), Manual().ctx(), max_batch=0)
        with self.assertRaises(S.SourceProblem):
            A.SerialSource(serial_cfg(2), Manual().ctx(), max_read_bytes=1)

    def test_the_hub_makes_a_failed_run_of_a_source_that_is_not_set_up(self):
        for kind in KINDS:
            cfg = {"lsl": lsl_cfg, "pupil_realtime": pupil_cfg, "serial": serial_cfg, "ble": ble_cfg}[kind]()
            hub = H.Hub([cfg], clock=Manual(), wait=lambda stop, seconds: stop.is_set(), atexit_hook=False)
            with installed(all_stubs_none()):
                runner = hub.start(cfg.id, thread=False)
                for _ in range(3):
                    if runner.step() is None:
                        break
            status = hub.status(cfg.id)
            self.assertEqual((status["state"], status["problem"], status["last_error"]), ("failed", "not_set_up", S.PROBLEM_TEXT["not_set_up"]), kind)
            self.assertEqual(status["kind_info"]["verification"]["status"], "unverified")
            hub.close()


def tcp_cfg():
    return build({"id": "lines", "kind": "tcp_lines", "host": "127.0.0.1", "port": 9000, "channels": channels(2)})


if __name__ == "__main__":
    unittest.main()
