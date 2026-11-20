"""The maths of the physiology part of the Statistics tab (gazewake/physio.py): skin conductance responses and beat-interval measures. Everything here is MADE UP:
the generators below are written for this file and know nothing of gazewake, so they are an independent oracle: a response is put in at a known onset with a known
amplitude, and the detector has to find it. Nothing was run on a real wristband file (none exists in the pilot data), and these tests prove code paths and the
documented behaviour on made-up signals, not accuracy on real ones. Seeded randomness only.

Exit criterion (5) of phase 4: at noise sigma <= thr / 5 every isolated response of 2 x thr or more is found (onset within 1.5 s, amplitude within 25 %) and nothing
else is; a pair 1.5 s apart is ONE response; 1 Hz data refuse the responses and still give the level numbers; a heart rate is refused as beats; RMSSD / pNN50 of
the examples are 0 / 0, 50 / 0 and 51 / 100 %.   Run:  python -I -B -X utf8 tests/test_physio.py"""
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
from gazewake import physio  # noqa: E402

THR = 0.05                                    # the default threshold, written out on purpose


# ---------------------------------------------------------------------------------------------------------------------------------
# the made-up signals (independent of gazewake)
# ---------------------------------------------------------------------------------------------------------------------------------
def bateman(t, amp, tau1=1.0, tau2=4.0):
    """One response: zero before 0, rises to `amp` at the top, then falls back. (e^(-t/tau2) - e^(-t/tau1)), scaled so that its top is `amp`."""
    if t < 0:
        return 0.0
    top = math.log(tau2 / tau1) * tau1 * tau2 / (tau2 - tau1)
    scale = math.exp(-top / tau2) - math.exp(-top / tau1)
    return amp * (math.exp(-t / tau2) - math.exp(-t / tau1)) / scale


def responses_at(seed, duration, *, first=(15, 30), spacing=(25.0, 45.0), amps=(2 * THR, 0.6), keep_out=()):
    """[(onset s, amplitude)] at random but known times; none within 12 s before or 15 s after a span of `keep_out`."""
    rnd = random.Random(seed)
    out, t = [], rnd.uniform(*first)
    while t < duration - 30:
        if not any(a - 15 <= t <= b + 15 for a, b in keep_out):
            out.append((t, rnd.uniform(*amps)))
        t += rnd.uniform(*spacing)
    return out


def eda_signal(seed, *, rate=4.0, duration=480.0, sigma=THR / 5, slope=0.0, onsets=None, tau=(1.0, 4.0), jitter=0.0, base=2.0, gaps=()):
    """(times, values, onsets) of a made-up skin conductance signal: a baseline that may climb, responses at known onsets, white noise of SD `sigma`."""
    rnd = random.Random(seed * 7919 + 13)
    onsets = responses_at(seed, duration, keep_out=gaps) if onsets is None else onsets
    ts, vs = [], []
    for k in range(int(duration * rate)):
        t = k / rate
        if any(a <= t < b for a, b in gaps):
            continue
        t += rnd.uniform(-jitter, jitter) / rate if jitter else 0.0
        ts.append(t)
        vs.append(base + slope * t + sum(bateman(t - o, a, *tau) for o, a in onsets) + rnd.gauss(0.0, sigma))
    return ts, vs, onsets


def matches(result, onsets, onset_tol=1.5, amp_tol=0.25):
    """(found, missed, extra): which of the true responses the events cover, and the events that match none."""
    events = (result["responses"] or {}).get("events", [])
    used, found, missed = set(), 0, []
    for onset, amp in onsets:
        hit = next((i for i, e in enumerate(events) if i not in used and abs(e["onset_s"] - onset) <= onset_tol and abs(e["amplitude"] - amp) <= amp_tol * amp), None)
        if hit is None:
            missed.append((round(onset, 1), round(amp, 3)))
        else:
            used.add(hit)
            found += 1
    return found, missed, [round(e["onset_s"], 1) for i, e in enumerate(events) if i not in used]


def beats(pattern, count=100, unit="ms", start=0.0):
    """(times s, values) of beats whose intervals repeat `pattern` (ms); the time of a row is the end of its interval."""
    ts, vs, t = [], [], start
    for i in range(count):
        iv = pattern[i % len(pattern)]
        t += iv / 1000.0
        ts.append(t)
        vs.append(iv / 1000.0 if unit == "s" else float(iv))
    return ts, vs


