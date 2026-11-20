"""Live input: the adapters. Four kinds of source that need a package which the owner installs by hand: lsl (lab streaming layer), pupil_realtime (an eye-tracker client
library), serial (a cable) and ble (a Bluetooth heart-rate belt). Each is a thin shim: it asks the package for numbers and hands them to the hub, which makes the rows and
the gaps (live.Stream). This file itself uses only the standard library. Importing it starts nothing: no thread, no socket, no file, no console line, and none of the four
packages (nor asyncio, which BLE needs) is imported; every package is imported by the open() of its own source, when a source of that kind is started, and only if the source
is listed in live.json. The file is imported by live_sources.create_source() the first time a source of one of these kinds is started, and registers its factories with
live_sources.register_factory(). A package that is not installed (or whose native part cannot be loaded) gives the fixed sentence "not set up on this PC" and nothing else.

NOTHING HERE IS CHECKED AGAINST A DEVICE. The table of live.py that records which kinds a person has tried with a real device says False for all four kinds, and every status
answer says "unverified". The calls below were taken from the published source code of the packages (their development branches), read in November 2026; no package was
installed or run to write this file, and the tests use stand-in modules written by us (tests/test_live_adapters.py puts them into sys.modules). Whether a package of another
version, or a real device, behaves as the stand-ins do is not known. Each library call sits in a short method (_find, _make_inlet, _pull, ...) so that it can be corrected on
its own once a person with a device has looked. No sentence here says or implies that a named device or product is handled: a device is named only in the label the owner typed
into live.json. A channel's label and unit come from live.json only, never from the device.

PACKAGES (the one place that says which package a kind needs)
  lsl             package pylsl                                  open(): resolve_byprop, StreamInfo.type / channel_count / channel_format, StreamInlet(...)
                                                                 read(): pull_sample, pull_chunk;  close(): close_stream
  pupil_realtime  package pupil_labs.realtime_api (module .simple) open(): discover_one_device or Device(...);  read(): receive_gaze_datum;  close(): close
  serial          package pyserial (module serial)               open(): Serial(...);  read(): Serial.read, Serial.in_waiting, the timeout attribute;  close(): close
  ble             package bleak                                  open(): BleakClient(...), connect, start_notify;  close(): disconnect
These are ALL the calls. Nothing is sent to a device by GazeWake: no write to a serial port, no command or event to an eye tracker, no write to a Bluetooth characteristic by
us, no outlet in the lab streaming layer (tests/test_live_adapters.py lists the calls a stand-in sees and fails on any other). What the libraries do on their own is outside this
file: opening a serial port is done by the operating system and can restart some boards (it raises a control line); the eye-tracker library connects to the device's own web
interface and subscribes to the stream by itself; Bluetooth notifications are switched on by writing the standard subscription switch of the characteristic (that is how
bleak's start_notify works), and nothing else is written.

NETWORK (live.NETWORK_TEXT says the same in plain words)
  lsl and pupil_realtime: the PACKAGE opens its own sockets, and listens on the local network (multicast / mDNS: inbound, LAN-wide) to find streams or devices. GazeWake's own
  guard (live.check_private_host) does not see those sockets. When live.json gives pupil_realtime a host, that host is checked by the guard BEFORE the package is imported, the
  library is handed the checked address (never the name), and a public host never reaches the package. A host written as a NAME is looked up once by the name service of the PC
  (which may ask the network's DNS server): the guard checks the answers, not the question. Without a host the library looks for a device by itself.
  serial and ble: no host, no network: the cable port and the Bluetooth radio of this PC (which listens for the device's advertisements while it connects).
  Nothing is uploaded by any of this. No answer, error or log line of these sources holds a path, an address, a port, a device name or an identifier: every problem is a
  live_sources.SourceProblem with one of its fixed sentences, and the text of an exception that a package raised is never passed on.

TIME. lsl and pupil_realtime give each reading the device's own time (Reading.device_t_ns), and the hub maps it onto the PC's anchored clock with a live.DeviceClock (the
smallest delay in the last 256 readings sets the offset; live.DeviceClock says how large the error can be). The offset is therefore never needed in advance, which the hub requires
(it builds the stream before open()). serial and ble give no time: rows are stamped on arrival, and rows that arrive together are spread back by the stream.

CHANNELS ARE BY POSITION. live.json lists the channels of a source with a label and a unit; the adapters fill them in this fixed order and refuse more channels than they have
fields (SourceProblem "bad_settings" when the source is made). A field that a reading does not have is an empty value.
  lsl             channel i is value i of the stream (the number of channels must equal the stream's; a stream of text is refused)
  pupil_realtime  PUPIL_FIELDS: x, y, worn (1 or 0), pupil_diameter_left, pupil_diameter_right
  serial          a line of numbers (the separator of live.json); channel i is field i
  ble             HEART_RATE_FIELDS: heart rate, RR interval (milliseconds), energy expended, sensor contact (1, 0 or empty).
                  One reading per notification; when the RR channel is listed, one reading per RR interval of the notification, in the order the device sent them, with the
                  heart rate (and the other fields) repeated. The time of an interval inside a notification is not known: the stream spreads such rows back from the arrival
                  time and flags them "repaired". Set rate_hz and stall_s in live.json to what the device sends, or a quiet belt is called stalled after the default 2 s.
"""
from __future__ import annotations

