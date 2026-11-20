"""Tests of gazewake/clap_sync.py: the envelope definition (against an independent oracle and hand-worked filter gains), the sound detector on the envelope, the
validation of the loudness curve the page sends. (The calculator for the Alignment tab's shift is in the page, clap_sync.js, and is tested by its browser cases.)
Run:  python -I -B -X utf8 tests/test_clap_sync.py

Everything is made up. The detector is tested MOSTLY IN THE ENVELOPE DOMAIN (arrays of bytes built here, so every boundary is a whole half-decibel step and an
expected time is worked out by this file's own formula 1000*110/22050*block); only four short real signals go through the filters: the oracle comparison, the
hand-worked gains, one clap in noise with a sustained noise burst and a thump next to it. The oracle derives the filter by another route (prewarped bilinear
transform, transposed direct form II) and quantises with its own code; nothing is computed by the code under test. The route tests are in test_clap_sync_routes.py.
"""
import base64
import json
import math
import random
import re
import statistics
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_clap_sync as cc  # noqa: E402
from gazewake import clap_sync  # noqa: E402

BM = 1000.0 * 110 / 22050                             # the length of one block, worked out here
START = 1000.0


# =====================================================================================================================
# an independent oracle for the envelope
# =====================================================================================================================
def oracle_coefficients(kind, fc, fs, q=0.70711):
    """Prewarped bilinear transform of 1/(s^2 + s/q + 1) (low-pass) or s^2/(s^2 + s/q + 1) (high-pass): not the cookbook's formulas."""
    k = math.tan(math.pi * fc / fs)
    norm = 1.0 / (1.0 + k / q + k * k)
    b = [k * k * norm, 2 * k * k * norm, k * k * norm] if kind == "low" else [norm, -2 * norm, norm]
    return b, 2 * (k * k - 1) * norm, (1 - k / q + k * k) * norm


def oracle_filter(x, kind, fc, fs=22050):
    (b0, b1, b2), a1, a2 = oracle_coefficients(kind, fc, fs)
    z1 = z2 = 0.0                                     # transposed direct form II
    out = []
    for v in x:
        o = b0 * v + z1
        z1 = b1 * v - a1 * o + z2
        z2 = b2 * v - a2 * o
        out.append(o)
    return out


def oracle_q(ms):
    db = 10.0 * math.log10(ms + 1e-10)
    return min(255, max(0, int(math.floor(2.0 * (db + 100.0) + 0.5))))


def oracle_envelope(x):
    hi, lo = oracle_filter(x, "high", 2000.0), oracle_filter(x, "low", 400.0)
    blocks = len(x) // 110
    return ([oracle_q(sum(v * v for v in hi[110 * i:110 * i + 110]) / 110.0) for i in range(blocks)],
            [oracle_q(sum(v * v for v in lo[110 * i:110 * i + 110]) / 110.0) for i in range(blocks)])


def sine(freq, amp, seconds, fs=22050):
    return [amp * math.sin(2 * math.pi * freq * n / fs) for n in range(int(seconds * fs))]


def hand_gain_hp(f, fc=2000.0, fs=22050):
    """|H|^2 of the second-order Butterworth high-pass after the bilinear transform: 1 / (1 + (tan(pi fc / fs) / tan(pi f / fs))^4)."""
    return 1.0 / (1.0 + (math.tan(math.pi * fc / fs) / math.tan(math.pi * f / fs)) ** 4)


def hand_gain_lp(f, fc=400.0, fs=22050):
    return 1.0 / (1.0 + (math.tan(math.pi * f / fs) / math.tan(math.pi * fc / fs)) ** 4)


# =====================================================================================================================
# the envelope definition
# =====================================================================================================================
class Definition(unittest.TestCase):
    def test_the_numbers_of_the_definition(self):
        c = clap_sync
        self.assertEqual((c.SAMPLE_RATE, c.HOP, c.BIQUAD_Q, c.HI_CUTOFF_HZ, c.LO_CUTOFF_HZ, c.EPS), (22050, 110, 0.70711, 2000.0, 400.0, 1e-10))
        self.assertAlmostEqual(c.BLOCK_MS, 4.988662131519274, places=12)
        self.assertAlmostEqual(c.BLOCK_MS, BM, places=12)
        self.assertEqual((c.PIECE_S, c.WARMUP_S, c.TAIL_S, c.OVERLAP_S, c.SETTLE_MS, c.MERGE_MS, c.MAX_CANDIDATES), (120.0, 2.0, 0.5, 2.5, 100.0, 150.0, 30))
        self.assertEqual((c.BG_BLOCKS, c.BG_GAP_BLOCKS, c.MIN_HISTORY_BLOCKS, c.ATTACK_BLOCKS, c.SCAN_BLOCKS, c.DECAY_FROM, c.DECAY_TO, c.SETTLE_BLOCKS, c.WARM_BLOCKS, c.JUDGE_BLOCKS),
                         (401, 10, 100, 5, 10, 22, 26, 20, 401, 32))
        self.assertEqual((c.RISE_Q, c.OVER_Q, c.DECAY_Q, c.LO_MARGIN_Q, c.FLOOR_Q), (24, 30, 20, 12, 60))
        self.assertEqual(c.ENVELOPE["bands"], {"hi": {"filter": "high-pass", "cutoff_hz": 2000.0}, "lo": {"filter": "low-pass", "cutoff_hz": 400.0}})
        json.dumps(c.ENVELOPE, allow_nan=False)
        self.assertEqual(contract.check_wording(c.ENVELOPE), [])
        self.assertEqual(cc.check_envelope_spec(c.ENVELOPE), [])

    def test_the_overlap_is_the_warm_up_plus_a_tail_that_is_longer_than_the_wait_for_the_decay(self):
        c = clap_sync
        self.assertEqual(c.OVERLAP_S, c.WARMUP_S + c.TAIL_S)
        self.assertGreater(c.TAIL_S * 1000, c.JUDGE_BLOCKS * BM)

    def test_q_is_rounded_half_up_clamped_and_in_half_decibel_steps(self):
        q = clap_sync.q_from_db
        # worked by hand: q = floor(2 * (dB + 100) + 0.5), then clamped to 0 ... 255
        self.assertEqual([q(-100.0), q(-99.75), q(-99.7501), q(-99.76), q(-99.5), q(0.0), q(-0.25), q(27.5), q(27.25), q(80.0), q(-300.0)], [0, 1, 0, 0, 1, 200, 200, 255, 255, 255, 0])
        self.assertEqual([q(-99.74), q(-99.26), q(-99.25), q(-0.26), q(-0.24)], [1, 1, 2, 199, 200])
        # exactly half a step goes UP (Python's round() goes to the even number: round(0.5) is 0, round(2.5) is 2): these levels are 0.5, 1.5, 2.5, ... steps above a whole one
        self.assertEqual([q(db) for db in (-99.75, -99.25, -98.75, -50.25, -20.75, 3.25)], [1, 2, 3, 100, 159, 207])

    def test_silence_is_zero_and_a_full_scale_square_is_200(self):
        hi, lo = clap_sync.reference_envelope([0.0] * 1100)
        self.assertEqual((hi, lo), ([0] * 10, [0] * 10))
        self.assertEqual(clap_sync.q_from_db(10 * math.log10(1.0 + 1e-10)), 200)

    def test_a_trailing_part_of_a_block_is_dropped(self):
        for n, blocks in ((0, 0), (109, 0), (110, 1), (219, 1), (220, 2), (1000, 9)):
            hi, lo = clap_sync.reference_envelope([0.1] * n)
            self.assertEqual((len(hi), len(lo)), (blocks, blocks), n)


