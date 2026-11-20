"""Live input: the sources. A source turns something outside GazeWake into readings (one number or empty value per channel); the hub (live_hub.py) runs it in its own thread,
stamps what it returns with the arrival time and hands the readings to live.Stream, which makes the rows and the gaps. Standard library only. Importing this module starts
nothing: no thread, no socket (the `socket` module is imported inside the one function that connects), no file, no console line, no adapter.

TWO SOURCES ARE BUILT HERE.
  simulated   made-up waves (live.simulated_value) at the configured rate, driven by the clock the hub gives it. Reading k (k = 0, 1, 2 ...) is due k / rate_hz seconds after
              open() (reading 0 at once), worked out in whole numbers (fractions of the rate, no floating point), so "how many are due at this nanosecond" has one exact answer.
  tcp_lines   lines of numbers over TCP from a device that the owner listed in live.json (host, port, separator). One line is one reading. RECEIVE-ONLY: nothing is ever sent
              (this file has no call that sends). The connection goes to the address that live.connect_target() checked (this PC, or a private address of the local network),
              never to the name again; a public address never reaches a socket. A line is split at the separator; each field must be a plain number (ASCII digits, an optional
              sign, an optional decimal point, an optional exponent); anything else, "nan", "inf", a number too large for a float, an empty field, becomes an empty value.
              A line with the wrong number of fields is passed on as it is and counted as `rejected` by live.Stream. A line longer than MAX_LINE_BYTES is dropped and counted;
              so is a last line that is cut off by the end of the connection.
  csv_tail    NOT built (it would need an incremental parser tested against signals.parse_signals).
The kinds lsl, pupil_realtime, serial and ble are NOT here: they are thin shims over packages the owner installs, written elsewhere (gazewake/live_adapters.py, when it
exists). create_source() looks for them only when such a source is started: it imports that module inside the function, and the module registers its kinds with
register_factory(). A kind without a factory is "not set up on this PC".

THE SOURCE PROTOCOL (class Source, which says it in full). open() connects (or starts), read(max_wait_s) waits at most that long and returns the readings that arrived (an empty
list on a timeout: the hub uses the timeouts to watch for stalls, so read() must come back within about max_wait_s), close() lets go (never raises, may be called twice). A problem is
a SourceProblem with a CODE from PROBLEM_TEXT: the hub shows the fixed sentence of that code and nothing else. NEVER pass on str(exception) from a socket or a library: it holds
addresses, ports, paths and device names, and none of them may reach the page or the console. retry=True: try again after the hub's back-off; retry=False: stop for good.
"""
from __future__ import annotations

import math
import re
from fractions import Fraction
from typing import Callable, NamedTuple

from . import live

__all__ = [
    "SourceProblem", "PROBLEM_TEXT", "PROBLEM_RETRY", "Context", "Source", "SimulatedSource", "TcpLinesSource", "LineParser", "parse_field", "split_fields",
    "create_source", "register_factory", "registered_kinds", "BUILTIN_KINDS", "ADAPTER_KINDS", "MAX_LINE_BYTES", "MAX_READ_BYTES", "CONNECT_TIMEOUT_S", "CATCH_UP_S", "MIN_WAIT_S",
]

NS = live.NS
MAX_LINE_BYTES = 8192                  # a line of 60 channels at 25 characters is about 1,500 bytes
MAX_READ_BYTES = 65536                 # at most this many bytes are taken from the connection by one read()
CONNECT_TIMEOUT_S = 3.0                # a connect to an address that does not answer must not hold the thread for long (stop() joins within a bound)
CATCH_UP_S = 10.0                      # a simulated source that was not asked for this long makes only the newest this-many-seconds of readings (the others are counted as skipped)
MIN_WAIT_S = 0.001                     # a socket timeout of 0 would mean "do not wait"; the shortest wait of read()

