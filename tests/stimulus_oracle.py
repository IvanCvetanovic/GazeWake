"""INDEPENDENT oracles for gazewake/stimulus.py. Imports nothing from gazewake and shares no helper with it; every rule is written the long way round from the plain
sentence of the specification, so that a mistake in the module is not repeated here:

  * the seeded shuffle: the 32-bit generator is written as JavaScript does it (signed 32-bit integers, Math.imul, the unsigned shift) and the shuffle is written
    as a loop that picks the index with exact fractions, not with a shift. (tests/test_stimulus.py also pins permutations that came out of real JavaScript
    under node, which neither this file nor the module computed.)
  * the simulated clocks: a PC whose browser clock runs fast by `drift_ppm`, whose wall clock is `pc_offset_ms` ahead of the eye tracker's, a presenter whose
    callbacks fall on a refresh grid, and a scene camera whose frames fall on a grid of their own. The module is judged against the TRUE times it never sees. The log
    it writes is in the presenter's own wire format (records "clock", "on", "off").
  * a corpus of studies, seeded, for the differential test against the presenter's validateStudy.
  * a few small readings: the midpoint of two frame stamps, the ISO text of a nanosecond count, the spreadsheet guard.

Used by tests/test_stimulus.py only. Standard library only; seeded randomness only.
"""
import copy
import datetime as dt
import random
from fractions import Fraction
from types import SimpleNamespace

NS = 10 ** 9


# ---------------------------------------------------------------------------------------------------------------------------------
# the generator, as JavaScript computes it
# ---------------------------------------------------------------------------------------------------------------------------------
def to_int32(x):
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x >= 0x80000000 else x


def imul(a, b):
    return to_int32(to_int32(a) * to_int32(b))


def urshift(x, n):
    return (x & 0xFFFFFFFF) >> n


class JsMulberry32:
    """function mulberry32(a) { return function() { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return (t ^ t >>> 14) >>> 0; } }"""

    def __init__(self, seed):
        self.a = to_int32(seed)

    def next(self):
        self.a = to_int32(self.a + 0x6D2B79F5)
        a = self.a
        t = imul(a ^ urshift(a, 15), 1 | a)
        t = to_int32(to_int32(t + imul(t ^ urshift(t, 7), 61 | t)) ^ t)
        return urshift(t ^ urshift(t, 14), 0)


def shuffle_reference(sequence, rng):
    """The descending Fisher-Yates shuffle with the partner chosen as floor(r / 2^32 * (i + 1)) in exact fractions (no shift, no integer trick)."""
    items = list(sequence)
    i = len(items) - 1
    while i >= 1:                                   # the last place first, then the one before it ...
        partner = int(Fraction(rng.next(), 2 ** 32) * (i + 1))
        items[i], items[partner] = items[partner], items[i]
        i -= 1
    return items