# ---------------------------------------------------------------------------------------------------------------------------------
class Responses(unittest.TestCase):
    def test_every_isolated_response_of_two_thresholds_or_more_is_found_and_nothing_else(self):
        """The exit criterion, at the noise the criterion allows (sigma = thr / 5) and at less, at 2, 4, 8 and 32 values per second."""
        total = 0
        for rate in (2.0, 4.0, 8.0, 32.0):
            for seed in range(1, 9):
                ts, vs, onsets = eda_signal(seed, rate=rate, sigma=THR / 5 if seed % 2 else THR / 10)
                result = physio.eda(ts, vs)
                found, missed, extra = matches(result, onsets)
                self.assertEqual((missed, extra), ([], []), f"rate {rate} seed {seed}")
                self.assertEqual(found, len(onsets))
                self.assertEqual(result["responses"]["count"], len(onsets))
                total += found
        self.assertGreater(total, 150)                                          # (the loop really looked at many responses)

    def test_wobbling_time_stamps_at_two_values_per_second_still_count_as_two_per_second(self):
        """Time stamps that wobble by up to 40 % of the step: the median of the steps of such a clock is a little off 0.5 s (0.5101 for one of these, which a 2 % margin refused)."""
        for seed in (250, 251, 252, 253):
            ts, vs, onsets = eda_signal(seed % 7 + 1, rate=2.0, jitter=0.4, sigma=0.01)
            result = physio.eda(ts, vs)
            self.assertTrue(result["detection"]["ran"], (seed, result["rate"]))
            self.assertEqual(matches(result, onsets)[1:], ([], []))
        ts, vs, onsets = eda_signal(3, rate=2.0, jitter=0.4, sigma=0.01, duration=600.0)
        result = physio.eda(ts, vs)
        self.assertTrue(result["detection"]["ran"])

    def test_a_climbing_baseline_and_wobbling_time_stamps_change_nothing(self):
        for seed in range(1, 7):
            for options in ({"slope": 0.004}, {"jitter": 0.3}, {"slope": 0.004, "jitter": 0.3, "rate": 8.0}, {"tau": (0.75, 2.0)}, {"tau": (1.5, 6.0)}):
                ts, vs, onsets = eda_signal(seed, **options)
                found, missed, extra = matches(physio.eda(ts, vs), onsets)
                self.assertEqual((missed, extra), ([], []), f"seed {seed} {options}")

    def test_the_amplitude_is_that_of_the_response_not_of_the_climb_under_it(self):
        ts, vs, onsets = eda_signal(3, slope=0.008, onsets=[(60.0, 0.3), (140.0, 0.12)], duration=240.0)
        events = physio.eda(ts, vs)["responses"]["events"]
        self.assertEqual(len(events), 2)
        self.assertAlmostEqual(events[0]["amplitude"], 0.3, delta=0.3 * 0.2)       # without the correction the climb of the rise would add about 0.02 to 0.03
        self.assertAlmostEqual(events[1]["amplitude"], 0.12, delta=0.12 * 0.25)

    def test_noise_alone_and_a_flat_line_give_no_response(self):
        flat = physio.eda([k / 4 for k in range(2400)], [2.0] * 2400)
        self.assertEqual(flat["responses"]["count"], 0)
        self.assertEqual((flat["quality"]["noise_sd"], flat["quality"]["floor"], flat["quality"]["floor_set_by"]), (0.0, THR, "threshold"))
        for sigma in (THR / 5, 0.4 * THR, 0.1):
            for seed in range(1, 7):
                rnd = random.Random(seed)
                ts = [k / 4 for k in range(2400)]
                result = physio.eda(ts, [2.0 + rnd.gauss(0, sigma) for _ in ts])
                self.assertEqual(result["responses"]["count"], 0, (sigma, seed))
                self.assertGreaterEqual(result["quality"]["floor"], 5 * sigma * 0.9)         # the floor follows the noise (0.9: the noise is estimated)

    def test_the_noise_floor_is_five_noise_sds_and_is_what_keeps_noise_out(self):
        """sigma written the long way, with the median of the differences of neighbours and of values 2 s (8 samples) apart, the larger of the two (an independent route to the
        number the detector reports)."""
        rnd = random.Random(5)
        ts = [k / 4 for k in range(2400)]
        vs = [2.0 + rnd.gauss(0, 0.03) for _ in ts]
        sigmas = []
        for lag in (1, 8):
            diffs = [vs[i + lag] - vs[i] for i in range(len(vs) - lag)]
            med = statistics.median(diffs)
            sigmas.append(1.4826 * statistics.median([abs(d - med) for d in diffs]) / math.sqrt(2))
        sigma = max(sigmas)
        q = physio.eda(ts, vs)["quality"]
        self.assertAlmostEqual(q["noise_sd"], sigma, places=9)
        self.assertAlmostEqual(q["floor"], 5 * sigma, places=9)
        self.assertEqual(q["floor_set_by"], "noise")
        self.assertGreater(5 * sigma, THR)

    def test_a_pair_1_5_seconds_apart_is_one_response_and_the_count_says_it_is_a_lower_bound(self):
        """Hand check of the size: the second response (onset 1.5 s later) peaks 1.85 s after its onset, when the first has fallen to
        (e^(-3.35/4) - e^(-3.35)) / (e^(-1.85/4) - e^(-1.85)) = (0.4327 - 0.0351) / (0.6299 - 0.1575) = 0.842 of its top; the sum is 1.84 x 0.3 = 0.55, a little less
        after the 1 s average."""
        ts, vs, _ = eda_signal(2, duration=240.0, onsets=[(100.0, 0.3), (101.5, 0.3)], sigma=0.005)
        result = physio.eda(ts, vs)["responses"]
        self.assertEqual(result["count"], 1)
        self.assertTrue(result["count_is_lower_bound"])
        self.assertAlmostEqual(result["events"][0]["onset_s"], 100.0, delta=1.5)
        self.assertGreater(result["events"][0]["amplitude"], 1.5 * 0.3)
        self.assertLess(result["events"][0]["amplitude"], 2.0 * 0.3)

    def test_a_notch_on_a_wide_top_is_not_a_second_response(self):
        """A rise of 0.20 in 2 s, a dip of 0.02, a rise to 0.22, then a fall over 10 s: two local tops, one response (the second rise begins before the first top)."""
        ts = [k / 4 for k in range(1200)]
        vs = []
        for t in ts:
            v = 0.0
            if 100 <= t < 102:
                v = 0.2 * (t - 100) / 2
            elif 102 <= t < 104:
                v = 0.2 - 0.02 * (t - 102) / 2
            elif 104 <= t < 106:
                v = 0.18 + 0.04 * (t - 104) / 2
            elif 106 <= t < 116:
                v = 0.22 * (1 - (t - 106) / 10)
            vs.append(2.0 + v)
        result = physio.eda(ts, vs)
        self.assertEqual(result["responses"]["count"], 1)
        self.assertEqual(result["quality"]["peaks_merged"], 1)
        self.assertAlmostEqual(result["responses"]["events"][0]["amplitude"], 0.2, delta=0.04)

    def test_a_step_of_the_baseline_is_not_a_response_and_neither_is_a_slow_climb(self):
        rnd = random.Random(8)
        ts = [k / 4 for k in range(1200)]
        for step in (0.15, 0.3, 0.6):
            self.assertEqual(physio.eda(ts, [2.0 + (step if t > 100 else 0.0) + rnd.gauss(0, 0.01) for t in ts])["responses"]["count"], 0, step)
        for slope in (0.004, 0.008):
            self.assertEqual(physio.eda(ts, [2.0 + slope * t + rnd.gauss(0, 0.01) for t in ts])["responses"]["count"], 0, slope)

    def test_two_responses_far_enough_apart_are_two(self):
        for spacing, wanted in ((1.0, 1), (3.0, 1), (6.0, 2), (10.0, 2), (30.0, 2)):
            ts, vs, _ = eda_signal(4, duration=240.0, onsets=[(100.0, 0.3), (100.0 + spacing, 0.3)], sigma=0.005)
            self.assertEqual(physio.eda(ts, vs)["responses"]["count"], wanted, spacing)

    def test_a_ten_second_gap_is_not_valid_time_and_the_rate_divides_by_valid_minutes(self):
        """4 values per second from 0 to 599.75 s, 40 values (200.0 to 209.75 s) missing: the grid points 200.0 ... 209.75 have no value (the neighbours are 10.25 s apart,
        more than the 2 s that are bridged): 2400 - 40 = 2360 grid points of 0.25 s = 590 s of valid time."""
        ts, vs, onsets = eda_signal(6, duration=600.0, gaps=[(200.0, 210.0)])
        result = physio.eda(ts, vs)
        self.assertEqual(len(ts), 2360)
        self.assertEqual(result["quality"]["valid_s"], 590.0)
        self.assertEqual(result["responses"]["count"], len(onsets))
        self.assertAlmostEqual(result["responses"]["per_minute"], len(onsets) / (590.0 / 60.0), places=9)
        self.assertEqual(matches(result, onsets)[1:], ([], []))

    def test_a_gap_of_two_seconds_or_less_is_bridged(self):
        ts, vs, onsets = eda_signal(6, duration=600.0, gaps=[(200.0, 201.75)])
        result = physio.eda(ts, vs)
        self.assertEqual(result["quality"]["valid_s"], 600.0)

    def test_a_peak_next_to_missing_data_is_dropped_and_counted(self):
        """The response peaks about 2 s after its onset at 100 s; the data are missing from 103.6 to 107.6 s (a gap of more than 2 s that begins about 0.8 s after the top of this wide response, which is 2.8 s after its onset)."""
        ts, vs, onsets = eda_signal(2, duration=240.0, onsets=[(100.0, 0.3), (180.0, 0.3)], gaps=[(103.6, 107.6)], tau=(1.5, 6.0))
        result = physio.eda(ts, vs)
        self.assertEqual(result["quality"]["dropped_near_gap"], 1)
        self.assertEqual([round(e["onset_s"]) for e in result["responses"]["events"]], [180])

    def test_a_sharp_response_just_above_the_floor_is_measured_on_the_grid_values_not_the_smoothed_ones(self):
        """The 1-second average flattens the top of a quick response by a few per cent; the amplitude is worked out from the grid values themselves. A response of 0.054 uS
        (4 % above the 0.05 floor) with a quick rise (tau 0.5 s and 2 s) measures about 0.050 on the grid values and is counted; from the smoothed values alone it would measure
        about 0.047 and be lost. Made up: the onset is at 100 s, noise 0.002 uS."""
        for amp in (0.054, 0.056):
            ts, vs, onsets = eda_signal(3, duration=240.0, onsets=[(100.0, amp)], tau=(0.5, 2.0), sigma=0.002)
            result = physio.eda(ts, vs)
            self.assertEqual(result["responses"]["count"], 1, amp)
            self.assertAlmostEqual(result["responses"]["events"][0]["onset_s"], 100.0, delta=1.5)
            self.assertGreaterEqual(result["responses"]["events"][0]["amplitude"], result["quality"]["floor"])
            self.assertAlmostEqual(result["responses"]["events"][0]["amplitude"], amp, delta=0.25 * amp)

    def test_a_step_of_the_baseline_followed_by_missing_data_is_not_a_response(self):
        """Pure noise (0.01 uS, 4 per second) with the baseline stepping up by 0.3 uS at 54 s and staying there; ten seconds are missing from 60 s on. There is no response in it.
        The step is never followed by a fall, which is what tells a response from a step; the missing data must not stand in for that fall (the first version counted it)."""
        for seed in range(8):
            rnd = random.Random(seed)
            ts = [k / 4 for k in range(2400) if not 60 <= k / 4 < 70]
            vs = [2.0 + (0.3 if t >= 54 else 0.0) + rnd.gauss(0, 0.01) for t in ts]
            result = physio.eda(ts, vs)
            self.assertEqual(result["responses"]["count"], 0, seed)
            self.assertGreaterEqual(result["quality"]["dropped_near_gap"], 1, seed)             # said so: those rises were left out
            rnd = random.Random(seed)
            whole = physio.eda([k / 4 for k in range(2400)], [2.0 + (0.3 if k / 4 >= 54 else 0.0) + rnd.gauss(0, 0.01) for k in range(2400)])
            self.assertEqual(whole["responses"]["count"], 0)                                   # the same series without the gap

    def test_a_response_whose_fall_is_seen_before_a_gap_still_counts_and_so_does_one_at_the_end(self):
        """Onset 100 s; the curve (tau 1 s and 4 s) tops about 2.8 s later and has fallen by a quarter within a few more seconds, well before the gap that begins at 112 s.
        A response at the very end of the stretch has no fall to wait for and is given the benefit of the doubt, as before."""
        ts, vs, _ = eda_signal(3, duration=240.0, onsets=[(100.0, 0.3), (232.0, 0.3)], gaps=[(112.0, 125.0)], sigma=0.005)
        result = physio.eda(ts, vs)
        self.assertEqual([round(e["onset_s"]) for e in result["responses"]["events"]], [100, 232])
        self.assertEqual(result["quality"]["dropped_near_gap"], 0)

    def test_slowly_wandering_noise_does_not_make_responses(self):
        """Noise that is correlated from one value to the next (an AR(1) series, 0.9 per step at 4 per second, SD 0.02 uS; a contact that wanders). Written out by hand: the
        difference of two values 8 steps (2 s) apart has variance 2 x 0.02^2 x (1 - 0.9^8), so the 2-second estimate of the noise is 0.02 x sqrt(1 - 0.9^8) = 0.0151 uS; the
        estimate from neighbours alone would be 0.02 x sqrt(1 - 0.9) = 0.0063 and would leave the floor at the 0.05 threshold, which is 2.5 SD of this noise."""
        want = 0.02 * math.sqrt(1 - 0.9 ** 8)
        neighbours = 0.02 * math.sqrt(1 - 0.9)
        count, estimates = 0, []
        for seed in range(20):
            rnd = random.Random(seed)
            x, vs = rnd.gauss(0, 0.02), []
            for _ in range(2400):
                x = 0.9 * x + rnd.gauss(0, 0.02 * math.sqrt(1 - 0.81))
                vs.append(2.0 + x)
            result = physio.eda([k / 4 for k in range(2400)], vs)
            count += result["responses"]["count"]
            estimates.append(result["quality"]["noise_sd"])
        self.assertAlmostEqual(statistics.mean(estimates), want, delta=0.05 * want)
        self.assertGreater(statistics.mean(estimates), 2.0 * neighbours)                           # (far above the estimate from neighbours alone)
        self.assertLessEqual(count, 8, "20 series of 10 minutes each; the neighbour-only estimate gave about 100")

    def test_the_threshold_is_a_parameter_that_is_reported_and_used(self):
        ts, vs, _ = eda_signal(1, duration=300.0, onsets=[(40.0, 0.1), (100.0, 0.2), (160.0, 0.4), (220.0, 0.6)], sigma=0.005)
        for thr, wanted in ((0.05, 4), (0.15, 3), (0.3, 2), (0.5, 1), (0.9, 0)):
            result = physio.eda(ts, vs, threshold=thr)
            self.assertEqual(result["parameters"]["threshold"], thr)
            self.assertEqual(result["responses"]["count"], wanted, thr)
            self.assertAlmostEqual(result["quality"]["floor"], max(thr, 5 * result["quality"]["noise_sd"]))

    def test_a_longer_rise_is_a_parameter_too(self):
        ts, vs, _ = eda_signal(1, duration=240.0, onsets=[(100.0, 0.3)], tau=(3.0, 12.0), sigma=0.005)     # the top is 5.5 s after the onset: the rise is longer than 5 s
        short = physio.eda(ts, vs, max_rise_s=2.0)
        long = physio.eda(ts, vs, max_rise_s=10.0)
        self.assertEqual(long["parameters"]["max_rise_s"], 10.0)
        self.assertEqual(long["responses"]["count"], 1)
        self.assertAlmostEqual(long["responses"]["events"][0]["amplitude"], 0.3, delta=0.3 * 0.2)
        self.assertEqual(short["responses"]["count"], 0)                                          # a rise of 2 s at most does not reach the floor: the longest rise matters

    def test_half_recovery_is_the_time_back_to_half_the_amplitude_or_none(self):
        """Top at 100 + 1.85 s; e^(-t/4) - e^(-t) is 0.4724 at the top, half of it (0.2362) is reached at t = 4.57 s (hand: e^(-4.57/4) = 0.319, e^(-4.57) = 0.0104,
        0.319 - 0.0104 = 0.309 > 0.236; at t = 5.7 s 0.2406 - 0.0033 = 0.2373; at t = 5.8 s 0.2346 - 0.003 = 0.2316), so about 5.75 s after the onset, 3.9 s after the top."""
        ts, vs, _ = eda_signal(1, duration=240.0, onsets=[(100.0, 0.3)], sigma=0.003)
        event = physio.eda(ts, vs)["responses"]["events"][0]
        self.assertAlmostEqual(event["half_recovery_s"], 3.9, delta=0.6)
        ts, vs, _ = eda_signal(1, duration=240.0, onsets=[(100.0, 0.3)], tau=(1.0, 20.0), sigma=0.003)           # a tail that does not come back to half within 10 s
        self.assertIsNone(physio.eda(ts, vs)["responses"]["events"][0]["half_recovery_s"])

    def test_the_events_and_summaries_are_consistent(self):
        ts, vs, onsets = eda_signal(9)
        r = physio.eda(ts, vs)["responses"]
        self.assertEqual((r["events_total"], r["events_shown"]), (len(onsets), len(onsets)))
        amps = [e["amplitude"] for e in r["events"]]
        self.assertEqual(r["amplitude"]["n"], len(amps))
        self.assertAlmostEqual(r["amplitude"]["median"], statistics.median(amps), places=9)
        self.assertEqual(r["amplitude"]["max"], max(amps))
        self.assertTrue(all(e["rise_s"] >= 0.5 - 1e-9 and e["peak_s"] > e["onset_s"] for e in r["events"]))
        self.assertEqual([e["onset_s"] for e in r["events"]], sorted(e["onset_s"] for e in r["events"]))

    def test_events_are_capped_but_the_count_is_not(self):
        onsets = [(20.0 + 12.0 * i, 0.2) for i in range(60)]
        ts, vs, _ = eda_signal(1, duration=760.0, onsets=onsets, sigma=0.003)
        was = physio.MAX_EVENTS
        physio.MAX_EVENTS = 25
        try:
            r = physio.eda(ts, vs)["responses"]
        finally:
            physio.MAX_EVENTS = was
        self.assertEqual((r["count"], r["events_total"], r["events_shown"], len(r["events"])), (60, 60, 25, 25))

    def test_quantised_values_and_values_that_repeat_still_give_a_finite_answer(self):
        rnd = random.Random(3)
        ts = [k / 4 for k in range(2400)]
        vs = [round(2.0 + bateman(t - 100.0, 0.3) + rnd.gauss(0, 0.004), 2) for t in ts]       # 0.01 steps
        r = physio.eda(ts, vs)
        self.assertEqual(r["responses"]["count"], 1)
        r = physio.eda(ts, [1.0 if k % 2 else 3.0 for k in range(2400)])                      # jumping between two values
        self.assertIsNotNone(r["quality"]["floor"])
        self.assertTrue(math.isfinite(r["quality"]["noise_sd"]))


