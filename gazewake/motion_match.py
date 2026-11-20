"""The clap search, part 2: the movement detector and the match between the claps heard in the sound and the movements seen in a second device's file.

BUILT ON MADE-UP FILES. Nothing in this module has seen a real movement file from a real second device: the pilot recordings have none (the wristband folders hold
per-minute values only). Everything here is tested on movement files made up by the tests (seeded noise, an arm swing and a spike). STATIC_NOTE says so in the answer.

Nothing here touches a file, the network, the Alignment store or a recording: every function takes numbers and returns numbers or sentences (any number of threads).
The routes are in gazewake/api_motion_match.py. The sound candidates come from the Clap tab (gazewake/clap_sync.py found them in the loudness curve the browser made);
this module never sees a sound. It never changes a shift: it only proposes one, next to the one that is saved now, and the Alignment tab saves it if the person clicks.

--------------------------------------------------------------------------------------------------------------------------------------------------------------
WHAT IT READS
--------------------------------------------------------------------------------------------------------------------------------------------------------------
The tracks of ONE imported source ("imported: <file name>", gazewake/signals.py), as session.tracks holds them: RAW times (milliseconds since the start of the
recording, as the file gave them), never session.effective_tracks(), which already carries the saved shift. The answer is therefore an ABSOLUTE shift: the number that
belongs in the Alignment tab for that source, whatever shift is saved now (a saved +5 s does not change the proposal; `current_shift_s` is only shown beside it).
Only a 'line' track counts (samples joined by a line: the times are irregular or closer than 5 s). A source is usable when its sample rate is at least MIN_RATE_HZ (8 Hz):
the rate is the median gap between neighbouring times. Slower files (a value a minute, a value every 10 s) cannot show a clap and are refused in plain words.

--------------------------------------------------------------------------------------------------------------------------------------------------------------
THE MOVEMENT DETECTOR
--------------------------------------------------------------------------------------------------------------------------------------------------------------
jerk[i] = sqrt(sum over the chosen tracks of (v[i] - v[i-1])^2): the size of the jump between neighbouring samples (a constant pull such as gravity cancels). A jump is
UNDEFINED, not zero, when
    * one of the two values is missing (NaN), or the jump overflows,
    * the two times are further apart than GAP_FACTOR (3) times the median gap (a pause in the recording: the level after the pause is not a jerk).
Missing jumps take no part in anything. (A gap that were treated as "no change" would make the first sample after it look like a spike.)
Robust z of a jump = (jerk - local median) / local scale, with the median and the MAD (median absolute deviation) taken over the jumps within +-BASELINE_S = 15 s of the
sample, in blocks of BLOCK_S = 5 s; scale = max(1.4826 * MAD, FLOOR_STEPS * step), where `step` is the TYPICAL SIZE OF A CHANGE of this file: the median of all non-zero
differences of all tracks. That floor is what keeps a flat stretch (MAD = 0) or a file quantised to 1/64 g from dividing by zero or from turning every one-step flicker
into an event: a one-step change has z of about 1. z is then capped at Z_CAP (100) and at 0 from below. A track that never changes gives z = 0 everywhere.
An EVENT is a sample with z >= Z_MIN (8), at least MIN_EVENT_GAP_MS (300 ms) from a stronger one; at most MAX_EVENTS (200) strongest are kept. Its time is the time of the
sample that shows the jump (the later one of the two), so it is known to about one sample period. Only the stretch that can matter is read: from SEARCH before the first sound to
SEARCH after the last one (and BASELINE_S more on each side for the local median).
All of these numbers are guesses that nobody has calibrated on a real recording. They are reported in every answer ("parameters").

--------------------------------------------------------------------------------------------------------------------------------------------------------------
THE MATCH
--------------------------------------------------------------------------------------------------------------------------------------------------------------
Sign (pinned by the worked example in step 5 of the Clap section of docs/USER_GUIDE.md: 10:04:31 in the video, 10:04:12 on the device -> +19 s):   shift d = t_sound - t_event,   both on the clock of
the recording as the file gave them. A shift of +d moves the data of the source LATER. Tolerance tau = max(0.15 s, 3 sample periods).
A SOUND is usable when its score is at least SOUND_SCORE_MIN (0.3); score = clamp((over_db - 12) / 24, 0, 1), over_db being how far the sound stood out (the Clap tab's
number). The USE_SOUNDS (60) strongest sounds are used. A HYPOTHESIS is one pair (sound, event) with |d| <= search (rounded to a millisecond). For a hypothesis d every
sound is matched greedily (strongest sound first) to the nearest not yet used event within tau of t_sound - d; score(d) = sum of sound score * min(1, z / 20) over the
matched pairs. The best hypothesis has the most matched pairs, then the highest score. The SHIFT is the MEDIAN of the per-pair d of its matched pairs (not the mean); the
OBSERVED SPREAD is the largest minus the smallest of them. resolution_s is what the METHOD can resolve, sqrt(block^2 + sample period^2) rounded up to 0.01 s: it is NOT an
error bar, no plus-or-minus is claimed, and the offset between the sound and the picture of a recording is not measured anywhere (OFFSET_NOTE).
CONFIDENCE is ordinal and never a probability:
    'none'     no usable sound, no movement event near, no pair within the search, or the best fit would need a shift beyond MAX_SHIFT_S (3600 s, one hour: never proposed);
    'clear'    at least 2 pairs match, their shifts agree within tau, there is no RIVAL (another fit with as many matched pairs more than 2 tau away) for two pairs, and for
               three or more none that scores more than 1/RIVAL_RATIO_MIN (1/1.5) of the best (a weaker one with as many pairs is named in the sentence), a fit as good as
               this is expected by coincidence less than COINCIDENCE_MAX (0.003) times in this search (below), and little else lies around the match: at most
               ISOLATION_MAX_SHARE (0.5) other usable sounds and other movement events per matched pair within ISOLATION_PAD_S (5 s) of the first or last matched sound or
               movement (`others_near` in the answer);
    'unclear'  anything else, in particular EVERY single matching pair: one sound and one movement can always be a coincidence, so a pair alone is never called clear.
COINCIDENCE. If sounds and movements had nothing to do with each other, how often would a fit with n matched pairs turn up? With Ns usable sounds, Ne events found in a
stretch of R seconds, p = 1 - exp(-2 tau Ne / R) is the chance that a given sound has some event within tau of where a hypothesis puts it, Np the number of hypotheses (pairs
within the search), and the expected number is  Np * P(Binomial(Ns - 1, p) >= n - 1). It assumes movements are spread EVENLY over the stretch. They are not (walking comes
in bursts, and so do sounds), so the number is a guide and can be off by orders of magnitude for clustered data: two unrelated bursts of 8 movements and 8 sounds in 10 s each
gave 0.0001 to 0.002 'expected' and were called clear between one time in ten and one in fifty by the first version, which relied on this number alone. The ISOLATION rule is the second line:
claps are a few sounds and movements with little else close to them, bursts bring leftovers (the unmatched sounds and movements of the same burst). 'clear' is therefore
expected only for sparse sound lists and quiet movement files: three claps with uneven gaps (for example 1.0 s then 1.7 s), the clapping arm wearing the device, a
handful of other sounds and no walking; a right shift called 'unclear' is the normal result on a busy file or a walk. The thresholds are guesses nobody has checked on a real file.

Python standard library only; Python 3.11.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field

from . import alignment, clap_sync

__all__ = [
    "MatchError", "Request", "MotionScan", "Fit", "Inspection", "others_near", "THRESHOLDS", "STATIC_NOTE", "OFFSET_NOTE", "MIN_RATE_HZ", "MAX_SOUNDS", "USE_SOUNDS", "DEFAULT_SEARCH_S",
    "MAX_SEARCH_S", "estimate_rate", "inspect_tracks", "choose_tracks", "motion_events", "sound_score", "tolerance_s", "resolution_s", "match_pairs", "binomial_tail",
    "coincidences", "check_request", "analyse", "all_finite",
]

# ====================================================================================================================================
# the numbers (all uncalibrated guesses; THRESHOLDS repeats them in every answer)
# ====================================================================================================================================
MIN_RATE_HZ = 8.0                  # a source recorded more slowly cannot show a clap
MIN_SAMPLES = 64
GAP_FACTOR = 3.0                   # a gap in the times longer than this many median gaps is a pause: the jump over it is undefined
BASELINE_S = 15.0                  # the local median and MAD are taken within +-15 s ...
BLOCK_S = 5.0                      # ... in blocks of 5 s
MIN_BASELINE = 20                  # fewest defined jumps around a block for a baseline to be worked out
FLOOR_STEPS = 1.0                  # the scale is at least this many typical changes of the file
TINY = 1e-12                       # only so that nothing divides by exactly zero
Z_MIN = 8.0
Z_CAP = 100.0
Z_FULL = 20.0                      # a movement counts fully (weight 1) from this z up
MIN_EVENT_GAP_MS = 300.0
MAX_EVENTS = 200
SHOWN_EVENTS = 10
MAX_SOUNDS = 200                   # accepted in one request
USE_SOUNDS = 60                    # the strongest ones are used
SOUND_SCORE_MIN = 0.3
SOUND_OVER_FLOOR_DB, SOUND_OVER_SPAN_DB = 12.0, 24.0
TAU_MIN_S = 0.15
TAU_PERIODS = 3.0
DEFAULT_SEARCH_S = 180.0
MAX_SEARCH_S = float(alignment.MAX_SHIFT_S)
RIVAL_RATIO_MIN = 1.5
COINCIDENCE_MAX = 0.003
ISOLATION_PAD_S = 5.0              # "around the claps" for the isolation rule: this far before the first and after the last matched sound (and movement)
ISOLATION_MAX_SHARE = 0.5          # 'clear' tolerates at most this many OTHER usable sounds and movements around the match per matched pair
MAX_LEAD_MS = 60_000.0             # a sound may lie this far outside the recording's length (the same allowance as the loudness curve's start)
MAX_OVER_DB = 200.0
MOTION_WORDS = frozenset({"acc", "accx", "accy", "accz", "accel", "imu", "gyro", "gyr", "motion", "move", "movement"})   # whole words (accuracy is not acc; AccX is one word)
MOTION_PREFIXES = ("accel", "gyro", "motion", "movement")

OFFSET_NOTE = clap_sync.OFFSET_NOTE
STATIC_NOTE = "This search was built and tested on made-up movement files; it has not yet seen a real one."
BLOCK_S_SOUND = clap_sync.BLOCK_MS / 1000.0

THRESHOLDS = {
    "min_rate_hz": MIN_RATE_HZ, "gap_factor": GAP_FACTOR, "baseline_s": BASELINE_S, "block_s": BLOCK_S, "floor_steps": FLOOR_STEPS, "z_min": Z_MIN, "z_cap": Z_CAP,
    "z_full": Z_FULL, "min_event_gap_ms": MIN_EVENT_GAP_MS, "max_events": MAX_EVENTS, "use_sounds": USE_SOUNDS, "sound_score_min": SOUND_SCORE_MIN,
    "tolerance_min_s": TAU_MIN_S, "tolerance_periods": TAU_PERIODS, "default_search_s": DEFAULT_SEARCH_S, "max_shift_s": MAX_SEARCH_S, "rival_ratio_min": RIVAL_RATIO_MIN,
    "coincidence_max": COINCIDENCE_MAX, "isolation_pad_s": ISOLATION_PAD_S, "isolation_max_share": ISOLATION_MAX_SHARE,
}


class MatchError(ValueError):
    """The request cannot be answered. `str(e)` (and e.message) is one plain sentence without a path, an identifier or a value from the request; e.code a snake_case word."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message, self.code = message, code


