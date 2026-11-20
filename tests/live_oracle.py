"""INDEPENDENT oracles for gazewake/live.py. Imports nothing from gazewake and shares no helper with it; every rule is written the long way round from the plain sentence of the
specification (docs and the module text), so that a mistake in the module is not repeated here:

  * fake clocks that the test steps by hand (no sleeps): a PC whose wall clock changes only every 15.625 ms (what Python 3.11 under Windows does) and whose performance counter
    ticks every 100 ns; every call takes a made-up microsecond. The module is judged against the TRUE time `t` that it never sees.
  * a fault plan for a 60 second, 200 Hz source (a dropped block, a stall of 3 s, duplicates, a reversed trio, values that are not numbers, a disconnect) written as what the
    DEVICE did, together with the answers worked out from the plan with plain set arithmetic: which readings exist in the file, how many rows, which gaps (kind, from, to, missing).
  * a stream with jitter of +-20 % of the period, seeded.
  * the network guard: the allowed ranges as integer intervals, addresses read with the C library's inet_pton (not with the `ipaddress` module that the code uses), and
    a seeded list of addresses at and around every boundary.
  * a ring buffer written as a plain list: what a reader at any cursor must see, and how many items it missed.
  * how many rows fit in a part (a search, not a formula), a sliding minimum written as a plain loop, and the two hand-made sine and ramp generators.

Used by tests/test_live.py only. Standard library only; seeded randomness only.
"""
import math
import random
import socket

NS = 10 ** 9
START = 1_700_000_000 * NS                    # a made-up start of a session: 2023-11-14T22:13:20Z
PERIOD = 5_000_000                            # 200 Hz, in nanoseconds
TICK = 15_625_000                             # the step of time_ns() on Python 3.11 under Windows


# ---------------------------------------------------------------------------------------------------------------------------------
# clocks
# ---------------------------------------------------------------------------------------------------------------------------------
class FakeClocks:
    """The true time is `t` (nanoseconds, only ever moved by the test or by the cost of a call). `perf()` is a counter that starts at a made-up value and has a step of
    `perf_step` ns; `wall()` is the true time plus `wall_zero` plus a `step` (an NTP jump), cut down to a multiple of `tick` (None: no cut). Each call costs `cost` ns of true time,
    as a real call does."""

    def __init__(self, t=0, tick=TICK, perf_step=100, perf_zero=777_000_000_000, wall_zero=START, cost=1000):
        self.t, self.tick, self.perf_step, self.perf_zero, self.wall_zero, self.cost, self.step = t, tick, perf_step, perf_zero, wall_zero, cost, 0
        self.calls = 0

    def perf(self):
        self.calls += 1
        v = (self.t + self.perf_zero) // self.perf_step * self.perf_step
        self.t += self.cost
        return v

    def wall(self):
        self.calls += 1
        v = self.t + self.wall_zero + self.step
        if self.tick:
            v = v // self.tick * self.tick
        self.t += self.cost
        return v

    def true_wall(self, t=None):
        """The exact wall clock time of true time `t` (the one the module should reproduce)."""
        return (self.t if t is None else t) + self.wall_zero


def quantised(ns, tick=TICK):
    """What a wall clock with steps of `tick` says at the exact time `ns`."""
    return ns // tick * tick


# ---------------------------------------------------------------------------------------------------------------------------------
# the fault plan of a 60 s, 200 Hz source
# ---------------------------------------------------------------------------------------------------------------------------------
N_PLAN = 12_000
DROP = range(2000, 2050)            # 50 readings the device made and the link lost (the counter went on)
STALL = range(4000, 4600)           # 600 readings = 3 s: the source sent nothing, the counter went on, the link stayed up
DUPLICATED = range(6000, 6005)      # five readings that arrive twice (the second copy 1 ms after the first)
REVERSED = (7000, 7001, 7002)       # delivered in the order 7002, 7001, 7000 at the ticks of 7000, 7001, 7002
NONFINITE_AT = {8000: math.nan, 8001: math.inf, 8002: -math.inf, 8003: None}      # channel 0 of these readings is not a number
DISCONNECTED = range(10000, 10800)  # the link is down for 4 s: 800 readings are lost, `lost` at tick 10000, `resumed` at tick 10800
DUP_DELAY = 1_000_000               # the copy of a duplicated reading arrives 1 ms later


