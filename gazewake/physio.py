"""Skin conductance responses and beat-interval measures (docs/FEATURES_SPEC.md, Statistics, part C): pure maths, no file, no network, no other gazewake
module than stats.py, standard library only.

BUILT ON MADE-UP FILES. Nothing here has been run on a real skin conductance file or a real file of beat intervals: the pilot wristband folders hold only
per-minute processed values, so no such file exists yet. The settings below are textbook-style starting points, not values checked on real data. The feature is
DORMANT: it does nothing and shows nothing until a signals file with a suitable column exists (gazewake/api_physio.py).

    eda(times, values, ...)                        level numbers, and responses where the signal is fast enough (2 values per second or more)
    ibi(times, values, unit, ...)                  SDNN, RMSSD and pNN50 of beat-to-beat intervals (never of a heart rate)
    check_beats(times, values, unit)               is this series made of beat intervals? (the test the candidates and the route share)
    unit_kind, eda_name, heart_rate_name, ibi_name       what a unit or a column title says

Times are SECONDS (video time: since the start of the recording, after the shifts of the Alignment tab); values are microsiemens (EDA) or seconds / milliseconds
(beat intervals). Every number in a result is finite or None, so the result is JSON-ready. A request the maths cannot answer raises PhysioError(code, sentence).

SKIN CONDUCTANCE (eda)
  1. Samples outside the stretch are not used. A value that is not a number, below 0 or above 100 microsiemens is left out and counted.
  2. The level numbers (n, missing, mean, SD, median, quartiles, lowest, highest) are those of the valid samples as recorded (stats.describe), always, at any rate.
  3. Responses are looked for only if the typical step between valid samples is at most 0.5 s (2 values per second or more; 5 % allowed for a logger whose clock
     wobbles). Slower data (1 value per second) get the level numbers and a plain refusal for the responses.
  4. The noise is estimated from the differences of neighbouring samples and of samples 2 s apart (the larger estimate is used, so that slowly wandering noise is not
     mistaken for a quiet signal): sigma = 1.4826 x MAD(differences) / sqrt(2). It is the noise of ONE value, not the SD of the differences. A response is counted only if its
     amplitude is at least the FLOOR = max(threshold, 5 x sigma). The threshold is a parameter (default 0.05 microsiemens, inside the 0.01 to 0.05 range that is often
     quoted; the exact figure of the literature was only seen second-hand), and sigma and the floor are reported.
  5. The samples are put on a regular grid of at most 16 per second (linear interpolation over gaps of at most 2 s; a longer gap stays empty and is not valid time),
     then smoothed by a centred moving average of about 1 s.
  6. A response is a rise to a local maximum of the smoothed signal. Looking back from the peak over at most `max_rise_s` (default 5 s), without passing a higher
     point, the steepest rise is found; its tangent meets the lowest level before it at the ONSET. The AMPLITUDE is worked out from the grid values themselves (the
     smoothing flattens a top by a few per cent): the mean around the peak (0.5 s each side) minus the mean of the 2 s to 0.3 s before the onset, minus the climb of the
     baseline between those two places (the median step over 30 s, used only when it climbs: a steady rise of the baseline, for example from sweating, is not a response).
     A rise counts if the smoothed signal shows at least 85 % of the floor, the amplitude reaches the floor, the rise lasts at least 0.5 s, and within 10 s the signal falls
     back by at least a quarter of the amplitude (a bump on a climbing baseline, or on top of a step of the baseline, does not). A peak within 1 s of missing data is
     dropped (and counted), and so is a peak whose fall cannot be seen because the data stop at a gap within 10 s after it (a step of the baseline followed by missing data
     looks the same); only the end of the stretch or of the recording is given the benefit of the doubt. A baseline that climbs faster than about 0.01 microsiemens per second (0.6 per minute) can still add extra responses and hide weak ones.
  7. Responses that overlap are ONE response here: a rise that begins before the earlier response has peaked is merged into it, so the count is a LOWER BOUND, and
     a response hidden in the tail of a bigger one is not seen. A sudden jump or spike from movement can be counted as a response; GazeWake cannot tell the two apart.
  8. Half-recovery: the time from the peak until the signal has fallen to half its amplitude above the onset level, looked for up to 10 s; else None.
  9. Responses per minute = count / VALID minutes (grid points with a value x step); None below 30 s of valid data.
 A rising level may come from sweating to cool down, from movement or from the weather: SWEAT_SENTENCE is part of every answer.

BEAT INTERVALS (ibi)
  Only a series of beat intervals (unit s or ms, typical interval 0.3 to 2 s, and the time from one row to the next matching the stated interval) qualifies; a heart
  rate column (beats per minute, one value per second) never does. An interval is dropped when it is outside 300 to 2000 ms, when it is more than 20 % from the
  median of the five intervals around it, or when the time to its neighbouring row does not match it within 25 %. A difference is formed only between two
  neighbouring valid intervals. Rows spaced (nearly) evenly in time, whose values mostly differ from that spacing, are a fixed clock (for example one row per second),
  not beats: the middle half of their time steps spans at most 5 % of the typical step (a logger whose time stamps wobble by a few tens of milliseconds is still a clock),
  and the value of most rows differs from the step by more than 1 %. SDNN = sample SD of the valid intervals (n - 1); RMSSD = root mean square of the neighbouring differences; pNN50 = the share of
  the differences ABOVE 50 ms (a difference of exactly 50 ms does not count). The numbers are given only with at least 30 valid intervals, 60 s covered and at most
  20 % dropped; otherwise they are None with the reason. Only time-domain measures; no frequency measure (LF/HF), no beat detection from a raw pulse wave.
  Wording: "variation between beats". From a wrist pulse sensor this is pulse-rate variability, which can disagree with ECG-based heart-rate variability while moving.
"""
from __future__ import annotations

