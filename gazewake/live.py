"""Live sensor input: the pure core. No file except the one that read_config() is told to read, no network except the one name look-up that check_private_host() is
given a resolver for (the default resolver is the only line that can touch the network, and it is imported inside that function), no thread, no clock: every clock is
passed in. Standard library only. Nothing happens when this module is imported (no thread, no socket, no file, no console line); the adapters of real devices are not
imported here at all (they are lazy shims over packages that the owner installs, imported only inside their own open()).

WHAT THIS FILE IS FOR. The hub (live_hub.py), the recorder (live_recorder.py), the sources (live_sources.py) and the routes (api_live.py) are separate modules. They
build on the names below, so the names, the shapes and the error codes are the contract; the rules behind them are written out here once.

HONESTY ABOUT DEVICES. VERIFIED says, per kind of source, whether anyone has checked it against a real device. It is False for every real kind and only "simulated" is True
(and "True" there means: made-up data made by GazeWake's own test generator). verification(kind)["status"] is "synthetic" or "unverified": there is no way to get "checked"
out of this module. No sentence here says or implies that GazeWake works with a named device or product; a device is named only in a label the owner typed into live.json.

PUBLIC NAMES (all in __all__; shapes are in each docstring)
  errors        LiveError(message, code)         a ValueError with a plain sentence and a short code (CODES): the only exception that leaves this module
  kinds         KINDS, VERIFIED, verification(kind), describe_kind(kind), banner_text(kinds), is_simulated(kind), stem_for(kind, source_id), max_id_length(kind)
  data          Channel, Reading, Sample, Gap, flags (FLAG_*, flags_to_text, flags_from_text, is_exportable), GAP_KINDS, GAP_TEXT, GAP_COLUMNS, gap_row
  clocks        AnchoredClock(wall_ns, perf_ns), DeviceClock, TIME_BASES, SPIN_LIMIT_NS
  streams       Stream(...): readings in, Samples and Gaps out. The ONE place that decides repair, duplicate, late, restart and every kind of gap. The recorder only asks, through
                period_ns(rate_hz), missing_values(silence_ns, period_ns) (how many values a silence holds: also used for the hole before a source that was stopped and started
                again inside a recording) and merge_gaps(gaps) (one hole, one gap: the same hole seen twice is kept once).
  buffer        Ring(capacity), RingRead, ring_capacity(rate_hz)
  config        read_config(home), parse_config(data), config_path(home), ConfigResult, SourceConfig, EXAMPLE_CONFIG, KIND_SETTINGS, limits (MAX_*)
  network       check_private_host(host, resolver=None), check_private_hosts(host, resolver=None) (all checked addresses), classify_host(host), connect_target(host, port, resolver=None),
                connect_targets(host, port, resolver=None), check_port(port), is_allowed_ip(text)
  replay        signals_header(channels), header_cell(label, unit), format_value(x), export_rows(samples, gaps), rows_per_part(...), row_bytes_bound(n), part_stem(stem, n, total),
                browser_size_note(...),
                recommended_max_rows(n), recommended_max_seconds(rate_hz, n), gap_row(stream_id, gap), gap_from_row(cells)
  simulated     WAVES, simulated_value(wave, frequency_hz, amplitude, offset, n, rate_hz)
  disk          disk_problem(free_bytes, recording)

THE RULES, IN ONE PLACE
  TIME. A row's time `t_ns` is nanoseconds since 1970 (UTC). A source with no clock of its own is stamped with the ARRIVAL time that AnchoredClock gives (one anchor per
  session: the wall clock read at the moment it ticks, paired with perf_counter_ns, so that the 15.6 ms steps of time_ns() on Python 3.11 under Windows do not repeat a
  time at 200 Hz; the PC clock stepping later (NTP) does not move the times, and drift_ns() says by how much it stepped). Within one source `t_ns` is STRICTLY increasing:
  t = max(candidate, previous t + 1). A row is flagged REPAIRED when its t is not the time it came with: for a source stamped on arrival that is every row of a batch except
  the one that is stamped with the arrival time itself (the others are spread back from it, 1/rate apart; or, when the rate is unknown, moved up by 1 ns each: live.json says so in a note for a source that is stamped on arrival and has no
  rate_hz, because the viewer draws such a batch as one step), and every row
  that had to be moved up to stay after the one before; for a source with a device clock the flag is set only for the second kind, and for a row that came without the device's
  time (it is stamped with its arrival time then).
  VALUES. A value that is not a finite number (nan, inf, 1e400, a text, None, a bool, anything that is not a number) becomes None (an empty cell in a file) and the row gets FLAG_NONFINITE. A reading with
  the wrong number of values is refused (counted as `rejected`, no row, no gap by itself).
  COUNTER (device_seq). A source that numbers its readings lets the stream see: a repeat (FLAG_DUPLICATE: the number was seen in the last LATE_WINDOW readings), a reading
  that arrives after a higher number (FLAG_LATE: its number is lower than the highest but was not seen), a jump upwards (the readings in between are `missing`, exactly), and
  a restart (the number falls by LATE_WINDOW or more: the device was restarted). Duplicate and late rows stay in the raw record and are LEFT OUT of the signals file
  (is_exportable). A counter must not wrap around.
  GAPS. One hole gives ONE gap, whatever noticed it. The first rule that fits, in this order: disconnect (lost() was called since the last row), restart (the counter fell),
  stall (the silence before this row is at least stall_s), seq_gap (the counter jumped), time_gap (the silence before this row is more than 2.5 sampling periods, or more than
  max_gap_s when that is given: it wins over the periods). The silence is the difference of two row times, so a hole that the rows fill (a burst) is no gap, and jitter of +-20 % of
  the period (two neighbours at most 1.4 periods apart) is none. EVERY row counts for this, a repeat or a late row too: the first row after a hole ends it, whatever kind of row it is
  (a repeat that comes after 3 s of silence makes the gap, and the good row after it makes none). Time rules only apply to a repeat or a late row: it has no jump of the counter. `missing` is exact when the counter says it, else round(silence / period) - 1 when the rate is known, else None.
  A gap says: from the time of the row before it (t_start_ns) to the time of the row after it (t_end_ns). finish() closes a hole that is still open at the end.
  THE GAP ROW (GAP_ROWS). In the signals file a gap is one row with a time and empty cells at t_start_ns + 1 ns, so that the viewer breaks the line there even when the hole is
  shorter than the viewer's own limit (2.5 times the median step). tests/test_live.py runs the exported file through signals.parse_signals and web/js/tracks.js (lineRuns, under node)
  to confirm it, and shows that without the row the line is drawn straight across a hole of one missing value. The row is left out when t_start_ns + 1 is not before t_end_ns.
  REPLAY LIMITS. The importer (signals.py) reads at most 60 columns with numbers, 2,000,000 rows, 4,000,000 cells (rows x columns) and 50 MB per file. A part of a session is
  cut at PART_MAX_ROWS, PART_MAX_CELLS and PART_MAX_BYTES (smaller than those), and a label that the importer would take for the time column is refused in live.json.

THE RAW ROW AND THE SIGNALS FILE are written by live_recorder.py; this module owns the rules only (what is exportable, where the gap rows go, the header text, the number text,
how many rows fit in a part).

CONFIG. live.json lives in GazeWake's own folder (the "home folder": %LOCALAPPDATA%\\GazeWake, or %GAZEWAKE_HOME%), next to features.txt: config_path(home). GazeWake never writes
it. It is read when asked (read_config(home)), never at import. Top level: {"version": 1, "note": text, "sources": [source, ...]} (1 to MAX_SOURCES sources). A source:
  {"id": "wrist", "kind": one of KINDS, "label": text, "rate_hz": number, "max_gap_s": number, "stall_s": number, "channels": [channel, ...], + the settings of the kind}
  channel: {"label": text, "unit": text}  (a plain text is a label without a unit); a simulated channel also has "wave", "frequency_hz", "amplitude", "offset".
  KIND_SETTINGS[kind] lists the settings of each kind and which are required. Labels, units and ids are checked against what the importer can read back; see _check_channels.
  A problem in one source drops that source and gives a plain sentence ("Source 2: ..."); the other sources stay. No sentence repeats a value from the file.

NETWORK. tcp_lines is the one kind whose socket the program opens itself, and only to an address that check_private_host() has checked (loopback, 10/8, 172.16/12, 192.168/16,
169.254/16; ::1, fe80::/10, fc00::/7); the connection must go to the IP it returns, never to the name again. The lab streaming layer (lsl) and the eye-tracker client
(pupil_realtime) open their own sockets and listen for devices on the local network (multicast / mDNS: inbound, LAN-wide); that is outside this guard and NETWORK_TEXT says so.
serial and ble have no host at all.
"""
from __future__ import annotations

import array
import collections
import collections.abc
import ipaddress
import json
import math
import re
import threading
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, NamedTuple, Sequence

from . import localpath, signals

__all__ = [
    "LiveError", "CODES", "NS", "KINDS", "VERIFIED", "STATUSES", "TIME_BASES", "KIND_TIME_BASIS", "KIND_MAX_CHANNELS", "WAVES", "KIND_SETTINGS", "KIND_TITLES", "NETWORK_TEXT", "BANNER_TEXT", "VERIFICATION_TEXT",
    "GAP_KINDS", "GAP_TEXT", "GAP_COLUMNS", "GAP_ROWS", "FLAG_REPAIRED", "FLAG_DUPLICATE", "FLAG_LATE", "FLAG_NONFINITE", "FLAG_NAMES", "EXCLUDED_FLAGS",
    "MAX_SOURCES", "MAX_CHANNELS", "LABEL_MAX", "UNIT_MAX", "ID_MAX", "STEM_MAX", "MAX_CONFIG_BYTES", "CONFIG_FILE", "MAX_SAMPLE_RATE_HZ", "MAX_VALUES_PER_SECOND",
    "MAX_TOTAL_VALUES_PER_SECOND", "LATE_WINDOW", "GAP_FACTOR", "SPIN_LIMIT_NS", "RING_SECONDS", "POLL_MAX", "MAX_RING_CAPACITY", "PART_MAX_ROWS", "PART_MAX_CELLS",
    "PART_MAX_BYTES", "PART_SUFFIX_WIDTH", "MAX_PARTS", "part_stem", "RECOMMENDED_MAX_CELLS", "DISK_MIN_START_MB", "DISK_STOP_MB", "TIME_HEADER", "EXAMPLE_CONFIG", "SEPARATORS", "COMMON_SETTINGS", "DEVICE_WINDOW",
    "MIN_STALL_S", "MIN_RING", "SPIN_CALLS",
    "Channel", "Reading", "Sample", "Gap", "RingRead", "SourceConfig", "ConfigResult",
    "verification", "describe_kind", "banner_text", "is_simulated", "stem_for", "max_id_length", "flags_to_text", "flags_from_text", "is_exportable", "gap_row",
    "default_stall_s", "period_ns", "missing_values", "merge_gaps", "AnchoredClock", "DeviceClock", "Stream", "Ring", "ring_capacity",
    "config_path", "read_config", "parse_config",
    "classify_host", "check_private_host", "check_private_hosts", "check_port", "connect_target", "connect_targets", "MAX_CONNECT_ADDRESSES", "is_allowed_ip",
    "header_cell", "signals_header", "format_value", "export_rows", "row_bytes_bound", "rows_per_part", "browser_size_note", "recommended_max_rows", "recommended_max_seconds",
    "gap_from_row",
    "simulated_value", "disk_problem",
]

