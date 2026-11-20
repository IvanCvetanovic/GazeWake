"""The baseline engine of the optional sound-estimate add-on: three numbers for every step of a sound file, with plain arithmetic and nothing else.
EXPERIMENTAL: written and checked on made-up sound only (tones, a buzz, seeded noise). Those checks can show that the code does what this text says; they cannot show that the
numbers are useful on a real recording (wind, traffic, passers-by, a microphone that moves). Nothing here may be quoted as accuracy on real recordings.

It follows the engine interface of gazewake/voice.py: an object with `name`, `label` and analyse(audio, request, progress) -> EngineResult, where `audio` is what
voice_wav.open_audio() gives (rate_hz, channels, frames, duration_s, blocks()) and `progress(fraction) -> bool` answers False when the job was stopped. Standard library only; no
file, no thread, no network; the only clock is the one handed in (for the estimate of the time left). Refusals of the LIMITS are made by check_audio(), before any sound is read; a caller
that wants their plain sentence (and not the general "stopped" one that voice.run_engine() gives for any error inside an engine) calls check_audio() itself first.

WHAT IS MEASURED. Frame i describes the step [i * hop, (i + 1) * hop) of the audio (hop = request.hop_s, 0.2 s by default; the last step may be shorter). The channels are
averaged to one first (voice_wav does that). Every value is an ESTIMATE:
  sound_level_est (dBFS)            the root-mean-square of the step (full scale = 1.0) in decibels, 20 * log10(rms). The mean of the step is taken out first, so a constant offset
                                    (DC) does not count as sound; this differs from the plain RMS only when there is an offset. Silence is -120, the smallest value; a signal beyond
                                    full scale (float files) is 0, the largest. The last step of a file can be short: one shorter than MIN_LEVEL_STEP_S (50 ms) has too few samples
                                    to measure (the mean taken out of a handful of samples eats the sound), so it repeats the level of the step before it and has no pitch.
  sound_above_background_est (0-1)  the level of the step minus its background, divided by ABOVE_SPAN_DB (30 dB) and cut to 0..1: 0 = at or below the background, 1 = 30 dB or more
                                    above it. The background is the QUIETEST step within +-BACKGROUND_HALF_WINDOW_S (30 s) of this step (a sliding minimum, no averaging, no model),
                                    but never lower than BACKGROUND_MIN_DB (-80 dBFS). Steps of DIGITAL SILENCE (exactly -120, a dropout or padding) say nothing about the room, so
                                    they are left out of the minimum while they are fewer than SILENCE_SHARE (a quarter) of the steps around; from a quarter up (a recording that
                                    is mostly muted, a short sound in silence) digital silence is the background and the floor is -80. Without that rule one dropout of 0.4 s would
                                    make every sound within 30 s read "far above" a background that is not there. The clamp at -80 alone does not do that: it only moves the
                                    saturation to ambient sound of about -50 dBFS. A sound that never stops is its own background and gets 0. It says nothing about WHAT the sound is.
  pitch_est (Hz)                    the repetition rate of the sound in the step, found by normalised autocorrelation: PITCH_MIN_HZ (75) to PITCH_MAX_HZ (400); the sound is first
                                    reduced to about 8 kHz by averaging neighbours (a weak filter: strong content above 4 kHz can fold back and disturb the result). Several windows
                                    of 40 ms are looked at in the step, every WINDOW_SPACING_S (80 ms); a window is "clear" when its best peak is at least VOICING_THRESHOLD (0.5);
                                    the step has a pitch only when more than half of its windows are clear (then the median of their values), otherwise it has NONE: the interface's
                                    "no value" (None), never 0 and never NaN. Steps quieter than PITCH_MIN_LEVEL_DB (-70 dBFS) are not looked at. Among the peaks the engine takes the
                                    FIRST one that is at least OCTAVE_RATIO (0.9) of the best, to avoid reporting a lower octave; a sound just above 400 Hz is reported as 400, a
                                    sound well above it an octave or more too low, one below 75 Hz not at all, and octave errors can still happen: this is a rough estimate, not a measurement.

STATED TOLERANCES (checked in tests/test_voice_engine.py on made-up sound; "code-path proof only"). One table, as numbers:
  LEVEL_TOL_DB = 0.1            a steady sine from -60 to 0 dBFS (16 bit or float) is within this many dB of 20 * log10(amplitude / sqrt(2))
  CLIP_TOL_DB = 0.01            a full-scale square wave is within this many dB of 0 dBFS
  PITCH_TOL_PERCENT = 0.5       a steady tone from 75 to 400 Hz, at -50 dBFS or louder, is within this many percent of its frequency (all rates from 8000 to 96000 Hz)
  BUZZ_PITCH_TOL_PERCENT = 1.0  a steady buzz (the tone and its harmonics, up to 20 of them) of 80 to 390 Hz is within this many percent of its main frequency
  EDGE_STEPS = 1                a burst of sound over a quiet background is seen in the steps it covers, give or take this many steps at each end
  ABOVE_TOL = 0.02              a sound a known number of dB above a steady background gets (dB / 30) within this
  NOISE_CLEAR_MAX_SHARE = 0.05  steady white noise has a pitch in at most this share of its steps
  SILENCE_SHARE = 0.25          digital silence is left out of the background while it is under this share of the steps around (exactly this share counts as background)
  MIN_LEVEL_STEP_S = 0.05       a last step shorter than this (fewer than 400 samples at 8000 Hz) repeats the level of the step before it; one of exactly this length is measured
  EIGHT_BIT_LEVEL_FROM_DB = -25 (dBFS) an 8-bit file keeps LEVEL_TOL_DB only for a steady sine of this level or louder. One 8-bit step is about -42 dBFS, so quieter sound is off by
                                about 0.2 dB at -33 dBFS and 0.4 dB at -43 dBFS, and a sine quieter than about -48 dBFS (under half a step) reads as digital silence (-120)
  No other tolerance exists: LEVEL_TOL_DB also holds for a recording shorter than a window (whole periods of a tone), for a last step of MIN_LEVEL_STEP_S or more and for the six
  decibels that averaging two channels takes off a tone that is in one channel only; PITCH_TOL_PERCENT also holds for the agreement with a different method (the YIN difference
  function at the full rate, in the tests) and for the 225 Hz that a 450 Hz tone is reported as; ABOVE_TOL also holds for the steps of seeded noise (rms 0.001, -60 dBFS) that
  are not part of a burst and, for noise that lasts longer than a few seconds, only up to about 0.05 (the quietest of 300 steps of noise is a little below the others).
  limits: MAX_AUDIO_S (5.5 h), the rate and channel limits and MAX_RATE_CHANNELS (192,000 values per second = 96 kHz stereo) are those of gazewake/voice.py, which refuses a file
  beyond them BEFORE any sound is decoded; analyse() asks again and then reads no block.

COST AND STOPPING. The work per second of sound is bounded, but it is pure Python. Measured once on the development PC with a loud made-up buzz (so that every step has a pitch to look
for, the worst case), reading and analysing took 52 to 210 seconds per hour of sound (16 kHz mono the least, 96 kHz stereo the most; Python 3.11 and 3.14); on another PC it may be
different. The longest legal recording (5.5 hours at the largest legal input) can therefore take about 20 minutes, which is why the job shows progress and can be stopped.
The estimate of the time left (eta_seconds(): time so far * (1 - fraction) / fraction) is available after ETA_MIN_BLOCKS blocks and is rough (quiet stretches go faster than loud
ones). progress() is asked before EVERY pitch window (and every step, and after every block), so a stop is seen within one window of 40 ms of sound: nothing more is computed after it.
"""
from __future__ import annotations

