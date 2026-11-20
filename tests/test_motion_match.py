"""Tests for gazewake/motion_match.py, the clap search part 2 (movement detector and match). Run:  python -I -B -X utf8 tests/test_motion_match.py

EVERYTHING HERE IS MADE UP. The movement files are made by THIS file (seeded noise, an arm swing at 1.8 Hz, spikes at planted samples); no real movement file of a second
device exists for this program yet, and the tests say nothing about one. The expectations are hand-worked numbers (the clock times of the worked example in the Clap section of docs/USER_GUIDE.md, a
z of exactly 50, a median that differs from the mean) or the PLANTED truth of a generator written here; nothing is taken from the module under test, and the rules of the
confidence are written out again in tests/contract_motion_match.py. The central checks are also run against mutated copies of the module (a sign flipped, the median made
a mean, a floor removed ...), and every one of those copies must FAIL a check: a check that cannot fail proves nothing.

What is covered: the sign (+19.0 s, a negative shift, the +-180 s boundary and one just beyond it), accelerometers at 25, 32 and 50 Hz with uneven spacing, NaN gaps and
pauses in the times, a flat constant track and a track quantised to 1/64 g (finite answers, no event out of a flicker), the typical-change floor and the capped z, the
median of the pairs against the mean, the spread rule, the rival rule, the coincidence rule, a single pair never 'clear', the one-hour limit, the 8 Hz limit, the request
checks, the choice of signals, the wording of every sentence, a run time bound for two hours of 50 Hz data, and 300 seeded scenarios in which 'clear' must mean 'within
the tolerance of the planted truth' (with decoys, clutter, missed claps, no true claps at all and a truth beyond the search).
"""
import array
import math
import random
import statistics
import sys
import time
import types
import unittest
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_motion_match as cm  # noqa: E402
from gazewake import motion_match as mm  # noqa: E402


# =====================================================================================================================
# the made-up movement files (nothing here uses the module under test)
# =====================================================================================================================
@dataclass
class Trk:
    id: str
    label: str
    unit: str
    kind: str
    t_ms: array.array
    v: array.array
    source: str = "imported: motion"


def build(rate, seconds, seed, *, spikes=(), shape=(1.0, -0.6, 0.3), jitter=0.0, nan_gaps=(), time_gaps=(), quant=None, noise=0.03, swing=0.5, flat=False, names=("x", "y", "z"), kind="line"):
    """-> (tracks, event_times_ms). A 3-axis accelerometer in g: gravity on z, an arm swing of 1.8 Hz, seeded noise, and at every (second, amplitude) of `spikes` a burst on x at
    the nearest sample (shape: the burst's samples as multiples of the amplitude; the default is a damped oscillation). event_times_ms: the time of the sample that shows the
    STRONGEST JUMP of each burst (the second sample for the default shape: jumps of 1, 1.6, 0.9 and 0.3 times the amplitude), which is where a detector must put the event. jitter: the times are moved by up to that fraction of a period (uneven spacing). nan_gaps:
    [(from_s, to_s)] where all values are NaN. time_gaps: [(at_s, length_s)] where the clock jumps forward (a pause in the recording). quant: values rounded to that step."""
    rnd = random.Random(seed)
    period = 1000.0 / rate
    n = int(rate * seconds)
    t = [i * period + (rnd.uniform(-jitter, jitter) * period if jitter else 0.0) for i in range(n)]
    t.sort()
    for at_s, length_s in time_gaps:
        t = [x + (length_s * 1000.0 if x >= at_s * 1000.0 else 0.0) for x in t]
    cols = []
    for ax in range(3):
        base = 1.0 if ax == 2 else 0.0
        if flat:
            cols.append([base] * n)
        else:
            cols.append([base + swing * math.sin(2 * math.pi * 1.8 * t[i] / 1000.0 + ax) + rnd.gauss(0.0, noise) for i in range(n)])
    where = []
    for sec, amp in spikes:
        s = min(range(n), key=lambda i: abs(t[i] - sec * 1000.0))
        where.append(s)
        for k, f in enumerate(shape):
            if s + k < n:
                cols[0][s + k] += amp * f
    for a, b in nan_gaps:
        for i in range(n):
            if a <= t[i] / 1000.0 < b:
                for c in cols:
                    c[i] = math.nan
    if quant:
        cols = [[round(x / quant) * quant if x == x else x for x in c] for c in cols]
    ta = array.array("d", t)
    jumps = [abs(shape[0])] + [abs(shape[k] - shape[k - 1]) for k in range(1, len(shape))] + [abs(shape[-1])]
    lead = jumps.index(max(jumps))
    return [Trk(f"sig_motion_acc_{a}", f"acc {a} [g]", "g", kind, ta, array.array("d", c)) for a, c in zip(names, cols)], [t[min(s + lead, n - 1)] for s in where]


def sounds_at(times_ms, shift_s, over_db=30.0):
    return [(t + shift_s * 1000.0, over_db) for t in times_ms]


def tau(rate):
    return max(0.15, 3.0 / rate)


def clock_ms(text: str) -> float:
    h, m, s = text.split(":")
    return ((int(h) * 60 + int(m)) * 60 + float(s)) * 1000.0


CLAPS = [(100.0, 3.0), (101.7, 3.0), (103.0, 3.0)]            # three claps with uneven gaps (1.7 s, then 1.3 s)


def route_like(answer: dict, source="imported: motion", current=0.0) -> dict:
    """The fields the route adds, so that the contract validator can judge a pure answer."""
    return {"version": 1, "source": source, "label": 'Imported file "motion"', "current_shift_s": current, "alignment_revision": 0, **answer}


# =====================================================================================================================
# the central checks: each takes the module (the real one, or a mutated copy) and raises AssertionError
# =====================================================================================================================
def c_sign_d7(m):
    """The worked example in the Clap section of docs/USER_GUIDE.md: the clap is at 10:04:31 on the video and at 10:04:12 on the device -> +19 s (the device is 19 s behind; its data move LATER)."""
    start = clock_ms("10:00:00")                                       # the recording starts at 10:00:00 on both clocks
    device = [clock_ms("10:04:12") - start, clock_ms("10:04:13.7") - start, clock_ms("10:04:15") - start]
    video = [clock_ms("10:04:31") - start, clock_ms("10:04:32.7") - start, clock_ms("10:04:34") - start]
    tracks, events = build(32, 300, 1, spikes=[(device[0] / 1000, 3.0), (device[1] / 1000, 3.0), (device[2] / 1000, 3.0)])
    r = m.analyse(tracks, [(v, 30.0) for v in video])
    assert r["status"] == "suggestion" and r["shift_s"] is not None, r
    assert abs(r["shift_s"] - 19.0) <= tau(32), f"shift {r['shift_s']} for the D.7 numbers (expected +19.0)"
    assert r["confidence"] == "clear", r["confidence_reason"]


def c_negative(m):
    tracks, events = build(25, 300, 2, spikes=CLAPS)
    r = m.analyse(tracks, sounds_at(events, -42.5))
    assert r["shift_s"] is not None and abs(r["shift_s"] + 42.5) <= tau(25), r["shift_s"]


def c_median_not_mean(m):
    """Pairs whose shifts are 19.0, 19.0 and 19.1 s: the median is 19.0, the mean 19.0333 (which would be written 19.03)."""
    tracks, events = build(50, 300, 3, spikes=[(100.0, 3.0), (101.7, 3.0), (103.0, 3.0)], jitter=0.0)
    sounds = [(events[0] + 19000.0, 30.0), (events[1] + 19000.0, 30.0), (events[2] + 19100.0, 30.0)]
    r = m.analyse(tracks, sounds)
    assert r["shift_s"] == 19.0, f"the shift of three pairs at 19.0, 19.0 and 19.1 s must be their median, 19.0; got {r['shift_s']}"
    assert abs(r["spread_s"] - 0.1) < 1e-9, r["spread_s"]


def c_floor(m):
    """A quiet track quantised to 1/64 g flickers by one step now and then: that is no movement."""
    tracks, _ = build(32, 200, 4, spikes=[], quant=1 / 64, noise=0.004, swing=0.0)
    cols = [t.v for t in tracks]
    scan = m.motion_events(tracks[0].t_ms, cols, 0.0, 200000.0, 31.25)
    assert scan.events == [], f"{len(scan.events)} events out of a one-step flicker"
    assert scan.step > 0.0


def c_cap(m):
    """The same quiet quantised track with one 3 g spike: z = 3 / (1/64) = 192, capped at 100."""
    tracks, events = build(32, 200, 4, spikes=[(100.0, 3.0)], quant=1 / 64, noise=0.004, swing=0.0)
    scan = m.motion_events(tracks[0].t_ms, [t.v for t in tracks], 0.0, 200000.0, 31.25)
    assert len(scan.events) == 1, scan.events
    assert scan.events[0][1] == 100.0, f"z is capped at 100, got {scan.events[0][1]}"


