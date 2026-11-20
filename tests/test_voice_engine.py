"""Tests of gazewake/voice_engine.py: the baseline engine of the optional sound-estimate add-on (level, sound above the background, pitch).
Run:  python -I -B -X utf8 tests/test_voice_engine.py          (and the same with `py -3.11` and `py -3.14`)

WHAT THESE TESTS PROVE, AND WHAT THEY DO NOT. All sound here is made up in tests/wav_builder.py (tones, a buzz, seeded noise, silence, DC, clipping). A tone recovered within its stated
tolerance shows that the CODE does what its text says. It is a code-path proof ONLY: it does not show that the numbers mean anything on a real recording (wind, traffic, other people,
a microphone that moves), and nothing in this file may be quoted as accuracy on real recordings.
The expected values are worked out here, not by the engine: decibel values are written as numbers (20*log10(amplitude / sqrt 2)), pitches are the frequencies that the generators were
given, the level and the step boundaries are re-computed by independent code, and the pitch is also compared with a different method (the YIN difference function at the full rate).
The tolerances are the numbers stated in the engine's module text (and repeated as literals in TestTheNumbers); no sleeps, no wall-clock thresholds; the time left is tested with a made-up clock.
The central checks also run against scratch copies of the engine with one deliberate fault each (the real file is never changed) and every copy must be caught.
"""
import ast
import importlib.util
import io
import math
import re
import sys
import tempfile
import threading
import unittest
from array import array
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import check_staged  # noqa: E402
import wav_builder as wb  # noqa: E402
from gazewake import voice, voice_engine as ve, voice_wav as vw  # noqa: E402

SOURCE = ROOT / "gazewake" / "voice_engine.py"
OWN_FILES = ("gazewake/voice_wav.py", "gazewake/voice_engine.py", "tests/wav_builder.py", "tests/test_voice_wav.py", "tests/test_voice_engine.py")
NAN = float("nan")
from voice_oracle import BANNED  # noqa: E402  (the ONE denylist of the add-on: tests/voice_oracle.py, which tests/test_voice.py proves word by word)
# the tolerances of the engine's table, as literals (a change in the engine makes TestTheNumbers fail, on purpose)
LEVEL_TOL, CLIP_TOL, PITCH_TOL, BUZZ_TOL, ABOVE_TOL = 0.1, 0.01, 0.5, 1.0, 0.02
EXPERIMENTAL = "experimental, not validated on real recordings"


class ArrayAudio:
    """The shape of audio that the engine works with (rate_hz, channels, frames, duration_s, blocks()) over a list of mono samples; counts the blocks it hands out."""

    def __init__(self, samples, rate, channels=1, block_frames=None, frames=None, duration_s=None):
        self.samples = array("d", samples)
        self.rate_hz, self.channels = rate, channels
        self.frames = len(self.samples) if frames is None else frames
        self.duration_s = self.frames / rate if duration_s is None else duration_s
        self.block_frames = block_frames or rate * 5
        self.blocks_pulled = 0

    def blocks(self, block_frames=None):
        step = block_frames or self.block_frames
        for i in range(0, len(self.samples), step):
            self.blocks_pulled += 1
            yield self.samples[i:i + step]


def n_frames_of(total, rate, hop_ms):
    return voice.frame_count(total / rate, hop_ms / 1000)


def core(m, sig, rate, hop_ms=200, **kw):
    """The Analysis of module `m` (the real engine or a scratch copy) for the samples `sig`."""
    return m.analyse_blocks([array("d", sig)], rate, len(sig), hop_ms, n_frames_of(len(sig), rate, hop_ms), **kw)


def engine_result(sig, rate, hop_s=0.2, progress=None, engine=None, channels=1):
    audio = ArrayAudio(sig, rate, channels)
    request = voice.make_request(audio.duration_s, hop_s)
    engine = engine or ve.BaselineEngine()
    return request, engine.analyse(audio, request, progress or (lambda fraction: True))


def voiced(values):
    return [v for v in values if v == v and v is not None]


def percent_error(value, expected):
    return abs(value - expected) / expected * 100.0


def step_samples(sig, rate, hop_ms, i):
    """The samples of step i by independent arithmetic: from round-half-up(i * rate * hop / 1000) to the next one, in exact fractions."""
    def first(k):
        return (Fraction(k * rate * hop_ms, 1000) + Fraction(1, 2)).__floor__()
    return sig[first(i):min(first(i + 1), len(sig))]


def lowpassed_noise(seed, rms, seconds, rate, width):
    """Seeded white noise averaged over `width` samples (a boxcar low-pass, no library): wind-like sound with nothing above about rate / width, scaled to the rms."""
    x = wb.noise(seed, 1.0, seconds + width / rate, rate)
    total = [0.0]
    for v in x:
        total.append(total[-1] + v)
    y = [(total[i + width] - total[i]) / width for i in range(len(x) - width)]
    k = rms / math.sqrt(sum(v * v for v in y) / len(y))
    return [v * k for v in y]


def brown_noise(seed, rms, seconds, rate):
    """Seeded leaky-integrated white noise (a falling spectrum, like distant traffic or wind in a microphone), scaled to the rms."""
    y, acc = [], 0.0
    for v in wb.noise(seed, 1.0, seconds, rate):
        acc = 0.995 * acc + v
        y.append(acc)
    k = rms / math.sqrt(sum(v * v for v in y) / len(y))
    return [v * k for v in y]


def footsteps(seed, seconds, rate, *, freq=60.0, tau=0.01, period=0.31, amp=0.1, noise_rms=0.001):
    """White noise at -60 dBFS with a decaying 60 Hz thump every `period` seconds (a footstep, a door)."""
    sig = wb.noise(seed, noise_rms, seconds, rate)
    k = 0
    while int((0.05 + k * period) * rate) < len(sig):
        start = int((0.05 + k * period) * rate)
        for i in range(start, min(len(sig), start + int(0.1 * rate))):
            t = (i - start) / rate
            sig[i] += amp * math.exp(-t / tau) * math.sin(2.0 * math.pi * freq * t)
        k += 1
    return sig


def thump_window(seed, rate=8000, seconds=0.04, at=278):
    """One window of 40 ms: white noise at -60 dBFS and a decaying 60 Hz thump from sample `at` on."""
    x = wb.noise(seed, 0.001, seconds, rate)
    for i in range(at, len(x)):
        t = (i - at) / rate
        x[i] += 0.1 * math.exp(-t / 0.01) * math.sin(2.0 * math.pi * 60.0 * t)
    return x


def autocorrelation_peaks(x, fd):
    """The local maxima (lag, r) of the normalised autocorrelation of one window over the lags of 400 down to 75 Hz, by plain loops: independent of the engine's code."""
    n = len(x)
    mean = sum(x) / n
    xc = [v - mean for v in x]
    t_min, t_max = max(2, int(fd / 400.0)), int(math.ceil(fd / 75.0))
    r = {}
    for t in range(t_min - 1, t_max + 2):
        a, b = xc[:n - t], xc[t:]
        r[t] = sum(p * q for p, q in zip(a, b)) / math.sqrt(sum(v * v for v in a) * sum(v * v for v in b))
    return [(t, r[t]) for t in range(t_min, t_max + 1) if r[t] > r[t - 1] and r[t] >= r[t + 1]]


def brute_floor(levels, half):
    """The background floor by the rule of the module text, by the plainest possible code: for every step the quietest step that is not digital silence among those within `half`, unless
    a quarter or more of them are digital silence (or all are), then -80; never below -80."""
    out = []
    for i in range(len(levels)):
        window = levels[max(0, i - half):i + half + 1]
        silent = sum(1 for v in window if v <= -120.0)
        loud = [v for v in window if v > -120.0]
        out.append(-80.0 if (not loud or silent * 4 >= len(window)) else max(min(loud), -80.0))
    return out