import math
import time
from array import array
from collections import deque
from itertools import accumulate
from operator import mul

from . import voice
from .voice import Cancelled, EngineRequest, EngineResult, VoiceError

NAME = "baseline"
LABEL = "Basic estimate of sound level, sound above the background and pitch (experimental, not validated on real recordings)"
VERSION = "1"
LICENCE = "MIT (own code, part of GazeWake)"
NOTE = "Plain arithmetic, no model. Checked on made-up sound only; it may be wrong on a real recording."

TRACK_LEVEL, TRACK_ABOVE, TRACK_PITCH = "sound_level_est", "sound_above_background_est", "pitch_est"

# ---- the numbers (see the table in the module text) ----
LEVEL_FLOOR_DB, LEVEL_CEIL_DB = -120.0, 0.0
ABOVE_SPAN_DB = 30.0
BACKGROUND_HALF_WINDOW_S = 30.0
BACKGROUND_MIN_DB = -80.0
SILENCE_SHARE = 0.25                                       # digital silence is left out of the background while it is less than this share of the steps around a step
MIN_LEVEL_STEP_S = 0.05                                    # a final step shorter than this has too few samples to measure (the mean taken out of it eats the sound): it repeats the level before it
PITCH_MIN_HZ, PITCH_MAX_HZ = 75.0, 400.0
PITCH_TARGET_RATE_HZ = 8000.0
WINDOW_S = 0.040
WINDOW_SPACING_S = 0.080
VOICING_THRESHOLD = 0.5
OCTAVE_RATIO = 0.9
PITCH_MIN_LEVEL_DB = -70.0
ETA_MIN_BLOCKS = 2
_SILENT_WINDOW_ENERGY = 1e-14                              # per sample: a window with less than this mean square (rms 1e-7, -140 dBFS) is silence

