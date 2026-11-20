"""Tests of gazewake/voice.py (the pure core of the Voice add-on, planned release 0.12.0): the limits, the closed numeric engine interface and its validator, the operator confirmation
(the gate), the fingerprint of a file, the file of numbers for the importer, the wording and the source guard. Synthetic data only (tones, scripted numbers, seeded noise); no real
sound, no server, no real clock, no sleep; no absolute timing anywhere.
Expectations are written out by hand (the arithmetic is in a comment) or come from the independent oracles of tests/voice_oracle.py, which imports nothing from gazewake: the blocks of the
fingerprint worked out with exact fractions, the decimals of the file worked out with `decimal`, the level of a tone by its closed form. The importer's own code (signals.parse_signals)
judges the file of numbers. The central checks are also run on MUTATED copies of the module source (class Mutations): each must fail on its mutant.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_voice.py
"""
import array
import ast
import hashlib
import io
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import traceback
import types
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import check_staged  # noqa: E402
import contract  # noqa: E402
import voice_oracle as O  # noqa: E402
from gazewake import signals  # noqa: E402
from gazewake import voice as V  # noqa: E402

SOURCE = (ROOT / "gazewake" / "voice.py").read_text(encoding="utf-8")
KEY, PLACE = "CANARY-KEY-0001", "D:/CANARY-PLACE/walk.wav"
START_NS = 1_700_000_000_000_000_000                           # synthetic-ok: a made-up start of a recording
SPEC = O.SPEC

# every sentence of the module, pinned word for word: a message that is changed (or turned round) must be changed here on purpose
PINNED_SENTENCES = {
    "not_confirmed": 'Please confirm first that the person in the recording has agreed. Until you do, GazeWake analyses none of the sound.',
    "file_changed": 'The file is not the one that was confirmed (it was replaced or changed). Please look at the file again and confirm again.',
    "confirmation_withdrawn": 'The confirmation was withdrawn before the analysis started. Nothing was analysed. Please confirm again.',
    "confirmation_version": 'The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again.',
    "path_changed": 'The place of the file changed before the analysis started. Nothing was analysed. Please confirm again.',
    "permit_used": 'This analysis was started before. Please ask for a new one.',
    "request_invalid": 'That request is not valid.',
    "several_recordings": 'Several recordings are stored in the same folder, so GazeWake cannot tell which one the audio file belongs to. Nothing was read. Put each recording in a folder of its own.',
    "audio_too_long": 'The audio file is longer than 5.5 hours, which is more than GazeWake analyses. Nothing was read.',
    "audio_empty": 'The audio file holds no sound to analyse.',
    "rate_invalid": 'The sample rate of the audio file is outside what GazeWake reads (8,000 to 192,000 per second).',
    "channels_invalid": 'The audio file has a number of channels that GazeWake does not read (1 to 8).',
    "work_too_big": 'The audio file is too heavy to analyse on this PC (too many values per second). Save it again with a lower sample rate or with fewer channels.',
    "file_invalid": 'The audio file is empty or is not a kind of file that GazeWake knows.',
    "file_unreadable": 'The audio file could not be read. It may be open in another program, or it changed while it was read.',
    "engine_invalid": 'The analysis engine is not usable.',
    "engine_failed": 'The analysis stopped before it was finished. Nothing was kept.',
    "cancelled": 'The analysis was stopped. Nothing was kept.',
    "result_type": 'The analysis returned something that GazeWake does not accept. Nothing was kept.',
    "text_rejected": 'The analysis returned text. GazeWake accepts numbers only, so nothing was kept.',
    "values_not_numbers": 'The analysis returned values that are not numbers. Nothing was kept.',
    "ids_unknown": 'The analysis returned a series that GazeWake does not know. Nothing was kept.',
    "ids_missing": 'The analysis did not return all three series. Nothing was kept.',
    "hop_invalid": 'The analysis gave a step length that is not a whole number of milliseconds. Nothing was kept.',
    "hop_too_small": 'The analysis used steps shorter than 0.1 seconds, which GazeWake does not accept. Nothing was kept.',
    "hop_too_large": 'The analysis used steps longer than 1 second, which GazeWake does not accept. Nothing was kept.',
    "hop_mismatch": 'The analysis used another step length than the one it was asked for. Nothing was kept.',
    "too_many_frames": 'The analysis returned more values than GazeWake accepts. Nothing was kept.',
    "length_mismatch": 'The analysis returned a different number of values than it was asked for. Nothing was kept.',
    "not_finite": 'The analysis returned a value that is not a finite number. Nothing was kept.',
    "out_of_range": 'The analysis returned a value outside the possible range. Nothing was kept.',
    "offset_invalid": 'The offset must be a number of seconds, at most 24 hours before or after the start of the recording.',
    "time_invalid": 'The times of the numbers would fall outside the years that GazeWake can handle.',
}
PINNED_STATUS = {"not_confirmed": 412, "file_changed": 409, "confirmation_withdrawn": 409, "confirmation_version": 409, "path_changed": 409, "permit_used": 409, "request_invalid": 400,
                 "several_recordings": 409, "audio_too_long": 413, "audio_empty": 400, "rate_invalid": 400, "channels_invalid": 400, "work_too_big": 413, "file_invalid": 400,
                 "file_unreadable": 400, "engine_invalid": 409, "engine_failed": 409, "cancelled": 409, "result_type": 409, "text_rejected": 409, "values_not_numbers": 409,
                 "ids_unknown": 409, "ids_missing": 409, "hop_invalid": 409, "hop_too_small": 409, "hop_too_large": 409, "hop_mismatch": 409, "too_many_frames": 409,
                 "length_mismatch": 409, "not_finite": 409, "out_of_range": 409, "offset_invalid": 400, "time_invalid": 400}
# the SHA-256 of the confirmation text of each version: the words of a confirmation may not change without a new version (and a new line here)
CONFIRMATION_HISTORY = {1: "acb50ac30c185a1e682ffc34509aa77b3efb7d610b25e088a22b1726878135ed"}


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers (every one takes the module M, so that the central checks can run on a mutated copy)
# ---------------------------------------------------------------------------------------------------------------------------------
def fp(M, n=1, size=1000, mtime=5):
    return M.Fingerprint(size, mtime, "%064x" % n)


def refused(M, code, fn, *args, **kwargs):
    """Call fn and demand the refusal `code` with its fixed sentence and status; returns the exception."""
    try:
        fn(*args, **kwargs)
    except M.VoiceError as e:
        assert e.code == code, f"refused with {e.code!r} instead of {code!r}"
        assert str(e) == M.SENTENCES[code] and e.status == M.STATUS_OF_CODE[code], code
        return e
    raise AssertionError(f"not refused with {code!r}")


def live_permit(M, gate=None, key=KEY, f=None, place=PLACE):
    """(gate, permit): a confirmation, an authorisation and a start, with nothing replaced in between."""
    gate = gate or M.Gate()
    f = f or fp(M)
    gate.confirm(key, f, M.CONFIRMATION_VERSION)
    permit = gate.authorize(key, f, place)
    gate.start(permit, f, place)
    return gate, permit


def run_guarded(fn, seconds=60, on_timeout=None):
    """Run fn in a thread and wait for it with a hang guard (no timing is judged: only 'it came back'). Returns (result, exception). When it did not come back, `on_timeout()` is called
    (it lets the thread go, so that a faulty copy that deadlocks leaves no thread behind) before the failure is raised."""
    box = {}

    def target():
        try:
            box["r"] = fn()
        except BaseException as e:                                       # noqa: BLE001
            box["e"] = e
    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        if on_timeout is not None:
            on_timeout()
            t.join(30)
        raise AssertionError("the call did not come back (a deadlock?)")
    return box.get("r"), box.get("e")


def validated(M, seconds, hop=0.2, tracks=None):
    """A ValidatedResult of the scripted numbers (or of `tracks`) for `seconds` of audio at step `hop`."""
    req = M.make_request(seconds, hop)
    level, above, pitch = O.scripted_values(req.n_frames)
    tracks = tracks or {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch}
    return M.validate_result(req, M.EngineResult(req.hop_s, tracks))


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_limits(M):
    assert M.MAX_AUDIO_S == SPEC["max_audio_s"] == SPEC["max_audio_s_number"] == 19800.0
    assert M.MAX_FRAMES == SPEC["max_frames"] and (M.MIN_HOP_MS, M.MAX_HOP_MS, M.DEFAULT_HOP_MS) == SPEC["hop_ms"]
    assert (M.MIN_HOP_S, M.MAX_HOP_S, M.DEFAULT_HOP_S) == (0.1, 1.0, 0.2)
    assert (M.MIN_RATE_HZ, M.MAX_RATE_HZ, M.MAX_CHANNELS, M.MAX_RATE_CHANNELS) == (*SPEC["rate_hz"], SPEC["max_channels"], SPEC["max_rate_times_channels"])
    assert M.MAX_OFFSET_S == SPEC["max_offset_s"]
    # the duration: exactly 5.5 hours is fine, one microsecond more is not; refused before anything is decoded
    for ok in (19800, 19800.0, 19799.999999, 1e-9, 1, 3600):
        assert M.check_duration(ok) == float(ok)
    for value, code in ((19800.000001, "audio_too_long"), (19801, "audio_too_long"), (10 ** 400, "audio_too_long"), (float("inf"), "audio_too_long"), (0, "audio_empty"),
                        (0.0, "audio_empty"), (-1, "audio_empty"), (-1e-9, "audio_empty"), (float("-inf"), "audio_empty"), (float("nan"), "request_invalid"),
                        (True, "request_invalid"), ("5", "request_invalid"), (None, "request_invalid"), ([5], "request_invalid")):
        refused(M, code, M.check_duration, value)
    # rate x channels, both sides of every limit
    lo, hi = SPEC["rate_hz"]
    for rate, ch in ((lo, 1), (hi, 1), (96000, 2), (48000, 4), (24000, 8), (44100, 2), (lo, 8), (16000, 1)):
        M.check_format(rate, ch)
    for (rate, ch), code in (((lo - 1, 1), "rate_invalid"), ((hi + 1, 1), "rate_invalid"), ((3, 1), "rate_invalid"), ((0, 1), "rate_invalid"), ((-8000, 1), "rate_invalid"),
                             ((48000, 0), "channels_invalid"), ((48000, 9), "channels_invalid"), ((48000, -1), "channels_invalid"), ((96001, 2), "work_too_big"),
                             ((48001, 4), "work_too_big"), ((24001, 8), "work_too_big"), ((192000, 2), "work_too_big"), ((48000.0, 2), "request_invalid"), ((True, 1), "request_invalid"),
                             (("48000", 1), "request_invalid"), ((48000, None), "request_invalid")):
        refused(M, code, M.check_format, rate, ch)
    # the step: 0.1 s to 1 s in whole milliseconds, both ends allowed
    for hop, ms in ((0.1, 100), (0.2, 200), (1.0, 1000), (1, 1000), (0.15, 150), (0.123, 123), (0.5, 500), (0.7, 700), (0.3, 300)):
        assert M.hop_to_ms(hop) == ms, hop
    for hop, code in ((0.0999999, "hop_too_small"), (0.0999, "hop_too_small"), (0.01, "hop_too_small"), (0.0, "hop_too_small"), (-1, "hop_too_small"), (float("-inf"), "hop_too_small"),
                      (1.0000001, "hop_too_large"), (1.5, "hop_too_large"), (5, "hop_too_large"), (float("inf"), "hop_too_large"), (10 ** 400, "hop_too_large"),
                      (0.1234, "hop_invalid"), (0.1000001, "hop_invalid"), (float("nan"), "hop_invalid"), ("0.2", "hop_invalid"), (None, "hop_invalid"), (True, "hop_invalid")):
        refused(M, code, M.hop_to_ms, hop)
    # frames: the last may be partial; a duration that is a whole number of steps gets no extra frame
    for duration, hop, n in ((10.0, 0.2, 50), (10.001, 0.2, 51), (10.0000001, 0.2, 51), (10.00000000005, 0.2, 50), (0.0001, 0.2, 1), (0.2, 0.2, 1), (0.2000001, 0.2, 2),
                             (19800, 0.1, 198000), (19800, 0.2, 99000), (19800, 1.0, 19800), (0.6, 0.2, 3), (1.0, 0.3, 4), (60, 0.1, 600), (59.95, 0.1, 600)):
        assert M.frame_count(duration, hop) == n, (duration, hop)
    assert M.frame_count(19800, 0.1) <= M.MAX_FRAMES
    refused(M, "audio_too_long", M.frame_count, 19800.000001, 0.1)
    refused(M, "hop_too_small", M.frame_count, 10, 0.01)
    req = M.make_request(10.0)
    assert req == M.EngineRequest(10.0, 0.2, 50, M.TRACK_IDS) and M.make_request(19800, 0.1).n_frames == 198000
    refused(M, "audio_too_long", M.make_request, 19800.01)
    lim = M.limits()
    assert lim["max_audio_s"] == 19800.0 and lim["max_frames"] == 200000 and lim["hop_ms"] == {"min": 100, "max": 1000, "default": 200}