# ---------------------------------------------------------------------------------------------- central checks (also run against faulty copies)
def engine_checks(m) -> set:
    """The names of the central checks that FAIL for the engine module `m` (an empty set for a correct engine)."""
    failed = set()

    def run(name, fn):
        try:
            if fn() is False:
                failed.add(name)
        except AssertionError:
            failed.add(name)
        except Exception:                                  # noqa: BLE001 - a faulty copy may break in any way
            failed.add(name)

    def level_of_sine():
        a = core(m, wb.sine(220, 0.5, 1.0, 16000), 16000)
        assert all(abs(v - (-9.0309)) <= LEVEL_TOL for v in a.level), list(a.level)

    def dc_is_not_sound():
        a = core(m, wb.add_signals(wb.dc(0.3, 1.0, 16000), wb.sine(220, 0.1, 1.0, 16000)), 16000)
        assert all(abs(v - (-23.0103)) <= LEVEL_TOL for v in a.level)

    def level_is_cut_at_zero():
        a = core(m, wb.sine(220, 1.5, 1.0, 16000), 16000)
        assert all(v == 0.0 for v in a.level)

    def tone_pitch():
        for f, rate in ((120, 16000), (300, 16000), (400, 8000), (260, 48000)):
            a = core(m, wb.quantize(wb.sine(f, 0.3, 1.0, rate), "pcm", 16), rate)
            vals = [v for v in a.pitch if v == v]
            assert len(vals) == 5 and all(percent_error(v, f) <= PITCH_TOL for v in vals), (f, rate, list(a.pitch))

    def octave_guard():
        for f in (100, 150, 200, 250, 300, 350):
            a = core(m, wb.quantize(wb.sine(f, 0.3, 0.6, 8000), "pcm", 16), 8000)
            vals = [v for v in a.pitch if v == v]
            assert vals and all(percent_error(v, f) <= PITCH_TOL for v in vals), (f, list(a.pitch))

    def noise_has_no_pitch():
        a = core(m, wb.quantize(wb.noise(1, 0.05, 6.0, 16000), "pcm", 16), 16000)
        assert sum(1 for v in a.pitch if v == v) == 0

    def vote_of_windows():
        two = wb.concat(wb.sine(220, 0.3, 0.12, 16000), wb.silence(0.08, 16000))
        one = wb.concat(wb.sine(220, 0.3, 0.04, 16000), wb.silence(0.16, 16000))
        assert core(m, two, 16000).pitch[0] == core(m, two, 16000).pitch[0] and core(m, two, 16000).pitch[0] > 0
        assert core(m, one, 16000).pitch[0] != core(m, one, 16000).pitch[0]

    def quiet_is_not_looked_at():
        a = core(m, wb.sine(220, 0.001, 1.0, 16000), 16000)                      # about -63 dBFS, above the gate: pitch found
        b = core(m, wb.sine(220, 0.0005 * 0.6, 1.0, 16000), 16000)               # about -71 dBFS: below the gate
        assert sum(1 for v in a.pitch if v == v) == 5 and sum(1 for v in b.pitch if v == v) == 0

    def cancel_inside_the_pitch_loop():
        windows = []
        real = m.window_pitch
        m.window_pitch = lambda x, fd: windows.append(1) or real(x, fd)
        try:
            calls = []

            def progress(fraction):
                calls.append(fraction)
                return len(calls) != 4

            try:
                core(m, wb.sine(220, 0.3, 0.2, 16000), 16000, progress=progress)
                raise AssertionError("not cancelled")
            except voice.Cancelled:
                pass
            assert len(windows) == 1 and len(calls) == 4, (len(windows), len(calls))
        finally:
            m.window_pitch = real

    def silence_and_gaps():
        a = core(m, wb.silence(1.0, 16000), 16000)
        assert list(a.level) == [-120.0] * 5 and list(a.above) == [0.0] * 5 and all(v != v for v in a.pitch)

    def floor_is_a_sliding_minimum():
        levels = [-60.0] * 10 + [-30.0] * 400
        out = m.background_floor(levels, 150)
        assert out[159] == -60.0 and out[160] == -30.0 and out[0] == -60.0 and out[409] == -30.0

    def floor_never_below_the_limit():
        out = m.background_floor([-100.0, -90.0, -75.0, -75.0], 1)                    # quiet but not silent: the floor is cut at -80
        assert out == [-80.0, -80.0, -80.0, -75.0], out
        a = m.above_background([-100.0, -90.0, -75.0, -75.0], 200)                    # the window of 150 steps covers all four: the floor is -80 everywhere
        assert abs(a[2] - 5 / 30) < 1e-12 and abs(a[3] - 5 / 30) < 1e-12 and a[0] == 0.0 and a[1] == 0.0, list(a)

    def silence_is_the_background_when_it_is_a_real_part_of_the_picture():
        out = m.background_floor([-120.0, -120.0, -75.0, -75.0], 1)
        assert out == [-80.0, -80.0, -80.0, -75.0], out                                # a third of the window of step 2 is silent: that counts
        assert m.background_floor([-120.0] * 10 + [-30.0], 20)[10] == -80.0            # a short sound in silence is far above it
        assert m.background_floor([-120.0] * 3, 1) == [-80.0] * 3                      # nothing but silence

    def a_dropout_is_not_the_background():
        levels = [-40.0] * 100
        levels[50] = levels[51] = -120.0
        assert m.background_floor(levels, 150) == [-40.0] * 100
        a = m.above_background(levels, 200)
        assert list(a[:50]) == [0.0] * 50 and list(a[52:]) == [0.0] * 48, list(a)       # a sound that never changes reads 0 on both sides of the gap

    def a_quarter_of_silence_counts():
        one = m.background_floor([-40.0, -120.0] + [-40.0] * 6, 7)[0]                  # step 0 sees 8 steps: one silent is 1/8, left out
        two = m.background_floor([-40.0, -120.0, -120.0] + [-40.0] * 5, 7)[0]          # two silent is exactly 1/4: it counts
        assert (one, two) == (-40.0, -80.0), (one, two)
        a_fifth = m.background_floor([-40.0, -120.0, -120.0] + [-40.0] * 7, 9)[0]      # step 0 sees 10 steps: two silent is 1/5, under a quarter: left out
        three_in_ten = m.background_floor([-40.0, -120.0, -120.0, -120.0] + [-40.0] * 6, 9)[0]
        assert (a_fifth, three_in_ten) == (-40.0, -80.0), (a_fifth, three_in_ten)

    def a_tail_too_short_to_measure_repeats_the_level_before_it():
        rate = 8000
        body = wb.sine(200, 0.3, 1.0, rate)
        for k in (1, 2, 8, 32, 399):                                                    # a tail of 399 samples is 49.9 ms: it has no pitch of its own (a window needs 40 ms: it would have one if it were measured)
            a = core(m, body + wb.sine(200, 0.3, k / rate, rate), rate)
            assert len(a.level) == 6 and a.level[5] == a.level[4] and a.pitch[5] != a.pitch[5] and a.pitch[4] == a.pitch[4], (k, list(a.level), list(a.pitch))
        a = core(m, body + wb.sine(200, 0.3, 400 / rate, rate), rate)                  # 50 ms = ten whole periods: measured by itself, level and pitch
        assert abs(a.level[5] - wb.sine_dbfs(0.3)) <= LEVEL_TOL and abs(a.pitch[5] - 200.0) <= 1.0, (list(a.level), list(a.pitch))

    def the_last_step_takes_all_the_samples_that_are_left():
        rate = 8000
        sig = wb.concat(wb.sine(200, 0.1, 0.6, rate), wb.sine(200, 0.5, 0.4, rate))                # 0.6 s of 0.1, then 0.4 s of 0.5
        a = m.analyse_blocks([array("d", sig)], rate, len(sig), 200, 3)                          # three steps of 0.2 s for one second: the last one is the rest, 0.4 to 1.0 s
        want = 10.0 * math.log10((0.2 * 0.1 ** 2 / 2 + 0.4 * 0.5 ** 2 / 2) / 0.6)                  # the mean square of the rest, by hand: 0.2 s at 0.1 and 0.4 s at 0.5
        assert len(a.level) == 3 and abs(a.level[2] - want) <= LEVEL_TOL and abs(a.level[0] - wb.sine_dbfs(0.1)) <= LEVEL_TOL, (list(a.level), want)

    def two_windows_that_disagree_give_their_mean():
        rate = 16000
        sig = wb.concat(wb.sine(200, 0.3, 0.04, rate), wb.silence(0.04, rate), wb.sine(300, 0.3, 0.04, rate), wb.silence(0.08, rate))     # one step of 0.2 s: windows of 200 Hz, 300 Hz and silence
        a = core(m, sig, rate)
        assert len(a.pitch) == 1 and abs(a.pitch[0] - 250.0) <= 2.5, list(a.pitch)                # two clear windows: the middle of the two (an even number has no middle one)

    def low_frequency_sound_never_stops_the_analysis():
        for sig in (lowpassed_noise(1, 0.03, 4.0, 8000, 40), brown_noise(2, 0.05, 4.0, 8000), footsteps(3, 4.0, 8000)):
            a = core(m, sig, 8000)
            assert len(a.pitch) == 20 and all(v != v or 75.0 <= v <= 400.0 for v in a.pitch)
        assert m.window_pitch(array("d", thump_window(0)), 8000.0) is None             # every peak of this window is negative

    def above_is_db_over_thirty():
        a = m.above_background([-60.0, -45.0, -30.0, 0.0], 200)
        assert a[0] == 0.0 and abs(a[1] - 0.5) < 1e-12 and a[2] == 1.0 and a[3] == 1.0, list(a)

    def boundaries_are_rounded_half_up():
        assert m.step_bound(3, 8001, 200) == 4801 and m.step_bound(2, 8001, 200) == 3200 and m.step_bound(5, 44101, 200) == 44101

    def unvoiced_is_none_not_zero():
        sig = wb.concat(wb.silence(0.4, 16000), wb.sine(220, 0.3, 0.4, 16000))
        audio = ArrayAudio(sig, 16000)
        request = voice.make_request(audio.duration_s, 0.2)
        pitch = m.BaselineEngine().analyse(audio, request, lambda f: True).tracks["pitch_est"]
        assert pitch[0] is None and pitch[1] is None and pitch[2] is not None and 0.0 not in pitch and not any(isinstance(v, float) and v != v for v in pitch)

    for name, fn in (("level_of_sine", level_of_sine), ("dc_is_not_sound", dc_is_not_sound), ("level_is_cut_at_zero", level_is_cut_at_zero), ("tone_pitch", tone_pitch),
                     ("octave_guard", octave_guard), ("noise_has_no_pitch", noise_has_no_pitch), ("vote_of_windows", vote_of_windows),
                     ("quiet_is_not_looked_at", quiet_is_not_looked_at), ("cancel_inside_the_pitch_loop", cancel_inside_the_pitch_loop), ("silence_and_gaps", silence_and_gaps),
                     ("floor_is_a_sliding_minimum", floor_is_a_sliding_minimum), ("floor_never_below_the_limit", floor_never_below_the_limit), ("above_is_db_over_thirty", above_is_db_over_thirty),
                     ("silence_is_the_background_when_it_is_a_real_part_of_the_picture", silence_is_the_background_when_it_is_a_real_part_of_the_picture),
                     ("a_dropout_is_not_the_background", a_dropout_is_not_the_background), ("a_quarter_of_silence_counts", a_quarter_of_silence_counts),
                     ("a_tail_too_short_to_measure_repeats_the_level_before_it", a_tail_too_short_to_measure_repeats_the_level_before_it),
                     ("low_frequency_sound_never_stops_the_analysis", low_frequency_sound_never_stops_the_analysis),
                     ("two_windows_that_disagree_give_their_mean", two_windows_that_disagree_give_their_mean),
                     ("the_last_step_takes_all_the_samples_that_are_left", the_last_step_takes_all_the_samples_that_are_left),
                     ("boundaries_are_rounded_half_up", boundaries_are_rounded_half_up), ("unvoiced_is_none_not_zero", unvoiced_is_none_not_zero)):
        run(name, fn)
    return failed