NS = 1_000_000_000

# ---------------------------------------------------------------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------------------------------------------------------------
# short snake_case words; the routes put them next to the sentence ({"error": sentence, "code": code}, status 400 / 409 / 412 per docs/INTERFACES.md section 9)
CODES = ("clock_invalid", "stream_invalid", "arrival_invalid", "readings_invalid", "capacity_invalid", "cursor_invalid", "flags_invalid", "kind_invalid", "host_invalid",
         "host_public", "host_unresolved", "port_invalid", "part_invalid", "value_invalid", "device_invalid", "items_invalid", "gap_invalid")


class LiveError(ValueError):
    """A refusal with a plain sentence (`str(e)`) and a short code (`e.code`, one of CODES). The sentence never repeats what was typed (no host, path or device name)."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------------------------------------------------------------
# kinds of source and the honest table
# ---------------------------------------------------------------------------------------------------------------------------------
KINDS = ("simulated", "tcp_lines", "lsl", "pupil_realtime", "serial", "ble")
# Has anyone checked this kind against a real device? False for every real kind: only a person with the device can change that (and then the line says who, in
# docs/LIVE_INPUT.md). "simulated" is True because made-up data are what it is; its status is "synthetic", never "checked". tests/test_live.py fails if any other kind is True.
VERIFIED: dict[str, bool] = {"simulated": True, "tcp_lines": False, "lsl": False, "pupil_realtime": False, "serial": False, "ble": False}
STATUSES = ("synthetic", "unverified")
VERIFICATION_TEXT = {"synthetic": "Made-up data from GazeWake's own test generator. It stands for no real device.",
                     "unverified": "Not yet tested with a real device. Timing and values may be wrong."}
BANNER_TEXT = ("Some sources here are made-up or not yet tested with a real device. Timing and values may be wrong. "
               "Do not rely on them for a real study until the owner has checked them.")
# plain names for the kinds: no product or device name (a device is named only in a label that the owner typed)
KIND_TITLES = {"simulated": "Made-up test data", "tcp_lines": "Lines of numbers over the local network", "lsl": "Lab streaming connection",
               "pupil_realtime": "Real-time connection to an eye tracker", "serial": "Serial cable connection", "ble": "Bluetooth heart-rate connection"}
# who opens the sockets, per kind (see NETWORK in the module text)
NETWORK_TEXT = {
    "simulated": "No connection of any kind.",
    "tcp_lines": "GazeWake connects only to an address on this PC or its local network, and checks the address itself before it connects.",
    "lsl": "The streaming library opens its own network connections and listens on the local network to find streams. GazeWake does not check them.",
    "pupil_realtime": "The device library opens its own network connections and may listen for devices on the local network. GazeWake does not check them.",
    "serial": "No network connection: the cable port of this PC is used.",
    "ble": "No network connection: the Bluetooth radio of this PC is used.",
}

TIME_BASES = ("arrival", "device_mapped", "remote_unix")        # where a row's time comes from (the manifest and the cards say it)
# The basis a run of each kind uses. A card says it before the first start too, so it comes from the kind, not from a run. The classes of the sources carry the same word
# (live_sources.Source.time_basis, live_adapters): tests/test_live_adapters.py fails when a class says another.
KIND_TIME_BASIS = {"simulated": "arrival", "tcp_lines": "arrival", "lsl": "device_mapped", "pupil_realtime": "device_mapped", "serial": "arrival", "ble": "arrival"}
# The most channels that an adapter can fill (the device's own fields: live_adapters.PUPIL_FIELDS and HEART_RATE_FIELDS; tests/test_live_adapters.py fails when they differ).
# live.json is refused with a plain sentence when a source lists more, instead of the source failing after Start.
KIND_MAX_CHANNELS = {"pupil_realtime": 5, "ble": 4}
WAVES = ("sine", "square", "ramp", "constant")


def _kind_ok(kind) -> str:
    if not isinstance(kind, str) or kind not in KINDS:
        raise LiveError("This kind of source is not one GazeWake knows.", "kind_invalid")
    return kind


def is_simulated(kind) -> bool:
    return _kind_ok(kind) == "simulated"


def verification(kind) -> dict:
    """{"status": "synthetic" | "unverified", "verified": bool, "text": sentence} for the status answer. 'checked' does not exist: a real kind is 'unverified' until a person
    with the device has changed the code AND this table."""
    simulated = is_simulated(kind)
    status = "synthetic" if simulated else "unverified"
    return {"status": status, "verified": bool(VERIFIED[kind]), "text": VERIFICATION_TEXT[status]}


def describe_kind(kind) -> dict:
    """{"kind", "title", "simulated", "verification": verification(kind), "network": sentence} for the status answer."""
    _kind_ok(kind)
    return {"kind": kind, "title": KIND_TITLES[kind], "simulated": is_simulated(kind), "verification": verification(kind), "network": NETWORK_TEXT[kind]}


def banner_text(kinds: Iterable[str]) -> str | None:
    """The banner of the Live tab: BANNER_TEXT while any listed source is simulated or unverified (today: always when there is a source), else None."""
    try:
        listed = list(kinds)
    except TypeError:
        raise LiveError("This kind of source is not one GazeWake knows.", "kind_invalid") from None
    for kind in listed:
        if verification(kind)["status"] in STATUSES:
            return BANNER_TEXT
    return None


def stem_for(kind, source_id) -> str:
    """The file name stem (no ending) of the signals files of one source: 'simulated_<id>' for simulated data, 'untested_<kind>_<id>' for every kind that VERIFIED does not
    list as checked. It is also the group name in the viewer ('Imported: <stem>'), so made-up or untested data cannot pass for checked data. Within STEM_MAX for every id of
    max_id_length(kind) characters; display_stem(stem) == stem (an id that looks like an identifier is refused in live.json). Raises LiveError("kind_invalid")."""
    _kind_ok(kind)
    sid = str(source_id)
    if kind == "simulated":
        return f"simulated_{sid}"
    return f"untested_{kind}_{sid}" if not VERIFIED[kind] else f"{kind}_{sid}"


def max_id_length(kind) -> int:
    """The longest id (at most ID_MAX) whose stem, with the suffix of a part (PART_SUFFIX_WIDTH characters: '_p' and three digits), stays within STEM_MAX characters: 16 for
    tcp_lines, 11 for pupil_realtime, 19 for serial, 22 for lsl and ble, 24 for simulated. A route that takes an id may allow ID_MAX; the config refuses what is longer for its kind."""
    return min(ID_MAX, STEM_MAX - PART_SUFFIX_WIDTH - len(stem_for(kind, "")))


def part_stem(stem: str, n: int, total: int) -> str:
    """The file name stem (no ending) of part `n` of `total` parts of one source's session: `stem` itself when the session is in one part, else stem + '_p' + the number in
    three digits ('simulated_demo_p007'). The importer takes the group and the source name from the stem and cuts it at STEM_MAX characters, so two parts must never differ only
    after that point: the result is at most STEM_MAX characters and display_stem leaves it as it is, or this raises LiveError("part_invalid"). At most MAX_PARTS parts."""
    if not isinstance(stem, str) or not stem or not _is_int(total, 1, MAX_PARTS) or not _is_int(n, 1, total):
        raise LiveError("The number of a part of a session is not usable.", "part_invalid")
    out = stem if total == 1 else f"{stem}_p{n:03d}"
    if len(out) > STEM_MAX or signals.display_stem(out) != out:
        raise LiveError("The name of a file of this session would be too long, or would be changed by the importer.", "part_invalid")
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# limits
# ---------------------------------------------------------------------------------------------------------------------------------
MAX_SOURCES = 8
MAX_CHANNELS = signals.MAX_NUMERIC_COLUMNS                      # 60: the importer reads no more columns with numbers
LABEL_MAX = signals.LABEL_MAX                                    # 60
UNIT_MAX = 20                                                    # the importer reads [unit] of 1 to 20 characters
ID_MAX = 24
STEM_MAX = signals.STEM_MAX                                      # 40: display_stem cuts a longer name
MAX_CONFIG_BYTES = 64 * 1024
CONFIG_FILE = "live.json"
MAX_SAMPLE_RATE_HZ = 1000                                        # samples per second, per source
MAX_VALUES_PER_SECOND = 10_000                                   # samples per second x channels, per source (a gaze stream with 10 channels at 200 Hz is 2,000)
MAX_TOTAL_VALUES_PER_SECOND = 20_000                             # the same, over all sources
MAX_BAD_FIELD = 80
LATE_WINDOW = 256                                                # readings: a number this far below the highest is a restart, not a late reading
GAP_FACTOR = 2.5                                                 # a silence of more than this many sampling periods is a gap
MIN_STALL_S = 2.0
SPIN_LIMIT_NS = 50_000_000                                       # the anchor waits at most this long (perf clock) for the wall clock to tick
SPIN_CALLS = 2_000_000                                           # and at most this many calls (a clock that never moves must not hang)
DEVICE_WINDOW = 256                                              # readings in the sliding minimum of DeviceClock
RING_SECONDS = 120
MIN_RING = 2000
MAX_RING_CAPACITY = 1_000_000
POLL_MAX = 2000                                                  # samples per stream in one poll answer
PART_SUFFIX_WIDTH = 5                                            # "_p" and three digits: the end of the stem of a part (part_stem)
MAX_PARTS = 999                                                  # parts of one source's session (a day of 60 channels at 160 Hz is about 300)
PART_MAX_ROWS = 1_000_000                                        # the importer takes 2,000,000 ...
PART_MAX_CELLS = 3_500_000                                       # ... 4,000,000 ...
PART_MAX_BYTES = 40 * 1024 * 1024                                # ... and 50 MB
RECOMMENDED_MAX_CELLS = 1_000_000                                # numbers per file that the page loads comfortably: tracks_json sends every sample of every track of every recording
DISK_MIN_START_MB = 500                                          # a recording is not started below this much free space ...
DISK_STOP_MB = 200                                               # ... and is stopped below this
TIME_HEADER = "timestamp [ns]"
GAP_ROWS = True                                                  # the decision of the gap row (module text); a test through parse_signals and lineRuns confirms it

# ---------------------------------------------------------------------------------------------------------------------------------
# data types (immutable)
# ---------------------------------------------------------------------------------------------------------------------------------
FLAG_REPAIRED, FLAG_DUPLICATE, FLAG_LATE, FLAG_NONFINITE = 1, 2, 4, 8
FLAG_NAMES = ("repaired", "duplicate", "late", "nonfinite")      # bit 0, 1, 2, 3
EXCLUDED_FLAGS = FLAG_DUPLICATE | FLAG_LATE                      # rows with one of these stay in the raw record and are not in the signals file


class Channel(NamedTuple):
    """One channel: id 'c1' ... 'c60' (by place), label and unit as the owner wrote them in live.json (never from a device)."""
    id: str
    label: str
    unit: str


class Reading(NamedTuple):
    """What a source hands to Stream.feed: `values` (one number or None per channel), the device's own counter and the device's own clock (nanoseconds) when it has them."""
    values: tuple
    device_seq: int | None = None
    device_t_ns: int | None = None


class Sample(NamedTuple):
    """One row of a stream. t_ns: strictly increasing within the stream, ns since 1970 UTC. values: a float or None per channel, never nan or inf. flags: FLAG_* bits.
    arrival_ns: the anchored arrival time of the batch the row came in (the raw record keeps it). device_seq / device_t_ns: as given."""
    t_ns: int
    values: tuple
    flags: int = 0
    arrival_ns: int = 0
    device_seq: int | None = None
    device_t_ns: int | None = None


GAP_KINDS = ("disconnect", "restart", "stall", "seq_gap", "time_gap")        # in the order of precedence
GAP_TEXT = {
    "disconnect": "The connection to the source was lost; no values arrived in between.",
    "restart": "The source's own counter started again from a low number, so the source may have been restarted.",
    "stall": "The source stayed connected but sent nothing for a while.",
    "seq_gap": "Some numbered values did not arrive: the source's own counter skipped.",
    "time_gap": "Values arrived later than expected, and some may be missing.",
}
GAP_COLUMNS = ("stream", "kind", "t_start_ns", "t_end_ns", "missing_estimate", "note")      # the columns of gaps.csv


class Gap(NamedTuple):
    """A hole in a stream, from the row before it (t_start_ns) to the row after it (t_end_ns). `missing`: how many values did not arrive (exact when the source's counter says
    so, else an estimate from the rate; None when neither is known). `note`: the fixed sentence of the kind (GAP_TEXT)."""
    kind: str
    t_start_ns: int
    t_end_ns: int
    missing: int | None
    note: str


def gap_row(stream_id: str, gap: Gap) -> list[str]:
    """One row of gaps.csv as text cells, in the order of GAP_COLUMNS (the recorder writes them with the csv module)."""
    return [str(stream_id), gap.kind, str(gap.t_start_ns), str(gap.t_end_ns), "" if gap.missing is None else str(gap.missing), gap.note]


def gap_from_row(cells: Sequence[str]) -> Gap:
    """The inverse of gap_row for the cells after the stream name: [kind, t_start_ns, t_end_ns, missing_estimate, note] -> Gap. Raises LiveError("gap_invalid") for a row that
    is not complete or not valid (a last line cut in the middle when the program was stopped); the recorder drops such a line."""
    bad = LiveError("A row of the gaps file is not complete.", "gap_invalid")
    if not isinstance(cells, (list, tuple)) or len(cells) != len(GAP_COLUMNS) - 1 or not all(isinstance(c, str) for c in cells):
        raise bad
    kind, start, end, missing, note = cells
    if kind not in GAP_KINDS or not re.fullmatch(r"-?[0-9]{1,19}", start) or not re.fullmatch(r"-?[0-9]{1,19}", end) or not re.fullmatch(r"[0-9]{0,15}", missing):
        raise bad
    t0, t1 = int(start), int(end)
    if not t0 < t1 or note != GAP_TEXT[kind]:
        raise bad
    return Gap(kind, t0, t1, int(missing) if missing else None, note)


def flags_to_text(flags: int) -> str:
    """'repaired;late' (names joined by ';' in the order of FLAG_NAMES); '' for 0."""
    if not isinstance(flags, int) or isinstance(flags, bool) or not 0 <= flags < 1 << len(FLAG_NAMES):
        raise LiveError("The flags of a row are not a known combination.", "flags_invalid")
    return ";".join(name for bit, name in enumerate(FLAG_NAMES) if flags >> bit & 1)


def flags_from_text(text: str) -> int:
    """The inverse of flags_to_text. Raises LiveError("flags_invalid") for an unknown name, a repeated name or anything that is not text."""
    if not isinstance(text, str):
        raise LiveError("The flags of a row are not a known combination.", "flags_invalid")
    if not text:
        return 0
    flags = 0
    for name in text.split(";"):
        if name not in FLAG_NAMES or flags >> FLAG_NAMES.index(name) & 1:
            raise LiveError("The flags of a row are not a known combination.", "flags_invalid")
        flags |= 1 << FLAG_NAMES.index(name)
    return flags


def is_exportable(item) -> bool:
    """True when a row goes into the signals file: a Sample or a flags number without FLAG_DUPLICATE and FLAG_LATE."""
    flags = item.flags if isinstance(item, Sample) else item
    if not isinstance(flags, int) or isinstance(flags, bool) or not 0 <= flags < 1 << len(FLAG_NAMES):
        raise LiveError("The flags of a row are not a known combination.", "flags_invalid")
    return not flags & EXCLUDED_FLAGS


# ---------------------------------------------------------------------------------------------------------------------------------
# clocks
# ---------------------------------------------------------------------------------------------------------------------------------
class AnchoredClock:
    """The PC's time for rows that arrive without a time of their own. `wall_ns` and `perf_ns` are functions that return whole nanoseconds (time.time_ns and
    time.perf_counter_ns in the program, fake clocks in the tests): this class never reads a clock itself.
    One anchor per session: wait (a busy loop of at most SPIN_LIMIT_NS of perf time and SPIN_CALLS calls) until the wall clock changes, then pair the new wall reading with
    the perf reading taken at once. now_ns() = perf_ns() + anchor. The wall clock may step later (NTP, a change of the time zone setting): now_ns() ignores that and
    drift_ns() reports it. `exact` is False when the wall clock did not change within the limits (the anchor is then good to one tick of the wall clock only)."""

    def __init__(self, wall_ns: Callable[[], int], perf_ns: Callable[[], int], *, spin_limit_ns: int = SPIN_LIMIT_NS, spin_calls: int = SPIN_CALLS):
        if not callable(wall_ns) or not callable(perf_ns) or not _is_int(spin_limit_ns, 0, 10 ** 12) or not _is_int(spin_calls, 1, 10 ** 9):
            raise LiveError("The clocks of the live input are not usable.", "clock_invalid")
        self._wall, self._perf = wall_ns, perf_ns
        try:
            w0, p0 = self._read(), self._perf_read()
            calls, exact = 0, False
            while True:
                w, p = self._read(), self._perf_read()
                calls += 1
                if w != w0:
                    exact = True
                    break
                if p - p0 >= spin_limit_ns or calls >= spin_calls:
                    break
        except LiveError:
            raise
        except Exception:                                                    # noqa: BLE001 - a clock that fails is a refusal in our own words
            raise LiveError("The clocks of the live input are not usable.", "clock_invalid") from None
        self.anchor_wall_ns, self.anchor_perf_ns, self.exact = w, p, exact
        self._offset = w - p

    def _read(self) -> int:
        v = self._wall()
        if not _is_int(v, -(1 << 62), 1 << 62):
            raise LiveError("The clocks of the live input are not usable.", "clock_invalid")
        return v

    def _perf_read(self) -> int:
        v = self._perf()
        if not _is_int(v, -(1 << 62), 1 << 62):
            raise LiveError("The clocks of the live input are not usable.", "clock_invalid")
        return v

    def now_ns(self) -> int:
        """Nanoseconds since 1970 (UTC) as of now, by the anchor."""
        return self._perf() + self._offset

    def drift_ns(self) -> int:
        """How far the PC's wall clock is ahead of the anchored time now (negative: behind). The recorder stores it at the end ('the PC clock changed by about N ms')."""
        return self._wall() - self.now_ns()