def chk_validator_accepts(M):
    req = M.make_request(2.0, 0.2)                                       # 10 frames
    level, above, pitch = O.scripted_values(10)
    res = M.validate_result(req, M.EngineResult(0.2, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch}))
    assert (res.hop_s, res.n_frames, res.duration_s) == (0.2, 10, 2.0)
    assert tuple(res.tracks) == O.ORACLE_IDS and res.tracks["sound_level_est"] == tuple(level) and res.tracks["sound_above_background_est"] == tuple(above)
    assert res.tracks["pitch_est"] == tuple(pitch) and res.tracks["pitch_est"][0] is None and res.tracks["pitch_est"][1] == 110.0
    assert all(type(x) is float or x is None for t in res.tracks.values() for x in t)
    try:
        res.tracks["pitch_est"] = ()
    except TypeError:
        pass
    else:
        raise AssertionError("the result must be read-only")
    # any order of the series, tuples, arrays of 'd' and 'f', whole numbers, -0.0, a hop that is a whole number of milliseconds written another way
    reordered = M.validate_result(req, M.EngineResult(200 / 1000, {"pitch_est": tuple(pitch), "sound_above_background_est": array.array("d", above), "sound_level_est": array.array("f", [-60.0] * 10)}))
    assert tuple(reordered.tracks) == O.ORACLE_IDS and reordered.tracks["sound_level_est"] == (-60.0,) * 10
    ints = M.validate_result(req, M.EngineResult(0.2, {"sound_level_est": [-60] * 10, "sound_above_background_est": [0, 1] * 5, "pitch_est": [100] * 10}))
    assert ints.tracks["sound_above_background_est"] == (0.0, 1.0) * 5 and all(type(x) is float for x in ints.tracks["pitch_est"])
    neg = M.validate_result(req, M.EngineResult(0.2, {"sound_level_est": [-0.0] * 10, "sound_above_background_est": [-0.0] * 10, "pitch_est": [None] * 10}))
    assert all(math.copysign(1.0, x) == 1.0 for x in neg.tracks["sound_level_est"] + neg.tracks["sound_above_background_est"])
    assert neg.tracks["pitch_est"] == (None,) * 10                       # a series with no number at all is valid here (the file then loses a column; see the importer test)
    # the ends of every range are inside, a hair beyond is not
    (lo_l, hi_l), (lo_a, hi_a), (lo_p, hi_p) = SPEC["level_dbfs"], SPEC["above_background"], SPEC["pitch_hz"]

    def one(level_v=-60.0, above_v=0.5, pitch_v=150.0):
        return M.EngineResult(0.2, {"sound_level_est": [level_v] * 10, "sound_above_background_est": [above_v] * 10, "pitch_est": [pitch_v] * 10})
    for kwargs in ({"level_v": lo_l}, {"level_v": hi_l}, {"above_v": lo_a}, {"above_v": hi_a}, {"pitch_v": lo_p}, {"pitch_v": hi_p}, {"level_v": 0}, {"above_v": 1}, {"pitch_v": 1000}):
        M.validate_result(req, one(**kwargs))
    for kwargs in ({"level_v": lo_l - 1e-7}, {"level_v": hi_l + 1e-7}, {"above_v": lo_a - 1e-9}, {"above_v": hi_a + 1e-9}, {"pitch_v": lo_p - 1e-7}, {"pitch_v": hi_p + 1e-7},
                   {"level_v": 1}, {"above_v": 2}, {"pitch_v": 0}, {"pitch_v": 10 ** 400}, {"level_v": -(10 ** 400)}):
        refused(M, "out_of_range", M.validate_result, req, one(**kwargs))
    one_frame = M.make_request(0.05, 0.2)
    assert M.validate_result(one_frame, M.EngineResult(0.2, {i: [None] for i in M.TRACK_IDS})).n_frames == 1


def chk_validator_codes(M):
    """Every failing engine is refused through run_engine with its code, its fixed sentence and nothing of what it said."""
    for kind, code in O.FAILURE_CODES.items():
        gate, permit = live_permit(M)
        engine = O.failing_engine(kind, M)
        try:
            M.run_engine(engine, None, M.make_request(10.0), permit)
        except M.VoiceError as e:
            assert e.code == code, f"{kind}: {e.code} instead of {code}"
            assert str(e) == M.SENTENCES[code] and e.status == M.STATUS_OF_CODE[code] and e.args == (M.SENTENCES[code],), kind
            own = str(e) + repr(e) + repr(e.args)
            shown = own + "".join(traceback.format_exception(e))
            assert O.CANARY_TEXT not in shown and "walk.wav" not in shown and "Users" not in own, f"{kind}: something of the engine reached the error"
            assert e.__cause__ is None and e.__context__ is None, f"{kind}: the engine's exception is still attached"
        else:
            raise AssertionError(f"{kind}: not refused")
        assert engine.calls == 1, kind
    # the order of the judgement: the first fault in the order of the module text wins
    req = M.make_request(10.0)
    level, above, pitch = O.scripted_values(50)
    good = {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch}

    def code_of(result):
        try:
            M.validate_result(req, result)
        except M.VoiceError as e:
            return e.code
        return None
    flood = [-60.0] * (M.MAX_FRAMES + 1)
    assert code_of(M.EngineResult(0.2, {**good, "pitch_est": ["x"] * (M.MAX_FRAMES + 1)})) == "too_many_frames"          # the cap before any cell is looked at
    assert code_of(M.EngineResult(0.2, {**good, "sound_level_est": flood})) == "too_many_frames"
    assert code_of(M.EngineResult(0.2, {**good, "sound_level_est": [-60.0] * M.MAX_FRAMES})) == "length_mismatch"        # exactly the cap is only a wrong length
    assert code_of(M.EngineResult(0.01, {"nope": [1.0]})) == "hop_too_small"                                             # the step before the ids
    assert code_of(M.EngineResult(0.2, {"nope": "text"})) == "ids_unknown"                                              # the ids before the containers
    assert code_of(M.EngineResult(0.2, {**good, "pitch_est": "text", "sound_level_est": {1: 2}})) == "text_rejected"     # text before 'not numbers' (containers)
    assert code_of(M.EngineResult(0.2, {**good, "sound_level_est": level[:-1], "pitch_est": [float("nan")] * 50})) == "length_mismatch"      # lengths before cells
    assert code_of(M.EngineResult(0.2, {**good, "sound_level_est": [True] * 50, "pitch_est": ["x"] * 50})) == "text_rejected"                # text cell before other cells
    assert code_of(M.EngineResult(0.2, {**good, "sound_level_est": [True] * 50, "pitch_est": [float("nan")] * 50})) == "values_not_numbers"  # cells before 'finite'
    assert code_of(M.EngineResult(0.2, {**good, "sound_level_est": [float("nan")] * 50, "pitch_est": [5000.0] * 50})) == "not_finite"          # 'finite' before ranges
    assert code_of(M.EngineResult(0.2, good)) is None
    assert code_of(M.EngineResult(0.2, {**good, "sound_above_background_est": above[:-1] + [None]})) is None                  # a missing value is not a fault
    # not an EngineResult at all, hop of another kind
    for bad in (None, {"hop_s": 0.2, "tracks": good}, (0.2, good), "text", 5, [0.2, good]):
        assert code_of(bad) == "result_type", bad
    for hop in ("0.2", None, float("nan"), True, 0.1234):
        assert code_of(M.EngineResult(hop, good)) == "hop_invalid", hop
    assert code_of(M.EngineResult(0.3, good)) == "hop_mismatch" and code_of(M.EngineResult(200 / 1000, good)) is None and code_of(M.EngineResult(0.2000000001, good)) is None


def chk_gate_flow(M):
    """The gate as the route will use it: confirm, authorise at the request, start at the job. Every refusal leaves the engine and the decoder at zero calls."""
    world = {"engines": [], "audios": []}

    def totals():
        return sum(e.calls for e in world["engines"]), sum(a.decodes for a in world["audios"])

    def attempt(gate, key, f_request, f_start, place_request=PLACE, place_start=PLACE):
        engine, audio = O.FakeEngine(M), O.FakeAudio(10.0, module=M)
        world["engines"].append(engine)
        world["audios"].append(audio)
        permit = gate.authorize(key, f_request, place_request)
        gate.start(permit, f_start, place_start)
        audio.permit = permit
        try:
            return M.run_engine(engine, audio, M.make_request(10.0), permit)
        finally:
            gate.end(permit)

    events = []
    gate = M.Gate(hook=events.append)
    f1, f2 = fp(M, 1), fp(M, 2)
    # nothing confirmed: the analysis is refused before anything happens
    refused(M, "not_confirmed", gate.authorize, KEY, f1, PLACE)
    refused(M, "not_confirmed", attempt, gate, KEY, f1, f1)
    assert totals() == (0, 0) and gate.state(KEY, f1) == "none"
    # a wrong version of the text, a wrong mark: nothing is kept
    for version in (0, 2, -1, True, "1", None, 1.0):
        refused(M, "confirmation_version", gate.confirm, KEY, f1, version)
    refused(M, "file_changed", gate.confirm, KEY, f1, M.CONFIRMATION_VERSION, "0" * 12)
    assert gate.state(KEY, f1) == "none" and totals() == (0, 0)
    for bad_key in ("", 5, None, "x" * 101, b"k"):
        refused(M, "request_invalid", gate.confirm, bad_key, f1, M.CONFIRMATION_VERSION)
    gate.confirm("k" * 100, f1, M.CONFIRMATION_VERSION)                  # a key of the longest length is fine
    refused(M, "request_invalid", gate.confirm, KEY, "not a fingerprint", M.CONFIRMATION_VERSION)
    gate.confirm(KEY, f1, M.CONFIRMATION_VERSION, f1.mark())             # the page saw this very file
    assert gate.state(KEY, f1) == "given" and gate.state(KEY, f2) == "changed" and gate.state(KEY, None) == "changed" and gate.state("other-key", f1) == "none"
    # the confirmed file: the analysis runs, through the gate, decoding sound only now
    out = attempt(gate, KEY, f1, f1)
    assert totals() == (1, 4) and out.tracks["sound_level_est"] == tuple(O.scripted_values(50)[0])
    # a replaced file at the request; a file swapped between the request and the start (size, time or content alone each count)
    before = totals()
    refused(M, "file_changed", attempt, gate, KEY, f2, f2)
    for swapped in (fp(M, 1, size=1001), fp(M, 1, mtime=6), fp(M, 3)):
        refused(M, "file_changed", attempt, gate, KEY, f1, swapped)
    # the place: another real path is refused; the same one in another spelling is not
    refused(M, "path_changed", attempt, gate, KEY, f1, f1, PLACE, "D:/ELSEWHERE/walk.wav")
    assert totals() == before, "a refused analysis decoded sound or called an engine"
    attempt(gate, KEY, f1, f1, PLACE, "d:\\canary-place\\WALK.WAV")
    # a revoke between the request and the start, and after it
    permit = gate.authorize(KEY, f1, PLACE)
    assert gate.revoke(KEY) is True and gate.revoke(KEY) is False
    refused(M, "confirmation_withdrawn", gate.start, permit, f1, PLACE)
    refused(M, "not_confirmed", gate.authorize, KEY, f1, PLACE)
    assert gate.state(KEY, f1) == "none"
    # a new confirmation for ANOTHER file ends the permits of the old one, and the old file needs a new confirmation
    gate.confirm(KEY, f1, M.CONFIRMATION_VERSION)
    permit = gate.authorize(KEY, f1, PLACE)
    gate.confirm(KEY, f2, M.CONFIRMATION_VERSION)
    refused(M, "confirmation_withdrawn", gate.start, permit, f1, PLACE)
    refused(M, "file_changed", attempt, gate, KEY, f1, f1)
    attempt(gate, KEY, f2, f2)
    # the same confirmation again changes nothing, not even a permit that runs
    gate2, running = live_permit(M)
    gate2.confirm(KEY, fp(M), M.CONFIRMATION_VERSION)
    assert running.live() is True
    # one recording's confirmation does not serve another; a permit is for one job
    refused(M, "not_confirmed", gate2.authorize, "OTHER-KEY", fp(M), PLACE)
    refused(M, "permit_used", gate2.start, running, fp(M), PLACE)
    gate2.end(running)
    assert running.live() is False
    refused(M, "permit_used", gate2.start, running, fp(M), PLACE)
    p2 = gate2.authorize(KEY, fp(M), PLACE)
    gate2.end(p2)
    refused(M, "permit_used", gate2.start, p2, fp(M), PLACE)
    # foreign or broken arguments
    p3 = gate2.authorize(KEY, fp(M), PLACE)
    for args in ((None, fp(M), PLACE), (p3, "x", PLACE), (object(), fp(M), PLACE)):
        refused(M, "request_invalid", gate2.start, *args)
    refused(M, "request_invalid", M.Gate().start, p3, fp(M), PLACE)      # a permit of another gate
    for args in ((KEY, "x", PLACE), (KEY, fp(M), ""), (KEY, fp(M), None), (5, fp(M), PLACE)):
        refused(M, "request_invalid", gate2.authorize, *args)
    # what the hook saw, in order, and what was counted
    assert events[:2] == ["refused", "refused"] and events.count("confirm") >= 3 and "start" in events and "end" in events and "revoke" in events
    counts = gate.counts()
    assert counts["refused"] == events.count("refused") and counts["start"] == events.count("start") and counts["authorize"] == events.count("authorize")
    assert counts["confirm"] == events.count("confirm") and counts["revoke"] == events.count("revoke") and counts["end"] == events.count("end")


def chk_gate_live(M):
    gate = M.Gate()
    f = fp(M)
    gate.confirm(KEY, f, M.CONFIRMATION_VERSION)
    permit = gate.authorize(KEY, f, PLACE)
    assert permit.live() is False and repr(permit) == "<Permit>"
    refused(M, "not_confirmed", M.require, permit)                       # authorised but not started: no decoding yet
    gate.start(permit, f, PLACE)
    assert permit.live() is True
    M.require(permit)
    gate.revoke(KEY)                                                     # the operator withdraws while the job runs
    assert permit.live() is False
    refused(M, "not_confirmed", M.require, permit)
    for nothing in (None, object(), "permit", 5):
        refused(M, "not_confirmed", M.require, nothing)
    # ended, replaced, cleared
    gate, permit = live_permit(M)
    gate.end(permit)
    gate.end(permit)
    assert permit.live() is False
    gate, permit = live_permit(M)
    gate.confirm(KEY, fp(M, 2), M.CONFIRMATION_VERSION)
    assert permit.live() is False
    gate, permit = live_permit(M)
    gate.clear()
    assert permit.live() is False and gate.state(KEY, fp(M)) == "none"
    gate, permit = live_permit(M)                                        # a permit of another recording is not touched by the revoke of this one
    other_gate, other = live_permit(M, gate, key="OTHER-KEY", f=fp(M, 9))
    gate.revoke("OTHER-KEY")
    assert other.live() is False and permit.live() is True
    # a hook that asks the gate again does not deadlock (it is called outside the lock)
    seen = []
    gate = M.Gate(hook=lambda name: seen.append((name, gate.counts()["confirm"], gate.state(KEY, fp(M)))))
    _, error = run_guarded(lambda: (gate.confirm(KEY, fp(M), M.CONFIRMATION_VERSION), gate.revoke(KEY)), seconds=10, on_timeout=lambda: gate._lock.locked() and gate._lock.release())
    assert error is None and [s[0] for s in seen] == ["confirm", "revoke"] and seen[0][1:] == (1, "given") and seen[1][2] == "none"
    # the key of a withdrawal is judged like every other key
    for bad in (123, None, b"k", "", "k" * (M.MAX_KEY_LENGTH + 1)):
        refused(M, "request_invalid", M.Gate().revoke, bad)
    assert M.Gate().revoke("k" * M.MAX_KEY_LENGTH) is False                            # exactly the longest key is a key
    # the text of the confirmation changes while the program runs: an old confirmation is not enough, a new one replaces it and ends the old permit
    gate = M.Gate()
    f = fp(M)
    gate.confirm(KEY, f, M.CONFIRMATION_VERSION)
    old_permit = gate.authorize(KEY, f, PLACE)
    gate.start(old_permit, f, PLACE)
    real = M.CONFIRMATION_VERSION
    M.CONFIRMATION_VERSION = real + 1
    try:
        refused(M, "confirmation_version", gate.authorize, KEY, f, PLACE)
        assert gate.state(KEY, f) == "changed"
        refused(M, "confirmation_version", gate.confirm, KEY, f, real)                  # the page showed the old text
        gate.confirm(KEY, f, real + 1)                                                  # the new text: replaces the old confirmation
        assert gate.state(KEY, f) == "given" and old_permit.live() is False
        assert gate.authorize(KEY, f, PLACE) is not None
    finally:
        M.CONFIRMATION_VERSION = real