# one deliberate fault per scratch copy: (text that occurs exactly once in the engine, its faulty replacement, the check that must notice)
MUTANTS = (
    ("db = 10.0 * math.log10(var)", "db = 5.0 * math.log10(var)", "level_of_sine"),
    ("    var = sum(map(mul, seg, seg)) / n - mean * mean", "    var = sum(map(mul, seg, seg)) / n", "dc_is_not_sound"),
    ("LEVEL_FLOOR_DB if db < LEVEL_FLOOR_DB else (LEVEL_CEIL_DB if db > LEVEL_CEIL_DB else db)", "LEVEL_FLOOR_DB if db < LEVEL_FLOOR_DB else db", "level_is_cut_at_zero"),
    ("\nVOICING_THRESHOLD = 0.5\n", "\nVOICING_THRESHOLD = 0.0\n", "noise_has_no_pitch"),
    ("    if len(found) < count // 2 + 1:", "    if len(found) < 1:", "vote_of_windows"),
    ("        before_window()\n        start = min(", "        start = min(", "cancel_inside_the_pitch_loop"),
    ("    shift = 0.5 * (a - c) / den if den < 0.0 else 0.0", "    shift = 0.0", "tone_pitch"),
    ("\nOCTAVE_RATIO = 0.9\n", "\nOCTAVE_RATIO = 1.0\n", "octave_guard"),
    ("pitch = array(\"d\", [math.nan]) * n_frames", "pitch = array(\"d\", [0.0]) * n_frames", "silence_and_gaps"),
    ("[None if v != v else float(v) for v in analysis.pitch]", "[float(v) for v in analysis.pitch]", "unvoiced_is_none_not_zero"),
    ("out[i] = max(levels[window[0]], BACKGROUND_MIN_DB)", "out[i] = levels[window[0]]", "floor_never_below_the_limit"),
    ("\nABOVE_SPAN_DB = 30.0\n", "\nABOVE_SPAN_DB = 20.0\n", "above_is_db_over_thirty"),
    ("        while window and window[0] < lo:", "        while window and window[0] < lo - 1:", "floor_is_a_sliding_minimum"),
    ("        if not window or silent >= SILENCE_SHARE * (hi - lo + 1):", "        if not window or silent >= 0.0 * (hi - lo + 1):", "a_dropout_is_not_the_background"),
    ("        if not window or silent >= SILENCE_SHARE * (hi - lo + 1):", "        if not window or silent > 1e9:", "silence_is_the_background_when_it_is_a_real_part_of_the_picture"),
    ("\nSILENCE_SHARE = 0.25 ", "\nSILENCE_SHARE = 0.5 ", "a_quarter_of_silence_counts"),
    ("\nSILENCE_SHARE = 0.25 ", "\nSILENCE_SHARE = 0.2 ", "a_quarter_of_silence_counts"),
    ("            if levels[nxt] > LEVEL_FLOOR_DB:\n", "            if True:\n", "a_dropout_is_not_the_background"),
    ("                if done and (len(seg) == 0 or (done + 1 >= n_frames and len(seg) < min_level_samples)):", "                if done and len(seg) == 0:", "a_tail_too_short_to_measure_repeats_the_level_before_it"),
    ("\nMIN_LEVEL_STEP_S = 0.05 ", "\nMIN_LEVEL_STEP_S = 0.049 ", "a_tail_too_short_to_measure_repeats_the_level_before_it"),
    ("\nMIN_LEVEL_STEP_S = 0.05 ", "\nMIN_LEVEL_STEP_S = 0.051 ", "a_tail_too_short_to_measure_repeats_the_level_before_it"),
    ("    if best < VOICING_THRESHOLD:", "    if False:", "low_frequency_sound_never_stops_the_analysis"),
    ("    return found[mid] if len(found) % 2 else 0.5 * (found[mid - 1] + found[mid])", "    return found[mid]", "two_windows_that_disagree_give_their_mean"),
    ("                b = total_frames if done + 1 >= n_frames else min(total_frames, step_bound(done + 1, rate_hz, hop_ms))", "                b = min(total_frames, step_bound(done + 1, rate_hz, hop_ms))", "the_last_step_takes_all_the_samples_that_are_left"),
    ("    return found[mid] if len(found) % 2 else 0.5 * (found[mid - 1] + found[mid])", "    return found[mid - 1]", "two_windows_that_disagree_give_their_mean"),
    ("    return (2 * i * rate_hz * hop_ms + 1000) // 2000", "    return (2 * i * rate_hz * hop_ms) // 2000", "boundaries_are_rounded_half_up"),
    ("                if lv >= PITCH_MIN_LEVEL_DB:", "                if True:", "quiet_is_not_looked_at"),
    ("\nPITCH_MIN_LEVEL_DB = -70.0\n", "\nPITCH_MIN_LEVEL_DB = -90.0\n", "quiet_is_not_looked_at"),
)