class LevelAndLimits(unittest.TestCase):
    def test_one_value_per_second_refuses_the_responses_and_gives_the_level(self):
        """Values 0.50, 0.51 ... 1.49 (100 of them): mean 0.995, median 0.995, lowest 0.5, highest 1.49, sample SD 0.01 x sqrt(100 x 101 / 12) = 0.29011; the quartiles of
        R type 7: 0.50 + 0.01 x (99 x 0.25) = 0.74750 and 0.50 + 0.01 x 74.25 = 1.2425."""
        ts = [float(k) for k in range(100)]
        vs = [0.5 + 0.01 * k for k in range(100)]
        r = physio.eda(ts, vs)
        self.assertEqual(r["detection"], {"ran": False, "code": "too_slow", "reason": physio.TOO_SLOW_SENTENCE})
        self.assertIsNone(r["responses"])
        self.assertAlmostEqual(r["rate"]["hz"], 1.0)
        level = r["level"]
        self.assertEqual((level["n"], level["missing"]), (100, 0))
        for key, want in (("mean", 0.995), ("median", 0.995), ("min", 0.5), ("max", 1.49), ("sd", 0.29011), ("q1", 0.7475), ("q3", 1.2425)):
            self.assertAlmostEqual(level[key], want, places=4, msg=key)

    def test_the_rate_limit_is_two_values_per_second_with_five_percent_for_a_wobbling_clock(self):
        for step, ran in ((0.5, True), (0.5005, True), (0.51, True), (0.52, True), (0.54, False), (0.6, False), (1.0, False), (0.25, True), (0.0625, True)):
            ts = [k * step for k in range(int(300 / step))]
            r = physio.eda(ts, [2.0 + 0.01 * math.sin(k) for k in range(len(ts))])
            self.assertEqual(r["detection"]["ran"], ran, step)
            self.assertIsNotNone(r["level"]["mean"])

    def test_values_that_are_not_numbers_or_outside_zero_to_one_hundred_are_left_out_and_counted(self):
        ts = [k / 4 for k in range(400)]
        vs = [2.0 + 0.001 * k for k in range(400)]
        vs[10], vs[11], vs[12], vs[13], vs[14] = math.nan, -0.5, 100.5, math.inf, 100.0
        r = physio.eda(ts, vs)
        self.assertEqual((r["samples"]["in_stretch"], r["samples"]["not_a_number"], r["samples"]["out_of_range"], r["samples"]["valid"]), (400, 2, 2, 396))
        self.assertEqual((r["level"]["n"], r["level"]["missing"]), (396, 4))
        self.assertEqual(r["level"]["max"], 100.0)                                             # 100 itself is allowed
        self.assertEqual(r["level"]["min"], 2.0)

    def test_the_stretch_cuts_the_samples(self):
        ts = [k / 4 for k in range(2400)]
        r = physio.eda(ts, [1.0 + (k / 4) / 100 for k in range(2400)], window=(100.0, 200.0))
        self.assertEqual(r["samples"]["in_stretch"], 401)                                       # 100.0 to 200.0 inclusive, 4 per second
        self.assertAlmostEqual(r["level"]["min"], 2.0, places=9)
        self.assertAlmostEqual(r["level"]["max"], 3.0, places=9)

    def test_a_stretch_without_values_gives_nulls_not_errors(self):
        r = physio.eda([1.0, 2.0], [1.0, 1.0], window=(500.0, 600.0))
        self.assertEqual((r["samples"]["in_stretch"], r["level"]["n"], r["level"]["mean"]), (0, 0, None))
        self.assertEqual(r["detection"]["code"], "too_few")
        self.assertIsNone(r["responses"])
        r = physio.eda([], [])
        self.assertEqual(r["level"]["n"], 0)

    def test_bad_parameters_are_refused_with_a_code_and_a_sentence(self):
        ts, vs = [k / 4 for k in range(400)], [2.0] * 400
        for kwargs, code in (({"threshold": 0.0}, "bad_threshold"), ({"threshold": 5.0}, "bad_threshold"), ({"threshold": math.nan}, "bad_threshold"),
                             ({"max_rise_s": 0.2}, "bad_max_rise"), ({"max_rise_s": 60.0}, "bad_max_rise"), ({"window": (10.0, 10.0)}, "bad_stretch")):
            with self.assertRaises(physio.PhysioError) as caught:
                physio.eda(ts, vs, **kwargs)
            self.assertEqual(caught.exception.code, code)
            contract.assert_ok(contract.check_wording(caught.exception.message))
            self.assertTrue(caught.exception.message.endswith("."))

    def test_a_stretch_with_too_many_values_is_refused_before_any_work(self):
        was = physio.MAX_SAMPLES
        physio.MAX_SAMPLES = 100
        try:
            with self.assertRaises(physio.PhysioError) as caught:
                physio.eda([k / 4 for k in range(400)], [2.0] * 400)
            self.assertEqual(caught.exception.code, "too_many_samples")
        finally:
            physio.MAX_SAMPLES = was

    def test_a_long_fast_signal_is_worked_out_in_reasonable_time(self):
        import time
        ts, vs, _ = eda_signal(2, rate=32.0, duration=3600.0)
        began = time.perf_counter()
        r = physio.eda(ts, vs)
        self.assertLess(time.perf_counter() - began, 20.0)                                      # (about a second on a normal PC; the bound is loose on purpose)
        self.assertGreater(r["responses"]["count"], 50)

    def test_every_number_in_every_result_is_finite_or_none(self):
        def check(value):
            if isinstance(value, float):
                self.assertTrue(math.isfinite(value), value)
            elif isinstance(value, dict):
                for v in value.values():
                    check(v)
            elif isinstance(value, (list, tuple)):
                for v in value:
                    check(v)
        for ts, vs in ((list(range(50)), [3.0] * 50), ([k / 4 for k in range(800)], [5.0 + (k % 3) * 1e-12 for k in range(800)]), ([0.0, 1.0, 2.0], [math.nan] * 3)):
            check(physio.eda(ts, vs))
        ts, vs = beats([800, 850])
        check(physio.ibi(ts, vs, "ms"))