def c_gap_is_not_a_jump(m):
    """A level that differs across a stretch of NaN, and across a pause in the clock, is not a jump."""
    tracks, _ = build(32, 120, 5, spikes=[], nan_gaps=[(60.0, 70.0)], noise=0.02, swing=0.0)
    for t in tracks:                                          # a different level after the NaN gap: gravity moved by 1 g
        for i in range(len(t.t_ms)):
            if t.t_ms[i] / 1000.0 >= 70.0 and t is tracks[2]:
                t.v[i] += 1.0
    scan = m.motion_events(tracks[0].t_ms, [t.v for t in tracks], 0.0, 120000.0, 31.25)
    assert scan.events == [], f"an event out of a NaN gap with another level behind it: {scan.events}"
    paused, _ = build(32, 120, 5, spikes=[], time_gaps=[(60.0, 30.0)], noise=0.02, swing=0.0)
    for i in range(len(paused[2].t_ms)):
        if paused[2].t_ms[i] / 1000.0 >= 60.0:
            paused[2].v[i] += 1.0
    scan = m.motion_events(paused[0].t_ms, [t.v for t in paused], 0.0, 160000.0, 31.25)
    assert scan.events == [], f"an event out of a pause in the clock with another level behind it: {scan.events}"


def c_one_hour(m):
    """Pairs at 3600.0, 3600.1 and 3600.1 s: the first is inside a search of 3600 s, the others are matched to it (within the tolerance), so the median is 3600.1 s. A shift above
    one hour is never proposed."""
    tracks, events = build(32, 400, 6, spikes=CLAPS)
    sounds = [(events[0] + 3600000.0, 30.0), (events[1] + 3600100.0, 30.0), (events[2] + 3600100.0, 30.0)]
    r = m.analyse(tracks, sounds, search_s=3600.0)
    assert r["status"] == "none" and r["shift_s"] is None, f"a shift of 3600.1 s was proposed: {r['shift_s']}"
    r2 = m.analyse(tracks, sounds_at(events, 3599.0), search_s=3600.0)
    assert r2["shift_s"] is not None and abs(r2["shift_s"] - 3599.0) <= tau(32), r2["shift_s"]


def c_single_pair(m):
    tracks, events = build(32, 300, 7, spikes=[(100.0, 3.0)])
    r = m.analyse(tracks, sounds_at(events, 19.0))
    assert r["status"] == "suggestion" and abs(r["shift_s"] - 19.0) <= tau(32), r
    assert r["confidence"] == "unclear", "one sound and one movement can always be a coincidence: never 'clear'"


def c_spread(m):
    """Three pairs whose shifts are 19.00, 19.14 and 18.86 s are all within a tolerance (0.15 s) of the first, but 0.28 s apart from each other."""
    tracks, events = build(32, 300, 8, spikes=CLAPS)
    sounds = [(events[0] + 19000.0, 30.0), (events[1] + 19140.0, 30.0), (events[2] + 18860.0, 30.0)]
    r = m.analyse(tracks, sounds)
    assert r["status"] == "suggestion" and len(r["matched"]) == 3, r
    assert abs(r["spread_s"] - 0.28) < 1e-9, r["spread_s"]
    assert r["confidence"] == "unclear", "pairs that disagree by more than the tolerance must not be 'clear'"


_BUILT = {}


def built_once(*args, **kw):
    """build() with a memory, for the long files that the checks (and their mutated copies) ask for again and again. The result must not be changed by the caller."""
    key = repr((args, sorted(kw.items())))
    if key not in _BUILT:
        _BUILT[key] = build(*args, **kw)
    return _BUILT[key]


def c_rival(m):
    """A pair of sounds 1.7 s apart fits two pairs of movements 1.7 s apart (40 s apart from each other): two shifts fit equally well. (A file of an hour and a search of 3000 s,
    so that the chance of a coincidence is small and it is the rival that decides.)"""
    tracks, events = built_once(32, 3600, 9, spikes=[(1000.0, 3.0), (1001.7, 3.0), (1040.0, 3.0), (1041.7, 3.0)])
    r = m.analyse(tracks, [(events[0] + 19000.0, 30.0), (events[1] + 19000.0, 30.0)], search_s=3000.0)
    assert r["status"] == "suggestion" and len(r["matched"]) == 2, r
    assert r["alternatives"]["coincidences_expected"] < 0.003, "premise of this check: few movements, so the coincidence rule is not what decides"
    assert r["confidence"] == "unclear", "two shifts fit equally well: the answer cannot be clear"
    assert r["alternatives"]["runner_up_ratio"] is not None and r["alternatives"]["runner_up_ratio"] < 1.5, r["alternatives"]


def c_rival_strength(m):
    """Two pairs of sounds fit two pairs of movements, one pair much weaker (z about 11 instead of 37): with TWO pairs any rival blocks 'clear'; with THREE pairs only a rival that
    scores more than 1/1.5 of the best does."""
    weak = 1.0
    tracks, events = built_once(32, 3600, 9, spikes=[(1000.0, 3.0), (1001.7, 3.0), (1040.0, weak), (1041.7, weak)])
    r = m.analyse(tracks, [(events[0] + 19000.0, 30.0), (events[1] + 19000.0, 30.0)], search_s=3000.0)
    assert r["status"] == "suggestion" and len(r["matched"]) == 2 and abs(r["shift_s"] - 19.0) <= tau(32), r
    ratio = r["alternatives"]["runner_up_ratio"]
    assert ratio is not None and ratio >= 1.5, f"premise: the rival scores clearly less (ratio {ratio})"
    assert r["alternatives"]["coincidences_expected"] < 0.003, "premise: the coincidence rule is not what decides"
    assert r["confidence"] == "unclear", "two pairs fit at two shifts: not clear, however much weaker the second is"
    triple = [(300.0, 3.0), (301.7, 3.0), (303.0, 3.0)]
    for other, want in ((3.0, "unclear"), (weak, "clear")):                      # a second triple of movements at 40 s: as strong, then weaker
        tracks, events = built_once(32, 1500, 9, spikes=triple + [(340.0, other), (341.7, other), (343.0, other)])
        r = m.analyse(tracks, [(e + 19000.0, 30.0) for e in events[:3]], search_s=1000.0)
        assert r["status"] == "suggestion" and len(r["matched"]) == 3 and abs(r["shift_s"] - 19.0) <= tau(32), r
        assert r["alternatives"]["coincidences_expected"] < 0.003, "premise: the coincidence rule is not what decides"
        assert r["confidence"] == want, f"three pairs and a second triple with movements of amplitude {other}: {r['confidence']} ({r['alternatives']})"


def c_coincidence(m):
    """Three true claps in a file with 50 other sharp movements in 300 s: a fit like this turns up by coincidence often, so it is not 'clear'."""
    rnd = random.Random(10)
    clutter = []
    while len(clutter) < 50:
        x = rnd.uniform(10.0, 290.0)
        if all(abs(x - c) > 0.6 for c in clutter + [100.0, 101.7, 103.0]):
            clutter.append(x)
    tracks, events = build(32, 300, 10, spikes=CLAPS + [(c, 3.0) for c in clutter], noise=0.02)
    true = [e for e in events if any(abs(e - c * 1000.0) < 40 for c in (100.0, 101.7, 103.0))]
    assert len(true) == 3
    r = m.analyse(tracks, sounds_at(true, 19.0))
    assert r["status"] == "suggestion" and abs(r["shift_s"] - 19.0) <= tau(32), r["confidence_reason"]
    assert r["alternatives"]["events"] >= 40, r["alternatives"]
    assert r["confidence"] == "unclear", f"clear in a file with {r['alternatives']['events']} movements; {r['alternatives']}"


def burst_scenario(seed, n_events, n_sounds, window, rate=32, seconds=300):
    """(tracks, sounds) of TWO UNRELATED bursts: n_events sharp movements (3 g, at least 0.7 s apart) at random times in a window of `window` seconds somewhere in the file, and
    n_sounds strong sounds in a window of the same length somewhere else. No shift is true, so no answer may be 'clear'. Seeded; written for this file."""
    rnd = random.Random(seed)
    c = rnd.uniform(30.0, seconds - 60.0)
    times = []
    while len(times) < n_events:
        t = c + rnd.uniform(0.0, window)
        if all(abs(t - u) >= 0.7 for u in times):
            times.append(t)
    c2 = rnd.uniform(30.0, seconds - 60.0)
    sounds = [((c2 + rnd.uniform(0.0, window)) * 1000.0, rnd.uniform(24.0, 34.0)) for _ in range(n_sounds)]
    tracks, _events = build(rate, seconds, seed, spikes=[(t, 3.0) for t in sorted(times)], noise=0.02)
    return tracks, sounds