class DeviceClock:
    """Maps the clock of a device (nanoseconds, any starting point) onto the anchored PC time. For every reading arrival - device is the offset plus the delay of that
    reading; the delay is never negative, so the smallest of the last DEVICE_WINDOW values is the offset plus the smallest delay, and map() = device + that minimum.
    Error against the truth, with the least delay L and the largest extra delay J of the window, and a drift of D ns of offset over the window: from L - D to L + J + D.
    The mapped time is never later than the arrival time of the reading."""

    def __init__(self, window: int = DEVICE_WINDOW):
        if not _is_int(window, 1, 1_000_000):
            raise LiveError("The window of the device clock is not usable.", "device_invalid")
        self._window = window
        self.reset()

    def reset(self) -> None:
        """Forget the offset (after a reconnect or when the device restarts its clock)."""
        self._i = 0
        self._dq: collections.deque = collections.deque()               # (index, arrival - device), values increasing from the left: a sliding minimum

    @property
    def offset_ns(self) -> int | None:
        return self._dq[0][1] if self._dq else None

    def map(self, device_ns: int, arrival_ns: int) -> int:
        """The anchored time of ONE reading that arrived at `arrival_ns` (observe() with a batch of one)."""
        return device_ns + self.observe([device_ns], arrival_ns)

    def observe(self, device_times, arrival_ns: int) -> int:
        """The offset (nanoseconds to add to a device time) for a BATCH of readings that arrived together at `arrival_ns`: the smallest offset of the last DEVICE_WINDOW readings.
        The batch counts once, with its smallest delay (the arrival minus its newest device time), so that every reading of the batch is mapped with the SAME offset and keeps the
        spacing that the device gave it (mapping each reading on its own would make the first batch of a connection land on the arrival time, one nanosecond apart, because the
        older readings of the batch look 'faster' than the newest). The mapped time of a reading is never later than the arrival time."""
        times = list(device_times)
        if not times or not all(_is_int(t, -(1 << 62), 1 << 62) for t in times) or not _is_int(arrival_ns, -(1 << 62), 1 << 62):
            raise LiveError("A time of the device clock is not a whole number of nanoseconds.", "device_invalid")
        d = arrival_ns - max(times)
        dq = self._dq
        last = self._i + len(times) - 1                                       # the place of the newest reading of the batch
        while dq and dq[-1][1] >= d:
            dq.pop()
        dq.append((last, d))
        while dq[0][0] <= last - self._window:
            dq.popleft()
        self._i += len(times)
        return dq[0][1]


def _is_int(x, lo: int, hi: int) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and lo <= x <= hi