def load_copy(source_text: str, name: str):
    """Import a scratch copy of the engine from a temporary folder, with the package-relative imports made absolute (that is not a fault)."""
    source_text = source_text.replace("from . import voice\nfrom .voice import", "from gazewake import voice\nfrom gazewake.voice import")
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / f"{name}.py"
        path.write_text(source_text, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    return module


class TestTheNumbers(unittest.TestCase):
    """The numbers of the engine's table, as literals: change one in the engine and a test here fails."""

    def test_the_constants(self):
        self.assertEqual((ve.LEVEL_FLOOR_DB, ve.LEVEL_CEIL_DB, ve.ABOVE_SPAN_DB, ve.BACKGROUND_HALF_WINDOW_S, ve.BACKGROUND_MIN_DB), (-120.0, 0.0, 30.0, 30.0, -80.0))
        self.assertEqual((ve.PITCH_MIN_HZ, ve.PITCH_MAX_HZ, ve.PITCH_TARGET_RATE_HZ, ve.WINDOW_S, ve.WINDOW_SPACING_S), (75.0, 400.0, 8000.0, 0.040, 0.080))
        self.assertEqual((ve.VOICING_THRESHOLD, ve.OCTAVE_RATIO, ve.PITCH_MIN_LEVEL_DB, ve.ETA_MIN_BLOCKS), (0.5, 0.9, -70.0, 2))
        self.assertEqual((ve.LEVEL_TOL_DB, ve.CLIP_TOL_DB, ve.PITCH_TOL_PERCENT, ve.BUZZ_PITCH_TOL_PERCENT, ve.EDGE_STEPS, ve.ABOVE_TOL, ve.NOISE_CLEAR_MAX_SHARE),
                         (LEVEL_TOL, CLIP_TOL, PITCH_TOL, BUZZ_TOL, 1, ABOVE_TOL, 0.05))

    def test_the_tracks_are_the_ones_of_the_interface_and_are_named_without_the_banned_words(self):
        self.assertEqual((ve.TRACK_LEVEL, ve.TRACK_ABOVE, ve.TRACK_PITCH), ("sound_level_est", "sound_above_background_est", "pitch_est"))
        self.assertEqual((ve.TRACK_LEVEL, ve.TRACK_ABOVE, ve.TRACK_PITCH), tuple(voice.TRACK_IDS))
        for name in voice.TRACK_IDS:
            self.assertIsNone(re.search(r"voice|activity", name))
        for track in voice.TRACKS:                                              # what the engine produces lies inside what the interface accepts
            if track.id == ve.TRACK_LEVEL:
                self.assertTrue(track.lo <= ve.LEVEL_FLOOR_DB < ve.LEVEL_CEIL_DB <= track.hi)
            if track.id == ve.TRACK_PITCH:
                self.assertTrue(track.lo <= ve.PITCH_MIN_HZ < ve.PITCH_MAX_HZ <= track.hi)

    def test_the_longest_file_has_a_whole_number_of_frames_within_the_limit_at_every_allowed_step(self):
        self.assertEqual(voice.MAX_AUDIO_S, 19800.0)
        self.assertEqual(voice.frame_count(19800.0, 0.2), 99000)
        self.assertEqual(voice.frame_count(19800.0, 0.1), 198000)
        self.assertLessEqual(198000, voice.MAX_FRAMES)
        self.assertEqual(voice.MAX_RATE_CHANNELS, 192000)
        self.assertEqual((vw.MAX_AUDIO_S, vw.MIN_RATE_HZ, vw.MAX_RATE_HZ, vw.MAX_CHANNELS), (voice.MAX_AUDIO_S, voice.MIN_RATE_HZ, voice.MAX_RATE_HZ, voice.MAX_CHANNELS))

    def test_the_engine_says_what_it_is(self):
        engine = ve.BaselineEngine()
        self.assertIsNone(voice.check_engine_shape(engine))
        self.assertRegex(engine.name, voice.ENGINE_NAME_RE)
        self.assertEqual(engine.name, "baseline")
        self.assertEqual(engine.label, "Basic estimate of sound level, sound above the background and pitch (experimental, not validated on real recordings)")
        self.assertEqual(engine.note, "Plain arithmetic, no model. Checked on made-up sound only; it may be wrong on a real recording.")        # (the status shows it word for word)
        self.assertIn(EXPERIMENTAL, engine.label)
        self.assertIn(EXPERIMENTAL, SOURCE.read_text(encoding="utf-8"))
        self.assertIsNone(engine.available())
        self.assertIn("MIT", engine.licence)


class TestStepBoundaries(unittest.TestCase):
    def test_hand_computed_boundaries(self):
        cases = [(16000, 200, [0, 3200, 6400, 9600]), (44100, 200, [0, 8820, 17640]), (11025, 200, [0, 2205, 4410]), (8001, 200, [0, 1600, 3200, 4801, 6401, 8001]),
                 (8000, 100, [0, 800, 1600]), (8000, 1000, [0, 8000, 16000]), (8001, 100, [0, 800, 1600, 2400, 3200, 4001])]
        for rate, hop, want in cases:
            with self.subTest(rate=rate, hop=hop):
                self.assertEqual([ve.step_bound(i, rate, hop) for i in range(len(want))], want)

    def test_every_boundary_is_the_exact_fraction_rounded_half_up_so_a_second_is_always_five_steps(self):
        for rate in (8000, 8001, 11025, 22050, 44100, 44101, 47999, 96000, 192000):
            for hop in (100, 200, 300, 1000):
                for i in (0, 1, 2, 3, 7, 99, 12345):
                    exact = Fraction(i * rate * hop, 1000)
                    self.assertEqual(ve.step_bound(i, rate, hop), (exact + Fraction(1, 2)).__floor__(), (rate, hop, i))
            self.assertEqual(ve.step_bound(5, rate, 200), rate)


class TestLevel(unittest.TestCase):
    def test_hand_computed_decibels_of_sines(self):
        # 20 * log10(amplitude / sqrt 2), written as numbers
        for amp, want in ((1.0, -3.0103), (0.5, -9.0309), (0.1, -23.0103), (0.01, -43.0103), (0.001, -63.0103)):
            for rate in (8000, 16000, 48000):
                for freq in (110, 173, 440, 1000, 3000):
                    with self.subTest(amp=amp, rate=rate, freq=freq):
                        sig = wb.quantize(wb.sine(freq, amp, 1.0, rate), "pcm", 16)
                        levels = core(ve, sig, rate).level
                        self.assertEqual(len(levels), 5)
                        for v in levels:
                            self.assertLessEqual(abs(v - want), LEVEL_TOL)
                        self.assertAlmostEqual(want, wb.sine_dbfs(amp), places=3)           # the literal agrees with the independent formula

    def test_the_level_of_noise_and_of_a_buzz_is_the_level_of_the_same_samples_by_independent_code(self):
        rate = 16000
        for name, sig in (("noise", wb.noise(3, 0.05, 2.0, rate)), ("buzz", wb.buzz(150, 0.4, 2.0, rate, 8)), ("two tones", wb.add_signals(wb.sine(300, 0.2, 2.0, rate), wb.sine(1100, 0.1, 2.0, rate)))):
            with self.subTest(name):
                levels = core(ve, sig, rate).level
                for i, v in enumerate(levels):
                    self.assertAlmostEqual(v, wb.rms_dbfs(step_samples(sig, rate, 200, i), subtract_mean=True), places=6)

    def test_eight_bit_files_keep_the_level_tolerance_only_for_a_sine_of_minus_25_dbfs_or_louder_and_the_limit_below_is_pinned(self):
        rate = 16000
        errors = {}
        for amp in (0.3, 0.2, 0.1, 0.03, 0.01, 0.003):
            sig = wb.quantize(wb.sine(220, amp, 1.0, rate), "pcm", 8)
            levels = core(ve, sig, rate).level
            errors[amp] = max(abs(v - wb.sine_dbfs(amp)) for v in levels)
        self.assertEqual(ve.EIGHT_BIT_LEVEL_FROM_DB, -25.0)
        for amp in (0.3, 0.2, 0.1):                                              # -13.5, -17.0, -23.0 dBFS: at or above the limit, inside the tolerance
            self.assertGreaterEqual(wb.sine_dbfs(amp), ve.EIGHT_BIT_LEVEL_FROM_DB)
            self.assertLessEqual(errors[amp], LEVEL_TOL, amp)
        self.assertLess(wb.sine_dbfs(0.03), ve.EIGHT_BIT_LEVEL_FROM_DB)          # below the limit nothing is claimed: -33.5 dBFS is 0.22 dB off
        self.assertGreater(errors[0.03], LEVEL_TOL)                              # -33.5 dBFS: 0.22 dB off, about 0.2 as the module text says
        self.assertLessEqual(errors[0.03], 0.25)
        self.assertGreater(errors[0.01], 0.4)                                    # -43.0 dBFS: 0.43 dB off
        self.assertLessEqual(errors[0.01], 0.5)
        self.assertEqual(core(ve, wb.quantize(wb.sine(220, 0.003, 1.0, rate), "pcm", 8), rate).level[0], -120.0)     # -53.5 dBFS: under half a step, silence

    def test_a_constant_offset_is_not_sound(self):
        rate = 16000
        a = core(ve, wb.add_signals(wb.dc(0.3, 1.0, rate), wb.sine(220, 0.1, 1.0, rate)), rate)
        for v in a.level:
            self.assertLessEqual(abs(v - (-23.0103)), LEVEL_TOL)
        a = core(ve, wb.dc(0.5, 1.0, rate), rate)
        self.assertEqual(list(a.level), [-120.0] * 5)
        self.assertTrue(all(v != v for v in a.pitch))

    def test_silence_is_the_smallest_value_and_has_no_pitch_and_nothing_above_the_background(self):
        a = core(ve, wb.silence(1.0, 16000), 16000)
        self.assertEqual((list(a.level), list(a.above)), ([-120.0] * 5, [0.0] * 5))
        self.assertTrue(all(v != v for v in a.pitch))

    def test_clipping_a_full_scale_square_wave_is_zero_dbfs_and_a_float_beyond_full_scale_is_cut_at_zero(self):
        rate = 16000
        square = [1.0 if (i // 36) % 2 == 0 else -1.0 for i in range(rate)]
        for v in core(ve, square, rate).level:
            self.assertLessEqual(abs(v - 0.0), CLIP_TOL)
        loud = core(ve, wb.sine(220, 1.5, 1.0, rate), rate)
        self.assertEqual(list(loud.level), [0.0] * 5)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in loud.above))

    def test_a_signal_with_values_that_are_not_numbers_counts_as_silence_not_as_a_crash(self):
        sig = [NAN] * 1600 + wb.sine(220, 0.3, 0.2, 16000)[:1600]
        a = core(ve, sig, 16000, hop_ms=100)
        self.assertEqual(a.level[0], -120.0)
        self.assertTrue(all(math.isfinite(v) and -120.0 <= v <= 0.0 for v in a.level))

    def test_one_sample_and_very_short_recordings(self):
        a = core(ve, [0.5], 8000)
        self.assertEqual((len(a.level), a.level[0], a.pitch[0] != a.pitch[0]), (1, -120.0, True))           # one value has no spread: nothing to measure
        a = core(ve, wb.sine(200, 0.5, 0.03, 16000), 16000)                                                    # 30 ms = 6 whole periods of 200 Hz, shorter than a window of 40 ms: a level, no pitch
        self.assertEqual(len(a.level), 1)
        self.assertLessEqual(abs(a.level[0] - (-9.0309)), LEVEL_TOL)
        self.assertTrue(a.pitch[0] != a.pitch[0])


class TestAboveTheBackground(unittest.TestCase):
    def test_hand_computed_cases_of_the_background(self):
        levels = [-60.0] * 10 + [-30.0] * 400
        out = ve.background_floor(levels, 150)
        self.assertEqual((out[0], out[150], out[159], out[160], out[300], out[409]), (-60.0, -60.0, -60.0, -30.0, -30.0, -30.0))     # the last quiet step leaves the window of 150 after step 159
        a = ve.above_background(levels, 200)
        self.assertEqual((a[159], a[160]), (1.0, 0.0))                       # a sound that never stops is its own background
        levels = [-60.0] * 100 + [-30.0] * 100 + [-60.0] * 100
        a = ve.above_background(levels, 200)
        self.assertEqual([a[50], a[100], a[150], a[199], a[200], a[250]], [0.0, 1.0, 1.0, 1.0, 0.0, 0.0])

    def test_the_window_is_thirty_seconds_each_way_at_any_step_length(self):
        levels = [-60.0] + [-30.0] * 700
        for hop_ms, half in ((200, 150), (100, 300), (1000, 30)):
            a = ve.above_background(levels, hop_ms)
            self.assertEqual((a[half], a[half + 1]), (1.0, 0.0), hop_ms)       # the quiet first step is inside the window up to `half` steps away, and gone one step later

    def test_the_floor_is_never_below_minus_eighty_so_a_gap_of_digital_silence_does_not_make_everything_loud(self):
        levels = [-120.0, -120.0, -75.0, -75.0]
        self.assertEqual(ve.background_floor(levels, 1), [-80.0, -80.0, -80.0, -75.0])
        a = ve.above_background(levels, 200)                               # the window of 150 steps covers all four: the floor is -80 everywhere
        self.assertEqual((a[0], a[1]), (0.0, 0.0))
        self.assertAlmostEqual(a[2], 5 / 30, places=12)
        self.assertAlmostEqual(a[3], 5 / 30, places=12)

    def test_the_sliding_minimum_equals_a_brute_force_minimum_for_seeded_random_levels(self):
        import random
        rng = random.Random(11)
        for n, half in ((1, 1), (2, 1), (5, 2), (40, 3), (301, 7), (500, 150), (60, 500)):
            levels = [rng.choice((-120.0, -90.0, -75.0, -60.0, -33.3, -10.0, 0.0)) + rng.random() for _ in range(n)]
            want = [max(min(levels[max(0, i - half):i + half + 1]), -80.0) for i in range(n)]
            self.assertEqual(ve.background_floor(levels, half), want, (n, half))

    def test_the_floor_equals_the_plain_rule_for_seeded_random_levels_with_exact_digital_silence(self):
        import random
        rng = random.Random(23)
        for n, half in ((1, 1), (2, 1), (9, 4), (12, 2), (40, 3), (301, 7), (500, 150), (60, 500)):
            levels = [rng.choice((-120.0, -120.0, -120.0, -110.0, -90.0, -75.0, -60.0, -33.3, -10.0, 0.0)) for _ in range(n)]
            self.assertEqual(ve.background_floor(levels, half), brute_floor(levels, half), (n, half))

    def test_hand_computed_cases_of_digital_silence_in_the_background(self):
        # a dropout of two steps in 100: left out, the sound on both sides keeps its own background
        levels = [-40.0] * 100
        levels[50] = levels[51] = -120.0
        self.assertEqual(ve.background_floor(levels, 150), [-40.0] * 100)
        # padding of 10 steps in front of 290 steps of sound: the step 0 sees 151 steps of which 10 are silent (6.6 %): left out
        levels = [-120.0] * 10 + [-40.0] * 290
        floor = ve.background_floor(levels, 150)
        self.assertEqual((floor[0], floor[100], floor[299]), (-40.0, -40.0, -40.0))
        # a window that is mostly silence: the silence is the background, the sound is far above it
        levels = [-120.0] * 150 + [-40.0] * 5 + [-120.0] * 150
        a = ve.above_background(levels, 200)
        self.assertEqual([a[0], a[150], a[154], a[155]], [0.0, 1.0, 1.0, 0.0])
        # one quiet step that is not silent: it is the background of the steps around it, as before
        levels = [-40.0] * 20 + [-100.0] + [-40.0] * 20
        self.assertEqual(set(ve.background_floor(levels, 150)), {-80.0})

    def test_one_dropout_of_digital_silence_in_steady_noise_does_not_make_the_steps_near_it_read_far_above(self):
        rate = 8000
        sig = wb.noise(7, 0.01, 70.0, rate)                                         # -40 dBFS, steady
        for i in range(int(30.0 * rate), int(30.4 * rate)):                         # 0.4 s of exact zeros: steps 150 and 151
            sig[i] = 0.0
        a = core(ve, sig, rate)
        self.assertEqual((len(a.above), a.level[150], a.level[151]), (350, -120.0, -120.0))
        self.assertLessEqual(max(a.above), 0.05)                                    # the noise wanders by about 1 dB over 70 s: 0.03; the rule before gave 1.0 for every step within 30 s of the gap

    def test_a_last_step_of_a_few_samples_does_not_move_the_background_of_the_steps_before_it(self):
        rate = 8000
        body = wb.noise(9, 0.01, 6.0, rate)
        base = max(core(ve, body, rate).above)
        self.assertLessEqual(base, 0.05)
        for k in (1, 2, 5, 8, 32, 399):
            with self.subTest(tail_samples=k):
                a = core(ve, body + wb.noise(10, 0.01, k / rate, rate), rate)
                self.assertEqual(len(a.level), 31)
                self.assertEqual(a.level[30], a.level[29])
                self.assertLessEqual(max(a.above), base + 1e-12)                  # exactly what the file without the tail gives: the tail adds nothing
        a = core(ve, body + wb.noise(10, 0.01, 400 / rate, rate), rate)         # 50 ms: measured by itself (a noise step of 400 samples is within a fraction of a decibel)
        self.assertNotEqual(a.level[30], a.level[29])
        self.assertLessEqual(abs(a.level[30] - a.level[29]), 1.0)

    def test_one_value_is_db_over_thirty_cut_to_zero_and_one(self):
        a = ve.above_background([-60.0, -54.0, -45.0, -30.0, 0.0, -75.0], 200)       # the floor of all six is -75: (level + 75) / 30
        for i, want in enumerate((0.5, 0.7, 1.0, 1.0, 1.0, 0.0)):
            self.assertAlmostEqual(a[i], want, places=12, msg=i)
        a = ve.above_background([-60.0, -54.0, -45.0, -30.0, 0.0], 200)               # the floor of all five is -60
        for i, want in enumerate((0.0, 0.2, 0.5, 1.0, 1.0)):
            self.assertAlmostEqual(a[i], want, places=12, msg=i)

    def test_known_steps_above_a_steady_background(self):
        rate = 16000
        for db, want in ((6, 0.2), (15, 0.5), (24, 0.8), (30, 1.0), (45, 1.0)):
            with self.subTest(db=db):
                sig = wb.concat(wb.sine(300, 0.01, 4.0, rate), wb.sine(300, 0.01 * 10 ** (db / 20), 2.0, rate), wb.sine(300, 0.01, 4.0, rate))
                a = core(ve, sig, rate).above
                self.assertEqual(len(a), 50)
                for i in range(50):
                    self.assertLessEqual(abs(a[i] - (want if 20 <= i < 30 else 0.0)), ABOVE_TOL, i)

    def test_a_burst_over_seeded_noise_is_seen_in_the_steps_it_covers_give_or_take_one_step(self):
        rate = 16000
        sig = wb.quantize(wb.concat(wb.noise(1, 0.001, 5.0, rate), wb.sine(200, 0.1, 1.0, rate), wb.noise(2, 0.001, 5.0, rate)), "pcm", 16)
        a = core(ve, sig, rate)
        for i, v in enumerate(a.above):
            if 25 <= i < 30:
                self.assertGreaterEqual(v, 1.0 - ABOVE_TOL, i)
            elif i < 25 - 1 or i >= 30 + 1:
                self.assertLessEqual(v, ABOVE_TOL, i)                          # the noise itself wanders by a fraction of a decibel: well under 1/30 above its own minimum
        self.assertEqual(sum(1 for v in a.above if v > 0.5), 5)


class TestPitch(unittest.TestCase):
    def test_a_window_whose_every_autocorrelation_peak_is_negative_has_no_pitch_and_does_not_raise(self):
        for seed in range(5):
            x = thump_window(seed)
            peaks = autocorrelation_peaks(x, 8000.0)                              # by independent code: the situation is really there (white noise and a decaying 60 Hz thump)
            self.assertTrue(peaks and max(r for _, r in peaks) < 0, (seed, peaks[:3]))
            self.assertIsNone(ve.window_pitch(array("d", x), 8000.0), seed)

    def test_wind_hum_and_footsteps_never_stop_the_analysis_and_never_give_a_pitch_outside_the_range(self):
        signals = {"low-passed noise (8 kHz)": (lowpassed_noise(1, 0.03, 4.0, 8000, 40), 8000), "low-passed noise (16 kHz)": (lowpassed_noise(5, 0.03, 4.0, 16000, 80), 16000),
                   "brown noise": (brown_noise(2, 0.05, 4.0, 8000), 8000), "footsteps": (footsteps(3, 4.0, 8000), 8000),
                   "hum with harmonics and noise": (wb.add_signals(wb.buzz(50, 0.2, 4.0, 8000, 6), wb.noise(4, 0.02, 4.0, 8000)), 8000),
                   "impulse train": ([1.0 if i % 400 == 0 else 0.0 for i in range(32000)], 8000)}
        for name, (sig, rate) in signals.items():
            with self.subTest(name):
                request, result = engine_result(sig, rate)                         # the whole engine, then the validator of the interface
                voice.validate_result(request, result)
                self.assertTrue(all(v is None or 75.0 <= v <= 400.0 for v in result.tracks["pitch_est"]))

    def test_steady_tones_across_the_range_and_all_rates_are_found_within_the_tolerance(self):
        for rate in (8000, 11025, 16000, 22050, 44100, 48000, 96000):
            for freq in (75, 80, 100, 120, 150, 173, 220, 260, 300, 333, 380, 400):
                with self.subTest(rate=rate, freq=freq):
                    values = core(ve, wb.quantize(wb.sine(freq, 0.3, 0.8, rate), "pcm", 16), rate).pitch
                    self.assertEqual(len(values), 4)
                    for v in values:
                        self.assertEqual(v, v)
                        self.assertLessEqual(percent_error(v, freq), PITCH_TOL)

    def test_a_buzz_with_many_harmonics_is_found_at_its_main_frequency(self):
        for f0 in (80, 100, 150, 200, 300, 390):
            for harmonics in (3, 8, 20):
                with self.subTest(f0=f0, harmonics=harmonics):
                    values = core(ve, wb.quantize(wb.buzz(f0, 0.4, 0.8, 16000, harmonics), "pcm", 16), 16000).pitch
                    self.assertEqual(sum(1 for v in values if v == v), 4)
                    for v in values:
                        self.assertLessEqual(percent_error(v, f0), BUZZ_TOL)

    def test_the_pitch_agrees_with_an_independent_method_the_difference_function_at_the_full_rate(self):
        rate = 8000
        cases = {"tone 130": wb.quantize(wb.sine(130, 0.3, 0.4, rate), "pcm", 16), "tone 345": wb.quantize(wb.sine(345, 0.3, 0.4, rate), "pcm", 16),
                 "buzz 110": wb.quantize(wb.buzz(110, 0.4, 0.4, rate, 10), "pcm", 16), "buzz 250": wb.quantize(wb.buzz(250, 0.4, 0.4, rate, 6), "pcm", 16),
                 "tone and noise": wb.quantize(wb.add_signals(wb.sine(190, 0.3, 0.4, rate), wb.noise(5, 0.03, 0.4, rate)), "pcm", 16)}
        for name, sig in cases.items():
            with self.subTest(name):
                mine = core(ve, sig, rate).pitch[0]
                theirs = wb.oracle_pitch(sig[:1000], rate, 75.0, 400.0)
                self.assertIsNotNone(theirs, "the independent method found no pitch in a signal that has one")
                self.assertEqual(mine, mine)
                self.assertLessEqual(percent_error(mine, theirs), PITCH_TOL, (mine, theirs))

    def test_the_independent_method_also_says_there_is_no_pitch_where_the_engine_says_so(self):
        rate = 8000
        noise = wb.quantize(wb.noise(9, 0.1, 0.4, rate), "pcm", 16)
        self.assertIsNone(wb.oracle_pitch(noise[:1000], rate, 75.0, 400.0))
        self.assertTrue(core(ve, noise, rate).pitch[0] != core(ve, noise, rate).pitch[0])

    def test_white_noise_has_a_pitch_in_almost_no_step_and_silence_and_a_constant_in_none(self):
        for seed, rms in ((1, 0.3), (2, 0.05), (3, 0.005), (4, 0.0005)):
            with self.subTest(seed=seed, rms=rms):
                a = core(ve, wb.quantize(wb.noise(seed, rms, 6.0, 16000), "pcm", 16), 16000)
                self.assertLessEqual(sum(1 for v in a.pitch if v == v) / len(a.pitch), 0.05)
        for sig in (wb.silence(1.0, 16000), wb.dc(0.4, 1.0, 16000)):
            self.assertTrue(all(v != v for v in core(ve, sig, 16000).pitch))

    def test_below_the_range_nothing_at_the_edges_the_edge_and_above_it_never_a_value_outside_the_range(self):
        def pitch_of(freq):
            return core(ve, wb.quantize(wb.sine(freq, 0.3, 0.8, 16000), "pcm", 16), 16000).pitch
        for freq in (50, 60, 70):
            self.assertTrue(all(v != v for v in pitch_of(freq)), freq)               # the period is longer than the longest lag looked at
        for freq in (410, 450, 500, 700, 1000, 2000):
            for v in pitch_of(freq):
                self.assertTrue(v != v or 75.0 <= v <= 400.0, (freq, v))            # an octave or more too low, or the limit itself, never a value above 400
        self.assertEqual(pitch_of(410)[0], 400.0)                                      # just above the range: the limit
        self.assertLessEqual(percent_error(pitch_of(450)[0], 225.0), PITCH_TOL)              # well above it: an octave too low, as the module text says

    def test_a_tone_below_the_level_gate_is_not_looked_at_and_one_above_it_is(self):
        loud = core(ve, wb.sine(220, 10 ** (-67 / 20) * math.sqrt(2), 1.0, 16000), 16000)       # -67 dBFS
        quiet = core(ve, wb.sine(220, 10 ** (-73 / 20) * math.sqrt(2), 1.0, 16000), 16000)      # -73 dBFS
        self.assertEqual(sum(1 for v in loud.pitch if v == v), 5)
        self.assertEqual(sum(1 for v in quiet.pitch if v == v), 0)
        self.assertAlmostEqual(loud.level[0], -67.0, delta=LEVEL_TOL)
        self.assertAlmostEqual(quiet.level[0], -73.0, delta=LEVEL_TOL)

    def test_a_step_has_a_pitch_when_more_than_half_of_its_three_windows_are_clear(self):
        rate = 16000
        two = wb.concat(wb.sine(220, 0.3, 0.12, rate), wb.silence(0.08, rate))               # windows 0-40 ms and 80-120 ms are tone, 160-200 ms is silence
        one = wb.concat(wb.sine(220, 0.3, 0.04, rate), wb.silence(0.16, rate))
        none = wb.silence(0.2, rate)
        got = core(ve, two, rate).pitch[0]
        self.assertTrue(got == got and percent_error(got, 220) <= PITCH_TOL)
        self.assertTrue(core(ve, one, rate).pitch[0] != core(ve, one, rate).pitch[0])
        self.assertTrue(core(ve, none, rate).pitch[0] != core(ve, none, rate).pitch[0])

    def test_the_number_of_windows_of_a_step_is_one_three_or_thirteen_for_a_tenth_a_fifth_and_a_whole_second(self):
        for hop_ms, windows in ((100, 1), (200, 3), (300, 4), (1000, 13)):
            with self.subTest(hop_ms=hop_ms):
                seen = []
                real = ve.window_pitch
                with mock.patch.object(ve, "window_pitch", lambda x, fd: seen.append(len(x)) or real(x, fd)):
                    a = core(ve, wb.sine(220, 0.3, hop_ms / 1000, 16000), 16000, hop_ms=hop_ms)
                self.assertEqual(len(a.pitch), 1)
                self.assertEqual(len(seen), windows)
                self.assertEqual(set(seen), {320})                       # every window is 40 ms: 640 samples at 16 kHz, 320 after the reduction to 8 kHz
                self.assertTrue(a.pitch[0] == a.pitch[0] and percent_error(a.pitch[0], 220) <= PITCH_TOL)

    def test_other_steps_than_a_fifth_of_a_second_are_followed(self):
        for hop_s in (0.1, 0.3, 1.0):
            with self.subTest(hop_s=hop_s):
                request, result = engine_result(wb.quantize(wb.sine(180, 0.3, 2.0, 16000), "pcm", 16), 16000, hop_s)
                self.assertEqual(result.hop_s, hop_s)
                pitch = result.tracks["pitch_est"]
                self.assertEqual(len(pitch), request.n_frames)
                for v in pitch:
                    self.assertTrue(v is not None and percent_error(v, 180) <= PITCH_TOL)
        self.assertEqual(voice.frame_count(2.0, 0.3), 7)


class TestCancelAndEta(unittest.TestCase):
    def tone_audio(self):
        return ArrayAudio(wb.sine(220, 0.3, 0.2, 16000), 16000)           # exactly one step with three windows

    def windows_during(self, fn):
        windows = []
        real = ve.window_pitch
        with mock.patch.object(ve, "window_pitch", lambda x, fd: windows.append(1) or real(x, fd)):
            try:
                fn()
            except voice.Cancelled:
                return len(windows), True
        return len(windows), False

    def test_a_stop_inside_the_pitch_loop_computes_nothing_more_and_asks_nothing_more(self):
        # progress is asked: (1) before the first block, (2) before the step, (3) (4) (5) before the three windows, (6) after the block, (7) at the end
        for stop_at, windows in ((1, 0), (2, 0), (3, 0), (4, 1), (5, 2), (6, 3), (7, 3)):
            with self.subTest(stop_at=stop_at):
                calls = []

                def progress(fraction):
                    calls.append(fraction)
                    return len(calls) != stop_at

                audio = self.tone_audio()
                got, cancelled = self.windows_during(lambda: ve.BaselineEngine().analyse(audio, voice.make_request(audio.duration_s, 0.2), progress))
                self.assertEqual((got, cancelled, len(calls)), (windows, True, stop_at))
                self.assertEqual(audio.blocks_pulled, 0 if stop_at == 1 else 1)

    def test_without_a_stop_progress_is_asked_seven_times_and_the_fractions_never_go_back(self):
        calls = []
        audio = self.tone_audio()
        result = ve.BaselineEngine().analyse(audio, voice.make_request(audio.duration_s, 0.2), lambda f: calls.append(f) or True)
        self.assertEqual(len(calls), 7)
        self.assertEqual(calls[0], 0.0)
        self.assertEqual(calls[-1], 1.0)
        self.assertEqual(calls, sorted(calls))
        self.assertTrue(all(0.0 <= f <= 1.0 for f in calls))
        self.assertEqual(len(result.tracks["pitch_est"]), 1)

    def test_a_stop_through_the_real_wrapper_with_an_event_at_the_second_window_ends_with_two_windows_and_the_plain_cancelled_answer(self):
        gate = voice.Gate()
        fp = voice.Fingerprint(size=1, mtime_ns=1, digest="0")
        gate.confirm("a", fp, voice.CONFIRMATION_VERSION)
        permit = gate.authorize("a", fp, "a place")
        gate.start(permit, fp, "a place")
        stop = threading.Event()
        windows = []
        real = ve.window_pitch

        def counting(x, fd):
            windows.append(1)
            if len(windows) == 2:
                stop.set()
            return real(x, fd)

        audio = self.tone_audio()
        with mock.patch.object(ve, "window_pitch", counting), self.assertRaises(voice.VoiceError) as cm:
            voice.run_engine(ve.BaselineEngine(), audio, voice.make_request(audio.duration_s, 0.2), permit, is_cancelled=stop.is_set)
        self.assertEqual((cm.exception.code, len(windows)), ("cancelled", 2))
        self.assertEqual(str(cm.exception), voice.SENTENCES["cancelled"])

    def test_a_long_recording_stops_within_one_window_after_the_stop_and_pulls_no_more_blocks(self):
        rate = 8000
        audio = ArrayAudio(wb.sine(200, 0.3, 4.0, rate), rate, block_frames=rate)           # four blocks of one second
        request = voice.make_request(audio.duration_s, 0.2)
        windows = []
        real = ve.window_pitch
        stop = threading.Event()

        def counting(x, fd):
            windows.append(1)
            if len(windows) == 7:                                                            # in the middle of the third step
                stop.set()
            return real(x, fd)

        tracker = voice.Progress(None, stop.is_set)
        with mock.patch.object(ve, "window_pitch", counting), self.assertRaises(voice.Cancelled):
            ve.BaselineEngine().analyse(audio, request, tracker)
        self.assertEqual(len(windows), 7)
        self.assertEqual(audio.blocks_pulled, 1)

    def test_the_time_left_is_elapsed_times_the_rest_over_the_done_part(self):
        for elapsed, fraction, want in ((10.0, 0.25, 30.0), (10.0, 0.5, 10.0), (0.0, 0.5, 0.0), (5.0, 1.0, 0.0), (3.0, 1.5, 0.0), (7.5, 0.75, 2.5)):
            self.assertAlmostEqual(ve.eta_seconds(elapsed, fraction), want, places=12, msg=(elapsed, fraction))
        for elapsed, fraction in ((5.0, 0.0), (5.0, -0.1), (-1.0, 0.5), (NAN, 0.5), (5.0, NAN), (math.inf, 0.5), (5.0, math.inf), ("5", 0.5), (5.0, None)):
            self.assertIsNone(ve.eta_seconds(elapsed, fraction), (elapsed, fraction))

    def test_the_estimate_comes_from_the_second_block_on_and_follows_a_made_up_clock(self):
        rate = 8000
        audio = ArrayAudio(wb.sine(200, 0.3, 4.0, rate), rate, block_frames=rate)           # four blocks of one second
        ticks = iter([0.0, 10.0, 20.0, 30.0])                                                # the first reading is the start; one more for each estimate
        seen, per_call = [], []
        engine = ve.BaselineEngine(clock=lambda: next(ticks), on_eta=seen.append)
        engine.analyse(audio, voice.make_request(audio.duration_s, 0.2), lambda f: per_call.append((f, engine.eta_s)) or True)
        self.assertEqual(len(seen), 3)
        self.assertAlmostEqual(seen[0], 10.0, places=9)                                       # after block 2: 10 s for half
        self.assertAlmostEqual(seen[1], 20.0 * 0.25 / 0.75, places=9)                         # after block 3: 20 s for three quarters
        self.assertAlmostEqual(seen[2], 0.0, places=9)                                        # after block 4: done
        self.assertEqual(engine.eta_s, seen[-1])
        first_two_blocks = [e for f, e in per_call if f < 0.5]
        self.assertTrue(first_two_blocks and all(e is None for e in first_two_blocks), "an estimate was shown before the second block")

    def test_the_estimate_is_forgotten_at_the_start_of_the_next_analysis(self):
        engine = ve.BaselineEngine(clock=iter([0.0, 5.0, 6.0, 7.0, 8.0, 9.0]).__next__)
        audio = ArrayAudio(wb.sine(200, 0.3, 2.0, 8000), 8000, block_frames=8000)
        engine.analyse(audio, voice.make_request(audio.duration_s, 0.2), lambda f: True)
        self.assertIsNotNone(engine.eta_s)
        starts = []
        stopped = ArrayAudio(wb.sine(200, 0.3, 2.0, 8000), 8000, block_frames=8000)
        with self.assertRaises(voice.Cancelled):
            engine.analyse(stopped, voice.make_request(stopped.duration_s, 0.2), lambda f: starts.append(engine.eta_s) or False)
        self.assertEqual(starts, [None])


class TestLimitsAreCheckedBeforeAnyBlock(unittest.TestCase):
    def refused(self, rate, channels, frames=None, duration_s=None):
        audio = ArrayAudio([0.0] * 10, rate, channels, frames=frames, duration_s=duration_s)
        request = voice.EngineRequest(1.0, 0.2, 5, voice.TRACK_IDS)
        with self.assertRaises(voice.VoiceError) as cm:
            ve.BaselineEngine().analyse(audio, request, lambda f: True)
        self.assertEqual(audio.blocks_pulled, 0, "a block was read for a file that is refused")
        return cm.exception

    def test_rate_times_channels_at_the_cap_on_both_sides(self):
        for rate, channels in ((96000, 2), (24000, 8), (48000, 4), (192000, 1), (8000, 8)):
            with self.subTest(accepted=(rate, channels)):
                self.assertIsNone(ve.check_audio(ArrayAudio([0.0], rate, channels, frames=rate, duration_s=1.0)))
        for rate, channels in ((96001, 2), (24001, 8), (48001, 4), (192001, 1), (64001, 3)):
            with self.subTest(refused=(rate, channels)):
                e = self.refused(rate, channels, frames=rate, duration_s=1.0)
                self.assertEqual((e.code, e.status), ("work_too_big" if rate <= 192000 else "rate_invalid", 413 if rate <= 192000 else 400))

    def test_rate_and_channels_outside_the_reader_are_refused_too(self):
        self.assertEqual(self.refused(7999, 1, frames=7999, duration_s=1.0).code, "rate_invalid")
        self.assertEqual(self.refused(8000, 9, frames=8000, duration_s=1.0).code, "channels_invalid")
        self.assertEqual(self.refused(8000, 0, frames=8000, duration_s=1.0).code, "channels_invalid")

    def test_five_and_a_half_hours_on_both_sides(self):
        ok = ArrayAudio([0.0], 8000, 1, frames=19800 * 8000, duration_s=19800.0)
        self.assertIsNone(ve.check_audio(ok))
        for seconds in (19800.0000001, 19801.0, 7 * 3600.0):
            e = self.refused(8000, 1, frames=int(seconds * 8000), duration_s=seconds)
            self.assertEqual((e.code, e.status), ("audio_too_long", 413))
        self.assertEqual(self.refused(8000, 1, frames=0, duration_s=0.0).code, "audio_empty")

    def test_the_sentences_are_the_fixed_ones_and_name_nothing(self):
        for e in (self.refused(96001, 2, frames=96001, duration_s=1.0), self.refused(8000, 1, frames=1, duration_s=20000.0)):
            self.assertEqual(str(e), voice.SENTENCES[e.code])
            self.assertIsNone(e.__cause__)


class TestEndToEndThroughTheReader(unittest.TestCase):
    def run_file(self, blob, hop_s=0.2):
        audio = vw.open_audio(io.BytesIO(blob))
        request = voice.make_request(audio.duration_s, hop_s)
        return request, ve.BaselineEngine().analyse(audio, request, lambda f: True)

    def test_the_same_sound_gives_the_same_estimates_in_every_format_rate_and_channel_count(self):
        freq, amp = 220, 0.3
        want_db = wb.sine_dbfs(amp)
        for kind, bits in wb.FORMATS:
            for rate, channels in ((8000, 1), (16000, 2), (44100, 1), (48000, 2), (22050, 1)):
                with self.subTest(kind=kind, bits=bits, rate=rate, channels=channels):
                    sig = wb.sine(freq, amp, 0.8, rate)
                    blob = wb.build_wav(wb.interleave(*([sig] * channels)), kind=kind, bits=bits, rate=rate, channels=channels, extensible=(bits == 24))
                    request, result = self.run_file(blob)
                    level, above, pitch = (result.tracks[t] for t in voice.TRACK_IDS)
                    self.assertEqual((len(level), len(above), len(pitch)), (4, 4, 4))
                    for v in level:
                        self.assertLessEqual(abs(v - want_db), LEVEL_TOL)
                    for v in pitch:
                        self.assertTrue(v is not None and percent_error(v, freq) <= PITCH_TOL, (rate, v))
                    voice.validate_result(request, result)

    def test_the_largest_legal_inputs_are_read_and_the_first_beyond_them_is_refused_after_the_header(self):
        sig = wb.sine(200, 0.3, 0.6, 24000)
        eight = wb.build_wav(wb.interleave(*([sig] * 8)), bits=16, rate=24000, channels=8)               # 24,000 x 8 = 192,000 values a second: exactly the cap
        request, result = self.run_file(eight)
        self.assertLessEqual(percent_error(result.tracks["pitch_est"][0], 200), PITCH_TOL)
        sig = wb.sine(200, 0.3, 0.4, 96000)
        stereo = wb.build_wav(wb.interleave(sig, sig), bits=16, rate=96000, channels=2)                  # 96 kHz stereo: also exactly the cap
        request, result = self.run_file(stereo)
        self.assertLessEqual(percent_error(result.tracks["pitch_est"][0], 200), PITCH_TOL)
        over = wb.build_wav([0.0] * 400, bits=16, rate=96001, channels=2)                                # the reader takes it (the rate is in range), the engine does not
        audio = vw.open_audio(io.BytesIO(over))
        seen = []
        vw.decode_hook = seen.append
        try:
            with self.assertRaises(voice.VoiceError) as cm:
                ve.BaselineEngine().analyse(audio, voice.make_request(audio.duration_s, 0.2), lambda f: True)
        finally:
            vw.decode_hook = None
        self.assertEqual((cm.exception.code, seen), ("work_too_big", []))

    def test_a_tone_in_one_channel_only_is_six_decibels_lower_because_the_channels_are_averaged(self):
        sig = wb.sine(220, 0.4, 0.6, 16000)
        both = self.run_file(wb.build_wav(wb.interleave(sig, sig), bits=16, rate=16000, channels=2))[1].tracks["sound_level_est"][0]
        left = self.run_file(wb.build_wav(wb.interleave(sig, wb.silence(0.6, 16000)), bits=16, rate=16000, channels=2))[1].tracks["sound_level_est"][0]
        self.assertAlmostEqual(both - left, 6.0206, delta=LEVEL_TOL)
        self.assertAlmostEqual(left, wb.sine_dbfs(0.2), delta=LEVEL_TOL)

    def test_a_cut_off_file_and_a_streaming_writers_file_give_the_steps_of_what_exists(self):
        sig = wb.sine(220, 0.3, 1.0, 16000)
        cut = wb.build_wav(sig, bits=16, rate=16000, drop_bytes=2 * 8000 + 1)                          # half a second is gone, and half a frame
        request, result = self.run_file(cut)
        self.assertEqual((request.n_frames, len(result.tracks["pitch_est"])), (3, 3))                     # 0.49997 s: three steps, the last one short
        streamed = wb.build_wav(sig, bits=16, rate=16000, data_size=0xFFFFFFFF, riff_size=0xFFFFFFFF)
        self.assertEqual(self.run_file(streamed)[0].n_frames, 5)

    def test_the_partial_last_step_has_a_level_and_may_have_a_pitch(self):
        request, result = self.run_file(wb.build_wav(wb.sine(220, 0.3, 0.5, 16000), bits=16, rate=16000))
        self.assertEqual(request.n_frames, 3)
        level, pitch = result.tracks["sound_level_est"], result.tracks["pitch_est"]
        self.assertLessEqual(abs(level[2] - wb.sine_dbfs(0.3)), LEVEL_TOL)                                    # 0.1 s of 220 Hz = 22 whole periods
        self.assertTrue(pitch[2] is not None and percent_error(pitch[2], 220) <= PITCH_TOL)

    def test_a_reader_that_stops_early_is_a_plain_refusal_and_the_guard_of_the_reader_is_called_before_every_block(self):
        blob = wb.build_wav(wb.sine(220, 0.3, 2.0, 8000), bits=16, rate=8000)
        calls = []
        audio = vw.open_audio(io.BytesIO(blob), guard=lambda: calls.append(1))
        request = voice.make_request(audio.duration_s, 0.2)
        ve.BaselineEngine().analyse(audio, request, lambda f: True)
        self.assertEqual(len(calls), 1)                                                                 # 2 s of sound at 8 kHz is one block of 5 s
        short = bytearray(blob)
        audio = vw.open_audio(io.BytesIO(bytes(short)))
        audio._f = io.BytesIO(bytes(short[:-4000]))                                                      # the file is cut after the header was read
        with self.assertRaises(vw.WavError) as cm:
            ve.BaselineEngine().analyse(audio, request, lambda f: True)
        self.assertEqual(cm.exception.code, "short_read")


class TestTheResultFitsTheInterface(unittest.TestCase):
    def check(self, sig, rate=16000, hop_s=0.2):
        request, result = engine_result(sig, rate, hop_s)
        self.assertIsInstance(result, voice.EngineResult)
        self.assertEqual(sorted(result.tracks), sorted(voice.TRACK_IDS))
        validated = voice.validate_result(request, result)
        self.assertEqual(validated.n_frames, request.n_frames)
        pitch = result.tracks["pitch_est"]
        self.assertTrue(all(v is None or (isinstance(v, float) and v == v and 75.0 <= v <= 400.0) for v in pitch))        # no zero, no NaN, no text
        self.assertNotIn(0.0, pitch)
        for t in ("sound_level_est", "sound_above_background_est"):
            self.assertTrue(all(type(v) is float and math.isfinite(v) for v in result.tracks[t]))
        return result

    def test_every_kind_of_made_up_sound_passes_the_validator_of_the_interface(self):
        rate = 16000
        sounds = {"tone": wb.sine(220, 0.3, 1.0, rate), "buzz": wb.buzz(150, 0.4, 1.0, rate, 8), "noise": wb.noise(3, 0.1, 1.0, rate), "silence": wb.silence(1.0, rate),
                  "dc": wb.dc(0.4, 1.0, rate), "loud float": wb.sine(220, 1.5, 1.0, rate), "clipped": [max(-1.0, min(1.0, v * 5)) for v in wb.sine(220, 0.5, 1.0, rate)],
                  "burst": wb.concat(wb.silence(0.4, rate), wb.sine(220, 0.3, 0.4, rate), wb.silence(0.4, rate)), "not a number": [NAN] * 800 + wb.sine(220, 0.3, 0.2, rate)[:2400],
                  "short": wb.sine(220, 0.3, 0.07, rate), "one sample": [0.25]}
        for name, sig in sounds.items():
            with self.subTest(name):
                self.check(sig)

    def test_unvoiced_steps_are_none_and_voiced_ones_are_numbers_at_the_right_places(self):
        rate = 16000
        result = self.check(wb.concat(wb.silence(0.4, rate), wb.sine(220, 0.3, 0.4, rate), wb.silence(0.4, rate)))
        pitch = result.tracks["pitch_est"]
        self.assertEqual([v is not None for v in pitch], [False, False, True, True, False, False])
        self.assertEqual([round(v, 1) for v in result.tracks["sound_above_background_est"]], [0.0, 0.0, 1.0, 1.0, 0.0, 0.0])
        self.assertEqual(result.tracks["sound_level_est"][0], -120.0)

    def test_a_burst_edge_that_falls_inside_a_step_is_one_step_early_or_late_at_most(self):
        rate = 16000
        sig = wb.concat(wb.silence(0.5, rate), wb.sine(220, 0.3, 0.5, rate), wb.silence(0.5, rate))     # the burst covers 0.5 to 1.0 s: steps 2.5 to 5: the edges are inside steps 2 and 4
        result = self.check(sig)
        loud = [i for i, v in enumerate(result.tracks["sound_above_background_est"]) if v > 0.5]
        self.assertTrue(set(range(3, 5)) <= set(loud) <= set(range(2 - 1, 5 + 1)), loud)

    def test_the_result_is_the_same_whatever_the_size_of_the_blocks_it_is_fed_in_and_whatever_they_are_made_of(self):
        rate = 8000
        sig = wb.quantize(wb.add_signals(wb.sine(180, 0.3, 2.0, rate), wb.noise(5, 0.01, 2.0, rate)), "pcm", 16)
        n = n_frames_of(len(sig), rate, 200)

        def run(blocks):
            a = ve.analyse_blocks(blocks, rate, len(sig), 200, n)
            return list(a.level), list(a.above), [None if v != v else v for v in a.pitch]

        whole = run([array("d", sig)])
        for size in (1999, 1600, 800, 7, 100000):
            with self.subTest(size=size):
                self.assertEqual(run([array("d", sig[i:i + size]) for i in range(0, len(sig), size)]), whole)
        self.assertEqual(run([sig[i:i + 1000] for i in range(0, len(sig), 1000)]), whole)                  # plain lists
        self.assertEqual(run(iter([tuple(sig[i:i + 1000]) for i in range(0, len(sig), 1000)])), whole)       # tuples from an iterator
        tiny = wb.sine(180, 0.3, 0.6, rate)
        n = n_frames_of(len(tiny), rate, 200)
        by_samples = ve.analyse_blocks(([v] for v in tiny), rate, len(tiny), 200, n)                         # one sample at a time
        at_once = ve.analyse_blocks([tiny], rate, len(tiny), 200, n)
        self.assertEqual((list(by_samples.level), list(by_samples.above)), (list(at_once.level), list(at_once.above)))
        self.assertEqual([v == v for v in by_samples.pitch], [v == v for v in at_once.pitch])

    def test_blocks_that_end_before_the_recording_does_are_a_plain_refusal(self):
        with self.assertRaises(voice.VoiceError) as cm:
            ve.analyse_blocks([array("d", [0.1] * 3000)], 8000, 8000, 200, 5)
        self.assertEqual((cm.exception.code, str(cm.exception)), ("file_unreadable", voice.SENTENCES["file_unreadable"]))

    def test_the_same_input_gives_the_same_output_twice(self):
        sig = wb.noise(8, 0.05, 1.0, 8000)
        a = core(ve, sig, 8000)
        b = core(ve, sig, 8000)
        self.assertEqual((list(a.level), list(a.above)), (list(b.level), list(b.above)))


class TestTheSourceItself(unittest.TestCase):
    SRC = SOURCE.read_text(encoding="utf-8")

    def test_only_standard_modules_and_the_interface_module_are_imported(self):
        imported = set()
        for node in ast.walk(ast.parse(self.SRC)):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    imported |= {"." * node.level + (node.module or a.name) for a in node.names} if not node.module else {"." * node.level + node.module}
                else:
                    imported.add(node.module.split(".")[0])
        self.assertEqual(imported, {"__future__", "math", "time", "array", "collections", "itertools", "operator", ".voice"})

    def test_it_has_no_way_to_open_a_file_start_a_thread_or_reach_the_network_and_no_word_of_the_forbidden_list(self):
        tree = ast.parse(self.SRC)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for forbidden in ("open", "os", "pathlib", "Path", "io", "exec", "eval", "__import__", "importlib", "socket", "subprocess", "urllib", "tempfile", "shutil", "threading", "Thread", "random"):
            self.assertNotIn(forbidden, names)
        for word in ("session.video", ".mp4", "mp4", "zipmember", "socket", "http.client", "urllib", "subprocess", "open("):
            self.assertFalse(word in self.SRC, word)

    def test_the_wording_lint_passes_every_text_and_the_label_says_experimental(self):
        texts = [n.value for n in ast.walk(ast.parse(self.SRC)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        for t in texts + [ve.LABEL, ve.NOTE]:
            self.assertIsNone(BANNED.search(t), t)
        self.assertIsNone(BANNED.search(self.SRC), BANNED.search(self.SRC))
        self.assertIn(EXPERIMENTAL, ve.LABEL)
        self.assertIn("made-up sound only", ve.NOTE)

    def test_the_source_guard_and_the_wording_lint_of_the_interface_author_pass_both_modules_too(self):
        import voice_oracle as vo                                      # a missing helper must fail this test, not skip it: this is the check that the three authors agree
        for rel in ("gazewake/voice_wav.py", "gazewake/voice_engine.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(vo.source_problems(src, rel), [], rel)
            texts = [n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
            self.assertEqual(vo.wording_problems(texts, where=rel), [], rel)
            self.assertEqual(vo.wording_problems(src, where=rel), [], rel)
            self.assertEqual(vo.hedge_problems(texts, where=rel), [], rel)
        self.assertEqual(vo.name_problems([ve.TRACK_LEVEL, ve.TRACK_ABOVE, ve.TRACK_PITCH]), [])
        self.assertIn("gazewake/voice_wav.py", vo.voice_module_files(ROOT))
        self.assertIn("gazewake/voice_engine.py", vo.voice_module_files(ROOT))

    def test_the_staged_file_check_passes_all_five_files(self):
        for rel in OWN_FILES:
            path = ROOT / rel
            self.assertEqual(check_staged.check_file(rel, path.read_bytes, path.stat().st_size), [], rel)


class TestCentralChecksCanFail(unittest.TestCase):
    def test_the_real_engine_passes_every_central_check(self):
        self.assertEqual(engine_checks(ve), set())

    def test_a_copy_without_a_fault_passes_so_that_the_harness_itself_is_not_the_cause(self):
        module = load_copy(SOURCE.read_text(encoding="utf-8"), "voice_engine_copy")
        try:
            self.assertEqual(engine_checks(module), set())
        finally:
            sys.modules.pop("voice_engine_copy", None)

    def test_every_faulty_copy_is_caught_by_the_check_meant_for_it(self):
        src = SOURCE.read_text(encoding="utf-8")
        for number, (target, faulty, expected) in enumerate(MUTANTS):
            with self.subTest(fault=target):
                self.assertEqual(src.count(target), 1, f"the text to break is not in the engine exactly once: {target!r}")
                module = load_copy(src.replace(target, faulty), f"voice_engine_fault_{number}")
                try:
                    caught = engine_checks(module)
                finally:
                    sys.modules.pop(f"voice_engine_fault_{number}", None)
                self.assertIn(expected, caught, f"an engine with this fault was not caught by {expected}: {faulty!r} (caught by {sorted(caught)})")


if __name__ == "__main__":
    unittest.main()