# seeds that the first version of the confidence called 'clear' (found by a scan with the isolation rule taken out): (events, sounds, window s, seed)
BURST_SEEDS = [(8, 8, 10.0, 7), (8, 8, 10.0, 14), (8, 8, 10.0, 15), (8, 8, 10.0, 18), (6, 8, 10.0, 7), (6, 8, 10.0, 36), (6, 8, 10.0, 40), (10, 10, 15.0, 0), (10, 10, 15.0, 49),
               (10, 10, 15.0, 80)]


def c_isolation(m):
    """Two unrelated bursts that happen to line up (4 or 5 of 6 to 10 sounds and movements) are not 'clear': the first version looked at the movements spread over the
    whole search and called about one burst in ten 'clear', with 0.0001 to 0.002 coincidences 'expected'."""
    for n_events, n_sounds, window, seed in BURST_SEEDS:
        tracks, sounds = burst_scenario(seed, n_events, n_sounds, window)
        r = m.analyse(tracks, sounds)
        assert r["status"] == "suggestion" and len(r["matched"]) >= 4, (seed, r["status"], len(r["matched"]))           # premise: there IS a plausible fit to be fooled by
        assert r["alternatives"]["coincidences_expected"] < 0.003, (seed, "premise: the old rule would have said clear", r["alternatives"])
        assert r["confidence"] == "unclear", f"unrelated bursts ({n_events} movements, {n_sounds} sounds, seed {seed}) were called {r['confidence']}: {r['confidence_reason']}"


def c_boundary(m):
    """A pair whose shift is 180 s exactly is inside a search of 180 s even when the floating-point difference of the two times is 180000.00000000003 ms."""
    tracks, events = build(32, 500, 11, spikes=[(150.0, 3.0)])
    t = events[0]
    nudge = None
    for k in range(2000):                                     # a file time for which (t + 180000) - t is above 180000 in floating point: the premise
        cand = t + k * 1e-6
        if (cand + 180000.0) - cand > 180000.0:
            nudge = cand
            break
    assert nudge is not None, "premise: no such time found"
    r = m.analyse(tracks, [(nudge + 180000.0, 30.0)], search_s=180.0)
    assert r["status"] == "suggestion" and abs(r["shift_s"] - 180.0) <= tau(32), "a pair at +180 s is inside a search of 180 s"
    r2 = m.analyse(tracks, [(t + 181000.0, 30.0)], search_s=180.0)
    assert r2["confidence"] != "clear" and (r2["shift_s"] is None or abs(r2["shift_s"] - 181.0) > 0.5), "a pair at +181 s is outside a search of 180 s"


def c_request_limits(m):
    base = {"source": "imported: motion", "sounds": [{"t_ms": 1000.0, "over_db": 30.0}]}
    for extra, code in (({"search_s": 3601}, "search_too_wide"), ({"search_s": 0}, "bad_search"), ({"search_s": float("nan")}, "bad_search")):
        try:
            m.check_request({**base, **extra})
        except m.MatchError as e:
            assert e.code == code, (extra, e.code)
        else:
            raise AssertionError(f"{extra} was accepted")
    assert m.check_request({**base, "search_s": 3600}).search_s == 3600.0


def c_rate_limit(m):
    slow, _ = build(7.5, 300, 12, spikes=[(100.0, 3.0)])                 # 7.5 Hz: too slow
    try:
        m.analyse(slow, [(119000.0, 30.0)])
    except m.MatchError as e:
        assert e.code == "too_slow", e.code
    else:
        raise AssertionError("a file of 7.5 samples a second was accepted")
    ok, events = build(8, 300, 12, spikes=[(100.0, 3.0)], swing=0.1)    # 8 Hz: allowed
    assert m.analyse(ok, sounds_at(events, 19.0))["status"] == "suggestion"


CENTRAL = [c_sign_d7, c_negative, c_median_not_mean, c_floor, c_cap, c_gap_is_not_a_jump, c_one_hour, c_single_pair, c_spread, c_rival, c_rival_strength, c_coincidence, c_isolation,
           c_boundary, c_request_limits, c_rate_limit]

SINGLE_OLD = 'if n < 2:\n        confidence = "unclear"'          # the rule "one pair alone is never clear" (the text occurs once in gazewake/motion_match.py)
SINGLE_NEW = 'if n < 1:\n        confidence = "unclear"'
COINCIDENCE_OLD, COINCIDENCE_NEW = "elif expected >= COINCIDENCE_MAX:", "elif False:"

# (name, [(text in gazewake/motion_match.py, its replacement), ...]) -> a copy of the module that must fail at least one central check
MUTANTS = [
    ("sign flipped", [("d = ts - tm\n", "d = tm - ts\n")]),
    ("mean instead of median", [("fit.shift_ms = _median(shifts)", "fit.shift_ms = sum(shifts) / len(shifts)")]),
    ("no floor under the scale", [("floor = max(FLOOR_STEPS * step, TINY)", "floor = TINY")]),
    ("no cap on z", [("z = min(Z_CAP, max(0.0, z))", "z = max(0.0, z)")]),
    ("a pause in the clock is a jump", [("if not (0.0 < dt <= limit):", "if not (0.0 < dt):")]),
    ("a missing value counts as zero", [("steps = [c[j] - c[j - 1] for c in columns]",
                                         "steps = [(c[j] if c[j] == c[j] else 0.0) - (c[j - 1] if c[j - 1] == c[j - 1] else 0.0) for c in columns]")]),
    ("no one-hour limit on the shift", [("if abs(shift_s) > alignment.MAX_SHIFT_S:", "if False:")]),
    # (a single pair is also stopped by the coincidence rule: the count of coincidences for one pair is the number of hypotheses, at least 1; so BOTH are taken out)
    ("a single pair may be clear", [(SINGLE_OLD, SINGLE_NEW), (COINCIDENCE_OLD, "elif expected >= COINCIDENCE_MAX and n > 1:")]),
    ("no spread rule", [("elif fit.spread_ms > tau_ms:", "elif False:")]),
    ("no rival rule", [("elif ratio is not None and (n == 2 or ratio < RIVAL_RATIO_MIN):", "elif False:")]),
    ("a rival only counts when it scores nearly as well", [("elif ratio is not None and (n == 2 or ratio < RIVAL_RATIO_MIN):", "elif ratio is not None and ratio < RIVAL_RATIO_MIN:")]),
    ("no coincidence rule", [(COINCIDENCE_OLD, COINCIDENCE_NEW)]),
    ("no isolation rule", [("    elif crowd > ISOLATION_MAX_SHARE * n:", "    elif False:")]),
    ("the isolation rule counts nothing around the match", [("    return (sum(1 for j, (t, _) in enumerate(sounds) if j not in used_s and s_lo <= t <= s_hi),\n            sum(1 for j, (t, _) in enumerate(events) if j not in used_e and e_lo <= t <= e_hi))",
                                                              "    return 0, 0")]),
    ("the boundary compares unrounded shifts", [("if abs(round(d)) <= search_ms]", "if abs(d) <= search_ms]")]),
    ("a search wider than an hour is accepted", [("if search > MAX_SEARCH_S:", "if False:")]),
    ("a slow file is accepted", [("if rate is not None and rate < MIN_RATE_HZ:", "if rate is not None and rate < 0.0:")]),
]


# the check(s) that must catch each mutated copy: a copy that fails only some OTHER check is not a proof that the right one works
CAUGHT_BY = {
    "sign flipped": {"c_sign_d7", "c_negative"},
    "mean instead of median": {"c_median_not_mean"},
    "no floor under the scale": {"c_floor"},
    "no cap on z": {"c_cap"},
    "a pause in the clock is a jump": {"c_gap_is_not_a_jump"},
    "a missing value counts as zero": {"c_gap_is_not_a_jump"},
    "no one-hour limit on the shift": {"c_one_hour"},
    "a single pair may be clear": {"c_single_pair"},
    "no spread rule": {"c_spread"},
    "no rival rule": {"c_rival", "c_rival_strength"},
    "a rival only counts when it scores nearly as well": {"c_rival_strength"},
    "no coincidence rule": {"c_coincidence"},
    "no isolation rule": {"c_isolation"},
    "the isolation rule counts nothing around the match": {"c_isolation"},
    "the boundary compares unrounded shifts": {"c_boundary"},
    "a search wider than an hour is accepted": {"c_request_limits"},
    "a slow file is accepted": {"c_rate_limit"},
}


def load_variant(replacements, name="motion_match_variant"):
    """A copy of gazewake/motion_match.py with the text replacements made (each text must occur exactly once), loaded under another name."""
    src = (ROOT / "gazewake" / "motion_match.py").read_text(encoding="utf-8")
    for old, new in replacements:
        assert src.count(old) == 1, f"{old!r} occurs {src.count(old)} times in gazewake/motion_match.py"
        src = src.replace(old, new)
    mod = types.ModuleType(f"gazewake.{name}")
    mod.__package__ = "gazewake"
    mod.__file__ = str(ROOT / "gazewake" / f"{name}.py")
    sys.modules[mod.__name__] = mod                                     # (dataclasses look the module up by name)
    try:
        exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    except BaseException:
        sys.modules.pop(mod.__name__, None)
        raise
    return mod