import bisect
import math
import re

from . import stats

MIN_RATE_HZ = 2.0                    # responses are looked for at 2 values per second or more
RATE_TOLERANCE = 1.05                # ... the typical step may be up to 0.5 s x 1.05 (a logger whose time stamps wobble: the median step of such a clock is a little off)
THRESHOLD_US = 0.05                  # default response threshold, microsiemens
THRESHOLD_RANGE = (0.01, 1.0)
NOISE_FACTOR = 5.0                   # the floor is at least this many noise SDs
MIN_RISE_S = 0.5
MAX_RISE_S = 5.0                     # default
MAX_RISE_RANGE = (1.0, 15.0)
SMOOTH_S = 1.0                       # about; the window is an odd number of grid points
DETREND_S = 30.0                     # the climb of a slow baseline is the median step over this many seconds
LOOSE = 0.85                         # the smoothed signal must show a rise of at least this share of the floor (the smoothing flattens the top by a few per cent)
FALL_FRACTION = 0.25                 # a response must be followed, within RECOVERY_S, by a fall of at least this share of its amplitude
MAX_GAP_S = 2.0                      # a gap this long or shorter is bridged by a straight line
GAP_MARGIN_S = 1.0                   # a peak this close to missing data is dropped
RECOVERY_S = 10.0
MIN_VALID_S = 30.0                   # no rate per minute below this much valid time
RANGE_US = (0.0, 100.0)              # a value outside this is left out
MAX_GRID_HZ = 16.0
MAX_SAMPLES = 600_000                # most samples of one stretch (a bigger stretch is refused: choose a shorter one)
MAX_EVENTS = 500
MIN_GRID_POINTS = 8
FIRST_DIFF_GAP = 1.5                 # differences across a gap longer than this many typical steps are not used for the noise
NOISE_LAG_S = 2.0                    # the noise is also estimated from values this far apart (slowly wandering noise)

BEAT_MIN_MS, BEAT_MAX_MS = 300.0, 2000.0
BEAT_NEIGHBOUR = 0.20                # an interval more than 20 % from the median of the five around it is dropped
BEAT_TIMING = 0.25                   # the time to the neighbouring row must match the stated interval within 25 %
BEAT_CONSISTENT = 0.80               # share of rows whose timing matches, for a series to count as beats
EVEN_STEP_SHARE = 0.05               # rows are "evenly spaced" (a fixed clock) when the middle half of their time steps spans at most this share of the typical step
PNN_LIMIT_MS = 50.0
MIN_INTERVALS = 30
MIN_COVERED_S = 60.0
MAX_ARTEFACT_SHARE = 0.20
SHORT_WINDOW_S = 300.0
MAX_BEATS = 200_000

# ---------------------------------------------------------------------------------------------------------------------------------
# sentences (module constants, like stats.py; tests lint every one)
# ---------------------------------------------------------------------------------------------------------------------------------
NOT_SEEN_SENTENCE = ("GazeWake built this on made-up files and has not yet seen a real skin conductance file or a real file of beat intervals, "
                     "so its settings are untested on real data.")
SWEAT_SENTENCE = ("A rising level may come from sweating to cool down, from movement or from the weather. "
                  "These numbers say nothing about what the person experienced.")
LOWER_BOUND_SENTENCE = ("Responses that overlap are counted as one, and a response hidden in the tail of an earlier one is not seen, "
                        "so the number of responses is a lower bound: the true number may be higher.")
MOVEMENT_SENTENCE = ("Movement can look like a response. GazeWake cannot tell the two apart, so a sudden jump may be counted.")
LEVEL_SENTENCE = "The level numbers are those of the samples as recorded, not smoothed."
NOISE_SENTENCE = ("The smallest rise counted is worked out from how much the signal wobbles from one value to the next and over about two seconds. "
                  "A signal that drifts more slowly than that can show rises that are not responses.")
TOO_SLOW_SENTENCE = ("Responses are not looked for: this signal has fewer than 2 values per second, and a response needs about 2 values per second or more to be seen. "
                     "The level numbers are given.")
TOO_FEW_SENTENCE = "Responses are not looked for: there are too few valid values in this stretch."
NO_RATE_SENTENCE = "No rate per minute is given: less than 30 seconds of valid data."
SHORT_WINDOW_SENTENCE = "This is a short window (under 5 minutes); compare only windows of the same length."
PULSE_SENTENCE = ("If the beats come from a wrist pulse sensor, this is pulse-rate variability, which can disagree with the variability of an ECG while the person moves.")
VARIATION_SENTENCE = "These numbers describe the variation between beats."
UNIT_SENTENCE = ("The unit of this signal is not stated as microsiemens. Tick the box to say that it is, and GazeWake will use the numbers as microsiemens.")
HEART_RATE_SENTENCE = ("This signal looks like a heart rate (beats per minute, or one value per second). "
                       "Beat-to-beat measures need the time between single beats, which a heart rate cannot give.")