def _is_number(x, lo: float, hi: float, *, lo_open: bool = False) -> bool:
    """A real number (not a bool) between lo and hi (lo excluded when lo_open); nan, inf and 1e400 are not."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    try:
        f = float(x)
    except OverflowError:
        return False
    return math.isfinite(f) and (f > lo if lo_open else f >= lo) and f <= hi


def default_stall_s(rate_hz) -> float:
    """How long a connected source may be silent before it is called stalled: MIN_STALL_S, or ten sampling periods when that is longer (a 1 Hz source: 10 s)."""
    if rate_hz is None or not _is_number(rate_hz, 0, MAX_SAMPLE_RATE_HZ, lo_open=True):
        return MIN_STALL_S
    return max(MIN_STALL_S, 10.0 / float(rate_hz))


def period_ns(rate_hz) -> int | None:
    """The sampling period in whole nanoseconds (at least 1) for a rate in samples per second, or None when there is no rate."""
    return max(1, round(NS / rate_hz)) if rate_hz else None


def missing_values(silence_ns: int, period: int | None) -> int | None:
    """How many values a silence of `silence_ns` between two rows holds when the period is known: the silence in periods (rounded to the nearest whole one) minus the row at its
    end; never below 0. None when the period is not known. Every gap of the Live feature takes its `missing` from here unless a counter says it exactly."""
    if not period:
        return None
    return max(0, (silence_ns + period // 2) // period - 1)


def merge_gaps(gaps: Iterable["Gap"]) -> list["Gap"]:
    """One hole gives ONE gap. Gaps that start at the same time (the time of the row before the hole) are the same hole seen twice: the end of a run that closed it at the stop,
    and the start of the next run that found it again. The one that reaches furthest is kept, at the place of the first; the others are dropped. The order is kept."""
    out: list[Gap] = []
    at: dict[int, int] = {}
    for g in gaps:
        i = at.get(g.t_start_ns)
        if i is None:
            at[g.t_start_ns] = len(out)
            out.append(g)
        elif g.t_end_ns > out[i].t_end_ns:
            out[i] = g
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# the stream: readings in, samples and gaps out
# ---------------------------------------------------------------------------------------------------------------------------------
def _clean(x):
    """A finite float, or None."""
    if x is None or isinstance(x, (bool, str, bytes, bytearray)):         # text is not a number, even when it looks like one
        return None
    try:
        f = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


class Stream:
    """The state of ONE source while it runs: turns the batches that a source reads into Samples and Gaps by the rules in the module text. One thread uses it (the source's
    own); other threads read counters() (a copy). Nothing here reads a clock: the caller says when a batch arrived (AnchoredClock.now_ns()).

        s = Stream(n_channels, rate_hz=200.0, stall_s=2.0)
        samples = s.feed([Reading(...), ...], arrival_ns)       # a batch that arrived together; returns one Sample per accepted reading
        s.lost(now)                                              # the connection broke (the hub calls it before it reconnects)
        s.resumed(now)                                           # the connection is back (the next row closes the gap)
        s.check_stall(now) -> bool                               # the watchdog: connected but silent for stall_s or more (state only; the gap is made by the next row)
        s.finish(end_ns) -> [Gap]                                # the end of the session: a hole that is still open becomes a gap
        s.take_gaps() -> [Gap]                                   # the gaps made since the last call (feed, lost and finish never return gaps themselves, except finish)
    `time_basis`: "arrival" (stamp with the arrival time), "device_mapped" (device_t_ns mapped by `device_clock`, a DeviceClock) or "remote_unix" (device_t_ns + offset_ns).
    A reading without device_t_ns in a device basis is stamped with the arrival time and flagged REPAIRED."""

    def __init__(self, n_channels: int, *, rate_hz: float | None = None, max_gap_s: float | None = None, stall_s: float | None = None, time_basis: str = "arrival",
                 device_clock: DeviceClock | None = None, offset_ns: int = 0, start_ns: int | None = None):
        bad = LiveError("The settings of this stream are not usable.", "stream_invalid")
        if not _is_int(n_channels, 1, MAX_CHANNELS):
            raise bad
        if rate_hz is not None and not _is_number(rate_hz, 0, MAX_SAMPLE_RATE_HZ, lo_open=True):
            raise bad
        if max_gap_s is not None and not _is_number(max_gap_s, 0, 86_400, lo_open=True):
            raise bad
        if stall_s is not None and not _is_number(stall_s, 0, 86_400, lo_open=True):
            raise bad
        if time_basis not in TIME_BASES or (time_basis == "device_mapped" and not isinstance(device_clock, DeviceClock)):
            raise bad
        if not _is_int(offset_ns, -(1 << 62), 1 << 62) or (start_ns is not None and not _is_int(start_ns, -(1 << 62), 1 << 62)):
            raise bad
        self.n_channels = n_channels
        self.time_basis = time_basis
        self._device, self._offset = device_clock, offset_ns
        self._period = period_ns(rate_hz)
        self._max_gap_ns = round(max_gap_s * NS) if max_gap_s else None
        self._stall_ns = round((stall_s if stall_s else default_stall_s(rate_hz)) * NS)
        self._last_t: int | None = None                                      # the time of the row before (any row)
        self._life_ns: int | None = start_ns                                 # the last sign of life: a batch, the start, a reconnect
        self._batch_offset: int | None = None                                # the device clock's offset for the batch that is being fed (see DeviceClock.observe)
        self._connected = True
        self._stalled = False
        self._lost_pending = False
        self._max_seq: int | None = None
        self._seen: collections.deque = collections.deque()                  # the numbers of the last LATE_WINDOW readings, in order ...
        self._seen_set: set[int] = set()                                     # ... and as a set
        self._gaps: list[Gap] = []
        self._done = False
        self._count = dict.fromkeys(("rows", "repaired", "duplicate", "late", "nonfinite", "rejected", "gaps", "missing"), 0)

    @classmethod
    def from_config(cls, cfg: "SourceConfig", *, time_basis: str = "arrival", device_clock: DeviceClock | None = None, offset_ns: int = 0, start_ns: int | None = None) -> "Stream":
        """A Stream with the channels, rate and limits of a validated source."""
        return cls(len(cfg.channels), rate_hz=cfg.rate_hz, max_gap_s=cfg.max_gap_s, stall_s=cfg.stall_s, time_basis=time_basis, device_clock=device_clock,
                   offset_ns=offset_ns, start_ns=start_ns)

    # ---- state
    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def stalled(self) -> bool:
        return self._stalled

    @property
    def last_t_ns(self) -> int | None:
        return self._last_t

    def counters(self) -> dict:
        """A copy: rows (all rows made), repaired, duplicate, late (rows with that flag), nonfinite (cells made empty), rejected (readings refused), gaps, missing (the
        sum of the known `missing` of all gaps)."""
        return dict(self._count)

    def take_gaps(self) -> list[Gap]:
        """The gaps made since the last call (and forget them: the hub puts them in the ring and the recorder)."""
        out, self._gaps = self._gaps, []
        return out

    # ---- events from the hub
    def lost(self, at_ns: int) -> None:
        """The connection broke. The next row closes a 'disconnect' gap; the counter's numbers are forgotten (a device that comes back may count from the start)."""
        if not _is_int(at_ns, -(1 << 62), 1 << 62):
            raise LiveError("A time of the stream is not a whole number of nanoseconds.", "arrival_invalid")
        self._connected = False
        self._stalled = False
        self._lost_pending = True
        self._max_seq = None
        self._seen.clear()
        self._seen_set.clear()

    def resumed(self, at_ns: int) -> None:
        """The connection is back (still no row): the watchdog counts from here."""
        if not _is_int(at_ns, -(1 << 62), 1 << 62):
            raise LiveError("A time of the stream is not a whole number of nanoseconds.", "arrival_invalid")
        self._connected = True
        self._life_ns = at_ns

    def check_stall(self, now_ns: int) -> bool:
        """True while the source is connected and has been silent for stall_s or more (>=); sets `stalled`. A source that was never heard from counts from `start_ns` (or from
        the first call). Writes nothing: the gap itself is made by the next row (or by finish())."""
        if not _is_int(now_ns, -(1 << 62), 1 << 62):
            raise LiveError("A time of the stream is not a whole number of nanoseconds.", "arrival_invalid")
        if not self._connected:
            self._stalled = False
            return False
        if self._life_ns is None:
            self._life_ns = now_ns
        self._stalled = now_ns - self._life_ns >= self._stall_ns
        return self._stalled

    def finish(self, end_ns: int) -> list[Gap]:
        """The session ends at `end_ns`: a connection that was lost and has not come back, or a silence of stall_s or more since the last row, becomes a gap that ends at
        end_ns. Returns the new gaps (they are also in take_gaps())."""
        if not _is_int(end_ns, -(1 << 62), 1 << 62):
            raise LiveError("A time of the stream is not a whole number of nanoseconds.", "arrival_invalid")
        prev, new = self._last_t, []
        if self._done:                                                       # finish() twice must not make the same gap twice
            return new
        self._done = True
        if prev is not None and end_ns > prev:
            dt = end_ns - prev
            kind = "disconnect" if self._lost_pending else "stall" if dt >= self._stall_ns else None
            if kind:
                new.append(self._record(kind, prev, end_ns, self._rate_missing(dt)))
        self._lost_pending = False
        return new

    # ---- the batch
    def feed(self, readings: Iterable, arrival_ns: int) -> list[Sample]:
        """A batch that arrived together at `arrival_ns`: returns the Samples (one per accepted reading, in order) and records the gaps (take_gaps()). Each item of `readings`
        is a Reading or a plain sequence of values. A reading that cannot be used (not a sequence, wrong number of values) is counted as `rejected` and makes no row."""
        if not _is_int(arrival_ns, -(1 << 62), 1 << 62):
            raise LiveError("The arrival time of a batch is not a whole number of nanoseconds.", "arrival_invalid")
        try:
            batch = list(readings)
        except TypeError:
            raise LiveError("The readings of a batch are not a list.", "readings_invalid") from None
        if not batch:
            return []
        self._life_ns, self._stalled, self._connected = arrival_ns, False, True
        self._batch_offset = None
        if self._device is not None and self.time_basis == "device_mapped":
            devs = [u[2] for u in map(self._unpack, batch) if u is not None and u[2] is not None]
            if devs:
                self._batch_offset = self._device.observe(devs, arrival_ns)    # once for the whole batch: the readings keep the spacing the device gave them
        out: list[Sample] = []
        k = len(batch)
        for j, item in enumerate(batch):
            sample = self._row(item, arrival_ns, j, k)
            if sample is not None:
                out.append(sample)
        return out

    def _unpack(self, item):
        """(values, seq, device_t) of a reading, or None when it cannot be used."""
        if isinstance(item, Reading):
            values, seq, dev = item
        else:
            values, seq, dev = item, None, None
        if isinstance(values, (str, bytes, bytearray, dict)) or not isinstance(values, (list, tuple, array.array, collections.abc.Sequence)):
            return None
        try:
            if len(values) != self.n_channels:
                return None
            values = tuple(values)
        except Exception:                                                    # noqa: BLE001 - an odd object is a refused reading, nothing else
            return None
        seq = seq if _is_int(seq, 0, (1 << 63) - 1) else None
        dev = dev if _is_int(dev, -(1 << 62), 1 << 62) else None
        return values, seq, dev

    def _row(self, item, arrival: int, j: int, k: int) -> Sample | None:
        unpacked = self._unpack(item)
        if unpacked is None:
            self._count["rejected"] += 1
            return None
        values, seq, dev = unpacked
        cells = tuple(_clean(x) for x in values)
        flags = 0
        empty = sum(c is None for c in cells)
        if empty:
            flags |= FLAG_NONFINITE
            self._count["nonfinite"] += empty
        # the time the row came with ("own") and the time it gets after the repair
        if self._batch_offset is not None and dev is not None:
            cand = own = dev + self._batch_offset
        elif self.time_basis == "remote_unix" and dev is not None:
            cand = own = dev + self._offset
        else:
            own = arrival
            cand = arrival - (k - 1 - j) * self._period if self._period else arrival
            if self.time_basis != "arrival":
                flags |= FLAG_REPAIRED                                       # a device that gave no time of its own: this row's time is not the device's
        prev = self._last_t
        t = cand if prev is None or cand > prev else prev + 1                # strictly increasing, whatever the clock does (any row counts here, also a repeat)
        if t != own:
            flags |= FLAG_REPAIRED
        # the device's counter: repeat, late reading, jump, restart
        row_is_good, missing_seq, restart = True, 0, False
        if seq is not None:
            if self._max_seq is None:
                pass                                                         # the first number (or the first after lost()) is the baseline
            elif seq > self._max_seq:
                missing_seq = seq - self._max_seq - 1
            elif seq in self._seen_set:
                flags |= FLAG_DUPLICATE
                row_is_good = False
            elif self._max_seq - seq < LATE_WINDOW:
                flags |= FLAG_LATE
                row_is_good = False
            else:
                restart = True
        if row_is_good:
            self._after_good_row(prev, t, seq, missing_seq, restart)
        else:
            self._decide_gap(prev, t, 0, False)                                      # a repeat or a late row is a row too: the first one after a hole ends the hole (it must not hide it from the next row)
        self._last_t = t
        for bit, name in ((FLAG_REPAIRED, "repaired"), (FLAG_DUPLICATE, "duplicate"), (FLAG_LATE, "late")):
            if flags & bit:
                self._count[name] += 1
        self._count["rows"] += 1
        return Sample(t, cells, flags, arrival, seq, dev)

    def _after_good_row(self, prev: int | None, t: int, seq: int | None, missing_seq: int, restart: bool) -> None:
        self._decide_gap(prev, t, missing_seq, restart)
        if seq is not None:
            if restart:
                self._seen.clear()
                self._seen_set.clear()
            self._max_seq = seq
            self._seen.append(seq)
            self._seen_set.add(seq)
            while len(self._seen) > LATE_WINDOW:
                self._seen_set.discard(self._seen.popleft())

    def _decide_gap(self, prev: int | None, t: int, missing_seq: int, restart: bool) -> None:
        """The gap rules, in ONE place. `prev` is the time of the row before (any row), `t` the time of this row; every row calls this (a repeat or a late row has no jump of the
        counter, so only the rules of time apply to it)."""
        if prev is not None:
            dt = t - prev
            if self._lost_pending:
                self._record("disconnect", prev, t, self._rate_missing(dt))
            elif restart:
                self._record("restart", prev, t, None)
            elif dt >= self._stall_ns:
                self._record("stall", prev, t, missing_seq if missing_seq > 0 else self._rate_missing(dt))
            elif missing_seq > 0:
                self._record("seq_gap", prev, t, missing_seq)
            elif self._is_time_gap(dt):
                self._record("time_gap", prev, t, self._rate_missing(dt))
        self._lost_pending = False

    def _is_time_gap(self, dt: int) -> bool:
        if self._max_gap_ns is not None:
            return dt > self._max_gap_ns
        return self._period is not None and 2 * dt > 5 * self._period        # more than 2.5 periods, in whole numbers

    def _rate_missing(self, dt: int) -> int | None:
        return missing_values(dt, self._period)

    def _record(self, kind: str, t_start: int, t_end: int, missing: int | None) -> Gap:
        gap = Gap(kind, t_start, t_end, missing, GAP_TEXT[kind])
        self._gaps.append(gap)
        self._count["gaps"] += 1
        self._count["missing"] += missing or 0
        return gap