class Beats(unittest.TestCase):
    def test_the_examples_in_both_units(self):
        """Constant 800 ms: SDNN 0, RMSSD 0, pNN50 0, heart rate 75. Alternating 800 / 850: every difference is 50, RMSSD = sqrt(mean(50^2)) = 50, and 50 is NOT above 50
        so pNN50 = 0; mean 825, sample SD = sqrt(100 x 25^2 / 99) = 25.1259. Alternating 800 / 851: RMSSD 51, pNN50 100 %."""
        for unit in ("ms", "s"):
            const = physio.ibi(*beats([800], unit=unit), unit)["measures"]
            self.assertEqual((const["sdnn_ms"], const["rmssd_ms"], const["pnn50_percent"]), (0.0, 0.0, 0.0))
            self.assertAlmostEqual(const["mean_heart_rate_per_min"], 75.0, places=9)
            alt = physio.ibi(*beats([800, 850], unit=unit), unit)["measures"]
            self.assertEqual((alt["rmssd_ms"], alt["pnn50_percent"], alt["mean_nn_ms"]), (50.0, 0.0, 825.0))
            self.assertAlmostEqual(alt["sdnn_ms"], 25.1259, places=3)
            self.assertAlmostEqual(alt["mean_heart_rate_per_min"], 60000.0 / 825.0, places=9)
            over = physio.ibi(*beats([800, 851], unit=unit), unit)["measures"]
            self.assertEqual((over["rmssd_ms"], over["pnn50_percent"]), (51.0, 100.0))
            under = physio.ibi(*beats([800, 849], unit=unit), unit)["measures"]
            self.assertEqual((under["rmssd_ms"], under["pnn50_percent"]), (49.0, 0.0))

    def test_pnn50_counts_only_differences_above_fifty_in_a_mixed_series(self):
        """Intervals 800, 860, 800, 850, 800, 851 repeated (121 rows, so 120 differences = 20 full rounds): the differences are 60, 60, 50, 50, 51, 51; four of the six are
        above 50, so pNN50 = 2/3 = 66.67 %; RMSSD = sqrt((2 x 3600 + 2 x 2500 + 2 x 2601) / 6) = 53.85."""
        for unit in ("ms", "s"):
            ts, vs = beats([800, 860, 800, 850, 800, 851], count=121, unit=unit)
            m = physio.ibi(ts, vs, unit)["measures"]
            self.assertAlmostEqual(m["pnn50_percent"], 100.0 * 80 / 120, places=9)
            self.assertAlmostEqual(m["rmssd_ms"], 53.85, places=2)

    def test_a_difference_of_exactly_fifty_is_not_above_fifty_whatever_the_float_noise_of_seconds(self):
        """In seconds 0.394 - 0.344 is 0.05000000000000004 (and the same for 331 other pairs 50 ms apart), which is above 0.05."""
        self.assertGreater(0.394 - 0.344, 0.05)                                                  # (the trap is real)
        ts, vs = beats([344, 394], count=200, unit="s")
        m = physio.ibi(ts, vs, "s")["measures"]
        self.assertEqual((m["pnn50_percent"], m["rmssd_ms"]), (0.0, 50.0))

    def test_the_other_measures_against_numbers_written_the_long_way(self):
        rnd = random.Random(4)
        ivs = [round(rnd.uniform(700, 900)) for _ in range(150)]
        ts, vs = beats(ivs, count=150)
        r = physio.ibi(ts, vs, "ms")
        m = r["measures"]
        self.assertEqual(r["beats"], 150)
        mean = sum(ivs) / 150
        self.assertAlmostEqual(m["mean_nn_ms"], mean, places=9)
        self.assertAlmostEqual(m["sdnn_ms"], math.sqrt(sum((x - mean) ** 2 for x in ivs) / 149), places=9)
        d = [b - a for a, b in zip(ivs, ivs[1:])]
        self.assertAlmostEqual(m["rmssd_ms"], math.sqrt(sum(x * x for x in d) / len(d)), places=9)
        self.assertAlmostEqual(m["pnn50_percent"], 100.0 * sum(1 for x in d if abs(x) > 50) / len(d), places=9)
        self.assertEqual(r["pairs"], 149)

    def test_an_interval_far_from_the_ones_around_it_is_dropped_and_makes_no_difference(self):
        ts, vs = beats([800, 850], 100)
        vs[10], vs[40] = 400.0, 1600.0                                                           # 400 is inside 300 to 2000: the 20 % rule has to catch it
        r = physio.ibi(ts, vs, "ms")
        self.assertEqual((r["rows"], r["beats"], r["dropped"]), (100, 98, 2))
        self.assertAlmostEqual(r["artefact_share"], 0.02)
        self.assertEqual(r["pairs"], 99 - 4)                                                    # rows 9-10, 10-11, 39-40 and 40-41 are no pairs
        self.assertEqual((r["measures"]["rmssd_ms"], r["measures"]["pnn50_percent"]), (50.0, 0.0))
        ts, vs = beats([800, 850], 100)
        vs[5] = 250.0                                                                            # outside 300 to 2000 as well
        self.assertEqual(physio.ibi(ts, vs, "ms")["dropped"], 1)

    def test_a_row_whose_own_time_step_does_not_match_is_dropped(self):
        """A missed beat: the row after it carries the usual 800 ms but arrives 1600 ms after the row before."""
        ts, vs = beats([800], 100)
        ts = ts[:50] + [t + 0.8 for t in ts[50:]]
        r = physio.ibi(ts, vs, "ms")
        self.assertEqual((r["dropped"], r["pairs"]), (1, 99 - 2))

    def test_numbers_are_not_given_below_the_gates_and_the_reason_is_a_sentence(self):
        r = physio.ibi(*beats([800, 850], 20), "ms")
        self.assertIsNone(r["measures"])
        self.assertFalse(r["gates"]["ok"])
        self.assertIn(physio.GATE_COUNT_SENTENCE, r["gates"]["reasons"])
        self.assertIn(physio.GATE_TIME_SENTENCE, r["gates"]["reasons"])
        r = physio.ibi(*beats([800, 850], 80, "ms"), "ms")                                         # 80 beats of 0.825 s: 65 s, enough in number and time
        self.assertTrue(r["gates"]["ok"])
        r = physio.ibi(*beats([800, 850], 70, "ms"), "ms")                                         # 57 s: enough beats, not enough time
        self.assertEqual(r["gates"]["reasons"], [physio.GATE_TIME_SENTENCE])
        ts, vs = beats([600, 600, 1000], 120)                                                    # beats that really come this unevenly: the time between rows fits the intervals,
        r = physio.ibi(ts, vs, "ms")                                                             # but each 1000 is 67 % from the median of the five around it (600): a third of the rows
        self.assertIsNone(r["measures"])
        self.assertIn(physio.GATE_ARTEFACT_SENTENCE, r["gates"]["reasons"])
        self.assertGreater(r["artefact_share"], 0.2)
        vs = [800.0 if i % 6 else 450.0 for i in range(100)]                                     # one in six: 17 % is allowed
        ts, _ = beats([800], 100)
        self.assertTrue(physio.ibi(ts, vs, "ms")["gates"]["ok"])

    def test_exactly_thirty_valid_intervals_and_sixty_seconds_are_enough(self):
        r = physio.ibi(*beats([2000], 31), "ms")                                                 # 31 rows of 2 s: 30 s apart... 60 s covered between the first and the last valid
        self.assertEqual(r["beats"], 31)
        self.assertTrue(r["gates"]["ok"], r["gates"])
        r = physio.ibi(*beats([2000], 30), "ms")                                                 # 29 s x 2 = 58 s covered: not enough
        self.assertFalse(r["gates"]["ok"])

    def test_a_short_window_is_labelled(self):
        self.assertIn(physio.SHORT_WINDOW_SENTENCE, physio.ibi(*beats([800, 850], 100), "ms")["notes"])
        r = physio.ibi(*beats([800, 850], 500), "ms")                                              # 412 s
        self.assertNotIn(physio.SHORT_WINDOW_SENTENCE, r["notes"])
        self.assertFalse(r["short_window"])

    def test_the_stretch_picks_the_rows(self):
        ts, vs = beats([800, 850], 400)
        r = physio.ibi(ts, vs, "ms", window=(100.0, 200.0))
        self.assertTrue(120 <= r["rows"] <= 125, r["rows"])
        self.assertEqual(r["measures"]["rmssd_ms"], 50.0)
        with self.assertRaises(physio.PhysioError):
            physio.ibi(ts, vs, "ms", window=(5000.0, 6000.0))                                    # no rows: too few to be beats

    def test_the_other_convention_of_the_time_column_works_too(self):
        """Some files give a row the time at which its interval STARTS; the timing check picks the convention that fits (intervals that differ a lot from one beat to the
        next, as here, tell the two apart; 800 and 850 alone could not)."""
        ts, vs = beats([650, 950, 800, 950, 650, 800], 120)
        starts = [t - v / 1000.0 for t, v in zip(ts, vs)]
        r = physio.ibi(starts, vs, "ms")
        self.assertEqual(r["convention"], "next")
        self.assertEqual(r["dropped"], 0)
        self.assertEqual(physio.ibi(ts, vs, "ms")["convention"], "previous")

    def test_a_heart_rate_is_never_beats(self):
        ts = [float(k) for k in range(300)]
        bpm = [70.0 + (k % 7) for k in range(300)]
        for unit in ("bpm", "BPM", "beats/min"):
            check = physio.check_beats(ts, bpm, unit)
            self.assertEqual((check["ok"], check["code"], check["reason"]), (False, "heart_rate", physio.HEART_RATE_SENTENCE))
            with self.assertRaises(physio.PhysioError) as caught:
                physio.ibi(ts, bpm, unit)
            self.assertEqual((caught.exception.code, caught.exception.message), ("heart_rate", physio.HEART_RATE_SENTENCE))
        self.assertEqual(physio.check_beats(ts, bpm, "")["code"], "unit")                         # no unit: it is not read as beats either
        self.assertEqual(physio.check_beats(ts, bpm, "ms")["code"], "not_beats")                  # 70 ms is no beat interval
        self.assertEqual(physio.check_beats(ts, [75.0] * 300, "s")["code"], "heart_rate")          # 75 "seconds" is a rate written under the wrong unit

    def test_beat_intervals_written_on_a_fixed_clock_are_not_beats(self):
        ts = [float(k) for k in range(300)]
        for unit, vs in (("ms", [800.0 + (k % 7) * 20 for k in range(300)]), ("s", [0.8 + (k % 7) * 0.02 for k in range(300)])):
            check = physio.check_beats(ts, vs, unit)
            self.assertEqual((check["ok"], check["code"]), (False, "fixed_clock"))
        ts = [0.8 * k for k in range(1, 300)]
        self.assertTrue(physio.check_beats(ts, [800.0] * 299, "ms")["ok"])                       # evenly spaced beats of the same size ARE beats
        ts = [0.5 * k for k in range(300)]
        self.assertEqual(physio.check_beats(ts, [800.0 + (k % 5) for k in range(300)], "ms")["code"], "not_beat_times")      # 0.5 s apart, 800 ms said

    def test_a_clock_whose_time_stamps_wobble_is_still_a_clock(self):
        """One row a second with beat-like values (SD 40 ms around 900) and a time stamp that is off by up to 0.5, 2, 10 or 20 ms: rows on a clock, never beats. The first
        version asked for identical steps and let anything with a wobble of 2 ms through, with SDNN and RMSSD computed from values that are not neighbouring beats."""
        for jitter in (0.0, 0.0005, 0.002, 0.010, 0.020):
            rnd = random.Random(5)
            ts = [k + rnd.uniform(-jitter, jitter) for k in range(300)]
            vs = [rnd.gauss(900, 40) for _ in ts]
            check = physio.check_beats(ts, vs, "ms")
            self.assertEqual((check["ok"], check["code"]), (False, "fixed_clock"), jitter)
            with self.assertRaises(physio.PhysioError) as caught:
                physio.ibi(ts, vs, "ms")
            self.assertEqual(caught.exception.code, "fixed_clock")

    def test_real_beats_are_not_taken_for_a_clock_however_regular(self):
        """Beats whose times are the running sum of their own intervals: the time to the neighbour IS the stated interval, so they are beats, also when the intervals hardly vary
        (SD 3 ms or 25 ms: a time step whose middle half spans under 5 %), when they alternate, and when the file stamps a row at the START of its interval (the other convention)."""
        for sd in (0.0, 3.0, 25.0, 40.0):
            rnd = random.Random(8)
            ivs = [rnd.gauss(850, sd) if sd else 850.0 for _ in range(300)]
            ts, t = [], 0.0
            for iv in ivs:
                t += iv / 1000.0
                ts.append(t)
            self.assertTrue(physio.check_beats(ts, ivs, "ms")["ok"], sd)                          # (a row is stamped at the END of its interval)
            starts = [0.0] + ts[:-1]
            self.assertTrue(physio.check_beats(starts, ivs, "ms")["ok"], sd)                      # (stamped at the START)
        ts, vs = beats([800, 850], 200)
        self.assertTrue(physio.check_beats(ts, vs, "ms")["ok"])

    def test_the_longest_beat_interval_is_two_seconds(self):
        """A typical interval of 2.5 s (24 beats a minute) is no beat interval, nor is 2.001 s; 2.0 s and 0.3 s are (the bounds are 300 and 2000 ms, both included)."""
        for interval, ok in ((2500.0, False), (2001.0, False), (2000.0, True), (300.0, True), (299.0, False)):
            ts, vs = beats([interval], 100)
            check = physio.check_beats(ts, vs, "ms")
            self.assertEqual(check["ok"], ok, interval)
            if not ok:
                self.assertEqual(check["code"], "not_beats", interval)

    def test_units_in_seconds_are_converted_exactly(self):
        for unit, factor in (("s", 1.0), ("ms", 1000.0)):
            ts, vs = beats([800, 851], 100)
            vs = [v / 1000.0 for v in vs] if unit == "s" else vs
            self.assertEqual(physio.ibi(ts, vs, unit)["measures"]["pnn50_percent"], 100.0, factor)