LEVEL_TOL_DB = 0.1
CLIP_TOL_DB = 0.01
PITCH_TOL_PERCENT = 0.5
BUZZ_PITCH_TOL_PERCENT = 1.0
EDGE_STEPS = 1
ABOVE_TOL = 0.02
NOISE_CLEAR_MAX_SHARE = 0.05
EIGHT_BIT_LEVEL_FROM_DB = -25.0                            # an 8-bit file keeps LEVEL_TOL_DB only for a steady sine of this level or louder (one 8-bit step is about -42 dBFS)


class Analysis:
    """The three series of one analysis as arrays of floats ('d'): level and above-background always finite; pitch NaN where there is none (arrays cannot hold None)."""
    __slots__ = ("level", "above", "pitch", "hop_ms")

    def __init__(self, level: array, above: array, pitch: array, hop_ms: int):
        self.level, self.above, self.pitch, self.hop_ms = level, above, pitch, hop_ms


def eta_seconds(elapsed_s: float, fraction: float):
    """The estimated time left: elapsed * (1 - fraction) / fraction; None when nothing is known (fraction not above 0, elapsed below 0, or either not a finite number)."""
    if not (isinstance(elapsed_s, (int, float)) and isinstance(fraction, (int, float))) or not math.isfinite(elapsed_s) or not math.isfinite(fraction):
        return None
    if fraction <= 0 or elapsed_s < 0:
        return None
    return elapsed_s * (1.0 - min(fraction, 1.0)) / fraction


def step_bound(i: int, rate_hz: int, hop_ms: int) -> int:
    """The first sample of step i: i * rate * hop / 1000 rounded half up, in whole numbers (so the steps keep their exact length on average, whatever the rate)."""
    return (2 * i * rate_hz * hop_ms + 1000) // 2000


def level_db(seg) -> float:
    """The level of one step in dBFS: the root-mean-square about the mean of the step, from -120 to 0. NaN or infinite sound counts as silence."""
    n = len(seg)
    if n == 0:
        return LEVEL_FLOOR_DB
    mean = sum(seg) / n
    var = sum(map(mul, seg, seg)) / n - mean * mean
    if not (var > 0.0) or not math.isfinite(var):
        return LEVEL_FLOOR_DB
    db = 10.0 * math.log10(var)
    return LEVEL_FLOOR_DB if db < LEVEL_FLOOR_DB else (LEVEL_CEIL_DB if db > LEVEL_CEIL_DB else db)


def background_floor(levels, half_steps: int) -> list:
    """For every step the background level: the lowest level among the steps from i - half_steps to i + half_steps (the ends of the file have fewer), a sliding minimum, cut below at
    BACKGROUND_MIN_DB. A step of digital silence (level at LEVEL_FLOOR_DB) says nothing about the background of the room, so it is left out of the minimum while it is a small part of the
    window (fewer than SILENCE_SHARE of its steps: a dropout, a stretch of padding); from SILENCE_SHARE up, or when the window holds nothing else, digital silence IS the background
    and the floor is BACKGROUND_MIN_DB (a recording that is mostly muted or gated, a short sound in silence)."""
    n = len(levels)
    silent_before = [0]                                    # silent_before[k]: how many of the steps 0 .. k-1 are digital silence
    for lv in levels:
        silent_before.append(silent_before[-1] + (1 if lv <= LEVEL_FLOOR_DB else 0))
    out = [0.0] * n
    window: deque = deque()                                # indices of the steps that are NOT digital silence, their levels rising from the front
    nxt = 0
    for i in range(n):
        hi = min(n - 1, i + half_steps)
        lo = max(0, i - half_steps)
        while nxt <= hi:
            if levels[nxt] > LEVEL_FLOOR_DB:
                while window and levels[window[-1]] >= levels[nxt]:
                    window.pop()
                window.append(nxt)
            nxt += 1
        while window and window[0] < lo:
            window.popleft()
        silent = silent_before[hi + 1] - silent_before[lo]
        if not window or silent >= SILENCE_SHARE * (hi - lo + 1):
            out[i] = BACKGROUND_MIN_DB
        else:
            out[i] = max(levels[window[0]], BACKGROUND_MIN_DB)
    return out