# =====================================================================================================================
# the tests
# =====================================================================================================================
class Central(unittest.TestCase):
    """The central checks on the real module, one by one, and on every mutated copy (each copy must fail)."""

    def test_central_checks_pass_on_the_real_module(self):
        for check in CENTRAL:
            with self.subTest(check=check.__name__):
                check(mm)

    def test_every_mutated_copy_fails_the_check_that_is_meant_for_it(self):
        self.assertEqual({name for name, _ in MUTANTS}, set(CAUGHT_BY), "every mutant must say which check is meant to catch it")
        for name, replacements in MUTANTS:
            with self.subTest(mutant=name):
                variant = load_variant(replacements)
                try:
                    failed, crashed = [], []
                    for check in CENTRAL:
                        try:
                            check(variant)
                        except AssertionError:
                            failed.append(check.__name__)
                        except Exception as e:                           # a crash is not a failed check: it would hide a mutant that no check can tell apart
                            crashed.append(f"{check.__name__}: {type(e).__name__}")
                    self.assertEqual(crashed, [], f"the mutated copy '{name}' made checks crash instead of fail")
                    self.assertTrue(set(failed) & CAUGHT_BY[name], f"the mutated copy '{name}' was caught by {failed} but not by {sorted(CAUGHT_BY[name])}")
                finally:
                    sys.modules.pop(variant.__name__, None)

    def test_a_copy_with_no_change_passes_all_checks(self):
        variant = load_variant([])                                  # (the loader itself is not what makes the mutants fail)
        try:
            for check in CENTRAL:
                check(variant)
        finally:
            sys.modules.pop(variant.__name__, None)


class Rates(unittest.TestCase):
    def test_the_shift_is_found_at_25_32_and_50_hz_with_uneven_spacing_and_a_quantised_track(self):
        for rate in (25, 32, 50):
            for jitter, quant, nan_gaps in ((0.0, None, ()), (0.3, None, ((20.0, 60.0), (150.0, 160.0))), (0.25, 1 / 64, ((200.0, 230.0),))):
                for sign, shift in (("+", 19.0), ("-", -63.7)):
                    with self.subTest(rate=rate, jitter=jitter, quant=quant, shift=shift):
                        tracks, events = build(rate, 330, 100 + rate, spikes=CLAPS, jitter=jitter, quant=quant, nan_gaps=nan_gaps)
                        r = mm.analyse(tracks, sounds_at(events, shift))
                        self.assertEqual(r["status"], "suggestion")
                        self.assertLessEqual(abs(r["shift_s"] - shift), tau(rate), r["shift_s"])
                        self.assertEqual(r["confidence"], "clear", r["confidence_reason"])
                        self.assertEqual(len(r["matched"]), 3)
                        self.assertAlmostEqual(r["rate_hz"], rate, delta=rate * 0.02 + 0.2)
                        self.assertEqual(contract.assert_ok(cm.check_answer(route_like(r))), None)

    def test_the_resolution_is_the_methods_not_an_error_bar(self):
        # sqrt(block^2 + period^2) rounded up to 0.01 s, block = 110 / 22050 s = 4.989 ms: 25 Hz (40 ms) 0.0403 -> 0.05; 32 Hz (31.25 ms) 0.0316 -> 0.04; 50 Hz (20 ms) 0.0206 -> 0.03
        for rate, want in ((25, 0.05), (32, 0.04), (50, 0.03)):
            tracks, events = build(rate, 300, 5, spikes=CLAPS)
            self.assertEqual(mm.analyse(tracks, sounds_at(events, 19.0))["resolution_s"], want, rate)
        self.assertEqual(mm.resolution_s(40.0), 0.05)
        self.assertEqual(mm.resolution_s(125.0), 0.13)         # 8 Hz: 0.12509 -> 0.13

    def test_the_tolerance_is_at_least_0_15_s_and_three_periods(self):
        self.assertEqual(mm.tolerance_s(20.0), 0.15)
        self.assertEqual(mm.tolerance_s(31.25), 0.15)
        self.assertAlmostEqual(mm.tolerance_s(125.0), 0.375)
        tracks, events = build(8, 300, 2, spikes=CLAPS)
        self.assertAlmostEqual(mm.analyse(tracks, sounds_at(events, 19.0))["tolerance_s"], 0.375)

    def test_rates_are_estimated_from_the_median_gap(self):
        t = array.array("d", [i * 40.0 for i in range(100)])
        self.assertEqual(mm.estimate_rate(t), (25.0, 40.0))
        u = array.array("d", [i * 40.0 + (5.0 if i % 2 else 0.0) for i in range(100)])      # uneven: gaps 45, 35, 45 ...
        rate, period = mm.estimate_rate(u)
        self.assertAlmostEqual(period, 45.0)
        self.assertEqual(mm.estimate_rate(array.array("d", [1.0])), (None, None))
        self.assertEqual(mm.estimate_rate(array.array("d", [1.0, 1.0, 1.0])), (None, None))


class Refusals(unittest.TestCase):
    def test_slow_sources_and_step_tracks_are_refused_in_plain_words(self):
        slow, _ = build(1, 600, 1, spikes=[], kind="line")
        steps, _ = build(0.1, 3000, 1, spikes=[], kind="step")
        for tracks, code in ((slow, "too_slow"), (steps, "too_slow"), ([], "too_slow")):
            with self.assertRaises(mm.MatchError) as ctx:
                mm.analyse(tracks, [(1000.0, 30.0)])
            e = ctx.exception
            self.assertEqual(e.code, code)
            self.assertEqual(contract.check_gate_refusal(400, {"error": e.message, "code": e.code}), [])
            self.assertEqual(cm.check_wording({"error": e.message}), [])

    def test_too_few_values(self):
        tracks, _ = build(32, 1.0, 1, spikes=[])                         # 32 samples: fewer than 64
        with self.assertRaises(mm.MatchError) as ctx:
            mm.analyse(tracks, [(1000.0, 30.0)])
        self.assertEqual(ctx.exception.code, "too_few_values")

    def test_the_request_is_checked(self):
        ok = {"source": "imported: motion", "sounds": [{"t_ms": 1000.0, "over_db": 30.0}]}
        self.assertEqual(mm.check_request(ok).search_s, 180.0)
        self.assertEqual(mm.check_request({**ok, "tracks": ["a", "b"]}).track_ids, ("a", "b"))
        cases = [
            ([], "bad_request"), ("text", "bad_request"), ({"source": "x"}, "missing_field"), ({"sounds": []}, "missing_field"), ({**ok, "extra": 1}, "unknown_field"),
            ({**ok, "source": ""}, "bad_source"), ({**ok, "source": 5}, "bad_source"), ({**ok, "sounds": []}, "bad_sounds"), ({**ok, "sounds": "x"}, "bad_sounds"),
            ({**ok, "sounds": [{"t_ms": 1.0}]}, "bad_sounds"), ({**ok, "sounds": [{"t_ms": "1", "over_db": 30}]}, "bad_sounds"),
            ({**ok, "sounds": [{"t_ms": float("nan"), "over_db": 30}]}, "bad_sounds"), ({**ok, "sounds": [{"t_ms": 1.0, "over_db": float("inf")}]}, "bad_sounds"),
            ({**ok, "sounds": [{"t_ms": True, "over_db": 30}]}, "bad_sounds"), ({**ok, "sounds": [{"t_ms": 1.0, "over_db": -1}]}, "bad_sounds"),
            ({**ok, "sounds": [{"t_ms": 1.0, "over_db": 30, "x": 1}]}, "bad_sounds"), ({**ok, "sounds": [{"t_ms": 1e12, "over_db": 30}]}, "bad_sounds"),
            ({**ok, "sounds": [{"t_ms": 1000.0, "over_db": 30.0}] * 201}, "too_many_sounds"), ({**ok, "search_s": "9"}, "bad_search"), ({**ok, "search_s": -1}, "bad_search"),
            ({**ok, "search_s": True}, "bad_search"), ({**ok, "search_s": 3600.5}, "search_too_wide"), ({**ok, "search_s": 1e308}, "search_too_wide"),
            ({**ok, "tracks": []}, "bad_tracks"), ({**ok, "tracks": "a"}, "bad_tracks"), ({**ok, "tracks": [1]}, "bad_tracks"), ({**ok, "tracks": ["a"] * 61}, "bad_tracks"),
        ]
        for body, code in cases:
            with self.subTest(body=str(body)[:80]):
                with self.assertRaises(mm.MatchError) as ctx:
                    mm.check_request(body)
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual(contract.check_gate_refusal(400, {"error": ctx.exception.message, "code": code}), [])
        self.assertEqual(len(mm.check_request({**ok, "sounds": [{"t_ms": 1000.0, "over_db": 30.0}] * 200}).sounds), 200)
        with self.assertRaises(mm.MatchError):                                                 # a sound far outside the recording
            mm.check_request({**ok, "sounds": [{"t_ms": 400000.0, "over_db": 30.0}]}, duration_ms=300000.0)
        mm.check_request({**ok, "sounds": [{"t_ms": 330000.0, "over_db": 30.0}]}, duration_ms=300000.0)          # (within the allowed 60 s)

    def test_a_refusal_never_repeats_what_the_request_said(self):
        secret = "SECRETNAME"
        for body in ({"source": secret, "sounds": [{"t_ms": 1.0, "over_db": 30, "x": secret}]}, {"source": secret, "sounds": [], secret: 1}):
            with self.assertRaises(mm.MatchError) as ctx:
                mm.check_request(body)
            self.assertNotIn(secret, ctx.exception.message)