def chk_gate_records(M):
    gate = M.Gate(max_records=3)
    f = fp(M)
    for k in ("k1", "k2", "k3"):
        gate.confirm(k, f, M.CONFIRMATION_VERSION)
    assert [gate.state(k, f) for k in ("k1", "k2", "k3")] == ["given"] * 3
    gate.confirm("k4", f, M.CONFIRMATION_VERSION)                        # one more than it keeps: the oldest goes
    assert [gate.state(k, f) for k in ("k1", "k2", "k3", "k4")] == ["none", "given", "given", "given"]
    gate.confirm("k4", f, M.CONFIRMATION_VERSION)                        # the same again: nobody is dropped
    assert [gate.state(k, f) for k in ("k2", "k3", "k4")] == ["given"] * 3
    assert M.MAX_RECORDS == 256 and M.Gate()._max == 256 and M.Gate(max_records=0)._max == 1


def chk_run_engine(M):
    req = M.make_request(10.0)
    # no live permit: the engine is not called, the decoder is not touched, the hook says nothing
    for permit in (None, object(), "permit"):
        engine, audio, events = O.FakeEngine(M), O.FakeAudio(10.0, module=M), []
        refused(M, "not_confirmed", M.run_engine, engine, audio, req, permit, hook=events.append)
        assert (engine.calls, audio.decodes, events) == (0, 0, [])
    gate = M.Gate()
    f = fp(M)
    gate.confirm(KEY, f, M.CONFIRMATION_VERSION)
    unstarted = gate.authorize(KEY, f, PLACE)
    engine, audio, events = O.FakeEngine(M), O.FakeAudio(10.0, module=M), []
    refused(M, "not_confirmed", M.run_engine, engine, audio, req, unstarted, hook=events.append)
    assert (engine.calls, audio.decodes, events) == (0, 0, [])
    audio_with_permit = O.FakeAudio(10.0, permit=unstarted, module=M)                   # a reader that follows the protocol decodes nothing without a live permit
    refused(M, "not_confirmed", audio_with_permit.decode_block)
    assert audio_with_permit.decodes == 0
    # an engine that is not an engine, a job that was stopped before it began
    gate, permit = live_permit(M)
    for bad in (object(), SimpleNamespace(name="Bad Name", analyse=lambda *a: None), SimpleNamespace(name="", analyse=lambda *a: None), SimpleNamespace(name=5, analyse=lambda *a: None),
                SimpleNamespace(name="x" * 25, analyse=lambda *a: None), SimpleNamespace(name="ok_name")):
        refused(M, "engine_invalid", M.run_engine, bad, None, req, permit)
    M.check_engine_shape(SimpleNamespace(name="x" * 24, analyse=lambda *a: None))
    engine = O.FakeEngine(M)
    refused(M, "cancelled", M.run_engine, engine, None, req, permit, is_cancelled=lambda: True)
    assert engine.calls == 0
    # the happy path: the scripted numbers, the progress in order, the hook once
    engine, audio, events, fractions = O.FakeEngine(M), O.FakeAudio(10.0, permit=permit, module=M), [], []
    out = M.run_engine(engine, audio, req, permit, progress=fractions.append, hook=events.append)
    assert (engine.calls, audio.decodes, events, fractions) == (1, 4, ["engine"], [0.25, 0.5, 0.75, 1.0])
    assert out.tracks["pitch_est"] == tuple(O.scripted_values(50)[2])
    # a stop in the middle (the progress callback itself raises the flag): the engine sees it at the next step, and nothing is kept
    flag = {"stop": False}
    engine, audio = O.FakeEngine(M), O.FakeAudio(10.0, permit=permit, module=M)
    refused(M, "cancelled", M.run_engine, engine, audio, req, permit, progress=lambda x: flag.update(stop=x >= 0.5), is_cancelled=lambda: flag["stop"])
    assert (engine.steps_done, audio.decodes) == (3, 3), "the job kept working after it was stopped"
    # an engine that ignores the stop: its late, valid result is thrown away
    flag = {"stop": False}
    ignorer = SimpleNamespace(name="ignorer", analyse=lambda audio_, request, progress: (flag.update(stop=True), O.FakeEngine(M).analyse(None, request, lambda x: True))[1])
    refused(M, "cancelled", M.run_engine, ignorer, None, req, permit, is_cancelled=lambda: flag["stop"])
    # an engine that raises Cancelled although nobody asked is a failure; an exception of any kind is a failure with no trace of it
    refused(M, "engine_failed", M.run_engine, SimpleNamespace(name="odd", analyse=lambda *a: (_ for _ in ()).throw(M.Cancelled())), None, req, permit)
    for exc in (ValueError("CANARY-TEXT"), KeyError("CANARY-TEXT"), OSError(2, "CANARY-TEXT"), ZeroDivisionError(), AssertionError("x")):
        def boom(*a, _e=exc):
            raise _e
        e = refused(M, "engine_failed", M.run_engine, SimpleNamespace(name="boom", analyse=boom), None, req, permit)
        assert e.__context__ is None and e.__cause__ is None and "CANARY" not in "".join(traceback.format_exception(e))
    # the confirmation is withdrawn while the engine works: the result comes back and is thrown away; the permit is dead
    gate, permit = live_permit(M)
    revoker = SimpleNamespace(name="revoker", analyse=lambda audio_, request, progress: (gate.revoke(KEY), O.FakeEngine(M).analyse(None, request, lambda x: True))[1])
    refused(M, "confirmation_withdrawn", M.run_engine, revoker, None, req, permit)
    gate, permit = live_permit(M)
    ender = SimpleNamespace(name="ender", analyse=lambda audio_, request, progress: (gate.end(permit), O.FakeEngine(M).analyse(None, request, lambda x: True))[1])
    refused(M, "confirmation_withdrawn", M.run_engine, ender, None, req, permit)


def chk_progress(M):
    seen = []
    p = M.Progress(seen.append)
    assert p(0.25) is True and p(0.1) is True and p(0.5) is True and p(float("nan")) is True and p("0.9") is True and p(True) is True and p(None) is True
    assert p(-3) is True and p(float("inf")) is True and p(10 ** 400) is True and p(2) is True
    assert seen == [0.25, 0.5, 1.0] and p.fraction == 1.0 and p.calls == 11 and p.stopped is False
    flag = {"stop": False}
    seen = []
    p = M.Progress(seen.append, lambda: flag["stop"])
    assert p(0.2) is True
    flag["stop"] = True
    assert p(0.4) is False and p.stopped is True
    flag["stop"] = False                                                 # once stopped, always stopped, and nothing is counted or reported any more
    assert p(0.9) is False and p(1.0) is False and seen == [0.2] and p.fraction == 0.2 and p.calls == 1


def chk_fingerprint(M):
    block, interior = SPEC["block_bytes"], SPEC["interior_blocks"]
    assert (M.BLOCK_BYTES, M.INTERIOR_BLOCKS, M.MAX_FINGERPRINT_BYTES) == (block, interior, (interior + 2) * block) == (4096, 8, 40960)
    sizes = [1, 2, 100, 4095, 4096, 4097, 8192, 40959, 40960, 40961, 40962, 40960 + 4096, 100_000, 999_999, 1_000_000, 2 ** 31, 3_000_000_000, 5_500_000_000 * 4]
    rng = random.Random(8)
    sizes += [rng.randrange(40_000, 10 ** 10) for _ in range(40)]
    for size in sizes:
        want = tuple((o, n) for o, n in O.plan(size))
        got = M.block_plan(size)
        assert got == want, size
        assert all(a[0] + a[1] <= b[0] for a, b in zip(got, got[1:])) and got[-1][0] + got[-1][1] == size and got[0][0] == 0, f"blocks overlap or miss the ends: {size}"
        assert sum(n for _, n in got) <= M.MAX_FINGERPRINT_BYTES and (len(got) == 10 or size <= M.MAX_FINGERPRINT_BYTES)
    assert M.block_plan(100) == ((0, 100),) and len(M.block_plan(40960)) == 10 and len(M.block_plan(40961)) == 10 and M.block_plan(40961)[-1] == (36865, 4096)
    assert M.block_plan(40962)[1] == (4096, 4096) and M.block_plan(40962)[-1] == (36866, 4096)
    for bad in (0, -1, True, 1.0, "5", None, 10.5):
        refused(M, "file_invalid", M.block_plan, bad)
    # what is read: exactly the plan, at most MAX_FINGERPRINT_BYTES, with a reader that makes the bytes up (no file of that size exists)
    reads = []
    patches = {}

    def reader(handle, offset, length):
        reads.append((offset, length))
        data = bytearray((offset + i) % 251 for i in range(length))
        for pos, value in patches.items():
            if offset <= pos < offset + length:
                data[pos - offset] = value
        return bytes(data)
    for size in (1, 5000, 40960, 40961, 3_000_000_000):
        del reads[:]
        base = M.fingerprint(None, size, 7, block_reader=reader)
        assert reads == [tuple(x) for x in O.plan(size)] and sum(n for _, n in reads) <= M.MAX_FINGERPRINT_BYTES, size
        assert (base.size, base.mtime_ns) == (size, 7) and len(base.digest) == 64 and base == M.fingerprint(None, size, 7, block_reader=reader)
        # a byte changed in any block (first, last, inside) is seen; a byte between the blocks is not (the limit of the method, said in the docstring)
        for offset, length in O.plan(size):
            for pos in (offset, offset + length - 1):
                patches[pos] = (pos + 1) % 251
                assert M.fingerprint(None, size, 7, block_reader=reader).digest != base.digest, (size, pos)
                patches.clear()
    gap = O.plan(3_000_000_000)[1][0] + 4096 + 5
    patches[gap] = 9
    assert M.fingerprint(None, 3_000_000_000, 7, block_reader=reader) == M.fingerprint(None, 3_000_000_000, 7, block_reader=lambda h, o, n: bytes((o + i) % 251 for i in range(n)))
    patches.clear()
    a, b = M.fingerprint(None, 5000, 7, block_reader=reader), M.fingerprint(None, 5000, 8, block_reader=reader)
    assert a != b and a.digest == b.digest and a.mark() != b.mark() and M.fingerprint(None, 5001, 7, block_reader=reader).mark() != a.mark()
    assert a.mark() == hashlib.sha256(f"{a.size}:{a.mtime_ns}:{a.digest}".encode()).hexdigest()[:12] and len(a.mark()) == 12
    # a read that fails, comes back short or is not bytes: the file is unreadable; a time that is not a number is a bad request
    for bad_reader in (lambda h, o, n: b"x" * (n - 1), lambda h, o, n: "text", lambda h, o, n: (_ for _ in ()).throw(OSError("CANARY-TEXT")), lambda h, o, n: (_ for _ in ()).throw(ValueError("closed")),
                       lambda h, o, n: None, lambda h, o, n: b"x" * (n + 1)):
        e = refused(M, "file_unreadable", M.fingerprint, None, 5000, 7, block_reader=bad_reader)
        assert "CANARY" not in str(e) and e.__context__ is None
    refused(M, "file_unreadable", M.fingerprint, None, 5000, 7)                                   # the default reader on a handle that is not one
    refused(M, "request_invalid", M.fingerprint, None, 5000, 7.5, block_reader=reader)
    # from the handle: the size and the time come from the descriptor, nothing else
    data = bytes(random.Random(3).randrange(256) for _ in range(100_000))

    class Handle(io.BytesIO):
        def fileno(self):
            return 3
    seen_fd = []

    def stat(fd):
        seen_fd.append(fd)
        return SimpleNamespace(st_size=len(data), st_mtime_ns=1234567890123456789)
    got = M.fingerprint_of(Handle(data), stat=stat)
    assert seen_fd == [3] and (got.size, got.mtime_ns) == (100_000, 1234567890123456789) and got == M.fingerprint(Handle(data), 100_000, 1234567890123456789)
    assert M.fingerprint_of(Handle(data), stat=lambda fd: SimpleNamespace(st_size=len(data), st_mtime_ns=1)) != got
    for bad_stat in (lambda fd: (_ for _ in ()).throw(OSError("CANARY-TEXT")), lambda fd: SimpleNamespace(st_size=5), lambda fd: (_ for _ in ()).throw(ValueError())):
        refused(M, "file_unreadable", M.fingerprint_of, Handle(data), stat=bad_stat)
    refused(M, "file_unreadable", M.fingerprint_of, object())                                    # no fileno
    refused(M, "file_invalid", M.fingerprint_of, Handle(b""), stat=lambda fd: SimpleNamespace(st_size=0, st_mtime_ns=1))