import importlib
import math
import queue
import threading
from typing import NamedTuple

from . import live
from .live_sources import CONNECT_TIMEOUT_S, MAX_LINE_BYTES, MAX_READ_BYTES, MIN_WAIT_S, Context, LineParser, Source, SourceProblem, register_factory

__all__ = [
    "LslSource", "PupilSource", "SerialSource", "BleSource", "HeartRate", "parse_heart_rate", "heart_rate_rows", "seconds_to_ns", "KIND_CLASSES", "PUPIL_FIELDS",
    "HEART_RATE_FIELDS", "HEART_RATE_MEASUREMENT", "LSL_RESOLVE_S", "PUPIL_DISCOVER_S", "BLE_CONNECT_S", "MAX_ABS_DEVICE_S",
]

NS = live.NS
MAX_ABS_DEVICE_S = 4.0e9                 # a device time further from 1970 than this many seconds (about 126 years) is not a time: the reading is stamped on arrival
LSL_RESOLVE_S = CONNECT_TIMEOUT_S        # how long the search for a stream may take (seconds)
LSL_BUFFER_S = 30                        # seconds of data that the library keeps for us
LSL_CHUNK = 1024                         # samples taken by one pull_chunk
PUPIL_DISCOVER_S = CONNECT_TIMEOUT_S     # how long the search for a device may take (seconds)
PUPIL_MAX_BATCH = 64                     # readings taken by one read(): the first waits, the others are taken if they are already there
BLE_CONNECT_S = 8.0                      # the longest open() of a Bluetooth source waits (the hub's stop() joins within 10 s)
BLE_CLOSE_S = 3.0                        # the longest close() waits for the disconnect
BLE_QUEUE = 1000                         # notifications held between the library's thread and the hub's
BLE_MAX_PACKETS = 256                    # notifications taken by one read()
SERIAL_FIRST_TIMEOUT_S = 0.25
PUPIL_FIELDS = ("x", "y", "worn", "pupil_diameter_left", "pupil_diameter_right")
HEART_RATE_FIELDS = ("heart_rate", "rr_interval_ms", "energy_expended", "sensor_contact")
# the standard 16-bit number of the Heart Rate Measurement characteristic inside the 128-bit base that Bluetooth uses for its standard numbers (built here, not written out)
HEART_RATE_MEASUREMENT = f"{0x2A37:08x}" + "-0000-1000-8000-00805f9b34fb"

_LIVE_TO_PROBLEM = {"host_public": "not_local", "host_unresolved": "name_not_found", "host_invalid": "bad_settings", "port_invalid": "bad_settings"}


