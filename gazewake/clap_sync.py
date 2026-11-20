"""The clap search, part 1: the sound detector that works on a coarse loudness curve.

Nothing here touches a file, the network, the Alignment store or a recording: every function takes numbers and returns numbers or sentences (any number of
threads). The routes are in gazewake/api_clap_sync.py; the browser half of the envelope is gazewake/web/js/clap_sync_dsp.js, which repeats the ENVELOPE section
below exactly (that file's comment points here; the browser self-test compares its output with `reference_envelope`).

PRIVACY. The sound is decoded in the BROWSER from bytes that the local server serves (gazewake/audio_track.py); it is never played by the tab, never stored and
never transcribed. What comes back to the server is only the ENVELOPE below: about 200 values a second in two frequency bands, each a loudness in half-decibel
steps. It is not designed to be understood as speech (no phase, no fine detail, nothing under 5 ms). That is a design aim, not a proof.

--------------------------------------------------------------------------------------------------------------------------------------------------------------
THE ENVELOPE (the one definition; the browser mirrors it)
--------------------------------------------------------------------------------------------------------------------------------------------------------------
Input: the decoded sound as mono floating-point samples in [-1, 1] at SAMPLE_RATE = 22050 Hz (the browser decodes into an OfflineAudioContext of that rate
and takes the mean of the channels). Two bands, each a 2nd-order Butterworth biquad (Q = BIQUAD_Q = 0.70711) run as Direct Form I in double precision with
zero starting state, one sample after the other, the whole piece through without a break:
    'hi'  high-pass at HI_CUTOFF_HZ = 2000 Hz         'lo'  low-pass at LO_CUTOFF_HZ = 400 Hz
Coefficients (RBJ cookbook, bilinear transform):  w0 = 2*pi*f0/fs,  alpha = sin(w0)/(2*Q),  c = cos(w0)
    low-pass :  b0 = (1-c)/2,  b1 = 1-c,   b2 = (1-c)/2          high-pass:  b0 = (1+c)/2,  b1 = -(1+c),  b2 = (1+c)/2
    a0 = 1+alpha,  a1 = -2c,  a2 = 1-alpha;  every coefficient is divided by a0;   y[n] = b0 x[n] + b1 x[n-1] + b2 x[n-2] - a1 y[n-1] - a2 y[n-2]
Blocks: HOP = 110 samples (BLOCK_MS = 1000*110/22050 = 4.98866... ms; 200.45 blocks a second, "200 Hz"), no overlap. For block i (samples 110*i ... 110*i+109)
    ms = mean of y[n]^2 over the block;   dB = 10*log10(ms + EPS) with EPS = 1e-10;   q = clamp(floor(2*(dB + 100) + 0.5), 0, 255)
q is one byte: 0.5 dB steps, 0 = -100 dB (full scale is a square wave of amplitude 1 = 0 dB, q = 200). The rounding is floor(x + 0.5), i.e. HALF UP, which is
what JavaScript's Math.round does (Python's round() is not). A trailing part of fewer than 110 samples is dropped. One band gives one byte per block.
Time: block i of a piece starts at   start_ms + stretch * BLOCK_MS * i   on the recording clock, where start_ms and stretch are those of the audio plan
(gazewake/audio_track.py Plan: the time of the first decoded sample, and ms_per_sample * 22050 / 1000 = 1.0 for a file with even frames). The POST carries
start_ms, and `stretch` when the page wants the server to apply it (optional, 1.0 when absent: then the times in the answer are start_ms + BLOCK_MS * i and the page
applies the stretch itself; it must do one or the other, never both).

PIECES. The page cuts the stretch it searches into pieces of at most PIECE_S = 120 s and asks for each piece as its own audio window. Piece k+1 starts
OVERLAP_S = WARMUP_S + TAIL_S = 2.5 s before the (asked) end of piece k. WARMUP_S = 2.0 s is the history the detector needs for its background; TAIL_S = 0.5 s is
more than the 0.16 s a piece needs after a sound to judge it (JUDGE_BLOCKS). The rules, applied by `analyse` to the onset of a candidate:
    piece 0 (the first piece of a search):  onsets in the first SETTLE_MS = 100 ms are ignored (decoder start-up, filter start-up);
    every later piece:                       onsets in the first WARMUP_S = 2 s are ignored (no history; the earlier piece owns them);
    every piece:                             an onset whose judgement would need blocks beyond the end (JUDGE_BLOCKS = 32 blocks = 160 ms) is not judged (the next piece owns it).
`analyse` answers with `covered` = the stretch whose onsets this piece answers for. The two pieces both see the stretch of the overlap between "next piece's covered
start" and "this piece's covered end", so a sound anywhere near a border is found by at least one of them (often by both: the page merges candidates closer than
MERGE_MS = 150 ms with `merge_candidates`, the ONE merge distance, on both sides). The first 100 ms of a search and the last 160 ms of its last piece are not
searched; ask for 0.5 s more than the end if the last 0.16 s matter.

--------------------------------------------------------------------------------------------------------------------------------------------------------------
THE DETECTOR (on the envelope; all comparisons are whole half-decibel steps, so a boundary is exact)
--------------------------------------------------------------------------------------------------------------------------------------------------------------
Background of a band at block i = the median (the lower of the two middle values when the count is even) of the band over the blocks i-401 ... i-11, i.e. the
trailing 2 s without the last 50 ms (BG_BLOCKS, BG_GAP_BLOCKS); with fewer than MIN_HISTORY_BLOCKS (100, half a second) of history, the median of the piece's
first 401 blocks instead. Then at least FLOOR_Q (-70 dB): after total silence a tiny click does not count as a rise.
An ONSET is a block i where hi[i] - background >= RISE_Q (24 steps = 12 dB) and the block before did not. A candidate needs:
  1. the peak (the maximum of hi from the onset to 10 blocks = 50 ms later; the first block that reaches it) at most 5 blocks (25 ms) after the onset: a short attack;
  2. peak - background >= OVER_Q (30 = 15 dB), the background being at least FLOOR_Q, so a peak is at least FLOOR_Q + OVER_Q = 90 = -55 dB: it stands out, and it is
     not just a tiny sound after silence;
  3. peak - (the maximum of hi over the 5 blocks 110 ... 130 ms after the peak) >= DECAY_Q (20 = 10 dB): it fades fast; speech, engines and wind do not;
  4. it is not a LOW sound. A sound is low when BOTH hold: the low band rises more than the high band + LO_MARGIN_Q (12 = 6 dB) (rise of lo = (the maximum of lo
     from 5 blocks before the onset to 10 blocks after it) - background of lo), AND that maximum of lo is at least as high as the peak of the high band. A knock or a
     footfall is low; a clap has a lot above 2 kHz. The second half is there because the first looks at each band against its OWN background: in a room with almost
     nothing below 400 Hz (a microphone that cuts the low sounds, a hissing recorder) the low band rises a lot from a very low level even for a flat burst, but it stays
     below the high band, and that is not a thump. (Where the low background is loud, e.g. a rumble, the rise is small and the first half alone lets the sound through.)
Candidates closer than MERGE_MS keep the stronger (higher over, then higher decay, then the earlier one); at most MAX_CANDIDATES per piece (the strongest).
Each candidate has a plain category, never a probability: 'clear' (over >= 25 dB, decay >= 20 dB and no more low than high) or 'weak', with the reason in words.
'No clap-like sound found' is a first-class result. Thresholds are guesses that nobody has calibrated on a real recording.

--------------------------------------------------------------------------------------------------------------------------------------------------------------
THE CALCULATOR IS NOT HERE
--------------------------------------------------------------------------------------------------------------------------------------------------------------
The calculator that turns "the clock time the other device showed for the clap" and "the moment of the clap in the video" into the shift to type into the Alignment tab
(the worked example in step 5 of the Clap section of docs/USER_GUIDE.md) is in the page: gazewake/web/js/clap_sync.js (parseClockTime, shiftBetween, utcClockMs, shiftSentence). It reads a time of day only (no date, no
named zone: the video's own zone or UTC) and wraps the difference the short way round. An earlier Python twin of it (dates, named zones, daylight saving) was used by
nothing and was removed, so that there is one calculator and the tests are about the one that people use. The sign is the one alignment.py pins: a shift of +d moves the
data of a source LATER by d seconds, so   shift = (the clap's time on the video clock) - (the clap's time on the other device's clock).
"""
from __future__ import annotations