def chk_csv(M):
    # a hand-made file: three frames of 0.2 s, one missing pitch; the text is written out
    level, above, pitch = [-60.0, -59.999, 0.0], [0.0, 0.5, 1.0], [None, 100.0, 1000.0]
    res = validated(M, 0.6, 0.2, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch})
    out = M.to_signals_csv(res, start_ns=START_NS, offset_s=None)
    want = ("timestamp_ns,sound_level_est [dBFS],sound_above_background_est [0-1],pitch_est [Hz]\r\n"
            "1700000000000000000,-60.0,0.0,\r\n1700000000200000000,-60.0,0.5,100.0\r\n1700000000400000000,0.0,1.0,1000.0\r\n")
    assert out.text == want and out.text.isascii(), out.text
    assert (out.filename, out.unaligned, out.rows, out.first_ns, out.last_ns, out.offset_ns) == ("sound_estimates_unaligned.csv", True, 3, START_NS, START_NS + 400_000_000, 0)
    # rounding to the decimals of each column (2, 3 and 1), worked out by hand: -23.456 -> -23.46, 0.1236 -> 0.124, 123.46 -> 123.5
    one = M.to_signals_csv(validated(M, 0.1, 0.2, {"sound_level_est": [-23.456], "sound_above_background_est": [0.1236], "pitch_est": [123.46]}), start_ns=START_NS, offset_s=0)
    assert one.text.splitlines()[1] == "1700000000000000000,-23.46,0.124,123.5" and one.unaligned is False and one.filename == "sound_estimates.csv", one.text
    tiny = M.to_signals_csv(validated(M, 0.1, 0.2, {"sound_level_est": [-0.004], "sound_above_background_est": [0.0], "pitch_est": [None]}), start_ns=START_NS, offset_s=0)
    assert tiny.text.splitlines()[1] == "1700000000000000000,0.0,0.0,", tiny.text               # a level that rounds to zero is written 0.0, never -0.0
    # the offset: positive, negative, zero (an explicit zero IS an offset), whole numbers, tiny, at the ends
    res = validated(M, 4.0, 0.2)                                         # 20 frames of the scripted numbers
    columns = O.scripted_values(20)
    for offset, offset_ns in ((12.5, 12_500_000_000), (-3.25, -3_250_000_000), (0, 0), (0.0, 0), (5, 5_000_000_000), (0.1, 100_000_000), (1e-9, 1), (86400.0, 86_400_000_000_000),
                              (-86400.0, -86_400_000_000_000), (0.3, 300_000_000)):
        out = M.to_signals_csv(res, start_ns=START_NS, offset_s=offset)
        assert out.unaligned is False and out.offset_ns == offset_ns and out.first_ns == START_NS + offset_ns and out.last_ns == out.first_ns + 19 * 200_000_000, offset
        assert O.csv_problems(out.text, columns=columns, first_ns=START_NS + offset_ns, hop_ms=200) == [], offset
    out = M.to_signals_csv(res, start_ns=START_NS, offset_s=None)
    assert O.csv_problems(out.text, columns=columns, first_ns=START_NS, hop_ms=200) == [] and out.filename == "sound_estimates_unaligned.csv" and out.unaligned is True
    for bad in (86400.000001, -86400.000001, float("nan"), float("inf"), float("-inf"), True, "5", 10 ** 400, [1]):
        refused(M, "offset_invalid", M.to_signals_csv, res, start_ns=START_NS, offset_s=bad)
    # the other step: 0.1 s
    fast = validated(M, 3.0, 0.1)
    assert O.csv_problems(M.to_signals_csv(fast, start_ns=START_NS, offset_s=None).text, columns=O.scripted_values(30), first_ns=START_NS, hop_ms=100) == []
    # the times stay between 0 and the importer's limit; every number of nanoseconds is a whole number
    for bad in (-1, True, 1.5, "1", None, M.TIME_LIMIT_NS, 2 ** 70):
        refused(M, "time_invalid", M.to_signals_csv, res, start_ns=bad, offset_s=None)
    assert M.to_signals_csv(res, start_ns=0, offset_s=0).first_ns == 0
    refused(M, "time_invalid", M.to_signals_csv, res, start_ns=0, offset_s=-1e-6)
    refused(M, "time_invalid", M.to_signals_csv, res, start_ns=0, offset_s=-1e-9)                 # one nanosecond before 1970
    refused(M, "time_invalid", M.to_signals_csv, validated(M, 0.1), start_ns=M.TIME_LIMIT_NS, offset_s=-1)      # a start at the limit is refused even when the offset brings the first time back inside
    limit = M.TIME_LIMIT_NS
    last_ok = limit - 1 - 19 * 200_000_000
    assert M.to_signals_csv(res, start_ns=last_ok, offset_s=None).last_ns == limit - 1
    refused(M, "time_invalid", M.to_signals_csv, res, start_ns=last_ok + 1, offset_s=None)
    # random values with many decimals: the text is exact by the oracle (decimal arithmetic), never an exponent, nan or inf
    rng = random.Random(21)
    n = 400
    cols = ([rng.uniform(-120.0, 0.0) for _ in range(n)], [rng.random() for _ in range(n)], [None if rng.random() < 0.3 else rng.uniform(50.0, 1000.0) for _ in range(n)])
    cols[0][0], cols[1][1], cols[2][2] = -120.0, 1.0, 50.0
    cols[0][3], cols[1][4], cols[2][5] = -0.0, 0.0005, 50.04
    rand = validated(M, 80.0, 0.2, dict(zip(O.ORACLE_IDS, cols)))
    text = M.to_signals_csv(rand, start_ns=START_NS, offset_s=2.5).text
    assert O.csv_problems(text, columns=cols, first_ns=START_NS + 2_500_000_000, hop_ms=200) == [] and "nan" not in text.lower() and "inf" not in text.lower() and "e-" not in text


def chk_places(M):
    for a, b in (("C:\\A\\b", "c:/a/B/"), ("\\\\?\\C:\\a", "C:/a"), ("D:/x/y", "d:\\X\\Y\\"), ("", ""), ("/a/b/", "/A/B"), ("\ud800/a", "\ud800/A")):
        assert M.same_place(a, b), (a, b)
    for a, b in (("C:/a", "C:/b"), ("C:/a", "D:/a"), ("C:/a/b", "C:/a"), (None, "C:/a"), ("C:/a", 5), (b"C:/a", b"C:/a"), ("//server/a", "/server/a")):
        assert not M.same_place(a, b), (a, b)
    folders = {"r1": "C:\\data\\walks", "r2": "c:/data/WALKS/", "r3": "C:/data/other", "r4": "C:/data/walks2"}
    assert M.recordings_share_folder("r1", folders) is True and M.recordings_share_folder("r2", folders) is True
    assert M.recordings_share_folder("r3", folders) is False and M.recordings_share_folder("r4", folders) is False
    assert M.recordings_share_folder("r1", {"r1": "C:/a"}) is False and M.recordings_share_folder("nobody", folders) is False and M.recordings_share_folder("r1", {}) is False


CENTRAL = {"limits": chk_limits, "validator_accepts": chk_validator_accepts, "validator_codes": chk_validator_codes, "gate_flow": chk_gate_flow, "gate_live": chk_gate_live,
           "gate_records": chk_gate_records, "run_engine": chk_run_engine, "progress": chk_progress, "fingerprint": chk_fingerprint, "csv": chk_csv, "places": chk_places}