# ---------------------------------------------------------------------------------------------------------------------------------
# the ring buffer with cursors
# ---------------------------------------------------------------------------------------------------------------------------------
class RingRead(NamedTuple):
    """The answer of Ring.read. items: the items from sequence number seq0 on (at most max_items), next: the cursor to ask with next time (seq0 + len(items)),
    dropped_before: how many items the reader asked for that were already overwritten (exact), reset: the cursor was ahead of everything ever written (a reader of an
    older run): the read started at the oldest item instead."""
    seq0: int
    items: list
    next: int
    dropped_before: int
    reset: bool


def ring_capacity(rate_hz, seconds: int = RING_SECONDS) -> int:
    """The number of samples a stream's ring holds: `seconds` of data, at least MIN_RING and at most MAX_RING_CAPACITY (MIN_RING when the rate is unknown)."""
    if rate_hz is None or not _is_number(rate_hz, 0, MAX_SAMPLE_RATE_HZ, lo_open=True) or not _is_int(seconds, 1, 86_400):
        return MIN_RING
    return max(MIN_RING, min(MAX_RING_CAPACITY, math.ceil(float(rate_hz) * seconds)))


class Ring:
    """A fixed-size buffer of the newest items with a sequence number for every item ever appended (0, 1, 2 ... with no gap). Any number of threads may append and read; a
    lock is held only for the copy of at most max_items items (never while anything is scanned). A reader keeps its own cursor (the next sequence number it wants).

        seq = ring.append(item)        # the sequence number of the item
        first = ring.extend(items)     # all items in one step, in order: the sequence number of the first (== next_seq when there are none)
        r = ring.read(cursor, max_items)   -> RingRead
    The oldest sequence number that is still there is max(0, next_seq - capacity)."""

    def __init__(self, capacity: int):
        if not _is_int(capacity, 1, MAX_RING_CAPACITY):
            raise LiveError("The size of the buffer is not usable.", "capacity_invalid")
        self.capacity = capacity
        self._buf: list = [None] * capacity
        self._next = 0
        self._lock = threading.Lock()

    @property
    def next_seq(self) -> int:
        return self._next

    @property
    def oldest_seq(self) -> int:
        return max(0, self._next - self.capacity)

    def __len__(self) -> int:
        return min(self._next, self.capacity)

    def append(self, item) -> int:
        with self._lock:
            seq = self._next
            self._buf[seq % self.capacity] = item
            self._next = seq + 1
            return seq

    def extend(self, items: Iterable) -> int:
        try:
            batch = list(items)
        except TypeError:
            raise LiveError("The items to add are not a list.", "items_invalid") from None
        with self._lock:
            first, cap = self._next, self.capacity
            skip = max(0, len(batch) - cap)                                    # more than the ring holds: only the newest stay, the numbers still count
            for i in range(skip, len(batch)):
                self._buf[(first + i) % cap] = batch[i]
            self._next = first + len(batch)
            return first

    def read(self, cursor: int = 0, max_items: int | None = None) -> RingRead:
        if not _is_int(cursor, 0, 1 << 62) or (max_items is not None and not _is_int(max_items, 1, 1 << 40)):
            raise LiveError("The place to read from is not a whole number of zero or more.", "cursor_invalid")
        with self._lock:
            end, cap = self._next, self.capacity
            oldest = max(0, end - cap)
            reset = cursor > end
            seq0 = oldest if reset else max(cursor, oldest)
            dropped = 0 if reset else seq0 - cursor
            stop = end if max_items is None else min(end, seq0 + max_items)
            items = [self._buf[s % cap] for s in range(seq0, stop)]
            return RingRead(seq0, items, seq0 + len(items), dropped, reset)


# ---------------------------------------------------------------------------------------------------------------------------------
# the importer's view: header, number text, gap rows, parts
# ---------------------------------------------------------------------------------------------------------------------------------
def header_cell(label: str, unit: str) -> str:
    """'label [unit]' (or just the label when there is no unit): the header cell the signals file has for a channel."""
    return f"{label} [{unit}]" if unit else label


def signals_header(channels: Sequence[Channel]) -> list[str]:
    """The header row of a signals file: 'timestamp [ns]' and one cell per channel."""
    return [TIME_HEADER] + [header_cell(c.label, c.unit) for c in channels]


def format_value(x) -> str:
    """The text of one value in a signals file: repr of the float (the shortest text that reads back as the same number, at most 24 characters), '' for None."""
    if x is None:
        return ""
    f = _clean(x)
    if f is None:
        raise LiveError("A value that is not a finite number cannot be written to a file.", "value_invalid")
    return repr(f)


def export_rows(samples: Iterable[Sample], gaps: Iterable[Gap], *, gap_rows: bool = GAP_ROWS) -> Iterator[tuple[int, tuple | None]]:
    """The rows of a signals file, in order: (t_ns, values) for every exportable sample (not duplicate, not late), and (t_ns, None) for a gap row (empty cells) at
    gap.t_start_ns + 1 for every gap, when that is before the gap's end and after the row before it. Times are strictly increasing: a sample whose time is not after the row
    before it is skipped, and a gap row never takes the time of a real row. `samples` in the order they were made, `gaps` in the order of their t_start_ns."""
    pending = collections.deque(sorted((g.t_start_ns + 1, g.t_end_ns) for g in gaps)) if gap_rows else collections.deque()
    last = None
    for s in samples:
        if not is_exportable(s):
            continue
        while pending and pending[0][0] < s.t_ns:
            at, end = pending.popleft()
            if at < end and (last is None or at > last):
                last = at
                yield at, None
        if last is None or s.t_ns > last:
            last = s.t_ns
            yield s.t_ns, s.values
    for at, end in pending:
        if at < end and (last is None or at > last):
            last = at
            yield at, None


def row_bytes_bound(n_channels: int) -> int:
    """The most bytes one row of a signals file can take with format_value text: 19 digits of time, a comma and at most 24 characters per value, a line end of 2 bytes."""
    return 19 + n_channels * (24 + 1) + 2