def tick_time(n, base=START):
    return base + n * PERIOD


def fault_plan_events(*, counter=True, base=START):
    """What the device and the link did, as a list of events in the order they happen: ("batch", arrival_ns, [(values, seq or None), ...]), ("lost", ns), ("resumed", ns).
    Channel 0 of reading n is float(n) (so the file shows WHICH readings arrived), channel 1 is -float(n). With counter=False the readings carry no number (a source that does not
    count) and the faults that need a number (duplicates, the reversed trio) are left out."""
    ev = []
    for n in range(N_PLAN):
        t = tick_time(n, base)
        if n in DISCONNECTED:
            if n == DISCONNECTED[0]:
                ev.append(("lost", t))
            continue
        if n == DISCONNECTED[-1] + 1:
            ev.append(("resumed", t))
        if n in DROP or n in STALL:
            continue
        if counter and n in REVERSED:
            first, last = REVERSED[0], REVERSED[-1]
            shown = first + last - n                      # tick 7000 delivers 7002, tick 7001 delivers 7001, tick 7002 delivers 7000
        else:
            shown = n
        c0 = NONFINITE_AT[n] if n in NONFINITE_AT else float(shown)
        ev.append(("batch", t, [((c0, -float(shown)), shown if counter else None)]))
        if counter and n in DUPLICATED:
            ev.append(("batch", t + DUP_DELAY, [((float(n), -float(n)), n)]))
    return ev


def fault_plan_truth(*, counter=True, base=START):
    """The answers, worked out from the plan: a dict with
      raw_rows, duplicates, late, nonfinite_cells, repaired, present (the readings that are in the signals file, a set of ints), gaps (a list of (kind, from_ns, to_ns, missing)),
      export_rows (the good rows plus one gap row per gap), missing_total.
    With counter=True every gap is found by the counter or by the time; without it the same holes are found by the time only (kinds time_gap / stall / disconnect) and the
    duplicate / reversed faults do not exist."""
    arrived = [n for n in range(N_PLAN) if n not in DROP and n not in STALL and n not in DISCONNECTED]
    dup = list(DUPLICATED) if counter else []
    late = [REVERSED[1], REVERSED[0]] if counter else []                       # 7001 and 7000 arrive after 7002
    raw_rows = len(arrived) + len(dup)
    present = set(arrived) - set(late)
    gaps = []
    t = lambda n: tick_time(n, base)                                            # noqa: E731
    gaps.append(("seq_gap" if counter else "time_gap", t(DROP[0] - 1), t(DROP[-1] + 1), len(DROP)))
    gaps.append(("stall", t(STALL[0] - 1), t(STALL[-1] + 1), len(STALL)))
    if counter:
        gaps.append(("seq_gap", t(REVERSED[0] - 1), t(REVERSED[0]), 2))         # 7002 arrives at the tick of 7000: two numbers are skipped for now
    gaps.append(("disconnect", t(DISCONNECTED[0] - 1), t(DISCONNECTED[-1] + 1), len(DISCONNECTED)))
    return {"raw_rows": raw_rows, "duplicates": len(dup), "late": len(late), "nonfinite_cells": len(NONFINITE_AT), "repaired": 0, "present": present, "gaps": gaps,
            "export_rows": len(present) + len(gaps), "missing_total": sum(g[3] for g in gaps)}


# ---------------------------------------------------------------------------------------------------------------------------------
# jitter
# ---------------------------------------------------------------------------------------------------------------------------------
def jitter_arrivals(seed, n, period=PERIOD, fraction=0.2, base=START):
    """n arrival times at base + k x period, each moved by a whole number of nanoseconds drawn evenly from -fraction..+fraction of the period (seeded)."""
    rng = random.Random(seed)
    span = int(period * fraction)
    return [base + k * period + rng.randint(-span, span) for k in range(1, n + 1)]