def order_reference(groups, order, seed):
    """`groups`: the group name of every item, in list order. -> the indexes in the order they are shown, by the rule written in the specification."""
    rng = JsMulberry32(seed)
    if order == "fixed":
        return list(range(len(groups)))
    if order == "shuffle":
        return shuffle_reference(range(len(groups)), rng)
    seen = []
    for g in groups:
        if g not in seen:
            seen.append(g)
    out = []
    for g in seen:
        out += shuffle_reference([i for i, name in enumerate(groups) if name == g], rng)
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# small readings
# ---------------------------------------------------------------------------------------------------------------------------------
def median_reference(values):
    ordered = sorted(Fraction(str(v)) for v in values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def midpoint_reference(a, b):
    return (Fraction(str(a)) + Fraction(str(b))) / 2


def iso_reference(ns, digits=9):
    """The UTC time of a nanosecond count, written by datetime for the seconds and by the remainder for the fraction."""
    seconds, rest = divmod(ns, NS)
    stamp = dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
    text = stamp.strftime("%Y-%m-%dT%H:%M:%S")
    return text + ("." + str(rest).rjust(9, "0")[:digits] if digits else "") + "Z"


def guard_reference(text):
    return "'" + text if text and text[0] in "=+-@\t\r" else text


# ---------------------------------------------------------------------------------------------------------------------------------
# records in the presenter's wire format
# ---------------------------------------------------------------------------------------------------------------------------------
def r_on(step, id_, kind, frame, raf, *, dom=None, wall=None, planned=None, until=None):
    rec = {"type": "on", "step": step, "id": id_, "kind": kind, "frame_no": frame, "raf_perf_ms": raf, "dom_perf_ms": dom, "dom_wall_ns": wall, "planned_frames": planned}
    if until is not None:
        rec["until"] = until
    return rec


def r_off(step, id_, frame, raf, *, dom=None, wall=None, nxt=None, planned=None, actual=None, dur=None, action="timeout", flags=(), **more):
    rec = {"type": "off", "step": step, "id": id_, "frame_no": frame, "raf_perf_ms": raf, "dom_perf_ms": dom, "dom_wall_ns": wall, "next_raf_perf_ms": nxt, "planned_frames": planned,
           "actual_frames": actual, "actual_duration_ms": dur, "action": action, "flags": list(flags)}
    rec.update(more)
    return rec


def r_clock(perf, wall, step_ms=None):
    return {"type": "clock", "read_perf_ms": perf, "read_wall_ns": wall, "step_ms": step_ms}


# ---------------------------------------------------------------------------------------------------------------------------------
# a presenter run on a PC whose clocks are known, and the recording that goes with it
# ---------------------------------------------------------------------------------------------------------------------------------
def simulate(*, pc_offset_ms=37.5, drift_ppm=10.0, n_items=31, spacing_ms=60_000, item_ms=1000, scene_interval_ms=Fraction(1000, 30), refresh_ms=Fraction(1000, 60),
             seed=7, lead_ms=20_000, pair_every_ms=60_000, start_ns=1_700_000_000 * NS):
    """-> SimpleNamespace with
         run          the log the presenter would have written ({"header", "events"}), all times on the PC's browser clock
         frames_ms    the scene-video frame stamps, in recording milliseconds (None for a camera so fast that the list would be huge: see stamp())
         start_ns     the recording's start; duration_ms its length
         truth        {"flash": {"start": tau, "end": tau}, "events": [(onset tau, offset tau)]}: the TRUE recording time of each moment, as Fractions
         d            the drift of the browser clock (0.00001 for 10 ppm)
         interval_ms  the scene camera's frame interval (the noise of an anchor is at most half of it)
         pair_taus    the true recording times of the clock readings
    The browser clock: perf(tau) = (1 + d) * (tau - page_load). The PC's wall clock: the eye tracker's UTC plus pc_offset_ms. Callbacks fall on the refresh grid
    (a change planned for tau happens at the next grid point); the scene camera's frames fall on a grid of their own with a seeded phase, and the person marks the
    first frame in which the screen is bright (a frame stamped at or after the flash)."""
    rng = random.Random(seed)
    d = Fraction(str(drift_ppm)) / 10 ** 6
    refresh = Fraction(refresh_ms)
    interval = Fraction(scene_interval_ms)
    page_load = Fraction(lead_ms) - 5000

    def perf(tau):
        return float(round((1 + d) * (Fraction(tau) - page_load), 6))

    def grid(tau):
        return -((-Fraction(tau)) // refresh) * refresh               # the next callback at or after tau

    flash_start = grid(lead_ms)
    events = [r_on(1, "FLASH_START", "flash", 10, perf(flash_start), planned=4), r_off(1, "FLASH_START", 14, perf(flash_start + 4 * refresh), planned=4, actual=4)]
    taus, tau, frame, step = [], Fraction(lead_ms) + 2000, 100, 3
    for k in range(n_items):
        on = grid(tau + Fraction(rng.randrange(0, 5000), 1000))
        off = grid(on + item_ms)
        taus.append((on, off))
        sid = f"S{k + 1:03d}"
        events.append(r_on(step, sid, "colour", frame, perf(on), planned=60))
        events.append(r_off(step, sid, frame + 60, perf(off), planned=60, actual=60))
        frame += 120
        step += 2
        tau += spacing_ms
    flash_end = grid(taus[-1][1] + 2000)
    events.append(r_on(step, "FLASH_END", "flash", 90000, perf(flash_end), planned=4))
    events.append(r_off(step, "FLASH_END", 90004, perf(flash_end + 4 * refresh), planned=4, actual=4))
    pair_taus, t = [], page_load + 1000
    while t <= flash_end + 1000:
        pair_taus.append(t)
        t += pair_every_ms
    duration = int(flash_end) + 10_000
    clocks = [r_clock(perf(t), str(start_ns + round((t + Fraction(str(pc_offset_ms))) * 10 ** 6))) for t in pair_taus]
    events = clocks[:1] + events + clocks[1:] + [{"type": "end", "outcome": "complete", "ended_perf_ms": perf(flash_end + 1000)}]
    study = {"version": 1, "title": "Simulated", "order": "fixed", "seed": 1, "blank_ms": 500, "fixation_ms": 0, "flash": True,
             "items": [{"id": f"S{k + 1:03d}", "kind": "colour", "colour": "#808080", "duration_ms": item_ms} for k in range(n_items)]}
    header = {"format": 1, "wording": "callbacks logged, gaps flagged", "study": study, "label": "sim",
              "display": {"refresh_interval_ms": float(round(refresh, 3)), "window_width_px": 1280, "window_height_px": 720, "device_pixel_ratio": 1, "fullscreen": True,
                          "browser": "simulated"}}
    phase = Fraction(rng.randrange(0, 1000), 1000) * interval
    n_frames = int((duration - phase) / interval) + 1
    frames = [phase + j * interval for j in range(n_frames)] if n_frames <= 100_000 else None        # a 1 kHz camera has 1.8 million frames: only the two around a flash are needed
    return SimpleNamespace(run={"header": header, "events": events}, frames_ms=None if frames is None else [float(round(f, 6)) for f in frames], phase=phase, start_ns=start_ns,
                           duration_ms=duration, truth={"flash": {"start": flash_start, "end": flash_end}, "events": taus}, d=d, interval_ms=interval, pair_taus=pair_taus,
                           pc_offset_ms=Fraction(str(pc_offset_ms)))


def marked_frame(sim, which):
    """The index of the first scene-video frame stamped at or after the true time of the flash: what a person who looks for the first bright frame marks."""
    flash = sim.truth["flash"][which]
    j = -((-(flash - sim.phase)) // sim.interval_ms)                 # the next frame at or after the flash
    return int(max(j, 1))


def stamp(sim, j):
    return float(round(sim.phase + j * sim.interval_ms, 6))


# ---------------------------------------------------------------------------------------------------------------------------------
# a corpus of studies for the differential test against the presenter's validateStudy (JSON-safe values only: no NaN, no lone surrogate)
# ---------------------------------------------------------------------------------------------------------------------------------
def base_studies():
    return [
        {"version": 1, "title": "A", "order": "fixed", "items": [{"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 100}]},
        {"version": 1, "title": " padded title\t", "order": "shuffle", "seed": 7, "blank_ms": 100, "fixation_ms": 200, "flash": False,
         "items": [{"id": "A-1", "kind": "colour", "colour": "#ABCDEF", "duration_ms": 16, "group": "g", "interval_ms": 0},
                   {"id": "b.2", "kind": "image", "file": "pic one.png", "until": "key"},
                   {"id": "c_3", "kind": "video", "file": "clip.mp4"}]},
        {"title": "B", "order": "blocks", "seed": 4294967295, "items": [{"id": "x", "kind": "video", "file": "v.mp4", "until": "end", "group": "q"},
                                                                       {"id": "y", "kind": "text", "text": "a\nb\tc", "until": "key"}]},
    ]


_TOP_KEYS = ["version", "title", "order", "seed", "blank_ms", "fixation_ms", "flash", "items", "extra"]
_ITEM_KEYS = ["id", "kind", "text", "colour", "file", "duration_ms", "until", "group", "interval_ms", "extra"]
_JUNK = [None, True, False, 0, 1, -1, 5, 15, 16, 17, 100, 599999, 600000, 600001, 60000, 60001, 5000, 5001, 4294967295, 4294967296, 1.5, 16.0, 16.5, 1000.0, 1e3, 2 ** 53, "", " ", "x",
         "S1", "a b", "-", ".", "..", "-a", "a.", " a", "a ", "a/b", "a\\b", "C:x", "a*b", "a?b", "a<b", 'a"b', "a|b", "a:b", "a\tb", "a\nb", "a\rb", "a\x00b", "a\x7fb", "a\x85b",
         "a\u2028b", "a\u00a0", "\ufeffa", "\u3000", "\U0001F600" * 30, "\U0001F600" * 50, "#fff", "#FFFFFF", "#12345g", "#1234567", "red", "text", "colour", "image", "video", "flash", "key",
         "end", "fixed", "shuffle", "blocks", "random", "N" * 39, "N" * 40, "N" * 41, "n" * 79, "n" * 80, "n" * 81, "t" * 499, "t" * 500, "t" * 501, "f" * 119, "f" * 120, "f" * 121,
         [], [1], [{}], {}, {"a": 1}, "\u00e9\u00e8", "\u4e2d\u6587"]


def study_corpus(seed=2026, n=400):
    """n studies: a valid base with up to three seeded changes (a field set to a strange value, a field removed, an item copied)."""
    rng = random.Random(seed)
    bases = base_studies()
    out = []
    for i in range(n):
        study = copy.deepcopy(bases[i % len(bases)])
        for _ in range(rng.randint(0, 3)):
            action = rng.random()
            items = study.get("items")
            if action < 0.3:
                study[rng.choice(_TOP_KEYS)] = copy.deepcopy(rng.choice(_JUNK))
            elif action < 0.7 and isinstance(items, list) and items and isinstance(items[0], dict):
                item = rng.choice(items)
                if isinstance(item, dict):
                    item[rng.choice(_ITEM_KEYS)] = copy.deepcopy(rng.choice(_JUNK))
            elif action < 0.8:
                study.pop(rng.choice(_TOP_KEYS), None)
            elif action < 0.9 and isinstance(items, list) and items and isinstance(items[0], dict):
                rng.choice(items).pop(rng.choice(_ITEM_KEYS), None)
            elif isinstance(items, list) and items:
                items.append(copy.deepcopy(rng.choice(items)))
        out.append(study)
    return out