def rows_per_part(n_channels: int, row_bytes: int | None = None, header_bytes: int = 0, *, max_rows: int = PART_MAX_ROWS, max_cells: int = PART_MAX_CELLS,
                  max_bytes: int = PART_MAX_BYTES) -> int:
    """How many rows (gap rows included) one signals file may hold so that signals.parse_signals reads it whole: at most max_rows, at most max_cells numbers (rows x n_channels),
    and header_bytes + rows x row_bytes at most max_bytes. `row_bytes`: the longest row that can occur (default row_bytes_bound, the worst case; a recorder that counts the
    bytes it writes cuts a part when the next row would pass the limit and may pass a smaller figure). Raises LiveError("part_invalid") when not even one row fits."""
    if not _is_int(n_channels, 1, MAX_CHANNELS) or not all(_is_int(v, 1, 1 << 50) for v in (max_rows, max_cells, max_bytes)) or not _is_int(header_bytes, 0, 1 << 40):
        raise LiveError("The size of a part of a session is not usable.", "part_invalid")
    rb = row_bytes_bound(n_channels) if row_bytes is None else row_bytes
    if not _is_int(rb, 1, 1 << 30):
        raise LiveError("The size of a part of a session is not usable.", "part_invalid")
    n = min(max_rows, max_cells // n_channels, (max_bytes - header_bytes) // rb)
    if n < 1:
        raise LiveError("Not even one row fits in a part of a session.", "part_invalid")
    return n


def recommended_max_rows(n_channels: int) -> int:
    """The most rows of a file that the page loads comfortably (RECOMMENDED_MAX_CELLS numbers: rows x channels), for 1 to MAX_CHANNELS channels."""
    if not _is_int(n_channels, 1, MAX_CHANNELS):
        raise LiveError("The size of a file is not usable.", "part_invalid")
    return RECOMMENDED_MAX_CELLS // n_channels


def recommended_max_seconds(rate_hz: float, n_channels: int) -> float:
    """The longest session, in seconds, that stays within recommended_max_rows at `rate_hz` rows per second (a longer one is better recorded in several files)."""
    if not _is_number(rate_hz, 0, MAX_SAMPLE_RATE_HZ, lo_open=True):
        raise LiveError("The size of a file is not usable.", "part_invalid")
    return recommended_max_rows(n_channels) / float(rate_hz)


def browser_size_note(rows: int, n_channels: int) -> str | None:
    """A plain sentence when a file of `rows` rows with `n_channels` channels holds more than RECOMMENDED_MAX_CELLS numbers (the page loads every sample of every track
    of every recording of the run, so it may be slow), else None."""
    if not _is_int(rows, 0, 1 << 50) or not _is_int(n_channels, 1, MAX_CHANNELS):
        raise LiveError("The size of a file is not usable.", "part_invalid")
    cells = rows * n_channels
    if cells <= RECOMMENDED_MAX_CELLS:
        return None
    return (f"This file holds about {cells:,} numbers. The page may be slow to open files this large; shorter sessions or fewer channels load faster "
            f"(up to about {RECOMMENDED_MAX_CELLS:,} numbers per file is comfortable).")


def disk_problem(free_bytes, recording: bool = False) -> str | None:
    """A plain sentence when the free space is too low: below DISK_MIN_START_MB before a recording starts (recording=False), below DISK_STOP_MB while it runs. None when fine."""
    if not _is_int(free_bytes, 0, 1 << 60):
        raise LiveError("The free space is not a number of bytes.", "value_invalid")
    mb = free_bytes // (1024 * 1024)
    if recording:
        return (f"The disk has only about {mb:,} MB free, so the recording was stopped to keep the files safe. Free some space and start again."
                if mb < DISK_STOP_MB else None)
    return (f"The disk has only about {mb:,} MB free. A recording needs at least {DISK_MIN_START_MB} MB; free some space and try again." if mb < DISK_MIN_START_MB else None)


def simulated_value(wave: str, frequency_hz: float, amplitude: float, offset: float, n: int, rate_hz: float) -> float:
    """The value of sample number n (0, 1, 2 ...) of a made-up channel. phase = (n x frequency_hz / rate_hz) modulo 1;
    sine: offset + amplitude x sin(2 pi phase); square: offset + amplitude for phase < 0.5, else offset - amplitude; ramp: offset + amplitude x (2 phase - 1);
    constant: offset + amplitude."""
    if wave not in WAVES or not _is_int(n, 0, 1 << 50) or not _is_number(rate_hz, 0, MAX_SAMPLE_RATE_HZ, lo_open=True) or not _is_number(frequency_hz, 0, 1e6) \
            or not _is_number(amplitude, -1e12, 1e12) or not _is_number(offset, -1e12, 1e12):
        raise LiveError("The settings of a made-up channel are not usable.", "value_invalid")
    cycles = n * float(frequency_hz) / float(rate_hz)
    phase = cycles - math.floor(cycles)
    if wave == "sine":
        return offset + amplitude * math.sin(2.0 * math.pi * phase)
    if wave == "square":
        return offset + (amplitude if phase < 0.5 else -amplitude)
    if wave == "ramp":
        return offset + amplitude * (2.0 * phase - 1.0)
    return offset + amplitude


# ---------------------------------------------------------------------------------------------------------------------------------
# the private-network guard
# ---------------------------------------------------------------------------------------------------------------------------------
# An explicit list (not ipaddress.is_private, whose answers differ between Python versions for mapped, carrier-grade and documentation ranges).
_ALLOWED_V4 = tuple(ipaddress.IPv4Network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
_ALLOWED_V6 = tuple(ipaddress.IPv6Network(n) for n in ("::1/128", "fe80::/10", "fc00::/7"))
_NAME_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_NUMBERISH = re.compile(r"[0-9]+|0[xX][0-9a-fA-F]*")                              # the last label of a decimal, octal, hex or short form of an IPv4 address
_HOST_BAD = frozenset("[]@/\\?#%&*'\"<>=+,;|^`~!$(){} ")
_SCOPE = re.compile(r"[A-Za-z0-9_.-]{1,16}")
_HOST_HELP = "Write the address as four numbers with dots between them, or as the short name of the device."


def _split_scope(text: str) -> tuple[str, str | None]:
    base, sep, scope = text.partition("%")
    return base, (scope if sep else None)


def _allowed(ip) -> tuple[bool, object]:
    """(allowed?, the address that is judged): an IPv4 address inside an IPv6 one is judged as the IPv4 address."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    nets = _ALLOWED_V4 if isinstance(ip, ipaddress.IPv4Address) else _ALLOWED_V6
    return any(ip in n for n in nets), ip


def is_allowed_ip(text) -> bool:
    """True when `text` is an IP address (no scope) inside the allowed ranges. Never raises."""
    try:
        return _allowed(ipaddress.ip_address(text))[0] if isinstance(text, str) else False
    except ValueError:
        return False


def _require_allowed(ip, scope: str | None = None) -> str:
    ok, shown = _allowed(ip)
    if not ok:
        raise LiveError("That address is not on this PC or its local network. GazeWake connects only to such addresses, so a device on the internet cannot be used.", "host_public")
    return str(shown) + (f"%{scope}" if scope and shown is ip else "")


def classify_host(host) -> tuple[str, str]:
    """('ip', the address as text) for an address written out, or ('name', the name in lower case) for a name. Reads nothing and asks nobody. Refuses (LiveError):
    host_invalid for anything that is not a plain address or name (not text, empty, longer than 253, spaces or control characters, non-ASCII, a user name or a path or a
    port or a scheme or a zone, brackets that are not around an IPv6 address, a trailing dot on an address, underscores, and every number written other than as four
    decimal parts: 2130706433, 0177.0.0.1, 0x7f.0.0.1, 127.1), host_public for an address outside the allowed ranges (check_private_host's list)."""
    bad = LiveError("The host is not a plain address or name. " + _HOST_HELP, "host_invalid")
    if not isinstance(host, str) or not host or len(host) > 253 or not host.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in host):
        raise bad
    text, bracketed = host, False
    if text.startswith("[") and text.endswith("]"):
        text, bracketed = text[1:-1], True
    if any(c in _HOST_BAD for c in text):
        raise bad
    if ":" in text:
        try:
            ip = ipaddress.IPv6Address(text)
        except ValueError:
            raise bad from None
        return "ip", _require_allowed(ip)
    if bracketed:
        raise bad
    name = text[:-1] if text.endswith(".") else text
    labels = name.lower().split(".")
    if not name or not all(_NAME_LABEL.fullmatch(label) for label in labels):
        raise bad
    if _NUMBERISH.fullmatch(labels[-1]):                                     # a number in the last place is an IPv4 address or an odd form of one: only four plain decimal parts pass
        if text.endswith("."):
            raise bad
        try:
            ip = ipaddress.IPv4Address(text)
        except ValueError:
            raise bad from None
        return "ip", _require_allowed(ip)
    return "name", name.lower()


def check_port(port) -> int:
    """The port as an int (1 to 65535). Text, floats, bools and everything else are refused: LiveError("port_invalid")."""
    if not _is_int(port, 1, 65535):
        raise LiveError("The port must be a whole number from 1 to 65535.", "port_invalid")
    return port


def _system_resolver(name: str) -> list[str]:
    """The one place that asks the network (the name service): the addresses the system finds for a name. Imported here so that merely importing this module loads no
    network code."""
    import socket
    return [info[4][0] for info in socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)]


MAX_CONNECT_ADDRESSES = 4        # a name may give several addresses (this PC is '::1' and '127.0.0.1'): the connection is tried on this many of them, in the order they were given


def check_private_host(host, resolver: Callable[[str], Iterable[str]] | None = None) -> str:
    """The first of check_private_hosts(host, resolver): the IP address to connect to, as text; LiveError if the host may not be used."""
    return check_private_hosts(host, resolver)[0]


def check_private_hosts(host, resolver: Callable[[str], Iterable[str]] | None = None) -> list[str]:
    """Every IP address that a connection to `host` may use, as text, in the order the look-up gave them (an address written out gives itself); LiveError if the host may not be
    used. An address must lie in the allowed ranges (module text). A name is looked up ONCE with `resolver(name)` (it returns address strings; the default asks the system), and
    EVERY address in the answer must lie in the allowed ranges: one public address refuses the name. The caller connects to the returned addresses, never to the name again
    (a second look-up could answer differently). Numbers written other than as four plain decimal parts are refused before any look-up. The sentences never repeat the host.
    A name that has several addresses must be tried on each of them: on Windows 'localhost' answers '::1' first, and a device that listens on '127.0.0.1' only is not reached on it."""
    kind, value = classify_host(host)
    if kind == "ip":
        return [value]
    try:
        answers = list((resolver or _system_resolver)(value))
    except Exception:                                                        # noqa: BLE001 - a failed look-up of any kind: the name cannot be used
        raise LiveError("The name of the device could not be found on this network. Check that the device is on and connected, or write its address.", "host_unresolved") from None
    if not answers:
        raise LiveError("The name of the device could not be found on this network. Check that the device is on and connected, or write its address.", "host_unresolved")
    checked = []
    for answer in answers:
        if not isinstance(answer, str):
            raise LiveError("The name of the device gave an answer that could not be understood.", "host_unresolved")
        base, scope = _split_scope(answer)
        if scope is not None and not _SCOPE.fullmatch(scope):
            raise LiveError("The name of the device gave an answer that could not be understood.", "host_unresolved")
        try:
            ip = ipaddress.ip_address(base)
        except ValueError:
            raise LiveError("The name of the device gave an answer that could not be understood.", "host_unresolved") from None
        checked.append(_require_allowed(ip, scope))
    return list(dict.fromkeys(checked))


def connect_target(host, port, resolver: Callable[[str], Iterable[str]] | None = None) -> tuple[str, int]:
    """(ip, port) to connect to: check_private_host(host, resolver) and check_port(port). Hand this pair to the socket, not the host."""
    return check_private_host(host, resolver), check_port(port)


def connect_targets(host, port, resolver: Callable[[str], Iterable[str]] | None = None) -> list[tuple[str, int]]:
    """[(ip, port), ...]: every checked address of the host (at most MAX_CONNECT_ADDRESSES, in the order given) with the checked port. Hand these pairs to the socket one after the
    other, not the host. The look-up happens once."""
    hosts = check_private_hosts(host, resolver)
    port = check_port(port)
    return [(ip, port) for ip in hosts[:MAX_CONNECT_ADDRESSES]]


# ---------------------------------------------------------------------------------------------------------------------------------
# live.json
# ---------------------------------------------------------------------------------------------------------------------------------
SEPARATORS = {"comma": ",", "semicolon": ";", "tab": "\t", "space": " "}
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_LABEL_BAD = re.compile(r"[\[\],;\"]")                                           # characters that would break a header cell
_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,23}")
_MAC_RE = re.compile(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}")
_UUID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
_PORT_NAME = re.compile(r"(?i:COM[0-9]{1,3})|/dev/[A-Za-z0-9_./-]{1,56}")