BEAT_UNIT_SENTENCE = ("The unit of this signal is not seconds or milliseconds, so it is not read as beat intervals. "
                      "Put the unit in square brackets in the title of the column, for example IBI [ms].")
NOT_BEATS_SENTENCE = ("The typical value of this signal is not a beat interval (a beat interval is between 0.3 and 2 seconds), so it is not read as beat intervals.")
NOT_BEAT_TIMES_SENTENCE = ("The time from one row to the next does not match the stated intervals, so the rows were taken on a fixed clock (for example once per second) "
                           "and not at each beat. Beat-to-beat measures need one row per beat.")
FIXED_CLOCK_SENTENCE = ("The rows of this signal are spaced evenly in time while their values differ, so they were taken on a fixed clock and not at each beat. "
                        "Beat-to-beat measures need one row per beat.")
TOO_FEW_BEATS_SENTENCE = "There are too few rows in this stretch to say whether they are beat intervals."
GATE_COUNT_SENTENCE = "The numbers are not given: fewer than 30 valid intervals."
GATE_TIME_SENTENCE = "The numbers are not given: less than 60 seconds are covered."
GATE_ARTEFACT_SENTENCE = "The numbers are not given: more than 20 % of the intervals were dropped."
OUTSIDE_SENTENCE = "This signal is outside this recording: none of its times fall inside the recording."
NO_STRETCH_DATA_SENTENCE = "This signal has no valid values in the chosen stretch."

ALL_SENTENCES = (NOT_SEEN_SENTENCE, SWEAT_SENTENCE, LOWER_BOUND_SENTENCE, MOVEMENT_SENTENCE, LEVEL_SENTENCE, NOISE_SENTENCE, TOO_SLOW_SENTENCE, TOO_FEW_SENTENCE, NO_RATE_SENTENCE,
                 SHORT_WINDOW_SENTENCE, PULSE_SENTENCE, VARIATION_SENTENCE, UNIT_SENTENCE, HEART_RATE_SENTENCE, BEAT_UNIT_SENTENCE, NOT_BEATS_SENTENCE,
                 NOT_BEAT_TIMES_SENTENCE, FIXED_CLOCK_SENTENCE, TOO_FEW_BEATS_SENTENCE, GATE_COUNT_SENTENCE, GATE_TIME_SENTENCE, GATE_ARTEFACT_SENTENCE,
                 OUTSIDE_SENTENCE, NO_STRETCH_DATA_SENTENCE)


class PhysioError(ValueError):
    """The maths cannot answer: `code` is a short snake_case word, the message a plain sentence."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ---------------------------------------------------------------------------------------------------------------------------------
# what a title or a unit says
# ---------------------------------------------------------------------------------------------------------------------------------
_WORDS = re.compile(r"[^a-z0-9]+")
_EDA_NAME = re.compile(r"\b(?:eda|gsr|electrodermal|conductance|scl|scr)\b")
_HR_NAME = re.compile(r"\b(?:hr|heart|heartrate|pulse|bpm)\b")
_IBI_NAME = re.compile(r"\b(?:ibi|ibis|nn|rr|interbeat|inter|beat|beats|interval|intervals)\b")


def _words(*texts) -> str:
    return " " + _WORDS.sub(" ", " ".join(str(t) for t in texts if t).lower()).strip() + " "


def unit_kind(unit) -> str:
    """"uS" (microsiemens), "s", "ms", "bpm" (a rate of beats), "" (no unit stated) or "other". Microsiemens is recognised by its capital S ("uS", "µS") or by the word; a small
    "us" or "µs" is microseconds (or nothing GazeWake knows), so it is "other" and the person is asked to confirm."""
    raw = str(unit or "").strip().replace("µ", "u").replace("μ", "u").replace(" ", "")
    u = raw.lower()
    if not u:
        return ""
    if raw == "uS" or u in ("microsiemens", "microsiemen", "usiemens", "usiemen"):
        return "uS"
    if u in ("s", "sec", "secs", "second", "seconds"):
        return "s"
    if u in ("ms", "msec", "msecs", "millisecond", "milliseconds"):
        return "ms"
    if "bpm" in u or u in ("hr", "/min", "1/min", "beats/min", "beats/minute", "perminute"):
        return "bpm"
    return "other"


def eda_name(*texts) -> bool:
    """True when a column title or id says skin conductance (EDA, GSR, electrodermal, conductance)."""
    return _EDA_NAME.search(_words(*texts)) is not None


def heart_rate_name(*texts) -> bool:
    return _HR_NAME.search(_words(*texts)) is not None


def ibi_name(*texts) -> bool:
    return _IBI_NAME.search(_words(*texts)) is not None


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def _median(xs):
    """Median of a list that is already sorted."""
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def _num(x):
    return None if x is None or isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) else float(x)


def _clean(obj):
    """The same value with every NaN or infinity replaced by None (a result must be JSON-ready)."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def _level(raw) -> dict:
    d = stats.describe(raw)
    return {k: d[k] for k in ("n", "missing", "mean", "sd", "median", "q1", "q3", "min", "max")}


def _spread(xs) -> dict:
    """{n, mean, median, min, max} of a list of numbers (None where there is no number)."""
    if not xs:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
    d = stats.describe(xs)
    return {"n": d["n"], "mean": d["mean"], "median": d["median"], "min": d["min"], "max": d["max"]}