import base64
import binascii
import bisect
import math
from dataclasses import dataclass

__all__ = [
    "SAMPLE_RATE", "HOP", "BLOCK_MS", "BIQUAD_Q", "HI_CUTOFF_HZ", "LO_CUTOFF_HZ", "EPS", "ENVELOPE", "PIECE_S", "WARMUP_S", "TAIL_S", "OVERLAP_S", "MERGE_MS",
    "MAX_CANDIDATES", "OFFSET_NOTE", "READS_NOT_PLAYS", "NO_CLAP", "q_from_db", "reference_envelope", "check_envelope", "Envelope", "EnvelopeError", "analyse",
    "merge_candidates",
]

# ====================================================================================================================================
# the envelope (see the docstring of this file)
# ====================================================================================================================================
SAMPLE_RATE = 22050
HOP = 110
BLOCK_MS = 1000.0 * HOP / SAMPLE_RATE
BIQUAD_Q = 0.70711
HI_CUTOFF_HZ = 2000.0
LO_CUTOFF_HZ = 400.0
EPS = 1e-10
DB_FLOOR = -100.0
STEPS_PER_DB = 2

ENVELOPE = {
    "sample_rate": SAMPLE_RATE, "hop_samples": HOP, "block_ms": BLOCK_MS, "blocks_per_second": SAMPLE_RATE / HOP, "q": BIQUAD_Q,
    "bands": {"hi": {"filter": "high-pass", "cutoff_hz": HI_CUTOFF_HZ}, "lo": {"filter": "low-pass", "cutoff_hz": LO_CUTOFF_HZ}},
    "db_floor": DB_FLOOR, "steps_per_db": STEPS_PER_DB, "eps": EPS, "rounding": "floor(2*(dB+100) + 0.5), then clamp to 0..255", "mono": "mean of the channels",
}