# ---------------------------------------------------------------------------------------------------------------------------------
# arithmetic of batches (the repaired counts)
# ---------------------------------------------------------------------------------------------------------------------------------
def batch_sizes(total, size):
    """Sizes of batches of `size` that carry `total` readings (the last one smaller)."""
    out = [size] * (total // size)
    if total % size:
        out.append(total % size)
    return out


def repaired_in_batches(sizes):
    """Rows that are not stamped with the arrival time of their batch itself when the rate is known (all but the last of a batch): the sum of size - 1."""
    return sum(s - 1 for s in sizes)


def quantised_stamps_repaired(total, period=PERIOD, tick=TICK, first=1, base=START):
    """For readings k = first .. first+total-1 at base + k x period stamped with a clock that steps every `tick`: how many are not the first of their stamp (those are the ones
    the repair has to move up)."""
    stamps = [quantised(base + k * period, tick) for k in range(first, first + total)]
    return total - len(set(stamps))


# ---------------------------------------------------------------------------------------------------------------------------------
# the device clock: truth for the sliding minimum
# ---------------------------------------------------------------------------------------------------------------------------------
def device_readings(seed, n, *, offset_ns=5_000_000_000_000, latency_ns=20_000_000, jitter_ns=30_000_000, drift_ppm=0.0, period=PERIOD, base=START):
    """n readings of a device with its own clock: device time d_k = k x period (the device clock's own count, from 0), the true PC time of the reading
    u_k = base + (d_k) x (1 - drift) - offset (so that arrival - device is offset + delay) and the arrival time = u_k + latency + a delay drawn evenly from 0..jitter.
    Returns [(device_ns, arrival_ns, true_time_ns, delay_ns)]. The device's clock is the reference: with drift_ppm the PC's time of a device instant moves away by that many parts per million."""
    rng = random.Random(seed)
    out = []
    for k in range(1, n + 1):
        d = k * period + offset_ns
        true = base + int(round(k * period * (1 - drift_ppm * 1e-6)))
        delay = latency_ns + rng.randint(0, jitter_ns)
        out.append((d, true + delay, true, delay))
    return out


def sliding_min(values, window):
    """The minimum of the last `window` values at every place (a plain loop)."""
    return [min(values[max(0, i - window + 1): i + 1]) for i in range(len(values))]


# ---------------------------------------------------------------------------------------------------------------------------------
# the network guard
# ---------------------------------------------------------------------------------------------------------------------------------
def _v4(a, b, c, d):
    return (a << 24) | (b << 16) | (c << 8) | d


ALLOWED_V4 = [(_v4(127, 0, 0, 0), _v4(127, 255, 255, 255)), (_v4(10, 0, 0, 0), _v4(10, 255, 255, 255)), (_v4(172, 16, 0, 0), _v4(172, 31, 255, 255)),
              (_v4(192, 168, 0, 0), _v4(192, 168, 255, 255)), (_v4(169, 254, 0, 0), _v4(169, 254, 255, 255))]
ALLOWED_V6 = [(1, 1),                                                          # ::1
              (0xFE80 << 112, (0xFEBF << 112) | ((1 << 112) - 1)),             # fe80::/10
              (0xFC00 << 112, (0xFDFF << 112) | ((1 << 112) - 1))]             # fc00::/7


def address_allowed(text):
    """True when the address written in `text` (read with the C library, not with `ipaddress`) lies in the allowed ranges; an IPv4 address inside an IPv6 one is judged as the
    IPv4 address. False for anything that is not an address."""
    try:
        raw = socket.inet_pton(socket.AF_INET, text)
        n = int.from_bytes(raw, "big")
        return any(lo <= n <= hi for lo, hi in ALLOWED_V4)
    except (OSError, ValueError):
        pass
    try:
        raw = socket.inet_pton(socket.AF_INET6, text)
    except (OSError, ValueError):
        return False
    if raw[:10] == bytes(10) and raw[10:12] == b"\xff\xff":                       # ::ffff:a.b.c.d
        n = int.from_bytes(raw[12:], "big")
        return any(lo <= n <= hi for lo, hi in ALLOWED_V4)
    n = int.from_bytes(raw, "big")
    return any(lo <= n <= hi for lo, hi in ALLOWED_V6)


def v4_text(n):
    return ".".join(str(n >> s & 255) for s in (24, 16, 8, 0))


def boundary_addresses(seed=1, extra=300):
    """Every edge of the allowed IPv4 ranges (the address before the first, the first, the last, the one after), a seeded random list, and some IPv6 forms."""
    out = []
    for lo, hi in ALLOWED_V4:
        out += [v4_text(lo - 1), v4_text(lo), v4_text(hi), v4_text(hi + 1)]
    rng = random.Random(seed)
    for _ in range(extra):
        out.append(v4_text(rng.getrandbits(32)))
    for _ in range(extra // 3):
        lo, hi = rng.choice(ALLOWED_V4)
        out.append(v4_text(rng.randint(lo, hi)))
    out += ["::1", "::2", "::", "fe80::1", "fe7f::1", "febf::1", "fec0::1", "fc00::1", "fd00::1", "fdff::1", "fe00::1", "2001:db8::1", "2001:4860:4860::8888",
            "::ffff:10.1.2.3", "::ffff:8.8.8.8", "::ffff:127.0.0.1", "::ffff:172.32.0.1", "64:ff9b::a00:1", "2002:a00:1::", "::10.0.0.1"]
    for _ in range(extra // 3):
        out.append(":".join(f"{rng.getrandbits(16):x}" for _ in range(8)))
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# the ring buffer
# ---------------------------------------------------------------------------------------------------------------------------------
def ring_expected(total, capacity, cursor, max_items=None):
    """What a reader at `cursor` sees of a ring that has taken `total` items (0 .. total-1) with room for `capacity`: (seq0, [the sequence numbers it gets], next,
    dropped_before, reset)."""
    kept = list(range(max(0, total - capacity), total))
    if cursor > total:
        got = kept[:max_items] if max_items is not None else kept
        return (kept[0] if kept else total, got, (kept[0] if kept else total) + len(got), 0, True)
    first = max(cursor, kept[0] if kept else total)
    got = [s for s in kept if s >= first]
    if max_items is not None:
        got = got[:max_items]
    return first, got, first + len(got), first - cursor, False


# ---------------------------------------------------------------------------------------------------------------------------------
# parts of a session
# ---------------------------------------------------------------------------------------------------------------------------------
def most_rows_in_part(n_channels, row_bytes, header_bytes, max_rows, max_cells, max_bytes):
    """The largest r with r <= max_rows, r x n_channels <= max_cells and header_bytes + r x row_bytes <= max_bytes, found by bisection on the three conditions (0 if none)."""
    ok = lambda r: r <= max_rows and r * n_channels <= max_cells and header_bytes + r * row_bytes <= max_bytes      # noqa: E731
    lo, hi = 0, max(max_rows, max_cells, max_bytes) + 1
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if ok(mid):
            lo = mid
        else:
            hi = mid
    return lo if ok(lo) else 0


def csv_text(header, rows, newline="\r\n"):
    """A signals file as text: the header cells and the rows [(t_ns, values or None)], values as repr of the float, None as an empty cell; a gap row (None) has only the time."""
    lines = [",".join(header)]
    for t, values in rows:
        cells = [str(t)] + ([""] * (len(header) - 1) if values is None else ["" if v is None else repr(float(v)) for v in values])
        lines.append(",".join(cells))
    return newline.join(lines) + newline


# ---------------------------------------------------------------------------------------------------------------------------------
# made-up waves
# ---------------------------------------------------------------------------------------------------------------------------------
def sine_at(n, frequency, rate, amplitude=1.0, offset=0.0):
    return offset + amplitude * math.sin(2 * math.pi * (n / rate) * frequency)


def ramp_at(n, frequency, rate, amplitude=1.0, offset=0.0):
    t = n / rate
    frac = t * frequency - math.floor(t * frequency)
    return offset + amplitude * (2 * frac - 1)


def square_at(n, frequency, rate, amplitude=1.0, offset=0.0):
    t = n / rate
    frac = t * frequency - math.floor(t * frequency)
    return offset + (amplitude if frac < 0.5 else -amplitude)