# (check, text in the source that must occur once, what to put there instead)
MUTATIONS = [
    ("limits", "    if seconds > MAX_AUDIO_S:", "    if seconds >= MAX_AUDIO_S:"),
    ("limits", "    if seconds <= 0:", "    if seconds < 0:"),
    ("limits", "    if rate_hz < MIN_RATE_HZ or rate_hz > MAX_RATE_HZ:", "    if rate_hz <= MIN_RATE_HZ or rate_hz > MAX_RATE_HZ:"),
    ("limits", "    if rate_hz < MIN_RATE_HZ or rate_hz > MAX_RATE_HZ:", "    if rate_hz < MIN_RATE_HZ or rate_hz >= MAX_RATE_HZ:"),
    ("limits", "    if channels < 1 or channels > MAX_CHANNELS:", "    if channels < 1 or channels >= MAX_CHANNELS:"),
    ("limits", "    if rate_hz * channels > MAX_RATE_CHANNELS:", "    if rate_hz * channels >= MAX_RATE_CHANNELS:"),
    ("limits", "    if ms < MIN_HOP_MS - _EPS:", "    if ms < 1:"),
    ("limits", "    if ms < MIN_HOP_MS - _EPS:", "    if ms < MIN_HOP_MS + 50:"),
    ("limits", "    if ms > MAX_HOP_MS + _EPS:", "    if ms > MAX_HOP_MS + 1000:"),
    ("limits", "    if abs(ms - whole) > _EPS:", "    if False:"),
    ("limits", "    n = max(1, math.ceil(seconds * 1000 / ms - _FRAME_EPS))", "    n = max(1, math.ceil(seconds * 1000 / ms))"),
    ("limits", "MAX_AUDIO_S = 5.5 * 3600 ", "MAX_AUDIO_S = 5.0 * 3600 "),
    ("validator_codes", "            if t is float or t is int or x is None:", "            if isinstance(x, (int, float)) or x is None:"),
    ("validator_accepts", "clean[track.id] = tuple(None if x is None else float(x) + 0.0 for x in values)", "clean[track.id] = tuple(None if x is None else float(x) for x in values)"),
    ("validator_accepts", "        if any(x is not None and (x < track.lo or x > track.hi) for x in values):", "        if any(x is not None and (x <= track.lo or x >= track.hi) for x in values):"),
    ("validator_accepts", "        if any(x is not None and (x < track.lo or x > track.hi) for x in values):", "        if any(x is not None and (x < track.lo - 1 or x > track.hi + 1) for x in values):"),
    ("validator_accepts", "    if hop_to_ms(result.hop_s) != hop_to_ms(request.hop_s):", "    if result.hop_s != request.hop_s * 2:"),
    ("validator_codes", "    if any(len(values) > MAX_FRAMES for values in series):", "    if any(len(values) > MAX_FRAMES + 10 for values in series):"),
    ("validator_codes", "    if any(len(values) != request.n_frames for values in series):", "    if any(len(values) > request.n_frames for values in series):"),
    ("validator_codes", "    if any(isinstance(values, _TEXT_TYPES) for values in series):", "    if False:"),
    ("validator_codes", "        if any(type(x) is float and not math.isfinite(x) for x in values):", "        if False:"),
    ("validator_codes", "    if len(keys) != len(TRACK_IDS):", "    if False:"),
    ("validator_codes", "    if any(type(k) is not str or k not in TRACK_BY_ID for k in keys):", "    if any(type(k) is not str for k in keys):"),
    ("validator_codes", "    if text:\n        raise VoiceError(\"text_rejected\")", "    if False:\n        raise VoiceError(\"text_rejected\")"),
    ("validator_codes", "    if not isinstance(result, EngineResult) or type(result.tracks) is not dict:", "    if not isinstance(result, EngineResult):"),
    ("run_engine", "        failed = True\n", "        raise VoiceError(\"engine_failed\")\n"),
    ("gate_flow", "        if record.fp != fp:\n            raise self._refuse(\"file_changed\")", "        if False:\n            raise self._refuse(\"file_changed\")"),
    ("gate_flow", "            elif fp_now != permit._fp:", "            elif False:"),
    ("gate_flow", "            elif not same_place(place_now, permit._place):", "            elif False:"),
    ("gate_flow", "            elif record is None or record.serial != permit._serial:", "            elif record is None:"),
    ("gate_flow", "            if permit._started or permit._ended:", "            if permit._ended:"),
    ("gate_flow", "        if type(statement_version) is not int or statement_version != CONFIRMATION_VERSION:", "        if type(statement_version) is not int or statement_version < CONFIRMATION_VERSION:"),
    ("gate_flow", "        if seen_mark is not None and seen_mark != fp.mark():", "        if False:"),
    ("gate_flow", "        gone = self._records.pop(key, None) is not None", "        gone = self._records.get(key, None) is not None"),
    ("gate_flow", "        if record is None:\n            raise self._refuse(\"not_confirmed\")", "        if False:\n            raise self._refuse(\"not_confirmed\")"),
    ("gate_flow", "    if type(key) is not str or not 1 <= len(key) <= MAX_KEY_LENGTH:", "    if type(key) is not str or not 1 <= len(key) < MAX_KEY_LENGTH:"),
    ("gate_flow", "        return \"given\" if fp is not None and record.fp == fp and record.version == CONFIRMATION_VERSION else \"changed\"", "        return \"given\""),
    ("gate_live", "            return permit._started and not permit._ended and record is not None and record.serial == permit._serial", "            return permit._started and not permit._ended and record is not None"),
    ("gate_live", "            return permit._started and not permit._ended and record is not None and record.serial == permit._serial", "            return permit._started and record is not None and record.serial == permit._serial"),
    ("gate_live", "            return permit._started and not permit._ended and record is not None and record.serial == permit._serial", "            return not permit._ended and record is not None and record.serial == permit._serial"),
    ("gate_live", "    if not isinstance(permit, Permit) or not permit.live():", "    if not isinstance(permit, Permit):"),
    ("gate_live", "            self._records.clear()\n        self._note(\"revoke\")", "            pass\n        self._note(\"revoke\")"),
    ("gate_live", "        _valid_key(key)\n        with self._lock:\n            gone = self._records.pop(key, None) is not None", "        with self._lock:\n            gone = self._records.pop(key, None) is not None"),
    ("gate_live", "        if record.version != CONFIRMATION_VERSION:\n            raise self._refuse(\"confirmation_version\")", "        if False:\n            raise self._refuse(\"confirmation_version\")"),
    ("gate_live", "            if record is None or record.fp != fp or record.version != CONFIRMATION_VERSION:", "            if record is None or record.fp != fp:"),
    ("gate_live", "        return \"given\" if fp is not None and record.fp == fp and record.version == CONFIRMATION_VERSION else \"changed\"", "        return \"given\" if fp is not None and record.fp == fp else \"changed\""),
    ("gate_live", "        if self._hook is not None:\n            self._hook(name)", "        if self._hook is not None:\n            with self._lock:\n                self._hook(name)"),
    ("gate_records", "                if len(self._records) >= self._max:", "                if len(self._records) > self._max:"),
    ("run_engine", "    require(permit)\n    check_engine_shape(engine)", "    check_engine_shape(engine)"),
    ("run_engine", "    if not permit.live():\n        raise VoiceError(\"confirmation_withdrawn\")", "    if False:\n        raise VoiceError(\"confirmation_withdrawn\")"),
    ("run_engine", "    stopped = tracker.stopped or (is_cancelled is not None and is_cancelled())", "    stopped = tracker.stopped"),
    ("run_engine", "    if is_cancelled is not None and is_cancelled():\n        raise VoiceError(\"cancelled\")\n    tracker", "    tracker"),
    ("run_engine", "    if failed or cancelled_by_engine:", "    if failed:"),
    ("run_engine", "    check_engine_shape(engine)\n    if is_cancelled", "    if is_cancelled"),
    ("progress", "        if self.stopped:\n            return False\n        if self._cancelled", "        if self._cancelled"),
    ("progress", "            if value > self.fraction:", "            if True:"),
    ("progress", "        self.calls += 1\n", "        self.calls += 0\n"),
    ("fingerprint", "    if size <= MAX_FINGERPRINT_BYTES:", "    if size <= MAX_FINGERPRINT_BYTES + 1:"),
    ("fingerprint", "    spread = [(size - BLOCK_BYTES) * i // (INTERIOR_BLOCKS + 1) for i in range(1, INTERIOR_BLOCKS + 1)]", "    spread = [size * i // (INTERIOR_BLOCKS + 1) for i in range(1, INTERIOR_BLOCKS + 1)]"),
    ("fingerprint", "    return tuple((offset, BLOCK_BYTES) for offset in [0, *spread, size - BLOCK_BYTES])", "    return tuple((offset, BLOCK_BYTES) for offset in [0, *spread])"),
    ("fingerprint", "        digest.update(data)\n", "        pass\n"),
    ("fingerprint", "        size, mtime_ns = info.st_size, info.st_mtime_ns", "        size, mtime_ns = info.st_size, 0"),
    ("fingerprint", "        if not isinstance(data, (bytes, bytearray)) or len(data) != length:", "        if not isinstance(data, (bytes, bytearray)):"),
    ("fingerprint", "    return hashlib.sha256(f\"{self.size}:{self.mtime_ns}:{self.digest}\".encode(\"ascii\")).hexdigest()[:12]", "    return hashlib.sha256(f\"{self.size}:{self.digest}\".encode(\"ascii\")).hexdigest()[:12]"),
    ("csv", "        offset_ns = round(offset_s * NS)", "        offset_ns = -round(offset_s * NS)"),
    ("csv", "    first = start_ns + offset_ns", "    first = start_ns"),
    ("csv", "(CSV_STEM_UNALIGNED if unaligned else CSV_STEM)", "(CSV_STEM if unaligned else CSV_STEM_UNALIGNED)"),
    ("csv", "    return \"\" if x is None else repr(round(x, decimals) + 0.0)", "    return \"nan\" if x is None else repr(round(x, decimals) + 0.0)"),
    ("csv", "    return \"\" if x is None else repr(round(x, decimals) + 0.0)", "    return \"\" if x is None else repr(x)"),
    ("csv", "    return \"\" if x is None else repr(round(x, decimals) + 0.0)", "    return \"\" if x is None else repr(round(x, decimals))"),
    ("csv", "    if first < 0 or last >= TIME_LIMIT_NS:", "    if first < -1 or last >= TIME_LIMIT_NS:"),
    ("csv", "    if first < 0 or last >= TIME_LIMIT_NS:", "    if first < 0 or last > TIME_LIMIT_NS:"),
    ("csv", "        if not _is_number(offset_s) or offset_s != offset_s or abs(offset_s) > MAX_OFFSET_S:", "        if not _is_number(offset_s) or offset_s != offset_s or abs(offset_s) >= MAX_OFFSET_S:"),
    ("csv", "    if type(start_ns) is not int or not 0 <= start_ns < TIME_LIMIT_NS:", "    if type(start_ns) is not int or not 0 <= start_ns <= TIME_LIMIT_NS:"),
    ("csv", "    return Track(id_, label, unit, lo, hi, decimals, f\"{id_} [{unit}]\", description)", "    return Track(id_, label, unit, lo, hi, decimals, f\"{id_} ({unit})\", description)"),
    ("csv", "    lines = [CSV_HEADER]", "    lines = [CSV_HEADER.replace(\"_est\", \"\")]"),
    ("csv", "    return SignalsCsv(\"\\r\\n\".join(lines) + \"\\r\\n\",", "    return SignalsCsv(\"\\n\".join(lines) + \"\\n\","),
    ("places", "    text = place.replace(\"\\\\\", \"/\").lower()", "    text = place.replace(\"\\\\\", \"/\")"),
    ("places", "    if text.startswith(\"//?/\"):\n        text = text[4:]\n", "    pass\n"),
    ("places", "    return text.rstrip(\"/\")", "    return text"),
    ("places", "    return mine is not None and any(other != rid and same_place(mine, folder) for other, folder in folder_of.items())", "    return mine is not None and any(same_place(mine, folder) for other, folder in folder_of.items())"),
]


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.voice_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module                                        # a NamedTuple and a dataclass look their module up by name
    try:
        exec(compile(SOURCE.replace(needle, replacement), "voice_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


class Mutations(unittest.TestCase):
    """The checks are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(V)

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL), {name for name, _, _ in MUTATIONS} - set(CENTRAL))
        before = set(threading.enumerate())
        self.addCleanup(lambda: self.assertEqual([t.name for t in threading.enumerate() if t not in before and t.is_alive()], [], "a faulty copy left a thread behind"))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]!r} -> {replacement[:50]!r}"):
                mutant = load_mutant(needle, replacement)
                with self.assertRaises(Exception, msg=f"the check {name!r} did not notice the change {replacement!r}"):
                    CENTRAL[name](mutant)

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CENTRAL) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")

    def test_the_real_file_is_the_one_the_mutants_are_cut_from(self):
        self.assertEqual(SOURCE, Path(V.__file__).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------------------------------------------------------------
# limits, tracks, sentences
# ---------------------------------------------------------------------------------------------------------------------------------
class Limits(unittest.TestCase):
    def test_the_limits_and_their_boundaries(self):
        chk_limits(V)

    def test_the_longest_file_has_fewer_frames_than_the_cap_and_the_cap_is_a_little_more(self):
        self.assertEqual(math.ceil(Fraction(19800) * 1000 / 100), 198000)
        self.assertLessEqual(198000, V.MAX_FRAMES)
        self.assertGreater(V.MAX_FRAMES, 198000)
        self.assertEqual(V.MAX_FRAMES * V.MIN_HOP_MS, 20_000_000)                       # the cap is 20,000 s = 5.56 hours at the shortest step: only a little above 5.5 hours
        self.assertLess(V.MAX_AUDIO_S, V.MAX_FRAMES * V.MIN_HOP_S)

    def test_the_frame_count_agrees_with_exact_fractions(self):
        rng = random.Random(5)
        for _ in range(400):
            hop_ms = rng.choice((100, 125, 200, 250, 300, 500, 1000))
            ms = rng.randrange(1, 19_800_000)
            if ms % hop_ms == 0:
                ms += 1                                                                  # away from a whole number of steps (that edge has its own test)
            self.assertEqual(V.frame_count(ms / 1000, hop_ms / 1000), O.frames_needed(Fraction(ms, 1000), hop_ms), (ms, hop_ms))

    def test_the_importer_makes_lines_of_every_allowed_step(self):
        self.assertLess(V.MAX_HOP_MS, signals.MIN_STEP_MS)                               # a regular step of 5 s or more would become a 'step' track

    def test_the_largest_legal_file_fits_the_importers_limits_and_is_never_cut_into_parts(self):
        worst_row = len("9" * 19) + 1 + len("-120.00") + 1 + len("0.000") + 1 + len("1000.0") + 2
        self.assertLess(V.MAX_FRAMES, signals.MAX_ROWS)
        self.assertLessEqual(V.MAX_FRAMES * 3, signals.MAX_CELLS)
        self.assertLessEqual(V.MAX_FRAMES * worst_row + len(V.CSV_HEADER) + 2, signals.MAX_BYTES // 4)
        self.assertLessEqual(len(V.TRACKS), signals.MAX_NUMERIC_COLUMNS)
        self.assertLess(V.TIME_LIMIT_NS, 2 ** 63)
        self.assertEqual(V.TIME_LIMIT_NS, signals.INT64_LIMIT)

    def test_the_sentence_for_each_limit_names_the_limit(self):
        self.assertIn("5.5 hours", V.SENTENCES["audio_too_long"])
        self.assertIn("8,000 to 192,000", V.SENTENCES["rate_invalid"])
        self.assertIn("(1 to 8)", V.SENTENCES["channels_invalid"])


class Sentences(unittest.TestCase):
    def test_every_code_has_its_sentence_word_for_word_and_its_status(self):
        self.assertEqual(V.SENTENCES, PINNED_SENTENCES)
        self.assertEqual(V.STATUS_OF_CODE, PINNED_STATUS)
        self.assertEqual(V.CODES, tuple(PINNED_SENTENCES))
        self.assertEqual(len(set(V.CODES)), len(V.CODES))

    def test_no_status_is_403_or_404_and_every_refusal_passes_the_shared_gate_rule(self):
        for code in V.CODES:
            e = V.VoiceError(code)
            self.assertEqual((e.code, str(e), e.status, e.args), (code, PINNED_SENTENCES[code], PINNED_STATUS[code], (PINNED_SENTENCES[code],)))
            self.assertIn(e.status, (400, 409, 412, 413))
            self.assertEqual(contract.check_gate_refusal(e.status, {"error": str(e), "code": e.code}), [], code)       # (400, 409, 412 and 413: the shared lint knows 413 now)
        with self.assertRaises(KeyError):
            V.VoiceError("not a code")

    def test_a_refusal_never_carries_what_was_given(self):
        for code in V.CODES:
            text = V.SENTENCES[code]
            for banned in ("\\", "/", ".wav", "Users", "Traceback", "Error", "CANARY"):
                self.assertNotIn(banned, text, code)

    def test_the_states_are_pinned_and_every_state_has_a_plain_sentence(self):
        self.assertEqual(V.STATES, ("no_file", "several_files", "several_recordings", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled"))
        self.assertEqual(tuple(V.STATE_TEXT), V.STATES)
        self.assertEqual(V.STATE_TEXT["several_recordings"], PINNED_SENTENCES["several_recordings"])
        self.assertEqual(V.STATE_TEXT["failed"], PINNED_SENTENCES["engine_failed"])
        self.assertEqual(V.STATE_TEXT["cancelled"], PINNED_SENTENCES["cancelled"])
        self.assertEqual(V.STATE_TEXT["no_file"], "No audio file was found. Put the participant's WAV file in a folder called voice, next to the recording's zip file.")
        self.assertEqual(V.STATE_TEXT["several_files"], "More than one audio file was found in the folder called voice. Keep only one.")
        self.assertEqual(V.STATE_TEXT["needs_confirmation"], "Please read the confirmation and confirm before anything is analysed.")
        self.assertEqual(V.STATE_TEXT["ready"], "The file is confirmed. You can start the analysis.")
        self.assertEqual(V.STATE_TEXT["done"], "The analysis is finished. The numbers are estimates.")
        for text in V.STATE_TEXT.values():
            self.assertTrue(text.endswith(".") and " " in text and "\n" not in text)

    def test_the_other_server_words(self):
        self.assertEqual(V.EXPERIMENTAL_TEXT, "Experimental: not validated on real recordings.")
        self.assertIn("unaligned", V.ALIGNMENT_HINT)
        self.assertIn("seconds after the start of the video", V.ALIGNMENT_HINT)
        self.assertEqual(V.FEATURE, "voice")


class Tracks(unittest.TestCase):
    def test_the_labels_and_descriptions_are_these_words(self):
        self.assertEqual([t.label for t in V.TRACKS], ["Sound level (estimate)", "Sound above the background (estimate)", "Pitch (estimate)"])
        self.assertEqual([t.description for t in V.TRACKS], [
            "An estimate of the sound level in decibels below full scale: 0 is the loudest the file can hold, quieter sound is more negative. It counts every sound the microphone picked up, "
            "such as wind, traffic and other people.",
            "An estimate, from 0 to 1, of how far the sound rises above the background. It may come from the participant, but also from breathing, wind, traffic or other people.",
            "An estimate of the pitch in hertz, only where a clear pitch was found. Jumps by an octave are common, so it may be wrong."])

    def test_the_three_tracks_are_the_specified_ones(self):
        self.assertEqual(V.TRACK_IDS, O.ORACLE_IDS)
        self.assertEqual(V.CSV_HEADER, O.ORACLE_HEADER)
        self.assertEqual([t.unit for t in V.TRACKS], ["dBFS", "0-1", "Hz"])
        self.assertEqual([(t.lo, t.hi) for t in V.TRACKS], [SPEC["level_dbfs"], SPEC["above_background"], SPEC["pitch_hz"]])
        self.assertEqual(tuple(t.decimals for t in V.TRACKS), O.ORACLE_DECIMALS)
        self.assertEqual([t.header for t in V.TRACKS], ["sound_level_est [dBFS]", "sound_above_background_est [0-1]", "pitch_est [Hz]"])
        self.assertEqual(V.TIME_HEADER, "timestamp_ns")
        self.assertEqual(set(V.TRACK_BY_ID), set(V.TRACK_IDS))
        with self.assertRaises(TypeError):
            V.TRACK_BY_ID["x"] = None

    def test_the_names_carry_the_hedge_and_not_the_words_voice_or_activity(self):
        names = [*V.TRACK_IDS, *(t.header for t in V.TRACKS), *(t.label for t in V.TRACKS)]
        self.assertEqual(O.name_problems([*V.TRACK_IDS, *(t.header for t in V.TRACKS)]), [])
        self.assertEqual(O.name_problems([V.CSV_STEM, V.CSV_STEM_UNALIGNED, V.CSV_STEM + ".csv", V.CSV_STEM_UNALIGNED + ".csv"], hedge=False), [])
        self.assertEqual(O.name_problems([V.CSV_HEADER, V.TIME_HEADER], hedge=False), [])
        self.assertEqual(len(names), 9)
        self.assertEqual([p.split(":")[0] for p in O.name_problems(["voice_level [dBFS]", "sound_activity_est", "pitch [Hz]", "Voice_pitch_est", "activity"])],
                         ["'voice_level [dBFS]'", "'voice_level [dBFS]'", "'sound_activity_est'", "'pitch [Hz]'", "'Voice_pitch_est'", "'activity'", "'activity'"])
        self.assertEqual(O.name_problems(["sound_level_est [dBFS]", "pitch_est"]), [])

    def test_the_descriptions_say_that_they_are_estimates_and_what_else_they_may_contain(self):
        for t in V.TRACKS:
            self.assertTrue(contract.has_hedge(t.description), t.id)
            self.assertIn("estimate", t.description.lower())
            self.assertIn("estimate", t.label.lower())
        self.assertIn("other people", V.TRACK_BY_ID["sound_level_est"].description)
        self.assertIn("other people", V.TRACK_BY_ID["sound_above_background_est"].description)
        self.assertIn("octave", V.TRACK_BY_ID["pitch_est"].description)


# ---------------------------------------------------------------------------------------------------------------------------------
# the engine interface
# ---------------------------------------------------------------------------------------------------------------------------------
class EngineInterface(unittest.TestCase):
    def test_a_valid_result_is_accepted_and_copied(self):
        chk_validator_accepts(V)

    def test_every_failing_engine_is_refused_with_its_code_and_a_fixed_sentence(self):
        chk_validator_codes(V)

    def test_the_table_of_failing_engines_covers_every_fault_in_the_exit_criterion(self):
        for needed in ("raise", "text_container", "text_cells", "short", "long", "nan", "inf", "unknown_id", "tiny_hop", "flood"):
            self.assertIn(needed, O.FAILURE_CODES)
        self.assertEqual(O.FAILURE_CODES["tiny_hop"], "hop_too_small")
        self.assertEqual(set(O.FAILURE_CODES.values()),                                   # every code that can come out of an engine's result is reached by some failing engine
                         {"engine_failed", "text_rejected", "values_not_numbers", "length_mismatch", "not_finite", "out_of_range", "ids_unknown", "ids_missing", "hop_too_small",
                          "hop_too_large", "hop_invalid", "hop_mismatch", "too_many_frames", "result_type"})
        self.assertLessEqual(set(O.FAILURE_CODES.values()), set(V.CODES))

    def test_a_subclass_of_a_list_is_not_a_list_and_nothing_of_it_is_read(self):
        class Trap(list):
            def __iter__(self):
                raise AssertionError("a cell of a container that was refused was read")

            def __len__(self):
                raise AssertionError("the length of a container that was refused was read")
        req = V.make_request(10.0)
        level, above, pitch = O.scripted_values(50)
        with self.assertRaises(V.VoiceError) as cm:                                      # the type is looked at exactly, before the length and before any cell
            V.validate_result(req, V.EngineResult(0.2, {"sound_level_est": Trap([0.0] * 50), "sound_above_background_est": above, "pitch_est": pitch}))
        self.assertEqual(cm.exception.code, "values_not_numbers")

    def test_a_number_too_big_for_a_float_is_refused_plainly_and_never_raises_overflow(self):
        req = V.make_request(10.0)
        level, above, pitch = O.scripted_values(50)
        for huge in (10 ** 400, -(10 ** 400), 10 ** 19, float("1e308") * 10):
            for series in ("sound_level_est", "sound_above_background_est", "pitch_est"):
                tracks = {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch}
                tracks[series] = [huge] + tracks[series][1:]
                with self.assertRaises(V.VoiceError) as cm:
                    V.validate_result(req, V.EngineResult(0.2, tracks))
                self.assertIn(cm.exception.code, ("out_of_range", "not_finite"))

    def test_a_key_that_is_not_text_or_is_a_lone_surrogate_is_an_unknown_id_not_a_crash(self):
        req = V.make_request(10.0)
        level, above, pitch = O.scripted_values(50)
        for key in (5, None, b"pitch_est", ("pitch_est",), "\ud800", "pitch_est\x00", "PITCH_EST", " pitch_est", "pitch_est "):
            with self.assertRaises(V.VoiceError) as cm:
                V.validate_result(req, V.EngineResult(0.2, {"sound_level_est": level, "sound_above_background_est": above, key: pitch}))
            self.assertEqual(cm.exception.code, "ids_unknown", repr(key))

    def test_the_request_names_what_an_engine_gets(self):
        req = V.make_request(10.0)
        self.assertEqual(req._fields, ("duration_s", "hop_s", "n_frames", "ids"))
        self.assertEqual((req.duration_s, req.hop_s, req.n_frames, req.ids), (10.0, 0.2, 50, ("sound_level_est", "sound_above_background_est", "pitch_est")))
        self.assertEqual(V.EngineResult._fields, ("hop_s", "tracks"))
        self.assertEqual(V.ValidatedResult._fields, ("hop_s", "n_frames", "duration_s", "tracks"))
        self.assertEqual(V.make_request(5, 1).hop_s, 1.0)

    def test_an_engine_name_is_a_short_word(self):
        self.assertTrue(V.ENGINE_NAME_RE.fullmatch("basic") and V.ENGINE_NAME_RE.fullmatch("a" * 24) and V.ENGINE_NAME_RE.fullmatch("b2_c"))
        for bad in ("", "a" * 25, "Basic", "1a", "a b", "a-b", "a\n", "é"):
            self.assertIsNone(V.ENGINE_NAME_RE.fullmatch(bad), bad)

    def test_the_run_of_an_engine_through_the_gate(self):
        chk_run_engine(V)

    def test_progress_ignores_what_is_not_a_fraction_and_counts_nothing_after_a_stop(self):
        chk_progress(V)

    def test_a_blocking_engine_that_is_cancelled_returns_nothing_when_it_is_let_go(self):
        started, release, cancel = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        engine = O.BlockingEngine(started, release)
        gate, permit = live_permit(V)
        box = {}

        def job():
            try:
                box["result"] = V.run_engine(engine, None, V.make_request(10.0), permit, is_cancelled=cancel.is_set)
            except V.VoiceError as e:
                box["error"] = e
        thread = threading.Thread(target=job, daemon=True)
        thread.start()
        self.assertTrue(started.wait(60), "the engine never started")
        cancel.set()
        thread.join(0)                                                                   # it cannot be done: the engine does not look at the stop
        self.assertTrue(thread.is_alive())
        self.assertEqual(box, {})
        release.set()
        thread.join(60)
        self.assertFalse(thread.is_alive())
        self.assertEqual(box["error"].code, "cancelled")
        self.assertNotIn("result", box)
        self.assertEqual(engine.calls, 1)

    def test_a_blocking_engine_whose_confirmation_is_withdrawn_returns_nothing_either(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        engine = O.BlockingEngine(started, release)
        gate, permit = live_permit(V)
        box = {}

        def job():
            try:
                box["result"] = V.run_engine(engine, None, V.make_request(10.0), permit)
            except V.VoiceError as e:
                box["error"] = e
        thread = threading.Thread(target=job, daemon=True)
        thread.start()
        self.assertTrue(started.wait(60))
        self.assertTrue(gate.revoke(KEY))
        release.set()
        thread.join(60)
        self.assertEqual(box["error"].code, "confirmation_withdrawn")
        self.assertNotIn("result", box)

    def test_the_fakes_follow_the_interface(self):
        engine = O.FakeEngine()
        gate, permit = live_permit(V)
        out = V.run_engine(engine, O.FakeAudio(10.0, permit=permit), V.make_request(10.0), permit)
        level, above, pitch = O.scripted_values(50)
        self.assertEqual((out.tracks["sound_level_est"], out.tracks["sound_above_background_est"], out.tracks["pitch_est"]), (tuple(level), tuple(above), tuple(pitch)))
        self.assertEqual((level[:3], above[:3], pitch[:7]), ([-90.0, -89.0, -88.0], [0.0, 0.1, 0.2], [None, 110.0, 120.0, 130.0, 140.0, None, 160.0]))     # by hand
        level, above, pitch = O.scripted_values(100)
        self.assertEqual((level[91], level[90], above[11], above[10], pitch[7], pitch[10]), (-90.0, 0.0, 0.0, 1.0, 100.0, None))


# ---------------------------------------------------------------------------------------------------------------------------------
# the gate
# ---------------------------------------------------------------------------------------------------------------------------------
class GateTests(unittest.TestCase):
    def test_the_whole_flow_and_every_refusal_with_zero_engine_calls_and_zero_decoded_blocks(self):
        chk_gate_flow(V)

    def test_a_permit_lives_from_the_start_to_the_end_of_its_job(self):
        chk_gate_live(V)

    def test_only_so_many_confirmations_are_kept(self):
        chk_gate_records(V)

    def test_a_new_run_of_the_program_starts_with_nothing_confirmed(self):
        gate = V.Gate()
        f = fp(V)
        gate.confirm(KEY, f, V.CONFIRMATION_VERSION)
        fresh = V.Gate()
        self.assertEqual(fresh.state(KEY, f), "none")
        self.assertEqual(fresh.counts(), {"confirm": 0, "authorize": 0, "start": 0, "end": 0, "revoke": 0, "refused": 0})
        with self.assertRaises(V.VoiceError) as cm:
            fresh.authorize(KEY, f, PLACE)
        self.assertEqual(cm.exception.code, "not_confirmed")

    def test_nothing_of_the_key_the_place_or_the_file_is_ever_shown(self):
        gate = V.Gate()
        f = fp(V)
        problems = []
        for call in (lambda: gate.authorize(KEY, f, PLACE), lambda: gate.confirm(KEY, f, 7), lambda: gate.confirm(KEY, f, V.CONFIRMATION_VERSION, "0" * 12)):
            with self.assertRaises(V.VoiceError) as cm:
                call()
            problems.append(str(cm.exception) + repr(cm.exception) + repr(cm.exception.args) + "".join(traceback.format_exception(cm.exception)))
        gate.confirm(KEY, f, V.CONFIRMATION_VERSION)
        permit = gate.authorize(KEY, f, PLACE)
        with self.assertRaises(V.VoiceError) as cm:
            gate.start(permit, fp(V, 2), "D:/CANARY-OTHER/x.wav")
        problems.append(str(cm.exception) + repr(cm.exception))
        problems += [repr(permit), repr(gate.counts()), repr(f.mark())]
        for text in problems:
            for secret in ("CANARY", "walk.wav", KEY):
                self.assertNotIn(secret, text.replace("CANARY-TEXT", ""))

    def test_many_threads_confirming_authorising_starting_and_revoking_leave_a_consistent_gate(self):
        gate = V.Gate()
        files = [fp(V, n) for n in range(3)]
        barrier = threading.Barrier(4)
        problems, started_ok = [], []

        def worker(seed):
            rng = random.Random(seed)
            barrier.wait(60)
            for _ in range(250):
                f = rng.choice(files)
                try:
                    step = rng.randrange(5)
                    if step == 0:
                        gate.confirm(KEY, f, V.CONFIRMATION_VERSION)
                    elif step == 1:
                        gate.revoke(KEY)
                    elif step == 2:
                        gate.state(KEY, f)
                    else:
                        permit = gate.authorize(KEY, f, PLACE)
                        gate.start(permit, f, PLACE)
                        started_ok.append(permit)
                        permit.live()
                        gate.end(permit)
                except V.VoiceError as e:
                    if e.code not in ("not_confirmed", "file_changed", "confirmation_withdrawn"):
                        problems.append(e.code)
                except BaseException as e:                                               # noqa: BLE001
                    problems.append(type(e).__name__)
        threads = [threading.Thread(target=worker, args=(s,), daemon=True) for s in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
            self.assertFalse(t.is_alive(), "a thread did not finish (a deadlock?)")
        self.assertEqual(problems, [])
        self.assertTrue(all(p.live() is False for p in started_ok), "a permit of a finished job is alive")
        counts = gate.counts()
        self.assertEqual(counts["start"], len(started_ok))
        self.assertEqual(counts["end"], len(started_ok))
        gate.clear()
        self.assertEqual(gate.state(KEY, files[0]), "none")

    def test_the_hook_sees_every_step_by_name(self):
        events = []
        gate = V.Gate(hook=events.append)
        f = fp(V)
        gate.confirm(KEY, f, V.CONFIRMATION_VERSION)
        permit = gate.authorize(KEY, f, PLACE)
        gate.start(permit, f, PLACE)
        gate.end(permit)
        gate.revoke(KEY)
        with self.assertRaises(V.VoiceError):
            gate.authorize(KEY, f, PLACE)
        self.assertEqual(events, ["confirm", "authorize", "start", "end", "revoke", "refused"])

    def test_the_text_of_the_confirmation_is_versioned_and_pinned(self):
        self.assertEqual(V.CONFIRMATION_VERSION, 1)
        self.assertIn(V.CONFIRMATION_VERSION, CONFIRMATION_HISTORY)
        self.assertEqual(max(CONFIRMATION_HISTORY), V.CONFIRMATION_VERSION, "a new version needs the old ones kept in the history")
        self.assertEqual(hashlib.sha256(V.CONFIRMATION_TEXT.encode("utf-8")).hexdigest(), CONFIRMATION_HISTORY[V.CONFIRMATION_VERSION],
                         "the words of the confirmation changed: raise CONFIRMATION_VERSION and add the new hash to CONFIRMATION_HISTORY")
        self.assertEqual(V.confirmation_info(), {"version": V.CONFIRMATION_VERSION, "text": V.CONFIRMATION_TEXT})
        text = V.CONFIRMATION_TEXT
        for phrase in ("has agreed", "written down somewhere", "GazeWake cannot check this", "only keeps my confirmation until I close the program", "estimates of the sound level",
                       "does not write down what is said", "does not tell people apart", "may also contain other people's voices", "The results are estimates, not feelings."):
            self.assertIn(phrase, text)
        self.assertEqual(text.count(O.STATIC_CAVEATS[0]), 1)
        self.assertNotIn("con" + "sent", text.lower())

    def test_the_word_the_gate_must_never_use_is_nowhere_in_the_module_or_in_what_it_shows(self):
        word = "con" + "sent"
        self.assertNotIn(word, SOURCE.lower())
        shown = [*V.SENTENCES.values(), *V.STATE_TEXT.values(), V.CONFIRMATION_TEXT, V.EXPERIMENTAL_TEXT, V.ALIGNMENT_HINT, *(t.description for t in V.TRACKS)]
        self.assertFalse([s for s in shown if word in s.lower()])


class Fingerprints(unittest.TestCase):
    def test_the_blocks_the_reads_and_what_is_seen(self):
        chk_fingerprint(V)

    def test_a_real_file_through_its_handle(self):
        with tempfile.TemporaryDirectory(prefix="gw_voice_fp_", ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "a.bin"
            data = bytearray(random.Random(11).randrange(256) for _ in range(200_000))
            path.write_bytes(bytes(data))
            os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_123_456_789))
            with open(path, "rb") as handle:
                first = V.fingerprint_of(handle)
                st = os.fstat(handle.fileno())
            self.assertEqual((first.size, first.mtime_ns), (200_000, st.st_mtime_ns))
            self.assertEqual(first.mtime_ns // 1_000_000, 1_700_000_000_123)             # (the file system may round the last digits)
            with open(path, "rb") as handle:
                self.assertEqual(V.fingerprint(handle, 200_000, st.st_mtime_ns), first)
                self.assertEqual(V.fingerprint_of(handle), first)                         # a handle that was used before: the reads seek
            # the file is replaced by another of the same size and time: the blocks tell (at the first block, the last block and a block in the middle)
            for position in (0, V.block_plan(200_000)[4][0] + 100, 199_999):
                changed = bytearray(data)
                changed[position] ^= 0xFF
                path.write_bytes(bytes(changed))
                os.utime(path, ns=(1_700_000_000_000_000_000, st.st_mtime_ns))
                with open(path, "rb") as handle:
                    other = V.fingerprint_of(handle)
                self.assertEqual((other.size, other.mtime_ns), (first.size, first.mtime_ns))
                self.assertNotEqual(other, first, position)
            # the same bytes with another time, and another size
            path.write_bytes(bytes(data))
            os.utime(path, ns=(1_700_000_000_000_000_000, st.st_mtime_ns + 2_000_000_000))
            with open(path, "rb") as handle:
                later = V.fingerprint_of(handle)
            self.assertEqual(later.digest, first.digest)
            self.assertNotEqual(later, first)
            self.assertNotEqual(later.mark(), first.mark())
            path.write_bytes(bytes(data) + b"x")
            with open(path, "rb") as handle:
                self.assertEqual(V.fingerprint_of(handle).size, 200_001)
            path.write_bytes(b"")
            with open(path, "rb") as handle:
                with self.assertRaises(V.VoiceError) as cm:
                    V.fingerprint_of(handle)
            self.assertEqual(cm.exception.code, "file_invalid")

    def test_a_closed_handle_is_unreadable_and_says_nothing_of_the_file(self):
        with tempfile.TemporaryDirectory(prefix="gw_voice_fp_", ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "secret-name.bin"
            path.write_bytes(b"x" * 5000)
            handle = open(path, "rb")
            handle.close()
            with self.assertRaises(V.VoiceError) as cm:
                V.fingerprint_of(handle)
            self.assertEqual(cm.exception.code, "file_unreadable")
            self.assertNotIn("secret-name", str(cm.exception) + repr(cm.exception) + "".join(traceback.format_exception(cm.exception)))

    def test_the_oracle_of_the_blocks_is_itself_right_on_a_few_sizes(self):
        self.assertEqual(O.plan(100), [(0, 100)])
        self.assertEqual(O.plan(4097), [(0, 4096), (4096, 1)])
        self.assertEqual(O.plan(40960), [(i * 4096, 4096) for i in range(10)])
        self.assertEqual(len(O.plan(40961)), 10)
        self.assertEqual(O.plan(1_000_000)[1], (110656, 4096))                           # (1,000,000 - 4096) / 9 = 110,656 exactly
        self.assertEqual(O.plan(1_000_000)[-1], (995904, 4096))


# ---------------------------------------------------------------------------------------------------------------------------------
# the file of numbers, judged by the importer
# ---------------------------------------------------------------------------------------------------------------------------------
class SignalsFile(unittest.TestCase):
    def test_the_text_the_offset_and_the_limits(self):
        chk_csv(V)

    def parse(self, out):
        return signals.parse_signals(out.text.encode("ascii"), "UTC", name=out.filename.rsplit(".", 1)[0])

    def test_the_importer_reads_three_line_tracks_with_the_hedge_in_their_names(self):
        res = validated(V, 60.0, 0.2)                                                      # 300 frames
        out = V.to_signals_csv(res, start_ns=START_NS, offset_s=7.5)
        parsed = self.parse(out)
        self.assertEqual(parsed.notes, [])
        self.assertEqual(parsed.rows, 300)
        self.assertEqual(len(parsed), 3)
        level, above, pitch = O.scripted_values(300)
        for track, want, label, unit in zip(parsed, (level, above, pitch), ("sound_level_est", "sound_above_background_est", "pitch_est"), ("dBFS", "0-1", "Hz")):
            self.assertEqual((track.kind, track.dt_ms, track.label, track.unit, track.align), ("line", None, label, unit, signals.ALIGN_IMPORTED), label)
            self.assertEqual(track.id, f"sig_sound_estimates_{label}")
            self.assertEqual(track.group, "Imported: sound_estimates")
            self.assertEqual(track.description, f'Column "{label} [{unit}]" of the imported file "sound_estimates".')
            self.assertEqual(len(track.v), 300)
            for got, exp in zip(track.v, want):
                if exp is None:
                    self.assertTrue(math.isnan(got))
                else:
                    self.assertEqual(got, float(O.quantised(exp, V.TRACK_BY_ID[label].decimals)))
        self.assertEqual(list(parsed.t_ns[:3]), [START_NS + 7_500_000_000 + i * 200_000_000 for i in range(3)])
        self.assertEqual(parsed.t_ns[-1], START_NS + 7_500_000_000 + 299 * 200_000_000)
        self.assertEqual(O.name_problems([t.label for t in parsed]), [])
        self.assertEqual(O.name_problems([parsed.stem], hedge=False), [])

    def test_the_unaligned_file_says_so_in_the_stem_the_alignment_entry_and_the_group(self):
        out = V.to_signals_csv(validated(V, 10.0), start_ns=START_NS, offset_s=None)
        parsed = self.parse(out)
        self.assertEqual(parsed.stem, "sound_estimates_unaligned")                       # display_stem kept it: it does not look like an identifier
        self.assertEqual(signals.display_stem(V.CSV_STEM_UNALIGNED), V.CSV_STEM_UNALIGNED)
        self.assertEqual(signals.display_stem(V.CSV_STEM), V.CSV_STEM)
        for t in parsed:
            self.assertEqual(t.group, "Imported: sound_estimates_unaligned")
            self.assertIn("unaligned", t.group)
            self.assertIn("estimate", t.group)
            self.assertEqual(t.t_ns[0], START_NS)
        self.assertEqual(self.parse(V.to_signals_csv(validated(V, 10.0), start_ns=START_NS, offset_s=0.0)).stem, "sound_estimates")

    def test_the_alignment_entry_of_a_file_on_disk_says_unaligned_and_the_warning_lives_only_in_the_file_name(self):
        from gazewake import session
        unaligned = V.to_signals_csv(validated(V, 10.0), start_ns=START_NS, offset_s=None)
        aligned = V.to_signals_csv(validated(V, 10.0), start_ns=START_NS, offset_s=2.0)
        with tempfile.TemporaryDirectory(prefix="gw_voice_entry_", ignore_cleanup_errors=True) as tmp:
            for name, text, expected in ((unaligned.filename, unaligned.text, 'Imported file "sound_estimates_unaligned"'),
                                         ("sound_estimates_unaligned (1).csv", unaligned.text, 'Imported file "sound_estimates_unaligned (1)"'),      # a copy that the browser renamed
                                         (aligned.filename, aligned.text, 'Imported file "sound_estimates"'),
                                         ("walk.csv", unaligned.text, 'Imported file "walk"')):                                                      # a file the person renamed: the warning is gone
                path = Path(tmp) / name
                path.write_bytes(text.encode("ascii"))
                parsed = signals.parse_signals(path, "UTC")                                  # the way Session._attach_signals reads a file on disk
                self.assertEqual(parsed.stem, session._stem_of(path))
                label, subject = session._source_names(session.IMPORTED + parsed.stem)
                self.assertEqual(label, expected, name)
                self.assertEqual("unaligned" in label, "unaligned" in name, name)
                self.assertEqual(subject, f'The imported file "{parsed.stem}"')

    def test_a_series_with_no_number_loses_its_column_with_a_note_and_the_file_stays_valid(self):
        req = V.make_request(10.0)
        level, above, _ = O.scripted_values(50)
        res = V.validate_result(req, V.EngineResult(0.2, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": [None] * 50}))
        parsed = self.parse(V.to_signals_csv(res, start_ns=START_NS, offset_s=1.0))
        self.assertEqual([t.label for t in parsed], ["sound_level_est", "sound_above_background_est"])
        self.assertEqual(parsed.notes, ['The column "pitch_est" has no numbers, so it is not used.'])
        self.assertTrue(all(t.kind == "line" for t in parsed))

    def test_the_largest_legal_file_is_accepted_by_the_importer_in_one_piece(self):
        res = validated(V, V.MAX_AUDIO_S, 0.1)                                             # 198,000 frames: 5.5 hours at the shortest step
        self.assertEqual(res.n_frames, 198000)
        out = V.to_signals_csv(res, start_ns=START_NS, offset_s=None)
        self.assertLess(len(out.text), signals.MAX_BYTES // 4)
        parsed = self.parse(out)
        self.assertEqual((parsed.rows, len(parsed), parsed.notes), (198000, 3, []))
        self.assertTrue(all(t.kind == "line" for t in parsed))
        self.assertEqual(parsed.t_ns[-1] - parsed.t_ns[0], 197999 * 100_000_000)
        self.assertLessEqual(parsed.rows * len(parsed), signals.MAX_CELLS)

    def test_one_frame_is_a_file_too(self):
        res = V.validate_result(V.make_request(0.05), V.EngineResult(0.2, {"sound_level_est": [-30.0], "sound_above_background_est": [0.5], "pitch_est": [200.0]}))
        parsed = self.parse(V.to_signals_csv(res, start_ns=START_NS, offset_s=0))
        self.assertEqual((parsed.rows, len(parsed)), (1, 3))

    def test_the_text_of_the_file_never_names_a_file_a_path_or_a_key(self):
        out = V.to_signals_csv(validated(V, 10.0), start_ns=START_NS, offset_s=1.5)
        for secret in ("CANARY", KEY, ":/", "\\\\", ".wav", "Users"):
            self.assertNotIn(secret, out.text.replace("\r\n", "\n").replace("\n", " ") + out.filename)
        self.assertEqual(set(out.text) - set("0123456789.,-\r\n _[]/ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"), set())


# ---------------------------------------------------------------------------------------------------------------------------------
# the oracles themselves
# ---------------------------------------------------------------------------------------------------------------------------------
class OraclesAreRight(unittest.TestCase):
    """The oracles judge other people's code: they are checked against closed forms, and the module is never used to check them."""

    def test_the_level_of_a_sine_by_summation_agrees_with_its_closed_form(self):
        for amp in (1.0, 0.5, 0.1, 1e-3):
            for freq in (220.0, 997.0):
                samples = O.sine(freq, amp, 1.0, 16000)
                self.assertAlmostEqual(O.dbfs(samples), O.sine_dbfs(amp), delta=0.01, msg=(amp, freq))
        self.assertAlmostEqual(O.sine_dbfs(1.0), -3.0103, places=3)                       # a full-scale sine is 3 dB below a full-scale square wave
        self.assertEqual(O.dbfs([0.0] * 100), -120.0)
        self.assertAlmostEqual(O.dbfs([1.0, -1.0] * 50), 0.0, places=9)
        self.assertAlmostEqual(O.dbfs([32768.0 / 2] * 10, full_scale=32768.0), -6.0206, places=3)

    def test_the_tone_generator_has_the_frequency_the_amplitude_and_the_length_it_says(self):
        self.assertAlmostEqual(max(O.sine(250.0, 0.8, 0.5, 8000)), 0.8, places=9)                 # period 32 samples: sample 8 is the peak
        samples = O.sine(250.0, 0.8, 0.5, 8000, phase=0.3)
        self.assertEqual(len(samples), 4000)
        crossings = sum(1 for a, b in zip(samples, samples[1:]) if a < 0 <= b)
        self.assertEqual(crossings, 125)                                                   # 250 Hz for half a second: 125 periods
        self.assertEqual(O.noise(4, 10, 0.5), O.noise(4, 10, 0.5))
        self.assertNotEqual(O.noise(4, 10, 0.5), O.noise(5, 10, 0.5))
        self.assertTrue(all(-0.5 <= x < 0.5 for x in O.noise(1, 1000, 0.5)))
        b = O.buzz(120.0, 0.7, 0.25, 16000)
        self.assertEqual(len(b), 4000)
        self.assertAlmostEqual(max(abs(x) for x in b), 0.7, places=9)

    def test_the_brute_force_pitch_finds_a_tone_and_a_buzz_and_nothing_in_silence(self):
        for freq in (100.0, 150.0, 220.0, 300.0, 400.0):
            samples = O.sine(freq, 0.5, 0.04, 16000)
            found, strength = O.pitch_bruteforce(samples, 16000, 75.0, 450.0)
            self.assertAlmostEqual(found / freq, 1.0, delta=0.02, msg=freq)               # a whole lag at 16 kHz: within 2 %
            self.assertGreater(strength, 0.9)
        for f0 in (110.0, 200.0):
            found, strength = O.pitch_bruteforce(O.buzz(f0, 0.5, 0.06, 16000), 16000, 75.0, 450.0)
            self.assertAlmostEqual(found / f0, 1.0, delta=0.02, msg=f0)
        self.assertEqual(O.pitch_bruteforce([0.0] * 400, 16000, 75.0, 400.0), (None, 0.0))
        found, strength = O.pitch_bruteforce(O.noise(2, 640, 0.5), 16000, 75.0, 400.0)
        self.assertLess(strength, 0.4)                                                      # seeded white noise has no clear pitch

    def test_the_exact_decimal_oracle_rounds_half_even_on_the_binary_value(self):
        self.assertEqual(str(O.quantised(0.125, 2)), "0.12")                              # exactly half: to even
        self.assertEqual(str(O.quantised(0.375, 2)), "0.38")
        self.assertEqual(str(O.quantised(2.675, 2)), "2.67")                              # the binary value of 2.675 is a hair below it
        self.assertEqual(str(O.quantised(-23.456, 2)), "-23.46")
        self.assertEqual(str(O.quantised(5, 1)), "5.0")

    def test_the_csv_oracle_finds_what_is_wrong_with_a_file(self):
        good = validated(V, 1.0, 0.2, {"sound_level_est": [-1.0] * 5, "sound_above_background_est": [0.5] * 5, "pitch_est": [None, 100.0, 100.0, 100.0, 100.0]})
        text = V.to_signals_csv(good, start_ns=START_NS, offset_s=None).text
        cols = ([-1.0] * 5, [0.5] * 5, [None, 100.0, 100.0, 100.0, 100.0])
        self.assertEqual(O.csv_problems(text, columns=cols, first_ns=START_NS, hop_ms=200), [])
        for broken in (text.replace("\r\n", "\n"), text.replace("pitch_est", "pitch"), text.replace("100.0", "100", 1), text.replace("0.5", "5e-1", 1), text.replace("0.5,\r\n", "0.5,nan\r\n", 1),
                       text.replace("1700000000200000000", "1700000000200000001"), text.rstrip("\r\n"), text + "1,2,3,4\r\n"):
            self.assertNotEqual(O.csv_problems(broken, columns=cols, first_ns=START_NS, hop_ms=200), [], broken[:90])
        self.assertNotEqual(O.csv_problems(text, columns=cols, first_ns=START_NS + 1, hop_ms=200), [])
        self.assertNotEqual(O.csv_problems(text, columns=cols, first_ns=START_NS, hop_ms=100), [])
        wrong = ([-1.0] * 5, [0.5] * 5, [100.0] * 5)
        self.assertNotEqual(O.csv_problems(text, columns=wrong, first_ns=START_NS, hop_ms=200), [])


# ---------------------------------------------------------------------------------------------------------------------------------
# wording
# ---------------------------------------------------------------------------------------------------------------------------------
class Wording(unittest.TestCase):
    def test_words_that_contain_a_banned_word_but_are_not_it_pass(self):
        for text in O.KNOWN_GOOD:
            self.assertEqual(O.wording_problems(text), [], text)

    def test_every_known_bad_string_fails_by_the_rule_that_is_named_for_it(self):
        for rule, texts in O.KNOWN_BAD.items():
            for text in texts:
                hits = {name for name, _ in contract.banned_hits(text, O.RULES)}
                self.assertIn(rule, hits, f"{text!r} should be caught by the rule {rule!r}, it was caught by {sorted(hits)}")
                self.assertNotEqual(O.wording_problems(text), [], text)

    def test_every_alternative_of_every_rule_of_the_addon_has_a_known_bad_word_of_its_own_and_none_can_be_dropped_unseen(self):
        for rule in O.VOICE_RULES:
            alts = O.alternatives(rule.pattern)
            self.assertTrue(alts and all(alts), rule.name)
            for alt in alts:
                witnesses = [w for w in O.KNOWN_BAD[rule.name] if re.fullmatch(alt, w, re.I) and not any(re.fullmatch(o, w, re.I) for o in alts if o != alt)]
                self.assertTrue(witnesses, f"no known-bad word that only the alternative {alt!r} of the rule {rule.name!r} catches: add one to KNOWN_BAD")
                reduced = contract.BannedRule(rule.name, "|".join(o for o in alts if o != alt) or "(?!)", rule.reason)
                for w in witnesses:
                    self.assertNotEqual(O.wording_problems(w), [], f"{w!r} was not caught by the lint ({alt!r} of {rule.name!r})")
                shows = [w for w in witnesses if contract.banned_hits(w, (reduced,)) == []]
                self.assertTrue(shows, f"every word of {witnesses} is also caught without the alternative {alt!r} of {rule.name!r}: none of them shows that the alternative is there")

    def test_the_alternatives_of_a_pattern_are_split_outside_brackets_groups_and_escapes_only(self):
        self.assertEqual(O.alternatives("a|b(c|d)|[|]x|e\\|f|g"), ["a", "b(c|d)", "[|]x", "e\\|f", "g"])
        self.assertEqual(O.alternatives("single"), ["single"])
        self.assertEqual(O.alternatives("(?:a|b)|c"), ["(?:a|b)", "c"])
        self.assertEqual(len(O.alternatives(O.VOICE_RULES[1].pattern)), 10)                      # the speaker rule: the number of its words, written here

    def test_the_one_denylist_object_of_the_other_test_files_says_what_the_oracle_says(self):
        for good in O.KNOWN_GOOD:
            self.assertIsNone(O.BANNED.search(good), good)
        for texts in O.KNOWN_BAD.values():
            for bad in texts:
                self.assertIsNotNone(O.BANNED.search(bad), bad)
        self.assertIsNotNone(O.BANNED.search("the person's consent"))                               # (not the word, anywhere)

    def test_the_lint_matches_whole_words_only(self):
        self.assertEqual(O.wording_problems(["a loudspeaker", "loudspeakers", "client", "confidential", "families", "mispronounced", "an application", "address"]), [])
        for bad in ("the speaker", "Speaker", "SPEAKER", "the speakers", "a transcript.", "(transcript)", "speaker-id", "speaker_id", "SpeakerId", "emotion;", "'emotion'"):
            self.assertNotEqual(O.wording_problems(bad), [], bad)

    def test_the_one_exemption_is_exactly_one_sentence(self):
        sentence = O.STATIC_CAVEATS[0]
        self.assertEqual(O.STATIC_CAVEATS, ("The results are estimates, not feelings.",))
        self.assertEqual(O.wording_problems(sentence), [])
        self.assertEqual(O.wording_problems("Some words. " + sentence + " More words."), [])
        self.assertNotEqual(O.wording_problems("The results are estimates, not feelings, of the person."), [])
        self.assertNotEqual(O.wording_problems("The results are estimates, not feelings"), [])
        self.assertNotEqual(O.wording_problems("They show the feelings of the person."), [])
        self.assertNotEqual(O.wording_problems(sentence + " It shows how the person felt."), [])
        self.assertNotEqual(O.wording_problems(sentence, exempt=()), [])

    def test_every_sentence_label_and_description_of_the_module_passes(self):
        shown = [*V.SENTENCES.values(), *V.STATE_TEXT.values(), V.EXPERIMENTAL_TEXT, V.ALIGNMENT_HINT, V.CSV_HEADER, V.CSV_STEM, V.CSV_STEM_UNALIGNED,
                 *(t.label for t in V.TRACKS), *(t.description for t in V.TRACKS), *(t.header for t in V.TRACKS), *V.TRACK_IDS, V.CONFIRMATION_TEXT]
        self.assertEqual(O.wording_problems(shown), [])
        self.assertEqual(O.wording_problems(V.CONFIRMATION_TEXT, exempt=()) != [], True)                          # without the exemption the one sentence is a hit
        self.assertEqual(O.hedge_problems([*V.STATE_TEXT.values(), *(t.description for t in V.TRACKS), V.ALIGNMENT_HINT]), [])

    def test_every_string_in_the_source_passes_too_docstrings_included(self):
        tree = ast.parse(SOURCE)
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertGreater(len(strings), 80)
        self.assertEqual(O.wording_problems(strings), [])

    def test_the_names_rule_works_both_ways(self):
        self.assertEqual(O.name_problems(["sound_level_est", "pitch_est [Hz]"]), [])
        self.assertEqual(len(O.name_problems(["voice_level_est"])), 1)
        self.assertEqual(len(O.name_problems(["sound_activity_est"])), 1)
        self.assertEqual(len(O.name_problems(["sound_level"])), 1)
        self.assertEqual(O.name_problems(["sound_level"], hedge=False), [])


# ---------------------------------------------------------------------------------------------------------------------------------
# the source guard, purity, dormancy
# ---------------------------------------------------------------------------------------------------------------------------------
class SourceGuard(unittest.TestCase):
    def test_every_forbidden_mention_is_found_and_clean_code_passes(self):
        planted = {"import socket": "socket", "import socket as s": "socket", "from socket import socket": "socket", "import subprocess": "subprocess", "from subprocess import run": "subprocess",
                   "import urllib.request": "urllib", "from urllib import parse": "urllib", "import http.client": "http.client", "from http import client": "http",
                   "from . import zipmember": "zipmember", "from gazewake import zipmember": "zipmember", "from .zipmember import open_member": "zipmember",
                   "import gazewake.zipmember as z": "zipmember", "x = session.video": "session.video", "x = self.session.video.url": "session.video", "x = neon.video": "neon.video",
                   "name = 'clip.mp4'": ".mp4", "name = 'CLIP.MP4'": ".mp4", "# the scene video, session.video": "session.video", "# opens a socket": "socket",
                   "def f():\n    '''uses subprocess'''": "subprocess", "import importlib\nimportlib.import_module(name)": "import_module", "__import__(name)": "__import__",
                   "import importlib\nimportlib.import_module(name='x' + y)": "import_module", "__import__('urllib.request')": "urllib",
                   "import importlib\nimportlib.import_module('http.client')": "http.client",
                   "exec('1')": "exec", "eval('1')": "eval", "compile('1', 'f', 'eval')": "compile", "import importlib\nimportlib.import_module('socket')": "socket",
                   "# urllib": "urllib", "x = 'urllib'": "urllib", "# see http.client": "http.client", "x = 'http . client'": "http.client", "# a zipmember": "zipmember",
                   "x = 'neon . video'": "neon.video", "# a subprocess": "subprocess"}
        for source, token in planted.items():
            with self.subTest(source):
                problems = O.source_problems(source + "\n", "planted.py")
                self.assertTrue(problems, source)
                self.assertTrue(any(token in p for p in problems), (source, problems))
        for clean in ("import os\nimport re\nimport math\nx = 1", "import re\nrx = re.compile('x')\nx = obj.eval(1)", "from . import timeutil", "import threading\nfrom dataclasses import dataclass",
                      "import array\nimport hashlib\nimport struct\ndef f(video): return video", "text = 'the scene video is never read'", "# the sound of a websocket", "import http_like",
                      "x = 'subprocesses'", "x = 'mp4box'", "import os.path as p", "__import__('os')",
                      "import importlib\nm = importlib.import_module('gazewake.voice_basic')", "import importlib\nm = importlib.import_module(name='gazewake.voice_basic')"):
            with self.subTest(clean):
                self.assertEqual(O.source_problems(clean + "\n", "clean.py"), [], clean)
        self.assertEqual(O.source_problems("import re\nrx = re.compile('x')\n", "ok.py"), [])
        self.assertEqual(O.source_problems("import math\n", "ok.py"), [])
        self.assertEqual(len(O.source_problems("def broken(:\n", "bad.py")), 1)

    def test_the_guard_finds_the_files_of_the_add_on_by_their_names_and_the_real_ones_are_clean(self):
        files = O.voice_module_files(ROOT)
        self.assertIn("gazewake/voice.py", files)
        self.assertTrue(all(f.startswith("gazewake/voice") or f.startswith("gazewake/api_voice") for f in files))
        self.assertEqual(O.tree_problems(ROOT), {}, "a voice module mentions something it must not")

    def test_a_planted_module_in_a_copy_of_the_tree_is_found_without_being_listed_anywhere(self):
        with tempfile.TemporaryDirectory(prefix="gw_voice_guard_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "gazewake").mkdir()
            for name in ("voice.py", "voice_wav.py", "voice_basic.py", "api_voice.py", "api_voice_extra.py", "other.py"):
                (root / "gazewake" / name).write_text("import re\n", encoding="utf-8")
            self.assertEqual(O.tree_problems(root), {})
            self.assertEqual(O.voice_module_files(root), ["gazewake/api_voice.py", "gazewake/api_voice_extra.py", "gazewake/voice.py", "gazewake/voice_basic.py", "gazewake/voice_wav.py"])
            (root / "gazewake" / "voice_later.py").write_text("from . import zipmember\n", encoding="utf-8")
            (root / "gazewake" / "api_voice_x.py").write_text("v = session.video\n", encoding="utf-8")
            (root / "gazewake" / "other.py").write_text("import socket\n", encoding="utf-8")                 # not a voice module: not this guard's business
            self.assertEqual(sorted(O.tree_problems(root)), ["gazewake/api_voice_x.py", "gazewake/voice_later.py"])


class Purity(unittest.TestCase):
    ALLOWED_IMPORTS = {"__future__", "array", "hashlib", "math", "os", "re", "struct", "threading", "types", "dataclasses", "typing"}

    def test_the_module_imports_only_what_a_pure_module_needs(self):
        tree = ast.parse(SOURCE)
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "no import of another module of the program")
                found.add((node.module or "").split(".")[0])
        self.assertEqual(found - self.ALLOWED_IMPORTS, set())

    def test_the_only_thing_it_asks_of_the_system_is_fstat_on_a_handle_it_was_given(self):
        tree = ast.parse(SOURCE)
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "os"}
        self.assertEqual(used, {"fstat"})
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertEqual(calls & {"open", "print", "input", "exec", "eval", "compile", "__import__", "breakpoint"}, set())
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertEqual(attrs & {"Thread", "Timer", "write", "write_text", "write_bytes", "mkdir", "makedirs", "open", "time", "monotonic", "perf_counter", "time_ns", "sleep"}, set())

    CHILD = r'''
import io, json, os, sys, threading
events = []
WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_TRUNC", 0)
WATCHED = {"socket.__new__", "socket.connect", "socket.bind", "socket.getaddrinfo", "subprocess.Popen", "os.system", "os.mkdir", "os.rmdir", "os.remove", "os.rename", "os.exec", "os.spawn",
           "os.startfile", "shutil.rmtree", "ctypes.dlopen"}
def hook(name, args):
    if name in WATCHED:
        events.append(name)
    elif name == "open":
        mode = args[1] if len(args) > 1 else None
        flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or flags & WRITE:
            events.append("open for writing")
        if isinstance(args[0], str) and os.path.basename(args[0]).lower().startswith(("features", "voice")) and "gazewake" not in args[0].lower():
            events.append("opened " + os.path.basename(args[0]))
    elif name in ("os.listdir", "os.scandir") and args and isinstance(args[0], str) and os.environ.get("GAZEWAKE_HOME", "?") in args[0]:
        events.append(name + " in the home folder")
sys.addaudithook(hook)
sys.path.insert(0, sys.argv[1])
real_out, real_err = sys.stdout, sys.stderr
sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
import gazewake.voice as voice
printed = sys.stdout.getvalue() + sys.stderr.getvalue()
sys.stdout, sys.stderr = real_out, real_err
print(json.dumps({"printed": printed, "events": events, "threads": threading.active_count(), "cwd": sorted(os.listdir(".")),
                  "loaded": sorted(m for m in sys.modules if m.startswith("gazewake"))}))
'''

    def test_importing_it_makes_nothing_prints_nothing_and_starts_nothing(self):
        with tempfile.TemporaryDirectory(prefix="gw_voice_pure_", ignore_cleanup_errors=True) as tmp:
            home, cwd = Path(tmp) / "home", Path(tmp) / "cwd"
            cwd.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_") and k != "LOCALAPPDATA"}
            env.update(GAZEWAKE_HOME=str(home), TEMP=tmp, TMP=tmp)
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", self.CHILD, str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=120)
            self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)
            report = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertEqual(report["printed"], "")
            self.assertEqual(report["events"], [])
            self.assertEqual(report["threads"], 1)
            self.assertEqual(report["cwd"], [])
            self.assertEqual(report["loaded"], ["gazewake", "gazewake.voice"], "importing voice imported another module of the program")
            self.assertFalse(home.exists(), "a folder was made")