# ---- pieces
PIECE_S = 120.0
WARMUP_S = 2.0
TAIL_S = 0.5
OVERLAP_S = WARMUP_S + TAIL_S
SETTLE_MS = 100.0
MERGE_MS = 150.0
MAX_CANDIDATES = 30

# ---- what the server accepts
MIN_BLOCKS = 10
MAX_BLOCKS = 61_000                         # 304 s: a 300 s audio window, a few frames of pre-roll and some margin
MAX_PIECE_INDEX = 2000
STRETCH_MIN, STRETCH_MAX = 0.97, 1.03       # the demuxer accepts mean frame lengths within 2 % of 1024 samples (audio_track.TIMING_TOLERANCE)
MAX_B64_CHARS = 4 * ((MAX_BLOCKS + 2) // 3)
MAX_LEAD_MS = 60_000.0                      # a plan may start a little before the first picture, or end a little after the last (the sound track's own offset)
REQUIRED_FIELDS = ("start_ms", "sample_rate", "hop_samples", "piece", "hi", "lo")
OPTIONAL_FIELDS = ("stretch",)                  # 1.0 when absent: a page that works the stretch of the audio plan out itself (the current one) does not send it
FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS


def _blocks(ms: float) -> int:
    return int(round(ms / BLOCK_MS))


# ---- the detector, in blocks and in half-decibel steps
BG_BLOCKS = _blocks(2000.0)                 # 401
BG_GAP_BLOCKS = _blocks(50.0)               # 10
MIN_HISTORY_BLOCKS = _blocks(500.0)         # 100
ATTACK_BLOCKS = _blocks(25.0)               # 5
SCAN_BLOCKS = 2 * ATTACK_BLOCKS             # 10
DECAY_FROM = _blocks(110.0)                 # 22
DECAY_TO = _blocks(130.0)                   # 26
SETTLE_BLOCKS = _blocks(SETTLE_MS)          # 20
WARM_BLOCKS = _blocks(WARMUP_S * 1000.0)    # 401
JUDGE_BLOCKS = ATTACK_BLOCKS + DECAY_TO + 1  # 32
RISE_Q, OVER_Q, DECAY_Q, LO_MARGIN_Q = 24, 30, 20, 12
FLOOR_Q = 60
CLEAR_OVER_Q, CLEAR_DECAY_Q = 50, 40

OFFSET_NOTE = "Audio-to-video offset of this recording: not measured."
READS_NOT_PLAYS = ("GazeWake reads the sound track of the scene video to look for short, sharp sounds. It does not play the sound and does not store it. Only a "
                   "coarse loudness curve (about 200 values a second, in two frequency bands) is sent on to GazeWake; it is not designed to be understood as speech.")
NO_CLAP = "No clap-like sound found in this stretch."
NO_CLAP_REASON = "No sound passed the tests for a short, sharp sound that fades quickly."
STAND_OUT_TEXT = "A short sharp sound that stands out by about {over} dB and fades quickly, as a clap might. It could also be a knock, a door or a tap."


# ====================================================================================================================================
# the reference implementation of the envelope (slow: pure Python, one sample at a time; for tests and for the browser self-test to compare with)
# ====================================================================================================================================
def q_from_db(db: float) -> int:
    """The byte for a level in dB: floor(2*(dB + 100) + 0.5) clamped to 0..255 (half up, like Math.round)."""
    return max(0, min(255, math.floor(STEPS_PER_DB * (db - DB_FLOOR) + 0.5)))


def _coefficients(kind: str, cutoff_hz: float, fs: float):
    w0 = 2.0 * math.pi * cutoff_hz / fs
    alpha = math.sin(w0) / (2.0 * BIQUAD_Q)
    c = math.cos(w0)
    if kind == "low":
        b0, b1, b2 = (1.0 - c) / 2.0, 1.0 - c, (1.0 - c) / 2.0
    else:
        b0, b1, b2 = (1.0 + c) / 2.0, -(1.0 + c), (1.0 + c) / 2.0
    a0, a1, a2 = 1.0 + alpha, -2.0 * c, 1.0 - alpha
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def _band(samples, coef) -> list[int]:
    b0, b1, b2, a1, a2 = coef
    x1 = x2 = y1 = y2 = 0.0
    out: list[int] = []
    total, count = 0.0, 0
    for x in samples:
        y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x, y1, y
        total += y * y
        count += 1
        if count == HOP:
            out.append(q_from_db(10.0 * math.log10(total / HOP + EPS)))
            total, count = 0.0, 0
    return out


def reference_envelope(samples) -> tuple[list[int], list[int]]:
    """(hi, lo): the envelope of mono samples at SAMPLE_RATE, as the definition above says. About a second of work per 3 s of sound."""
    data = [float(s) for s in samples]
    return _band(data, _coefficients("high", HI_CUTOFF_HZ, SAMPLE_RATE)), _band(data, _coefficients("low", LO_CUTOFF_HZ, SAMPLE_RATE))


# ====================================================================================================================================
# the request: what the server accepts
# ====================================================================================================================================
class EnvelopeError(ValueError):
    """The envelope is not acceptable. `str(e)` is one plain sentence (no value from the request in it); `e.code` a short snake_case word."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message, self.code = message, code


@dataclass(frozen=True)
class Envelope:
    start_ms: float
    piece: int
    stretch: float
    hi: bytes
    lo: bytes


def _number(x) -> bool:
    try:
        return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    except OverflowError:                                   # an integer too large for a float
        return False


def _whole(x) -> int | None:
    """x as an int when it is a whole number (22050 and 22050.0 are), else None."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    if isinstance(x, float):
        if not math.isfinite(x) or x != math.floor(x):
            return None
        x = int(x)
    return x


def _decode(text, name: str) -> bytes:
    if not isinstance(text, str) or len(text) > MAX_B64_CHARS:
        raise EnvelopeError(f"The '{name}' part of the loudness curve is missing or too long.", "bad_data")
    try:
        raw = base64.b64decode(text.encode("ascii"), validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise EnvelopeError(f"The '{name}' part of the loudness curve is not valid base64 text.", "bad_data") from None
    if base64.b64encode(raw).decode("ascii") != text:      # only the canonical form that a browser's btoa writes (Python versions differ in what they accept as padding)
        raise EnvelopeError(f"The '{name}' part of the loudness curve is not valid base64 text.", "bad_data")
    return raw


def check_envelope(body, duration_ms: float | None = None) -> Envelope:
    """The envelope of a POST, validated: EnvelopeError for anything else. Exactly the fields of FIELDS, every one of REQUIRED_FIELDS (stretch is optional, 1.0 when
    absent); sample_rate and hop_samples must be the fixed ones (SAMPLE_RATE, HOP); start_ms finite (and, if the recording length is given, within MAX_LEAD_MS of
    the recording); piece a whole number 0 ... 2000; stretch finite within STRETCH_MIN ... STRETCH_MAX; hi and lo base64 text of equal length, MIN_BLOCKS ...
    MAX_BLOCKS bytes."""
    if not isinstance(body, dict):
        raise EnvelopeError("The request must be an object with the loudness curve in it.", "bad_envelope")
    unknown = sorted(k for k in body if k not in FIELDS)
    if unknown:
        shown = ", ".join(repr(str(k)[:30]) for k in unknown[:3])
        raise EnvelopeError(f"The loudness curve has a part that GazeWake does not know: {shown}.", "unknown_field")
    missing = [k for k in REQUIRED_FIELDS if k not in body]
    if missing:
        raise EnvelopeError(f"The loudness curve needs these parts: {', '.join(missing)}.", "missing_field")
    start, stretch = body["start_ms"], body.get("stretch", 1.0)
    if not _number(start):
        raise EnvelopeError("The start time of the loudness curve must be a number of milliseconds.", "bad_start")
    start = float(start)
    if duration_ms is not None and not (-MAX_LEAD_MS <= start <= duration_ms + MAX_LEAD_MS):
        raise EnvelopeError("The start time of the loudness curve is not within this recording.", "bad_start")
    if not (-1e11 <= start <= 1e11):
        raise EnvelopeError("The start time of the loudness curve is not within this recording.", "bad_start")
    if _whole(body["sample_rate"]) != SAMPLE_RATE:
        raise EnvelopeError(f"The loudness curve must be made at {SAMPLE_RATE} samples a second.", "bad_rate")
    if _whole(body["hop_samples"]) != HOP:
        raise EnvelopeError(f"The loudness curve must have one value for every {HOP} samples.", "bad_hop")
    piece = _whole(body["piece"])
    if piece is None or not 0 <= piece <= MAX_PIECE_INDEX:
        raise EnvelopeError(f"The number of the piece must be a whole number from 0 to {MAX_PIECE_INDEX}.", "bad_piece")
    if not _number(stretch) or not STRETCH_MIN <= stretch <= STRETCH_MAX:
        raise EnvelopeError(f"The time stretch of the loudness curve must be a number between {STRETCH_MIN} and {STRETCH_MAX}.", "bad_stretch")
    hi, lo = _decode(body["hi"], "hi"), _decode(body["lo"], "lo")
    if len(hi) != len(lo):
        raise EnvelopeError("The two parts of the loudness curve must have the same length.", "length_mismatch")
    if len(hi) < MIN_BLOCKS:
        raise EnvelopeError(f"The loudness curve is too short: it needs at least {MIN_BLOCKS} values.", "too_few_blocks")
    if len(hi) > MAX_BLOCKS:
        raise EnvelopeError(f"The loudness curve is too long: at most {MAX_BLOCKS} values (about {int(MAX_BLOCKS * BLOCK_MS / 1000)} seconds) in one piece.", "too_many_blocks")
    return Envelope(start, piece, float(stretch), hi, lo)


# ====================================================================================================================================
# the detector
# ====================================================================================================================================
def _backgrounds(x: list[int]) -> list[int]:
    """The background of a band at every block (see the docstring): an exact sliding median, never below FLOOR_Q."""
    n = len(x)
    head = sorted(x[:BG_BLOCKS])
    head_median = head[(len(head) - 1) // 2]
    window: list[int] = []
    lo = hi = 0                                             # the window is x[lo:hi]
    out = [0] * n
    for i in range(n):
        end = max(0, i - BG_GAP_BLOCKS)
        start = max(0, i - BG_BLOCKS)
        while hi < end:
            bisect.insort(window, x[hi])
            hi += 1
        while lo < start:
            del window[bisect.bisect_left(window, x[lo])]
            lo += 1
        m = window[(len(window) - 1) // 2] if len(window) >= MIN_HISTORY_BLOCKS else head_median
        out[i] = m if m > FLOOR_Q else FLOOR_Q
    return out


def _find(hi: list[int], lo: list[int], first: int, last: int):
    """Raw candidates whose onset block is in [first, last): (onset, peak, over, decay, low_rise), all in half-dB steps (blocks for the first two)."""
    n = len(hi)
    bg_hi, bg_lo = _backgrounds(hi), _backgrounds(lo)
    found = []
    above_before = False
    for i in range(n):
        above = hi[i] - bg_hi[i] >= RISE_Q
        if above and not above_before and first <= i < last:
            window = hi[i:i + SCAN_BLOCKS + 1]
            peak_level = max(window)
            peak = i + window.index(peak_level)
            over = peak_level - bg_hi[i]
            if peak - i <= ATTACK_BLOCKS and over >= OVER_Q:
                decay = peak_level - max(hi[peak + DECAY_FROM:peak + DECAY_TO + 1])
                low_peak = max(lo[max(0, i - ATTACK_BLOCKS):i + SCAN_BLOCKS + 1])
                low_rise = low_peak - bg_lo[i]
                low_sound = low_rise > over + LO_MARGIN_Q and low_peak >= peak_level          # (rule 4: rising more AND at least as loud as the high band)
                if decay >= DECAY_Q and not low_sound:
                    found.append((i, peak, over, decay, low_rise))
        above_before = above
    return found


def _strength(over: int, decay: int, low_rise: int) -> tuple[str, str]:
    """('clear' or 'weak', the reason in words). Never a probability."""
    o, d = over / STEPS_PER_DB, decay / STEPS_PER_DB
    low_ok = low_rise <= over
    if over >= CLEAR_OVER_Q and decay >= CLEAR_DECAY_Q and low_ok:
        return "clear", (f"Clear: it stands out by about {o:g} dB, fades by about {d:g} dB within a tenth of a second, and the low rumble does not rise more than the sharp part.")
    why = []
    if over < CLEAR_OVER_Q:
        why.append(f"it stands out by only about {o:g} dB (a clear one stands out by at least {CLEAR_OVER_Q / STEPS_PER_DB:g} dB)")
    if decay < CLEAR_DECAY_Q:
        why.append(f"it fades by only about {d:g} dB within a tenth of a second (a clear one fades by at least {CLEAR_DECAY_Q / STEPS_PER_DB:g} dB)")
    if not low_ok:
        why.append("the low rumble rises more than the sharp part, as it can for a knock or a step")
    return "weak", "Weak: " + "; ".join(why) + "."


def merge_candidates(items: list[dict], merge_ms: float = MERGE_MS) -> list[dict]:
    """Candidates (dicts with t_ms, over_db and decay_db) without any two closer than `merge_ms` apart: the stronger one stays (higher over_db, then higher decay_db,
    then the earlier one). Used inside a piece and, by the page, across pieces. Sorted by time; the dicts are not changed."""
    ranked = sorted(items, key=lambda c: (-c["over_db"], -c["decay_db"], c["t_ms"]))
    kept: list[dict] = []
    for c in ranked:
        if all(abs(c["t_ms"] - k["t_ms"]) >= merge_ms for k in kept):
            kept.append(c)
    return sorted(kept, key=lambda c: c["t_ms"])


def analyse(hi, lo, *, piece: int, start_ms: float, stretch: float = 1.0) -> dict:
    """The sound candidates of one piece of envelope (two equally long sequences of ints 0..255; the rules are in the docstring of this file).

    Returns {"found", "message", "confidence", "confidence_reason", "candidates": [{"t_ms", "peak_ms", "over_db", "decay_db", "low_rise_db", "strength", "reason",
    "text"}] by time, "n_blocks", "block_ms", "piece", "covered": {"from_ms", "to_ms"}, "notes"}. The caller has checked the numbers (check_envelope)."""
    h, l = list(hi), list(lo)
    n = len(h)
    first = WARM_BLOCKS if piece > 0 else SETTLE_BLOCKS
    last = max(first, n - JUDGE_BLOCKS + 1)
    step = BLOCK_MS * stretch

    def at(i: int) -> float:
        return start_ms + step * i

    rows = []
    for onset, peak, over, decay, low_rise in _find(h, l, first, last):
        strength, reason = _strength(over, decay, low_rise)
        rows.append({"t_ms": round(at(onset), 3), "peak_ms": round(at(peak), 3), "over_db": over / STEPS_PER_DB, "decay_db": decay / STEPS_PER_DB,
                     "low_rise_db": low_rise / STEPS_PER_DB, "strength": strength, "reason": reason, "text": STAND_OUT_TEXT.format(over=f"{over / STEPS_PER_DB:g}")})
    kept = merge_candidates(rows)
    if len(kept) > MAX_CANDIDATES:
        kept = sorted(sorted(kept, key=lambda c: (-c["over_db"], -c["decay_db"], c["t_ms"]))[:MAX_CANDIDATES], key=lambda c: c["t_ms"])
    notes = [OFFSET_NOTE]
    if not kept:
        message, confidence, why = NO_CLAP, "none", NO_CLAP_REASON
    else:
        best = max(kept, key=lambda c: (c["strength"] == "clear", c["over_db"], c["decay_db"]))
        confidence, why = best["strength"], best["reason"]
        message = (f"{len(kept)} sounds that may be claps were found in this stretch." if len(kept) > 1 else "1 sound that may be a clap was found in this stretch.")
    return {"found": bool(kept), "message": message, "confidence": confidence, "confidence_reason": why, "candidates": kept, "n_blocks": n, "block_ms": step,
            "piece": piece, "covered": {"from_ms": round(at(first), 3), "to_ms": round(at(last), 3)}, "notes": notes}