class Units(unittest.TestCase):
    def test_microsiemens_has_a_capital_s_and_microseconds_is_not_microsiemens(self):
        for unit in ("uS", "\u00b5S", "\u03bcS", "u S", "microsiemens", "MicroSiemens", "usiemens", " uS "):
            self.assertEqual(physio.unit_kind(unit), "uS", unit)
        for unit in ("us", "\u00b5s", "\u03bcs", "Us", "US", "usec"):
            self.assertEqual(physio.unit_kind(unit), "other", unit)                       # microseconds (or something else): the person has to confirm
        self.assertEqual([physio.unit_kind(u) for u in ("s", "ms", "bpm", "", None, "g")], ["s", "ms", "bpm", "", "", "other"])


class Words(unittest.TestCase):
    def test_every_sentence_passes_the_wording_lint_without_any_exemption(self):
        for sentence in physio.ALL_SENTENCES:
            contract.assert_ok(contract.check_wording(sentence))
        self.assertEqual(len(set(physio.ALL_SENTENCES)), len(physio.ALL_SENTENCES))

    def test_the_standing_sentences_say_what_they_must(self):
        self.assertIn("made-up", physio.NOT_SEEN_SENTENCE)
        self.assertIn("not yet seen a real", physio.NOT_SEEN_SENTENCE)
        self.assertIn("cool down", physio.SWEAT_SENTENCE)
        self.assertIn("lower bound", physio.LOWER_BOUND_SENTENCE)
        self.assertIn("overlap", physio.LOWER_BOUND_SENTENCE)
        banned = ("stress", "emotion", "arousal", "comfort", "anxi", "calm", "mood", "felt", "feel", "health", "diagnos", "significan")
        for sentence in physio.ALL_SENTENCES:
            for word in banned:
                self.assertNotIn(word, sentence.lower(), sentence)

    def test_the_module_imports_only_the_standard_library_and_stats(self):
        import ast
        tree = ast.parse((ROOT / "gazewake" / "physio.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add(("." * node.level) + (node.module or ""))
        self.assertLessEqual(names - set(sys.stdlib_module_names), {".", "__future__"} - set(sys.stdlib_module_names) | {"."})
        self.assertNotIn("numpy", names)


class PageAndServerAgree(unittest.TestCase):
    """The page repeats a few numbers (the defaults of the two settings) and, in its self-test, a few sentences of the server. Each must equal the server's own, so that a change on
    one side cannot go unnoticed. (The page itself holds no sentence about what the numbers mean: those come with every answer.)"""
    WEB = ROOT / "gazewake" / "web"

    def js_strings(self, text: str) -> dict:
        import json
        import re
        found = re.finditer(r'^const (PH_[A-Z_]+) = ("(?:[^"\\\n]|\\.)*");', text, re.MULTILINE)
        return {m.group(1): json.loads(m.group(2)) for m in found}

    def test_the_defaults_of_the_page_are_the_servers(self):
        import re
        from gazewake import session
        text = (self.WEB / "js" / "statistics_physio.js").read_text(encoding="utf-8")
        threshold = float(re.search(r"export const DEFAULT_THRESHOLD = ([0-9.]+);", text).group(1))
        rise = float(re.search(r"export const DEFAULT_MAX_RISE = ([0-9.]+);", text).group(1))
        self.assertEqual((threshold, rise), (physio.THRESHOLD_US, physio.MAX_RISE_S))
        self.assertEqual(re.search(r'export const FEATURE = "([a-z_]+)";', text).group(1), "physio")
        self.assertEqual(re.search(r'export const IMPORTED_PREFIX = "([^"]+)";', text).group(1), session.IMPORTED)
        stats_js = (self.WEB / "js" / "statistics.js").read_text(encoding="utf-8")
        self.assertIn(f'startsWith("{session.IMPORTED}")', stats_js)                              # the gate of the tab uses the same prefix
        self.assertIn('export const PHYSIO_FEATURE = "physio";', stats_js)
        fields = re.findall(r"field\(TEXT\.(?:threshold|maxRise), ([0-9.A-Za-z_]+), ([0-9.]+), ([0-9.]+), ([0-9.]+)\)", text)
        self.assertEqual(len(fields), 2)
        (_, _, t_min, t_max), (_, _, r_min, r_max) = fields
        self.assertEqual((float(t_min), float(t_max)), physio.THRESHOLD_RANGE)                    # the fields allow what the server allows
        self.assertEqual((float(r_min), float(r_max)), physio.MAX_RISE_RANGE)

    def test_the_sentences_that_the_cases_repeat_are_the_servers(self):
        from gazewake import api_physio
        mine = self.js_strings((self.WEB / "selftest" / "statistics_cases.js").read_text(encoding="utf-8"))
        want = {"PH_NOT_SEEN": physio.NOT_SEEN_SENTENCE, "PH_HEART_RATE": physio.HEART_RATE_SENTENCE, "PH_UNIT": physio.UNIT_SENTENCE, "PH_FILES": api_physio.FILES_SENTENCE,
                "PH_ALIGN": api_physio.ALIGNMENT_SENTENCE.format(label='Imported file "walk"', shift="0"), "PH_LOWER": physio.LOWER_BOUND_SENTENCE, "PH_SWEAT": physio.SWEAT_SENTENCE}
        for key, value in want.items():
            self.assertIn(key, mine, f"statistics_cases.js no longer defines {key}")
            self.assertEqual(mine[key], value, f"statistics_cases.js says {key} differently from the server")

    # (unit, title of the column, does an imported line like this make the page ask?) written out by hand; statistics_cases.js holds the same table
    GATE_ROWS = [("uS", "Skin conductance", True), ("uS", "Value", True), ("", "EDA raw", True), ("", "GSR", True), ("microsiemens", "x", True), ("\u00b5S", "x", True),
                 ("\u03bcS", "x", True), ("ms", "IBI", True), ("s", "Interval", True), ("", "Value", False), ("bpm", "Heart rate", False), ("C", "Temperature", False),
                 ("", "Pulse", False), ("bpm", "EDA", False), ("", "Skin_conductance", True), ("", "Electrodermal activity", True), ("m/s", "Speed", False), ("", "Pupil", False),
                 ("ms", "Latency", False), ("s", "Elapsed time", False), ("us", "Sample delta", False), ("\u00b5s", "Sample delta", False), ("us", "EDA", True), ("ms", "RR", True),
                 ("s", "NN", True), ("ms", "Peak to peak", False), ("ms", "Beat interval", True)]

    def test_the_page_asks_for_a_signal_only_if_the_server_could_list_it(self):
        """The rule of the page, applied here in Python to the hand-written table: the unit is microsiemens, or the title says skin conductance (and the unit is not seconds,
        milliseconds or a heart rate), or the unit is seconds or milliseconds AND the title looks like beat intervals. It is never WIDER than what physio.py lists as skin
        conductance or beat intervals (the section must not ask for something that does not exist: a column called 'latency [ms]' made it ask); where it is narrower, the
        narrowing is the rule of the title, and the table says which rows those are."""
        for unit, title, want in self.GATE_ROWS:
            kind = physio.unit_kind(unit)
            eda = kind == "uS" or (physio.eda_name(title) and kind not in ("s", "ms", "bpm"))
            beats = kind in ("s", "ms") and physio.ibi_name(title)
            self.assertEqual(eda or beats, want, (unit, title))
            server_lists = eda or kind in ("s", "ms")
            if want:
                self.assertTrue(server_lists, f"the page would ask for {(unit, title)}, which the server would not list")
            if eda:
                self.assertTrue(want, f"the server lists {(unit, title)} as skin conductance but the page would not ask")

    def test_the_table_is_the_one_of_the_cases_and_the_rule_of_the_page_gives_the_same_answers(self):
        import json
        import shutil
        cases = (self.WEB / "selftest" / "statistics_cases.js").read_text(encoding="utf-8")
        for unit, title, want in self.GATE_ROWS:
            row = json.dumps([unit, title, want]).replace("True", "true").replace("False", "false")
            self.assertIn(row, cases, f"the table of the cases lacks {row}")
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed: the rule of the page was not run")
        script = (
            "globalThis.location = { pathname: '/' };\n"
            f"const S = await import({(self.WEB / 'js' / 'statistics.js').as_uri()!r});\n"
            f"const rows = {json.dumps([[u, t] for u, t, _ in self.GATE_ROWS])};\n"
            "console.log(JSON.stringify(rows.map(([unit, label]) => S.wantsPhysio({ features: ['stats', 'physio'], tracks: [{ kind: 'line', source: 'imported: x', unit, label }] }))));\n")
        r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]), [w for _, _, w in self.GATE_ROWS])

    def test_the_section_is_a_dynamic_import_so_a_dormant_tab_never_requests_its_file(self):
        import re
        stats_js = (self.WEB / "js" / "statistics.js").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"^import [^\n]*statistics_physio", stats_js, re.MULTILINE), "a static import would fetch the file of the section even when it is dormant")
        self.assertIn('import("./statistics_physio.js")', stats_js)
        self.assertIn("if (wantsPhysio(ctx.session))", stats_js)