def _timeout(x) -> float:
    """The seconds a blocking call may take: the hub's max_wait_s, at least MIN_WAIT_S (0 would mean 'do not wait' or 'wait for ever' in some libraries) and at most 60."""
    ok = isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0
    return max(MIN_WAIT_S, min(float(x), 60.0)) if ok else MIN_WAIT_S


def seconds_to_ns(seconds) -> int | None:
    """A device time given in seconds (a float, for example 1700000000.5 or an LSL clock) as whole nanoseconds. Worked out with whole numbers for the seconds, so that a time
    of 1.7e9 s keeps every digit the float has (a plain int(x * 1e9) is off by up to 256 ns at that size). None when it is not a finite number, or further than MAX_ABS_DEVICE_S
    from 1970 (the reading is then stamped with its arrival time and flagged)."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return None
    try:
        value = float(seconds)
    except OverflowError:
        return None
    if not math.isfinite(value) or abs(value) > MAX_ABS_DEVICE_S:
        return None
    fraction, whole = math.modf(value)                                         # (fractional part, whole part): both carry the sign of the value
    return int(whole) * NS + round(fraction * NS)


def _number(x) -> float | None:
    """A finite float, or None. A truth value is 1.0 or 0.0 (live.Stream treats a bool as no number)."""
    if isinstance(x, bool):
        return 1.0 if x else 0.0
    if isinstance(x, (int, float)):
        try:
            f = float(x)
        except OverflowError:
            return None
        return f if math.isfinite(f) else None
    return None


class _Adapter(Source):
    """What the four adapters share: the kind check and a connection counter."""
    kind = ""

    def __init__(self, cfg, ctx: Context):
        if getattr(cfg, "kind", None) != self.kind or not isinstance(getattr(cfg, "settings", None), dict) or not 1 <= len(cfg.channels) <= self.max_channels():
            raise SourceProblem("bad_settings")
        self._cfg = cfg
        self._ctx = ctx
        self._connects = 0

    @classmethod
    def max_channels(cls) -> int:
        return live.MAX_CHANNELS


# ---------------------------------------------------------------------------------------------------------------------------------
# lsl
# ---------------------------------------------------------------------------------------------------------------------------------
def _load_pylsl():
    try:
        return importlib.import_module("pylsl")
    except Exception:                                                          # noqa: BLE001 - not installed, or its native library cannot be loaded: both are 'not set up'
        raise SourceProblem("not_set_up") from None


class LslSource(_Adapter):
    """A numeric stream of the lab streaming layer, found by the name and/or type written in live.json (the stream's own name is never used as a label). Receive-only: the
    stream is opened as an inlet. Times: the stream's own clock, mapped by live.DeviceClock ("device_mapped"). A stream that is not found is "name_not_found" (tried again
    after the back-off), two that match are "bad_settings" (narrow the name or give the type too), as is a stream whose number of channels differs from live.json's or whose
    values are text."""
    kind = "lsl"
    time_basis = "device_mapped"

    def __init__(self, cfg, ctx: Context, *, resolve_s: float = LSL_RESOLVE_S):
        super().__init__(cfg, ctx)
        s = cfg.settings
        self._name, self._type = s.get("stream_name"), s.get("stream_type")
        if (self._name is None and self._type is None) or not 0 < resolve_s <= 60:
            raise SourceProblem("bad_settings")
        self._resolve_s = resolve_s
        self.device_clock = live.DeviceClock()
        self._inlet = None
        self._samples = 0
        self._bad = 0

    def counters(self) -> dict:
        return {"samples": self._samples, "bad_samples": self._bad, "connects": self._connects}

    # ---- the calls of the package, one short method each
    def _find(self, lsl) -> list:
        if self._name is not None:
            found = lsl.resolve_byprop("name", self._name, 1, self._resolve_s)
        else:
            found = lsl.resolve_byprop("type", self._type, 1, self._resolve_s)
        found = list(found or [])
        if self._name is not None and self._type is not None:
            found = [info for info in found if info.type() == self._type]
        return found

    def _make_inlet(self, lsl, info):
        return lsl.StreamInlet(info, max_buflen=LSL_BUFFER_S, max_chunklen=0, recover=False)

    def _pull(self, inlet, timeout_s: float) -> list:
        sample, stamp = inlet.pull_sample(timeout=timeout_s)               # (None, None) when nothing came in time
        if sample is None:
            return []
        pairs = [(sample, stamp)]
        chunk, stamps = inlet.pull_chunk(timeout=0.0, max_samples=LSL_CHUNK)    # whatever is already there (not waiting)
        pairs.extend(zip(chunk or [], stamps or []))
        return pairs

    # ---- the protocol
    def open(self) -> None:
        self._drop()
        lsl = _load_pylsl()
        try:
            found = self._find(lsl)
            if not found:
                raise SourceProblem("name_not_found")
            if len(found) > 1:
                raise SourceProblem("bad_settings")
            info = found[0]
            text_formats = (getattr(lsl, "cf_string", 3), getattr(lsl, "cf_undefined", 0))     # numbers 3 and 0 of the C interface
            if info.channel_count() != len(self._cfg.channels) or info.channel_format() in text_formats:
                raise SourceProblem("bad_settings")
            self._inlet = self._make_inlet(lsl, info)
        except SourceProblem:
            raise
        except AttributeError:                                                 # the installed package lacks a call that this file uses
            raise SourceProblem("not_set_up") from None
        except Exception:                                                      # noqa: BLE001 - never the text of the library's exception
            raise SourceProblem("unexpected") from None
        self._connects += 1

    def read(self, max_wait_s: float) -> list:
        inlet = self._inlet
        if inlet is None:
            raise SourceProblem("lost")
        try:
            pairs = self._pull(inlet, _timeout(max_wait_s))
        except Exception:                                                      # noqa: BLE001
            self._drop()
            raise SourceProblem("lost") from None
        out = []
        for sample, stamp in pairs:
            values = None
            if not isinstance(sample, (str, bytes, bytearray)):
                try:
                    values = tuple(sample)
                except TypeError:
                    values = None
            if values is None:
                self._bad += 1
                continue
            self._samples += 1
            out.append(live.Reading(values, None, seconds_to_ns(stamp)))
        return out

    def close(self) -> None:
        self._drop()

    def _drop(self) -> None:
        inlet, self._inlet = self._inlet, None
        if inlet is not None:
            try:
                inlet.close_stream()
            except Exception:                                                  # noqa: BLE001 - closing never raises
                pass


# ---------------------------------------------------------------------------------------------------------------------------------
# pupil_realtime
# ---------------------------------------------------------------------------------------------------------------------------------
def _load_eye_tracker_client():
    try:
        return importlib.import_module("pupil_labs.realtime_api.simple")
    except Exception:                                                          # noqa: BLE001
        raise SourceProblem("not_set_up") from None


class PupilSource(_Adapter):
    """Gaze readings from an eye-tracker client library. Receive-only: only receive_gaze_datum is called (never send_event or any other command). The channels are, in order,
    PUPIL_FIELDS (a field that a datum lacks is an empty value; `worn` is 1 or 0). Times: the datum's timestamp_unix_seconds, mapped by live.DeviceClock ("device_mapped").
    With a host in live.json (the port must be written too: the library asks for one and GazeWake guesses none, "bad_settings" otherwise) the host is checked by
    live.check_private_host BEFORE the package is imported, the library gets the checked address, and a public host ends in "not_local" with the package never loaded. Without a host the library searches for a device itself (its own multicast / mDNS listener: not guarded). The library's own
    connection attempt is not bounded by GazeWake: it may hold open() for as long as the library likes."""
    kind = "pupil_realtime"
    time_basis = "device_mapped"

    @classmethod
    def max_channels(cls) -> int:
        return len(PUPIL_FIELDS)

    def __init__(self, cfg, ctx: Context, *, discover_s: float = PUPIL_DISCOVER_S, max_batch: int = PUPIL_MAX_BATCH):
        super().__init__(cfg, ctx)
        s = cfg.settings
        self._host, self._port = s.get("host"), s.get("port")
        if not 0 < discover_s <= 60 or not 1 <= max_batch <= 10_000:
            raise SourceProblem("bad_settings")
        if self._host is not None and self._port is None:                      # the library asks for a port, and no document that was read names a default: GazeWake does not guess one
            raise SourceProblem("bad_settings")
        self._discover_s, self._max_batch = discover_s, max_batch
        self.device_clock = live.DeviceClock()
        self._device = None
        self._datums = 0

    def counters(self) -> dict:
        return {"datums": self._datums, "connects": self._connects}

    def _check_host(self) -> list[tuple[str, int]] | None:
        """[(checked address, port), ...] for a host in live.json (a name may have several addresses: each is tried in turn), or None when there is no host. Nothing is imported
        or opened here."""
        if self._host is None:
            return None
        try:
            targets = live.connect_targets(self._host, self._port, self._ctx.resolver)
        except live.LiveError as e:
            raise SourceProblem(_LIVE_TO_PROBLEM.get(e.code, "bad_settings")) from None
        for ip, _ in targets:
            if not live.is_allowed_ip(ip.partition("%")[0]):                   # the same check once more, on every address that is about to be used
                raise SourceProblem("not_local")
        return targets

    # ---- the calls of the package
    def _connect(self, client, target):
        if target is None:
            return client.discover_one_device(max_search_duration_seconds=self._discover_s)
        return client.Device(address=target[0], port=target[1])

    def _receive(self, device, timeout_s: float):
        return device.receive_gaze_datum(timeout_seconds=timeout_s)            # None when nothing came in time

    # ---- the protocol
    def open(self) -> None:
        self._drop()
        targets = self._check_host()
        client = _load_eye_tracker_client()
        device = None
        for target in (targets if targets is not None else [None]):           # [None]: no host in live.json, the library searches by itself
            try:
                device = self._connect(client, target)
            except AttributeError:
                raise SourceProblem("not_set_up") from None
            except Exception:                                                  # noqa: BLE001 - this address did not answer: the next one is tried
                device = None
            if device is not None:
                break
        if device is None:                                                     # nothing found by the search, or no address answered
            raise SourceProblem("unreachable") from None
        self._device = device
        self._connects += 1

    def _reading(self, datum) -> live.Reading:
        values = tuple(_number(getattr(datum, name, None)) for name in PUPIL_FIELDS[:len(self._cfg.channels)])
        return live.Reading(values, None, seconds_to_ns(getattr(datum, "timestamp_unix_seconds", None)))

    def read(self, max_wait_s: float) -> list:
        device = self._device
        if device is None:
            raise SourceProblem("lost")
        out: list = []
        try:
            datum = self._receive(device, _timeout(max_wait_s))
            while datum is not None:
                out.append(self._reading(datum))
                if len(out) >= self._max_batch:
                    break
                datum = self._receive(device, MIN_WAIT_S)                      # the next one only if it is already there
        except TimeoutError:                                                   # a library may raise instead of returning None
            pass
        except Exception:                                                      # noqa: BLE001
            self._drop()                                                       # what was received before the failure is handed over; the next read() says "lost"
            if not out:
                raise SourceProblem("lost") from None
        self._datums += len(out)
        return out

    def close(self) -> None:
        self._drop()

    def _drop(self) -> None:
        device, self._device = self._device, None
        if device is not None:
            try:
                device.close()
            except Exception:                                                  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------------------------------------------------------------
# serial
# ---------------------------------------------------------------------------------------------------------------------------------
def _load_pyserial():
    try:
        return importlib.import_module("serial")
    except Exception:                                                          # noqa: BLE001
        raise SourceProblem("not_set_up") from None


class SerialSource(_Adapter):
    """Lines of numbers from a serial port, in the format of tcp_lines (live_sources.LineParser: the same number rules, the separator and the limits). Receive-only: the port is
    only read; there is no write of any kind in this file. Opening a port is done by the operating system and can restart some boards. A port that cannot be opened is
    "refused", a read that fails is "lost" (tried again after the back-off)."""
    kind = "serial"

    def __init__(self, cfg, ctx: Context, *, max_line_bytes: int = MAX_LINE_BYTES, max_read_bytes: int = MAX_READ_BYTES):
        super().__init__(cfg, ctx)
        s = cfg.settings
        if "port_name" not in s or not 2 <= max_read_bytes <= 1 << 24:
            raise SourceProblem("bad_settings")
        self._port_name, self._baud = s["port_name"], s.get("baud", 115200)
        self._parser = LineParser(s.get("separator", ","), max_line_bytes)
        self._max_read = max_read_bytes
        self._port = None
        self._timeout_s = SERIAL_FIRST_TIMEOUT_S
        self._bytes = 0

    def counters(self) -> dict:
        return {"bytes": self._bytes, "connects": self._connects, **self._parser.counts}

    def _open_port(self, serial):
        return serial.Serial(port=self._port_name, baudrate=self._baud, timeout=SERIAL_FIRST_TIMEOUT_S)

    def open(self) -> None:
        self._drop()
        serial = _load_pyserial()
        try:
            self._port = self._open_port(serial)
        except Exception:                                                      # noqa: BLE001
            self._port = None
            raise SourceProblem("refused") from None
        self._timeout_s = SERIAL_FIRST_TIMEOUT_S
        self._connects += 1
        self._parser.reset()

    def _read_bytes(self, port, timeout_s: float) -> bytes:
        if timeout_s != self._timeout_s:
            port.timeout = timeout_s
            self._timeout_s = timeout_s
        data = port.read(1)                                                    # waits up to the timeout for the first byte
        if not isinstance(data, (bytes, bytearray)):
            raise SourceProblem("lost")                                        # a port that answers with something else than bytes is not one we can read
        if data:
            waiting = port.in_waiting
            if isinstance(waiting, int) and waiting > 0:                       # then whatever is already there
                more = port.read(min(waiting, self._max_read - 1))
                if not isinstance(more, (bytes, bytearray)):
                    raise SourceProblem("lost")
                data = bytes(data) + bytes(more)
        return bytes(data)

    def read(self, max_wait_s: float) -> list:
        port = self._port
        if port is None:
            raise SourceProblem("lost")
        try:
            data = self._read_bytes(port, _timeout(max_wait_s))
        except Exception:                                                      # noqa: BLE001
            self._drop()
            raise SourceProblem("lost") from None
        if not data:
            return []
        self._bytes += len(data)
        return self._parser.feed(data)

    def close(self) -> None:
        self._drop()

    def _drop(self) -> None:
        port, self._port = self._port, None
        if port is not None:
            try:
                port.close()
            except Exception:                                                  # noqa: BLE001
                pass
        self._parser.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# ble: the standard Heart Rate Measurement characteristic
# ---------------------------------------------------------------------------------------------------------------------------------
class HeartRate(NamedTuple):
    """One decoded notification. heart_rate: whole beats per minute as sent. contact: True / False when the device says it detects contact, None when it does not (bit 2 of
    the flags says whether it does). energy: the value of the energy field as sent (the standard's own wording gives its unit; not checked here), None when absent. rr_ms: the
    RR intervals in milliseconds, in the order they were sent (raw / 1024 seconds)."""
    heart_rate: int
    contact: bool | None
    energy: int | None
    rr_ms: tuple


def parse_heart_rate(data) -> HeartRate | None:
    """Decodes the value of the Heart Rate Measurement characteristic, or None when the bytes are not exactly that layout (the notification is then counted as bad and no number
    is made from it). Layout, little-endian: a flags byte; the heart rate (one byte, or two when bit 0 of the flags is set); the energy field (two bytes) when bit 3 is set; the RR
    intervals (one or more two-byte values, units of 1/1024 s) when bit 4 is set. Bits 1 and 2 are the contact status: bit 2 says the device can detect contact, and only then
    does bit 1 mean anything (set: contact, clear: no contact). Bits 5 to 7 are reserved: a packet that sets one is not read. Nothing may be left over, and nothing may be cut."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    b = bytes(data)
    n = len(b)
    if n < 2 or b[0] & 0xE0:
        return None
    flags = b[0]
    pos = 3 if flags & 0x01 else 2
    if n < pos:
        return None
    rate = b[1] | (b[2] << 8) if flags & 0x01 else b[1]
    contact = bool(flags & 0x02) if flags & 0x04 else None
    energy = None
    if flags & 0x08:
        if n < pos + 2:
            return None
        energy = b[pos] | (b[pos + 1] << 8)
        pos += 2
    rr: tuple = ()
    if flags & 0x10:
        rest = n - pos
        if rest < 2 or rest % 2:
            return None
        rr = tuple((b[i] | (b[i + 1] << 8)) * 1000 / 1024 for i in range(pos, n, 2))
        pos = n
    return HeartRate(rate, contact, energy, rr) if pos == n else None


def heart_rate_rows(beat: HeartRate, n_channels: int) -> list[tuple]:
    """The values (one tuple per reading) that one decoded notification gives for the first n_channels of HEART_RATE_FIELDS: one tuple per RR interval when the RR channel is
    listed (n_channels >= 2) and the notification has intervals, else one tuple."""
    contact = None if beat.contact is None else (1.0 if beat.contact else 0.0)
    energy = None if beat.energy is None else float(beat.energy)
    intervals = beat.rr_ms if n_channels >= 2 and beat.rr_ms else (None,)
    return [(float(beat.heart_rate), rr, energy, contact)[:n_channels] for rr in intervals]


def _load_bleak():
    try:
        return importlib.import_module("bleak")
    except Exception:                                                          # noqa: BLE001
        raise SourceProblem("not_set_up") from None


class _LoopThread:
    """An asyncio event loop that runs in a thread of its own (bleak is asynchronous). run(coroutine, timeout_s) runs one coroutine on it and waits for its result; close() stops
    the loop, joins the thread and closes the loop. asyncio is imported here, when a Bluetooth source is opened, and not before."""

    def __init__(self, name: str):
        import asyncio
        self._asyncio = asyncio
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name=name, daemon=True)
        self.thread.start()

    def run(self, coroutine, timeout_s: float):
        future = self._asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        try:
            return future.result(timeout_s)
        except BaseException:
            future.cancel()
            raise

    async def _cancel_rest(self) -> None:
        tasks = [t for t in self._asyncio.all_tasks() if t is not self._asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await self._asyncio.gather(*tasks, return_exceptions=True)

    def close(self) -> None:
        try:                                                                   # nothing may be left pending when the loop ends (a task destroyed while pending is a warning)
            self._asyncio.run_coroutine_threadsafe(self._cancel_rest(), self.loop).result(2.0)
        except Exception:                                                      # noqa: BLE001
            pass
        try:
            self.loop.call_soon_threadsafe(self.loop.stop)
        except RuntimeError:
            pass
        self.thread.join(2.0)
        if not self.thread.is_alive():
            try:
                self.loop.close()
            except Exception:                                                  # noqa: BLE001
                pass


class BleSource(_Adapter):
    """Heart rate notifications of a Bluetooth belt (the standard Heart Rate Measurement characteristic only; live.json's `profile` is heart_rate). Receive-only: connect, switch on
    notifications (the library's standard subscription write), receive, disconnect. The channels are, in order, HEART_RATE_FIELDS (see the module text for the rows). A connection
    that cannot be made is "refused" (or "timed_out" after BLE_CONNECT_S), a lost link is "lost" (after the notifications that were already received have been handed over)."""
    kind = "ble"

    @classmethod
    def max_channels(cls) -> int:
        return len(HEART_RATE_FIELDS)

    def __init__(self, cfg, ctx: Context, *, connect_s: float = BLE_CONNECT_S):
        super().__init__(cfg, ctx)
        s = cfg.settings
        if "address" not in s or s.get("profile", "heart_rate") != "heart_rate" or not 0 < connect_s <= 120:
            raise SourceProblem("bad_settings")
        self._address, self._connect_s = s["address"], connect_s
        self._link: _LoopThread | None = None
        self._client = None
        self._queue: queue.Queue | None = None
        self._lost = threading.Event()
        self._packets = self._bad = self._dropped = 0

    def counters(self) -> dict:
        return {"packets": self._packets, "bad_packets": self._bad, "dropped_packets": self._dropped, "connects": self._connects}

    # ---- the library's callbacks: they run in the loop's thread
    def _on_notify(self, _characteristic, data) -> None:
        q = self._queue
        try:
            if q is not None:
                q.put_nowait(bytes(data))
        except queue.Full:
            self._dropped += 1

    def _on_disconnect(self, _client) -> None:
        self._lost.set()

    # ---- the calls of the package (coroutines that run in the loop's thread)
    async def _connect(self, bleak):
        client = bleak.BleakClient(self._address, disconnected_callback=self._on_disconnect, timeout=self._connect_s)
        try:
            await client.connect()
            await client.start_notify(HEART_RATE_MEASUREMENT, self._on_notify)
        except BaseException:
            try:
                await client.disconnect()
            except Exception:                                                  # noqa: BLE001
                pass
            raise
        return client

    async def _disconnect(self, client) -> None:
        await client.disconnect()

    # ---- the protocol
    def open(self) -> None:
        self._drop()
        bleak = _load_bleak()
        self._queue, self._link = queue.Queue(BLE_QUEUE), _LoopThread("gazewake-live-ble-" + str(self._cfg.id))
        self._lost.clear()
        try:
            self._client = self._link.run(self._connect(bleak), self._connect_s)
        except TimeoutError:
            self._drop()
            raise SourceProblem("timed_out") from None
        except BaseException as e:
            self._drop()
            if not isinstance(e, Exception):
                raise
            raise SourceProblem("not_set_up" if isinstance(e, AttributeError) else "refused") from None
        self._connects += 1

    def read(self, max_wait_s: float) -> list:
        q = self._queue
        if q is None:
            raise SourceProblem("lost")
        packets: list = []
        if q.empty() and self._lost.is_set():
            raise SourceProblem("lost")
        try:
            packets.append(q.get(timeout=_timeout(max_wait_s)))
        except queue.Empty:
            if self._lost.is_set():
                raise SourceProblem("lost") from None
            return []
        while len(packets) < BLE_MAX_PACKETS:
            try:
                packets.append(q.get_nowait())
            except queue.Empty:
                break
        out: list = []
        n = len(self._cfg.channels)
        for packet in packets:
            beat = parse_heart_rate(packet)
            if beat is None:
                self._bad += 1
                continue
            self._packets += 1
            out.extend(live.Reading(values) for values in heart_rate_rows(beat, n))
        return out

    def close(self) -> None:
        self._drop()

    def _drop(self) -> None:
        link, client = self._link, self._client
        self._link = self._client = self._queue = None
        if link is not None:
            if client is not None:
                try:
                    link.run(self._disconnect(client), BLE_CLOSE_S)
                except Exception:                                              # noqa: BLE001 - closing never raises
                    pass
            link.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------------------------------------------------------------
KIND_CLASSES = {"lsl": LslSource, "pupil_realtime": PupilSource, "serial": SerialSource, "ble": BleSource}


def _factory_of(cls):
    def factory(cfg, ctx):
        return cls(cfg, ctx)
    factory.__name__ = f"make_{cls.kind}"
    return factory


for _kind, _cls in KIND_CLASSES.items():
    register_factory(_kind, _factory_of(_cls))
del _kind, _cls