# ---------------------------------------------------------------------------------------------------------------------------------
# skin conductance
# ---------------------------------------------------------------------------------------------------------------------------------
def typical_step(times) -> float | None:
    """The median step in seconds between neighbouring finite, increasing times (None for fewer than 3 times)."""
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if len(gaps) < 2:
        return None
    gaps.sort()
    return _median(gaps)


def fast_enough(step) -> bool:
    """True when a typical step of `step` seconds means 2 values per second or more."""
    return step is not None and step <= (1.0 / MIN_RATE_HZ) * RATE_TOLERANCE


def _cut(times, values, lo, hi):
    """(ts, vs, raw, counts): the valid samples of the stretch [lo, hi] (increasing times; value in range), the values of every sample in the stretch (None where
    not valid, for the level numbers), and how many samples were in the stretch and why some were left out."""
    ts: list[float] = []
    vs: list[float] = []
    raw: list = []
    n_in = n_nan = n_range = n_order = 0
    last = -math.inf
    lo_us, hi_us = RANGE_US
    for t, x in zip(times, values):
        if not math.isfinite(t) or t < lo or t > hi:
            continue
        n_in += 1
        if n_in > MAX_SAMPLES:
            raise PhysioError("too_many_samples", "This stretch holds too many values to work out at once. Choose a shorter stretch.")
        if not math.isfinite(x):
            n_nan += 1
            raw.append(None)
            continue
        if x < lo_us or x > hi_us:
            n_range += 1
            raw.append(None)
            continue
        if t <= last:
            n_order += 1
            raw.append(None)
            continue
        last = t
        ts.append(t)
        vs.append(x)
        raw.append(x)
    return ts, vs, raw, {"samples": n_in, "not_a_number": n_nan, "out_of_range": n_range, "repeated_time": n_order}


def _noise(ts, vs, step) -> float:
    """The noise of one value, sigma = 1.4826 x MAD(differences) / sqrt(2), worked out from the differences between a value and the one NOISE_LAG_S (2 s) later as well as
    from neighbouring values, and the LARGER of the two is used. For noise that is independent from value to value the two agree. Noise that wanders slowly (a poor contact
    of an electrode) changes little from one value to the next but a lot in two seconds: neighbours alone would call such a signal quiet. Differences across a gap are not used."""
    best = 0.0
    n = len(vs)
    for lag in (1, max(2, int(round(NOISE_LAG_S / step)))):
        if lag >= n - 3:
            continue
        limit = FIRST_DIFF_GAP * step * lag
        d = [vs[i + lag] - vs[i] for i in range(n - lag) if ts[i + lag] - ts[i] <= limit]
        if len(d) < 4:
            continue
        d.sort()
        med = _median(d)
        dev = sorted(abs(x - med) for x in d)
        best = max(best, 1.4826 * _median(dev) / math.sqrt(2.0))
    return best


def _grid(ts, vs, dt):
    """Values on the grid ts[0] + k x dt: a straight line between neighbouring samples when they are at most MAX_GAP_S apart, else NaN."""
    n = len(ts)
    t0 = ts[0]
    count = int((ts[-1] - t0) / dt + 1e-9) + 1
    out = [math.nan] * count
    eps = 1e-9
    j = 0
    for k in range(count):
        g = t0 + k * dt
        while j + 1 < n and ts[j + 1] <= g + eps:
            j += 1
        tj = ts[j]
        if abs(g - tj) <= eps:
            out[k] = vs[j]
        elif j + 1 < n and ts[j + 1] - tj <= MAX_GAP_S + eps:
            out[k] = vs[j] + (vs[j + 1] - vs[j]) * (g - tj) / (ts[j + 1] - tj)
    return out


def _smooth(y, half):
    """Centred moving average over 2 x half + 1 grid points; empty grid points are skipped and stay empty."""
    n = len(y)
    total = [0.0] * (n + 1)
    count = [0] * (n + 1)
    for i, x in enumerate(y):
        ok = x == x
        total[i + 1] = total[i] + (x if ok else 0.0)
        count[i + 1] = count[i] + (1 if ok else 0)
    out = [math.nan] * n
    for i in range(n):
        if y[i] == y[i]:
            a, b = max(0, i - half), min(n, i + half + 1)
            out[i] = (total[b] - total[a]) / (count[b] - count[a])
    return out


def _runs(s):
    """[(a, b)] inclusive index ranges of grid points that have a value."""
    out = []
    a = None
    for i, x in enumerate(s):
        if x == x:
            if a is None:
                a = i
        elif a is not None:
            out.append((a, i - 1))
            a = None
    if a is not None:
        out.append((a, len(s) - 1))
    return out