# ---------------------------------------------------------------------------------------------------------------------------------
# the checks must be able to fail: a copy of the module with one rule broken is judged by a probe that the real module passes
# ---------------------------------------------------------------------------------------------------------------------------------
PROBES = {
    "pnn50_boundary": ('abs(d) > PNN_LIMIT_MS', 'abs(d) >= PNN_LIMIT_MS', """
        from gazewake import physio
        ts, vs, t = [], [], 0.0
        for i in range(100):
            iv = (800, 850)[i % 2]; t += iv / 1000; ts.append(t); vs.append(float(iv))
        m = physio.ibi(ts, vs, "ms")["measures"]
        assert m["pnn50_percent"] == 0.0 and m["rmssd_ms"] == 50.0, m
        """),
    "heart_rate_refused": ('    if kind == "bpm":\n        return {**no, "code": "heart_rate", "reason": HEART_RATE_SENTENCE}\n', '', """
        from gazewake import physio
        ts = [float(k) for k in range(300)]
        assert physio.check_beats(ts, [70.0 + k % 7 for k in range(300)], "bpm")["code"] == "heart_rate"
        assert physio.check_beats(ts, [70.0 + k % 7 for k in range(300)], "bpm")["reason"] == physio.HEART_RATE_SENTENCE
        """),
    "fixed_clock_refused": ('if spread <= EVEN_STEP_SHARE * middle and', 'if False and', """
        from gazewake import physio
        ts = [float(k) for k in range(300)]
        assert physio.check_beats(ts, [800.0 + (k % 7) * 20 for k in range(300)], "ms")["code"] == "fixed_clock"
        """),
    # a clock whose time stamps wobble by a few milliseconds is still a clock (the first version asked for identical steps, which a wobble of +-2 ms defeated)
    "fixed_clock_with_wobble": ('if spread <= EVEN_STEP_SHARE * middle and', 'if spread <= 0.0 and', """
        import random
        from gazewake import physio
        rnd = random.Random(5)
        ts = [k + rnd.uniform(-0.002, 0.002) for k in range(300)]
        c = physio.check_beats(ts, [rnd.gauss(900, 40) for _ in ts], "ms")
        assert (c["ok"], c["code"]) == (False, "fixed_clock"), c
        """),
    "noise_floor": ('floor = max(thr, NOISE_FACTOR * sigma)', 'floor = thr', """
        import random
        from gazewake import physio
        n = 0
        for seed in range(1, 7):
            rnd = random.Random(seed)
            ts = [k / 4 for k in range(2400)]
            n += physio.eda(ts, [2.0 + rnd.gauss(0, 0.03) for _ in ts])["responses"]["count"]
        assert n == 0, n
        """),
    # a gap ENDS 1 s before the onset of a response (its baseline is missing): dropped by the margin rule; the fall that follows is fully seen, so the rule that judges a gap
    # after the peak (further down) is not what drops it
    "gap_exclusion": ('if holes[hi + 1] - holes[lo] > 0:', 'if False:', """
        import math, random
        from gazewake import physio
        def b(t, a):
            if t < 0: return 0.0
            top = math.log(4) * 4 / 3; sc = math.exp(-top / 4) - math.exp(-top / 1.0)
            return a * (math.exp(-t / 4) - math.exp(-t / 1.0)) / sc
        rnd = random.Random(2)
        ts = [k / 4 for k in range(960) if not 95.0 <= k / 4 < 98.5]
        vs = [2.0 + b(t - 99, 0.3) + b(t - 180, 0.3) + rnd.gauss(0, 0.005) for t in ts]
        r = physio.eda(ts, vs)
        assert r["quality"]["dropped_near_gap"] == 1 and r["responses"]["count"] == 1, (r["quality"], r["responses"]["count"])
        """),
    "valid_time_excludes_gaps": ('if abs(g - tj) <= eps:\n            out[k] = vs[j]\n        elif j + 1 < n and ts[j + 1] - tj <= MAX_GAP_S + eps:',
                                 'if abs(g - tj) <= eps:\n            out[k] = vs[j]\n        elif j + 1 < n:', """
        from gazewake import physio
        ts = [k / 4 for k in range(2400) if not 200 <= k / 4 < 210]
        r = physio.eda(ts, [2.0] * len(ts))
        assert r["quality"]["valid_s"] == 590.0, r["quality"]
        """),
    "merge": ('if out and onset <= out[-1][1]:', 'if False:', """
        from gazewake import physio
        ts = [k / 4 for k in range(1200)]
        vs = []
        for t in ts:
            v = 0.0
            if 100 <= t < 102: v = 0.2 * (t - 100) / 2
            elif 102 <= t < 104: v = 0.2 - 0.02 * (t - 102) / 2
            elif 104 <= t < 106: v = 0.18 + 0.04 * (t - 104) / 2
            elif 106 <= t < 116: v = 0.22 * (1 - (t - 106) / 10)
            vs.append(2.0 + v)
        assert physio.eda(ts, vs)["responses"]["count"] == 1
        """),
    "rate_limit": ('step <= (1.0 / MIN_RATE_HZ) * RATE_TOLERANCE', 'step <= 1.0 * RATE_TOLERANCE', """
        from gazewake import physio
        ts = [float(k) for k in range(300)]
        assert physio.eda(ts, [2.0 + 0.01 * (k % 3) for k in range(300)])["detection"]["code"] == "too_slow"
        """),
    "range_check": ('if x < lo_us or x > hi_us:', 'if False:', """
        from gazewake import physio
        ts = [k / 4 for k in range(40)]
        vs = [2.0] * 40; vs[3] = 500.0
        assert physio.eda(ts, vs)["samples"]["out_of_range"] == 1
        """),
    "recovery_needed": ('        if s[j] - climb * (j - p) <= target:\n            return "yes"\n', '        return "yes"\n', """
        import random
        from gazewake import physio
        rnd = random.Random(8)
        ts = [k / 4 for k in range(1200)]
        n = sum(physio.eda(ts, [2.0 + (0.3 if t > 100 else 0.0) + rnd.gauss(0, 0.01) for t in ts])["responses"]["count"] for _ in range(4))
        assert n == 0, n
        """),
    "climb_correction": ('climb = max(0.0, rate[p]) if rate[p] == rate[p] else 0.0', 'climb = 0.0', """
        import random
        from gazewake import physio
        n = 0
        for seed in range(1, 5):
            rnd = random.Random(seed)
            ts = [k / 4 for k in range(2400)]
            n += physio.eda(ts, [2.0 + 0.01 * t + rnd.gauss(0, 0.01) for t in ts])["responses"]["count"]
        assert n <= 1, n
        """),
    # a step of the baseline followed by missing data within 10 s: the fall cannot be judged, so it is not a response (the first version said yes)
    "gap_after_the_peak_hides_the_fall": ('        return "yes" if end == (len(s) - 1 if last_index is None else last_index) else "gap"\n', '        return "yes"\n', """
        import random
        from gazewake import physio
        n = 0
        for seed in range(6):
            rnd = random.Random(seed)
            ts = [k / 4 for k in range(2400) if not 60 <= k / 4 < 70]
            n += physio.eda(ts, [2.0 + (0.3 if t >= 54 else 0.0) + rnd.gauss(0, 0.01) for t in ts])["responses"]["count"]
        assert n == 0, n
        """),
    # noise that wanders slowly (an electrode with a poor contact): the larger, 2-second estimate keeps the floor above it
    "noise_from_a_longer_lag": ('for lag in (1, max(2, int(round(NOISE_LAG_S / step)))):', 'for lag in (1,):', """
        import math, random
        from gazewake import physio
        n = 0
        for seed in range(20):
            rnd = random.Random(seed)
            x, out = rnd.gauss(0, 0.02), []
            for _ in range(2400):
                x = 0.9 * x + rnd.gauss(0, 0.02 * math.sqrt(1 - 0.81))
                out.append(2.0 + x)
            n += physio.eda([k / 4 for k in range(2400)], out)["responses"]["count"]
        assert n <= 8, n
        """),
}