class Dormancy(unittest.TestCase):
    """With the switch off nothing imports the module (the dormancy of the whole add-on is tested in the tests of its routes; this is the part that belongs to this file)."""
    CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from gazewake import features, routes, server
print(json.dumps({"on": sorted(n for n in features.OPTIONAL_FEATURES if features.enabled(n)), "voice": sorted(m for m in sys.modules if "voice" in m),
                  "routes": sorted(routes.FEATURES)}))
'''

    def run_child(self, tmp, env_extra=None, home_files=None):
        home = Path(tmp) / "home"
        if home_files:
            home.mkdir()
            for name, data in home_files.items():
                (home / name).write_bytes(data)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_") and k != "LOCALAPPDATA"}
        env.update(GAZEWAKE_HOME=str(home), TEMP=tmp, TMP=tmp, **(env_extra or {}))
        cwd = Path(tmp) / "cwd"
        cwd.mkdir(exist_ok=True)
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", self.CHILD, str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=120)
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_with_the_switch_off_or_unreadable_the_module_is_not_imported(self):
        cases = {"nothing set": ({}, None), "another feature": ({"GAZEWAKE_FEATURES": "stimulus"}, None),
                 "malformed file": ({}, {"features.txt": "# voice \u00e9\n".encode("latin-1") + b"voice"}), "binary file": ({}, {"features.txt": bytes(range(256))}),
                 "oversize file": ({}, {"features.txt": b"# " + b"x" * 9000 + b"\nvoice"}), "comment only": ({}, {"features.txt": b"# voice\n"}), "a similar word": ({"GAZEWAKE_FEATURES": "voices"}, None)}
        for name, (env_extra, files) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory(prefix="gw_voice_off_", ignore_cleanup_errors=True) as tmp:
                report = self.run_child(tmp, env_extra, files)
                self.assertNotIn("voice", report["on"], name)
                self.assertEqual(report["voice"], [], f"{name}: the module was imported while the switch was off")
                self.assertNotIn("voice", report["routes"])
                self.assertFalse(any((Path(tmp) / "cwd").iterdir()))


class RepositoryRules(unittest.TestCase):
    def test_the_files_pass_the_data_check_that_runs_before_every_commit(self):
        for rel in ("gazewake/voice.py", "tests/voice_oracle.py", "tests/test_voice.py"):
            data = (ROOT / rel).read_bytes()
            self.assertEqual(check_staged.check_file(rel, lambda data=data: data, len(data)), [], rel)
            self.assertLess(len(data), 300_000)

    def test_the_text_form_of_a_format_identifier_is_what_the_check_refuses_and_bytes_are_not(self):
        text_form = "-".join(("00000001", "0000", "0010", "8000", "00aa00389b71"))
        self.assertTrue(check_staged.check_file("x.py", lambda: f'GUID = "{text_form}"\n'.encode()))
        as_bytes = repr(bytes.fromhex("0100000000001000800000aa00389b71")).encode()
        self.assertEqual(check_staged.check_file("x.py", lambda: b"GUID = " + as_bytes + b"\n"), [])
        self.assertTrue(check_staged.check_file("x.py", lambda: b'path = "' + b"C:" + b"\\" + b"Users" + b"\\" + b'x"\n'))

    def test_no_wave_file_is_among_the_files_of_the_add_on(self):
        names = [p.name for p in (ROOT / "tests").iterdir()] + [p.name for p in (ROOT / "gazewake").iterdir()]
        self.assertEqual([n for n in names if n.lower().endswith((".wav", ".m4a", ".mp3", ".mp4"))], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