def above_background(levels, hop_ms: int) -> array:
    """The sound-above-background value of every step (0..1) from the levels (dBFS)."""
    half = max(1, round(BACKGROUND_HALF_WINDOW_S * 1000 / hop_ms))
    floor = background_floor(levels, half)
    return array("d", [min(1.0, max(0.0, (lv - fl) / ABOVE_SPAN_DB)) for lv, fl in zip(levels, floor)])


def window_pitch(x, fd: float):
    """The pitch in Hz of one window `x` (an array('d') of samples at the rate fd), or None when no clear period is found. Normalised autocorrelation
    r(t) = sum x[n] x[n+t] / sqrt(sum of x[n]^2 over the first part * sum of x[n]^2 over the last part), for the lags of PITCH_MAX_HZ to PITCH_MIN_HZ; the first peak that reaches
    OCTAVE_RATIO of the best one is taken, it must reach VOICING_THRESHOLD, and its place is refined with a parabola through three points."""
    n = len(x)
    m = sum(x) / n
    xc = array("d", [v - m for v in x])
    cum = [0.0]
    cum.extend(accumulate(map(mul, xc, xc)))
    if cum[n] < _SILENT_WINDOW_ENERGY * n:
        return None
    t_min = max(2, int(fd / PITCH_MAX_HZ))
    t_max = int(math.ceil(fd / PITCH_MIN_HZ))
    if n - (t_max + 1) < 8:
        return None
    view = memoryview(xc)
    r = {}
    for t in range(t_min - 1, t_max + 2):
        e1 = cum[n - t]
        e2 = cum[n] - cum[t]
        denom = math.sqrt(e1 * e2) if e1 > 0.0 and e2 > 0.0 else 0.0
        r[t] = (sum(map(mul, view[:n - t], view[t:])) / denom) if denom > 0.0 else 0.0
    view.release()
    peaks = [t for t in range(t_min, t_max + 1) if r[t] > r[t - 1] and r[t] >= r[t + 1]]
    if not peaks:
        return None
    best = max(r[t] for t in peaks)
    if best < VOICING_THRESHOLD:                           # no clear period (this includes every peak being negative: there OCTAVE_RATIO * best is larger than best and no peak could be chosen)
        return None
    chosen = next(t for t in peaks if r[t] >= OCTAVE_RATIO * best)
    if r[chosen] < VOICING_THRESHOLD:                      # the first peak near the best one can itself be a little below the threshold
        return None
    a, b, c = r[chosen - 1], r[chosen], r[chosen + 1]
    den = a - 2.0 * b + c
    shift = 0.5 * (a - c) / den if den < 0.0 else 0.0
    freq = fd / (chosen + max(-1.0, min(1.0, shift)))
    return min(PITCH_MAX_HZ, max(PITCH_MIN_HZ, freq))


def step_pitch(seg, rate_hz: int, hop_ms: int, before_window) -> float:
    """The pitch of one step (Hz) or NaN. `before_window()` is called before every window of the step; it raises (Cancelled) to stop, and nothing more is computed then."""
    d = max(1, int(rate_hz / PITCH_TARGET_RATE_HZ + 0.5))
    fd = rate_hz / d
    n_win = int(round(WINDOW_S * fd))                       # samples of a window after the reduction
    raw_len = n_win * d
    count = int((hop_ms / 1000.0 - WINDOW_S) / WINDOW_SPACING_S + 1e-9) + 1
    if len(seg) < raw_len:
        return math.nan
    found = []
    for k in range(count):
        before_window()
        start = min(int(round(k * WINDOW_SPACING_S * rate_hz)), len(seg) - raw_len)
        raw = seg[start:start + raw_len]
        x = raw if d == 1 else array("d", map(sum, zip(*[raw[j::d] for j in range(d)])))
        f = window_pitch(x, fd)
        if f is not None:
            found.append(f)
    if len(found) < count // 2 + 1:
        return math.nan
    found.sort()
    mid = len(found) // 2
    return found[mid] if len(found) % 2 else 0.5 * (found[mid - 1] + found[mid])