# ====================================================================================================================================
# small helpers
# ====================================================================================================================================
def _num(x) -> bool:
    try:
        return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    except OverflowError:                                   # an integer too large for a float
        return False


def _median(sorted_values: list[float]) -> float:
    n = len(sorted_values)
    mid = n // 2
    return sorted_values[mid] if n % 2 else 0.5 * (sorted_values[mid - 1] + sorted_values[mid])


def all_finite(obj) -> bool:
    """True when every float inside a JSON-like value is finite (the answer of a route must be: json.dumps(allow_nan=False) would make a 500 of anything else)."""
    if isinstance(obj, float):
        return math.isfinite(obj)
    if isinstance(obj, dict):
        return all(all_finite(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return all(all_finite(v) for v in obj)
    return True


def sound_score(over_db: float) -> float:
    """0..1 from how far a sound stood out: clamp((over_db - 12) / 24, 0, 1). The detector of the Clap tab passes at least 15 dB, which scores 0.125."""
    return min(1.0, max(0.0, (over_db - SOUND_OVER_FLOOR_DB) / SOUND_OVER_SPAN_DB))


def tolerance_s(period_ms: float) -> float:
    """tau: how far apart a sound and a movement may be and still be 'the same moment' for a given shift: max(0.15 s, 3 sample periods)."""
    return max(TAU_MIN_S, TAU_PERIODS * period_ms / 1000.0)


def resolution_s(period_ms: float) -> float:
    """What the method can tell apart: sqrt(block^2 + sample period^2), rounded UP to 0.01 s. Not an error bar."""
    return math.ceil(math.hypot(BLOCK_S_SOUND, period_ms / 1000.0) * 100.0 - 1e-9) / 100.0


def _signed(x: float) -> str:
    """'+19.0 s', '-3.25 s': two decimals at most, at least one."""
    text = f"{x:+.2f}"
    if text.endswith("0"):
        text = text[:-1]
    return f"{text} s"


def _plain(x: float) -> str:
    """A size in seconds without a sign: 19, 0.15, 3.25."""
    text = f"{x:.2f}".rstrip("0").rstrip(".")
    return text or "0"


# ====================================================================================================================================
# what a source offers
# ====================================================================================================================================
def estimate_rate(t_ms) -> tuple[float | None, float | None]:
    """(rate in Hz, median gap in ms) from the times of a file; (None, None) when fewer than two usable gaps. At most about 20,000 gaps are looked at."""
    n = len(t_ms)
    if n < 2:
        return None, None
    stride = max(1, (n - 1) // 20000)
    gaps = []
    for i in range(1, n, stride):
        d = t_ms[i] - t_ms[i - 1]
        if d > 0.0 and math.isfinite(d):
            gaps.append(d)
    if not gaps:
        return None, None
    gaps.sort()
    median = _median(gaps)
    return 1000.0 / median, median


@dataclass
class Inspection:
    """What inspect_tracks found: `usable` (the line tracks, in file order), the rate of the file, and, when none can be used, a plain `reason` and a `code`."""
    usable: list = field(default_factory=list)
    rate_hz: float | None = None
    period_ms: float | None = None
    reason: str | None = None
    code: str | None = None


def inspect_tracks(tracks) -> Inspection:
    """The tracks of ONE source: which of them can show a clap (kind 'line', as long as the time axis, at least MIN_SAMPLES samples at MIN_RATE_HZ or faster)."""
    lines = [t for t in tracks if getattr(t, "kind", None) == "line"]
    if not lines:
        return Inspection(reason="The signals in this file are recorded as one value every few seconds or minutes, so a clap cannot show in them. "
                                 "A movement file needs at least 8 values a second.", code="too_slow")
    t_ms = lines[0].t_ms
    usable = [t for t in lines if len(t.t_ms) == len(t_ms) and len(t.v) == len(t_ms)]             # (the tracks of one file share one time axis)
    rate, period = estimate_rate(t_ms)
    if rate is not None and rate < MIN_RATE_HZ:
        return Inspection(usable=[], rate_hz=rate, period_ms=period,
                          reason=f"This file records about {rate:.1f} values a second, which is too slow to show a clap. A movement file needs at least {MIN_RATE_HZ:g} values a second.",
                          code="too_slow")
    if rate is None or not usable or len(t_ms) < MIN_SAMPLES:
        return Inspection(reason="This file has too few values to look for a clap in. A movement file needs at least 8 values a second for some time.", code="too_few_values")
    return Inspection(usable=usable, rate_hz=rate, period_ms=period)


def _words(text: str) -> list[str]:
    word, out = [], []
    for ch in str(text).lower():
        if ch.isalnum():
            word.append(ch)
        elif word:
            out.append("".join(word))
            word = []
    if word:
        out.append("".join(word))
    return out


def _is_motion(track) -> bool:
    """True when the LABEL of the signal (the column header without its unit) has a movement word. The id is not read: it carries the file's name, and a file called
    'motion32' would make every one of its columns look like movement."""
    return any(w in MOTION_WORDS or w.startswith(MOTION_PREFIXES) for w in _words(getattr(track, "label", "")))


def choose_tracks(usable: list, wanted_ids=None) -> list:
    """The tracks to read. `wanted_ids` (a list of track ids) picks exactly those; otherwise the tracks whose label has a movement word (acc, accel..., gyro...,
    imu, motion, move...) as a WHOLE word, and when there is none, all of them."""
    if wanted_ids is not None:
        by_id = {t.id: t for t in usable}
        missing = [i for i in wanted_ids if i not in by_id]
        if missing or not wanted_ids:
            raise MatchError("A signal that was asked for is not in this file, or is not recorded fast enough to show a clap.", "bad_tracks")
        return [by_id[i] for i in dict.fromkeys(wanted_ids)]
    named = [t for t in usable if _is_motion(t)]
    return named or list(usable)


# ====================================================================================================================================
# the movement detector
# ====================================================================================================================================
@dataclass
class MotionScan:
    events: list = field(default_factory=list)       # [(t_ms, z)] by time
    n_found: int = 0                                 # events before the cap of MAX_EVENTS
    n_samples: int = 0                               # samples read (with the stretch for the local median)
    n_undefined: int = 0                             # jumps that were undefined (a missing value, a pause, an overflow)
    step: float = 0.0                                # the typical size of a change of this file


def motion_events(t_ms, columns, lo_ms: float, hi_ms: float, period_ms: float) -> MotionScan:
    """The movement events of the chosen `columns` (value sequences as long as t_ms) whose time lies in [lo_ms, hi_ms]; see the docstring of this file. Every number in
    the result is finite. `period_ms` is the median gap of t_ms."""
    pad = BASELINE_S * 1000.0
    i0 = bisect.bisect_left(t_ms, lo_ms - pad)
    i1 = bisect.bisect_right(t_ms, hi_ms + pad)
    scan = MotionScan(n_samples=max(0, i1 - i0))
    if i1 - i0 < 3 or not columns:
        return scan
    limit = GAP_FACTOR * period_ms
    stride = max(1, (i1 - i0) // 20000)                      # (the typical change is worked out from at most about 20,000 samples)
    jerk: list[float | None] = [None] * (i1 - i0)
    positives: list[float] = []
    undefined = 0
    hypot = math.hypot
    isfinite = math.isfinite
    for j in range(i0 + 1, i1):
        dt = t_ms[j] - t_ms[j - 1]
        if not (0.0 < dt <= limit):
            undefined += 1
            continue
        steps = [c[j] - c[j - 1] for c in columns]
        s = hypot(*steps)
        if not isfinite(s):
            undefined += 1
            continue
        jerk[j - i0] = s
        if (j - i0) % stride == 0:
            for d in steps:
                if d != 0.0:
                    positives.append(abs(d))
    scan.n_undefined = undefined
    positives.sort()
    step = _median(positives) if positives else 0.0
    scan.step = step
    floor = max(FLOOR_STEPS * step, TINY)
    width = BLOCK_S * 1000.0
    t_first = t_ms[i0]
    n_blocks = int((t_ms[i1 - 1] - t_first) // width) + 1
    per_block: list[list[float]] = [[] for _ in range(n_blocks)]
    block_of = [0] * (i1 - i0)
    for k in range(i1 - i0):
        b = int((t_ms[i0 + k] - t_first) // width)
        block_of[k] = b
        if jerk[k] is not None:
            per_block[b].append(jerk[k])
    reach = int(round(BASELINE_S / BLOCK_S))
    baseline: list[tuple[float, float] | None] = []
    for b in range(n_blocks):
        values = [x for bb in range(max(0, b - reach), min(n_blocks, b + reach + 1)) for x in per_block[bb]]
        if len(values) < MIN_BASELINE:
            baseline.append(None)
            continue
        values.sort()
        med = _median(values)
        deviations = sorted(abs(x - med) for x in values)
        baseline.append((med, max(1.4826 * _median(deviations), floor)))
    candidates = []
    for k in range(i1 - i0):
        x = jerk[k]
        t = t_ms[i0 + k]
        if x is None or t < lo_ms or t > hi_ms:
            continue
        base = baseline[block_of[k]]
        if base is None:
            continue
        z = (x - base[0]) / base[1]
        if not isfinite(z):
            continue
        z = min(Z_CAP, max(0.0, z))
        if z >= Z_MIN:
            candidates.append((-z, t))
    candidates.sort()
    kept: list[tuple[float, float]] = []
    for neg_z, t in candidates:                              # strongest first; a weaker one within 300 ms of a kept one is part of the same movement
        if all(abs(t - u) >= MIN_EVENT_GAP_MS for u, _ in kept):
            kept.append((t, -neg_z))
    scan.n_found = len(kept)
    kept.sort(key=lambda e: -e[1])
    kept = kept[:MAX_EVENTS]
    kept.sort()
    scan.events = [(t, round(z, 2)) for t, z in kept]
    return scan


# ====================================================================================================================================
# the match
# ====================================================================================================================================
@dataclass
class Fit:
    """The outcome of match_pairs. `pairs` are the matched (sound index, event index, d in ms) of the best hypothesis; the indices refer to the lists given."""
    n_pairs_total: int = 0                           # hypotheses: (sound, event) pairs within the search
    pairs: list = field(default_factory=list)
    shift_ms: float | None = None                    # median of the d of the matched pairs
    spread_ms: float | None = None
    score: float = 0.0
    rival_score: float = 0.0                         # the best score of another hypothesis with as many matched pairs, more than 2 tau away from the shift
    rival_shift_ms: float | None = None


def match_pairs(sounds, events, *, search_ms: float, tau_ms: float) -> Fit:
    """Looks for the shift at which most sounds line up with movement events.

    sounds: [(t_ms, score)] strongest first (the order is the order of matching); events: [(t_ms, z)]. A hypothesis is every (sound, event) pair with |d| <= search_ms
    (d = t_sound - t_event, rounded to a millisecond for that comparison); pairs up to one tolerance beyond the search still count as matches of a hypothesis inside it.
    Returns the best one by (matched pairs, score, the smaller |d|). The RIVAL is the best-scoring other hypothesis that matches as many pairs and lies more than 2 tau from
    the shift (a fit with fewer matched pairs is not a rival: it has the weaker pattern)."""
    pairs: list[tuple[float, int, int]] = []
    reach = search_ms + tau_ms                                  # (a pair just outside the search can still SUPPORT a hypothesis inside it)
    for i, (ts, _) in enumerate(sounds):
        for k, (tm, _) in enumerate(events):
            d = ts - tm
            if abs(d) <= reach:
                pairs.append((d, i, k))
    pairs.sort()
    anchors = [h for h, (d, _, _) in enumerate(pairs) if abs(round(d)) <= search_ms]
    fit = Fit(n_pairs_total=len(anchors))
    if not anchors:
        return fit
    ds = [p[0] for p in pairs]
    weights = [min(1.0, e[1] / Z_FULL) for e in events]
    results: list[tuple[tuple, float, list]] = []           # (key, anchor d, matched [(i, k, d)]) per hypothesis
    for h in anchors:
        d_h = pairs[h][0]
        lo = bisect.bisect_left(ds, d_h - tau_ms)
        hi = bisect.bisect_right(ds, d_h + tau_ms)
        by_sound: dict[int, list[tuple[float, int, float]]] = {}
        for d, i, k in pairs[lo:hi]:
            by_sound.setdefault(i, []).append((abs(d - d_h), k, d))
        used: set[int] = set()
        matched = []
        score = 0.0
        for i in sorted(by_sound):                          # strongest sound first
            for _, k, d in sorted(by_sound[i]):
                if k not in used:
                    used.add(k)
                    matched.append((i, k, d))
                    score += sounds[i][1] * weights[k]
                    break
        results.append(((len(matched), score, -abs(d_h)), d_h, matched))
    best = max(results, key=lambda r: r[0])
    matched = best[2]
    shifts = sorted(m[2] for m in matched)
    fit.pairs = sorted(matched)
    fit.shift_ms = _median(shifts)
    fit.spread_ms = shifts[-1] - shifts[0]
    fit.score = best[0][1]
    far = [r for r in results if abs(r[1] - fit.shift_ms) > 2.0 * tau_ms and r[0][0] == best[0][0]]       # a RIVAL fits as many pairs at a shift that is further than 2 tau away
    if far:
        rival = max(far, key=lambda r: r[0][1])
        fit.rival_score, fit.rival_shift_ms = rival[0][1], rival[1]
    return fit


def others_near(sounds, events, pairs, pad_ms: float) -> tuple[int, int]:
    """(other sounds, other movements) around a match. `pairs` are the matched (sound index, event index, d) of match_pairs. Counts the usable sounds that are NOT part of the
    match and lie within `pad_ms` of the first or last matched sound, and the movement events that are NOT part of it and lie within `pad_ms` of the first or last matched
    movement. This is what tells claps (three sounds, three movements, little else around) from two unrelated bursts that happen to line up: bursts of events
    and of sounds come with leftovers close by, claps do not."""
    if not pairs:
        return 0, 0
    used_s, used_e = {i for i, _, _ in pairs}, {k for _, k, _ in pairs}
    s_t, e_t = [sounds[i][0] for i in used_s], [events[k][0] for k in used_e]
    s_lo, s_hi, e_lo, e_hi = min(s_t) - pad_ms, max(s_t) + pad_ms, min(e_t) - pad_ms, max(e_t) + pad_ms
    return (sum(1 for j, (t, _) in enumerate(sounds) if j not in used_s and s_lo <= t <= s_hi),
            sum(1 for j, (t, _) in enumerate(events) if j not in used_e and e_lo <= t <= e_hi))


def binomial_tail(n: int, p: float, k: int) -> float:
    """P(X >= k) for X ~ Binomial(n, p): the sum of the terms from k up (k <= 0 gives 1). Stable for the small n used here (at most 60)."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    p = min(1.0, max(0.0, p))
    return min(1.0, sum(math.comb(n, x) * p ** x * (1.0 - p) ** (n - x) for x in range(k, n + 1)))


def coincidences(n_sounds: int, n_events: int, stretch_s: float, tau_s: float, n_hypotheses: int, n_matched: int) -> float:
    """How many fits with `n_matched` matched pairs would turn up by coincidence in this search if sounds and movements were unrelated (see the docstring of this file)."""
    if n_sounds < 1 or n_matched < 1 or n_hypotheses < 1:
        return 0.0
    density = n_events / max(stretch_s, 1.0)
    p = 1.0 - math.exp(-2.0 * tau_s * density)
    return n_hypotheses * binomial_tail(n_sounds - 1, p, n_matched - 1)


# ====================================================================================================================================
# the request (validated here so that every test and the route use one definition)
# ====================================================================================================================================
@dataclass(frozen=True)
class Request:
    source: str
    sounds: tuple          # ((t_ms, over_db), ...)
    search_s: float
    track_ids: tuple | None


REQUIRED_FIELDS = ("source", "sounds")
OPTIONAL_FIELDS = ("search_s", "tracks")
FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS


def check_request(body, duration_ms: float | None = None) -> Request:
    """The body of the POST validated: MatchError (a plain sentence, a code) for anything else. {"source": "<name>", "sounds": [{"t_ms", "over_db"}, ... 1 to MAX_SOUNDS],
    "search_s": optional, > 0 and <= 3600 (default 180), "tracks": optional list of track ids}. No other field."""
    if not isinstance(body, dict):
        raise MatchError("The request must be an object with the source and the sounds in it.", "bad_request")
    unknown = [k for k in body if k not in FIELDS]
    if unknown:
        raise MatchError("The request has a part that GazeWake does not know.", "unknown_field")
    missing = [k for k in REQUIRED_FIELDS if k not in body]
    if missing:
        raise MatchError(f"The request needs these parts: {', '.join(missing)}.", "missing_field")
    source = body["source"]
    if not isinstance(source, str) or not source.strip():
        raise MatchError("The source must be the name of an imported file, as the Alignment tab lists it.", "bad_source")
    sounds_in = body["sounds"]
    if not isinstance(sounds_in, list) or not sounds_in:
        raise MatchError("Send at least one sound: the moments of the sounds that may be claps.", "bad_sounds")
    if len(sounds_in) > MAX_SOUNDS:
        raise MatchError(f"Too many sounds: at most {MAX_SOUNDS} can be compared with the movement in one go.", "too_many_sounds")
    sounds = []
    for item in sounds_in:
        if not (isinstance(item, dict) and sorted(item) == ["over_db", "t_ms"]):
            raise MatchError("Each sound needs exactly two numbers: t_ms (when it was heard) and over_db (how far it stood out).", "bad_sounds")
        t, over = item["t_ms"], item["over_db"]
        if not (_num(t) and _num(over)) or not 0.0 <= over <= MAX_OVER_DB:
            raise MatchError("The time of a sound must be a number of milliseconds and how far it stood out a number from 0 to 200.", "bad_sounds")
        if not -1e11 <= t <= 1e11 or (duration_ms is not None and not -MAX_LEAD_MS <= t <= duration_ms + MAX_LEAD_MS):
            raise MatchError("The time of a sound is not within this recording.", "bad_sounds")
        sounds.append((float(t), float(over)))
    search = body.get("search_s", DEFAULT_SEARCH_S)
    if not _num(search) or search <= 0:
        raise MatchError("The search width must be a number of seconds above 0.", "bad_search")
    if search > MAX_SEARCH_S:
        raise MatchError(f"A shift can be at most {MAX_SEARCH_S:g} seconds (one hour) either way, so GazeWake does not search further than that.", "search_too_wide")
    tracks = body.get("tracks")
    if tracks is not None:
        if not (isinstance(tracks, list) and 0 < len(tracks) <= 60 and all(isinstance(i, str) and 0 < len(i) <= 200 for i in tracks)):
            raise MatchError("The signals to read must be a short list of signal names.", "bad_tracks")
        tracks = tuple(tracks)
    return Request(source, tuple(sounds), float(search), tracks)


# ====================================================================================================================================
# the answer
# ====================================================================================================================================
def _round_ms(x: float) -> float:
    return round(x, 3)


def _sentences(shift_s: float | None, n: int, who: str) -> str:
    """The main sentence for a proposed shift (hedged; a plus moves the data later)."""
    size = abs(shift_s)
    if shift_s == 0:
        return f"If these are the same claps, the clock of {who} may already agree with the video's clock. Suggested shift: {_signed(0.0)}."
    side = "behind" if shift_s > 0 else "ahead of"
    way = "later" if shift_s > 0 else "earlier"
    return (f"If these are the same claps, the clock of {who} may be about {_plain(size)} seconds {side} the video's clock, so its data would move {_plain(size)} seconds {way}. "
            f"Suggested shift: {_signed(shift_s)}.")


def analyse(tracks, sounds, *, search_s: float = DEFAULT_SEARCH_S, track_ids=None, who: str = "the other device") -> dict:
    """Looks for the shift of ONE imported source from its raw tracks (session.tracks) and the sounds that may be claps.

    tracks: the tracks of that source (objects with id, label, unit, kind, t_ms, v). sounds: [(t_ms, over_db)] on the clock of the recording. Returns the answer dict (the
    route adds source, label, current_shift_s, alignment_revision); raises MatchError for a source that cannot be searched. Every float in the answer is finite."""
    inspection = inspect_tracks(tracks)
    if inspection.reason is not None or not inspection.usable:
        raise MatchError(inspection.reason or "This file has no movement signal that GazeWake can look at.", inspection.code or "too_slow")
    chosen = choose_tracks(inspection.usable, track_ids)
    t_ms = chosen[0].t_ms
    columns = [t.v for t in chosen]
    period_ms = float(inspection.period_ms)
    tau_ms = tolerance_s(period_ms) * 1000.0
    res_s = resolution_s(period_ms)
    search_ms = float(search_s) * 1000.0
    ranked = sorted(((t, sound_score(o)) for t, o in sounds), key=lambda s: (-s[1], s[0]))[:USE_SOUNDS]
    usable_sounds = [s for s in ranked if s[1] >= SOUND_SCORE_MIN]
    base = {
        "confidence": "none", "status": "none", "shift_s": None, "spread_s": None, "resolution_s": res_s, "tolerance_s": round(tau_ms / 1000.0, 3), "search_s": float(search_s),
        "rate_hz": round(float(inspection.rate_hz), 3), "matched": [], "motion_events": [], "tracks": [{"id": t.id, "label": t.label} for t in chosen],
        "alternatives": {"sounds": len(usable_sounds), "events": 0, "pairs": 0, "rival_shift_s": None, "runner_up_ratio": None, "coincidences_expected": 0.0, "others_near": 0},
        "parameters": dict(THRESHOLDS), "notes": [OFFSET_NOTE, STATIC_NOTE],
    }

    def none(reason: str, **alt) -> dict:
        out = dict(base, confidence_reason=reason, text=reason)
        out["alternatives"] = {**base["alternatives"], **alt}
        return out

    if not usable_sounds:
        return none("None of the sounds stands out enough to be compared with a movement.")
    first, last = t_ms[0], t_ms[len(t_ms) - 1]
    lo = max(min(s[0] for s in usable_sounds) - search_ms, first)
    hi = min(max(s[0] for s in usable_sounds) + search_ms, last)
    if lo > hi:
        return none(f"The times in this file are more than {_plain(search_s)} seconds away from these sounds, so no shift within that limit can line them up.")
    scan = motion_events(t_ms, columns, lo - tau_ms, hi + tau_ms, period_ms)         # (one tolerance more on both sides: a pair at the edge of the search is still a pair)
    if not scan.events:
        return none("No sharp movement was found in this file near the time of these sounds, so there is nothing to line the sounds up with.", events=0)
    fit = match_pairs(usable_sounds, scan.events, search_ms=search_ms, tau_ms=tau_ms)
    base["alternatives"] = {**base["alternatives"], "events": scan.n_found, "pairs": fit.n_pairs_total}
    base["motion_events"] = [{"t_file_ms": _round_ms(t), "z": z} for t, z in sorted(scan.events, key=lambda e: -e[1])[:SHOWN_EVENTS]]
    if fit.shift_ms is None:
        return none(f"No sound and movement fit with a shift of {_plain(search_s)} seconds or less.", events=scan.n_found, pairs=0)
    shift_s = round(fit.shift_ms / 1000.0, 2) + 0.0
    if abs(shift_s) > alignment.MAX_SHIFT_S:
        return none(f"The best fit would need a shift of more than {alignment.MAX_SHIFT_S:g} seconds (one hour). GazeWake does not propose a shift that large.", events=scan.n_found,
                    pairs=fit.n_pairs_total)
    n = len(fit.pairs)
    spread_s = round(fit.spread_ms / 1000.0, 3)
    ratio = None if fit.rival_score <= 0 else round(fit.score / fit.rival_score, 2)
    stretch_s = max((hi - lo) / 1000.0, 1.0)
    expected = coincidences(len(usable_sounds), scan.n_found, stretch_s, tau_ms / 1000.0, fit.n_pairs_total, n)
    rival_shift_s = None if fit.rival_shift_ms is None else round(fit.rival_shift_ms / 1000.0, 2)
    extra_sounds, extra_events = others_near(usable_sounds, scan.events, fit.pairs, ISOLATION_PAD_S * 1000.0)
    crowd = extra_sounds + extra_events
    # ---- the confidence: ordinal, with the reason in words
    if n < 2:
        confidence = "unclear"
        reason = ("Unclear: only one sound and one movement fit, and a single pair can fit by coincidence. With two or three claps the fit can be clear "
                  "(for example three claps with uneven gaps).")
    elif fit.spread_ms > tau_ms:
        confidence = "unclear"
        reason = f"Unclear: the matched pairs differ by {_plain(spread_s)} seconds from each other, more than the {_plain(tau_ms / 1000.0)} seconds that GazeWake allows."
    elif ratio is not None and (n == 2 or ratio < RIVAL_RATIO_MIN):
        confidence = "unclear"
        where = "" if rival_shift_s is None else f" ({_signed(rival_shift_s)})"
        reason = f"Unclear: another shift{where} fits the same number of sounds ({n}), so GazeWake cannot tell which one belongs to the claps."
    elif expected >= COINCIDENCE_MAX:
        confidence = "unclear"
        reason = ("Unclear: there are so many sounds and movements close together that a fit like this could turn up by coincidence. "
                  "Fewer other sounds and movements, or more claps, would make it clearer.")
    elif crowd > ISOLATION_MAX_SHARE * n:
        confidence = "unclear"
        reason = (f"Unclear: besides the {n} sounds and {n} movements that fit, {extra_sounds} other sounds and {extra_events} other movements lie close to them, so the fit could "
                  "be two unrelated bursts that happen to line up. Claps with little else around them would make it clearer.")
    else:
        confidence = "clear"
        rival_text = ("no other shift fits more sounds" if rival_shift_s is None else
                      f"another shift ({_signed(rival_shift_s)}) fits as many sounds, but much more weakly")
        reason = (f"Clear: {n} sounds and {n} movements fit with the same shift, their shifts are within {_plain(max(spread_s, 0.01))} seconds of each other, {rival_text}, "
                  "and little else lies close to them. It is still a guess that needs checking by eye.")
    matched = []
    for i, k, d in fit.pairs:
        matched.append({"t_video_ms": _round_ms(usable_sounds[i][0]), "t_file_ms": _round_ms(scan.events[k][0]), "shift_s": round(d / 1000.0, 3), "sound_score": round(usable_sounds[i][1], 3),
                        "motion_z": scan.events[k][1]})
    text = _sentences(shift_s, n, who) + f" The method can only tell times apart to about {_plain(res_s)} seconds."
    out = dict(base, status="suggestion", shift_s=shift_s, spread_s=spread_s, confidence=confidence, confidence_reason=reason, text=text, matched=matched)
    out["alternatives"] = {**base["alternatives"], "rival_shift_s": rival_shift_s, "runner_up_ratio": ratio, "coincidences_expected": float(f"{expected:.3g}"),
                             "others_near": crowd}
    if not all_finite(out):
        raise MatchError("The numbers in this file could not be worked with.", "unusable_numbers")
    return out