class Choosing(unittest.TestCase):
    def tracks(self, names):
        t = array.array("d", [i * 40.0 for i in range(100)])
        return [Trk(f"sig_f_{n.lower().replace(' ', '_')}", n, "u", "line", t, array.array("d", [0.0] * 100)) for n in names]

    def test_movement_words_are_whole_words(self):
        usable = self.tracks(["Acc X [g]", "Acc Y [g]", "Accuracy [m]", "Heart rate [bpm]", "Gyro Z [deg/s]", "Temperature"])
        ids = [t.label for t in mm.choose_tracks(usable)]
        self.assertEqual(ids, ["Acc X [g]", "Acc Y [g]", "Gyro Z [deg/s]"])         # 'Accuracy' is not 'acc'; heart rate and temperature are not movement

    def test_a_header_written_as_one_word_is_a_movement_word_too(self):
        """'AccX', 'AccY', 'AccZ' (the usual header of a motion logger) are one word each; a heart rate column in the same file is not read (its steps would dominate the jerk)."""
        usable = self.tracks(["AccX", "AccY", "AccZ", "HR [bpm]", "Accuracy", "Accounts"])
        self.assertEqual([t.label for t in mm.choose_tracks(usable)], ["AccX", "AccY", "AccZ"])

    def test_without_a_movement_word_all_signals_are_read(self):
        usable = self.tracks(["Alpha", "Beta"])
        self.assertEqual(len(mm.choose_tracks(usable)), 2)
        self.assertEqual([t.label for t in mm.choose_tracks(self.tracks(["Acceleration x [m/s2]", "Movement index", "Imu 1"]))], ["Acceleration x [m/s2]", "Movement index", "Imu 1"])

    def test_signals_can_be_named_and_an_unknown_name_is_refused(self):
        usable = self.tracks(["Alpha", "Beta"])
        self.assertEqual([t.label for t in mm.choose_tracks(usable, ["sig_f_beta"])], ["Beta"])
        for wanted in (["sig_f_nothing"], []):
            with self.assertRaises(mm.MatchError) as ctx:
                mm.choose_tracks(usable, wanted)
            self.assertEqual(ctx.exception.code, "bad_tracks")

    def test_only_the_chosen_signals_are_read(self):
        # the x axis holds the clap; reading only y and z (no movement there) finds none
        tracks, events = build(32, 300, 3, spikes=CLAPS)
        r = mm.analyse(tracks, sounds_at(events, 19.0), track_ids=[tracks[1].id, tracks[2].id])
        self.assertEqual(r["confidence"], "none")
        self.assertEqual([t["id"] for t in r["tracks"]], [tracks[1].id, tracks[2].id])
        r = mm.analyse(tracks, sounds_at(events, 19.0), track_ids=[tracks[0].id])
        self.assertEqual(r["shift_s"] is not None and abs(r["shift_s"] - 19.0) <= 0.15, True)


class Detector(unittest.TestCase):
    def test_a_z_of_exactly_50_worked_by_hand(self):
        # one axis at 20 Hz, v = +-0.01 alternating: every jump is 0.02, so the median jerk is 0.02 and the MAD 0; the typical change is 0.02, the scale 0.02. One sample 1.0 higher
        # than it should be (even index k): jumps of 1.02 into it and 1.02 out of it: z = (1.02 - 0.02) / 0.02 = 50, on both; the earlier one (the sample k itself) is the event.
        n = 400
        t = array.array("d", [i * 50.0 for i in range(n)])
        v = array.array("d", [0.01 if i % 2 == 0 else -0.01 for i in range(n)])
        k = 200
        v[k] += 1.0
        scan = mm.motion_events(t, [v], 0.0, 20000.0, 50.0)
        self.assertEqual(scan.events, [(10000.0, 50.0)])
        self.assertAlmostEqual(scan.step, 0.02)
        self.assertEqual(scan.n_found, 1)

    def test_events_are_at_least_300_ms_apart_and_the_strongest_stays(self):
        n = 800
        t = array.array("d", [i * 50.0 for i in range(n)])
        v = array.array("d", [0.01 if i % 2 == 0 else -0.01 for i in range(n)])
        v[200] += 1.0
        v[204] += 2.0                                                  # 200 ms later and stronger: the same movement
        v[300] += 1.0                                                  # 5 s later: another
        scan = mm.motion_events(t, [v], 0.0, 40000.0, 50.0)
        self.assertEqual([e[0] for e in scan.events], [10200.0, 15000.0])
        self.assertGreater(scan.events[0][1], scan.events[1][1])

    def test_a_flat_track_has_no_event_and_finite_numbers(self):
        tracks, _ = build(32, 200, 1, spikes=[], flat=True)
        scan = mm.motion_events(tracks[0].t_ms, [t.v for t in tracks], 0.0, 200000.0, 31.25)
        self.assertEqual((scan.events, scan.step), ([], 0.0))
        r = mm.analyse(tracks, [(100000.0, 30.0)])
        self.assertEqual((r["status"], r["confidence"], r["shift_s"]), ("none", "none", None))
        self.assertTrue(mm.all_finite(r))
        contract.assert_ok(cm.check_answer(route_like(r)))

    def test_flat_and_quantised_tracks_never_give_a_clear_answer(self):
        quiet, events = build(32, 300, 2, spikes=CLAPS, quant=1 / 64, noise=0.004, swing=0.0)
        flat, _ = build(32, 300, 2, spikes=[], flat=True)
        for tracks in (quiet, flat):
            for sounds in (sounds_at(events, 19.0), [(123456.0, 30.0)], [(1000.0, 30.0), (1500.0, 30.0)]):
                r = mm.analyse(tracks, sounds)
                self.assertTrue(mm.all_finite(r), r)
                contract.assert_ok(cm.check_answer(route_like(r)))
        # the quiet quantised track WITH the three claps is still found
        r = mm.analyse(quiet, sounds_at(events, 19.0))
        self.assertAlmostEqual(r["shift_s"], 19.0, delta=tau(32))
        self.assertEqual(r["confidence"], "clear")
        flat_r = mm.analyse(flat, sounds_at(events, 19.0))
        self.assertNotEqual(flat_r["confidence"], "clear")

    def test_huge_and_odd_numbers_do_not_break_it(self):
        n = 400
        t = array.array("d", [i * 40.0 for i in range(n)])
        for scale in (1e300, 1e-300, 1e308):
            v = array.array("d", [scale * (1 if i % 2 else -1) for i in range(n)])
            w = array.array("d", [-scale * (1 if i % 2 else -1) for i in range(n)])
            tracks = [Trk("a", "acc a", "g", "line", t, v), Trk("b", "acc b", "g", "line", t, w)]
            r = mm.analyse(tracks, [(8000.0, 30.0)])
            self.assertTrue(mm.all_finite(r), (scale, r))
        v = array.array("d", [1e308 if i % 2 else -1e308 for i in range(n)])                  # the jump overflows: undefined, not infinite
        scan = mm.motion_events(t, [v], 0.0, 16000.0, 40.0)
        self.assertEqual(scan.events, [])
        self.assertGreater(scan.n_undefined, 300)

    def test_a_stretch_of_nan_is_not_an_event_and_not_zero(self):
        tracks, events = build(25, 300, 4, spikes=CLAPS, nan_gaps=[(40.0, 90.0)])
        r = mm.analyse(tracks, sounds_at(events, 19.0))
        self.assertAlmostEqual(r["shift_s"], 19.0, delta=tau(25))
        self.assertEqual(r["confidence"], "clear")

    def test_a_clap_inside_a_nan_stretch_is_lost_not_invented(self):
        tracks, events = build(32, 300, 4, spikes=CLAPS, nan_gaps=[(99.0, 102.0)])               # the first two claps fall into the gap
        r = mm.analyse(tracks, sounds_at(events, 19.0))
        self.assertNotEqual(r["confidence"], "clear")

    def test_a_pause_in_the_clock_is_not_an_event(self):
        tracks, events = build(32, 300, 5, spikes=CLAPS, time_gaps=[(150.0, 20.0)])
        r = mm.analyse(tracks, sounds_at(events, 19.0))
        self.assertAlmostEqual(r["shift_s"], 19.0, delta=tau(32))
        self.assertEqual(r["confidence"], "clear")

    def test_a_clap_is_found_in_a_noisy_swinging_arm_but_a_swing_alone_is_not_a_clap(self):
        tracks, events = build(32, 300, 6, spikes=[(100.0, 2.0)], noise=0.08, swing=0.8, shape=(1.0, -0.6, 0.3))
        scan = mm.motion_events(tracks[0].t_ms, [t.v for t in tracks], 0.0, 300000.0, 31.25)
        self.assertTrue(any(abs(e[0] - events[0]) <= 2 * 31.25 for e in scan.events), scan.events)
        quiet, _ = build(32, 300, 6, spikes=[], noise=0.08, swing=0.8)
        self.assertEqual(mm.motion_events(quiet[0].t_ms, [t.v for t in quiet], 0.0, 300000.0, 31.25).events, [])

    def test_only_the_stretch_that_can_matter_is_read(self):
        tracks, events = build(32, 1200, 7, spikes=[(100.0, 3.0), (1000.0, 3.0)])
        scan = mm.motion_events(tracks[0].t_ms, [t.v for t in tracks], 50000.0, 150000.0, 31.25)
        self.assertEqual(len(scan.events), 1)
        self.assertLess(scan.n_samples, 32 * (100 + 30) + 40)

    def test_events_and_z_are_capped_and_finite(self):
        tracks, events = build(32, 400, 8, spikes=[(30.0 + 5 * k, 3.0) for k in range(70)], noise=0.01, swing=0.0, quant=1 / 64)
        scan = mm.motion_events(tracks[0].t_ms, [t.v for t in tracks], 0.0, 400000.0, 31.25)
        self.assertEqual(len(scan.events), 70)
        self.assertTrue(all(8.0 <= z <= 100.0 and math.isfinite(z) for _, z in scan.events))