# ---------------------------------------------------------------------------------------------------------------------------------
# problems: fixed sentences only
# ---------------------------------------------------------------------------------------------------------------------------------
PROBLEM_TEXT = {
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
# True: the hub tries again after its back-off (the device may come back); False: the source stops for good (a change of live.json and a restart are needed)
PROBLEM_RETRY = {"refused": True, "timed_out": True, "unreachable": True, "closed": True, "reset": True, "lost": True, "name_not_found": True, "not_local": False,
                 "not_set_up": False, "bad_settings": False, "unexpected": True}
_LIVE_TO_PROBLEM = {"host_public": "not_local", "host_unresolved": "name_not_found", "host_invalid": "bad_settings", "port_invalid": "bad_settings"}


class SourceProblem(Exception):
    """A source cannot go on. `code` is a key of PROBLEM_TEXT; str(e) and e.text are that fixed sentence (no address, port, path or name); `retry` says whether to try again."""

    def __init__(self, code: str, *, retry: bool | None = None):
        if code not in PROBLEM_TEXT:
            raise ValueError("unknown problem code")                       # a mistake in the program, never an answer to input
        super().__init__(PROBLEM_TEXT[code])
        self.code = code
        self.retry = PROBLEM_RETRY[code] if retry is None else bool(retry)

    @property
    def text(self) -> str:
        return PROBLEM_TEXT[self.code]


class Context(NamedTuple):
    """What the hub gives a source. now_ns(): the anchored time now (the clock of the rows). wait(seconds) -> bool: waits that long or until the hub is stopping, and returns
    True when it is stopping (the source then returns at once). resolver: the name look-up for live.check_private_host (None: the system's)."""
    now_ns: Callable[[], int]
    wait: Callable[[float], bool]
    resolver: Callable | None = None


class Source:
    """The protocol, with defaults. A source object is made by a factory (factory(cfg, ctx) -> Source) once per run; open() may be called again after close() (a reconnect).
    time_basis: "arrival" (the hub's arrival time stamps the rows), "device_mapped" (Reading.device_t_ns is mapped with `device_clock`, a live.DeviceClock, which the hub resets at every
    connect) or "remote_unix" (device_t_ns + offset_ns). Readings are live.Reading objects or plain sequences of values."""
    time_basis = "arrival"
    device_clock = None
    offset_ns = 0

    def open(self) -> None:
        """Connect or start. Raises SourceProblem."""

    def read(self, max_wait_s: float) -> list:
        """Waits at most about max_wait_s (a source that knows its next reading is due sooner returns then); returns the readings, or [] when none came. Raises SourceProblem."""
        return []

    def close(self) -> None:
        """Lets go of everything. Never raises; harmless when called twice or before open()."""

    def counters(self) -> dict:
        """Whole numbers about the source itself (bytes, lines dropped ...) for the status. No text, no names."""
        return {}


def _seconds(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0 else 0.0


# ---------------------------------------------------------------------------------------------------------------------------------
# simulated
# ---------------------------------------------------------------------------------------------------------------------------------
class SimulatedSource(Source):
    """Made-up waves. Reading k is due when the elapsed time since open() (by ctx.now_ns) is at least ceil(k x 1e9 / rate_hz) nanoseconds; the count that is due at an elapsed time e is
    floor(e x rate_hz / 1e9) + 1 (reading 0 is due at once), both in whole numbers. Every channel's value is live.simulated_value(wave, frequency_hz, amplitude, offset, k, rate_hz).
    A source that was not read for more than CATCH_UP_S seconds (the PC slept) makes only the newest readings; the others are counted as `skipped` and never made. There is no counter
    in the readings and no clock of the device: the rows are stamped on arrival and spread back by the stream, like those of any source that hands over a batch."""

    def __init__(self, cfg, ctx: Context, *, catch_up_s: float = CATCH_UP_S):
        waves = cfg.settings.get("waves") if cfg.kind == "simulated" else None
        if waves is None or cfg.rate_hz is None or len(waves) != len(cfg.channels) or not 0 < catch_up_s <= 3600:
            raise SourceProblem("bad_settings")
        self._ctx = ctx
        self._waves = tuple(dict(w) for w in waves)
        self._rate_hz = float(cfg.rate_hz)
        rate = Fraction(self._rate_hz)
        self._num, self._den = rate.numerator, rate.denominator
        self._cap = max(1, int(self._rate_hz * catch_up_s))
        self._t0: int | None = None
        self._next = 0
        self._made = 0
        self._skipped = 0

    def open(self) -> None:
        self._t0 = self._ctx.now_ns()
        self._next = 0

    def close(self) -> None:
        self._t0 = None

    def counters(self) -> dict:
        return {"made": self._made, "skipped": self._skipped}

    def due_count(self, now_ns: int) -> int:
        """How many readings (numbers 0 .. n-1) are due at the time `now_ns`: 0 before open() and before the start time."""
        if self._t0 is None or now_ns < self._t0:
            return 0
        return (now_ns - self._t0) * self._num // (NS * self._den) + 1

    def due_time_ns(self, k: int) -> int:
        """The time at which reading k is due: open time + ceil(k x 1e9 / rate_hz)."""
        return self._t0 + -(-(k * NS * self._den) // self._num)

    def read(self, max_wait_s: float) -> list:
        if self._t0 is None:
            raise SourceProblem("lost")
        now = self._ctx.now_ns()
        due = self.due_count(now)
        if due <= self._next:
            wait_s = min(_seconds(max_wait_s), (self.due_time_ns(self._next) - now) / NS)
            if wait_s > 0 and self._ctx.wait(wait_s):
                return []                                                   # the hub is stopping
            now = self._ctx.now_ns()
            due = self.due_count(now)
            if due <= self._next:
                return []
        first = self._next
        if due - first > self._cap:
            self._skipped += due - first - self._cap
            first = due - self._cap
        self._next = due
        self._made += due - first
        rate = self._rate_hz
        return [live.Reading(tuple(live.simulated_value(w["wave"], w["frequency_hz"], w["amplitude"], w["offset"], k, rate) for w in self._waves)) for k in range(first, due)]


# ---------------------------------------------------------------------------------------------------------------------------------
# lines of numbers
# ---------------------------------------------------------------------------------------------------------------------------------
_NUMBER = re.compile(rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")      # ASCII only: bytes, so no other script's digits, no "1_000", no "nan", no "inf"


def parse_field(raw: bytes) -> float | None:
    """The number in one field (ASCII spaces and tabs around it are ignored), or None for anything that is not a plain finite number: an empty field, text, "nan", "inf", a number with
    an underscore or a comma, digits of another script, a number too large for a float (1e400)."""
    raw = raw.strip(b" \t")
    if not _NUMBER.fullmatch(raw):
        return None
    try:
        f = float(raw.decode("ascii"))
    except (ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def split_fields(line: bytes, separator: str) -> list[bytes]:
    """The fields of a line. With the separator " " (a run of spaces or tabs counts as one separator, and spaces at the ends are ignored); otherwise exactly at each separator."""
    if separator == " ":
        return line.split()
    return line.split(separator.encode("ascii"))


class LineParser:
    """Bytes in, readings out: lines end at the byte 10 (an optional 13 in front of it is removed). `feed(data)` returns the readings (tuples of float or None, one per field) of
    every line completed by `data`, however the bytes were cut into pieces (the result is the same for every way of cutting: the test compares). Rules:
      - a blank line (nothing, or only spaces and tabs) makes no reading and is counted as blank_lines;
      - a line longer than max_line_bytes (not counting the line end) is dropped, counted once as long_lines, and the bytes up to its end are skipped without being kept;
      - close() at the end of a connection drops a last line that has no end and counts it as cut_lines (a line of only spaces is not counted);
      - the number of fields is not checked here (live.Stream refuses a reading with the wrong number and counts it as rejected).
    At most max_line_bytes + 2 bytes are held at any time."""

    def __init__(self, separator: str = ",", max_line_bytes: int = MAX_LINE_BYTES):
        if separator not in live.SEPARATORS.values() or not isinstance(max_line_bytes, int) or isinstance(max_line_bytes, bool) or not 1 <= max_line_bytes <= 1 << 20:
            raise SourceProblem("bad_settings")
        self._sep = separator
        self._max = max_line_bytes
        self._buf = bytearray()
        self._skipping = False                                              # inside an overlong line: its bytes up to the line end are thrown away
        self.counts = {"lines": 0, "blank_lines": 0, "long_lines": 0, "cut_lines": 0}

    def reset(self) -> None:
        """A new connection starts clean (call close() first if a cut line is to be counted)."""
        self._buf.clear()
        self._skipping = False

    def close(self) -> bool:
        """The connection ended. True when a last line without an end was dropped (and counted)."""
        cut = bool(self._buf.strip(b" \t\r"))
        if cut:
            self.counts["cut_lines"] += 1
        self.reset()
        return cut

    def feed(self, data: bytes) -> list[tuple]:
        out: list[tuple] = []
        pos, n = 0, len(data)
        while pos < n:
            nl = data.find(b"\n", pos)
            if nl < 0:
                self._hold(data[pos:])
                break
            piece = data[pos:nl]
            pos = nl + 1
            if self._skipping:
                self._skipping = False                                      # the end of an overlong line, already counted
                continue
            line = bytes(self._buf) + piece if self._buf else piece
            self._buf.clear()
            self._complete(line, out)
        return out

    def _hold(self, tail: bytes) -> None:
        """Bytes of a line whose end has not arrived. Over the limit for sure: the line is dropped (counted once) and the rest of it skipped; a held 13 may still be a line end."""
        if self._skipping:
            return
        buf = self._buf
        buf += tail
        if len(buf) > self._max + 1 or (len(buf) == self._max + 1 and buf[-1] != 13):
            buf.clear()
            self._skipping = True
            self.counts["long_lines"] += 1

    def _complete(self, line: bytes, out: list) -> None:
        if line.endswith(b"\r"):
            line = line[:-1]
        if len(line) > self._max:
            self.counts["long_lines"] += 1
            return
        fields = split_fields(line, self._sep)
        if not fields or (len(fields) == 1 and not fields[0].strip(b" \t")):
            self.counts["blank_lines"] += 1
            return
        self.counts["lines"] += 1
        out.append(tuple(parse_field(f) for f in fields))


def _connect(ip: str, port: int, timeout: float):
    """The one place that opens a socket: to the address that live.connect_target() returned, as a number (no name look-up happens). The `socket` module is imported here and only here."""
    import socket
    sock = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect((ip, port))
    except BaseException:
        sock.close()
        raise
    return sock


def _os_problem(error: OSError) -> str:
    if isinstance(error, TimeoutError):
        return "timed_out"
    return "refused" if isinstance(error, ConnectionRefusedError) else "unreachable"


class TcpLinesSource(Source):
    """Lines of numbers over TCP, receive-only (see the module text). `connector(ip, port, timeout)` returns a connected socket-like object (recv, settimeout, close); the default
    opens a real socket. open() asks live.connect_target(host, port, ctx.resolver) FIRST and hands the connector that exact (ip, port): a name is looked up once, every address must be
    allowed, and a public address ends in SourceProblem("not_local", retry=False) before any socket exists. Every failure becomes a SourceProblem with a fixed sentence."""

    def __init__(self, cfg, ctx: Context, *, connector: Callable | None = None, connect_timeout_s: float = CONNECT_TIMEOUT_S, max_read_bytes: int = MAX_READ_BYTES,
                 max_line_bytes: int = MAX_LINE_BYTES):
        s = cfg.settings
        if cfg.kind != "tcp_lines" or "host" not in s or "port" not in s or not 0 < connect_timeout_s <= 60 or not 1 <= max_read_bytes <= 1 << 24:
            raise SourceProblem("bad_settings")
        self._ctx = ctx
        self._host, self._port = s["host"], s["port"]
        self._parser = LineParser(s.get("separator", ","), max_line_bytes)
        self._connector = connector
        self._connect_timeout = connect_timeout_s
        self._max_read = max_read_bytes
        self._sock = None
        self._bytes = 0
        self._connects = 0

    def counters(self) -> dict:
        return {"bytes": self._bytes, "connects": self._connects, **self._parser.counts}

    def open(self) -> None:
        self._drop_connection()
        try:
            targets = live.connect_targets(self._host, self._port, self._ctx.resolver)
        except live.LiveError as e:
            raise SourceProblem(_LIVE_TO_PROBLEM.get(e.code, "bad_settings")) from None
        for ip, _ in targets:
            if not live.is_allowed_ip(ip.partition("%")[0]):                 # the same check once more, on every address that is about to be used
                raise SourceProblem("not_local")
        # a name may have several addresses ('localhost' is '::1' and '127.0.0.1' on Windows, and the device listens on one of them): each is tried as a number, in the order given;
        # the wait of one try is the share of the whole wait, so that stop() is never held for longer than one connect timeout
        per_try = self._connect_timeout / len(targets)
        first_problem = None
        for ip, port in targets:
            try:
                self._sock = (self._connector or _connect)(ip, port, per_try)
                break
            except OSError as e:
                first_problem = first_problem or _os_problem(e)
        else:
            raise SourceProblem(first_problem or "unreachable") from None
        self._connects += 1
        self._parser.reset()

    def read(self, max_wait_s: float) -> list:
        sock = self._sock
        if sock is None:
            raise SourceProblem("lost")
        try:
            sock.settimeout(max(MIN_WAIT_S, min(_seconds(max_wait_s), 60.0)))
            data = sock.recv(self._max_read)
        except TimeoutError:
            return []
        except ConnectionResetError:
            self._drop_connection()
            raise SourceProblem("reset") from None
        except OSError:
            self._drop_connection()
            raise SourceProblem("lost") from None
        if not data:
            self._drop_connection()
            raise SourceProblem("closed")
        self._bytes += len(data)
        return self._parser.feed(data)

    def close(self) -> None:
        self._drop_connection()

    def _drop_connection(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except Exception:                                               # noqa: BLE001 - closing never raises
                pass
        self._parser.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# which kinds can be made
# ---------------------------------------------------------------------------------------------------------------------------------
BUILTIN_KINDS = ("simulated", "tcp_lines")
ADAPTER_KINDS = ("lsl", "pupil_realtime", "serial", "ble")
_FACTORIES: dict[str, Callable] = {"simulated": lambda cfg, ctx: SimulatedSource(cfg, ctx), "tcp_lines": lambda cfg, ctx: TcpLinesSource(cfg, ctx)}


def register_factory(kind: str, factory: Callable) -> None:
    """Adds the factory (cfg, ctx) -> Source of an adapter kind (lsl, pupil_realtime, serial, ble); gazewake/live_adapters.py calls this for each kind it supports when it is
    imported. The two built-in kinds cannot be replaced; a second, different factory for a kind is refused. LiveError("kind_invalid") for a kind that cannot be registered."""
    if kind not in ADAPTER_KINDS or not callable(factory) or _FACTORIES.get(kind, factory) is not factory:
        raise live.LiveError("This kind of source cannot be registered.", "kind_invalid")
    _FACTORIES[kind] = factory


def registered_kinds() -> tuple[str, ...]:
    """The kinds that have a factory right now (the adapter kinds only after gazewake.live_adapters has been imported by create_source)."""
    return tuple(k for k in live.KINDS if k in _FACTORIES)


def create_source(cfg, ctx: Context) -> Source:
    """The source object for a validated live.SourceConfig. An adapter kind imports gazewake.live_adapters first (inside this function; any failure of that import is "not set up").
    Raises SourceProblem("not_set_up") for a kind with no factory, SourceProblem("bad_settings") for a configuration the source cannot use."""
    kind = getattr(cfg, "kind", None)
    factory = _FACTORIES.get(kind)
    if factory is None and kind in ADAPTER_KINDS:
        try:
            from . import live_adapters  # noqa: F401 - registers its kinds with register_factory when it is imported
        except Exception:                                                   # noqa: BLE001 - a missing package, or a module that is not there: not set up
            pass
        factory = _FACTORIES.get(kind)
    if factory is None:
        raise SourceProblem("not_set_up")
    return factory(cfg, ctx)