class RealSignals(unittest.TestCase):
    """The only places where samples go through the filters (a few seconds each)."""

    def test_1_the_reference_equals_the_independent_oracle(self):
        rnd = random.Random(11)
        x = [rnd.uniform(-0.005, 0.005) for _ in range(33000)]
        for n, (f, a) in enumerate(((5000.0, 0.5), (250.0, 0.4), (900.0, 0.3))):                     # three tones, one after the other, on top of the noise
            for i in range(8000 + n * 7000, 8000 + n * 7000 + 5000):
                x[i] += a * math.sin(2 * math.pi * f * i / 22050)
        got_hi, got_lo = clap_sync.reference_envelope(x)
        want_hi, want_lo = oracle_envelope(x)
        self.assertEqual((len(got_hi), len(got_lo)), (300, 300))
        self.assertEqual((len(want_hi), len(want_lo)), (300, 300))
        diffs = [abs(a - b) for a, b in zip(got_hi + got_lo, want_hi + want_lo)]
        self.assertLessEqual(max(diffs), 1)
        self.assertLessEqual(sum(1 for d in diffs if d), 3)                                         # a rounding tie may fall differently; a wrong filter changes dozens
        self.assertGreater(max(want_hi) - min(want_hi), 60)                                         # the signal has loud and quiet blocks: the comparison is not of flat lines

    def test_2_hand_worked_gains(self):
        # a constant 0.5: the low band passes it (gain 1): mean square 0.25 = -6.0206 dB -> 2*(93.9794)+0.5 -> 188; the high band removes it
        hi, lo = clap_sync.reference_envelope([0.5] * 5500)
        self.assertEqual(set(lo[10:]), {188})
        self.assertEqual(set(hi[10:]), {0})
        # a 5 kHz sine of amplitude 0.5: mean square 0.125 times the gain of each band at 5 kHz (the formula of the hand_gain functions, from the Butterworth magnitude)
        hi, lo = clap_sync.reference_envelope(sine(5000.0, 0.5, 0.3))
        for got, g in ((hi, hand_gain_hp(5000.0)), (lo, hand_gain_lp(5000.0))):
            want = oracle_q(0.125 * g)
            self.assertLessEqual(max(abs(v - want) for v in got[20:]), 1, (want, got[20:25]))
        self.assertGreater(hi[30] - lo[30], 80)                                                     # a 5 kHz tone is far more in the high band than in the low one
        # a 200 Hz sine: the low band passes most of it (gain 0.94), the high band almost none
        hi, lo = clap_sync.reference_envelope(sine(200.0, 0.5, 0.4))
        self.assertLessEqual(max(abs(v - oracle_q(0.125 * hand_gain_lp(200.0))) for v in lo[40:]), 1)
        self.assertLessEqual(max(abs(v - oracle_q(0.125 * hand_gain_hp(200.0))) for v in hi[40:]), 1)

    def test_3_a_clap_is_found_a_sustained_noise_and_a_thump_are_not(self):
        fs, rnd = 22050, random.Random(23)
        x = [rnd.uniform(-1, 1) * 0.002 for _ in range(7 * fs)]
        n_clap, n_noise, n_thump = int(1.5 * fs), int(3.0 * fs), int(5.0 * fs)
        for i in range(int(0.4 * fs)):                                                              # a clap: noise under a fast decay (time constant 20 ms)
            x[n_clap + i] += rnd.uniform(-1, 1) * 0.6 * math.exp(-i / fs / 0.02)
        for i in range(int(0.6 * fs)):                                                              # 600 ms of steady noise: a sustained sound
            x[n_noise + i] += rnd.uniform(-1, 1) * 0.1
        for i in range(int(0.5 * fs)):                                                              # a thump: 80 Hz, a soft start (50 ms) and a slow decay
            attack = min(1.0, i / fs / 0.05)
            x[n_thump + i] += 0.8 * attack * math.exp(-i / fs / 0.1) * math.sin(2 * math.pi * 80 * i / fs)
        hi, lo = clap_sync.reference_envelope(x)
        thump = slice(int(5.0 * fs / 110), int(5.5 * fs / 110))
        self.assertGreater(max(lo[thump]), 150)                                                     # the thump is loud in the low band: the test has something to reject ...
        self.assertLess(max(hi[thump]), 100)                                                        # ... and the high band hardly moves
        answer = clap_sync.analyse(hi, lo, piece=0, start_ms=0.0)
        self.assertEqual(len(answer["candidates"]), 1, answer["candidates"])
        c = answer["candidates"][0]
        self.assertGreaterEqual(c["t_ms"], 1500.0 - BM)                                             # the clap starts inside block 300 (sample 33075 = block 300.68)
        self.assertLessEqual(c["t_ms"], 1500.0)
        self.assertIn(c["strength"], ("clear", "weak"))
        self.assertGreater(c["over_db"], 25)
        self.assertEqual(contract.check_wording(answer), [])


# =====================================================================================================================
# the detector in the envelope domain
# =====================================================================================================================
def flat(n, hi=70, lo=100):
    return [hi] * n, [lo] * n


def clap(hi, lo, at, over=60, step=3, lo_rise=0, length=45, base_hi=70, base_lo=100):
    """A fast decay from base + over (3 steps a block = 1.5 dB per 5 ms); the low band gets the same shape lo_rise steps high when lo_rise is not 0."""
    for k in range(length):
        if at + k < len(hi):
            hi[at + k] = max(hi[at + k], base_hi + over - step * k)
            if lo_rise:
                lo[at + k] = max(lo[at + k], base_lo + lo_rise - step * k)