class Match(unittest.TestCase):
    def test_no_usable_sound_no_event_no_overlap(self):
        tracks, events = build(32, 300, 1, spikes=CLAPS)
        weak = mm.analyse(tracks, [(e + 19000.0, 14.0) for e in events])              # 14 dB: score 0.083 < 0.3
        self.assertEqual((weak["status"], weak["confidence"]), ("none", "none"))
        self.assertIn("stands out", weak["text"])
        quiet, _ = build(32, 300, 1, spikes=[])
        none = mm.analyse(quiet, [(120000.0, 30.0)])
        self.assertEqual((none["status"], none["alternatives"]["events"]), ("none", 0))
        far = mm.analyse(tracks, [(5_000_000.0, 30.0)], search_s=180.0)               # 5000 s after a 300 s file
        self.assertEqual(far["status"], "none")
        self.assertIn("away from these sounds", far["text"])
        for r in (weak, none, far):
            contract.assert_ok(cm.check_answer(route_like(r)))
            self.assertEqual(cm.check_wording(r), [])

    def test_sounds_beyond_the_search_are_not_matched(self):
        tracks, events = build(32, 800, 2, spikes=[(300.0, 3.0), (301.7, 3.0), (303.0, 3.0)])
        for shift in (181.0, -181.0, 400.0):
            r = mm.analyse(tracks, sounds_at(events, shift), search_s=180.0)
            self.assertNotEqual(r["confidence"], "clear", shift)
            if r["shift_s"] is not None:
                self.assertGreater(abs(r["shift_s"] - shift), 0.5, shift)                # whatever it found, it is not the shift that is out of reach
        for shift in (180.0, -180.0):
            r = mm.analyse(tracks, sounds_at(events, shift), search_s=180.0)
            self.assertAlmostEqual(r["shift_s"], shift, delta=tau(32), msg=str(shift))
            self.assertEqual(r["confidence"], "clear")
        wide = mm.analyse(tracks, sounds_at(events, 400.0), search_s=500.0)               # a wider search finds it
        self.assertAlmostEqual(wide["shift_s"], 400.0, delta=tau(32))

    def test_the_shift_does_not_depend_on_where_in_the_file_the_claps_are(self):
        for at in (20.0, 160.0, 280.0):
            tracks, events = build(32, 320, 3, spikes=[(at, 3.0), (at + 1.7, 3.0), (at + 3.0, 3.0)])
            r = mm.analyse(tracks, sounds_at(events, 19.0))
            self.assertAlmostEqual(r["shift_s"], 19.0, delta=tau(32), msg=str(at))

    def test_two_claps_are_clear_only_when_a_chance_fit_is_very_unlikely(self):
        tracks, events = built_once(32, 3600, 4, spikes=[(1000.0, 3.0), (1001.7, 3.0)])
        wide = mm.analyse(tracks, sounds_at(events, -19.0), search_s=3000.0)                 # an hour of file, nothing else moving: a coincidence is very unlikely
        self.assertEqual((wide["confidence"], len(wide["matched"])), ("clear", 2))
        self.assertLess(wide["alternatives"]["coincidences_expected"], 0.003)
        short, ev = build(32, 600, 4, spikes=[(200.0, 3.0), (201.7, 3.0)])
        narrow = mm.analyse(short, sounds_at(ev, -19.0))                                      # the same two claps, a search of +-180 s: 0.0x coincidences are expected
        self.assertEqual((narrow["confidence"], len(narrow["matched"])), ("unclear", 2))
        self.assertGreaterEqual(narrow["alternatives"]["coincidences_expected"], 0.003)
        self.assertIn("coincidence", narrow["confidence_reason"])

    def test_louder_sounds_do_not_change_the_shift_and_only_the_strongest_60_are_used(self):
        tracks, events = build(32, 300, 5, spikes=CLAPS)
        rnd = random.Random(5)
        decoys = [(rnd.uniform(0.0, 300000.0), 20.0) for _ in range(150)]               # 150 weaker sounds (score 0.33)
        r = mm.analyse(tracks, sounds_at(events, 19.0, 40.0) + decoys)                    # the claps score 1.0: they are among the 60 strongest
        self.assertAlmostEqual(r["shift_s"], 19.0, delta=tau(32))
        self.assertEqual(r["alternatives"]["sounds"], 60)

    def test_the_answer_is_deterministic(self):
        tracks, events = build(32, 300, 6, spikes=CLAPS, jitter=0.2)
        a = mm.analyse(tracks, sounds_at(events, 19.0))
        b = mm.analyse(tracks, list(reversed(sounds_at(events, 19.0))))
        self.assertEqual(a, b)

    def test_parameters_and_notes_are_in_the_answer(self):
        tracks, events = build(32, 300, 7, spikes=CLAPS)
        r = mm.analyse(tracks, sounds_at(events, 19.0))
        self.assertEqual(r["parameters"], cm.PARAMETER_VALUES)
        self.assertEqual(r["notes"], [cm.OFFSET_NOTE, cm.STATIC_NOTE])
        for key in ("resolution_s", "spread_s", "tolerance_s"):
            self.assertIn(key, r)
        self.assertNotIn("uncertainty", " ".join(r))

    def test_the_binomial_tail_against_a_closed_form(self):
        # P(X >= 1) for Binomial(3, 0.1) = 1 - 0.9^3 = 0.271; P(X >= 2) = 3 * 0.01 * 0.9 + 0.001 = 0.028; P(X >= 3) = 0.001
        self.assertAlmostEqual(mm.binomial_tail(3, 0.1, 1), 0.271)
        self.assertAlmostEqual(mm.binomial_tail(3, 0.1, 2), 0.028)
        self.assertAlmostEqual(mm.binomial_tail(3, 0.1, 3), 0.001)
        self.assertEqual((mm.binomial_tail(3, 0.1, 0), mm.binomial_tail(3, 0.1, 4), mm.binomial_tail(5, 1.0, 5)), (1.0, 0.0, 1.0))
        # coincidences: 2 sounds, 1 event in 100 s, tau 0.5 s, 10 hypotheses, 2 matched: p = 1 - exp(-2 * 0.5 * 1 / 100) = 0.00995; tail(1, p, 1) = p -> 10 * p
        self.assertAlmostEqual(mm.coincidences(2, 1, 100.0, 0.5, 10, 2), 10 * (1 - math.exp(-0.01)))
        self.assertEqual(mm.coincidences(0, 1, 100.0, 0.5, 10, 2), 0.0)

    def test_match_pairs_by_hand(self):
        # sounds at 1000, 2700, 4000 ms; events at 0, 1700, 3000 ms (shift 1000 ms) and a stray event at 2000 ms
        sounds = [(1000.0, 1.0), (2700.0, 0.9), (4000.0, 0.8)]
        events = [(0.0, 30.0), (1700.0, 30.0), (2000.0, 30.0), (3000.0, 30.0)]
        fit = mm.match_pairs(sounds, events, search_ms=5000.0, tau_ms=150.0)
        self.assertEqual([(i, k) for i, k, _ in fit.pairs], [(0, 0), (1, 1), (2, 3)])
        self.assertEqual(fit.shift_ms, 1000.0)
        self.assertEqual(fit.spread_ms, 0.0)
        self.assertAlmostEqual(fit.score, 1.0 + 0.9 + 0.8)
        self.assertEqual(fit.n_pairs_total, 12)                      # 3 sounds x 4 events, every |d| <= 5000
        narrow = mm.match_pairs(sounds, events, search_ms=500.0, tau_ms=150.0)       # the shift 1000 is out of reach: only d within 500 remain
        self.assertNotEqual(narrow.shift_ms, 1000.0)