def _local_maxima(s, a, b):
    """Indexes of the local maxima strictly inside [a, b]; a flat top counts once (its middle)."""
    out = []
    i = a + 1
    while i < b:
        if s[i] > s[i - 1]:
            j = i
            while j + 1 <= b and s[j + 1] == s[i]:
                j += 1
            if j + 1 <= b and s[j + 1] < s[i]:
                out.append((i + j) // 2)
            i = j + 1
        else:
            i += 1
    return out


def _rolling_median(x, half):
    """For every index i, the median of the numbers among x[i - half .. i + half] (NaN is skipped); NaN where there is none."""
    n = len(x)
    window: list[float] = []
    out = [math.nan] * n
    lo, hi = 0, -1
    for i in range(n):
        want_hi, want_lo = min(n - 1, i + half), max(0, i - half)
        while hi < want_hi:
            hi += 1
            if x[hi] == x[hi]:
                bisect.insort(window, x[hi])
        while lo < want_lo:
            if x[lo] == x[lo]:
                del window[bisect.bisect_left(window, x[lo])]
            lo += 1
        if window:
            out[i] = _median(window)
    return out


def _climb(s, dt):
    """For every grid point the rate at which the signal climbs around it (per grid point): the MEDIAN step over DETREND_S seconds. A response rises for a moment and
    falls back slowly, so it hardly moves that median; a steady climb of the baseline (sweating) is the median. NaN where there is no step."""
    n = len(s)
    step = [math.nan] * n
    for i in range(n - 1):
        if s[i] == s[i] and s[i + 1] == s[i + 1]:
            step[i] = s[i + 1] - s[i]
    return _rolling_median(step, max(1, int(round(DETREND_S / dt)) // 2))


def _rise(s, a, p, reach, floor, climb=0.0):
    """(onset index, amplitude) of the rise that ends in the local maximum p, or None. Looks back at most `reach` points, never past a higher point; the steepest
    rise is found, and its tangent meets the lowest level before it at the onset."""
    lo = max(a, p - reach)
    if s[p] - min(s[lo:p + 1]) < LOOSE * floor:
        return None
    left = lo
    top = s[p]
    for k in range(p - 1, lo - 1, -1):
        if s[k] > top:
            left = k + 1
            break
    if p - left < 2:
        return None
    steep = max(range(left + 1, p), key=lambda k: s[k + 1] - s[k - 1])
    slope = (s[steep + 1] - s[steep - 1]) / 2.0                      # per grid point
    if slope <= 0.0:
        return None
    base = min(s[left:steep + 1])
    onset = steep - (s[steep] - base) / slope
    onset = min(float(steep), max(float(left), onset))
    index = int(round(onset))
    return index, s[p] - s[index] - climb * (p - index)              # the climb of the baseline during the rise is not part of the response


def _mean_valid(y, a, b):
    """Mean of the grid values y[a .. b] (clamped to the grid, empty points skipped), or None."""
    xs = [x for x in y[max(0, a):max(0, b + 1)] if x == x]
    return math.fsum(xs) / len(xs) if xs else None


def _amplitude(y, p, onset, dt, climb):
    """The amplitude of a response from the grid values themselves (not the smoothed signal, whose averaging flattens the top by a few per cent): the mean around the
    peak (0.5 s each side) minus the mean of the 2 s to 0.3 s before the onset, minus the climb of the baseline between those two places. None when there is no value
    before the onset to compare with."""
    k = max(1, int(round(0.5 / dt)))
    a, b = onset - int(round(2.0 / dt)), onset - int(round(0.3 / dt))
    peak, base = _mean_valid(y, p - k, p + k), _mean_valid(y, a, b)
    if peak is None or base is None:
        return None
    return peak - base - climb * (p - (a + b) / 2.0)


def _eda_responses(s, y, dt, floor, max_rise_s, rate):
    """Responses of the smoothed grid `s`: (list of dicts, dropped near a gap, peaks merged). Times are grid indexes here."""
    reach = max(2, int(round(max_rise_s / dt)))
    margin = max(1, int(math.ceil(GAP_MARGIN_S / dt - 1e-9)))
    holes = [0] * (len(s) + 1)
    for i, x in enumerate(s):
        holes[i + 1] = holes[i] + (0 if x == x else 1)
    found = []
    dropped = 0
    for a, b in _runs(s):
        if b - a < 4:
            continue
        for p in _local_maxima(s, a, b):
            climb = max(0.0, rate[p]) if rate[p] == rate[p] else 0.0          # only a baseline that CLIMBS is corrected (a long tail falls: that is the response)
            got = _rise(s, a, p, reach, floor, climb)
            if got is None:
                continue
            onset, smooth_amp = got
            better = _amplitude(y, p, onset, dt, climb)
            amp = smooth_amp if better is None else better
            if smooth_amp < LOOSE * floor or amp < floor or (p - onset) * dt < MIN_RISE_S - 1e-9:
                continue
            lo, hi = max(0, onset - margin), min(len(s) - 1, p + margin)
            if holes[hi + 1] - holes[lo] > 0:
                dropped += 1
                continue
            verdict = _recovers(s, p, amp, dt, b, climb, len(s) - 1)
            if verdict == "gap":                                    # the data stop at a gap before the fall could be seen: not counted (it could be a step of the baseline)
                dropped += 1
                continue
            if verdict == "no":
                continue
            found.append([onset, p, amp])
    found.sort(key=lambda r: r[1])
    merged = 0
    out: list[list] = []
    for onset, p, amp in found:
        if out and onset <= out[-1][1]:                             # the rise began before the earlier response had peaked: one response
            first = min(onset, out[-1][0])
            better = _amplitude(y, p, first, dt, max(0.0, rate[p]) if rate[p] == rate[p] else 0.0)
            out[-1] = [first, p, s[p] - s[first] if better is None else better]
            merged += 1
        else:
            out.append([onset, p, amp])
    return out, dropped, merged


def _recovers(s, p, amp, dt, end, climb=0.0, last_index=None):
    """"yes" when the signal, minus the climb of its baseline, falls at least FALL_FRACTION of `amp` below the peak within RECOVERY_S. "no" when it does not. "gap" when the
    run of valid data ends at a gap (`end` is not the last grid point) less than RECOVERY_S after the peak and the fall was not seen before it: the fall cannot be judged, and a
    step of the baseline followed by missing data looks exactly like this, so GazeWake does not count it. "yes" also when the whole series ends before the fall can be judged
    (`end` is `last_index`: the end of the stretch or of the recording). A bump on a climbing baseline, or on top of a step of the baseline, is not followed by such a fall,
    which is how it is told from a response."""
    target = s[p] - FALL_FRACTION * amp
    reach = int(RECOVERY_S / dt)
    last = min(end, p + reach)
    for j in range(p + 1, last + 1):
        if s[j] - climb * (j - p) <= target:
            return "yes"
    if last >= end and end - p < reach:
        return "yes" if end == (len(s) - 1 if last_index is None else last_index) else "gap"
    return "no"


def _half_recovery(s, onset, p, amp, dt, run_end):
    target = s[onset] + amp / 2.0
    for j in range(p + 1, min(run_end, p + int(RECOVERY_S / dt)) + 1):
        if s[j] != s[j]:
            return None
        if s[j] <= target:
            return (j - p) * dt
    return None


def eda(times, values, *, window=None, threshold=THRESHOLD_US, max_rise_s=MAX_RISE_S) -> dict:
    """Level numbers and, where the signal is fast enough, the responses of one skin conductance signal (microsiemens) in the stretch `window` = (start, end) seconds
    (default: all). Raises PhysioError for a threshold or a longest rise outside the allowed range, a stretch of more than MAX_SAMPLES values or a window whose end is
    not after its start. Result:

      {"parameters": {"threshold", "noise_factor", "min_rise_s", "max_rise_s", "smoothing_s", "max_gap_s", "gap_margin_s", "recovery_search_s", "min_valid_s",
                      "range": [low, high], "min_rate_hz"},
       "samples": {"in_stretch", "valid", "not_a_number", "out_of_range", "repeated_time"},
       "level": {"n", "missing", "mean", "sd", "median", "q1", "q3", "min", "max"},
       "rate": {"step_s", "hz"},                                   the typical step between valid samples (None if there are fewer than 3 samples)
       "quality": {"valid_s", "span_s", "noise_sd", "floor", "floor_set_by": "threshold" | "noise" | None, "dropped_near_gap", "peaks_merged"},
       "detection": {"ran": bool, "code": None | "too_slow" | "too_few", "reason": None | sentence},
       "responses": None | {"count", "count_is_lower_bound": True, "per_minute", "per_minute_reason", "amplitude": {n, mean, median, min, max},
                            "rise_s": {...}, "half_recovery_s": {...}, "events": [{"onset_s", "peak_s", "amplitude", "rise_s", "half_recovery_s"}],
                            "events_total", "events_shown"}}
    """
    lo, hi = (-math.inf, math.inf) if window is None else (float(window[0]), float(window[1]))
    if not hi > lo:
        raise PhysioError("bad_stretch", "The end of the stretch must come after its start.")
    thr = _num(threshold)
    if thr is None or not THRESHOLD_RANGE[0] <= thr <= THRESHOLD_RANGE[1]:
        raise PhysioError("bad_threshold", f"The threshold must be a number between {THRESHOLD_RANGE[0]:g} and {THRESHOLD_RANGE[1]:g} microsiemens.")
    rise = _num(max_rise_s)
    if rise is None or not MAX_RISE_RANGE[0] <= rise <= MAX_RISE_RANGE[1]:
        raise PhysioError("bad_max_rise", f"The longest rise must be a number between {MAX_RISE_RANGE[0]:g} and {MAX_RISE_RANGE[1]:g} seconds.")
    ts, vs, raw, counts = _cut(times, values, lo, hi)
    out = {
        "parameters": {"threshold": thr, "noise_factor": NOISE_FACTOR, "min_rise_s": MIN_RISE_S, "max_rise_s": rise, "smoothing_s": SMOOTH_S, "max_gap_s": MAX_GAP_S,
                       "gap_margin_s": GAP_MARGIN_S, "climb_window_s": DETREND_S, "fall_fraction": FALL_FRACTION, "recovery_search_s": RECOVERY_S, "min_valid_s": MIN_VALID_S, "range": list(RANGE_US), "min_rate_hz": MIN_RATE_HZ},
        "samples": {"in_stretch": counts["samples"], "valid": len(vs), "not_a_number": counts["not_a_number"], "out_of_range": counts["out_of_range"],
                    "repeated_time": counts["repeated_time"]},
        "level": _level(raw),
        "rate": {"step_s": None, "hz": None},
        "quality": {"valid_s": 0.0, "span_s": 0.0, "noise_sd": None, "floor": None, "floor_set_by": None, "dropped_near_gap": 0, "peaks_merged": 0},
        "detection": {"ran": False, "code": None, "reason": None},
        "responses": None,
    }
    step = typical_step(ts)
    if step is None or len(vs) < MIN_GRID_POINTS:
        out["detection"].update(code="too_few", reason=TOO_FEW_SENTENCE)
        return _clean(out)
    out["rate"] = {"step_s": step, "hz": 1.0 / step}
    out["quality"]["span_s"] = ts[-1] - ts[0]
    if not fast_enough(step):
        out["detection"].update(code="too_slow", reason=TOO_SLOW_SENTENCE)
        out["quality"]["valid_s"] = _valid_seconds(ts, step)
        return _clean(out)
    sigma = _noise(ts, vs, step)
    floor = max(thr, NOISE_FACTOR * sigma)
    dt = max(step, 1.0 / MAX_GRID_HZ)
    y = _grid(ts, vs, dt)
    half = max(1, int(round(SMOOTH_S / dt)) // 2)
    s = _smooth(y, half)
    valid_s = sum(1 for x in s if x == x) * dt
    found, dropped, merged = _eda_responses(s, y, dt, floor, rise, _climb(s, dt))
    runs = _runs(s)
    t0 = ts[0]
    events = []
    for onset, p, amp in found:
        end = next(b for a, b in runs if a <= p <= b)
        events.append({"onset_s": t0 + onset * dt, "peak_s": t0 + p * dt, "amplitude": amp, "rise_s": (p - onset) * dt,
                       "half_recovery_s": _half_recovery(s, onset, p, amp, dt, end)})
    out["quality"].update(valid_s=valid_s, noise_sd=sigma, floor=floor, floor_set_by="noise" if NOISE_FACTOR * sigma > thr else "threshold", dropped_near_gap=dropped,
                          peaks_merged=merged)
    out["detection"]["ran"] = True
    per_minute, reason = (len(events) / (valid_s / 60.0), None) if valid_s >= MIN_VALID_S else (None, NO_RATE_SENTENCE)
    out["responses"] = {
        "count": len(events), "count_is_lower_bound": True, "per_minute": per_minute, "per_minute_reason": reason,
        "amplitude": _spread([e["amplitude"] for e in events]), "rise_s": _spread([e["rise_s"] for e in events]),
        "half_recovery_s": _spread([e["half_recovery_s"] for e in events if e["half_recovery_s"] is not None]),
        "events": events[:MAX_EVENTS], "events_total": len(events), "events_shown": min(len(events), MAX_EVENTS),
    }
    return _clean(out)


def _valid_seconds(ts, step) -> float:
    """Seconds covered by valid samples when the signal is too slow for the grid: each valid sample stands for one typical step."""
    return len(ts) * step


# ---------------------------------------------------------------------------------------------------------------------------------
# beat intervals
# ---------------------------------------------------------------------------------------------------------------------------------
def _to_ms(x: float, kind: str) -> float:
    return round(x * (1000.0 if kind == "s" else 1.0), 6)


def _rows(times, values, kind, lo, hi):
    """[(time s, interval ms)] of the rows in the stretch with a finite time and value, in time order."""
    rows = []
    for t, x in zip(times, values):
        if math.isfinite(t) and lo <= t <= hi and math.isfinite(x):
            rows.append((t, _to_ms(x, kind)))
            if len(rows) > MAX_BEATS:
                raise PhysioError("too_many_samples", "This stretch holds too many rows to work out at once. Choose a shorter stretch.")
    rows.sort(key=lambda r: r[0])
    return rows


def _timing(rows):
    """('previous' | 'next', per-row flags) : the convention under which the time between rows matches the stated intervals best, and for each row whether its timing
    matches (None where the row has no neighbour on that side). 'previous': the interval of a row ends at its time (the usual file); 'next': it starts there."""
    n = len(rows)
    best = None
    for how in ("previous", "next"):
        flags: list = [None] * n
        good = seen = 0
        for i in range(n):
            j = i - 1 if how == "previous" else i + 1
            if not 0 <= j < n:
                continue
            step = abs(rows[i][0] - rows[j][0]) * 1000.0
            iv = rows[i][1]
            ok = iv > 0 and abs(step - iv) <= BEAT_TIMING * iv + 1e-9
            flags[i] = ok
            seen += 1
            good += ok
        score = good / seen if seen else 0.0
        if best is None or score > best[0] + 1e-12:
            best = (score, how, flags)
    return best[1], best[2], best[0]


def check_beats(times, values, unit, *, window=None) -> dict:
    """Is this series made of beat intervals? -> {"ok": bool, "code": None | "unit" | "heart_rate" | "too_few" | "not_beats" | "not_beat_times" | "fixed_clock",
    "reason": None | sentence, "rows": n, "median_ms": float | None, "consistent": float | None}. Never raises."""
    kind = unit_kind(unit)
    no = {"ok": False, "rows": 0, "median_ms": None, "consistent": None}
    if kind == "bpm":
        return {**no, "code": "heart_rate", "reason": HEART_RATE_SENTENCE}
    if kind not in ("s", "ms"):
        return {**no, "code": "unit", "reason": BEAT_UNIT_SENTENCE}
    lo, hi = (-math.inf, math.inf) if window is None else window
    try:
        rows = _rows(times, values, kind, lo, hi)
    except PhysioError:
        rows = []
    no["rows"] = len(rows)
    if len(rows) < 5:
        return {**no, "code": "too_few", "reason": TOO_FEW_BEATS_SENTENCE}
    ivs = sorted(r[1] for r in rows)
    med = _median(ivs)
    no["median_ms"] = med
    if not BEAT_MIN_MS <= med <= BEAT_MAX_MS:
        rate_like = kind == "s" and 30.0 <= med / 1000.0 <= 220.0            # numbers of a heart rate under the unit "s"
        return {**no, "code": "heart_rate" if rate_like else "not_beats", "reason": HEART_RATE_SENTENCE if rate_like else NOT_BEATS_SENTENCE}
    _how, _flags, share = _timing(rows)
    no["consistent"] = share
    if share < BEAT_CONSISTENT:
        return {**no, "code": "not_beat_times", "reason": NOT_BEAT_TIMES_SENTENCE}
    steps = [(b[0] - a[0]) * 1000.0 for a, b in zip(rows, rows[1:])]
    # How many steps differ from the interval of the row they lead to (a file that stamps the END of each interval) or of the row they lead from (the START): beats fit one of
    # the two almost exactly, whatever their spacing; rows on a clock fit neither. (Beats that vary by less than 25 % pass the timing check under either convention.)
    off = min(sum(1 for (_t, iv), step in zip(owners, steps) if abs(step - iv) > 0.01 * iv) for owners in (rows[1:], rows[:-1]))
    ordered = sorted(steps)
    middle = _median(ordered)
    spread = ordered[(3 * len(ordered)) // 4] - ordered[len(ordered) // 4]       # the middle half of the steps
    if spread <= EVEN_STEP_SHARE * middle and off * 2 > len(steps):   # (nearly) evenly spaced rows whose values mostly differ from that spacing: a clock, not beats
        return {**no, "code": "fixed_clock", "reason": FIXED_CLOCK_SENTENCE}
    return {**no, "ok": True, "code": None, "reason": None}


def ibi(times, values, unit, *, window=None) -> dict:
    """SDNN, RMSSD and pNN50 of a series of beat intervals (unit "s" or "ms") in the stretch `window` = (start, end) seconds of the row times. Raises PhysioError when
    the series is not beat intervals (check_beats gives the code) or the stretch is too big. Result:

      {"parameters": {...}, "rows": n, "beats": valid intervals, "dropped": n, "artefact_share": 0..1 | None, "covered_s": float | None, "pairs": n,
       "gates": {"ok": bool, "reasons": [sentence]}, "measures": None | {"mean_nn_ms", "mean_heart_rate_per_min", "sdnn_ms", "rmssd_ms", "pnn50_percent"},
       "short_window": bool, "convention": "previous" | "next", "notes": [sentence]}
    """
    lo, hi = (-math.inf, math.inf) if window is None else (float(window[0]), float(window[1]))
    if not hi > lo:
        raise PhysioError("bad_stretch", "The end of the stretch must come after its start.")
    check = check_beats(times, values, unit, window=(lo, hi))
    if not check["ok"]:
        raise PhysioError(check["code"] or "not_beats", check["reason"] or NOT_BEATS_SENTENCE)
    kind = unit_kind(unit)
    rows = _rows(times, values, kind, lo, hi)
    n = len(rows)
    how, flags, _share = _timing(rows)
    ivs = [r[1] for r in rows]
    valid = [False] * n
    for i in range(n):
        first = max(0, min(i - 2, n - 5))                           # the five intervals around row i (the first or last five at the ends)
        med = _median(sorted(ivs[first:first + 5]))
        valid[i] = (BEAT_MIN_MS <= ivs[i] <= BEAT_MAX_MS and abs(ivs[i] - med) <= BEAT_NEIGHBOUR * med + 1e-9 and flags[i] is not False)
    good = [ivs[i] for i in range(n) if valid[i]]
    diffs = [round(ivs[i + 1] - ivs[i], 6) for i in range(n - 1) if valid[i] and valid[i + 1]]
    dropped = n - len(good)
    share = dropped / n if n else None
    times_ok = [rows[i][0] for i in range(n) if valid[i]]
    covered = (times_ok[-1] - times_ok[0]) if len(times_ok) >= 2 else 0.0
    reasons = []
    if len(good) < MIN_INTERVALS:
        reasons.append(GATE_COUNT_SENTENCE)
    if covered < MIN_COVERED_S:
        reasons.append(GATE_TIME_SENTENCE)
    if share is not None and share > MAX_ARTEFACT_SHARE + 1e-12:
        reasons.append(GATE_ARTEFACT_SENTENCE)
    measures = None
    if not reasons:
        mean = math.fsum(good) / len(good)
        sdnn = math.sqrt(math.fsum((x - mean) ** 2 for x in good) / (len(good) - 1))
        rmssd = math.sqrt(math.fsum(d * d for d in diffs) / len(diffs)) if diffs else None
        pnn = 100.0 * sum(1 for d in diffs if abs(d) > PNN_LIMIT_MS) / len(diffs) if diffs else None
        measures = {"mean_nn_ms": mean, "mean_heart_rate_per_min": 60000.0 / mean, "sdnn_ms": sdnn, "rmssd_ms": rmssd, "pnn50_percent": pnn}
    short = covered < SHORT_WINDOW_S
    notes = [VARIATION_SENTENCE, PULSE_SENTENCE]
    if short:
        notes.append(SHORT_WINDOW_SENTENCE)
    out = {
        "parameters": {"min_interval_ms": BEAT_MIN_MS, "max_interval_ms": BEAT_MAX_MS, "neighbour_limit": BEAT_NEIGHBOUR, "timing_limit": BEAT_TIMING, "pnn_limit_ms": PNN_LIMIT_MS,
                       "min_intervals": MIN_INTERVALS, "min_covered_s": MIN_COVERED_S, "max_artefact_share": MAX_ARTEFACT_SHARE, "short_window_s": SHORT_WINDOW_S},
        "rows": n, "beats": len(good), "dropped": dropped, "artefact_share": share, "covered_s": covered, "pairs": len(diffs),
        "gates": {"ok": not reasons, "reasons": reasons}, "measures": measures, "short_window": short, "convention": how, "notes": notes,
    }
    return _clean(out)