def run(hi, lo, piece=0, start=START, stretch=1.0):
    return clap_sync.analyse(hi, lo, piece=piece, start_ms=start, stretch=stretch)


def when(i, start=START, stretch=1.0):
    return round(start + stretch * BM * i, 3)


def times(answer):
    return [c["t_ms"] for c in answer["candidates"]]


class Detector(unittest.TestCase):
    def test_silence_is_a_result_not_an_error(self):
        for piece in (0, 1, 7):
            a = run(*flat(3000, 0, 0), piece=piece)
            self.assertEqual((a["found"], a["candidates"], a["message"], a["confidence"]), (False, [], "No clap-like sound found in this stretch.", "none"))
            self.assertEqual(a["notes"], ["Audio-to-video offset of this recording: not measured."])
            self.assertEqual(cc.check_sound(dict(a, version=1), n_blocks=3000, piece=piece), [])

    def test_a_noise_floor_alone_gives_nothing_for_many_seeds(self):
        for seed in range(30):
            rnd = random.Random(seed)
            hi = [70 + rnd.randint(-4, 4) for _ in range(2500)]
            lo = [100 + rnd.randint(-4, 4) for _ in range(2500)]
            self.assertEqual(times(run(hi, lo)), [], seed)

    def test_one_decaying_burst_in_noise_at_a_known_block(self):
        rnd = random.Random(4)
        hi = [70 + rnd.randint(-3, 3) for _ in range(4000)]
        lo = [100 + rnd.randint(-3, 3) for _ in range(4000)]
        clap(hi, lo, 1500, over=60, step=3, base_hi=70)
        a = run(hi, lo)
        self.assertEqual(times(a), [when(1500)])
        c = a["candidates"][0]
        self.assertEqual(c["peak_ms"], when(1500))
        self.assertLessEqual(abs(c["over_db"] - 30.0), 2.0)                                         # 60 steps over a background that the noise moves by a step or two
        self.assertEqual(c["strength"], "clear")
        self.assertEqual(a["message"], "1 sound that may be a clap was found in this stretch.")

    def test_exact_fields_of_a_clean_burst(self):
        hi, lo = flat(4000)
        clap(hi, lo, 1500, over=60, step=3)
        a = run(hi, lo)
        # hi: 130 at the onset, then 3 steps less a block; the window 22 ... 26 blocks later holds 70 (the background) at most: decay = 130 - 70 = 60 steps = 30 dB
        # lo does not move: low rise 0
        c = a["candidates"][0]
        self.assertEqual((c["t_ms"], c["peak_ms"], c["over_db"], c["decay_db"], c["low_rise_db"], c["strength"]), (when(1500), when(1500), 30.0, 30.0, 0.0, "clear"))
        self.assertEqual(c["reason"], "Clear: it stands out by about 30 dB, fades by about 30 dB within a tenth of a second, and the low rumble does not rise more than the sharp part.")
        self.assertEqual(c["text"], "A short sharp sound that stands out by about 30 dB and fades quickly, as a clap might. It could also be a knock, a door or a tap.")
        self.assertEqual((a["n_blocks"], a["piece"], a["block_ms"]), (4000, 0, BM))
        self.assertEqual(a["covered"], {"from_ms": when(20), "to_ms": when(4000 - 31)})
        self.assertEqual(a["confidence"], "clear")
        json.dumps(a, allow_nan=False)

    def test_two_claps_a_second_apart(self):
        hi, lo = flat(4000)
        clap(hi, lo, 1000)
        clap(hi, lo, 1200, over=70)
        a = run(hi, lo)
        self.assertEqual(times(a), [when(1000), when(1200)])
        self.assertEqual([c["over_db"] for c in a["candidates"]], [30.0, 35.0])
        self.assertEqual(a["message"], "2 sounds that may be claps were found in this stretch.")

    def test_one_merge_distance_150_ms_the_stronger_stays(self):
        # a second clap 29 blocks (144.7 ms) later: the first has faded before its decay window (22 ... 26 blocks later) so both pass their tests, and the merge decides
        for second_over, first_stays in ((70, False), (50, True), (60, True)):
            hi, lo = flat(4000)
            clap(hi, lo, 1000, over=60)
            clap(hi, lo, 1029, over=second_over)
            a = run(hi, lo)
            self.assertEqual(times(a), [when(1000) if first_stays else when(1029)], second_over)
        # 30 blocks = 149.66 ms: still closer than 150; 31 blocks = 154.7 ms: both stay
        for gap, n in ((29, 1), (30, 1), (31, 2), (40, 2)):
            hi, lo = flat(4000)
            clap(hi, lo, 1000)
            clap(hi, lo, 1000 + gap)
            self.assertEqual(len(run(hi, lo)["candidates"]), n, gap)
        self.assertLess(30 * BM, 150.0)
        self.assertGreater(31 * BM, 150.0)

    def test_merge_candidates_alone(self):
        def cand(t, over, decay=20.0):
            return {"t_ms": t, "over_db": over, "decay_db": decay}
        m = clap_sync.merge_candidates
        self.assertEqual(m([cand(0, 20), cand(149.999, 30)]), [cand(149.999, 30)])                  # closer than 150: the stronger stays
        self.assertEqual(m([cand(0, 30), cand(149.999, 20)]), [cand(0, 30)])
        self.assertEqual(m([cand(0, 30), cand(150.0, 20)]), [cand(0, 30), cand(150.0, 20)])         # exactly 150 apart: both stay
        self.assertEqual(m([cand(150.0, 30), cand(0, 30)]), [cand(0, 30), cand(150.0, 30)])
        self.assertEqual(m([cand(100, 30, 20), cand(0, 30, 25)]), [cand(0, 30, 25)])                # equal over: the higher decay
        self.assertEqual(m([cand(100, 30, 25), cand(0, 30, 25)]), [cand(0, 30, 25)])                # all equal: the earlier one
        self.assertEqual(m([cand(0, 20), cand(100, 30), cand(200, 25)]), [cand(100, 30)])           # the strongest first, then those far enough from it (a chain is not walked)
        self.assertEqual(m([cand(0, 30), cand(100, 20), cand(200, 30)]), [cand(0, 30), cand(200, 30)])
        self.assertEqual(m([]), [])
        self.assertEqual(m([cand(5, 1)], merge_ms=1.0), [cand(5, 1)])
        original = [cand(0, 20), cand(100, 30)]
        m(original)
        self.assertEqual(original, [cand(0, 20), cand(100, 30)])                                    # the input is not changed

    def test_a_speech_like_sustained_burst_is_rejected(self):
        for length in (60, 120, 130, 200):                                                          # 300 ms ... 1 s, level 130 all along with a wobble of a few steps
            hi, lo = flat(4000)
            rnd = random.Random(length)
            for k in range(length):
                hi[1500 + k] = 130 - rnd.randint(0, 6)
            self.assertEqual(times(run(hi, lo)), [], length)
        # a burst that fades but not fast: -3 steps in 120 ms (1.5 dB) is not a clap
        hi, lo = flat(4000)
        for k in range(160):
            hi[1500 + k] = 130 - k // 12
        self.assertEqual(times(run(hi, lo)), [])

    def test_a_step_to_a_steady_louder_level_and_a_slow_rise_are_not_claps(self):
        hi, lo = flat(6000)
        for i in range(2000, 6000):
            hi[i] = 140                                                                             # the room gets louder and stays so
        self.assertEqual(times(run(hi, lo)), [])
        hi = [70 + i // 40 for i in range(6000)]                                                    # a slow rise: 1 step in 40 blocks
        self.assertEqual(times(run(hi, [100] * 6000)), [])

    def test_a_low_sound_is_rejected_by_the_low_band_veto_exactly_at_the_boundary(self):
        for lo_rise, found in ((72, True), (73, False), (40, True), (120, False)):                  # veto when lo rises by more than hi rise (60) + 12 steps
            hi, lo = flat(4000)
            clap(hi, lo, 1500, over=60)
            lo[1500] = 100 + lo_rise
            a = run(hi, lo)
            self.assertEqual(len(a["candidates"]), 1 if found else 0, lo_rise)
            if found:
                self.assertEqual(a["candidates"][0]["low_rise_db"], lo_rise / 2)

    def test_a_low_band_that_rises_a_lot_but_stays_below_the_high_band_is_not_a_low_sound(self):
        """The veto compares the rise of the low band with the rise of the high band, each against its own background, AND needs the low band to be at least as high as the
        high band's peak. A room with a very quiet low band (base 70) and a hissing high band (base 100): a clap whose high band rises 40 steps (to 140) and whose low band
        rises 60 (to 130) rises more than 40 + 12 = 52, but stays 10 steps under the high band: found. At 140 (as high as the peak) it is a low sound; so is anything higher."""
        for lo_peak, found in ((130, True), (139, True), (140, False), (141, False), (170, False)):
            hi, lo = flat(4000, 100, 70)
            clap(hi, lo, 1500, over=40, base_hi=100, base_lo=70, lo_rise=lo_peak - 70)
            a = run(hi, lo)
            self.assertEqual(len(a["candidates"]), 1 if found else 0, lo_peak)
            if found:
                c = a["candidates"][0]
                self.assertEqual((c["over_db"], c["low_rise_db"], c["strength"]), (20.0, (lo_peak - 70) / 2, "weak"), lo_peak)       # (the rise is shown; the category says the low part rose more)
        # a rumbly room: the low band is far louder than the high band (base 140 against 100) but rises little: the first half of the rule lets it through, whatever the levels
        hi, lo = flat(4000, 100, 140)
        clap(hi, lo, 1500, over=40, base_hi=100, base_lo=140, lo_rise=10)
        a = run(hi, lo)
        self.assertEqual([c["low_rise_db"] for c in a["candidates"]], [5.0])
        # and at the margin of the first half, with the low band louder than the high band: 52 is let through, 53 is a low sound
        for lo_rise, found in ((52, True), (53, False)):
            hi, lo = flat(4000, 100, 140)
            clap(hi, lo, 1500, over=40, base_hi=100, base_lo=140, lo_rise=lo_rise)
            self.assertEqual(len(run(hi, lo)["candidates"]), 1 if found else 0, lo_rise)

    def test_the_low_band_window_runs_from_5_blocks_before_the_onset_to_10_after(self):
        for offset, found in ((-6, True), (-5, False), (0, False), (10, False), (11, True)):
            hi, lo = flat(4000)
            clap(hi, lo, 1500, over=60)
            lo[1500 + offset] = 100 + 80
            self.assertEqual(len(run(hi, lo)["candidates"]), 1 if found else 0, offset)

    def test_the_veto_uses_the_background_of_the_low_band(self):
        hi, lo = flat(4000, 70, 150)                                                                # a loud low rumble all the time: the same spike is not a rise
        clap(hi, lo, 1500, over=60)
        lo[1500] = 150 + 72
        self.assertEqual(len(run(hi, lo)["candidates"]), 1)
        lo[1500] = 150 + 73
        self.assertEqual(len(run(hi, lo)["candidates"]), 0)

    def test_thresholds_one_step_either_side(self):
        # over: a one-block spike of 30 steps passes, 29 does not
        for over, found in ((30, True), (29, False), (31, True)):
            hi, lo = flat(4000)
            hi[1500] = 70 + over
            self.assertEqual(len(run(hi, lo)["candidates"]), 1 if found else 0, over)
        # rise (the onset): the first block 24 steps over the background starts the onset, 23 does not (the next block, higher, does)
        for first, onset in ((94, 1500), (93, 1501), (100, 1500)):
            hi, lo = flat(4000)
            hi[1500], hi[1501] = first, 130
            self.assertEqual(times(run(hi, lo)), [when(onset)], first)
        # attack: the peak at most 5 blocks (25 ms) after the onset; the search for the peak runs 10 blocks (50 ms) on: a higher peak 11 blocks later is not seen
        for later, found in ((1, True), (5, True), (6, False), (9, False), (10, False), (11, True)):
            hi, lo = flat(4000)
            for k in range(later):
                hi[1500 + k] = 100
            hi[1500 + later] = 130
            self.assertEqual(len(run(hi, lo)["candidates"]), 1 if found else 0, later)
        # decay: 20 steps (10 dB) pass, 19 do not
        for fade, found in ((20, True), (19, False), (60, True)):
            hi, lo = flat(4000)
            hi[1500] = 130
            for k in range(1, 27):
                hi[1500 + k] = 130 - fade
            self.assertEqual(len(run(hi, lo)["candidates"]), 1 if found else 0, fade)

    def test_the_decay_is_judged_on_the_blocks_22_to_26_after_the_peak(self):
        for later, expected in ((20, [1500]), (21, [1500]), (22, [1522]), (24, [1524]), (26, [1526]), (27, [1500]), (28, [1500])):
            hi, lo = flat(4000)
            hi[1500] = 130
            hi[1500 + later] = 125                                                                  # a second sound; if the window holds it the first one has not faded
            self.assertEqual(times(run(hi, lo)), [when(expected[0])], later)

    def test_the_decay_window_is_counted_from_the_peak_not_from_the_onset(self):
        # the onset at block 1500 (24 steps over), the peak 5 blocks later: the window is blocks 1527 ... 1531 (22 to 26 after the PEAK; after the onset it would be 1522 ... 1526)
        for second, expected in ((1527, [1527]), (1531, [1531]), (1526, [1500]), (1532, [1500, 1532]), (1522, [1500])):
            hi, lo = flat(4000)
            for k in range(5):
                hi[1500 + k] = 94
            hi[1505] = 130
            hi[second] = 125                                                                        # a second sound: inside the window the first one has not faded
            self.assertEqual(times(run(hi, lo)), [when(i) for i in expected], second)

    def test_the_peak_is_the_maximum_of_the_50_ms_after_the_onset(self):
        hi, lo = flat(4000)
        hi[1500], hi[1502], hi[1504] = 100, 120, 130                                                 # still rising: the peak is the last and the highest
        a = run(hi, lo)
        self.assertEqual((a["candidates"][0]["peak_ms"], a["candidates"][0]["over_db"]), (when(1504), 30.0))
        hi, lo = flat(4000)
        hi[1500], hi[1502], hi[1504] = 130, 130, 120                                                 # a tie: the first block that reaches the maximum
        self.assertEqual(run(hi, lo)["candidates"][0]["peak_ms"], when(1500))

    def test_the_floor_and_silence(self):
        for peak, found in ((90, True), (89, False), (85, False), (140, True)):                      # after total silence the background counts as 60 steps (-70 dB): a peak needs 90
            hi, lo = flat(4000, 0, 0)
            hi[1500] = peak
            self.assertEqual(len(run(hi, lo)["candidates"]), 1 if found else 0, peak)
        hi, lo = flat(4000, 20, 20)                                                                  # a recording below the floor behaves the same
        hi[1500] = 91
        self.assertEqual(len(run(hi, lo)["candidates"]), 1)
        hi, lo = flat(4000, 0, 0)
        hi[1500] = 140
        self.assertEqual(run(hi, lo)["candidates"][0]["over_db"], 40.0)                              # over is measured from the floor: (140 - 60) / 2

    def test_the_category_clear_or_weak_with_its_reason(self):
        def one(over, fade, lo_rise=0):
            hi, lo = flat(4000)
            hi[1500] = 70 + over
            for k in range(1, 27):
                hi[1500 + k] = 70 + over - fade
            if lo_rise:
                lo[1500] = 100 + lo_rise
            return run(hi, lo)["candidates"][0]
        self.assertEqual(one(50, 40)["strength"], "clear")
        self.assertEqual(one(49, 40)["strength"], "weak")
        self.assertEqual(one(50, 39)["strength"], "weak")
        self.assertEqual(one(60, 60, lo_rise=61)["strength"], "weak")                                 # the low band rose more than the high band: weak, not vetoed
        self.assertEqual(one(60, 60, lo_rise=60)["strength"], "clear")
        w = one(40, 25, lo_rise=0)
        self.assertEqual(w["reason"], "Weak: it stands out by only about 20 dB (a clear one stands out by at least 25 dB); it fades by only about 12.5 dB within a tenth of a second "
                                      "(a clear one fades by at least 20 dB).")
        self.assertEqual(one(60, 60, lo_rise=70)["reason"], "Weak: the low rumble rises more than the sharp part, as it can for a knock or a step.")
        for c in (one(50, 40), w):
            self.assertEqual(contract.check_wording({"x": [c["reason"], c["text"]]}), [])

    def test_the_confidence_of_the_piece_is_that_of_its_best_candidate(self):
        hi, lo = flat(4000)
        hi[1500] = 70 + 40
        for k in range(1, 27):
            hi[1500 + k] = 70 + 40 - 25
        a = run(hi, lo)
        self.assertEqual((a["confidence"], a["candidates"][0]["strength"]), ("weak", "weak"))
        self.assertTrue(a["confidence_reason"].startswith("Weak: "))
        clap(hi, lo, 2500)
        a = run(hi, lo)
        self.assertEqual((a["confidence"], len(a["candidates"])), ("clear", 2))
        self.assertTrue(a["confidence_reason"].startswith("Clear: "))

    def test_a_shift_in_time_moves_the_candidates_and_nothing_else(self):
        rnd = random.Random(9)
        base_hi = [70 + rnd.randint(-3, 3) for _ in range(4000)]
        base_lo = [100 + rnd.randint(-3, 3) for _ in range(4000)]
        clap(base_hi, base_lo, 1000)
        clap(base_hi, base_lo, 2400, over=70, lo_rise=40)
        a = run(base_hi, base_lo)
        self.assertEqual(len(a["candidates"]), 2)
        for k in (1, 137, 1234):                                                                     # blocks of background in front: every candidate is exactly k blocks later
            hi, lo = [70] * k + base_hi, [100] * k + base_lo
            b = run(hi, lo)
            self.assertEqual(len(b["candidates"]), 2, k)
            for x, y in zip(a["candidates"], b["candidates"]):
                self.assertAlmostEqual(y["t_ms"] - x["t_ms"], k * BM, delta=0.002)
                self.assertEqual({q: v for q, v in x.items() if q not in ("t_ms", "peak_ms")}, {q: v for q, v in y.items() if q not in ("t_ms", "peak_ms")})
        c = run(base_hi, base_lo, start=START + 60000.0)                                              # the start time moves every time by exactly that much
        for x, y in zip(c["candidates"], a["candidates"]):
            self.assertAlmostEqual(x["t_ms"] - y["t_ms"], 60000.0, places=6)

    def test_the_stretch_scales_the_time_from_the_start_of_the_piece(self):
        hi, lo = flat(6000)
        clap(hi, lo, 5000)
        for stretch in (1.0, 1.0008, 1.01, 0.99):
            a = run(hi, lo, stretch=stretch)
            self.assertEqual(times(a), [when(5000, stretch=stretch)], stretch)
            self.assertAlmostEqual(a["block_ms"], BM * stretch, places=9)
            self.assertAlmostEqual(a["covered"]["to_ms"], START + stretch * BM * (6000 - 31), places=2)
        self.assertGreater(when(5000, stretch=1.01) - when(5000), 249.0)                             # at a late block a missing multiply cannot hide

    def test_a_20_db_change_of_level_changes_nothing(self):
        rnd = random.Random(3)
        hi = [80 + rnd.randint(-3, 3) for _ in range(4000)]
        lo = [110 + rnd.randint(-3, 3) for _ in range(4000)]
        clap(hi, lo, 1000, base_hi=80, lo_rise=40, base_lo=110)
        clap(hi, lo, 2200, over=50, base_hi=80)
        a = run(hi, lo)
        self.assertEqual(len(a["candidates"]), 2)
        for shift in (40, -10, 100):                                                                 # +20 dB (40 steps), -5 dB, +50 dB
            b = run([v + shift for v in hi], [v + shift for v in lo])
            self.assertEqual(a["candidates"], b["candidates"], shift)

    def test_the_first_part_of_a_piece_is_ignored_as_the_rules_say(self):
        # the first piece of a search: the first 100 ms (20 blocks) are not searched; every later piece: the first 2 s (401 blocks)
        for piece, at, found in ((0, 19, False), (0, 20, True), (0, 300, True), (1, 20, False), (1, 300, False), (1, 400, False), (1, 401, True), (1, 402, True), (5, 400, False), (5, 401, True)):
            hi, lo = flat(4000)
            clap(hi, lo, at)
            a = run(hi, lo, piece=piece)
            self.assertEqual(len(a["candidates"]), 1 if found else 0, (piece, at))
            self.assertEqual(a["covered"]["from_ms"], when(20 if piece == 0 else 401))

    def test_a_sound_whose_judgement_needs_blocks_beyond_the_end_is_not_judged_here(self):
        n = 3000
        for at, found in ((2967, True), (2968, True), (2969, False), (2990, False)):                  # the last block that can be judged is n - 32 = 2968
            hi, lo = flat(n)
            hi[at] = 130
            self.assertEqual(len(run(hi, lo)["candidates"]), 1 if found else 0, at)
        hi, lo = flat(n)
        self.assertEqual(run(hi, lo)["covered"]["to_ms"], when(n - 31))
        short = run(*flat(40))                                                                       # a piece shorter than its own margins covers nothing and does not fail
        self.assertEqual((short["found"], short["covered"]["from_ms"] <= short["covered"]["to_ms"]), (False, True))
        self.assertEqual(run(*flat(10))["candidates"], [])

    def test_at_most_30_candidates_the_strongest_ones(self):
        hi, lo = flat(9000)
        for k in range(40):
            clap(hi, lo, 100 + 150 * k, over=40 + k)                                                   # 40 claps, 0.75 s apart, the later ones stronger
        a = run(hi, lo)
        self.assertEqual(len(a["candidates"]), 30)
        self.assertEqual(times(a), [when(100 + 150 * k) for k in range(10, 40)])
        self.assertEqual(times(a), sorted(times(a)))
        for count in (29, 30, 31):                                                                   # the edge of the cap
            hi, lo = flat(9000)
            for k in range(count):
                clap(hi, lo, 100 + 150 * k, over=40 + k)
            self.assertEqual(len(run(hi, lo)["candidates"]), min(count, 30), count)

    def test_bytes_lists_and_arrays_are_the_same_input(self):
        hi, lo = flat(3000)
        clap(hi, lo, 1000)
        from array import array
        a = run(hi, lo)
        self.assertEqual(clap_sync.analyse(bytes(hi), bytes(lo), piece=0, start_ms=START), a)
        self.assertEqual(clap_sync.analyse(array("B", hi), array("B", lo), piece=0, start_ms=START), a)

    def test_the_background_is_the_lower_median_of_the_trailing_2_s_without_the_last_50_ms(self):
        rnd = random.Random(2)
        for length in (300, 1000):
            x = [rnd.randint(40, 120) for _ in range(length)]
            got = clap_sync._backgrounds(x)
            head = statistics.median_low(x[:401])
            for i in range(length):
                window = x[max(0, i - 401):max(0, i - 10)]
                want = statistics.median_low(window) if len(window) >= 100 else head
                self.assertEqual(got[i], max(want, 60), (length, i))
        # an even count (the window of block 210 is blocks 0 ... 199: 100 of 80 and 100 of 100): the lower of the two middle values
        self.assertEqual(clap_sync._backgrounds([80] * 100 + [100] * 100 + [95] * 200)[210], 80)
        # a piece shorter than the history: its early blocks (fewer than 100 blocks of history) take the median of the head. 200 blocks, 100 of 80 then 100 of 100: the two
        # middle values of the head are 80 and 100, and the LOWER one, 80, is the background (not 100, not 90); 201 blocks have one middle value, the 101st: 100
        even = clap_sync._backgrounds([80] * 100 + [100] * 100)
        self.assertEqual((even[0], even[5], even[109]), (80, 80, 80))
        odd = clap_sync._backgrounds([80] * 100 + [100] * 101)
        self.assertEqual((odd[0], odd[5], odd[109]), (100, 100, 100))
        self.assertEqual(clap_sync._backgrounds([50] * 120)[3], 60)                                  # never below the floor of -70 dB (60 half-dB steps above -100)

    def test_a_clap_at_a_piece_border_is_found_exactly_once(self):
        """Two pieces of one long envelope, as the page cuts it: piece 1 starts `overlap` blocks before the end of piece 0. A clap anywhere around the border is
        found by at least one of the pieces and, after the merge, exactly once. 432 blocks (2.155 s) is the least overlap that leaves no gap; 401 (2.0 s) loses 31."""
        total, end0 = 3600, 3000

        def found_with(overlap, p):
            hi, lo = flat(total)
            clap(hi, lo, p)
            s1 = end0 - overlap
            a0 = clap_sync.analyse(hi[:end0], lo[:end0], piece=0, start_ms=0.0)
            a1 = clap_sync.analyse(hi[s1:], lo[s1:], piece=1, start_ms=BM * s1)
            return clap_sync.merge_candidates(a0["candidates"] + a1["candidates"])

        page_overlap = round(clap_sync.OVERLAP_S * 1000 / BM)                                        # the overlap that the page is told (setup: overlap_s); 2.5 s = 501 blocks
        self.assertEqual(page_overlap, 501)
        for p in range(2900, 3101):
            got = found_with(page_overlap, p)
            self.assertEqual(len(got), 1, p)
            self.assertAlmostEqual(got[0]["t_ms"], BM * p, delta=0.002)
            self.assertEqual(len(found_with(432, p)), 1, p)
        lost = [p for p in range(2900, 3101) if not found_with(431, p)]
        self.assertEqual(lost, [2969])
        lost = [p for p in range(2900, 3101) if not found_with(401, p)]
        self.assertEqual(lost, list(range(2969, 3000)))                                              # the 2.0 s of the first design leave the last 31 blocks of piece 0 to nobody

    def test_a_clap_in_the_first_part_of_the_search_is_found(self):
        hi, lo = flat(3000)
        clap(hi, lo, 25)
        self.assertEqual(times(run(hi, lo)), [when(25)])                                              # the head median stands in for the history that does not exist yet

    def test_the_answer_is_plain_json_with_finite_numbers(self):
        hi, lo = flat(3000)
        clap(hi, lo, 1000)
        for a in (run(hi, lo), run(*flat(3000, 0, 0))):
            text = json.dumps(a, allow_nan=False)
            self.assertNotIn("score", a["candidates"][0] if a["candidates"] else {})
            self.assertEqual(json.loads(text), a)


# =====================================================================================================================
# what the server accepts
# =====================================================================================================================
def b64(data):
    return base64.b64encode(bytes(data)).decode("ascii")


def body(**changes):
    out = {"start_ms": 5000.0, "sample_rate": 22050, "hop_samples": 110, "piece": 0, "stretch": 1.0, "hi": b64([70] * 400), "lo": b64([100] * 400)}
    for k, v in changes.items():
        if v is ...:
            out.pop(k)
        else:
            out[k] = v
    return out


class Validation(unittest.TestCase):
    def refused(self, code, **changes):
        with self.assertRaises(clap_sync.EnvelopeError) as cm:
            clap_sync.check_envelope(body(**changes), duration_ms=60000.0)
        e = cm.exception
        self.assertEqual(e.code, code, e.message)
        self.assertRegex(e.code, contract.CODE_RE)
        self.assertEqual(contract.check_gate_refusal(400, {"error": e.message, "code": e.code}), [])
        self.assertEqual(contract.check_banned_words([e.message]), [])
        return e

    def test_a_good_body(self):
        e = clap_sync.check_envelope(body(), duration_ms=60000.0)
        self.assertEqual((e.start_ms, e.piece, e.stretch, e.hi, e.lo), (5000.0, 0, 1.0, bytes([70] * 400), bytes([100] * 400)))
        self.assertEqual(clap_sync.check_envelope(body(stretch=...)).stretch, 1.0)                    # the stretch is optional
        self.assertEqual(clap_sync.check_envelope(body(sample_rate=22050.0, hop_samples=110.0, piece=3.0, start_ms=7)).piece, 3)
        clap_sync.check_envelope(body(), duration_ms=None)

    def test_not_an_object_and_unknown_or_missing_fields(self):
        for bad in (None, [], "x", 5, True):
            with self.assertRaises(clap_sync.EnvelopeError) as cm:
                clap_sync.check_envelope(bad)
            self.assertEqual(cm.exception.code, "bad_envelope")
        self.refused("unknown_field", extra=1)
        e = self.refused("unknown_field", window_start_ms=5)
        self.assertIn("window_start_ms", e.message)
        for k in ("start_ms", "sample_rate", "hop_samples", "piece", "hi", "lo"):
            self.refused("missing_field", **{k: ...})

    def test_the_start_time(self):
        for v in (None, "5", True, False, float("nan"), float("inf"), -float("inf"), 10 ** 400, [5], {"a": 1}):
            self.refused("bad_start", start_ms=v)
        self.refused("bad_start", start_ms=-60000.1)
        self.refused("bad_start", start_ms=60000.0 + 60000.1)
        for v in (-60000.0, 0, 120000.0, 33.25):
            clap_sync.check_envelope(body(start_ms=v), duration_ms=60000.0)
        self.refused("bad_start", start_ms=1e12)
        with self.assertRaises(clap_sync.EnvelopeError):
            clap_sync.check_envelope(body(start_ms=1e12))                                             # without a recording length there is still a bound

    def test_the_fixed_rate_and_hop(self):
        for v in (22050.5, 44100, 48000, 8000, 0, -22050, "22050", None, True, float("nan")):
            self.refused("bad_rate", sample_rate=v)
        for v in (111, 109, 220, 0, -110, "110", None, True, 110.5):
            self.refused("bad_hop", hop_samples=v)

    def test_the_piece_number(self):
        for v in (-1, 2001, 1.5, "0", None, True, False, float("nan"), 10 ** 30):
            self.refused("bad_piece", piece=v)
        for v in (0, 1, 2000):
            clap_sync.check_envelope(body(piece=v))

    def test_the_stretch(self):
        for v in (0.96, 1.04, 0, -1, "1", None, True, float("nan"), float("inf"), 2):
            self.refused("bad_stretch", stretch=v)
        for v in (0.97, 1.0008, 1.03):
            self.assertEqual(clap_sync.check_envelope(body(stretch=v)).stretch, v)

    def test_the_data_is_base64_of_equal_length_between_10_and_61000_values(self):
        for v in (None, 5, [70], "!!!!", "AAA", "AAAAA", "AA=A", "AAAA\n", "AA AA", "AAAA====", "AB==", "-_-_", "éééé"):
            self.refused("bad_data", hi=v)
            self.refused("bad_data", lo=v)
        self.refused("length_mismatch", hi=b64([70] * 400), lo=b64([100] * 399))
        self.refused("length_mismatch", hi="", lo=b64([100] * 399))
        self.refused("too_few_blocks", hi="", lo="")
        self.refused("too_few_blocks", hi=b64([70] * 9), lo=b64([70] * 9))
        clap_sync.check_envelope(body(hi=b64([70] * 10), lo=b64([70] * 10)))
        clap_sync.check_envelope(body(hi=b64([200] * 61000), lo=b64([0] * 61000)))
        self.refused("too_many_blocks", hi=b64([70] * 61001), lo=b64([70] * 61001))
        self.refused("bad_data", hi="A" * 90000, lo="A" * 90000)                                      # refused before it is decoded
        # every value 0 ... 255 is a level: nothing is "out of range" for a byte
        e = clap_sync.check_envelope(body(hi=b64(range(256)), lo=b64(range(255, -1, -1))))
        self.assertEqual((len(e.hi), e.hi[255], e.lo[0]), (256, 255, 255))

    def test_no_message_repeats_what_was_sent(self):
        secret = "SECRET-123-xyz"
        for changes in ({"hi": secret}, {secret: 1}, {"start_ms": secret}, {"piece": secret}, {"sample_rate": secret}, {"stretch": secret}):
            with self.assertRaises(clap_sync.EnvelopeError) as cm:
                clap_sync.check_envelope(body(**changes))
            if secret in changes:
                continue                                                                            # a field NAME may be named (it is cut to 30 characters): a name is not data
            self.assertNotIn(secret, cm.exception.message)
        e = self.refused("unknown_field", **{"x" * 100: 1})
        self.assertLess(len(e.message), 120)


# =====================================================================================================================
# wording
# =====================================================================================================================
class Wording(unittest.TestCase):
    def test_the_standing_sentences(self):
        c = clap_sync
        self.assertEqual(c.OFFSET_NOTE, "Audio-to-video offset of this recording: not measured.")
        self.assertEqual(cc.check_wording([c.OFFSET_NOTE, c.NO_CLAP, c.NO_CLAP_REASON, c.READS_NOT_PLAYS, c.STAND_OUT_TEXT.format(over=30)]), [])
        for need in ("reads the sound track", "does not play the sound", "does not store it", "not designed to be understood as speech"):
            self.assertIn(need, c.READS_NOT_PLAYS)
        self.assertEqual(c.NO_CLAP, "No clap-like sound found in this stretch.")

    def test_the_source_files_never_say_give_or_take_or_plus_minus(self):
        for name in ("clap_sync.py", "api_clap_sync.py"):
            text = (ROOT / "gazewake" / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"give or take|±|plus or minus", name)

    def test_the_lint_can_fail(self):
        self.assertTrue(cc.check_wording(["There is a 95% probability that this is a clap."]))
        self.assertTrue(cc.check_wording(["This shift is 19 s, give or take 0.1 s."]))
        self.assertTrue(cc.check_wording(["The voice of the speaker was identified."]))
        self.assertTrue(cc.check_wording(["The person was angry because of the clap."]))
        self.assertTrue(cc.check_wording(["The sound shows that the person noticed the clap."]))                  # an interpretation without a hedge
        self.assertEqual(cc.check_wording(["The sound may show that the person noticed the clap."]), [])


# =====================================================================================================================
# the validators of tests/contract_clap_sync.py must be able to fail
# =====================================================================================================================
class ContractCanFail(unittest.TestCase):
    def sound(self):
        hi, lo = flat(4000)
        clap(hi, lo, 1000)
        clap(hi, lo, 2000)
        return dict(run(hi, lo), version=1)

    def test_a_good_answer_passes_and_each_change_is_caught(self):
        good = self.sound()
        self.assertEqual(cc.check_sound(good, n_blocks=4000, piece=0), [])
        import copy

        def changed(fn):
            d = copy.deepcopy(good)
            fn(d)
            return cc.check_sound(d)
        self.assertTrue(changed(lambda d: d["candidates"].reverse()))                                  # not sorted by time
        self.assertTrue(changed(lambda d: d["candidates"][1].update(t_ms=d["candidates"][0]["t_ms"] + 100.0)))   # closer than the merge distance
        self.assertTrue(changed(lambda d: d["candidates"][0].update(strength="0.93")))                 # a figure instead of a category
        self.assertTrue(changed(lambda d: d["candidates"][0].update(score=0.9)))                       # an extra key
        self.assertTrue(changed(lambda d: d["candidates"][0].update(reason="It stands out.")))        # no category in the reason
        self.assertTrue(changed(lambda d: d["candidates"][0].update(over_db=float("nan"))))
        self.assertTrue(changed(lambda d: d.update(found=False)))
        self.assertTrue(changed(lambda d: d.update(confidence="none")))
        self.assertTrue(changed(lambda d: d.update(notes=[])))
        self.assertTrue(changed(lambda d: d.update(candidates=[], found=False, message="Nothing.")))     # the empty result must say the standard sentence
        self.assertTrue(changed(lambda d: d["covered"].update(to_ms=0.0)))
        self.assertTrue(changed(lambda d: d.pop("piece")))
        self.assertTrue(cc.check_sound(good, n_blocks=5))
        self.assertTrue(cc.check_sound(good, piece=3))

    def test_the_other_shapes(self):
        plan = {"from_ms": 100.0, "to_ms": 200.0, "first_au": 2, "n_au": 8, "preroll_au": 2, "bytes": 500, "start_ms": 42.6, "window_start_ms": 85.3, "end_ms": 213.3, "ms_per_sample": 0.0208,
                "stretch": 1.0, "sample_rate": 48000, "channels": 1, "clamped": False, "outside": None, "drift_ms": 0.0, "timing_gap": False, "notes": []}
        self.assertEqual(cc.check_plan(plan, n_au=8), [])
        for key, value in (("n_au", 0), ("bytes", 3), ("stretch", 1.2), ("outside", "left"), ("end_ms", 10.0), ("notes", "x"), ("first_au", -1), ("start_ms", None)):
            self.assertTrue(cc.check_plan(dict(plan, **{key: value})), key)
        self.assertTrue(cc.check_plan({k: v for k, v in plan.items() if k != "notes"}))
        outside = dict(plan, n_au=0, bytes=0, outside="after", start_ms=None, window_start_ms=None, end_ms=None, ms_per_sample=None, stretch=None, notes=["There is no sound track in that stretch of the recording."])
        self.assertEqual(cc.check_plan(outside, n_au=0), [])
        self.assertTrue(cc.check_plan(dict(outside, notes=[])))
        self.assertTrue(cc.check_plan(dict(outside, start_ms=5.0)))

    def test_the_adts_walker_and_the_identifier_check(self):
        import test_audio_track as tat
        aus = tat.make_aus(5, seed=2)
        stream = b"".join(tat.adts_oracle(2, 3, 1, a) for a in aus)
        self.assertEqual(cc.check_aac_body(stream, n_frames=5, payloads=aus, freq_index=3, channels=1), [])
        self.assertTrue(cc.check_aac_body(stream + b"\x01", n_frames=5))                              # a byte left over
        self.assertTrue(cc.check_aac_body(stream[:-1], n_frames=5))                                    # a cut-off last frame
        self.assertTrue(cc.check_aac_body(stream, n_frames=4))
        self.assertTrue(cc.check_aac_body(stream, payloads=aus[::-1]))
        self.assertTrue(cc.check_aac_body(stream, freq_index=4))
        self.assertTrue(cc.check_aac_body(stream, channels=2))
        self.assertTrue(cc.check_aac_body(b""))
        self.assertTrue(cc.check_aac_body(b"\x00" * 40))
        self.assertEqual(cc.check_no_identifiers(b'{"a": 1.0021333333333333, "b": "ok"}'), [])
        for bad in ('{"rid": "0123456789abcdef"}', '{"id": "123e4567-e89b-12d3-a456-426614174000"}', '{"p": "C:' '\\Users\\x\\export.zip"}', '{"f": "scene.mp4"}', '{"h": "9f8e7d6c5b4a39281706"}'):                      # synthetic-ok (made-up identifier shapes that the check must catch)
            self.assertTrue(cc.check_no_identifiers(bad, rid="0123456789abcdef"), bad)
        self.assertTrue(cc.check_no_identifiers("Synthetic Wearer", words=["Synthetic Wearer"]))
        self.assertTrue(cc.check_no_identifiers("secret-123", secrets=["secret-123"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