class Isolation(unittest.TestCase):
    def test_others_near_by_hand(self):
        """Sounds at 10, 11, 12 s and 40 s (the last far away) and a stray one at 14 s; movements at 100.0, 101.0, 102.0 and one at 104.5 and one at 120. The match pairs the
        first three of each. Within 5 s of the matched sounds (5 to 17 s): the stray sound at 14 s -> 1; the sound at 40 s is further away. Within 5 s of the matched movements
        (95 to 107 s): the movement at 104.5 -> 1; the one at 120 is not."""
        sounds = [(10000.0, 1.0), (11000.0, 1.0), (12000.0, 1.0), (40000.0, 1.0), (14000.0, 1.0)]
        events = [(100000.0, 50.0), (101000.0, 50.0), (102000.0, 50.0), (104500.0, 50.0), (120000.0, 50.0)]
        pairs = [(0, 0, -90000.0), (1, 1, -90000.0), (2, 2, -90000.0)]
        self.assertEqual(mm.others_near(sounds, events, pairs, 5000.0), (1, 1))
        self.assertEqual(mm.others_near(sounds, events, pairs, 1000.0), (0, 0))              # (the stray sound is 2 s away, the stray movement 2.5 s)
        self.assertEqual(mm.others_near(sounds, events, pairs, 40000.0), (2, 2))             # (everything is within 40 s)
        self.assertEqual(mm.others_near(sounds, events, [], 5000.0), (0, 0))

    def test_unrelated_bursts_are_never_clear_in_a_population(self):
        """Three kinds of burst, 40 seeds each (the seeds of BURST_SEEDS are among them): the first version called 17 of these 120 'clear', the rule none."""
        wrong = []
        for n_events, n_sounds, window in ((8, 8, 10.0), (6, 8, 10.0), (10, 10, 15.0)):
            for seed in range(40):
                tracks, sounds = burst_scenario(seed, n_events, n_sounds, window)
                r = mm.analyse(tracks, sounds)
                if r["confidence"] == "clear":
                    wrong.append((n_events, n_sounds, window, seed, r["shift_s"]))
        self.assertEqual(wrong, [])

    def test_claps_with_a_few_other_sounds_around_stay_clear_and_a_crowd_does_not(self):
        """Three claps (n = 3: up to 1 other sound or movement within 5 s is tolerated, 1.5 at most). Decoy sounds 3 s before the first clap that match no movement: one is
        tolerated, two are not; decoys far away (50 s) never count."""
        tracks, events = build(32, 300, 1, spikes=CLAPS)
        claps = sounds_at(events, 19.0)
        near = [(events[0] + 16000.0, 30.0), (events[0] + 15000.0, 30.0)]
        far = [(events[0] + 19000.0 + 50000.0 + 1000.0 * k, 30.0) for k in range(2)]
        clear = mm.analyse(tracks, claps + far)
        self.assertEqual((clear["confidence"], clear["alternatives"]["others_near"]), ("clear", 0), clear["confidence_reason"])
        one = mm.analyse(tracks, claps + far + near[:1])
        self.assertEqual((one["confidence"], one["alternatives"]["others_near"]), ("clear", 1), one["confidence_reason"])
        two = mm.analyse(tracks, claps + far + near)
        self.assertEqual((two["confidence"], two["alternatives"]["others_near"]), ("unclear", 2), two["confidence_reason"])
        self.assertAlmostEqual(two["shift_s"], 19.0, delta=tau(32))                                # (the shift is right; it is the call that is withheld)
        self.assertIn("2 other sounds and 0 other movements lie close to them", two["confidence_reason"])
        self.assertEqual(two["parameters"]["isolation_pad_s"], 5.0)
        self.assertEqual(two["parameters"]["isolation_max_share"], 0.5)

    def test_the_clear_sentence_names_a_rival_that_fits_as_many_sounds_but_more_weakly(self):
        """Three pairs fit at +19 s and a weaker triple of movements fits three sounds as well at 40 s away: clear (the rival scores less than 1/1.5 of the best), and the sentence
        must not say that NO other shift fits as many sounds, because one does (the first version said so)."""
        tracks, events = build(32, 300, 1, spikes=CLAPS + [(140.0, 1.0), (141.7, 1.0), (143.0, 1.0)])
        r = mm.analyse(tracks, sounds_at(events[:3], 19.0))
        if r["alternatives"]["rival_shift_s"] is None:                                       # (the weak triple may not even be found as events: then there is no rival to name)
            self.skipTest("the weak triple was not found as movements")
        self.assertEqual(r["confidence"], "clear", r["confidence_reason"])
        self.assertIn("fits as many sounds, but much more weakly", r["confidence_reason"])
        self.assertNotIn("no other shift fits", r["confidence_reason"])
        alone, ev = build(32, 300, 1, spikes=CLAPS)
        a = mm.analyse(alone, sounds_at(ev, 19.0))
        self.assertIsNone(a["alternatives"]["rival_shift_s"])
        self.assertIn("no other shift fits more sounds", a["confidence_reason"])

    def test_the_unclear_rival_sentence_has_no_doubled_shift(self):
        tracks, events = built_once(32, 3600, 9, spikes=[(1000.0, 3.0), (1001.7, 3.0), (1040.0, 3.0), (1041.7, 3.0)])
        r = mm.analyse(tracks, [(events[0] + 19000.0, 30.0), (events[1] + 19000.0, 30.0)], search_s=3000.0)
        self.assertRegex(r["confidence_reason"], r"^Unclear: another shift \([+-]\d+(\.\d+)? s\) fits the same number of sounds \(2\)")
        self.assertNotIn("at a shift of", r["confidence_reason"])


class Wording(unittest.TestCase):
    def answers(self):
        out = []
        tracks, events = build(32, 300, 1, spikes=CLAPS)
        out.append(mm.analyse(tracks, sounds_at(events, 19.0)))                                   # clear, positive
        out.append(mm.analyse(tracks, sounds_at(events, -19.0)))                                  # clear, negative
        out.append(mm.analyse(tracks, sounds_at(events, 0.0)))                                    # zero
        one, ev1 = build(32, 300, 1, spikes=[(100.0, 3.0)])
        out.append(mm.analyse(one, sounds_at(ev1, 5.5)))                                          # one pair: unclear
        out.append(mm.analyse(tracks, [(e + 19000.0 + d, 30.0) for e, d in zip(events, (0.0, 140.0, -140.0))]))       # spread
        out.append(mm.analyse(tracks, [(e + 19000.0, 10.0) for e in events]))                     # nothing stands out
        out.append(mm.analyse(build(32, 300, 2, spikes=[])[0], [(5000.0, 30.0)]))                 # no movement
        t2, e2 = build(32, 300, 1, spikes=CLAPS)
        out.append(mm.analyse(t2, sounds_at(e2, 19.0) + [(e2[0] + 16000.0, 30.0), (e2[0] + 15000.0, 30.0)]))      # unclear: a crowd around the claps
        t3, e3 = build(32, 300, 1, spikes=CLAPS + [(140.0, 1.0), (141.7, 1.0), (143.0, 1.0)])
        out.append(mm.analyse(t3, sounds_at(e3[:3], 19.0)))                                       # clear with a weaker rival
        for n_events, n_sounds, window, seed in BURST_SEEDS[:2]:
            out.append(mm.analyse(*burst_scenario(seed, n_events, n_sounds, window)))           # unrelated bursts: unclear
        return out

    def test_every_sentence_passes_the_banned_word_hedge_and_claim_lint(self):
        for r in self.answers():
            wrapped = route_like(r)
            self.assertEqual(cm.check_wording(wrapped), [], r["confidence_reason"])
            contract.assert_ok(cm.check_answer(wrapped))
            self.assertEqual(contract.check_wording({"t": r["text"], "r": r["confidence_reason"], "n": r["notes"]}), [])
            blob = " ".join(contract.strings_of(r))
            for banned in ("plus or minus", "give or take", "±", "uncertainty", "probab", "accura", "certain", "proves", "confirmed"):
                self.assertNotIn(banned, blob.lower(), banned)

    def test_the_signs_in_the_sentences(self):
        tracks, events = build(32, 300, 1, spikes=CLAPS)
        plus = mm.analyse(tracks, sounds_at(events, 19.0), who="the wristband")
        minus = mm.analyse(tracks, sounds_at(events, -19.0), who="the wristband")
        self.assertIn("Suggested shift: +19.0 s.", plus["text"])
        self.assertIn("19 seconds behind the video's clock", plus["text"])
        self.assertIn("19 seconds later", plus["text"])
        self.assertIn("Suggested shift: -19.0 s.", minus["text"])
        self.assertIn("19 seconds ahead of the video's clock", minus["text"])
        self.assertIn("19 seconds earlier", minus["text"])
        self.assertTrue(plus["text"].startswith("If these are the same claps, the clock of the wristband may be"))

    def test_the_signed_text(self):
        self.assertEqual([mm._signed(x) for x in (19.0, -3.25, 0.0, 0.5, -0.1, 3600.0)], ["+19.0 s", "-3.25 s", "+0.0 s", "+0.5 s", "-0.1 s", "+3600.0 s"])