class TheChecksCanFail(unittest.TestCase):
    """For each rule: the probe passes on the real module and fails on a copy in which that rule is broken (the real folder is never changed)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw physio mutants ", ignore_cleanup_errors=True)
        cls.source = (ROOT / "gazewake" / "physio.py").read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_probe(self, tree: Path, code: str):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", f"import sys; sys.path.insert(0, {str(tree)!r})\n" + textwrap.dedent(code)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env, timeout=300)

    def mutant(self, name: str, old: str, new: str) -> Path:
        self.assertEqual(self.source.count(old), 1, f"{name}: the text to break is not in physio.py exactly once")
        tree = Path(self.tmp.name) / name
        shutil.copytree(ROOT / "gazewake", tree / "gazewake", ignore=shutil.ignore_patterns("web", "__pycache__"))
        path = tree / "gazewake" / "physio.py"
        path.write_text(self.source.replace(old, new), encoding="utf-8")
        return tree

    def test_each_rule_is_checked_by_a_probe_that_notices_when_it_is_broken(self):
        for name, (old, new, code) in PROBES.items():
            with self.subTest(rule=name):
                real = self.run_probe(ROOT, code)
                self.assertEqual(real.returncode, 0, f"{name}: the probe fails on the real module: {real.stderr[-400:]}")
                broken = self.run_probe(self.mutant(name, old, new), code)
                self.assertNotEqual(broken.returncode, 0, f"{name}: the probe did not notice that the rule was broken")


if __name__ == "__main__":
    unittest.main(verbosity=2)