COMMON_SETTINGS = ("id", "kind", "label", "rate_hz", "max_gap_s", "stall_s", "channels")
# kind -> (settings that must be given, settings that may be given), besides COMMON_SETTINGS; "channels" is required for every kind (a device never names a channel)
KIND_SETTINGS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "simulated": ((), ()),                                                   # rate_hz is required; channels take wave, frequency_hz, amplitude, offset
    "tcp_lines": (("host", "port"), ("separator",)),                          # one line = one reading; the numbers in channel order, split at the separator (default comma)
    "lsl": ((), ("stream_name", "stream_type")),                             # at least one of the two
    "pupil_realtime": ((), ("host", "port")),
    "serial": (("port_name",), ("baud", "separator")),
    "ble": (("address",), ("profile",)),
}
EXAMPLE_CONFIG = {
    "version": 1,
    "note": "Made-up example. Change the labels and the numbers to match your own devices.",
    "sources": [
        {"id": "demo_wave", "kind": "simulated", "label": "Made-up test wave", "rate_hz": 50,
         "channels": [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 0.5, "amplitude": 1, "offset": 0}]},
        {"id": "lab_lines", "kind": "tcp_lines", "label": "Numbers over the local network", "host": "192.168.1.50", "port": 9000, "rate_hz": 10,
         "channels": [{"label": "Temperature", "unit": "degC"}, {"label": "Humidity", "unit": "%"}]},
    ],
}


class SourceConfig(NamedTuple):
    """A validated source. channels: tuple of Channel. rate_hz: the nominal samples per second or None. stall_s: how long it may be silent (default_stall_s when not given).
    settings: the settings of the kind, normalised (a read-only mapping; see KIND_SETTINGS):
      simulated: {"waves": ({"wave", "frequency_hz", "amplitude", "offset"}, ...)} one per channel; tcp_lines: {"host", "port", "separator"} (separator as the character);
      lsl: {"stream_name", "stream_type"} (None when not given); pupil_realtime: {"host", "port"} (None when not given: the library's own choice then applies);
      serial: {"port_name", "baud", "separator"}; ble: {"address", "profile"}.
    stem: stem_for(kind, id). simulated: kind == "simulated". verified: VERIFIED[kind]."""
    id: str
    kind: str
    label: str
    channels: tuple
    rate_hz: float | None
    max_gap_s: float | None
    stall_s: float
    settings: Mapping
    stem: str
    simulated: bool
    verified: bool


class ConfigResult(NamedTuple):
    """state: 'missing' (no live.json), 'empty' (a file that lists no source), 'invalid' (not usable at all, or no source in it is), 'ok' (at least one source; `problems`
    may still list the sources that were dropped). text: ONE calm sentence for the tab. problems: plain sentences, none repeating a value from the file. sources: tuple of
    SourceConfig, in file order."""
    state: str
    sources: tuple
    problems: tuple
    text: str


class _Duplicate(Exception):
    pass


def _pairs(pairs):
    seen = set()
    for key, _ in pairs:
        if key in seen:
            raise _Duplicate
        seen.add(key)
    return dict(pairs)


def _not_a_number(_name):
    raise ValueError("not a number")


def _decode_config(data: bytes) -> str:
    """UTF-8 (with or without the BOM Notepad adds) or UTF-16 with a BOM; ValueError for anything else."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if b"\x00" in data:
        raise ValueError("not a text file")
    return data.decode("utf-8")


def config_path(home) -> Path:
    """Where live.json is: in GazeWake's own folder, next to features.txt. Pure (nothing is asked of the disk)."""
    return Path(home) / CONFIG_FILE


def _bad_text(value, max_chars: int, *, allow_empty: bool = False) -> bool:
    if not isinstance(value, str) or (not value and not allow_empty) or len(value) > max_chars or _CONTROL.search(value):
        return True
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _fold(text: str) -> str:
    return " ".join(text.lower().split())


def _check_channels(raw, rate_hz, simulated: bool, bad) -> tuple[tuple, tuple]:
    """(channels, waves) or ((), ()) after reporting every problem through bad(text)."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CHANNELS:
        bad(f"'channels' must be a list of 1 to {MAX_CHANNELS} channels, each with a label.")
        return (), ()
    channels, waves, seen, ok = [], [], set(), True
    for i, entry in enumerate(raw, 1):
        if isinstance(entry, str):
            entry = {"label": entry}
        where = f"Channel {i}"
        if not isinstance(entry, dict):
            bad(f"{where} must be a label or a block of settings in braces.")
            ok = False
            continue
        allowed = {"label", "unit"} | ({"wave", "frequency_hz", "amplitude", "offset"} if simulated else set())
        if set(entry) - allowed:
            bad(f"{where} has a setting that GazeWake does not know here. It may have: {', '.join(sorted(allowed))}.")
            ok = False
        label, unit = entry.get("label"), entry.get("unit", "")
        if not isinstance(label, str) or not isinstance(unit, str):
            bad(f"{where} needs a label and an optional unit, both written as text.")
            ok = False
            continue
        label, unit = " ".join(label.split()), " ".join(unit.split())
        if _bad_text(label, LABEL_MAX) or _bad_text(unit, UNIT_MAX, allow_empty=True) or _LABEL_BAD.search(label) or _LABEL_BAD.search(unit):
            bad(f"{where}: the label must be 1 to {LABEL_MAX} characters and the unit at most {UNIT_MAX}, without line breaks or any of [ ] , ; \" in them.")
            ok = False
            continue
        if label[0] in "=+-@":
            bad(f"{where}: a label cannot start with = + - or @ (a spreadsheet would read it as a formula).")
            ok = False
            continue
        cell = header_cell(label, unit)
        if _fold(label) in signals.TIME_NAMES or _fold(cell) in signals.TIME_NAMES:
            bad(f"{where}: this label (with its unit) would be taken for the time column of a signals file. Choose another label.")
            ok = False
            continue
        if signals._split_header(cell, i) != (label, unit):                   # what the importer reads back from the header must be what was written
            bad(f"{where}: the label ends with a bracket or a parenthesis, which a signals file would read as a unit. Put the unit in the 'unit' setting and take it out of the label.")
            ok = False
            continue
        if _fold(label) in seen:
            bad(f"{where}: two channels have the same label.")
            ok = False
            continue
        seen.add(_fold(label))
        channels.append(Channel(f"c{i}", label, unit))
        if simulated:
            wave = {"wave": entry.get("wave", "sine"), "frequency_hz": entry.get("frequency_hz", 1.0), "amplitude": entry.get("amplitude", 1.0), "offset": entry.get("offset", 0.0)}
            f = wave["frequency_hz"]
            if wave["wave"] not in WAVES or not _is_number(wave["amplitude"], -1e6, 1e6) or not _is_number(wave["offset"], -1e6, 1e6) \
                    or not _is_number(f, 0, 1e6, lo_open=True) or (rate_hz is not None and float(f) > rate_hz / 2):
                bad(f"{where}: 'wave' must be one of {', '.join(WAVES)}; 'frequency_hz' more than 0 and at most half of rate_hz; 'amplitude' and 'offset' plain numbers.")
                ok = False
                continue
            waves.append({"wave": wave["wave"], "frequency_hz": float(f), "amplitude": float(wave["amplitude"]), "offset": float(wave["offset"])})
    return (tuple(channels), tuple(waves)) if ok else ((), ())


def _setting(raw: dict, name: str, bad):
    """The value of a host / port / text setting of a kind, validated by name; None (after bad()) when it is not usable, the default's marker otherwise."""
    value = raw[name]
    if name == "host":
        try:
            kind, text = classify_host(value)
        except LiveError as e:
            bad(f"The 'host' setting cannot be used. {e}")
            return None
        return text
    if name == "port":
        try:
            return check_port(value)
        except LiveError as e:
            bad(f"The 'port' setting cannot be used. {e}")
            return None
    if name == "separator":
        if not isinstance(value, str) or value not in SEPARATORS:
            bad(f"The 'separator' setting must be one of: {', '.join(SEPARATORS)}.")
            return None
        return SEPARATORS[value]
    if name in ("stream_name", "stream_type"):
        if _bad_text(value, MAX_BAD_FIELD):
            bad(f"The '{name}' setting must be a text of 1 to {MAX_BAD_FIELD} characters without line breaks.")
            return None
        return value
    if name == "baud":
        if not _is_int(value, 300, 4_000_000):
            bad("The 'baud' setting must be a whole number from 300 to 4000000.")
            return None
        return value
    if name == "port_name":
        if not isinstance(value, str) or not _PORT_NAME.fullmatch(value):
            bad("The 'port_name' setting must be a serial port name such as COM3, or a device name that starts with /dev/.")
            return None
        return value
    if name == "address":
        if not isinstance(value, str) or not (_MAC_RE.fullmatch(value) or _UUID_RE.fullmatch(value)):
            bad("The 'address' setting must be the Bluetooth address of the device: six pairs of characters with colons between them, or the long form with dashes.")
            return None
        return value
    if name == "profile":
        if value != "heart_rate":
            bad("The 'profile' setting must be heart_rate (the only one GazeWake reads).")
            return None
        return value
    bad("A setting of this source is not one GazeWake knows.")
    return None