class RunTime(unittest.TestCase):
    def test_two_hours_of_50_hz_with_200_sounds_in_seconds(self):
        tracks, events = build(50, 7200, 9, spikes=[(3000.0, 3.0), (3001.7, 3.0), (3003.0, 3.0)])
        rnd = random.Random(9)
        sounds = [(e + 19000.0, 40.0) for e in events] + [(rnd.uniform(0.0, 7.2e6), 36.0) for _ in range(197)]
        started = time.time()
        r = mm.analyse(tracks, sounds, search_s=3600.0)
        took = time.time() - started
        self.assertLess(took, 15.0, f"{took:.1f} s for two hours of 50 Hz data")
        self.assertTrue(mm.all_finite(r))
        self.assertEqual(r["alternatives"]["sounds"], 60)


# =====================================================================================================================
# 300 seeded scenarios: 'clear' must mean 'within the tolerance of the planted truth'
# =====================================================================================================================
SECONDS = 240.0


def scenario(i: int):
    """-> (tracks, sounds, truth_shift_s or None, tolerance_s, search_s, description). The truth is PLANTED here: the shift at which the true claps were put (None when there is
    no pair of a true sound and a true movement, or when the truth lies beyond the search: then no 'clear' answer is right)."""
    r = random.Random(40000 + i)
    rate = r.choice([25, 32, 50])
    kind = r.choice(["claps3"] * 12 + ["claps2"] * 3 + ["claps1", "no_motion", "no_sound", "far", "decoy_pair", "decoy_pair", "decoy_pair_only"])
    search_s = r.choice([180.0, 180.0, 400.0])
    truth = round(r.uniform(-170.0, 170.0), 2)
    if kind == "far":
        truth = round(r.choice([-1, 1]) * r.uniform(search_s + 20.0, search_s + 300.0), 2)
    n_true = {"claps3": 3, "claps2": 2, "claps1": 1, "decoy_pair_only": 0}.get(kind, r.choice([1, 2, 3]))
    file_times = [r.uniform(40.0, 150.0)] if n_true else []
    for _ in range(n_true - 1):
        file_times.append(file_times[-1] + r.choice([1.0, 1.3, 1.7, 2.3, 3.1]))
    spikes, sounds, true_pairs = [], [], 0
    for ft in file_times:
        has_motion = kind != "no_motion" and r.random() < 0.9
        has_sound = kind != "no_sound" and r.random() < 0.9
        if has_motion:
            spikes.append((ft, r.uniform(1.8, 4.0)))
        if has_sound:
            sounds.append((ft * 1000.0 + truth * 1000.0, r.uniform(18.0, 40.0)))                 # on the video clock: the file time plus the truth
        true_pairs += has_motion and has_sound
    clutter_n = r.choice([0, 0, 0, 3, 3, 8, 15, 30, 45])
    for _ in range(clutter_n):
        x = r.uniform(10.0, SECONDS - 10.0)
        if all(abs(x - s[0]) > 0.5 for s in spikes):
            spikes.append((x, r.uniform(1.5, 4.0)))
    if kind in ("decoy_pair", "decoy_pair_only"):                          # a loud door that also shook the wrist, at ANOTHER shift
        decoy_shift = round(r.uniform(-170.0, 170.0), 2)
        t0 = r.uniform(20.0, 200.0)
        for k in range(r.choice([1, 2])):                                  # (single pairs, each at a shift of its own: two pairs at ONE shift would be a clapping pattern)
            x = t0 + 70.0 * k
            spikes.append((x, r.uniform(2.0, 4.0)))
            sounds.append((x * 1000.0 + (decoy_shift + 31.0 * k) * 1000.0, r.uniform(34.0, 45.0)))
    for _ in range(r.choice([0, 0, 2, 5, 8])):                             # other sounds anywhere in the video
        sounds.append((r.uniform(-20000.0, SECONDS * 1000.0 + 200000.0), r.uniform(15.0, 45.0)))
    tracks, _ = build(rate, SECONDS, 5000 + i, spikes=spikes, jitter=r.choice([0.0, 0.1, 0.3]), quant=r.choice([None, None, 1 / 64]), noise=r.choice([0.01, 0.03, 0.08]),
                      swing=r.choice([0.0, 0.3, 0.6]), shape=r.choice([(1.0,), (1.0, -0.5, 0.25)]),
                      nan_gaps=[(a, a + r.uniform(3.0, 15.0)) for a in [r.uniform(5.0, SECONDS - 25.0)] if r.random() < 0.4])
    planted = truth if (true_pairs >= 1 and kind != "far") else None
    return tracks, sounds, planted, tau(rate), search_s, f"{kind} rate={rate} truth={truth} n_true={n_true} pairs={true_pairs} clutter={clutter_n}"


class Property300(unittest.TestCase):
    N = 300

    def run_all(self, m):
        rows = []
        for i in range(self.N):
            tracks, sounds, truth, tol, search_s, desc = scenario(i)
            r = m.analyse(tracks, sounds, search_s=search_s)
            rows.append((i, r, truth, tol, desc))
        return rows

    @staticmethod
    def wrong_clear(rows):
        return [(i, desc, r["shift_s"], truth) for i, r, truth, tol, desc in rows
                if r["confidence"] == "clear" and (truth is None or abs(r["shift_s"] - truth) > tol)]

    def test_clear_means_within_the_tolerance_of_the_planted_truth(self):
        rows = self.run_all(mm)
        self.assertEqual(self.wrong_clear(rows), [], "a 'clear' answer is far from the planted truth")
        # the test must not be vacuous: both kinds of answer happen in numbers, and the scenarios without a true clap do not all end 'none'
        clear = [x for x in rows if x[1]["confidence"] == "clear"]
        unclear = [x for x in rows if x[1]["confidence"] == "unclear"]
        none = [x for x in rows if x[1]["confidence"] == "none"]
        no_truth = [x for x in rows if x[2] is None]
        self.assertGreaterEqual(len(clear), 20, f"clear {len(clear)}, unclear {len(unclear)}, none {len(none)}")
        self.assertGreaterEqual(len(unclear), 60, f"clear {len(clear)}, unclear {len(unclear)}, none {len(none)}")
        self.assertGreaterEqual(len(none), 5)
        self.assertGreaterEqual(len(no_truth), 40)
        self.assertGreaterEqual(sum(1 for x in no_truth if x[1]["status"] == "suggestion"), 10, "scenarios without a true clap must also produce (wrong) suggestions, or 'clear' is never tried on them")
        self.assertTrue(all(x[1]["confidence"] != "clear" for x in no_truth))
        # clear answers are right to well within the tolerance: the median error
        errors = [abs(x[1]["shift_s"] - x[2]) for x in clear]
        self.assertLess(statistics.median(errors), 0.06)
        for i, r, truth, tol, desc in rows[:: self.N // 12]:
            contract.assert_ok(cm.check_answer(route_like(r)))
            self.assertEqual(cm.check_wording(r), [])
        self.assertTrue(all(mm.all_finite(x[1]) for x in rows))

    def test_the_property_fails_when_the_rules_are_loosened(self):
        loosened = load_variant([("elif fit.spread_ms > tau_ms:", "elif False:"), ("elif ratio is not None and (n == 2 or ratio < RIVAL_RATIO_MIN):", "elif False:"),
                                 ("elif expected >= COINCIDENCE_MAX:", "elif False:"), (SINGLE_OLD, SINGLE_NEW)], "motion_match_loose")
        try:
            rows = self.run_all(loosened)
            self.assertTrue(self.wrong_clear(rows), "even with every rule of the confidence removed, no scenario ends in a wrong 'clear': the scenarios are too easy")
        finally:
            sys.modules.pop(loosened.__name__, None)

    def test_the_property_fails_when_the_shift_is_wrong(self):
        flipped = load_variant([("d = ts - tm\n", "d = tm - ts\n")], "motion_match_flip")
        try:
            rows = self.run_all(flipped)
            self.assertTrue(self.wrong_clear(rows))
        finally:
            sys.modules.pop(flipped.__name__, None)


if __name__ == "__main__":
    unittest.main()