def analyse_blocks(blocks, rate_hz: int, total_frames: int, hop_ms: int, n_frames: int, *, progress=None, clock=time.monotonic, on_eta=None) -> Analysis:
    """The three series from mono blocks (iterables of floats in -1..1) of a recording of `total_frames` samples at `rate_hz`, in `n_frames` steps of `hop_ms` milliseconds.
    `progress(fraction) -> bool` (False = stop: raises Cancelled) is called before every step, before every pitch window and after every block; the fraction is the share of the
    recording that finished steps cover. `clock()` gives seconds; `on_eta(seconds)` is called with the estimate of the time left after every block from the ETA_MIN_BLOCKS-th on.
    Raises VoiceError('file_unreadable') when the blocks end before the recording does."""
    if total_frames <= 0 or n_frames <= 0:
        raise VoiceError("audio_empty")
    if progress is None:
        progress = lambda fraction: True                    # noqa: E731
    levels = array("d", [LEVEL_FLOOR_DB]) * n_frames
    pitch = array("d", [math.nan]) * n_frames
    min_level_samples = int(round(MIN_LEVEL_STEP_S * rate_hz))
    buf = array("d")
    base = 0                                                # the sample that buf[0] is
    fed = 0
    done = 0
    blocks_done = 0
    fraction = 0.0
    started = clock()

    def check():
        if not progress(fraction):
            raise Cancelled()

    source = iter(blocks)
    try:
        check()
        for block in source:
            buf.extend(block)
            fed += len(block)
            while done < n_frames:
                a = step_bound(done, rate_hz, hop_ms)
                b = total_frames if done + 1 >= n_frames else min(total_frames, step_bound(done + 1, rate_hz, hop_ms))
                if b > fed:
                    break
                check()
                seg = buf[a - base:b - base] if b > a else array("d")
                if done and (len(seg) == 0 or (done + 1 >= n_frames and len(seg) < min_level_samples)):
                    levels[done] = levels[done - 1]                 # nothing there, or a last step too short to measure (it has no pitch either)
                elif len(seg):
                    levels[done] = lv = level_db(seg)
                    if lv >= PITCH_MIN_LEVEL_DB:
                        pitch[done] = step_pitch(seg, rate_hz, hop_ms, check)
                done += 1
                fraction = min(1.0, b / total_frames)
            blocks_done += 1
            if done < n_frames:
                drop = step_bound(done, rate_hz, hop_ms) - base
                if drop > 0:
                    del buf[:drop]
                    base += drop
            check()
            if blocks_done >= ETA_MIN_BLOCKS and on_eta is not None:
                eta = eta_seconds(clock() - started, fraction)
                if eta is not None:
                    on_eta(eta)
            if done >= n_frames:
                break
    finally:
        close = getattr(source, "close", None)
        if close is not None:
            close()
    if done < n_frames:
        raise VoiceError("file_unreadable")
    fraction = 1.0
    check()
    return Analysis(levels, above_background(levels, hop_ms), pitch, hop_ms)


def check_audio(audio) -> None:
    """Refuse, before any sound is read, what the limits of gazewake/voice.py refuse: the length (MAX_AUDIO_S), the rate, the channels and their product. Raises VoiceError."""
    voice.check_duration(audio.duration_s)
    voice.check_format(int(audio.rate_hz), int(getattr(audio, "channels", 1)))


class BaselineEngine:
    """The engine object: name, label, version, licence, note, available() and analyse(audio, request, progress). One instance may serve every job; it keeps nothing between
    jobs but `eta_s`, the latest estimate of the seconds left (None until it exists, reset at the start of each analysis). `clock` and `on_eta` are for tests and for the job."""
    name = NAME
    label = LABEL
    version = VERSION
    licence = LICENCE
    note = NOTE

    def __init__(self, *, clock=time.monotonic, on_eta=None):
        self._clock = clock
        self._on_eta = on_eta
        self.eta_s = None

    def available(self):
        """None: this engine needs nothing that could be missing (otherwise a plain sentence saying why not)."""
        return None

    def _eta(self, seconds: float) -> None:
        self.eta_s = seconds
        if self._on_eta is not None:
            self._on_eta(seconds)

    def analyse(self, audio, request: EngineRequest, progress) -> EngineResult:
        self.eta_s = None
        check_audio(audio)
        hop_ms = voice.hop_to_ms(request.hop_s)
        rate = int(audio.rate_hz)
        total = int(getattr(audio, "frames", None) or round(request.duration_s * rate))
        analysis = analyse_blocks(audio.blocks(), rate, total, hop_ms, request.n_frames, progress=progress, clock=self._clock, on_eta=self._eta)
        return EngineResult(request.hop_s, {TRACK_LEVEL: [float(v) for v in analysis.level], TRACK_ABOVE: [float(v) for v in analysis.above],
                                           TRACK_PITCH: [None if v != v else float(v) for v in analysis.pitch]})