_DEFAULTS = {"simulated": {}, "tcp_lines": {"separator": ","}, "lsl": {"stream_name": None, "stream_type": None}, "pupil_realtime": {"host": None, "port": None},
             "serial": {"baud": 115200, "separator": ","}, "ble": {"profile": "heart_rate"}}


def _check_source(raw, index: int, taken: set) -> tuple[SourceConfig | None, list[str]]:
    problems: list[str] = []

    def bad(text: str) -> None:
        problems.append(f"Source {index}: {text}")

    if not isinstance(raw, dict):
        bad("it must be a block of settings in braces { }.")
        return None, problems
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        bad(f"'kind' must be one of: {', '.join(KINDS)}.")
        return None, problems
    required, optional = KIND_SETTINGS[kind]
    known = set(COMMON_SETTINGS) | set(required) | set(optional)
    if set(raw) - known:
        bad(f"it has a setting that GazeWake does not know for this kind. The settings are: {', '.join(sorted(known))}.")
    missing = [name for name in (*required, "channels") if name not in raw]
    if missing:
        bad(f"these settings are missing: {', '.join(missing)}.")
    if kind == "lsl" and "stream_name" not in raw and "stream_type" not in raw:
        bad("an lsl source needs 'stream_name' or 'stream_type' (or both).")
    sid = raw.get("id")
    if not isinstance(sid, str) or not _ID_RE.fullmatch(sid):
        bad(f"'id' must be 1 to {ID_MAX} characters: lower-case letters, digits and underscores, starting with a letter.")
        sid = None
    elif len(sid) > max_id_length(kind):
        bad(f"'id' may have at most {max_id_length(kind)} characters for this kind of source (the file names made from it must stay short enough).")
        sid = None
    elif signals.display_stem(stem_for(kind, sid)) != stem_for(kind, sid):
        bad("this 'id' looks like an identifier of a person or a recording (a long run of letters a to f and digits). Choose a plain word.")
        sid = None
    elif sid in taken:
        bad("another source already uses this 'id'.")
        sid = None
    label = raw["label"] if "label" in raw else (sid or f"Source {index}")
    if _bad_text(label, LABEL_MAX):
        bad(f"'label' must be a text of 1 to {LABEL_MAX} characters without line breaks.")
        label = None
    rate = raw.get("rate_hz")
    if rate is None and kind == "simulated":
        bad("'rate_hz' is required for a simulated source.")
    elif rate is not None and not _is_number(rate, 0, MAX_SAMPLE_RATE_HZ, lo_open=True):
        bad(f"'rate_hz' must be a number above 0 and at most {MAX_SAMPLE_RATE_HZ} (samples per second).")
        rate = None
    for name in ("max_gap_s", "stall_s"):
        if name in raw and not _is_number(raw[name], 0, 86_400, lo_open=True):
            bad(f"'{name}' must be a number of seconds above 0 and at most 86400.")
    channels, waves = _check_channels(raw.get("channels"), float(rate) if rate is not None else None, kind == "simulated", bad) if "channels" in raw else ((), ())
    cap = KIND_MAX_CHANNELS.get(kind)
    if cap is not None and len(channels) > cap:
        bad(f"this kind of source fills its channels from the fixed list of values that the device gives, which has {cap} entries. List at most {cap} channels.")
    if channels and rate is not None and float(rate) * len(channels) > MAX_VALUES_PER_SECOND:
        bad(f"The rate times the number of channels is more than the {MAX_VALUES_PER_SECOND:,} values per second GazeWake takes from one source. Lower 'rate_hz' or list fewer channels.")
    settings: dict = dict(_DEFAULTS[kind])
    for name in (*required, *optional):
        if name in raw:
            value = _setting(raw, name, bad)
            settings[name] = value
    if kind == "pupil_realtime" and "host" in raw and "port" not in raw:
        bad("a 'host' needs a 'port' as well (GazeWake does not guess one). Write both, or leave both out to let the device library search for the device.")
    if kind == "simulated":
        settings["waves"] = tuple(_ReadOnly(w) for w in waves)
    if problems:
        return None, problems
    cfg = SourceConfig(id=sid, kind=kind, label=label, channels=channels, rate_hz=float(rate) if rate is not None else None,
                       max_gap_s=float(raw["max_gap_s"]) if "max_gap_s" in raw else None,
                       stall_s=float(raw["stall_s"]) if "stall_s" in raw else default_stall_s(rate), settings=_ReadOnly(settings), stem=stem_for(kind, sid),
                       simulated=kind == "simulated", verified=VERIFIED[kind])
    return cfg, problems


def _source_notes(cfg: SourceConfig, index: int) -> list[str]:
    """Calm notes about a source that is used (it stays in the list): a source that is stamped with the time its values arrived and has no 'rate_hz' cannot say how its values
    that arrived together were spaced, so they are only 1 ns apart in the file and the viewer draws steps."""
    notes = []
    if cfg.rate_hz is None and KIND_TIME_BASIS[cfg.kind] == "arrival" and not cfg.simulated:
        notes.append(f"Source {index}: no 'rate_hz' is given. Values that arrive together then get times only a billionth of a second apart, which the viewer draws as steps. "
                     "Write 'rate_hz' as the number of values per second that the device sends.")
    return notes


class _ReadOnly(dict):
    """A dict that cannot be changed (the settings of a SourceConfig)."""

    def _no(self, *a, **k):
        raise TypeError("the settings of a source cannot be changed")

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = _no


def _headline(state: str, n: int = 0) -> str:
    if state == "missing":
        return "Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed. The person who set up GazeWake can add one."
    if state == "empty":
        return "Live input is switched on, but live.json lists no sources yet. The person who set up GazeWake can add them."
    if state == "invalid":
        return "Live input is switched on, but live.json could not be used, so no sources are listed. The problems are listed below."
    return f"Live input lists {n} source{'s' if n != 1 else ''}."


def parse_config(data) -> ConfigResult:
    """The sources of a live.json given as bytes or text. Never raises; reads and writes nothing. See ConfigResult."""
    try:
        return _parse_config(data)
    except Exception:                                                        # noqa: BLE001 - whatever else a strange file does must never stop the program
        return ConfigResult("invalid", (), ("The file live.json could not be read.",), _headline("invalid"))


def _parse_config(data) -> ConfigResult:
    def invalid(*problems: str) -> ConfigResult:
        return ConfigResult("invalid", (), tuple(problems), _headline("invalid"))

    if isinstance(data, (bytes, bytearray)):
        if len(data) > MAX_CONFIG_BYTES:
            return invalid(f"The file live.json is larger than {MAX_CONFIG_BYTES // 1024} KB. It should only list a few sources.")
        try:
            text = _decode_config(bytes(data))
        except (UnicodeDecodeError, ValueError):
            return invalid("The file live.json is not a text file in UTF-8 (the usual way to save text). Save it again as UTF-8.")
    elif isinstance(data, str):
        text = data[1:] if data.startswith("\ufeff") else data
        if len(text.encode("utf-8", "replace")) > MAX_CONFIG_BYTES:
            return invalid(f"The file live.json is larger than {MAX_CONFIG_BYTES // 1024} KB. It should only list a few sources.")
    else:
        return invalid("The file live.json could not be read.")
    if not text.strip():
        return ConfigResult("empty", (), (), _headline("empty"))
    try:
        doc = json.loads(text, object_pairs_hook=_pairs, parse_constant=_not_a_number)
    except json.JSONDecodeError as e:
        return invalid(f"The file live.json is not valid JSON (line {e.lineno}, column {e.colno}). Look for a missing comma, quote or bracket.")
    except _Duplicate:
        return invalid("The file live.json writes the same setting twice in one block. Keep one of them.")
    except RecursionError:
        return invalid("The file live.json has blocks nested far too deeply.")
    except ValueError:
        return invalid("The file live.json holds a number that GazeWake cannot read (a word in place of digits, or an enormous value).")
    if not isinstance(doc, dict):
        return invalid("The file live.json must be one block of settings in braces { } that has a list called sources.")
    problems: list[str] = []
    if "enabled" in doc:
        problems.append("The setting 'enabled' in live.json is not used. Live input is switched on in features.txt, not in live.json.")
    if set(doc) - {"version", "note", "sources", "enabled"}:
        problems.append("The file live.json has a setting at the top that GazeWake does not know. It may have: version, note, sources.")
    if "version" in doc and not _is_int(doc["version"], 1, 1):
        return invalid("The file live.json says it is not version 1, which is the only version GazeWake reads.", *problems)
    if "note" in doc and _bad_text(doc["note"], 400, allow_empty=True):
        problems.append("The 'note' in live.json must be a short text.")
    sources = doc.get("sources")
    if not isinstance(sources, list):
        return invalid("The file live.json needs a list called 'sources'.", *problems)
    if not sources:
        return ConfigResult("empty", (), tuple(problems), _headline("empty"))
    if len(sources) > MAX_SOURCES:
        problems.append(f"The file live.json lists more than {MAX_SOURCES} sources. Only the first {MAX_SOURCES} are used.")
        sources = sources[:MAX_SOURCES]
    good: list[SourceConfig] = []
    taken: set[str] = set()
    total = 0.0
    for i, raw in enumerate(sources, 1):
        cfg, found = _check_source(raw, i, taken)
        problems += found
        if cfg is None:
            continue
        values = (cfg.rate_hz or 0.0) * len(cfg.channels)
        if total + values > MAX_TOTAL_VALUES_PER_SECOND:
            problems.append(f"Source {i}: together the sources would send more than {MAX_TOTAL_VALUES_PER_SECOND:,} values per second, so this one is left out.")
            continue
        total += values
        taken.add(cfg.id)
        good.append(cfg)
        problems += _source_notes(cfg, i)
    if not good:
        return ConfigResult("invalid", (), tuple(problems), _headline("invalid"))
    return ConfigResult("ok", tuple(good), tuple(problems), _headline("ok", len(good)))


def read_config(home) -> ConfigResult:
    """Reads and checks live.json in `home` (the home folder: annotations.home_folder()). Never raises, never writes, never creates a folder: a home folder that does not
    exist yet (the first run) gives state 'missing'. Reads at most MAX_CONFIG_BYTES + 1 bytes. A file on a network is not opened."""
    try:
        if home is None:
            return ConfigResult("missing", (), (), _headline("missing"))
        path = config_path(home)
        if localpath.is_network_path(path) or localpath.link_points_to_network(path):
            return ConfigResult("invalid", (), ("GazeWake's folder is on a network, so live.json is not read from there.",), _headline("invalid"))
        with open(path, "rb") as f:
            data = f.read(MAX_CONFIG_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return ConfigResult("missing", (), (), _headline("missing"))
    except (OSError, ValueError, TypeError):
        return ConfigResult("invalid", (), ("The file live.json could not be opened. Another program may be using it, or it may not be a file.",), _headline("invalid"))
    return parse_config(data)
