"""Tests of gazewake/face.py (the pure core of the Face add-on, planned release 0.13.0): the limits and the plain sentences, the description of a program (manifest), the pattern parser of
tables of numbers, the strict reader of an engine's lines, the 200 ms steps, the saved result, the operator confirmation (the gate) with its void rules, the fingerprint of a file, the
refusal of a copy of the scene video, the wording and the source guard. Synthetic data only (seeded numbers and tables made at test time); no real face, no real recording, no server, no real
clock, no sleep; no absolute timing anywhere.
Expectations are written out by hand (the arithmetic is in a comment) or come from the independent oracles of tests/face_oracle.py, which imports nothing from gazewake: the steps of a list of
lines worked out with exact fractions, the blocks of the fingerprint, the tables in the style of the usual action-unit tables with every column of positions and directions filled with a canary
number. The central checks are also run on MUTATED copies of the module source (class Mutations): each must fail on its mutant, and a mutant counts as caught only when the check says so
(an AssertionError, or a FaceError that the mutant raises where the check wanted none), never when the mutant merely broke.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_face.py
"""
import array
import ast
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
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
import face_oracle as O  # noqa: E402
from gazewake import face as F  # noqa: E402

SOURCE = (ROOT / "gazewake" / "face.py").read_text(encoding="utf-8")
NAN = float("nan")
GIVEN = "2026-11-17T10:00:00Z"
UUID_LIKE = "-".join(("12345678", "1234", "1234", "1234", "123456789abc"))                  # built here: the text of a recording id is what the data check refuses

# every sentence of the module, pinned word for word: a message that is changed (or turned round) must be changed here on purpose
PINNED_SENTENCES = {
    'not_confirmed': 'Please confirm first that the person in the recording has agreed. Until you do, GazeWake does not analyse the face file (it only looks at its size, date and a few small pieces of it, to tell it from other files).',
    'confirmation_voided': 'The earlier confirmation was voided: the file or the program changed. Please confirm again.',
    'file_changed': 'The face file is not the one that was confirmed (it was replaced or changed), so the confirmation no longer applies. Please look at the file again and confirm again.',
    'engine_file_missing': 'A file that the description of the program names was not found in the folder of the program, so the program cannot be used.',
    'engine_changed': 'The program is not the one that was confirmed (its description or its file changed), so the confirmation no longer applies. Please confirm again.',
    'confirmation_withdrawn': 'The confirmation was withdrawn before the analysis was finished. Nothing was kept. Please confirm again.',
    'confirmation_version': 'The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again.',
    'permit_used': 'This analysis was started before. Please ask for a new one.',
    'record_invalid': 'The saved confirmation could not be read, so it does not count. Please confirm again.',
    'request_invalid': 'That request is not valid.',
    'reference_invalid': 'Please type a form or file number of 3 to 80 characters (letters, digits, spaces and - _ . / # :) with at least one digit. Never a name or an email address. This is only a rough check: GazeWake cannot tell a number from a name.',
    'licence_unchecked': 'Please also confirm that the licence of this program, as declared by whoever set it up, allows your use.',
    'scene_video': 'This looks like the scene camera video of a recording. Face analysis is only for a separate face-camera file.',
    'zip_file': 'This is a zip file or the file of a recording, not a face-camera file. Nothing was read.',
    'several_faces': 'The file holds more than one face for the same moments, so GazeWake cannot tell which one belongs to the participant. Nothing was kept.',
    'no_header': 'The file has no line of column names that GazeWake can read.',
    'csv_unreadable': 'The file could not be read as a table of numbers.',
    'no_time_column': 'The file has no column of time that GazeWake can use. It looks for a column called timestamp (in seconds) or t_ms (in milliseconds).',
    'no_columns': 'No column of action-unit numbers was found. GazeWake reads columns called like AU12_r (the strength) or AU12_c (present or not).',
    'no_rows': 'The file holds no line of numbers that GazeWake can use.',
    'time_constant': 'The times in the file do not advance, so the numbers cannot be placed on a time line.',
    'file_too_large': 'The file is bigger than GazeWake reads. Nothing was kept. For a table, write it again with only the columns of the action units (the AU columns) and the time.',
    'too_many_rows': 'The file has more lines of numbers than GazeWake reads. Nothing was kept.',
    'too_many_columns': 'The file has more columns than GazeWake reads. Nothing was kept.',
    'line_too_long': 'A line is longer than GazeWake reads. Nothing was kept.',
    'output_too_big': 'The program sent more than GazeWake accepts. Nothing was kept.',
    'too_many_invalid_lines': 'Too many lines do not follow the agreed format. Nothing was kept.',
    'header_invalid': "The program's list of columns does not follow the agreed format. Nothing was kept.",
    'no_done': 'The program stopped before it said that it was finished. Nothing was kept.',
    'engine_error': 'The program reported an error. Nothing was kept.',
    'time_decreasing': 'The times of the lines go backwards.',
    'time_out_of_range': 'A time is outside what GazeWake accepts.',
    'result_invalid': 'A saved result could not be read, so it was not used.',
    'start_invalid': 'The start time is not a number that GazeWake can use.',
    'fps_invalid': 'The frame rate is not a number between 1 and 240.',
    'manifest_invalid': 'The description of the program is not a list of settings that GazeWake understands.',
    'manifest_unknown_key': 'The description of the program holds a setting that GazeWake does not know.',
    'manifest_protocol': 'The description of the program is for another version of the agreement between GazeWake and programs.',
    'name_invalid': 'The description of the program needs a name of 1 to 80 characters and a version of 1 to 40 characters.',
    'licence_missing': 'The description of the program does not say what its licence is (1 to 200 characters). A program without a licence is not used.',
    'licence_class_invalid': 'The description of the program does not say which kind of licence it has (permissive, copyleft, research-only, commercial or unknown). The program is not used.',
    'kind_unsupported': 'This program makes another kind of numbers than action units, which GazeWake does not accept in this version.',
    'output_unsupported': 'This program writes a file instead of sending its numbers one line at a time, which GazeWake does not run. A table that another program wrote can be put in the face_camera folder.',
    'scale_invalid': 'The scale of the program must be two finite numbers, the first smaller than the second.',
    'command_invalid': 'The command of the program must be a list of 1 to 32 pieces of text, each of 1 to 260 characters without control characters.',
    'command_placeholder': 'A piece of the command mixes text with a placeholder, or names a placeholder that does not exist. A piece is either plain text or exactly one placeholder.',
    'command_first': 'The command must start with {python} or with the name of an .exe file in the folder of the program.',
    'command_extension': 'The command may not start a script of the kind .bat, .cmd, .ps1 or .lnk.',
    'command_path': 'A piece of the command points outside the folder of the program (an absolute path, a network path, a drive letter or two dots).',
    'command_video': 'The command must hold exactly one {video}, the place where GazeWake puts the face file.',
    'placeholder_misplaced': 'A placeholder is used in a place where it does not belong.',
    'idle_invalid': 'The time that the program may stay silent must be more than 0 and at most 600 seconds.',
    'timeout_invalid': 'The time that the program may run must be more than 0 and at most 43200 seconds.',
    'fps_hint_invalid': 'The frame rate hint of the program must be a number between 1 and 240.',
}
PINNED_STATUS = {
    'not_confirmed': 412,
    'confirmation_voided': 412,
    'file_changed': 409,
    'engine_file_missing': 409,
    'engine_changed': 409,
    'confirmation_withdrawn': 409,
    'confirmation_version': 409,
    'permit_used': 409,
    'record_invalid': 412,
    'request_invalid': 400,
    'reference_invalid': 400,
    'licence_unchecked': 412,
    'scene_video': 409,
    'zip_file': 409,
    'several_faces': 409,
    'no_header': 400,
    'csv_unreadable': 400,
    'no_time_column': 400,
    'no_columns': 400,
    'no_rows': 400,
    'time_constant': 400,
    'file_too_large': 413,
    'too_many_rows': 413,
    'too_many_columns': 413,
    'line_too_long': 413,
    'output_too_big': 413,
    'too_many_invalid_lines': 409,
    'header_invalid': 409,
    'no_done': 409,
    'engine_error': 409,
    'time_decreasing': 400,
    'time_out_of_range': 400,
    'result_invalid': 409,
    'start_invalid': 400,
    'fps_invalid': 400,
    'manifest_invalid': 400,
    'manifest_unknown_key': 400,
    'manifest_protocol': 400,
    'name_invalid': 400,
    'licence_missing': 400,
    'licence_class_invalid': 400,
    'kind_unsupported': 400,
    'output_unsupported': 400,
    'scale_invalid': 400,
    'command_invalid': 400,
    'command_placeholder': 400,
    'command_first': 400,
    'command_extension': 400,
    'command_path': 400,
    'command_video': 400,
    'placeholder_misplaced': 400,
    'idle_invalid': 400,
    'timeout_invalid': 400,
    'fps_hint_invalid': 400
}
# the eight caveats, word for word (they travel with the data and are not collapsible)
PINNED_CAVEATS = {
    'movement_only': "The results are estimates of facial movement, not feelings. A person's inner state is often not shown on the face, and the same movement can go with very different ones.",
    'estimates': 'A computer program estimated these numbers from video. They are guesses about facial movement, not measurements of muscles, and different programs give different numbers for the same video. Values are 200 ms averages, so a very short movement may be lost.',
    'unchecked_here': 'Nobody has checked this program against people who rate faces by hand, on recordings like yours. Treat the lines as a first look at the data, not as a finding.',
    'conditions': 'The estimates may be worse when the head turns or moves, when glasses, a hand, hair, a mask or shadows cover the face, in strong sun or low light, with a small or blurry picture, and for some faces more than for others.',
    'scale': 'Each number has the scale of the program that made it (for example 0 to 5 for a strength, or 0 or 1 for present or not). Do not compare numbers between programs or between people. A face at rest may already score above zero.',
    'gaps': 'A gap in a line is a moment with no usable value: no face was found, the program was less than half sure of it (a limit that GazeWake chose: 0.5), no frame fell into the step, or a value could not be used. A still face is not the same as a gap, and gaps are not filled in.',
    'clock': 'The face camera has its own clock. GazeWake placed its start at the start of the recording, but the real difference is not known. Shift it in the Alignment tab only if you know a moment that is visible in both.',
    'privacy': "A face recording and the numbers made from it are personal data. The recording may also contain other people's faces. Keep both with the study's data and share them only as far as the person agreed.",
}
# the table of action units: entered from memory, flagged for review by a person who knows the coding system (FACS_REVIEWED stays False until one has)
PINNED_FACS = {1: 'inner brow raiser', 2: 'outer brow raiser', 4: 'brow lowerer', 5: 'upper lid raiser', 6: 'cheek raiser', 7: 'lid tightener', 9: 'nose wrinkler', 10: 'upper lip raiser', 11: 'nasolabial deepener', 12: 'lip corner puller', 13: 'sharp lip puller', 14: 'dimpler', 15: 'lip corner depressor', 16: 'lower lip depressor', 17: 'chin raiser', 18: 'lip pucker', 20: 'lip stretcher', 22: 'lip funneler', 23: 'lip tightener', 24: 'lip pressor', 25: 'lips part', 26: 'jaw drop', 27: 'mouth stretch', 28: 'lip suck', 41: 'lid droop', 42: 'slit', 43: 'eyes closed', 44: 'squint', 45: 'blink', 46: 'wink'}
PINNED_TEXTS = {
    'CANNOT_CHECK_TEXT': 'GazeWake cannot check that anybody agreed to anything. It only keeps the confirmation of the person who operates it.',
    'REFERENCE_HINT': 'Type a form or file number, never a name or an email address. This is only a rough check: GazeWake cannot tell a number from a name.',
    'NO_ENGINE_TEXT': "GazeWake includes no program that makes estimates of facial movement. A table of numbers that another program wrote can be put in a folder called face_camera, next to the recording's zip file.",
    'FINGERPRINT_NOTE': 'GazeWake notes the size of the face file, the time it was last changed and ten small pieces of its bytes, taken from its start, its middle and its end. A change elsewhere in the file that keeps the size and the time is not detected.',
    'SCENE_LIMIT_TEXT': 'GazeWake refuses a file that is a copy of the scene video of a recording, also under another name. A copy that was converted again to another size or format is not detected.',
    'ENGINE_LIMIT_TEXT': 'GazeWake never gives the scene video to a program. It starts a program as a separate program and cannot stop it from reading other files or from using the network.',
    'RELOAD_NOTE': 'The lines of the face camera appear in the list of signals, under Face camera (estimated), after the page is reloaded. They are not ticked at first.',
    'ALIGN_TEXT': 'The face camera has its own clock. GazeWake placed its start at the start of the recording, but the real difference is not known. Shift it in the Alignment tab only if you know a moment that is visible in both.',
    'FACS_REVIEW_NOTE': 'The names of the action units were entered from memory of the Facial Action Coding System. A person who knows that system has to check them against the manual before anyone relies on them.',
    'STAMP_LIMIT_TEXT': 'The command does not name a file of the program, so a change of the program itself may go undetected; only its description is bound to the confirmation.',
}

# the SHA-256 of the confirmation text of each version: the words of a confirmation may not change without a new version (and a new line here)
CONFIRMATION_HISTORY = {1: "7da73dd689c645d564541e6b3e6039cb17df0d48c33d4d4a057f83779304343c"}

GOOD_MANIFEST = {"protocol": 1, "name": "Engine A", "version": "1.2", "licence": "MIT", "licence_class": "permissive", "kind": "action_units", "scale": [0, 5], "output": "jsonl",
                 "command": ["{python}", "-I", "run.py", "--video", "{video}"], "idle_s": 180, "timeout_s": 14400, "fps_hint": 30}


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers (every one takes the module M, so that the central checks can run on a mutated copy)
# ---------------------------------------------------------------------------------------------------------------------------------
def refused(M, code, fn, *args, **kwargs):
    """Call fn and demand the refusal `code` with its fixed sentence and status; returns the exception."""
    try:
        fn(*args, **kwargs)
    except M.FaceError as e:
        assert e.code == code, f"refused with {e.code!r} instead of {code!r}"
        assert str(e) == M.SENTENCES[code] and e.status == M.STATUS_OF_CODE[code], code
        return e
    except Exception as e:                                                                      # noqa: BLE001 - a refusal is a FaceError: anything else is a failure of the check
        raise AssertionError(f"raised {type(e).__name__} instead of the refusal {code!r}") from None
    raise AssertionError(f"not refused with {code!r}")


def permit_of(M):
    return O.live_permit(M)[1]


def parse(M, text, **kw):
    return M.parse_face_csv(text, permit_of(M), **kw)


def mini(rows, header="timestamp,AU12_r,AU12_c", eol="\n"):
    """A small table from text rows."""
    return eol.join([header, *rows]) + eol


def lines_of(rows, scales, n_r):
    return O.lines_for_oracle(rows, scales, n_r)


def same(a, b, tol=0.0):
    a = a.tolist() if hasattr(a, "tolist") else list(a)
    return O.same_numbers(a, list(b), tol=tol)


def jline(obj):
    return json.dumps(obj).encode("utf-8")


def reader_for(M, header=("AU12_r", "AU12_c"), **kw):
    """(reader, permit, gate) with the hello and header lines fed."""
    gate, permit, _, _ = O.live_permit(M)
    r = M.JsonlReader(permit, **kw)
    r.feed(jline({"type": "hello", "protocol": 1, "engine": "x", "version": "1"}))
    r.feed(jline({"type": "header", "columns": list(header)}))
    return r, permit, gate


def done_line(n):
    return jline({"type": "done", "frames": n})


def row_line(*cells):
    return jline({"type": "row", "r": list(cells)})


class Patched:
    """Set module constants for a moment (a boundary of a limit is tested by moving the limit, not by building a file of 200 MB)."""

    def __init__(self, M, **values):
        self.M, self.values, self.old = M, values, {}

    def __enter__(self):
        for k, v in self.values.items():
            self.old[k] = getattr(self.M, k)
            setattr(self.M, k, v)

    def __exit__(self, *exc):
        for k, v in self.old.items():
            setattr(self.M, k, v)


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_errors(M):
    assert M.FaceError.__mro__[1] is ValueError
    for code in M.CODES:
        e = M.FaceError(code)
        assert str(e) == PINNED_SENTENCES[code] and e.code == code and e.status == PINNED_STATUS[code] and e.void is False, code
    assert M.FaceError("file_changed", void=True).void is True
    assert set(M.CODES) == set(PINNED_SENTENCES) == set(PINNED_STATUS) == set(M.STATUS_OF_CODE) == set(M.SENTENCES)
    assert all(s in (400, 409, 412, 413) for s in M.STATUS_OF_CODE.values())
    # a gate refusal is never 403 or 404 (the page would say 'window was closed')
    assert not any(s in (403, 404) for s in M.STATUS_OF_CODE.values())
    assert M.limits()["bin_ms"] == 200 and M.limits()["max_columns"] == 40 and M.limits()["reference"] == {"min": 3, "max": 80}
    assert (M.BIN_MS, M.MIN_CONFIDENCE, M.SCALE_TOLERANCE, M.MAX_BINS, M.MAX_TIME_S, M.MAX_COLUMNS) == (200, 0.5, 0.02, 200_000, 40_000, 40)
    assert (M.MAX_LINE_BYTES, M.MAX_OUTPUT_BYTES, M.MAX_INVALID_LINES, M.MAX_MESSAGE_CHARS, M.REQUIRE_EVERY) == (8192, 256 * 1024 * 1024, 100, 200, 256)
    assert (M.IDLE_S_MAX, M.TIMEOUT_S_MAX, M.MAX_MANIFEST_BYTES, M.REFERENCE_MIN, M.REFERENCE_MAX, M.MAX_FINGERPRINT_BYTES) == (600, 43200, 16384, 3, 80, 40960)


def chk_binner(M):
    cols = [M.make_column(12, "r"), M.make_column(12, "c")]
    nan = NAN
    # a hand-computed example (steps of 200 ms, half open); each line is (t in microseconds, found, confidence, [strength, presence])
    table = [
        (0, True, 0.9, [1.0, 1]),             # step 0: usable
        (40_000, True, 0.8, [2.0, 1]),        # usable
        (80_000, False, 0.99, [4.0, 1]),      # found = 0: left out
        (199_999, True, 0.5, [3.0, 0]),       # the last microsecond of step 0; confidence exactly one half is usable
        (200_000, True, 0.9, [5.0, 1]),       # exactly on the edge: step 1
        (240_000, True, 0.4999, [4.0, 1]),    # low confidence: left out
        (250_000, None, 1.0, [4.0, 1]),       # not known whether a face was found: left out
        (260_000, True, nan, [4.0, 1]),       # confidence is not a number: left out (and counted)
        (600_000, True, 0.3, [1.0, 1]),       # step 3: only unusable lines
        (610_000, False, 0.9, [2.0, 1]),
        (800_000, True, 1.0, [None, 1]),      # step 4: no number for the strength
        (1_000_000, True, 1.0, [5.09, 1.019]),  # step 5: just inside the tolerance (5.0 +- 0.1 and 1.0 +- 0.02): moved to the end of the scale
        (1_100_000, True, 1.0, [5.11, -0.021]),  # just outside: gaps
    ]
    b = M.Binner(cols)
    for t, found, conf, values in table:
        b.add(t, found, conf, values)
    res = b.finish()
    assert res.first_bin == 0 and res.bin_ms == 200 and res.start_ns == 0
    assert list(res.times_ns) == [0, 200_000_000, 400_000_000, 600_000_000, 800_000_000, 1_000_000_000]
    assert [t.id for t in res.tracks] == ["face_au12_r_est", "face_au12_c_est", "face_usable_est"]
    # step 0: strength (1 + 2 + 3) / 3 = 2.0, presence (1 + 1 + 0) / 3 = 0.667, share 3 usable of 4 lines = 0.75
    # step 1: 5.0, 1.0, share 1 of 4 = 0.25; step 2 has no line: all gaps; step 3: lines but none usable: gaps and share 0.0
    # step 4: strength has no number, presence 1.0, share 1.0; step 5: 5.0 (from 5.09), 1.0 (from 1.019), share 2 of 2
    assert same(res.tracks[0].values, [2.0, 5.0, nan, nan, nan, 5.0]), res.tracks[0].values.tolist()
    assert same(res.tracks[1].values, [0.667, 1.0, nan, nan, 1.0, 1.0]), res.tracks[1].values.tolist()
    assert same(res.tracks[2].values, [0.75, 0.25, nan, 0.0, 1.0, 1.0]), res.tracks[2].values.tolist()
    assert [t.numbers for t in res.tracks] == [3, 4, 5]
    assert res.times_ns is res.tracks[0].times_ns is res.tracks[2].times_ns
    assert (res.rows, res.rows_usable) == (13, 7)
    st = res.stats
    assert (st["rows_unusable"], st["gaps_nonfinite"], st["gaps_range"], st["confidence_bad"], st["duplicate_times"], st["steps"]) == (6, 1, 2, 1, 0, 6), st
    assert any("3 values could not be used" in n for n in res.notes) and any("1 confidence value could not be used" in n for n in res.notes), res.notes
    assert same(res.t_ms(), [0.0, 200.0, 400.0, 600.0, 800.0, 1000.0])
    assert isinstance(res.tracks[0].values, array.array) and res.tracks[0].values.typecode == "d" and res.times_ns.typecode == "q"
    assert [(t.lo, t.hi) for t in res.tracks] == [(0.0, 5.0), (0.0, 1.0), (0.0, 1.0)]

    # the tolerance at its edges: 2 % of the width of the scale (0.1 of 0 to 5, 0.02 of 0 to 1), moved to the end; further out is a gap; never a negative zero
    b = M.Binner(cols)
    for i, (r, c) in enumerate([(5.1 - 1e-9, 1.02 - 1e-9), (5.1 + 1e-9, 1.02 + 1e-9), (-0.1 + 1e-9, -0.02 + 1e-9), (-0.1 - 1e-9, -0.02 - 1e-9), (-0.05, -0.0)]):
        b.add(i * 200_000, True, 1.0, [r, c])
    res = b.finish()
    assert same(res.tracks[0].values, [5.0, nan, 0.0, nan, 0.0]) and same(res.tracks[1].values, [1.0, nan, 0.0, nan, 0.0])
    assert all(math.copysign(1.0, x) == 1.0 for x in res.tracks[0].values if x == x) and all(math.copysign(1.0, x) == 1.0 for x in res.tracks[1].values if x == x)
    lo_ok, hi_ok = M.scale_bounds(0.0, 5.0)
    assert abs(lo_ok + 0.1) < 1e-12 and abs(hi_ok - 5.1) < 1e-12 and M.scale_bounds(0.0, 1.0)[1] > 1.0199999 and M.scale_bounds(-2.0, 2.0)[0] == -2.0 - 0.02 * 4.0

    # a column that never has a number is told in a note and stays all gaps
    b = M.Binner(cols)
    b.add(0, True, 1.0, [1.0, None])
    b.add(200_000, True, 1.0, [2.0, None])
    res = b.finish()
    assert same(res.tracks[1].values, [nan, nan]) and res.tracks[1].numbers == 0 and any("1 column has no number at all" in n for n in res.notes), res.notes

    # one line; the first step is where the first line is (a start at 1.0 s does not make five empty steps); the start of the video adds to every time
    b = M.Binner(cols, start_ns=7_000_000_000)
    b.add(1_000_000, True, 0.75, [2.5, 1])
    res = b.finish()
    assert res.first_bin == 5 and list(res.times_ns) == [7_000_000_000 + 1_000_000_000] and res.tracks[0].values.tolist() == [2.5] and res.tracks[2].values.tolist() == [1.0]
    assert res.start_ns == 7_000_000_000 and res.t_ms().tolist() == [8000.0]

    # the same time twice: both lines are in the same step, counted
    b = M.Binner(cols)
    b.add(500_000, True, 1.0, [1.0, 1])
    b.add(500_000, True, 1.0, [3.0, 1])
    res = b.finish()
    assert res.tracks[0].values.tolist() == [2.0] and res.stats["duplicate_times"] == 1 and any("1 line has the same time as the line before" in n for n in res.notes), res.notes

    # nothing at all
    res = M.Binner(cols).finish()
    assert res.first_bin is None and len(res.times_ns) == 0 and res.rows == 0 and [len(t.values) for t in res.tracks] == [0, 0, 0] and [t.numbers for t in res.tracks] == [0, 0, 0]

    # only unusable lines: gaps (never 0), share 0.0, and the note
    b = M.Binner(cols)
    for i in range(3):
        b.add(i * 70_000, False, 1.0, [1.0, 1])
    res = b.finish()
    assert same(res.tracks[0].values, [nan]) and res.tracks[2].values.tolist() == [0.0]
    assert any("No frame had a usable face" in n for n in res.notes)
    # a confidence of 1.02 is moved to 1; 1.02 and a little more, infinity and nothing are not usable (the first two are not confidences, nothing is nothing)
    b = M.Binner(cols)
    for i, c in enumerate([1.02 - 1e-9, 1.02 + 1e-9, -0.02 + 1e-9, float("inf"), None]):
        b.add(i * 200_000, True, c, [1.0, 1])
    res = b.finish()
    assert same(res.tracks[0].values, [1.0, nan, nan, nan, nan]) and res.stats["confidence_bad"] == 2, res.stats

    # misuse
    b = M.Binner(cols)
    b.add(200_000, True, 1.0, [1.0, 1])
    refused(M, "time_decreasing", b.add, 199_999, True, 1.0, [1.0, 1])
    assert b.accepts(200_000) and not b.accepts(199_999)
    refused(M, "time_out_of_range", b.add, -1, True, 1.0, [1.0, 1])
    refused(M, "time_out_of_range", b.add, 200_000.0, True, 1.0, [1.0, 1])
    refused(M, "time_out_of_range", b.add, True, True, 1.0, [1.0, 1])
    refused(M, "request_invalid", b.add, 300_000, True, 1.0, [1.0])
    refused(M, "request_invalid", b.add, 300_000, 2, 1.0, [1.0, 1])
    refused(M, "request_invalid", b.add, 300_000, "1", 1.0, [1.0, 1])
    last_ok = 200_000 * M.MAX_BINS - 1                                # the last microsecond of the last allowed step
    assert b.accepts(last_ok) and not b.accepts(last_ok + 1)
    refused(M, "time_out_of_range", b.add, last_ok + 1, True, 1.0, [1.0, 1])
    b.add(last_ok, True, 1.0, [4.0, 0])
    res = b.finish()
    assert len(res.times_ns) == M.MAX_BINS - 1 and res.first_bin == 1 and res.times_ns[-1] == (M.MAX_BINS - 1) * 200_000_000 and res.tracks[0].values[-1] == 4.0
    refused(M, "request_invalid", b.add, last_ok, True, 1.0, [1.0, 1])
    refused(M, "request_invalid", b.finish)
    refused(M, "request_invalid", M.Binner, [M.make_column(i, "r") for i in range(1, 42)])        # 41 columns
    refused(M, "request_invalid", M.Binner, [cols[0], cols[0]])                                   # the same id twice
    refused(M, "request_invalid", M.Binner, [M.SHARE_COLUMN])
    refused(M, "request_invalid", M.Binner, ["x"])
    refused(M, "request_invalid", M.Binner, cols, bin_ms=9)
    refused(M, "request_invalid", M.Binner, cols, bin_ms=60_001)
    refused(M, "request_invalid", M.Binner, cols, min_confidence=1.5)
    refused(M, "start_invalid", M.Binner, cols, start_ns=-1)
    refused(M, "start_invalid", M.Binner, cols, start_ns=M.TIME_LIMIT_NS)
    assert len(M.Binner(cols[:1], bin_ms=10).columns) == 1 and len(M.Binner([M.make_column(i, "r") for i in range(1, 41)]).columns) == 40

    # steps of another length and another confidence limit
    b = M.Binner(cols, bin_ms=1000, min_confidence=0.9)
    for t, c, v in [(0, 0.95, 1.0), (500_000, 0.85, 3.0), (999_999, 0.9, 2.0), (1_000_000, 0.9, 5.0)]:
        b.add(t, True, c, [v, 1])
    res = b.finish()
    assert res.tracks[0].values.tolist() == [1.5, 5.0] and res.tracks[2].values.tolist() == [0.667, 1.0] and list(res.times_ns) == [0, 1_000_000_000]
    # a scale end with more than three decimals (a program's own scale, from its manifest): the mean of a step is rounded to three decimals AFTER it was clamped, which passed the end (2.5556 gave 2.556),
    # and the saved result then failed its own strict read-back (the job said 'done', the numbers were set aside). The end itself is the value now, and the result reads back.
    for scale in ((0.0, 2.5556), (0.1234, 5.0), (-0.0006, 5.0), (0.0, 9.9996), (0.0004, 5.0), (0.0, 0.6667), (0.0004, 0.0009)):
        col = M.make_column(12, "r", scale)
        for put in scale:
            b = M.Binner([col])
            b.add(0, True, 1.0, [put])
            res = b.finish()
            got = res.tracks[0].values[0]
            assert got == put and scale[0] <= got <= scale[1], (scale, put, got)
            back = M.result_from_json(json.loads(json.dumps(M.result_to_json(res))))
            assert back.tracks[0].values.tolist() == [put] and back.tracks[0].lo == scale[0] and back.tracks[0].hi == scale[1], (scale, put)
        b = M.Binner([col])
        b.add(0, True, 1.0, [scale[0]])
        b.add(1_000, True, 1.0, [scale[1]])
        mid = b.finish().tracks[0].values[0]
        assert scale[0] <= mid <= scale[1] and abs(mid - (scale[0] + scale[1]) / 2) < 0.0006, (scale, mid)           # (an ordinary mean is only rounded)
    # a value inside the tolerance outside the scale is moved to the end BEFORE the mean (the mean of 5.0 and 3.0, not of 5.09 and 3.0)
    b = M.Binner([M.make_column(12, "r")])
    b.add(0, True, 1.0, [5.09])
    b.add(1_000, True, 1.0, [3.0])
    assert b.finish().tracks[0].values.tolist() == [4.0]


def chk_spacing(M):
    """The frame spacing: a steady rate is not flagged, a rate that varies is; too few lines are not judged."""
    cols = [M.make_column(12, "r")]

    def cumulative(steps):
        out = [0]
        for step in steps:
            out.append(out[-1] + step)
        return out

    def flagged(times_ms):
        b = M.Binner(cols)
        for t in times_ms:
            b.add(round(t * 1000), True, 1.0, [1.0])
        return b.variable_spacing, b.spacing_intervals, b.finish().notes

    assert flagged([i * 40 for i in range(60)])[:2] == (False, 59)
    assert flagged([i * 100 / 3 for i in range(60)])[0] is False                              # 30 frames a second: 33 and 34 ms alternate
    assert flagged([i * 40 + (i % 2) for i in range(60)])[0] is False                         # a little jitter
    varying = flagged(cumulative([[40, 40, 40, 40, 90][i % 5] for i in range(59)]))            # one interval in five is far from the others
    assert varying[0] is True and any("variable frame rate" in n for n in varying[2])
    steady = flagged([i * 40 for i in range(60)])
    assert not any("variable frame rate" in n for n in steady[2])
    assert flagged(cumulative([400 if i % 12 == 0 else 40 for i in range(59)]))[0] is False   # one in twelve: fewer than one in ten
    assert flagged(cumulative([400 if i % 9 == 0 else 40 for i in range(59)]))[0] is True     # one in nine: more than one in ten
    assert flagged(cumulative([7 if i % 2 == 0 else 140 for i in range(18)]))[:2] == (False, 18)    # fewer than 20 intervals are not judged
    assert flagged(cumulative([7 if i % 2 == 0 else 140 for i in range(19)]))[:2] == (False, 19)
    assert flagged(cumulative([7 if i % 2 == 0 else 140 for i in range(20)]))[:2] == (True, 20)     # from 20 on they are
    assert flagged([0, 0, 0])[:2] == (False, 0)                                                # no interval of a millisecond


def chk_csv(M):
    nan = NAN
    # --- a table in the style of the usual tables, with an AU set that is not the one of the wiki prose, columns of positions and directions, and two names that no pattern knows
    rows = O.signal_rows("ramp", 3, 60, n_r=len(O.OTHER_STRENGTH), n_c=len(O.OTHER_PRESENCE))
    text = O.openface_csv(rows, O.OTHER_STRENGTH, O.OTHER_PRESENCE, extra=(O.CANARY_NAME, O.CANARY_GEO_NAME))
    res = parse(M, text)
    ids = [f"face_au{n:02d}_r_est" for n in O.OTHER_STRENGTH] + [f"face_au{n:02d}_c_est" for n in O.OTHER_PRESENCE] + ["face_usable_est"]
    assert [t.id for t in res.tracks] == ids
    assert "face_au28_c_est" in ids and "face_au28_r_est" not in ids and "face_au43_c_est" in ids and "face_au43_r_est" not in ids        # presence only stays presence only
    scales = [(0, 5)] * len(O.OTHER_STRENGTH) + [(0, 1)] * len(O.OTHER_PRESENCE)
    first, bins = O.oracle_bins(lines_of(rows, scales, len(O.OTHER_STRENGTH)), scales)
    steps, cols, share = O.expected_series(first, bins, len(scales))
    assert res.first_bin == first and len(res.times_ns) == len(steps) and res.rows == len(rows)
    for track, expected in zip(res.tracks[:-1], cols):
        assert same(track.values, expected, tol=0.0010001), (track.id, track.values.tolist(), expected)
    assert same(res.tracks[-1].values, share, tol=0.0010001)
    assert [(t.lo, t.hi) for t in res.tracks] == [(0.0, 5.0)] * 7 + [(0.0, 1.0)] * 10                       # each column keeps its own scale
    assert all("strength" in t.unit and "scale 0 to 5" in t.unit for t in res.tracks[:7]) and all("presence" in t.unit and "0 to 1" in t.unit for t in res.tracks[7:16])
    assert all(t.label.endswith("(estimated strength)") for t in res.tracks[:7]) and all(t.label.endswith("(estimated presence)") for t in res.tracks[7:16])
    # no position, direction or unknown column survives: not as a track, not in a note, not as a number, not as a name
    st = res.stats
    assert st["columns_kept"] == 16 and st["columns_geometry"] == 53 + 1 and st["columns_unknown"] == 1 and st["columns_over_limit"] == 0, st
    everything = repr(res) + json.dumps(M.result_to_json(res)) + " ".join(res.notes) + repr(res.stats)
    for canary in (O.CANARY_NUMBER, "7777", O.CANARY_NAME, O.CANARY_GEO_NAME, "canary", "gaze_", "pose_", "lmk", "x_0", "p_scale"):
        assert canary not in everything, canary
    assert any(n.startswith("54 columns about positions or directions of the face") and "never reads them" in n for n in res.notes), res.notes
    assert any(n.startswith("1 column that GazeWake does not know was left out") for n in res.notes)
    assert len({id(t.values) for t in res.tracks}) == len(res.tracks)

    # --- the shape of the header is tolerated: other delimiters, a BOM, line ends, quotes, other capitals and spellings, the time in milliseconds
    base = O.signal_rows("ramp", 4, 30, n_r=2, n_c=1)
    reference = parse(M, O.openface_csv(base, (12, 26), (12,)))
    for kw in ({"sep": ";"}, {"sep": "\t"}, {"bom": True}, {"eol": "\n"}, {"eol": "\r"}, {"spaces": False}, {"geometry": False}):
        other = parse(M, O.openface_csv(base, (12, 26), (12,), **kw))
        assert [t.id for t in other.tracks] == [t.id for t in reference.tracks], kw
        assert all(same(a.values, b.values) for a, b in zip(other.tracks, reference.tracks)) and list(other.times_ns) == list(reference.times_ns), kw
    ms_rows = [dict(r, t=f"{float(r['t']) * 1000:.0f}") for r in base]
    for name in ("t_ms", "Timestamp_MS", "time_ms"):
        in_ms = parse(M, O.openface_csv(ms_rows, (12, 26), (12,), time_name=name))
        assert all(same(a.values, b.values) for a, b in zip(in_ms.tracks, reference.tracks)) and list(in_ms.times_ns) == list(reference.times_ns), name
    r = parse(M, mini(['0.0,1.5,1', '0.1,2.5,0'], header='"Timestamp", "au12_R" ,AU_12_c'))
    assert [t.id for t in r.tracks] == ["face_au12_r_est", "face_au12_c_est", "face_usable_est"] and r.tracks[0].values.tolist() == [2.0] and r.tracks[1].values.tolist() == [0.5]
    r = parse(M, mini(['0.0,1.5'], header="timestamp,au1r"))
    assert r.tracks[0].id == "face_au01_r_est" and r.tracks[0].label == "AU01 inner brow raiser (estimated strength)"
    r = parse(M, "\ufefftimestamp,AU12_r\n0.0,2.0\n")
    assert r.tracks[0].values.tolist() == [2.0]
    r = parse(M, ["timestamp,AU12_r\n", "\n", "   \n", "0.0,2.0\n", ",\n", "0.2,3.0\n"])                      # blank lines and lines of empty cells are no lines
    assert r.rows == 2 and r.tracks[0].values.tolist() == [2.0, 3.0] and r.stats["rows_invalid"] == 0
    r = parse(M, "\n\ntimestamp,AU12_r\n0.0,2.0")                                                              # a leading blank line, no line end at the end
    assert r.rows == 1
    # the strength columns on another scale
    r = parse(M, mini(["0.0,0.9,1"]), scale=(0, 1))
    assert r.tracks[0].values.tolist() == [0.9] and (r.tracks[0].lo, r.tracks[0].hi) == (0.0, 1.0) and "scale 0 to 1" in r.tracks[0].unit and r.tracks[1].unit != r.tracks[0].unit
    r = parse(M, mini(["0.0,6.4,1"]), scale=(0, 7))
    assert r.tracks[0].values.tolist() == [6.4]
    r = parse(M, mini(["0.0,5.0,1"]), scale=(0, 1))
    assert same(r.tracks[0].values, [nan]) and r.stats["gaps_range"] == 1
    refused(M, "scale_invalid", parse, M, mini(["0.0,1,1"]), scale=(1, 1))
    refused(M, "scale_invalid", parse, M, mini(["0.0,1,1"]), scale=(0, float("inf")))
    refused(M, "scale_invalid", parse, M, mini(["0.0,1,1"]), scale=(0,))
    refused(M, "start_invalid", parse, M, mini(["0.0,1,1"]), start_ns=-1)
    assert parse(M, mini(["0.0,1,1"]), start_ns=3_000_000_000).times_ns[0] == 3_000_000_000

    # --- steps: a time on an edge belongs to the later step; the times are exact microseconds (0.6 s is on an edge)
    r = parse(M, mini(["0.199999,1,1", "0.2,2,1", "0.4,3,1", "0.6,4,1", "0.6000004,3,1", "0.799999,5,1"]))
    assert r.first_bin == 0 and r.tracks[0].values.tolist() == [1.0, 2.0, 3.0, 4.0], r.tracks[0].values.tolist()      # the last step: (4 + 3 + 5) / 3, 0.6000004 s is 600000 microseconds
    r = parse(M, mini(["1.2,1,1", "3.0,2,1", "3.6,4,1", "4.2,0.5,1", "8.6,5,1"]))                                  # 1.2 3.0 3.6 4.2 8.6 are on edges: steps 6 15 18 21 43
    assert r.first_bin == 6 and len(r.times_ns) == 38
    assert [(i + 6, v) for i, v in enumerate(r.tracks[0].values.tolist()) if v == v] == [(6, 1.0), (15, 2.0), (18, 4.0), (21, 0.5), (43, 5.0)]
    # a time on the last allowed microsecond and the first one that is too late
    assert parse(M, mini(["8.2,1,1"])).first_bin == 41 and parse(M, mini(["16.4,1,1"])).first_bin == 82         # 8.2 * 1e6 is 8199999.999999999: the time is rounded, not cut
    assert parse(M, mini(["39999.999999,1,1"])).first_bin == M.MAX_BINS - 1
    refused(M, "no_rows", parse, M, mini(["40000,1,1"]))
    refused(M, "no_rows", parse, M, mini(["-0.001,1,1"]))
    r = parse(M, mini(["0.0,1,1", "1e999,1,1"]))
    assert r.rows == 1 and r.stats["rows_invalid"] == 1

    # --- the cells: found and confidence; everything that is not a plain number is a gap and never a string in a track
    r = parse(M, "timestamp,success,confidence,AU12_r,AU12_c\n0.0,1,0.9,2.0,1\n")
    assert r.tracks[0].values.tolist() == [2.0] and r.rows_usable == 1
    odd = ["abc", "1_0", "nan", "inf", "-inf", "1e400", "\u0663", "0x10", "1.5.2", " 2.5 ", ""]
    r = parse(M, mini([f"{0.04 * i:.2f},{cell},1" for i, cell in enumerate(odd)]))
    # steps: 0.00 to 0.16 hold only cells that are no number, 0.20 to 0.36 hold " 2.5 " and no other number, 0.40 holds an empty cell
    assert same(r.tracks[0].values, [nan, 2.5, nan]), r.tracks[0].values.tolist()
    assert r.stats["gaps_nonfinite"] == 10 and all(isinstance(v, float) for t in r.tracks for v in t.values)
    found_cells = ["1", "0", "1.0", "0.0", "true", "FALSE", "TRUE", "2", "yes", "", "-1"]
    r = parse(M, "timestamp,success,AU12_r\n" + "".join(f"{0.04 * i:.2f},{c},1.0\n" for i, c in enumerate(found_cells)))
    assert r.rows == 11 and r.rows_usable == 4                       # a face was found: 1, 1.0, true and TRUE; every other cell says 'not found' or says nothing
    assert r.stats["found_bad"] == 4 and any("4 cells of the column that says whether a face was found could not be read; those lines count as not found." in n for n in r.notes), (r.stats, r.notes)   # 2, yes, nothing, -1
    r = parse(M, "timestamp,success,AU12_r\n" + "".join(f"{0.04 * i:.2f},{c},1.0\n" for i, c in enumerate(["1.000", "1.00", "0.00", "0.000", "1.5"])))
    assert r.rows == 5 and r.rows_usable == 2 and r.stats["found_bad"] == 1 and any("1 cell of the column that says whether" in n for n in r.notes), (r.rows_usable, r.stats)       # 1 and 0 in every plain spelling
    r = parse(M, "timestamp,success,AU12_r\n0.0,1,1.0\n")
    assert r.stats["found_bad"] == 0 and not any("whether a face was found could not be read" in n for n in r.notes)
    # spaces after the commas and quoted cells: the same table as without them
    r = parse(M, 'timestamp, confidence, success, AU12_r\n0.0, "0.9", 1, "1.2"\n0.2, "0.8", "1", "2.0"\n')
    assert r.rows_usable == 2 and r.tracks[0].values.tolist() == [1.2, 2.0] and r.stats["confidence_bad"] == 0, (r.tracks[0].values.tolist(), r.stats)
    # what GazeWake assumed is said: the unit of the times and the scale of the strengths (it cannot check either)
    r = parse(M, "timestamp,AU12_r\n0.0,1.0\n")
    assert any(n == "GazeWake read the times as seconds and the strength columns as numbers from 0 to 5. It cannot check this; if the table uses other units, the lines are not right." for n in r.notes), r.notes
    r = parse(M, "time_ms,AU12_c\n0.0,1\n")
    assert any(n == "GazeWake read the times as milliseconds. It cannot check this; if the table uses other units, the lines are not right." for n in r.notes), r.notes
    r = parse(M, "frame,AU12_r\n1,1.0\n2,2.0\n", fps=25)
    assert any(n == "GazeWake read the strength columns as numbers from 0 to 5. It cannot check this; if the table uses other units, the lines are not right." for n in r.notes), r.notes
    # a table that has one line every half second: most steps hold no line, and the result says that these gaps are not moments without a face
    sparse = parse(M, "timestamp,AU12_r\n" + "".join(f"{0.5 * i:.1f},1.0\n" for i in range(12)) + "5.5,1.0\n5.5,1.0\n")      # (two lines with one time: the duplicate count must not hide the check)
    assert len(sparse.times_ns) == 28 and sum(1 for v in sparse.tracks[-1].values if v != v) == 16 and any("More than half of the 0.2 second steps hold no line at all" in n for n in sparse.notes), sparse.notes
    half = parse(M, "timestamp,AU12_r\n" + "".join(f"{t:.1f},1.0\n" for t in (*(0.2 * k for k in range(9)), 3.8)))             # 20 steps, 10 of them empty: exactly half is not more than half
    assert len(half.times_ns) == 20 and sum(1 for v in half.tracks[-1].values if v != v) == 10 and not any("hold no line at all" in n for n in half.notes)
    over = parse(M, "timestamp,AU12_r\n" + "".join(f"{t:.1f},1.0\n" for t in (*(0.2 * k for k in range(8)), 3.8)))                # 11 of 20: more than half
    assert len(over.times_ns) == 20 and sum(1 for v in over.tracks[-1].values if v != v) == 11 and any("hold no line at all" in n for n in over.notes)
    r = parse(M, "timestamp,AU12_r\n0.0,0.5\n", scale=(0, 1))
    assert any("the strength columns as numbers from 0 to 1." in n for n in r.notes), r.notes
    r = parse(M, "timestamp,AU12_r\n0.0,0.5\n", scale=(-1, 2.5))
    assert any("the strength columns as numbers from -1 to 2.5." in n for n in r.notes), r.notes
    full = parse(M, "timestamp,AU12_r\n" + "".join(f"{0.04 * i:.2f},1.0\n" for i in range(100)))
    assert not any("hold no line at all" in n for n in full.notes)
    holey = parse(M, "timestamp,AU12_r\n" + "".join(f"{0.04 * i:.2f},1.0\n" for i in range(75) if not 25 <= i < 50))     # a one second hole in 3 seconds: 5 of 15 steps are empty, less than half
    assert sum(1 for v in holey.tracks[-1].values if v != v) == 5 and not any("hold no line at all" in n for n in holey.notes)
    r = parse(M, "timestamp,confidence,AU12_r\n" + "".join(f"{0.04 * i:.2f},{c},1.0\n" for i, c in enumerate(["0.5", "0.4999", "0.5000001", "1", "1.019", "1.03", "abc", "", "-0.01", "-0.03"])))
    assert r.rows_usable == 4 and r.stats["confidence_bad"] == 4, (r.rows_usable, r.stats)       # 0.5, 0.5000001, 1 and 1.019 (to 1) are usable; 1.03, abc, nothing and -0.03 are no confidences
    assert any("The file has no column that says whether a face was found" in n for n in r.notes) and not any("no column of confidence" in n for n in r.notes)
    r = parse(M, mini(["0.0,1,1"]))
    assert any("no column of confidence. Every line was treated as fully confident" in n for n in r.notes) and r.rows_usable == 1

    # --- lines that cannot be used: counted, and exactly MAX_INVALID_LINES are allowed
    bad = ["abc,1,1", "-1,1,1", "", "5.0,1,1", "4.0,1,1", "nan,1,1", "0.1", "0.2,1"]
    r = parse(M, mini(["0.0,1,1", *bad, "6.0,1,1"]))
    assert r.rows == 3 and r.stats["rows_invalid"] == 6, (r.rows, r.stats)       # abc, -1, the time before 5.0 (4.0), nan, and two short lines; the empty line is no line
    n_ok = M.MAX_INVALID_LINES
    r = parse(M, mini(["0.0,1,1", *["x,1,1"] * n_ok, "1.0,1,1"]))
    assert r.rows == 2 and r.stats["rows_invalid"] == n_ok and any("100 lines were not used" in n for n in r.notes)
    refused(M, "too_many_invalid_lines", parse, M, mini(["0.0,1,1", *["x,1,1"] * (n_ok + 1), "1.0,1,1"]))
    r = parse(M, mini(["0.0,1,1", "0.5,1,1", "0.2,1,1"]))
    assert r.rows == 2 and r.stats["rows_invalid"] == 1

    # --- what is missing
    refused(M, "no_header", parse, M, "")
    refused(M, "no_header", parse, M, " \n\n \t\n")
    refused(M, "no_rows", parse, M, "timestamp,AU12_r\n")
    refused(M, "no_rows", parse, M, "timestamp,AU12_r\nabc,1\n")
    refused(M, "no_columns", parse, M, "timestamp,gaze_x,x_1\n0.0,1,2\n")
    refused(M, "no_columns", parse, M, "timestamp,AU12\n0.0,1\n")                          # a name without _r or _c has no scale and no meaning
    refused(M, "no_time_column", parse, M, "AU12_r,AU12_c\n1,1\n")
    refused(M, "no_time_column", parse, M, "frame,AU12_r\n1,1\n2,1\n")                      # frame numbers without a frame rate
    refused(M, "no_time_column", parse, M, "time,AU12_r\n0.1,1\n")                          # an unclear name is not a time
    r = parse(M, "frame,AU12_r\n7,1\n8,2\n9,3\n10,4\n", fps=5)                              # 0.2 s per frame: one frame in each step, counted from the first frame
    assert r.tracks[0].values.tolist() == [1.0, 2.0, 3.0, 4.0] and any("worked out from the frame numbers" in n for n in r.notes)
    r = parse(M, "frame,AU12_r\n1,1\n2,2\n3,3\n", fps=25)
    assert list(r.times_ns) == [0] and r.tracks[0].values.tolist() == [2.0]
    r = parse(M, "frame,AU12_r\n3,1\nx,2\n2,9\n4,3\n", fps=25)
    assert r.rows == 2 and r.stats["rows_invalid"] == 2
    for bad_fps in (0, 0.99, 241, float("nan"), float("inf"), True, "25", -5):
        refused(M, "fps_invalid", parse, M, "frame,AU12_r\n1,1\n", fps=bad_fps)
    assert parse(M, "frame,AU12_r\n1,1\n", fps=1).rows == 1 and parse(M, "frame,AU12_r\n1,1\n", fps=240).rows == 1
    r = parse(M, "frame,timestamp,AU12_r\n1,0.0,1\n2,0.2,2\n", fps=25)                       # a time column wins over frame numbers
    assert r.tracks[0].values.tolist() == [1.0, 2.0] and not any("frame numbers" in n for n in r.notes)
    refused(M, "time_constant", parse, M, mini(["1.0,1,1", "1.0,2,1"]))
    refused(M, "time_constant", parse, M, mini(["1.0,1,1", "1.0001,2,1"]))
    assert parse(M, mini(["1.0,1,1"])).rows == 1
    r = parse(M, mini(["1.0,1,1", "1.0,2,1", "1.2,4,1"]))
    assert r.tracks[0].values.tolist() == [1.5, 4.0] and r.stats["duplicate_times"] == 1
    r = parse(M, "timestamp,timestamp_ms,AU12_r\n0.0,0,1\n0.2,200,2\n")
    assert any("More than one column of time" in n for n in r.notes) and r.tracks[0].values.tolist() == [1.0, 2.0]
    r = parse(M, "timestamp,AU12_r,AU12_r,au12_R\n0.0,1,2,3\n")
    assert r.tracks[0].values.tolist() == [1.0] and r.stats["columns_repeated"] == 2 and any("2 repeated columns were left out" in n for n in r.notes)

    # --- more than one face for the same moments is refused (nothing is kept); the same number again is fine
    refused(M, "several_faces", parse, M, "timestamp,face_id,AU12_r\n0.0,0,1\n0.0,1,2\n")
    assert parse(M, "timestamp,face_id,AU12_r\n0.0,0,1\n0.2,0,2\n").rows == 2 and parse(M, "timestamp,face_id,AU12_r\n0.0, 0 ,1\n0.2,0,2\n").rows == 2

    # --- 40 columns are kept, the first ones; the others are counted
    wide = list(range(1, 47))
    text = "timestamp," + ",".join(f"AU{n:02d}_r" for n in wide) + "," + ",".join(f"AU{n:02d}_c" for n in wide) + "\n0.0," + ",".join(["1"] * 92) + "\n"
    r = parse(M, text)
    assert len(r.tracks) == 41 and r.stats["columns_kept"] == 40 and r.stats["columns_over_limit"] == 52 and any("Only the first 40 columns of numbers were kept; 52 more" in n for n in r.notes)
    assert [t.id for t in r.tracks[:3]] == ["face_au01_r_est", "face_au02_r_est", "face_au03_r_est"] and r.tracks[39].id == "face_au40_r_est"
    # the numbers of an action unit are 1 to 46: the others are head and eye movements and are never kept
    r = parse(M, "timestamp,AU00_r,AU47_r,AU51_r,AU61_c,AU99_c,AU46_r,AU01_c\n0.0,1,2,3,4,5,6,7\n")
    assert [t.id for t in r.tracks] == ["face_au46_r_est", "face_au01_c_est", "face_usable_est"] and r.stats["columns_geometry"] == 5


def chk_csv_limits(M):
    # as many cells in the header as allowed, and one more
    n = M.MAX_CSV_COLUMNS
    assert parse(M, "timestamp,AU12_r," + ",".join(["c"] * (n - 2)) + "\n0.0,1\n").rows == 1
    refused(M, "too_many_columns", parse, M, "timestamp,AU12_r," + ",".join(["c"] * (n - 1)) + "\n0.0,1\n")
    # a line of exactly MAX_CSV_LINE_CHARS characters (its line end included) and one more
    top = M.MAX_CSV_LINE_CHARS
    pad = "0.0,1," + "x" * (top - len("0.0,1,") - 1)
    assert len(pad + "\n") == top
    assert parse(M, "timestamp,AU12_r,junk\n" + pad + "\n").rows == 1
    refused(M, "line_too_long", parse, M, "timestamp,AU12_r,junk\n" + pad + "x\n")
    # the size of the file: moved limit
    text = mini(["0.0,1,1", "0.2,2,1"])
    with Patched(M, MAX_CSV_BYTES=len(text)):
        assert parse(M, text).rows == 2
    with Patched(M, MAX_CSV_BYTES=len(text) - 1):
        refused(M, "file_too_large", parse, M, text)
    # the number of lines
    with Patched(M, MAX_ROWS=2):
        assert parse(M, text).rows == 2
        refused(M, "too_many_rows", parse, M, mini(["0.0,1,1", "0.2,2,1", "0.4,3,1"]))
    # a quote that is never closed makes one huge cell over many lines: the reader says so in the fixed words
    refused(M, "csv_unreadable", parse, M, 'timestamp,AU12_r\n"' + "x" * 60_000 + "\n" + "x" * 60_000 + "\n" + "x" * 60_000 + "\n")
    refused(M, "csv_unreadable", parse, M, [b"timestamp,AU12_r\n"])
    refused(M, "csv_unreadable", parse, M, ["timestamp,AU12_r\n", 5])


def chk_csv_fuzz(M):
    """Seeded signals of every class, read by the module and by the oracle's own rules: the same steps, within one unit of the third decimal."""
    for kind in ("constant", "ramp", "spikes", "dropout", "all_nan", "one_row", "duplicates", "gappy", "vfr", "low_conf", "late", "garbage"):
        for seed in range(6):
            n_r, n_c = 2, 1
            rows = O.signal_rows(kind, seed * 7 + len(kind), 45, n_r=n_r, n_c=n_c)
            text = O.openface_csv(rows, (12, 26), (12,))
            scales = [(0, 5)] * n_r + [(0, 1)] * n_c
            oracle_lines = lines_of(rows, scales, n_r)
            res = parse(M, text)
            first, bins = O.oracle_bins(oracle_lines, scales)
            steps, cols, share = O.expected_series(first, bins, len(scales))
            assert res.first_bin == first and len(res.times_ns) == len(steps), (kind, seed)
            assert res.rows == len(oracle_lines), (kind, seed, res.rows, len(oracle_lines))
            for track, expected in zip(res.tracks[:-1], cols):
                assert same(track.values, expected, tol=0.0010001), (kind, seed, track.id, track.values.tolist(), expected)
            assert same(res.tracks[-1].values, share, tol=0.0010001), (kind, seed)
            assert all(isinstance(v, float) for t in res.tracks for v in t.values)
            assert list(res.times_ns) == [(first + i) * 200_000_000 for i in range(len(steps))]
            if kind == "all_nan":
                assert all(t.numbers == 0 for t in res.tracks[:-1]) and any("columns have no number at all" in n for n in res.notes)
            if kind == "dropout":
                assert any(v < 1.0 for v in res.tracks[-1].values)
            back = M.result_from_json(json.loads(json.dumps(M.result_to_json(res))))
            assert all(same(a.values, b.values) for a, b in zip(back.tracks, res.tracks)) and list(back.times_ns) == list(res.times_ns)


def calm(M, fn, *args, **kwargs):
    """('ok', value) or ('refused', code): anything else that a call raises is a failure of the check (a hostile number gets a refusal or an answer, never another kind of error)."""
    try:
        return "ok", fn(*args, **kwargs)
    except M.FaceError as e:
        return "refused", e.code
    except Exception as e:                                                                       # noqa: BLE001
        raise AssertionError(f"{type(e).__name__} instead of a refusal or an answer") from None


def chk_hostile_numbers(M):
    """Whole numbers of hundreds of digits (a line of 8 KB holds thousands) in every place that takes a number: a refusal, a gap or an invalid line, never an OverflowError."""
    digits = "1" + "0" * 400
    for sign in ("", "-"):
        huge = (sign + digits).encode("ascii")
        # --- the lines of a program: time, found, confidence, a value, a progress, a count of frames, a protocol
        def row(*cells):
            return b'{"type": "row", "r": [' + b", ".join(cells) + b"]}"
        one = b"1"
        cases = [("time", row(huge, one, b"0.9", b"1.0", b"1"), "invalid"), ("found", row(b"0", huge, b"0.9", b"1.0", b"1"), "invalid"),
                 ("confidence", row(b"0", one, huge, b"1.0", b"1"), "row"), ("value", row(b"0", one, b"0.9", huge, b"1"), "row"), ("value 2", row(b"0", one, b"0.9", b"1.0", huge), "row"),
                 ("progress", b'{"type": "progress", "done": ' + huge + b"}", "invalid"), ("frames", b'{"type": "done", "frames": ' + huge + b"}", "invalid"),
                 ("message", b'{"type": "error", "message": ' + huge + b"}", "invalid")]
        for label, line, kind in cases:
            r = M.JsonlReader(permit_of(M))
            assert calm(M, r.feed, jline({"type": "header", "columns": ["AU12_r", "AU12_c"]})) == ("ok", M.Event("header", 2)), label
            outcome = calm(M, r.feed, line)
            assert outcome[0] == "ok" and outcome[1].kind == kind, (sign, label, outcome)
        r = M.JsonlReader(permit_of(M))
        assert calm(M, r.feed, b'{"type": "hello", "protocol": ' + huge + b', "engine": "x", "version": "1"}') == ("ok", M.Event("invalid"))
        r = M.JsonlReader(permit_of(M))
        r.feed(jline({"type": "header", "columns": ["AU12_r", "AU12_c"]}))
        r.feed(row(b"0", one, huge, huge, huge))
        r.feed(done_line(1))
        res = calm(M, r.finish)[1]
        assert res.rows == 1 and res.rows_usable == 0 and res.stats["confidence_bad"] == 1, res.stats                # the confidence is no confidence: the line is not usable, and no value was looked at
        r = M.JsonlReader(permit_of(M))
        r.feed(jline({"type": "header", "columns": ["AU12_r", "AU12_c"]}))
        r.feed(row(b"0", one, b"1.0", huge, huge))
        r.feed(done_line(1))
        res = calm(M, r.finish)[1]
        assert res.rows_usable == 1 and res.stats["gaps_nonfinite"] == 2 and same(res.tracks[0].values, [NAN]), res.stats
        # --- the steps
        cols = [M.make_column(12, "r"), M.make_column(12, "c")]
        big = int(sign + digits)
        assert calm(M, M.Binner(cols).add, big, True, 1.0, [1.0, 1]) == ("refused", "time_out_of_range")
        assert calm(M, M.Binner(cols).add, 0, True, big, [1.0, 1]) == ("ok", None)
        assert calm(M, M.Binner(cols).add, 0, True, 1.0, [big, big]) == ("ok", None)
        assert calm(M, M.Binner, cols, start_ns=big) == ("refused", "start_invalid")
        assert calm(M, M.Binner, cols, min_confidence=big) == ("refused", "request_invalid")
        assert calm(M, M.make_column, 12, "r", (0, big)) == ("refused", "scale_invalid") and calm(M, M.make_column, 12, "r", (big, 1)) == ("refused", "scale_invalid")
        # --- a table
        assert calm(M, parse, M, mini(["0.0,1,1"]), scale=(0, big)) == ("refused", "scale_invalid")
        assert calm(M, parse, M, mini(["0.0,1,1"]), start_ns=big) == ("refused", "start_invalid")
        assert calm(M, parse, M, "frame,AU12_r" + chr(10) + "1,1" + chr(10), fps=big) == ("refused", "fps_invalid")
        assert calm(M, parse, M, mini([f"{sign}{digits},1,1"])) == ("refused", "no_rows")                                   # a cell of 401 digits is no number
        ok = calm(M, parse, M, mini([f"0.0,{sign}{'1' * 60},1"]))
        assert ok[0] == "ok" and same(ok[1].tracks[0].values, [NAN]) and ok[1].stats["gaps_range"] == 1                      # 60 digits are a number, and outside every scale
        # --- the description of a program
        for key, code in (("scale", "scale_invalid"), ("idle_s", "idle_invalid"), ("timeout_s", "timeout_invalid"), ("fps_hint", "fps_hint_invalid")):
            value = [0, big] if key == "scale" else big
            res = calm(M, M.validate_manifest, dict(GOOD_MANIFEST, **{key: value}))
            assert res[0] == "ok" and not res[1].usable and res[1].reasons[0][0] == code, (key, res)
        res = calm(M, M.validate_manifest, dict(GOOD_MANIFEST, scale=[big, 5]))
        assert res[0] == "ok" and res[1].reasons[0][0] == "scale_invalid"
        # --- the gate and the file
        b = O.binding(M)
        assert calm(M, M.Gate().confirm, b, big, "Form 12", GIVEN) == ("refused", "confirmation_version")
        assert calm(M, M.Gate().confirm, M.Binding(b.key, M.Fingerprint(5, big, "%064x" % 1)), 1, "Form 12", GIVEN) == ("refused", "request_invalid")
        size_outcome = calm(M, M.Gate().confirm, M.Binding(b.key, M.Fingerprint(big, 5, "%064x" % 1)), 1, "Form 12", GIVEN)
        assert (size_outcome[0] == "ok") if not sign else size_outcome == ("refused", "request_invalid")                       # a size is a size, however large; a negative one is none
        assert calm(M, M.check_reference, big) == ("refused", "reference_invalid")
        assert calm(M, M.block_plan, big) == ("refused", "request_invalid")
        assert calm(M, M.fingerprint, None, big, 0) == ("refused", "request_invalid")
        assert calm(M, M.fingerprint, None, 10, big) == ("refused", "request_invalid")
        assert calm(M, M.record_ident, {"a": big}) == ("ok", M.record_ident({"a": big}))
        # --- a saved result
        wire = {"version": 1, "bin_ms": 200, "start_ns": 0, "first_bin": 0, "n": 1, "scales": {"face_au12_r_est": [0.0, 5.0], "face_usable_est": [0.0, 1.0]},
                "series": {"face_au12_r_est": [1.0], "face_usable_est": [1.0]}, "rows": 1, "rows_usable": 1, "notes": []}
        assert calm(M, M.result_from_json, wire)[0] == "ok"
        for path in (("bin_ms",), ("start_ns",), ("first_bin",), ("n",), ("rows",), ("rows_usable",)):
            d = json.loads(json.dumps(wire))
            d[path[0]] = big
            assert calm(M, M.result_from_json, d) == ("refused", "result_invalid"), path
        for place in (("series", "face_au12_r_est", 0), ("scales", "face_au12_r_est", 1), ("scales", "face_au12_r_est", 0)):
            d = json.loads(json.dumps(wire))
            d[place[0]][place[1]][place[2]] = big
            assert calm(M, M.result_from_json, d) == ("refused", "result_invalid"), place
    # the number of frames a program claims is at most the number of lines that GazeWake reads
    r, *_ = reader_for(M)
    assert calm(M, r.feed, done_line(M.MAX_ROWS)) == ("ok", M.Event("done", M.MAX_ROWS))
    r, *_ = reader_for(M)
    for frames in (M.MAX_ROWS + 1, 2 ** 31, 10 ** 12):
        assert calm(M, r.feed, done_line(frames)) == ("ok", M.Event("invalid")), frames
    assert calm(M, M.block_plan, 2 ** 62)[0] == "ok" and calm(M, M.block_plan, 2 ** 62 + 1) == ("refused", "request_invalid")
    assert calm(M, M.make_column, 1, "r", (0, 1e6)) [0] == "ok" and calm(M, M.make_column, 1, "r", (0, 1e6 + 1)) == ("refused", "scale_invalid") and calm(M, M.make_column, 1, "r", (-1e6, 0))[0] == "ok"
    assert calm(M, M.make_column, 1, "r", (-1e6 - 1, 0)) == ("refused", "scale_invalid")


def chk_stamp(M):
    def command(*pieces):
        res = M.validate_manifest(dict(GOOD_MANIFEST, command=list(pieces) + ["{video}"]))
        assert res.usable, (pieces, res.reasons)
        return res.manifest
    bs = chr(92)
    cases = [
        (("{python}", "-I", "run.py", "--video"), ("run.py",)),
        ((f"bin{bs}Engine.EXE",), (f"bin{bs}Engine.EXE",)),
        (("{python}", "-X", "utf8", "-m", "pkg"), ()),
        (("{python}", "run.py", "--model", "weights.onnx", "--out", "x.py"), ("run.py", "weights.onnx", "x.py")),
        (("{python}", "run.py", "run.py"), ("run.py",)),
        (("{python}", "-x.py", "--w=a.onnx"), ()),
        (("{python}", "run.py."), ("run.py.",)),
        (("{python}", "run.PY "), ("run.PY ",)),
        (("{python}", "run.pyw", "lib.dll", "m.pyd", "z.pyz", "w.pt", "w.pth", "w.tflite", "w.task", "w.pb", "w.h5", "w.ckpt", "w.safetensors"),
         ("run.pyw", "lib.dll", "m.pyd", "z.pyz", "w.pt", "w.pth", "w.tflite", "w.task", "w.pb", "w.h5", "w.ckpt", "w.safetensors")),
        (("{python}", "run.txt", "readme.md", "settings.json", "{engine_dir}"), ()),
        (("{python}", "{engine_dir}", "sub/run.py"), ("sub/run.py",)),
    ]
    for pieces, expected in cases:
        m = command(*pieces)
        assert M.stamp_targets(m) == expected, (pieces, M.stamp_targets(m))
        assert M.stamp_limit(m) == (None if expected else M.STAMP_LIMIT_TEXT)
    assert M.STAMP_EXTENSIONS[:3] == (".exe", ".py", ".pyw") and len(M.STAMP_EXTENSIONS) == 15
    assert "does not name a file of the program" in M.STAMP_LIMIT_TEXT

    m = command("{python}", "run.py", "w.onnx")
    stamp = M.make_engine_stamp(m, [(100, 5), (200, 6)])
    assert stamp == M.EngineStamp(M.manifest_hash(m), 300, 6, "permissive", hashlib.sha256(b"[[100,5],[200,6]]").hexdigest())
    assert M.make_engine_stamp(m, ((100, 5), (200, 6))) == stamp and M.make_engine_stamp(m, [[100, 5], [200, 6]]) == stamp
    others = {"same sum and latest time": [(150, 5), (150, 6)], "swapped order": [(200, 6), (100, 5)], "one time": [(100, 4), (200, 6)], "one size": [(101, 5), (200, 6)],
              "the other time": [(100, 5), (200, 5)]}
    for label, infos in others.items():
        other = M.make_engine_stamp(m, infos)
        assert other.files != stamp.files, label
    assert M.make_engine_stamp(m, [(150, 5), (150, 6)])[1:3] == (300, 6)                                          # the sum and the latest time alone would not tell
    copyleft = M.validate_manifest(dict(GOOD_MANIFEST, licence_class="copyleft")).manifest
    assert M.make_engine_stamp(copyleft, [(1, 2)]).licence_class == "copyleft" and M.make_engine_stamp(copyleft, [(1, 2)]).manifest == M.manifest_hash(copyleft)
    bare = command("{python}", "-m", "pkg")
    nothing = M.make_engine_stamp(bare, [])
    assert nothing == M.EngineStamp(M.manifest_hash(bare), 0, 0, "permissive", hashlib.sha256(b"[]").hexdigest())
    for bad in (None, 5, "x", [(1, 2)] * 3, [(1, 2)], [(1.0, 2), (3, 4)], [(True, 2), (3, 4)], [(-1, 2), (3, 4)], [(1, 2 ** 63), (3, 4)], [(1, 2, 3), (3, 4)], [1, 2], ((1, 2), "ab"), iter([(1, 2), (3, 4)])):
        refused(M, "request_invalid", M.make_engine_stamp, m, bad)
    refused(M, "request_invalid", M.make_engine_stamp, "x", [])
    # the stamp is what the gate binds to: a swapped script is a changed program although the interpreter, the manifest and the sum of the sizes are the same
    g = M.Gate()
    b = M.Binding(O.KEY, O.fp(M), stamp)
    r = g.confirm(b, 1, "Form 12", GIVEN)
    v = g.verdict(b.key, r, M.Binding(O.KEY, O.fp(M), M.make_engine_stamp(m, [(150, 5), (150, 6)])))
    assert (v.valid, v.code, v.void) == (False, "engine_changed", True)


def chk_jsonl_fuzz(M):
    """The same seeded signals sent as the lines of a program: the same steps as the oracle, and bit for bit the same as the table of the same numbers."""
    for kind in ("constant", "ramp", "spikes", "dropout", "all_nan", "one_row", "duplicates", "gappy", "vfr", "low_conf", "late", "garbage"):
        for seed in range(4):
            n_r, n_c = 2, 1
            rows = O.signal_rows(kind, seed * 5 + len(kind), 45, n_r=n_r, n_c=n_c)
            scales = [(0, 5)] * n_r + [(0, 1)] * n_c

            def number(text):
                x = O.exact(text)
                return None if x is None or abs(x) > 10 ** 30 else float(x)
            r = M.JsonlReader(permit_of(M))
            r.feed(jline({"type": "header", "columns": ["AU12_r", "AU26_r", "AU12_c"]}))
            for row in rows:
                cells = [number(x) for x in row["r"]] + [number(x) for x in row["c"]]
                ev = r.feed(jline({"type": "row", "r": [O.time_us(row["t"], "s") / 1000, int(row["found"]), number(row["conf"]), *cells]}))
                assert ev.kind == "row", (kind, seed, ev)
            r.feed(done_line(len(rows)))
            res = r.finish()
            oracle_lines = lines_of(rows, scales, n_r)
            first, bins = O.oracle_bins(oracle_lines, scales)
            steps, cols, share = O.expected_series(first, bins, len(scales))
            assert res.first_bin == first and len(res.times_ns) == len(steps) and res.rows == len(rows) and r.invalid_lines == 0, (kind, seed)
            for track, expected in zip(res.tracks[:-1], cols):
                assert same(track.values, expected, tol=0.0010001), (kind, seed, track.id, track.values.tolist(), expected)
            assert same(res.tracks[-1].values, share, tol=0.0010001), (kind, seed)
            if len({t for t, *_ in oracle_lines}) >= 2 or len(oracle_lines) == 1:
                table = parse(M, O.openface_csv(rows, (12, 26), (12,)))
                assert list(table.times_ns) == list(res.times_ns) and all(same(a.values, b.values) for a, b in zip(table.tracks, res.tracks)), (kind, seed)


def chk_jsonl(M):
    nan = NAN
    # --- a good run, line by line
    gate, permit, _, _ = O.live_permit(M)
    r = M.JsonlReader(permit)
    assert r.feed(jline({"type": "hello", "protocol": 1, "engine": "Engine \x07A", "version": "1.0"})) == M.Event("hello", ("Engine A", "1.0")) and r.reported == ("Engine A", "1.0")
    assert r.feed(jline({"type": "progress", "done": 0})).value == 0.0
    ev = r.feed(jline({"type": "header", "columns": ["gaze_0_x", "AU12_r", "AU45_c", "x_3", "AU12_r", "AU99_r", "canary_unknown"]}))
    assert ev == M.Event("header", 2)
    assert r.feed(b"") == M.Event("blank") and r.feed(b"  \r\n") == M.Event("blank")
    assert r.feed(row_line(0, 1, 0.9, 777, 2.5, 1, 888, 2.0, 5, 6)) == M.Event("row")
    assert r.feed(row_line(100, 1, 0.9, 777, 3.5, 1, 888, 2.0, 5, 6)).kind == "row"
    assert r.feed(row_line(200, 0, 0.9, 777, 0.1, 0, 888, 2.0, 5, 6)).kind == "row"          # found = 0
    assert r.feed(row_line(300.5, 1, None, 777, 0.1, 0, 888, 2.0, 5, 6)).kind == "row"       # no confidence: not usable
    assert r.feed(b'{"type": "row", "r": [400, 1, 0.5, 777, 1e400, 1, 888, 2.0, 5, 6]}').kind == "row"      # a number that is not finite: a gap, not an invalid line
    assert r.feed(row_line(500, 1, 0.5, 777, 5.11, 1, 888, 2.0, 5, 6)).kind == "row"         # outside the scale: a gap
    assert r.feed(row_line(600, 1, 1.0, 777, 5.09, None, 888, 2.0, 5, 6)).kind == "row"      # inside the tolerance: moved to the end
    assert r.feed(jline({"type": "progress", "done": 1})) == M.Event("progress", 1.0)
    assert r.feed(done_line(7)) == M.Event("done", 7)
    res = r.finish()
    assert r.finish() is res
    assert (res.rows, res.rows_usable, r.lines, r.invalid_lines) == (7, 5, 12, 0), (res.rows, res.rows_usable, r.lines, r.invalid_lines)
    assert [t.id for t in res.tracks] == ["face_au12_r_est", "face_au45_c_est", "face_usable_est"]
    # steps of 200 ms: 0 (lines at 0 and 100) strength (2.5 + 3.5) / 2 = 3.0, presence 1.0, share 2 of 2; 1 (200 with found = 0, 300.5 with no confidence) gaps and share 0.0;
    # 2 (400 and 500: no strength number) presence 1.0, share 1.0; 3 (600) strength 5.0 from 5.09, no presence number, share 1.0
    assert res.first_bin == 0 and same(res.tracks[0].values, [3.0, nan, nan, 5.0]) and same(res.tracks[1].values, [1.0, nan, 1.0, nan]), (res.tracks[0].values, res.tracks[1].values)
    assert same(res.tracks[2].values, [1.0, 0.0, 1.0, 1.0])
    assert res.stats["columns_kept"] == 2 and res.stats["columns_geometry"] == 3 and res.stats["columns_unknown"] == 1 and res.stats["columns_repeated"] == 1, res.stats
    assert res.stats["gaps_nonfinite"] == 2 and res.stats["gaps_range"] == 1
    assert not any("The program said" in n for n in res.notes)
    everything = repr(res) + " ".join(res.notes) + json.dumps(M.result_to_json(res))
    for canary in ("777", "888", "canary", "gaze_", "x_3"):
        assert canary not in everything, canary

    # --- every kind of line that does not follow the format is an 'invalid' event, counted, and the reading goes on
    r, permit, gate = reader_for(M)
    bad = [
        b"not json", b"[1, 2]", b"7", b'"row"', b"null", b"{}", b'{"type": 5}', b'{"type": "wat"}', b'{"type": "row"}',
        b'{"type": "progress", "done": 0.5, "extra": 1}', b'{"type": "progress", "done": 0.5, "done": 0.6}', b'{"type": "progress", "done": NaN}', b'{"type": "progress", "done": Infinity}',
        b'{"type": "progress", "done": -Infinity}', b'{"type": "progress", "done": 1.0001}', b'{"type": "progress", "done": -0.001}', b'{"type": "progress", "done": true}',
        b'{"type": "progress", "done": "0.5"}', b'{"type": "progress", "done": 1e400}',
        row_line(0, 1, 1.0, 1),                                                   # too few cells
        row_line(0, 1, 1.0, 1, 1, 1),                                              # too many cells
        row_line("0", 1, 1.0, 1, 1), row_line(True, 1, 1.0, 1, 1), row_line(None, 1, 1.0, 1, 1), row_line(-1, 1, 1.0, 1, 1),
        b'{"type": "row", "r": [1e400, 1, 1.0, 1, 1]}', b'{"type": "row", "r": [NaN, 1, 1.0, 1, 1]}', b'{"type": "row", "r": [0, 1, Infinity, 1, 1]}',
        row_line(0, 2, 1.0, 1, 1), row_line(0, True, 1.0, 1, 1), row_line(0, 1.0, 1.0, 1, 1), row_line(0, "1", 1.0, 1, 1), row_line(0, None, 1.0, 1, 1), row_line(0, -1, 1.0, 1, 1),
        row_line(0, 1, "0.9", 1, 1), row_line(0, 1, True, 1, 1), row_line(0, 1, 1.0, "1", 1), row_line(0, 1, 1.0, 1, "abc"), row_line(0, 1, 1.0, True, 1), row_line(0, 1, 1.0, [1], 1),
        row_line(0, 1, 1.0, {"a": 1}, 1), row_line(0, 1, 1.0, 1, "AAAA"),
        b'{"type": "row", "r": [0, 1, 1.0, 1, 1], "x": 1}', b'{"type": "row", "r": "0,1,1.0,1,1"}', b'{"type": "row", "r": {"0": 1}}',
        b'{"type": "error", "message": 5}', b'{"type": "error", "message": null}', b'{"type": "error"}',
        b'{"type": "done", "frames": -1}', b'{"type": "done", "frames": true}', b'{"type": "done", "frames": 1.5}', b'{"type": "done", "frames": "3"}', b'{"type": "done"}',
        b'{"type": "header", "columns": ["AU12_r"]}',                              # a second header
        b'{"type": "hello", "protocol": 1, "engine": "x", "version": "1"}',        # a hello after the header
        b"\xff\xfe\x00 not utf8", b'{"type": "progress", "done": "\xc3("}', b"[" * 4000 + b"]" * 4000, b'{"type": "progress", "done": ' + b"1" * 5000 + b"}",
        row_line(0, 1, 1.0, 1, 1)[:-3],                                            # cut
    ]
    assert len(bad) + 5 <= M.MAX_INVALID_LINES
    for line in bad:
        before = r.invalid_lines
        ev = r.feed(line)
        assert ev == M.Event("invalid"), (line[:60], ev)
        assert r.invalid_lines == before + 1, line[:60]
    assert r.feed(row_line(0, 1, 1.0, 1, 1)).kind == "row"                           # the reading goes on
    assert r.feed(jline({"type": "done", "frames": 1})).kind == "done"
    # after done nothing may follow
    for line in (row_line(0, 1, 1.0, 1, 1), jline({"type": "progress", "done": 0.5}), jline({"type": "error", "message": "x"}), done_line(1), jline({"type": "hello", "protocol": 1, "engine": "x", "version": "1"})):
        assert r.feed(line) == M.Event("invalid"), line
    res = r.finish()
    assert res.rows == 1 and any(f"{len(bad) + 5} lines were left out" in n for n in res.notes), res.notes
    # a lone surrogate in text, a BOM that is not on the first line
    r, *_ = reader_for(M)
    assert r.feed('{"type": "progress", "done": 0.5, "x": "\ud800"}') == M.Event("invalid") and r.feed("\ufeff" + '{"type": "progress", "done": 0.5}').kind == "invalid"
    # order of lines
    r = M.JsonlReader(permit_of(M))
    assert r.feed(row_line(0, 1, 1.0, 1, 1)) == M.Event("invalid") and r.feed(done_line(0)) == M.Event("invalid")        # before a header
    assert r.feed(jline({"type": "header", "columns": ["AU12_r"]})).kind == "header" and r.feed(jline({"type": "hello", "protocol": 1, "engine": "x", "version": "1"})).kind == "invalid"
    assert r.feed(b"\xef\xbb\xbf" + jline({"type": "progress", "done": 1})).kind == "invalid"      # a BOM is allowed only on the first line
    r = M.JsonlReader(permit_of(M))
    assert r.feed(b"\xef\xbb\xbf" + jline({"type": "hello", "protocol": 1, "engine": "x", "version": "1"})).kind == "hello"
    assert r.feed(jline({"type": "hello", "protocol": 1, "engine": "x", "version": "1"})).kind == "invalid"       # a second hello
    for line in (b'{"type": "hello", "protocol": 2, "engine": "x", "version": "1"}', b'{"type": "hello", "protocol": true, "engine": "x", "version": "1"}',
                 b'{"type": "hello", "protocol": 1.0, "engine": "x", "version": "1"}', jline({"type": "hello", "protocol": 1, "engine": "x" * 81, "version": "1"}),
                 jline({"type": "hello", "protocol": 1, "engine": "x", "version": "1" * 41}), jline({"type": "hello", "protocol": 1, "engine": 5, "version": "1"}),
                 jline({"type": "hello", "protocol": 1, "engine": "x"}), jline({"type": "hello", "protocol": 1, "engine": "x", "version": "1", "extra": 1})):
        assert M.JsonlReader(permit_of(M)).feed(line).kind == "invalid", line
    assert M.JsonlReader(permit_of(M)).feed(jline({"type": "hello", "protocol": 1, "engine": "x" * 80, "version": "1" * 40})).kind == "hello"
    # the header: a list of 1 to 40 texts of which at least one is read; anything else stops the job
    for columns in ([], ["gaze_x", "x_1"], ["AU12"], "AU12_r", [5], ["AU12_r", None], ["AU99_r"], ["au12_r"], ["AU12_R"], [" AU12_r"], ["AU1_r"], ["AU012_r"], {"a": 1}):
        refused(M, "header_invalid", M.JsonlReader(permit_of(M)).feed, jline({"type": "header", "columns": columns}))
    refused(M, "header_invalid", M.JsonlReader(permit_of(M)).feed, jline({"type": "header", "columns": [f"AU{n:02d}_{s}" for n in range(1, 22) for s in "rc"][:41]}))
    assert M.JsonlReader(permit_of(M)).feed(jline({"type": "header", "columns": [f"AU{n:02d}_{s}" for n in range(1, 21) for s in "rc"]})).value == 40             # exactly 40
    r = M.JsonlReader(permit_of(M), scale=(0, 1), start_ns=2_000_000_000)
    r.feed(jline({"type": "header", "columns": ["AU12_r", "AU12_c"]}))
    r.feed(row_line(0, 1, 1.0, 0.5, 1))
    r.feed(done_line(1))
    res = r.finish()
    assert (res.tracks[0].lo, res.tracks[0].hi) == (0.0, 1.0) and res.times_ns[0] == 2_000_000_000 and "scale 0 to 1" in res.tracks[0].unit
    # times: milliseconds from the start of the face video, worked out in whole microseconds; equal times are fine; going back is an invalid line; the edges of the steps
    r, *_ = reader_for(M)
    for t, v in ((0, 0.5), (199.999, 1.5), (200, 2.5), (200.0004, 3.5), (399.9996, 4.5), (400, 1.0), (400, 3.0)):
        assert r.feed(row_line(t, 1, 1.0, v, 1)).kind == "row", t
    assert r.feed(row_line(399, 1, 1.0, 1, 1)).kind == "invalid"
    assert r.feed(row_line(39_999_999.9996, 1, 1.0, 1, 1)).kind == "invalid"                    # 40,000 s after rounding: too late
    assert r.feed(row_line(39_999_999.4, 1, 1.0, 4.0, 1)).kind == "row"
    assert r.feed(row_line(39_999_999.4, 1, 1.0, 4.0, 1)).kind == "row"
    r.feed(done_line(9))
    res = r.finish()
    # step 0 = [0, 200): 0 and 199.999 -> (0.5 + 1.5) / 2; step 1 = [200, 400): 200 and 200.0004 -> (2.5 + 3.5) / 2; step 2 = [400, 600): 399.9996 rounds to 400 -> (4.5 + 1 + 3) / 3
    assert res.rows == 9 and res.first_bin == 0 and len(res.times_ns) == M.MAX_BINS and res.tracks[0].values.tolist()[:3] == [1.0, 3.0, 2.833] and res.tracks[0].values[-1] == 4.0
    # the messages of a program: cleaned here; an error line is an error of the program whatever the length of its words; they are cut to MAX_MESSAGE_CHARS where they are SHOWN (engine_message)
    r, *_ = reader_for(M)
    ev = r.feed(jline({"type": "error", "message": "bad \x00thing \u202e\n here"}))
    assert ev == M.Event("error", "bad thing here") and r.error_text == "bad thing here"
    refused(M, "engine_error", r.finish)
    for n in (199, 200, 201, 1000):                                                               # both sides of the cap: never an invalid line (it used to be one above 200), always the error
        r, *_ = reader_for(M)
        ev = r.feed(jline({"type": "error", "message": "x" * n}))
        assert ev == M.Event("error", "x" * n) and r.error_text == "x" * n and r.invalid_lines == 0, (n, ev.kind)
        assert M.engine_message(r.error_text) == "The program says: " + "x" * min(n, 200), n
        refused(M, "engine_error", r.finish)
    r, *_ = reader_for(M)
    ev = r.feed(jline({"type": "error", "message": "x" * 199 + " " + "y" * 50}))                    # cut AFTER cleaning, and no trailing space is left
    assert M.engine_message(r.error_text) == "The program says: " + "x" * 199
    r, *_ = reader_for(M)
    ev = r.feed(jline({"type": "error", "message": "ab" + chr(0) * 300 + "cd"}))                  # what cleaning takes out does not count against the cap
    assert ev == M.Event("error", "abcd")
    r, *_ = reader_for(M)
    assert r.feed(jline({"type": "error", "message": 5})) == M.Event("invalid") and r.invalid_lines == 1
    assert r.feed(jline({"type": "error", "message": ""})).kind == "error" and r.error_text == ""
    refused(M, "engine_error", r.finish)

    # --- what finish() demands, in this order
    r = M.JsonlReader(permit_of(M))
    refused(M, "no_header", r.finish)
    r.feed(jline({"type": "header", "columns": ["AU12_r"]}))
    refused(M, "no_rows", r.finish)
    r.feed(row_line(0, 1, 1.0, 1))
    refused(M, "no_done", r.finish)
    r.feed(done_line(1))
    assert r.finish().rows == 1
    r, *_ = reader_for(M)
    r.feed(row_line(0, 1, 1.0, 1, 1))
    r.feed(done_line(5))
    res = r.finish()
    assert any("The program said that it wrote 5 frames; GazeWake used 1." in n for n in res.notes)
    r, *_ = reader_for(M)
    r.feed(jline({"type": "error", "message": "oops"}))
    r.feed(row_line(0, 1, 1.0, 1, 1))
    r.feed(done_line(1))
    refused(M, "engine_error", r.finish)
    refused(M, "scale_invalid", M.JsonlReader, permit_of(M), scale=(1, 1))
    refused(M, "start_invalid", M.JsonlReader, permit_of(M), start_ns=True)


def chk_jsonl_limits(M):
    # a line of exactly MAX_LINE_BYTES (spaces round it off) is read, one byte more stops the reading; text counts in bytes of UTF-8
    r, *_ = reader_for(M)
    body = jline({"type": "progress", "done": 0.5})
    assert r.feed(body + b" " * (M.MAX_LINE_BYTES - len(body))).kind == "progress"
    refused(M, "line_too_long", r.feed, body + b" " * (M.MAX_LINE_BYTES - len(body) + 1))
    refused(M, "line_too_long", r.feed, "\u00e9" * (M.MAX_LINE_BYTES // 2 + 1))
    assert r.feed("\u00e9" * (M.MAX_LINE_BYTES // 2)).kind == "invalid"
    # the number of lines that do not follow the format
    r, *_ = reader_for(M)
    for _ in range(M.MAX_INVALID_LINES):
        assert r.feed(b"x").kind == "invalid"
    assert r.invalid_lines == 100
    refused(M, "too_many_invalid_lines", r.feed, b"x")
    # the bytes of everything that was sent
    r, *_ = reader_for(M)
    lines = [jline({"type": "progress", "done": 0.5})] * 3
    with Patched(M, MAX_OUTPUT_BYTES=r.bytes_seen + sum(len(x) for x in lines)):
        for x in lines:
            assert r.feed(x).kind == "progress"
        refused(M, "output_too_big", r.feed, b"x")
    r, *_ = reader_for(M)
    with Patched(M, MAX_OUTPUT_BYTES=r.bytes_seen + sum(len(x) for x in lines) - 1):
        r.feed(lines[0])
        r.feed(lines[1])
        refused(M, "output_too_big", r.feed, lines[2])
    # the number of rows
    r, *_ = reader_for(M)
    with Patched(M, MAX_ROWS=2):
        assert r.feed(row_line(0, 1, 1.0, 1, 1)).kind == "row" and r.feed(row_line(1, 1, 1.0, 1, 1)).kind == "row"
        refused(M, "too_many_rows", r.feed, row_line(2, 1, 1.0, 1, 1))
    refused(M, "request_invalid", r.feed, 5)
    refused(M, "request_invalid", r.feed, None)
    # a hook that counts
    seen = []
    gate, permit, _, _ = O.live_permit(M)
    r = M.JsonlReader(permit, hook=seen.append)
    r.feed(b"")
    r.feed(b"{}")
    assert seen == ["line", "line"]


def chk_jsonl_gate(M):
    # no live permit, no line
    refused(M, "not_confirmed", M.JsonlReader, None)
    gate, b, rec = O.confirmed(M)
    refused(M, "not_confirmed", M.JsonlReader, gate.authorize(b.key, rec, b))              # authorised, not started
    gate, permit, b, rec = O.live_permit(M)
    r = M.JsonlReader(permit)
    r.feed(jline({"type": "header", "columns": ["AU12_r"]}))
    r.feed(row_line(0, 1, 1.0, 1))
    gate.revoke(b.key)                                                                       # the operator withdraws while the program runs
    refused(M, "not_confirmed", r.feed, row_line(1, 1, 1.0, 1))
    refused(M, "not_confirmed", r.finish)
    gate, permit, b, rec = O.live_permit(M)
    r = M.JsonlReader(permit)
    r.feed(jline({"type": "header", "columns": ["AU12_r"]}))
    r.feed(row_line(0, 1, 1.0, 1))
    r.feed(done_line(1))
    gate.end(permit)
    refused(M, "not_confirmed", r.finish)


def chk_manifest(M):
    def check(**changes):
        obj = json.loads(json.dumps(GOOD_MANIFEST))
        for k, v in changes.items():
            if v is KeyError:
                obj.pop(k)
            else:
                obj[k] = v
        return M.validate_manifest(obj)

    good = M.validate_manifest(GOOD_MANIFEST)
    assert good.usable and good.why_not is None and good.reasons == () and good.manifest is not None
    m = good.manifest
    assert (m.name, m.version, m.licence, m.licence_class, m.kind, m.scale, m.output, m.command, m.idle_s, m.timeout_s, m.fps_hint) == (
        "Engine A", "1.2", "MIT", "permissive", "action_units", (0.0, 5.0), "jsonl", ("{python}", "-I", "run.py", "--video", "{video}"), 180.0, 14400.0, 30.0)
    assert (good.name, good.version, good.licence, good.licence_class) == ("Engine A", "1.2", "MIT", "permissive")
    # only protocol, name, version, licence, licence_class and command are needed
    minimal = {"protocol": 1, "name": "N", "version": "1", "licence": "L", "licence_class": "unknown", "command": ["{python}", "{video}"]}
    mm = M.validate_manifest(minimal)
    assert mm.usable and mm.manifest.scale == (0.0, 5.0) and mm.manifest.idle_s == 180.0 and mm.manifest.timeout_s == 14400.0 and mm.manifest.fps_hint is None and mm.manifest.output == "jsonl"

    # --- what makes it unusable, with the first reason that is shown
    cases = [
        ("not an object", [1], "manifest_invalid"), ("none", None, "manifest_invalid"), ("text", "x", "manifest_invalid"),
        ("unknown key", dict(GOOD_MANIFEST, extra=1), "manifest_unknown_key"), ("protocol 2", dict(GOOD_MANIFEST, protocol=2), "manifest_protocol"),
        ("protocol true", dict(GOOD_MANIFEST, protocol=True), "manifest_protocol"), ("protocol 1.0", dict(GOOD_MANIFEST, protocol=1.0), "manifest_protocol"),
        ("name empty", dict(GOOD_MANIFEST, name=""), "name_invalid"), ("name controls only", dict(GOOD_MANIFEST, name="\x00\x07\u202e"), "name_invalid"), ("name 81", dict(GOOD_MANIFEST, name="x" * 81), "name_invalid"), ("name much too long raw", dict(GOOD_MANIFEST, name="A" + chr(0x200b) * 400), "name_invalid"),
        ("name number", dict(GOOD_MANIFEST, name=5), "name_invalid"), ("version 41", dict(GOOD_MANIFEST, version="1" * 41), "name_invalid"), ("version empty", dict(GOOD_MANIFEST, version=" "), "name_invalid"),
        ("licence empty", dict(GOOD_MANIFEST, licence=""), "licence_missing"), ("licence spaces", dict(GOOD_MANIFEST, licence="   "), "licence_missing"),
        ("licence 201", dict(GOOD_MANIFEST, licence="x" * 201), "licence_missing"), ("licence number", dict(GOOD_MANIFEST, licence=1), "licence_missing"),
        ("class unknown word", dict(GOOD_MANIFEST, licence_class="free"), "licence_class_invalid"), ("class capital", dict(GOOD_MANIFEST, licence_class="Permissive"), "licence_class_invalid"),
        ("class number", dict(GOOD_MANIFEST, licence_class=3), "licence_class_invalid"), ("kind categories", dict(GOOD_MANIFEST, kind="categories"), "kind_unsupported"),
        ("kind blendshapes", dict(GOOD_MANIFEST, kind="blendshapes"), "kind_unsupported"), ("kind number", dict(GOOD_MANIFEST, kind=1), "kind_unsupported"),
        ("output csv", dict(GOOD_MANIFEST, output="csv"), "output_unsupported"), ("output other", dict(GOOD_MANIFEST, output=5), "output_unsupported"),
        ("scale text", dict(GOOD_MANIFEST, scale="0-5"), "scale_invalid"), ("scale one", dict(GOOD_MANIFEST, scale=[0]), "scale_invalid"), ("scale three", dict(GOOD_MANIFEST, scale=[0, 1, 2]), "scale_invalid"),
        ("scale equal", dict(GOOD_MANIFEST, scale=[1, 1]), "scale_invalid"), ("scale reversed", dict(GOOD_MANIFEST, scale=[5, 0]), "scale_invalid"),
        ("scale nan", dict(GOOD_MANIFEST, scale=[0, float("nan")]), "scale_invalid"), ("scale inf", dict(GOOD_MANIFEST, scale=[0, float("inf")]), "scale_invalid"),
        ("scale bool", dict(GOOD_MANIFEST, scale=[False, True]), "scale_invalid"), ("scale text cells", dict(GOOD_MANIFEST, scale=["0", "5"]), "scale_invalid"),
        ("scale huge", dict(GOOD_MANIFEST, scale=[0, 1e7]), "scale_invalid"), ("scale tuple", dict(GOOD_MANIFEST, scale=(0, 5)), "scale_invalid"),
        ("command none", dict(GOOD_MANIFEST, command=None), "command_invalid"), ("command text", dict(GOOD_MANIFEST, command="run.exe {video}"), "command_invalid"),
        ("command empty", dict(GOOD_MANIFEST, command=[]), "command_invalid"), ("command 33", dict(GOOD_MANIFEST, command=["{python}", "{video}"] + ["a"] * 31), "command_invalid"),
        ("command element number", dict(GOOD_MANIFEST, command=["{python}", 5, "{video}"]), "command_invalid"), ("command element empty", dict(GOOD_MANIFEST, command=["{python}", "", "{video}"]), "command_invalid"),
        ("command element 261", dict(GOOD_MANIFEST, command=["{python}", "a" * 261, "{video}"]), "command_invalid"), ("command control char", dict(GOOD_MANIFEST, command=["{python}", "a\nb", "{video}"]), "command_invalid"),
        ("command nul", dict(GOOD_MANIFEST, command=["{python}", "a\x00b", "{video}"]), "command_invalid"), ("command tuple", dict(GOOD_MANIFEST, command=("{python}", "{video}")), "command_invalid"),
        ("partial video", dict(GOOD_MANIFEST, command=["{python}", "{video}.mp4"]), "command_placeholder"), ("partial python", dict(GOOD_MANIFEST, command=["x{python}", "{video}"]), "command_placeholder"),
        ("partial engine dir", dict(GOOD_MANIFEST, command=["{python}", "{engine_dir}\\run.py", "{video}"]), "command_placeholder"), ("unknown placeholder", dict(GOOD_MANIFEST, command=["{python}", "{path}", "{video}"]), "command_placeholder"),
        ("open brace", dict(GOOD_MANIFEST, command=["{python}", "{video"]), "command_placeholder"), ("close brace", dict(GOOD_MANIFEST, command=["{python}", "video}", "{video}"]), "command_placeholder"),
        ("double placeholder", dict(GOOD_MANIFEST, command=["{python}", "{video}{video}"]), "command_placeholder"), ("capital placeholder", dict(GOOD_MANIFEST, command=["{python}", "{VIDEO}"]), "command_placeholder"),
        ("python not first", dict(GOOD_MANIFEST, command=["run.exe", "{python}", "{video}"]), "command_placeholder"),
        ("video first", dict(GOOD_MANIFEST, command=["{video}", "{python}"]), "command_first"), ("engine dir first", dict(GOOD_MANIFEST, command=["{engine_dir}", "{video}"]), "command_first"),
        ("out dir first", dict(GOOD_MANIFEST, command=["{out_dir}", "{video}"]), "command_first"), ("plain word first", dict(GOOD_MANIFEST, command=["python", "{video}"]), "command_first"),
        ("script first", dict(GOOD_MANIFEST, command=["run.py", "{video}"]), "command_first"), ("exe suffix inside", dict(GOOD_MANIFEST, command=["run.exe.txt", "{video}"]), "command_first"),
        ("bat first", dict(GOOD_MANIFEST, command=["run.bat", "{video}"]), "command_extension"), ("BAT capitals", dict(GOOD_MANIFEST, command=["RUN.BAT", "{video}"]), "command_extension"),
        ("bat dot", dict(GOOD_MANIFEST, command=["x.bat.", "{video}"]), "command_extension"), ("cmd space", dict(GOOD_MANIFEST, command=["x.cmd ", "{video}"]), "command_extension"),
        ("cmd dots and spaces", dict(GOOD_MANIFEST, command=["x.Cmd . .", "{video}"]), "command_extension"), ("ps1", dict(GOOD_MANIFEST, command=["run.ps1", "{video}"]), "command_extension"),
        ("lnk", dict(GOOD_MANIFEST, command=["go.lnk", "{video}"]), "command_extension"), ("vbs", dict(GOOD_MANIFEST, command=["go.vbs", "{video}"]), "command_extension"),
        ("bat as script", dict(GOOD_MANIFEST, command=["{python}", "run.bat", "{video}"]), "command_extension"), ("bat in a folder", dict(GOOD_MANIFEST, command=["bin\\run.bat", "{video}"]), "command_extension"),
        ("drive", dict(GOOD_MANIFEST, command=["C:\\tools\\run.exe", "{video}"]), "command_path"), ("drive relative", dict(GOOD_MANIFEST, command=["C:run.exe", "{video}"]), "command_path"),
        ("unc", dict(GOOD_MANIFEST, command=["\\\\server\\share\\run.exe", "{video}"]), "command_path"), ("unc slash", dict(GOOD_MANIFEST, command=["//server/share/run.exe", "{video}"]), "command_path"),
        ("absolute", dict(GOOD_MANIFEST, command=["/usr/bin/run.exe", "{video}"]), "command_path"), ("backslash start", dict(GOOD_MANIFEST, command=["\\run.exe", "{video}"]), "command_path"),
        ("dots", dict(GOOD_MANIFEST, command=["..\\run.exe", "{video}"]), "command_path"), ("dots inside", dict(GOOD_MANIFEST, command=["bin/../../run.exe", "{video}"]), "command_path"),
        ("stream", dict(GOOD_MANIFEST, command=["run.exe:evil", "{video}"]), "command_path"), ("dots in argument", dict(GOOD_MANIFEST, command=["{python}", "..\\x.py", "{video}"]), "command_path"),
        ("absolute argument", dict(GOOD_MANIFEST, command=["{python}", "D:\\x.py", "{video}"]), "command_path"),
        ("no video", dict(GOOD_MANIFEST, command=["{python}", "run.py"]), "command_video"), ("two videos", dict(GOOD_MANIFEST, command=["{python}", "{video}", "{video}"]), "command_video"),
        ("out dir", dict(GOOD_MANIFEST, command=["{python}", "run.py", "{video}", "{out_dir}"]), "placeholder_misplaced"),
        ("idle 0", dict(GOOD_MANIFEST, idle_s=0), "idle_invalid"), ("idle negative", dict(GOOD_MANIFEST, idle_s=-1), "idle_invalid"), ("idle 601", dict(GOOD_MANIFEST, idle_s=601), "idle_invalid"),
        ("idle nan", dict(GOOD_MANIFEST, idle_s=float("nan")), "idle_invalid"), ("idle bool", dict(GOOD_MANIFEST, idle_s=True), "idle_invalid"), ("idle text", dict(GOOD_MANIFEST, idle_s="60"), "idle_invalid"),
        ("timeout 0", dict(GOOD_MANIFEST, timeout_s=0), "timeout_invalid"), ("timeout 43201", dict(GOOD_MANIFEST, timeout_s=43201), "timeout_invalid"), ("timeout inf", dict(GOOD_MANIFEST, timeout_s=float("inf")), "timeout_invalid"),
        ("fps 0.99", dict(GOOD_MANIFEST, fps_hint=0.99), "fps_hint_invalid"), ("fps 241", dict(GOOD_MANIFEST, fps_hint=241), "fps_hint_invalid"), ("fps text", dict(GOOD_MANIFEST, fps_hint="30"), "fps_hint_invalid"),
        ("fps bool", dict(GOOD_MANIFEST, fps_hint=True), "fps_hint_invalid"),
    ]
    for label, obj, code in cases:
        res = M.validate_manifest(obj)
        assert not res.usable and res.manifest is None, label
        assert res.reasons and res.reasons[0][0] == code, (label, res.reasons)
        assert res.why_not == res.reasons[0][1] == M.SENTENCES[code], label
    for key in ("licence", "licence_class", "name", "version", "command", "protocol"):
        obj = dict(GOOD_MANIFEST)
        del obj[key]
        res = M.validate_manifest(obj)
        assert not res.usable, key
    assert M.validate_manifest({k: v for k, v in GOOD_MANIFEST.items() if k != "licence"}).reasons[0][0] == "licence_missing"
    assert M.validate_manifest({k: v for k, v in GOOD_MANIFEST.items() if k != "licence_class"}).reasons[0][0] == "licence_class_invalid"
    assert [c for c, _ in M.validate_manifest({"protocol": 7, "licence": ""}).reasons] == ["manifest_protocol", "name_invalid", "licence_missing", "licence_class_invalid", "command_invalid"]
    # an unusable description still says what it can, cleaned, for a list that shows an engine that cannot be used
    res = M.validate_manifest(dict(GOOD_MANIFEST, licence_class="x", name="N\x00\x07ame"))
    assert (res.name, res.version, res.licence, res.licence_class) == ("Name", "1.2", "MIT", None)

    # --- the boundaries that are allowed
    for obj in (dict(GOOD_MANIFEST, idle_s=600), dict(GOOD_MANIFEST, idle_s=0.001), dict(GOOD_MANIFEST, timeout_s=43200), dict(GOOD_MANIFEST, fps_hint=1), dict(GOOD_MANIFEST, fps_hint=240),
                dict(GOOD_MANIFEST, scale=[-1e6, 1e6]), dict(GOOD_MANIFEST, scale=[0.5, 0.75]), dict(GOOD_MANIFEST, name="x" * 80, version="1" * 40, licence="L" * 200),
                dict(GOOD_MANIFEST, command=["{python}", "{video}"] + ["a"] * 30), dict(GOOD_MANIFEST, command=["{python}", "a" * 260, "{video}"]),
                dict(GOOD_MANIFEST, command=["bin\\Engine.EXE", "{video}"]), dict(GOOD_MANIFEST, command=["run.exe.", "{video}"]), dict(GOOD_MANIFEST, command=["sub/run.exe", "--x=0:5", "{engine_dir}", "{video}"]),
                dict(GOOD_MANIFEST, command=["{python}", "-I", "a..b.py", "{video}"]), dict(GOOD_MANIFEST, fps_hint=None)):
        assert M.validate_manifest(obj).usable, obj
    # the texts are cleaned: control and format characters go, white space is one space, and what is used is what is hashed
    cleaned = M.validate_manifest(dict(GOOD_MANIFEST, name="  Engine\x00 \u202e A\t\n ", version="1\u200b.2", licence="M\x07I  T"))
    assert cleaned.usable and (cleaned.manifest.name, cleaned.manifest.version, cleaned.manifest.licence) == ("Engine A", "1.2", "MI T")
    assert M.clean_text("a\u2028b\ud800c\u00a0d\ue000e") == "abc de"
    assert M.clean_text(5) == "" and M.clean_text("\u00e9") == "\u00e9" and M.clean_text("e\u0301") == "\u00e9"

    # --- the hash: stable, independent of order and of what is cleaned away, and different for every setting that is used
    base_hash = M.manifest_hash(good.manifest)
    assert re.fullmatch(r"[0-9a-f]{64}", base_hash)
    assert M.manifest_hash(M.validate_manifest(dict(reversed(list(GOOD_MANIFEST.items())))).manifest) == base_hash
    assert M.manifest_hash(M.validate_manifest(dict(GOOD_MANIFEST, name="Engine\x00   A")).manifest) == base_hash
    assert M.manifest_hash(M.validate_manifest(dict(GOOD_MANIFEST, idle_s=180.0, scale=[0.0, 5.0], fps_hint=30.0)).manifest) == base_hash
    for label, changed in (("name", {"name": "Engine B"}), ("version", {"version": "1.3"}), ("licence", {"licence": "BSD"}), ("licence_class", {"licence_class": "copyleft"}),
                           ("scale lo", {"scale": [1, 5]}), ("scale hi", {"scale": [0, 6]}), ("idle", {"idle_s": 181}), ("timeout", {"timeout_s": 14401}), ("fps", {"fps_hint": 25}),
                           ("fps removed", {"fps_hint": None}), ("command argument", {"command": ["{python}", "-I", "run.py", "--video", "{video}", "--x"]}),
                           ("command order", {"command": ["{python}", "-I", "run.py", "{video}", "--video"]}), ("command exe", {"command": ["{python}", "-I", "run2.py", "--video", "{video}"]})):
        other = M.validate_manifest(dict(GOOD_MANIFEST, **changed))
        assert other.usable, label
        assert M.manifest_hash(other.manifest) != base_hash, label
    assert M.manifest_hash(M.validate_manifest(dict(minimal)).manifest) != base_hash
    assert set(good.manifest.normalised()) == {"protocol", "name", "version", "licence", "licence_class", "kind", "scale", "output", "command", "idle_s", "timeout_s", "fps_hint"}

    # --- the id of an engine: eight hex characters of the folder name, which never appears
    eid = M.engine_id("Engine Folder")
    assert eid == hashlib.sha256(b"Engine Folder").hexdigest()[:8] and re.fullmatch(r"[0-9a-f]{8}", eid) and "Folder" not in eid
    assert M.engine_id("a") != M.engine_id("b") and M.engine_id("\ud800x") == hashlib.sha256("\ud800x".encode("utf-8", "surrogatepass")).hexdigest()[:8]
    assert "Engine Folder" not in repr(M.validate_manifest(GOOD_MANIFEST))
    assert M.engine_stamp_text(good.manifest) == "Made by the program Engine A 1.2, licence: MIT (permissive, declared by whoever set it up)."

    # --- the argument list
    argv = M.build_argv(good.manifest, python="C:/Py/python.exe", engine_dir="C:/Engines/A", video="C:/Faces/my video {x}.mp4")
    assert argv == ["C:/Py/python.exe", "-I", "run.py", "--video", "C:/Faces/my video {x}.mp4"]
    exe = M.validate_manifest(dict(GOOD_MANIFEST, command=["bin\\engine.exe", "--dir", "{engine_dir}", "{video}"])).manifest
    assert M.build_argv(exe, python="p", engine_dir="C:/E", video="v") == [os.path.join("C:/E", "bin\\engine.exe"), "--dir", "C:/E", "v"]
    refused(M, "command_placeholder", M.build_argv, good.manifest, python="", engine_dir="e", video="v")
    refused(M, "command_placeholder", M.build_argv, good.manifest, python="p", engine_dir="e", video="v\n")
    refused(M, "command_placeholder", M.build_argv, good.manifest, python="p", engine_dir="e", video=5)
    # a manifest made by hand is judged again: the same faults as validate_manifest names
    for command, code in ((("{python}", "{out_dir}", "{video}"), "placeholder_misplaced"), (("{python}", "{video}.mp4"), "command_placeholder"), (("run.bat", "{video}"), "command_extension"),
                          (("{python}", "run.py"), "command_video"), (("{video}", "{python}"), "command_first"), (("{python}", "..\\x.py", "{video}"), "command_path"), ((), "command_invalid"),
                          (["{python}", "{video}"], None)):
        forged = good.manifest._replace(command=command)
        if code is None:
            assert M.build_argv(forged, python="p", engine_dir="e", video="v") == ["p", "v"]
        else:
            refused(M, code, M.build_argv, forged, python="p", engine_dir="e", video="v")
    refused(M, "request_invalid", M.build_argv, "x", python="p", engine_dir="e", video="v")
    refused(M, "command_placeholder", M.build_argv, good.manifest, python="p", engine_dir="", video="v")
    refused(M, "command_placeholder", M.build_argv, good.manifest, python="p", engine_dir="e\n", video="v")
    assert M.PLACEHOLDERS == ("{python}", "{engine_dir}", "{video}", "{out_dir}") and "permissive" in M.LICENCE_CLASSES and len(M.LICENCE_CLASSES) == 5 and M.KINDS == ("action_units",)


def chk_gate(M):
    b, b2 = O.binding(M), O.binding(M, n=2)
    gate = M.Gate()
    rec = gate.confirm(b, M.CONFIRMATION_VERSION, "  Form   12 ", GIVEN)
    expected = {"text_version": 1, "text_sha256": CONFIRMATION_HISTORY[1], "key": O.KEY, "reference": "Form 12", "given_utc": GIVEN, "licence_checked": False,
                "file": {"size": 1000, "mtime_ns": 5, "digest": "%064x" % 1}, "engine": None}
    assert rec == expected, rec
    assert set(rec) == {"text_version", "text_sha256", "key", "reference", "given_utc", "licence_checked", "file", "engine"}
    v = gate.verdict(b.key, rec, b)
    assert (v.valid, v.code, v.text, v.void) == (True, None, None, False) and re.fullmatch(r"[0-9a-f]{16}", v.ident)
    # a swapped file voids the confirmation, and the old file coming back does not revive it
    v = gate.verdict(b.key, rec, b2)
    assert (v.valid, v.code, v.text, v.void) == (False, "file_changed", M.SENTENCES["file_changed"], True)
    v = gate.verdict(b.key, rec, b)
    assert (v.valid, v.code, v.void, v.text) == (False, "confirmation_voided", True, M.SENTENCES["confirmation_voided"])
    e = refused(M, "confirmation_voided", gate.check, b.key, rec, b)
    assert e.void is True
    v = gate.verdict(b.key, None, b)                                                                  # the caller took the saved record away
    assert (v.valid, v.code, v.void, v.ident) == (False, "not_confirmed", False, None)
    e = refused(M, "not_confirmed", gate.check, b.key, None, b)
    assert e.void is False
    # only a new confirmation makes a new record; an identical one lifts the voided mark of the identical record
    rec2 = gate.confirm(b, 1, "Form 12", "2026-11-17T10:00:01Z")
    assert rec2 != rec and gate.verdict(b.key, rec2, b).valid
    assert gate.verdict(b.key, rec, b).code == "confirmation_voided"
    again = gate.confirm(b, 1, "Form 12", GIVEN)
    assert again == rec and gate.verdict(b.key, rec, b).valid
    # a changed size, a changed time and a changed sampled byte are each a swapped file
    for other in (O.binding(M, size=1001), O.binding(M, mtime=6), O.binding(M, n=3)):
        g = M.Gate()
        r = g.confirm(b, 1, "Form 12", GIVEN)
        v = g.verdict(b.key, r, other)
        assert (v.valid, v.code, v.void) == (False, "file_changed", True), other
    # the record of another recording is not this recording's
    g = M.Gate()
    other_key = O.binding(M, key="CANARY-KEY-0002")
    r = g.confirm(other_key, 1, "Form 12", GIVEN)
    v = g.verdict(b.key, r, b)
    assert (v.valid, v.code, v.void) == (False, "not_confirmed", True)
    refused(M, "request_invalid", g.verdict, "CANARY-KEY-0002", r, b)                                  # the key and the binding must be the same recording
    refused(M, "request_invalid", g.verdict, "", r, b)
    refused(M, "request_invalid", g.verdict, b.key, r, "x")

    # --- the program: the manifest, the size and time of the program file and the declared class are each bound; a program that appears or goes is a change
    e1 = O.stamp(M)
    be = O.binding(M, engine=e1)
    variants = {"manifest": e1._replace(manifest="%064x" % 99), "exe size": e1._replace(exe_size=501), "exe time": e1._replace(exe_mtime_ns=8), "class": e1._replace(licence_class="copyleft"),
                "files": e1._replace(files="%064x" % 5)}
    for label, stamp in variants.items():
        g = M.Gate()
        r = g.confirm(be, 1, "Form 12", GIVEN, licence_checked=True)
        v = g.verdict(be.key, r, O.binding(M, engine=stamp))
        assert (v.valid, v.code, v.void) == (False, "engine_changed", True), label
        assert g.verdict(be.key, r, be).code == "confirmation_voided", label
    g = M.Gate()
    r = g.confirm(be, 1, "Form 12", GIVEN)
    assert r["engine"] == {"manifest": e1.manifest, "exe_size": 500, "exe_mtime_ns": 7, "licence_class": "permissive", "files": "%064x" % (1 + 2 * 10 ** 6)} and g.verdict(be.key, r, be).valid
    assert g.verdict(be.key, r, b).code == "engine_changed"
    g = M.Gate()
    r = g.confirm(b, 1, "Form 12", GIVEN)
    assert g.verdict(b.key, r, be).code == "engine_changed"
    # the file is judged before the program
    g = M.Gate()
    r = g.confirm(be, 1, "Form 12", GIVEN)
    assert g.verdict(be.key, r, O.binding(M, n=2, engine=variants["manifest"])).code == "file_changed"
    # the text of the confirmation: another version or another text voids
    g = M.Gate()
    r = g.confirm(b, 1, "Form 12", GIVEN)
    for tampered in (dict(r, text_version=2), dict(r, text_sha256="%064x" % 5)):
        v = g.verdict(b.key, tampered, b)
        assert (v.valid, v.code, v.void) == (False, "confirmation_version", True)
    # a record that is damaged does not count and is to be deleted
    for damaged in ("x", 5, [], {}, dict(r, extra=1), {k: v for k, v in r.items() if k != "file"}, dict(r, file=None), dict(r, text_version=True), dict(r, text_version="1"), dict(r, key=""), dict(r, key="x" * 101),
                    dict(r, reference="Anna"), dict(r, reference=" Form 12"), dict(r, given_utc="2026-02-30T10:00:00Z"), dict(r, licence_checked=1), dict(r, file=dict(r["file"], size=0)),
                    dict(r, file=dict(r["file"], size=True)), dict(r, file=dict(r["file"], digest="xyz")), dict(r, file=dict(r["file"], extra=1)), dict(r, engine={"manifest": "x"}),
                    dict(r, engine=dict(e1._asdict(), licence_class="free")), dict(r, text_sha256="xyz"), dict(r, file=dict(r["file"], mtime_ns=2 ** 63))):
        g = M.Gate()
        v = g.verdict(b.key, damaged, b)
        assert (v.valid, v.code, v.void, v.ident) == (False, "record_invalid", True, None), damaged
    assert M.Gate().verdict(b.key, {1, 2}, b).code == "record_invalid"                                 # a value that json cannot write

    # --- confirm: what it asks for, in this order
    g = M.Gate()
    refused(M, "request_invalid", g.confirm, "x", 1, "Form 12", GIVEN)
    refused(M, "request_invalid", g.confirm, b, 1, "Form 12", GIVEN, licence_checked=1)
    refused(M, "request_invalid", g.confirm, M.Binding("", b.file), 1, "Form 12", GIVEN)
    refused(M, "request_invalid", g.confirm, M.Binding(b.key, M.Fingerprint(0, 5, "%064x" % 1)), 1, "Form 12", GIVEN)
    refused(M, "request_invalid", g.confirm, M.Binding(b.key, M.Fingerprint(5, 5, "short")), 1, "Form 12", GIVEN)
    refused(M, "request_invalid", g.confirm, M.Binding(b.key, b.file, ("x",)), 1, "Form 12", GIVEN)
    refused(M, "request_invalid", g.confirm, M.Binding(b.key, b.file, O.stamp(M, exe_mtime=2 ** 63)), 1, "Form 12", GIVEN)
    refused(M, "request_invalid", g.confirm, M.Binding(b.key, b.file, O.stamp(M, exe_size=-1)), 1, "Form 12", GIVEN)
    refused(M, "request_invalid", g.confirm, M.Binding(b.key, M.Fingerprint(5, 2 ** 63, "%064x" % 1)), 1, "Form 12", GIVEN)
    bad_all = O.binding(M, engine=O.stamp(M, licence_class="copyleft"))
    refused(M, "confirmation_version", g.confirm, bad_all, 2, "Anna", "x", seen_mark="nope")
    refused(M, "confirmation_version", g.confirm, bad_all, "1", "Anna", "x")
    refused(M, "confirmation_version", g.confirm, bad_all, True, "Anna", "x")
    refused(M, "file_changed", g.confirm, bad_all, 1, "Anna", "x", seen_mark="nope")
    refused(M, "licence_unchecked", g.confirm, bad_all, 1, "Anna", "x", seen_mark=bad_all.mark())
    refused(M, "reference_invalid", g.confirm, bad_all, 1, "Anna", "x", seen_mark=bad_all.mark(), licence_checked=True)
    refused(M, "request_invalid", g.confirm, bad_all, 1, "Form 12", "x", seen_mark=bad_all.mark(), licence_checked=True)
    assert g.confirm(bad_all, 1, "Form 12", GIVEN, seen_mark=bad_all.mark(), licence_checked=True)["licence_checked"] is True
    for cls in ("copyleft", "research-only", "commercial", "unknown"):
        refused(M, "licence_unchecked", M.Gate().confirm, O.binding(M, engine=O.stamp(M, licence_class=cls)), 1, "Form 12", GIVEN)
    assert M.Gate().confirm(O.binding(M, engine=O.stamp(M, licence_class="permissive")), 1, "Form 12", GIVEN)["licence_checked"] is False
    assert M.Gate().confirm(b, 1, "Form 12", GIVEN, licence_checked=True)["licence_checked"] is True       # a table that is only read needs no licence statement
    assert b.mark() == O.binding(M).mark() != b2.mark() and len(b.mark()) == 12 and b.mark() != be.mark()
    assert O.binding(M, key="CANARY-KEY-0002").mark() == b.mark()                                     # the mark says 'the file and the program shown', not which recording
    assert O.binding(M, mtime=6).mark() != b.mark() and O.binding(M, size=1001).mark() != b.mark()
    assert O.binding(M, engine=e1._replace(exe_size=1)).mark() != be.mark() and O.binding(M, engine=e1._replace(files="%064x" % 9)).mark() != be.mark()
    assert O.binding(M, engine=e1._replace(exe_mtime_ns=8)).mark() != be.mark() and O.binding(M, engine=e1._replace(manifest="%064x" % 9)).mark() != be.mark()
    assert O.binding(M, engine=e1._replace(licence_class="copyleft")).mark() != be.mark()

    # --- revoke: the operator withdraws; the saved record cannot come back
    g = M.Gate()
    r = g.confirm(b, 1, "Form 12", GIVEN)
    permit = g.authorize(b.key, r, b)
    g.start(permit, b)
    assert g.revoke(b.key, r) is True and not permit.live() and g.revoke(b.key) is False
    assert g.verdict(b.key, r, b).code == "confirmation_voided"
    refused(M, "request_invalid", g.revoke, "")
    g = M.Gate()
    r = g.confirm(b, 1, "Form 12", GIVEN)
    g.revoke(b.key)
    assert g.verdict(b.key, r, b).code == "confirmation_voided"                                        # the entry of this run is voided with its record
    g = M.Gate()
    assert g.revoke(b.key, {"x": 1}) is False and g.revoke(b.key, object()) is False
    # a limited memory: the oldest is dropped (that recording must be confirmed again)
    g = M.Gate(max_records=2)
    permits = []
    for n in range(3):
        bb = O.binding(M, key=f"K{n}")
        rr = g.confirm(bb, 1, "Form 12", GIVEN)
        permits.append(g.authorize(bb.key, rr, bb))
        g.start(permits[-1], bb)
    assert [p.live() for p in permits] == [False, True, True]


def chk_permit(M):
    threads_before = threading.active_count()
    seen = []
    gate = M.Gate(hook=seen.append)
    b = O.binding(M)
    rec = gate.confirm(b, 1, "Form 12", GIVEN)
    permit = gate.authorize(b.key, rec, b)
    assert not permit.live() and repr(permit) == "<Permit>"
    refused(M, "not_confirmed", M.require, permit)                                                  # authorised but not started
    gate.start(permit, b)
    assert permit.live()
    M.require(permit)
    gate.end(permit)
    assert not permit.live()
    gate.end(permit)
    refused(M, "not_confirmed", M.require, permit)
    refused(M, "permit_used", gate.start, permit, b)                                                 # a permit is for one job
    again = gate.authorize(b.key, rec, b)
    gate.start(again, b)
    refused(M, "permit_used", gate.start, again, b)                                                  # also before it ended
    assert seen == ["confirm", "verdict", "authorize", "start", "end", "end", "refused", "verdict", "authorize", "start", "refused"], seen
    assert gate.counts() == {"confirm": 1, "verdict": 2, "authorize": 2, "start": 2, "verify": 0, "end": 2, "revoke": 0, "void": 0, "refused": 2}
    for thing in (None, 5, "x", object(), SimpleNamespace(live=lambda: True)):
        refused(M, "not_confirmed", M.require, thing)
    refused(M, "request_invalid", gate.start, None, b)
    other = M.Gate()
    refused(M, "request_invalid", other.start, permit, b)                                             # a permit of another gate
    refused(M, "request_invalid", gate.start, gate.authorize(b.key, rec, b), "x")

    # a withdrawal between the request and the start
    gate = M.Gate()
    rec = gate.confirm(b, 1, "Form 12", GIVEN)
    permit = gate.authorize(b.key, rec, b)
    gate.revoke(b.key)
    refused(M, "confirmation_withdrawn", gate.start, permit, b)
    assert not permit.live()
    # another confirmation of another file between the request and the start
    gate = M.Gate()
    rec = gate.confirm(b, 1, "Form 12", GIVEN)
    permit = gate.authorize(b.key, rec, b)
    gate.confirm(O.binding(M, n=2), 1, "Form 12", GIVEN)
    e = refused(M, "confirmation_withdrawn", gate.start, permit, b)
    assert e.void is False and not permit.live()
    # a swap between the request and the start voids (and says so), also for the program
    for now, code in ((O.binding(M, n=2), "file_changed"), (O.binding(M, engine=O.stamp(M)), "engine_changed"), (O.binding(M, mtime=6), "file_changed"), (O.binding(M, key="K2"), "file_changed")):
        gate = M.Gate()
        rec = gate.confirm(b, 1, "Form 12", GIVEN)
        permit = gate.authorize(b.key, rec, b)
        e = refused(M, code, gate.start, permit, now)
        assert e.void is True and not permit.live() and gate.counts()["void"] == 1
        assert gate.verdict(b.key, rec, b).code == "confirmation_voided"
    # withdrawn is judged before changed
    gate = M.Gate()
    rec = gate.confirm(b, 1, "Form 12", GIVEN)
    permit = gate.authorize(b.key, rec, b)
    gate.revoke(b.key)
    e = refused(M, "confirmation_withdrawn", gate.start, permit, O.binding(M, n=2))
    assert e.void is False
    # the hook is told of a void at the start; a poll that sees another file ends a job that runs
    told = []
    gate = M.Gate(hook=told.append)
    rec = gate.confirm(b, 1, "Form 12", GIVEN)
    permit = gate.authorize(b.key, rec, b)
    refused(M, "file_changed", gate.start, permit, O.binding(M, n=2))
    assert told[-2:] == ["void", "refused"] and gate.counts()["void"] == 1
    gate, permit, b, rec = O.live_permit(M)
    v = gate.verdict(b.key, rec, O.binding(M, n=2))
    assert v.void and v.code == "file_changed" and not permit.live()
    refused(M, "not_confirmed", M.require, permit)
    gate, permit, b, rec = O.live_permit(M)
    gate.verdict(b.key, rec, O.binding(M, engine=O.stamp(M)))
    assert not permit.live() and gate.counts()["void"] == 1
    # verify: before a result is kept, the binding is worked out again on the handle that is still open
    seen_verify = []
    gate = M.Gate(hook=seen_verify.append)
    rec = gate.confirm(b, 1, "Form 12", GIVEN)
    permit = gate.authorize(b.key, rec, b)
    gate.start(permit, b)
    gate.verify(permit, b)
    gate.verify(permit, O.binding(M, key=b.key))
    assert permit.live() and gate.counts()["verify"] == 2 and seen_verify[-2:] == ["verify", "verify"] and gate.counts()["void"] == 0
    for now, code in ((O.binding(M, size=1001), "file_changed"), (O.binding(M, n=2), "file_changed"), (O.binding(M, mtime=6), "file_changed"), (O.binding(M, engine=O.stamp(M)), "engine_changed")):
        told = []
        gate = M.Gate(hook=told.append)
        rec = gate.confirm(b, 1, "Form 12", GIVEN)
        permit = gate.authorize(b.key, rec, b)
        gate.start(permit, b)
        e = refused(M, code, gate.verify, permit, now)
        assert e.void is True and not permit.live() and gate.counts()["void"] == 1 and told[-2:] == ["void", "refused"], told
        assert gate.verdict(b.key, rec, b).code == "confirmation_voided"
    be = O.binding(M, engine=O.stamp(M))
    for changed in (O.stamp(M, files="%064x" % 9), O.stamp(M, exe_size=1), O.stamp(M, exe_mtime=1), O.stamp(M, n=2)):
        gate, permit, b2, rec = O.live_permit(M, b=be)
        e = refused(M, "engine_changed", gate.verify, permit, O.binding(M, engine=changed))
        assert e.void is True and not permit.live()
    gate, b3, rec = O.confirmed(M)
    unstarted = gate.authorize(b3.key, rec, b3)
    e = refused(M, "not_confirmed", gate.verify, unstarted, b3)
    assert e.void is False
    gate, permit, b3, rec = O.live_permit(M)
    gate.end(permit)
    refused(M, "not_confirmed", gate.verify, permit, b3)
    gate, permit, b3, rec = O.live_permit(M)
    gate.revoke(b3.key)
    e = refused(M, "confirmation_withdrawn", gate.verify, permit, b3)
    assert e.void is False
    gate, permit, b3, rec = O.live_permit(M)
    gate.confirm(O.binding(M, n=2), 1, "Form 12", GIVEN)
    refused(M, "confirmation_withdrawn", gate.verify, permit, b3)
    gate, permit, b3, rec = O.live_permit(M)
    refused(M, "request_invalid", M.Gate().verify, permit, b3)
    refused(M, "request_invalid", gate.verify, permit, "x")
    refused(M, "request_invalid", gate.verify, None, b3)
    # a job that finds the file changed while it runs
    gate, permit, b, rec = O.live_permit(M)
    gate.void(permit)
    assert not permit.live() and gate.verdict(b.key, rec, b).code == "confirmation_voided"
    refused(M, "request_invalid", gate.void, permit, "x")
    refused(M, "request_invalid", gate.void, "p")
    # confirming the same file again does not stop a running job; another file does
    gate, permit, b, rec = O.live_permit(M)
    gate.confirm(b, 1, "Form 12", "2026-11-17T10:00:09Z")
    assert permit.live()
    gate.confirm(O.binding(M, n=2), 1, "Form 12", GIVEN)
    assert not permit.live()
    # a new confirmation of another program does too
    gate, permit, b, rec = O.live_permit(M, b=O.binding(M, engine=O.stamp(M)))
    gate.confirm(O.binding(M, engine=O.stamp(M, n=2)), 1, "Form 12", GIVEN)
    assert not permit.live()
    # other recordings do not disturb it
    gate, permit, b, rec = O.live_permit(M)
    gate.confirm(O.binding(M, key="K2"), 1, "Form 12", GIVEN)
    gate.revoke("K2")
    assert permit.live()
    # a record that is valid is adopted by a gate that never saw it (a restart of the program), and a permit lives
    gate = M.Gate()
    b = O.binding(M)
    rec = M.Gate().confirm(b, 1, "Form 12", GIVEN)
    p = gate.authorize(b.key, rec, b)
    gate.start(p, b)
    assert p.live()
    # authorize refuses like check: with void
    gate, b, rec = O.confirmed(M)
    e = refused(M, "file_changed", gate.authorize, b.key, rec, O.binding(M, n=2))
    assert e.void is True
    e = refused(M, "not_confirmed", gate.authorize, b.key, None, b)
    assert e.void is False
    assert threading.active_count() == threads_before                                              # the gate starts no thread


def chk_no_read(M):
    """No table is read, parsed or decoded, and no line of a program is taken, before a live permit exists."""
    lines = mini(["0.0,1,1", "0.2,2,1"]).splitlines(keepends=True)
    gate, b, rec = O.confirmed(M)
    started = []
    for label, permit in (("none", None), ("text", "x"), ("authorised only", gate.authorize(b.key, rec, b))):
        src = O.CountingLines(lines)
        refused(M, "not_confirmed", M.parse_face_csv, src, permit, hook=started.append)
        assert src.asked == 0 and src.iterated == 0, label
    assert started == []                                                                              # not even the hook of the parser was reached
    refused(M, "not_confirmed", M.parse_face_csv, "timestamp,AU12_r\n0.0,1\n", None)
    gate, permit, b, rec = O.live_permit(M)
    gate.end(permit)
    src = O.CountingLines(lines)
    refused(M, "not_confirmed", M.parse_face_csv, src, permit)
    assert src.asked == 0
    gate, permit, b, rec = O.live_permit(M)
    gate.revoke(b.key)
    src = O.CountingLines(lines)
    refused(M, "not_confirmed", M.parse_face_csv, src, permit)
    assert src.asked == 0
    # a live permit: the lines are asked for, once, and the hook is told
    gate, permit, b, rec = O.live_permit(M)
    src = O.CountingLines(lines)
    res = M.parse_face_csv(src, permit, hook=started.append)
    assert res.rows == 2 and src.asked == 3 and src.iterated == 1 and started == ["parse"]
    # the arguments are checked after the permit and before any line
    src = O.CountingLines(lines)
    refused(M, "fps_invalid", M.parse_face_csv, src, permit, fps=0)
    assert src.asked == 0

    # a withdrawal while the table is read: it is noticed at the next check (every REQUIRE_EVERY lines), and nothing is returned
    n = 3 * M.REQUIRE_EVERY
    body = ["timestamp,AU12_r\n"] + [f"{i * 0.04:.2f},1\n" for i in range(n)]
    gate, permit, b, rec = O.live_permit(M)
    asked = []

    def revoking():
        for i, line in enumerate(body):
            asked.append(i)
            if i == 10:
                gate.revoke(b.key)
            yield line
    refused(M, "not_confirmed", M.parse_face_csv, revoking(), permit)
    assert len(asked) == M.REQUIRE_EVERY, len(asked)                                                  # it stopped at the first check after the withdrawal
    # a withdrawal after the last check (a short table): the end of the reading checks again, and no result is returned
    gate, permit, b, rec = O.live_permit(M)

    def revoking_last():
        yield "timestamp,AU12_r\n"
        yield "0.0,1\n"
        yield "0.2,2\n"
        gate.revoke(b.key)
    refused(M, "not_confirmed", M.parse_face_csv, revoking_last(), permit)
    # the permit dies without the check at the end being the one that notices (revoked before finish)
    gate, permit, b, rec = O.live_permit(M)
    r = M.JsonlReader(permit)
    r.feed(jline({"type": "header", "columns": ["AU12_r"]}))
    r.feed(row_line(0, 1, 1.0, 1))
    r.feed(done_line(1))
    assert r.finish().rows == 1


def chk_fingerprint(M):
    for size in (1, 4095, 4096, 4097, 40959, 40960, 40961, 45056, 1_000_000, 10 ** 9, 2 ** 40 + 12345):
        assert list(M.block_plan(size)) == O.plan(size), size
    assert M.BLOCK_BYTES == 4096 and M.INTERIOR_BLOCKS == 8 and M.MAX_FINGERPRINT_BYTES == 40960
    assert len(M.block_plan(40960)) == 10 and len(M.block_plan(40961)) == 10 and M.block_plan(40960)[-1] == (36864, 4096) and M.block_plan(40961)[-1] == (36865, 4096)
    for size in (0, -1, True, 5.0, "5", None, 2 ** 62 + 1, 10 ** 400):
        refused(M, "request_invalid", M.block_plan, size)
    # the plan never overlaps and covers the file when it is small
    for size in (1, 5000, 40960):
        plan = M.block_plan(size)
        assert sum(n for _, n in plan) == size and all(a + n == b for (a, n), (b, _) in zip(plan, plan[1:]))
    big = M.block_plan(10 ** 6)
    assert all(a + n <= b for (a, n), (b, _) in zip(big, big[1:])) and big[0] == (0, 4096) and big[-1] == (10 ** 6 - 4096, 4096)

    rnd = random.Random(5)
    data = bytes(rnd.randrange(256) for _ in range(100_000))
    h = O.FakeHandle(data)
    fpr = M.fingerprint(h, len(data), 7)
    assert h.reads == O.plan(len(data)) and fpr.size == len(data) and fpr.mtime_ns == 7 and re.fullmatch(r"[0-9a-f]{64}", fpr.digest)
    assert M.fingerprint(O.FakeHandle(data), len(data), 7) == fpr                                       # stable
    calls = []

    def reader(handle, offset, length):
        calls.append((offset, length))
        return data[offset:offset + length]
    assert M.fingerprint(None, len(data), 7, block_reader=reader) == fpr and calls == O.plan(len(data))
    assert M.fingerprint(None, len(data), 8, block_reader=reader) != fpr and M.fingerprint(None, len(data), 8, block_reader=reader).digest == fpr.digest
    # every block counts, a byte outside the blocks does not
    in_blocks = {o + i for o, n in O.plan(len(data)) for i in range(n)}
    for offset, length in O.plan(len(data)):
        for pos in (offset, offset + length - 1):
            changed = bytearray(data)
            changed[pos] ^= 1
            assert M.fingerprint(O.FakeHandle(bytes(changed)), len(data), 7).digest != fpr.digest, (offset, pos)
    outside = next(i for i in range(len(data)) if i not in in_blocks)
    changed = bytearray(data)
    changed[outside] ^= 1
    assert M.fingerprint(O.FakeHandle(bytes(changed)), len(data), 7) == fpr
    # the offset of a block counts as well as its bytes (the same bytes in other places are another file)
    swapped = bytearray(data)
    (o1, n1), (o2, n2) = O.plan(len(data))[1:3]
    swapped[o1:o1 + n1], swapped[o2:o2 + n2] = data[o2:o2 + n2], data[o1:o1 + n1]
    assert M.fingerprint(O.FakeHandle(bytes(swapped)), len(data), 7).digest != fpr.digest
    # a read that fails or comes short; a size that does not fit
    refused(M, "csv_unreadable", M.fingerprint, O.FakeHandle(data[:50_000]), len(data), 7)
    refused(M, "csv_unreadable", M.fingerprint, None, len(data), 7, block_reader=lambda *a: (_ for _ in ()).throw(OSError("x")))
    refused(M, "csv_unreadable", M.fingerprint, None, len(data), 7, block_reader=lambda *a: "text")
    refused(M, "csv_unreadable", M.fingerprint, None, len(data), 7, block_reader=lambda *a: (_ for _ in ()).throw(ValueError("closed")))
    refused(M, "csv_unreadable", M.fingerprint, 5, len(data), 7)
    refused(M, "request_invalid", M.fingerprint, O.FakeHandle(data), 0, 7)
    refused(M, "request_invalid", M.fingerprint, O.FakeHandle(data), len(data), 7.0)
    refused(M, "request_invalid", M.fingerprint, O.FakeHandle(data), len(data), "7")
    # the size and the time come from the opened handle
    info = SimpleNamespace(st_size=len(data), st_mtime_ns=123)
    h = O.FakeHandle(data)
    assert M.fingerprint_of(h, stat=lambda fd: info) == M.fingerprint(O.FakeHandle(data), len(data), 123) and h.reads == O.plan(len(data))
    refused(M, "csv_unreadable", M.fingerprint_of, h, stat=lambda fd: (_ for _ in ()).throw(OSError("x")))
    refused(M, "csv_unreadable", M.fingerprint_of, object())
    # the real thing, on a real file in a folder of its own
    with tempfile.TemporaryDirectory(prefix="gw_face_fp_", ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "face.bin"
        path.write_bytes(data)
        with open(path, "rb") as f:
            real = M.fingerprint_of(f)
        st = path.stat()
        assert real.size == len(data) and real.mtime_ns == st.st_mtime_ns and real.digest == fpr.digest
    # the mark: twelve hex characters that change with each of the three fields
    marks = {M.Fingerprint(1, 2, "%064x" % 3).mark(), M.Fingerprint(9, 2, "%064x" % 3).mark(), M.Fingerprint(1, 9, "%064x" % 3).mark(), M.Fingerprint(1, 2, "%064x" % 9).mark()}
    assert len(marks) == 4 and all(re.fullmatch(r"[0-9a-f]{12}", m) for m in marks)
    # the content, without the time: a copy of a file is the same content
    a, a_later, other_size, other_bytes = M.Fingerprint(10, 1, "d" * 64), M.Fingerprint(10, 99, "d" * 64), M.Fingerprint(11, 1, "d" * 64), M.Fingerprint(10, 1, "e" * 64)
    assert a.same_content(a_later) and a_later.same_content(a) and a != a_later and a.content_key() == (10, "d" * 64)
    assert not a.same_content(other_size) and not a.same_content(other_bytes) and not a.same_content(None) and not a.same_content((10, "d" * 64))
    copy_a, copy_b = (M.fingerprint(O.FakeHandle(data, mtime_ns=m), len(data), m) for m in (1, 2))
    assert copy_a != copy_b and copy_a.same_content(copy_b)
    # a read of an archive member works through the block reader alone (the fingerprint of a scene video that is stored in a zip)
    member = lambda handle, offset, length: data[offset:offset + length]          # noqa: E731
    assert M.fingerprint(None, len(data), 0, block_reader=member).same_content(fpr)


def chk_scene(M):
    rnd = random.Random(8)
    data = bytes(rnd.randrange(256) for _ in range(60_000))
    scene = M.fingerprint(O.FakeHandle(data), len(data), 100)
    copy = M.fingerprint(O.FakeHandle(data), len(data), 999)                                          # a byte-identical copy has another time
    other = M.fingerprint(O.FakeHandle(data[::-1]), len(data), 100)
    zips = ["C:/Library/walk one.zip", "D:\\Data\\Walk Two.ZIP"]
    assert M.scene_video_problem("C:/Faces/copy.mp4", copy, zip_places=zips, scene_fps=[scene]) == "scene_video"
    assert M.scene_video_problem("C:/Faces/copy.mp4", scene, zip_places=zips, scene_fps=[other, scene]) == "scene_video"
    assert M.scene_video_problem("C:/Faces/face.mp4", other, zip_places=zips, scene_fps=[scene]) is None
    assert M.scene_video_problem("C:/Faces/face.mp4", other, scene_fps=[]) is None and M.scene_video_problem("C:/Faces/face.mp4", other) is None
    for place in ("C:/Library/walk one.zip", "c:\\library\\WALK ONE.ZIP", "C:/Library/walk one.zip/", "\\\\?\\C:\\Library\\walk one.zip", "D:/Data/walk two.zip", "d:/data/Walk Two.Zip"):
        assert M.scene_video_problem(place, other, zip_places=zips, scene_fps=[scene]) == "zip_file", place
    for place in ("C:/x/any.zip", "any.ZIP", "any.zip.", "any.zip ", "any.Zip . .", "C:/x/y.zip"):
        assert M.scene_video_problem(place, other, scene_fps=[scene]) == "zip_file", place
    for place in ("C:/x/any.zip.csv", "C:/x/zip", "C:/x/azip", "C:/x/any.csv", "C:/x/zip.mp4"):
        assert M.scene_video_problem(place, other) is None, place
    assert M.scene_video_problem("x.zip", copy, scene_fps=[scene]) == "zip_file"                       # the zip is named first
    refused(M, "scene_video", M.check_not_scene_video, "C:/Faces/copy.mp4", copy, zip_places=zips, scene_fps=[scene])
    refused(M, "zip_file", M.check_not_scene_video, "C:/Library/walk one.zip", other, zip_places=zips, scene_fps=[scene])
    M.check_not_scene_video("C:/Faces/face.mp4", other, zip_places=zips, scene_fps=[scene])
    refused(M, "request_invalid", M.scene_video_problem, 5, other)
    refused(M, "request_invalid", M.scene_video_problem, "x", None)
    assert M.same_place("C:/A/b", "c:\\a\\B\\") and M.same_place("\\\\?\\C:\\a", "C:/A") and not M.same_place("C:/a", "C:/b") and not M.same_place("C:/a", None) and not M.same_place(None, None)
    assert not M.same_place("C:/a", "C:/a/b")


def chk_reference(M):
    good = {"Form 12": "Form 12", "  Form   12  ": "Form 12", "A-2024/017": "A-2024/017", "no. 7": "no. 7", "ID#1": "ID#1", "x 1": "x 1", "123": "123", "Ethics form 2024 12": "Ethics form 2024 12",
            "File:12_b.3": "File:12_b.3", "Anna 12": "Anna 12", "Form\u0020\u00209": "Form 9", "a1b": "a1b", "x" * 79 + "1": "x" * 79 + "1", "1" * 80: "1" * 80}
    for text, tidy in good.items():
        assert M.check_reference(text) == tidy, text
    bad = ["", "  ", "12", "1 ", "ab", "Form", "Anna Meier", "Anna Maria Meier 12", "Hans Mueller Weber 3", "Form 12 @home", "anna@example.org 12", "Form 12\n", "Form\t12", "Form\x0012", "Form 12\u200b",
           "Form \u0663", "Form \u00e9 1", "\u00dcber 12", "a" * 81, "1" * 81, "x" * 80, "Form 12 ; x", "Form 12!", "Form (12)", "Form 12 \ud800",
           UUID_LIKE, "ref " + UUID_LIKE.upper() + " x", "file 7 for Peter Parker", None, 12, b"Form 12", ["Form 12"], True]
    for text in bad:
        refused(M, "reference_invalid", M.check_reference, text)
    refused(M, "reference_invalid", M.check_reference, "x" * 400 + "1")                                 # far too long, before anything is worked out
    assert M.check_reference("x" * 79 + "1") and M.check_reference("a1b") and len(M.check_reference("a" * 77 + "1 2")) == 80
    refused(M, "reference_invalid", M.check_reference, "a" * 78 + "1 2")
    assert (M.REFERENCE_MIN, M.REFERENCE_MAX) == (3, 80)
    # the date and time as the caller reads it from its clock: a given text, never read here
    for text in ("2026-11-17T10:00:00Z", "2000-01-01T00:00:00Z", "2024-02-29T23:59:59Z", "9999-12-31T23:59:59Z"):
        assert M.check_utc(text) == text
    for text in ("2026-11-17 10:00:00Z", "2026-11-17T10:00:00", "2026-11-17T10:00:00z", "2026-02-30T10:00:00Z", "2026-13-01T10:00:00Z", "2026-11-17T24:00:00Z", "2026-11-17T10:60:00Z", "2026-11-17T10:00:60Z",
                 "2023-02-29T10:00:00Z", "26-11-17T10:00:00Z", " 2026-11-17T10:00:00Z", "2026-11-17T10:00:00Z\n", "\u0662026-11-17T10:00:00Z", "0000-01-01T00:00:00Z", None, 5, b"2026-11-17T10:00:00Z", ""):
        refused(M, "request_invalid", M.check_utc, text)
    note = M.session_note(GIVEN, "Made by the program X 1, licence: MIT (permissive, declared by whoever set it up).")
    assert note.startswith("Face analysis was switched on for a separate face recording. The operator confirmed on 2026-11-17 that the person agreed;") and note.endswith("up).")
    assert "Form" not in M.session_note(GIVEN) and M.session_note(GIVEN).endswith(M.ESTIMATE_SENTENCE)
    refused(M, "request_invalid", M.session_note, "yesterday")


def chk_record(M):
    b = O.binding(M, engine=O.stamp(M, licence_class="copyleft"))
    rec = M.confirmation_record(b, reference="Form 12", given_utc=GIVEN, licence_checked=True)
    assert rec == {"text_version": 1, "text_sha256": CONFIRMATION_HISTORY[1], "key": O.KEY, "reference": "Form 12", "given_utc": GIVEN, "licence_checked": True,
                   "file": {"size": 1000, "mtime_ns": 5, "digest": "%064x" % 1},
                   "engine": {"manifest": "%064x" % (1 + 10 ** 6), "exe_size": 500, "exe_mtime_ns": 7, "licence_class": "copyleft", "files": "%064x" % (1 + 2 * 10 ** 6)}}
    assert json.loads(json.dumps(rec)) == rec
    c = M.parse_confirmation(json.loads(json.dumps(rec)))
    assert c == M.Confirmation(1, CONFIRMATION_HISTORY[1], "Form 12", GIVEN, True, b) and c.binding == b
    assert M.judge(c, b) is None
    assert M.judge(c._replace(text_version=2), b) == "confirmation_version" and M.judge(c._replace(text_sha256="%064x" % 1), b) == "confirmation_version"
    assert M.judge(c, O.binding(M, key="K2", engine=b.engine)) == "not_confirmed"
    assert M.judge(c, O.binding(M, size=1, engine=b.engine)) == "file_changed"
    assert M.judge(c, O.binding(M)) == "engine_changed"
    assert M.judge(c, O.binding(M, n=2)) == "file_changed"                                           # file before engine
    assert M.record_ident(rec) == M.record_ident(json.loads(json.dumps(rec))) and M.record_ident(rec) != M.record_ident(dict(rec, reference="Form 13"))
    assert len(M.record_ident(rec)) == 16 and M.record_ident({"a": 1, "b": 2}) == M.record_ident({"b": 2, "a": 1})
    refused(M, "record_invalid", M.record_ident, {1, 2})
    refused(M, "request_invalid", M.confirmation_record, "x", reference="Form 12", given_utc=GIVEN)
    refused(M, "request_invalid", M.confirmation_record, b, reference="Form 12", given_utc=GIVEN, licence_checked="yes")
    refused(M, "reference_invalid", M.confirmation_record, b, reference="Anna", given_utc=GIVEN)
    refused(M, "request_invalid", M.confirmation_record, b, reference="Form 12", given_utc="today")
    for broken in (None, [], {}, dict(rec, engine=5), dict(rec, file=[1, 2, 3]), dict(rec, engine=dict(rec["engine"], extra=1)), dict(rec, extra=1), {k: v for k, v in rec.items() if k != "engine"},
                   dict(rec, key=5), dict(rec, text_version="1")):
        refused(M, "record_invalid", M.parse_confirmation, broken)
    # no word of a broken record is in the error
    e = refused(M, "record_invalid", M.parse_confirmation, dict(rec, reference="CANARY-SECRET-TEXT Anna"))
    assert "CANARY" not in str(e) and e.__cause__ is None and e.__suppress_context__ is True
    assert M.confirmation_info()["licence_statement"] is None and M.confirmation_info("permissive")["licence_statement"] is None
    for cls in ("copyleft", "research-only", "commercial", "unknown"):
        assert M.confirmation_info(cls)["licence_statement"] == M.LICENCE_STATEMENT
    info = M.confirmation_info()
    assert set(info) == {"version", "text", "licence_statement", "cannot_check", "reference_hint", "fingerprint_note", "experimental"} and info["version"] == 1 and info["text"] == M.CONFIRMATION_TEXT
    assert M.record_ident(rec) != M.record_ident(dict(rec, engine=None))


def chk_result_json(M):
    cols = [M.make_column(12, "r"), M.make_column(26, "c")]
    b = M.Binner(cols, start_ns=5_000_000_000)
    for t, f, c, v in [(0, True, 1.0, [1.25, 1]), (200_000, True, 1.0, [None, 0]), (800_000, True, 0.2, [2.0, 1]), (1_000_000, True, 1.0, [5.0, 0.5])]:
        b.add(t, f, c, v)
    res = b.finish(["a note"])
    data = M.result_to_json(res)
    assert set(data) == {"version", "bin_ms", "start_ns", "first_bin", "n", "scales", "series", "rows", "rows_usable", "notes"} and data["version"] == 1
    assert data["n"] == 6 and data["first_bin"] == 0 and data["start_ns"] == 5_000_000_000 and data["bin_ms"] == 200
    assert data["scales"] == {"face_au12_r_est": [0.0, 5.0], "face_au26_c_est": [0.0, 1.0], "face_usable_est": [0.0, 1.0]}
    # steps: 0 usable (1.25, 1), 1 usable without a strength number (gap, 0), 2 and 3 no line, 4 one line of low confidence (gaps, share 0.0), 5 usable (5.0, 0.5)
    assert data["series"]["face_au12_r_est"] == [1.25, None, None, None, None, 5.0]
    assert data["series"]["face_au26_c_est"] == [1.0, 0.0, None, None, None, 0.5]
    assert data["series"]["face_usable_est"] == [1.0, 1.0, None, None, 0.0, 1.0]
    assert "nan" not in json.dumps(data).lower() and data["notes"][0] == "a note" and len(data["notes"]) == 2 and "1 value could not be used" in data["notes"][1]
    wire = json.loads(json.dumps(data, allow_nan=False))
    back = M.result_from_json(wire)
    assert [t.id for t in back.tracks] == [t.id for t in res.tracks] and list(back.times_ns) == list(res.times_ns) and back.start_ns == res.start_ns and back.first_bin == 0
    for a, c in zip(back.tracks, res.tracks):
        assert same(a.values, c.values) and a.numbers == c.numbers and (a.label, a.unit, a.header, a.description, a.lo, a.hi) == (c.label, c.unit, c.header, c.description, c.lo, c.hi)
    assert back.rows == res.rows and back.rows_usable == res.rows_usable and back.notes == res.notes and M.result_to_json(back) == data
    empty = M.Binner(cols).finish()
    assert M.result_from_json(json.loads(json.dumps(M.result_to_json(empty)))).first_bin is None
    # texts come from the program's own tables, never from the file
    forged = json.loads(json.dumps(wire))
    forged["scales"]["face_au12_r_est"] = [0.0, 7.0]
    back = M.result_from_json(forged)
    assert back.tracks[0].hi == 7.0 and "scale 0 to 7" in back.tracks[0].unit and back.tracks[0].label == "AU12 lip corner puller (estimated strength)"

    def tampered(**changes):
        d = json.loads(json.dumps(wire))
        for k, v in changes.items():
            if v is KeyError:
                d.pop(k)
            else:
                d[k] = v
        return d
    broken = [None, [], "x", {}, tampered(extra=1), tampered(version=2), tampered(version=True), tampered(bin_ms=9), tampered(bin_ms=True), tampered(bin_ms="200"), tampered(start_ns=-1), tampered(start_ns=True),
              tampered(n=-1), tampered(n=2 ** 40), tampered(n=5), tampered(first_bin=None), tampered(first_bin=-1), tampered(first_bin=M.MAX_BINS), tampered(first_bin=M.MAX_BINS - 5), tampered(first_bin="0"), tampered(scales=[]),
              tampered(series=[]), tampered(series={}), tampered(scales={}), tampered(rows=-1), tampered(rows="3"), tampered(rows_usable=99), tampered(rows=True), tampered(notes="x"), tampered(notes=[5]),
              tampered(notes=["x\x00y"]), tampered(notes=["x" * 401]), tampered(notes=["x"] * 65), tampered(notes=KeyError)]
    for obj in broken:
        refused(M, "result_invalid", M.result_from_json, obj)
    def many(d):
        series = {f"face_au{n:02d}_r_est": [None] * 6 for n in range(1, 41)}
        scales = {k: [0, 5] for k in series}
        for k in ("face_au26_c_est", "face_usable_est"):
            series[k], scales[k] = d["series"][k], d["scales"][k]
        d["series"], d["scales"] = series, scales

    series_tamper = [
        lambda d: d["series"].__setitem__("face_au12_r_est", [1.25, None, None, None, 5.0]),                       # too short
        lambda d: d["series"]["face_au12_r_est"].__setitem__(0, "1.25"), lambda d: d["series"]["face_au12_r_est"].__setitem__(0, True), lambda d: d["series"]["face_au12_r_est"].__setitem__(0, 5.01),
        lambda d: d["series"]["face_au12_r_est"].__setitem__(0, -0.01), lambda d: d["series"]["face_au12_r_est"].__setitem__(0, float("nan")), lambda d: d["series"]["face_au12_r_est"].__setitem__(0, float("inf")),
        lambda d: d["series"]["face_au12_r_est"].__setitem__(0, [1]), lambda d: d["series"]["face_usable_est"].__setitem__(0, 1.5),
        lambda d: d["series"].__setitem__("gaze_x", d["series"]["face_au12_r_est"]) or d["scales"].__setitem__("gaze_x", [0, 1]),
        lambda d: d["series"].__setitem__("face_au12_x_est", d["series"].pop("face_au12_r_est")) or d["scales"].__setitem__("face_au12_x_est", d["scales"].pop("face_au12_r_est")),
        lambda d: d["series"].__setitem__("face_au50_r_est", d["series"].pop("face_au12_r_est")) or d["scales"].__setitem__("face_au50_r_est", d["scales"].pop("face_au12_r_est")),
        lambda d: d["series"].pop("face_usable_est") and d["scales"].pop("face_usable_est"), lambda d: d["scales"].__setitem__("face_au12_r_est", [0, 0]), lambda d: d["scales"].__setitem__("face_au12_r_est", "05"),
        lambda d: d["scales"].__setitem__("face_au12_r_est", [0, float("inf")]), lambda d: d["scales"].__setitem__("face_au26_c_est", [0, 2]), lambda d: d["scales"].__setitem__("face_usable_est", [0, 2]),
        lambda d: d["series"].__setitem__("face_au12_r_est", d["series"].pop("face_au12_r_est")) or d["series"].__setitem__("face_au26_c_est", d["series"].pop("face_au26_c_est")),
        many,                                                                                                  # 42 series: one too many
    ]
    for i, tamper in enumerate(series_tamper):
        d = json.loads(json.dumps(wire))
        tamper(d)
        refused(M, "result_invalid", M.result_from_json, d)
    # seeded damage anywhere in the saved text gives the one refusal, never another kind of error
    rnd = random.Random(11)
    junk = [None, "x", "", 7, -1, 2 ** 70, 10 ** 400, -(10 ** 400), 1.5, float("inf"), float("nan"), True, False, [], {}, [None], [1, 2], {"a": 1}, "face_au12_r_est", [0.0, 5.0]]
    paths = []

    def walk(obj, path):
        paths.append(path)
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(v, path + (k,))
        elif isinstance(obj, list) and len(obj) < 10:
            for i, v in enumerate(obj):
                walk(v, path + (i,))
    walk(wire, ())
    for _ in range(600):
        d = json.loads(json.dumps(wire))
        path = rnd.choice(paths[1:])
        target = d
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = rnd.choice(junk)
        try:
            M.result_from_json(d)
        except M.FaceError as e:
            assert e.code == "result_invalid"
        except Exception as e:                                                                     # noqa: BLE001
            raise AssertionError(f"{type(e).__name__} instead of the refusal for damage at {path}") from None
    e = refused(M, "result_invalid", M.result_from_json, tampered(notes=["CANARY\x00"]))
    assert "CANARY" not in str(e) and e.__cause__ is None
    # a share that is last and ids that are not repeated
    d = json.loads(json.dumps(wire))
    d["series"] = {"face_usable_est": d["series"]["face_usable_est"], "face_au12_r_est": d["series"]["face_au12_r_est"]}
    d["scales"] = {"face_usable_est": [0.0, 1.0], "face_au12_r_est": [0.0, 5.0]}
    refused(M, "result_invalid", M.result_from_json, d)
    assert M.MAX_RESULT_BYTES == 40 * 1024 * 1024
    # the last step that exists is the last step that a result may reach
    late = json.loads(json.dumps(wire))
    late["first_bin"] = M.MAX_BINS - 6
    assert M.result_from_json(late).times_ns[-1] == (M.MAX_BINS - 1) * 200_000_000 + 5_000_000_000


def chk_words(M):
    assert M.CAVEAT_IDS == ("movement_only", "estimates", "unchecked_here", "conditions", "scale", "gaps", "clock", "privacy") and len(M.CAVEATS) == 8
    assert M.caveats() == [{"id": i, "text": PINNED_CAVEATS[i]} for i in PINNED_CAVEATS] and [c["id"] for c in M.caveats()] == list(M.CAVEAT_IDS)
    assert M.CAVEATS[0].text.startswith(M.ESTIMATE_SENTENCE) and M.ESTIMATE_SENTENCE == "The results are estimates of facial movement, not feelings."
    assert M.CAVEATS[6].text == M.ALIGN_TEXT
    assert M.CONFIRMATION_TEXT.endswith(M.ESTIMATE_SENTENCE) and "other people's faces" in M.CONFIRMATION_TEXT and "cannot check this" in M.CONFIRMATION_TEXT and "never a name" in M.CONFIRMATION_TEXT
    assert hashlib.sha256(M.CONFIRMATION_TEXT.encode("utf-8")).hexdigest() == M.CONFIRMATION_SHA256 == CONFIRMATION_HISTORY[M.CONFIRMATION_VERSION]
    assert set(CONFIRMATION_HISTORY) == {M.CONFIRMATION_VERSION}
    assert M.EXPERIMENTAL_TEXT == "Experimental: not validated on real recordings."
    assert M.ENGINE_SAYS == "The program says: " and M.ENGINE_SILENT == "The program reported an error without saying what it was."
    assert M.engine_message("bad thing") == "The program says: bad thing" and M.engine_message("  a\x00b \u202e\n c ") == "The program says: ab c"
    assert M.engine_message("x" * 300) == "The program says: " + "x" * 200 and M.engine_message("") == M.ENGINE_SILENT and M.engine_message("\x00\n") == M.ENGINE_SILENT and M.engine_message(None) == M.ENGINE_SILENT
    assert M.engine_message("<b>x</b>") == "The program says: <b>x</b>"
    assert M.LICENCE_STATEMENT == "I have checked that the licence of this program, as declared by whoever set it up, allows my use." and M.DECLARED_TEXT == "declared by whoever set it up"
    assert (M.SOURCE, M.GROUP, M.SHARE_ID) == ("face camera", "Face camera (estimated)", "face_usable_est")
    assert M.FACS_REVIEWED is False and "check them against the manual" in M.FACS_REVIEW_NOTE
    assert dict(M.FACS_LABELS) == PINNED_FACS and all(1 <= k <= 46 for k in M.FACS_LABELS)
    assert M.STATES == ("no_file", "several_files", "refused", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled") and set(M.STATE_TEXT) == set(M.STATES)
    assert M.STATE_TEXT["refused"] == M.SENTENCES["scene_video"]
    assert "face_camera" in M.STATE_TEXT["no_file"] and "faces" in M.CONFIRMATION_TEXT
    for k, v in PINNED_TEXTS.items():
        assert getattr(M, k) == v, k
    assert "ten small pieces" in M.FINGERPRINT_NOTE and "not detected" in M.FINGERPRINT_NOTE
    assert "converted again" in M.SCENE_LIMIT_TEXT and "not detected" in M.SCENE_LIMIT_TEXT
    assert "cannot stop it from reading other files" in M.ENGINE_LIMIT_TEXT and "never gives the scene video" in M.ENGINE_LIMIT_TEXT
    assert "after the page is reloaded" in M.RELOAD_NOTE and "not ticked" in M.RELOAD_NOTE

    # --- the labels of the tracks
    r = M.make_column(12, "r")
    assert (r.id, r.kind, r.au, r.label, r.unit, r.header, r.lo, r.hi) == ("face_au12_r_est", "intensity", 12, "AU12 lip corner puller (estimated strength)", "estimated strength (scale 0 to 5)",
                                                                       "face_au12_r_est [estimated strength (scale 0 to 5)]", 0.0, 5.0)
    c = M.make_column(28, "c")
    assert (c.id, c.kind, c.label, c.unit, c.lo, c.hi) == ("face_au28_c_est", "presence", "AU28 lip suck (estimated presence)", "estimated presence (share of frames from 0 to 1)", 0.0, 1.0)
    assert M.make_column(3, "r", (0, 1)).label == "AU03 (estimated strength)" and M.make_column(3, "r", (0, 1)).unit == "estimated strength (scale 0 to 1)" and M.make_column(46, "c").id == "face_au46_c_est"
    assert M.make_column(1, "r", (-1, 2.5)).unit == "estimated strength (scale -1 to 2.5)"
    assert M.CSV_TIME_HEADER == "time_ms [start of each 0.2 second step; each value is the mean of the usable frames of its step]" and M.CSV_TIME_HEADER.split(" [")[0] == "time_ms"          # (the time of a row is the START of its step)
    s = M.SHARE_COLUMN
    assert (s.id, s.kind, s.au, s.label, s.unit, s.lo, s.hi) == ("face_usable_est", "share", None, "Frames with a usable face (share, estimated)", "share of frames (0 to 1)", 0.0, 1.0)
    assert s.description == ("The share of the frames of each 200 ms step in which the program found a face and was at least half sure of it (a limit that GazeWake chose: a confidence of 0.5 or more), "
                             "from 0 to 1. A step without any frame is a gap."), s.description
    assert M.TRACK_ID_RE.fullmatch("face_au12_r_est") and M.TRACK_ID_RE.fullmatch("face_usable_est") and not M.TRACK_ID_RE.fullmatch("face_au12_est") and not M.TRACK_ID_RE.fullmatch("face_au1_r_est")
    for au in (0, 47, True, "12", None, 1.0):
        refused(M, "request_invalid", M.make_column, au, "r")
    refused(M, "request_invalid", M.make_column, 12, "x")
    refused(M, "request_invalid", M.make_column, 12, "R")
    refused(M, "scale_invalid", M.make_column, 12, "r", (1, 1))
    refused(M, "scale_invalid", M.make_column, 12, "r", (0, float("nan")))
    every = [M.make_column(a, s) for a in range(1, 47) for s in "rc"] + [M.SHARE_COLUMN]
    assert len({c.id for c in every}) == len(every) == 93
    for col in every:
        assert col.id.startswith("face_") and "_est" in col.id and "estimated" in col.label and col.header == f"{col.id} [{col.unit}]" and "," not in col.header, col.id
        if col.kind != "share":
            assert "estimated" in col.unit and "estimate" in col.description.lower(), col.id


CENTRAL = {
    "errors": chk_errors, "binner": chk_binner, "spacing": chk_spacing, "csv": chk_csv, "csv_limits": chk_csv_limits, "csv_fuzz": chk_csv_fuzz, "jsonl": chk_jsonl, "jsonl_fuzz": chk_jsonl_fuzz, "hostile": chk_hostile_numbers, "stamp": chk_stamp, "jsonl_limits": chk_jsonl_limits,
    "jsonl_gate": chk_jsonl_gate, "manifest": chk_manifest, "gate": chk_gate, "permit": chk_permit, "no_read": chk_no_read, "fingerprint": chk_fingerprint, "scene": chk_scene,
    "reference": chk_reference, "record": chk_record, "result_json": chk_result_json, "words": chk_words,
}

def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.face_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module                                        # a NamedTuple and a dataclass look their module up by name
    try:
        exec(compile(SOURCE.replace(needle, replacement), "face_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


MUTATIONS = [
    # --- errors, limits and sentences
    ("errors", '"not_confirmed": 412, "confirmation_voided": 412,', '"not_confirmed": 403, "confirmation_voided": 412,'),
    ("errors", 'Until you do, GazeWake does not analyse the face file (it only looks at its size, date and a few small pieces of it, to tell it from other files).', 'Until you do, GazeWake reads and analyses all of the face file.'),
    ("errors", 'MIN_CONFIDENCE = 0.5 ', 'MIN_CONFIDENCE = 0.6 '),
    ("errors", 'MAX_INVALID_LINES = 100 ', 'MAX_INVALID_LINES = 101 '),
    ("errors", '"line_too_long": 413, "output_too_big": 413,', '"line_too_long": 400, "output_too_big": 413,'),
    ("errors", 'self.void = bool(void)', 'self.void = False'),
    ("errors", 'REFERENCE_MIN, REFERENCE_MAX = 3, 80', 'REFERENCE_MIN, REFERENCE_MAX = 3, 81'),
    # --- the 200 ms steps
    ("binner", 'if not (found is True and conf is not None and conf >= self._min_conf):', 'if not (conf is not None and conf >= self._min_conf):'),
    ("binner", 'if not (found is True and conf is not None and conf >= self._min_conf):', 'if not (found is True and conf is not None and conf > self._min_conf):'),
    ("binner", 'if not (found is True and conf is not None and conf >= self._min_conf):', 'if not (found is True and conf >= self._min_conf if conf is not None else found is True):'),
    ("binner", 'self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else _NAN)', 'self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else 0.0)'),
    ("binner", 'self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else _NAN)', 'self._out[i].append(round(self._sum[i] / c, VALUE_DECIMALS) + 0.0 if c else _NAN)'),
    ("binner", 'self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else _NAN)', 'self._out[i].append(max(round(self._sum[i] / c, VALUE_DECIMALS), lo) + 0.0 if c else _NAN)'),
    ("binner", 'self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else _NAN)', 'self._out[i].append(min(round(self._sum[i] / c, VALUE_DECIMALS), hi) + 0.0 if c else _NAN)'),
    ("binner", 'for out in self._out:\n                out.append(_NAN)', 'for out in self._out:\n                out.append(0.0)'),
    ("binner", 'k = t_us // self._bin_us', 'k = -(-t_us // self._bin_us)'),
    ("binner", 'SCALE_TOLERANCE = 0.02 ', 'SCALE_TOLERANCE = 0.03 '),
    ("binner", 'self._sum[i] += min(max(float(x), lo), hi)', 'self._sum[i] += float(x)'),
    ("binner", 'self.duplicate_times += 1', 'self.duplicate_times += 0'),
    ("binner", 'if self._last_us is not None and t_us < self._last_us:\n            raise FaceError("time_decreasing")', 'if self._last_us is not None and t_us < self._last_us - 1:\n            raise FaceError("time_decreasing")'),
    ("binner", 'if type(t_us) is not int or not 0 <= t_us < self._max_us:', 'if type(t_us) is not int or not 0 <= t_us <= self._max_us:'),
    ("binner", 'len(columns) > MAX_COLUMNS or', 'len(columns) > MAX_COLUMNS + 1 or'),
    ("binner", 'VALUE_DECIMALS = 3', 'VALUE_DECIMALS = 2'),
    ("binner", 'and (self._last_us is None or t_us >= self._last_us)', 'and (self._last_us is None or t_us > self._last_us)'),
    ("binner", 'if c < -SCALE_TOLERANCE or c > 1 + SCALE_TOLERANCE:', 'if c < -SCALE_TOLERANCE or c > 1:'),
    ("binner", 'if confidence is not None and conf is None:\n            self.confidence_bad += 1', 'if confidence is not None and conf is None:\n            self.confidence_bad += 0'),
    ("binner", 'times = array.array("q", (self._start_ns + (first + i) * bin_ns', 'times = array.array("q", (0 + (first + i) * bin_ns'),
    ("binner", 'if x is None or not _finite(x):\n                self.gaps_nonfinite += 1', 'if x is None or not _finite(x):\n                self.gaps_nonfinite += 2'),
    ("binner", 'elif k != self._cur:\n            self._advance(k)', 'elif k > self._cur + 1:\n            self._advance(k)'),
    ("binner", 'if self._cur is not None:\n            self._flush()', 'if False:\n            self._flush()'),
    ("binner", 'if self.rows and not self.rows_usable:\n            out_notes.append("No frame had a usable face. All lines are gaps.")', 'if False:\n            out_notes.append("No frame had a usable face. All lines are gaps.")'),
    # --- the spacing
    ("spacing", 'if self._n < _MIN_SPACING_INTERVALS or not self._hist:', 'if self._n < _MIN_SPACING_INTERVALS + 1 or not self._hist:'),
    ("spacing", 'return off * 10 > self._n', 'return off * 5 > self._n'),
    ("spacing", 'slack = max(2, 0.2 * median)', 'slack = 0'),
    # --- the table
    ("csv", 'if not 1 <= au <= 46:', 'if not 1 <= au <= 99:'),
    ("csv", 'elif (au, suffix) in seen:', 'elif any(a == au for a, _ in seen):'),
    ("csv", 'seen.add((au, suffix))', 'seen.add((au, 0))'),
    ("csv", 'PRESENCE_SCALE = (0.0, 1.0)', 'PRESENCE_SCALE = (0.0, 5.0)'),
    ("csv", 'lo, hi = float(scale[0]), float(scale[1])\n        unit = f"estimated strength', 'lo, hi = DEFAULT_SCALE\n        unit = f"estimated strength'),
    ("csv", 'v = x * (1e6 if seconds else 1e3)', 'v = x * (1e3 if seconds else 1e6)'),
    ("csv", 'return round(v) if math.isfinite(v) else None', 'return int(v) if math.isfinite(v) else None'),
    ("csv", '"false": False, "true": True}', '"false": False, "true": True, "2": True}'),
    ("csv", '    if _NUMBER.fullmatch(text) is None:\n        return None\n    x = float(text)', '    try:\n        x = float(text)\n    except ValueError:\n        return None'),
    ("csv", 'return round((frame - first_frame) * 1e6 / fps), first_frame', 'return round((frame - first_frame + 1) * 1e6 / fps), first_frame'),
    ("csv", 'if len(row) < width:', 'if len(row) <= width:'),
    ("csv", 'elif face != first_face:', 'elif False:'),
    ("csv", 'if binner.rows > 1 and not binner.spacing_intervals:', 'if False:'),
    ("csv", 'return best if counts[best] else ","', 'return ","'),
    ("csv", 'return cell.lstrip("\\ufeff").strip().strip(\'"\').strip().lower()', 'return cell.strip().strip(\'"\').strip().lower()'),
    ("csv", 'return cell.lstrip("\\ufeff").strip().strip(\'"\').strip().lower()', 'return cell.lstrip("\\ufeff").strip().strip(\'"\').strip()'),
    ("csv", 'if invalid > MAX_INVALID_LINES:\n            raise FaceError("too_many_invalid_lines")\n    require(permit)', 'if invalid >= MAX_INVALID_LINES:\n            raise FaceError("too_many_invalid_lines")\n    require(permit)'),
    ("csv", 'if not binner.rows:\n        raise FaceError("no_rows")', 'if False:\n        raise FaceError("no_rows")'),
    ("csv", 'if plan.time_index is None and (plan.frame_index is None or fps is None):', 'if plan.time_index is None and plan.frame_index is None:'),
    ("csv", 'if not plan.kept:\n            raise FaceError("no_columns")', 'if False:\n            raise FaceError("no_columns")'),
    ("csv", 'elif len(kept) >= MAX_COLUMNS:\n                over += 1', 'elif len(kept) >= MAX_COLUMNS + 5:\n                over += 1'),
    ("csv", 'if plan.time_columns > 1:', 'if plan.time_columns > 2:'),
    ("csv", 'conf = _NAN if conf is None else conf', 'conf = 0.0 if conf is None else conf'),
    ("csv", 'found = True if ocol is None else _found_of(row[ocol])', 'found = True if ocol is None else _FOUND_CELL.get(row[ocol].strip())'),
    ("csv", 'found = True if ocol is None else _found_of(row[ocol])', 'found = True if ocol is None else _FOUND_CELL.get(row[ocol].strip().lower())'),
    ("csv", '    return None if x is None or x not in (0.0, 1.0) else x == 1.0', '    return None'),
    ("csv", '    return None if x is None or x not in (0.0, 1.0) else x == 1.0', '    return None if x is None or x not in (0.0, 1.0, 2.0) else x >= 1.0'),
    ("csv", 'delimiter=_delimiter(first), skipinitialspace=True)', 'delimiter=_delimiter(first))'),
    ("csv", '        if self.found_bad:\n            out_notes.append(', '        if False:\n            out_notes.append('),
    ("csv", '        if steps >= 10 and sum(1 for v in self._share if v != v) * 2 > steps:', '        if False:'),
    ("csv", '        if steps >= 10 and sum(1 for v in self._share if v != v) * 2 > steps:', '        if steps >= 10 and sum(1 for v in self._share if v != v) > 0:'),
    ("csv", '        if steps >= 10 and sum(1 for v in self._share if v != v) * 2 > steps:', '        if steps >= 10 and sum(1 for v in self._share if v != v) * 2 >= steps:'),
    ("csv", '        assumed.append("the times as " + ("milliseconds" if plan.time_ms else "seconds"))', '        assumed.append("the times as seconds")'),
    ("csv", '        assumed.append(f"the strength columns as numbers from {strength.lo:g} to {strength.hi:g}")', '        assumed.append("the strength columns as numbers from 0 to 5")'),
    ("csv", 'if not row or not any(cell.strip() for cell in row):\n            continue', 'if not row:\n            continue'),
    # --- limits of the table
    ("csv_limits", 'if len(header) > MAX_CSV_COLUMNS:', 'if len(header) >= MAX_CSV_COLUMNS:'),
    ("csv_limits", 'if len(line) > MAX_CSV_LINE_CHARS:', 'if len(line) >= MAX_CSV_LINE_CHARS:'),
    ("csv_limits", 'if counter["chars"] > MAX_CSV_BYTES:', 'if counter["chars"] >= MAX_CSV_BYTES:'),
    ("csv_limits", 'if binner.rows >= MAX_ROWS:\n                    raise FaceError("too_many_rows")\n                found', 'if binner.rows > MAX_ROWS:\n                    raise FaceError("too_many_rows")\n                found'),
    ("csv_limits", 'except csv.Error:\n        raise FaceError("csv_unreadable") from None', 'except csv.Error:\n        raise FaceError("no_header") from None'),
    ("csv_limits", 'if type(line) is not str:\n            raise FaceError("csv_unreadable")', 'if type(line) is not str:\n            line = str(line)'),
    # --- the lines of an engine
    ("jsonl", 'obj = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys)', 'obj = json.loads(text, object_pairs_hook=_no_duplicate_keys)'),
    ("jsonl", 'obj = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys)', 'obj = json.loads(text, parse_constant=_reject_constant)'),
    ("jsonl", 'type(found) is not int or found not in (0, 1)', 'found not in (0, 1)'),
    ("jsonl", 'if any(c is not None and not _is_number(c) for c in cells[3:]):\n            return self._bad()', 'if False:\n            return self._bad()'),
    ("jsonl", 'if self._stage != 2 or type(frames) is not int or not 0 <= frames <= MAX_ROWS:', 'if self._stage != 2 or not 0 <= frames <= MAX_ROWS:'),
    ("jsonl", 'if (self._stage != 0 or type(obj["protocol"]) is not int or obj["protocol"] != 1', 'if (self._stage != 0 or obj["protocol"] != 1'),
    ("jsonl", 'if type(names) is not list or not 1 <= len(names) <= MAX_COLUMNS or any(type(n) is not str for n in names):', 'if type(names) is not list or not 1 <= len(names) <= MAX_COLUMNS + 1 or any(type(n) is not str for n in names):'),
    ("jsonl", 'if not plan.kept:\n            raise FaceError("header_invalid")', 'if False:\n            raise FaceError("header_invalid")'),
    ("jsonl", '_AU_STRICT = re.compile(r"AU([0-9]{2})_([rc])")', '_AU_STRICT = re.compile(r"AU([0-9]{1,2})_([rc])")'),
    ("jsonl", 'if self.error_text is not None:\n            raise FaceError("engine_error")', 'if False:\n            raise FaceError("engine_error")'),
    ("jsonl", 'if self._stage != 3:\n            raise FaceError("no_done")', 'if False:\n            raise FaceError("no_done")'),
    ("jsonl", 'text = text.lstrip("\\ufeff") if self.lines == 0 else text', 'text = text.lstrip("\\ufeff")'),
    ("jsonl", 'v = t * 1e3', 'v = t * 1e6'),
    ("jsonl", 'self.error_text = clean_text(message)', 'self.error_text = message'),
    ("jsonl", 'if type(message) is not str:\n            return self._bad()\n        self.error_text', 'if type(message) is not str or len(message) > MAX_MESSAGE_CHARS:\n            return self._bad()\n        self.error_text'),
    ("jsonl", 'self.error_text = clean_text(message)  ', 'self.error_text = clean_text(message)[:MAX_MESSAGE_CHARS - 1]  '),
    ("jsonl", 'if type(message) is not str:\n            return self._bad()\n        self.error_text', 'if False:\n            return self._bad()\n        self.error_text',),
    ("jsonl", 'self.reported = (clean_text(engine), clean_text(version))', 'self.reported = (engine, version)'),
    ("jsonl", 'if self._stage > 1:\n            return self._bad()', 'if False:\n            return self._bad()'),
    ("jsonl", 'or set(obj) != _LINE_KEYS[kind] or self._stage == 3:', 'or set(obj) != _LINE_KEYS[kind]:'),
    ("jsonl", 'if self._stage != 2 or type(cells) is not list or len(cells) != 3 + self._n_cells:', 'if self._stage != 2 or type(cells) is not list or len(cells) < 3 + self._n_cells:'),
    ("jsonl", 'if not _finite(done) or not 0 <= done <= 1:', 'if not _finite(done) or not 0 <= done <= 2:'),
    ("jsonl", 'if not self._binner.rows:\n            raise FaceError("no_rows")', 'if False:\n            raise FaceError("no_rows")'),
    ("jsonl", 'if self._done_frames != self._binner.rows:', 'if False:'),
    ("jsonl", 'if self.invalid_lines:\n            notes.append', 'if False:\n            notes.append'),
    ("jsonl_fuzz", 'v = t * 1e3', 'v = t * 1e6'),
    ("jsonl_fuzz", 'self._binner.add(t_us, bool(found), conf, [cells[3 + i] for i, _ in self._plan.kept])', 'self._binner.add(t_us, bool(found), conf, [cells[2 + i] for i, _ in self._plan.kept])'),
    ("jsonl_fuzz", 'self._binner.add(t_us, bool(found), conf, [cells[3 + i] for i, _ in self._plan.kept])', 'self._binner.add(t_us, True, conf, [cells[3 + i] for i, _ in self._plan.kept])'),
    ("jsonl_fuzz", 'self._binner.add(t_us, bool(found), conf, [cells[3 + i] for i, _ in self._plan.kept])', 'self._binner.add(t_us, bool(found), 1.0, [cells[3 + i] for i, _ in self._plan.kept])'),
    ("jsonl_limits", 'if size > MAX_LINE_BYTES:', 'if size >= MAX_LINE_BYTES:'),
    ("jsonl_limits", 'if self.invalid_lines > MAX_INVALID_LINES:', 'if self.invalid_lines >= MAX_INVALID_LINES:'),
    ("jsonl_limits", 'if self.bytes_seen > MAX_OUTPUT_BYTES:', 'if self.bytes_seen >= MAX_OUTPUT_BYTES:'),
    ("jsonl_limits", 'if self._binner.rows >= MAX_ROWS:\n            raise FaceError("too_many_rows")\n        self._binner.add', 'if self._binner.rows > MAX_ROWS:\n            raise FaceError("too_many_rows")\n        self._binner.add'),
    ("jsonl_limits", 'size = len(raw.encode("utf-8", "surrogatepass"))', 'size = len(raw)'),
    ("jsonl_limits", 'if self._hook is not None:\n            self._hook("line")', 'if self._hook is not None:\n            self._hook("lines")'),
    ("jsonl_gate", 'def feed(self, raw) -> Event:\n        require(self._permit)', 'def feed(self, raw) -> Event:\n        pass'),
    ("jsonl_gate", 'def finish(self) -> BinnedResult:\n        """The BinnedResult, after the last line. See the class text for the refusals."""\n        require(self._permit)', 'def finish(self) -> BinnedResult:\n        """The BinnedResult, after the last line. See the class text for the refusals."""\n        pass'),
    ("jsonl_gate", 'def __init__(self, permit, *, scale=DEFAULT_SCALE, start_ns: int = 0, hook: Callable[[str], None] | None = None):\n        require(permit)', 'def __init__(self, permit, *, scale=DEFAULT_SCALE, start_ns: int = 0, hook: Callable[[str], None] | None = None):\n        pass'),
    # --- the description of a program
    ("manifest", '_BAD_EXTENSIONS = (".bat", ".cmd", ".ps1", ".lnk",', '_BAD_EXTENSIONS = (".cmd", ".ps1", ".lnk",'),
    ("manifest", '_BAD_EXTENSIONS = (".bat", ".cmd", ".ps1", ".lnk",', '_BAD_EXTENSIONS = (".bat", ".ps1", ".lnk",'),
    ("manifest", '_BAD_EXTENSIONS = (".bat", ".cmd", ".ps1", ".lnk",', '_BAD_EXTENSIONS = (".bat", ".cmd", ".lnk",'),
    ("manifest", '_BAD_EXTENSIONS = (".bat", ".cmd", ".ps1", ".lnk",', '_BAD_EXTENSIONS = (".bat", ".cmd", ".ps1",'),
    ("manifest", 'base = element.rstrip(" .").lower()', 'base = element.lower()'),
    ("manifest", 'base = element.rstrip(" .").lower()', 'base = element.rstrip(" .")'),
    ("manifest", 'if "{" in el or "}" in el:\n            if el not in PLACEHOLDERS:', 'if el.startswith("{") and el.endswith("}"):\n            if el not in PLACEHOLDERS:'),
    ("manifest", 'if videos != 1:', 'if videos > 1:'),
    ("manifest", 'if videos != 1:', 'if videos < 1:'),
    ("manifest", 'any(part == ".." for part in re.split(r"[\\\\/]", element))', 'any(part == "..." for part in re.split(r"[\\\\/]", element))'),
    ("manifest", 'if _DRIVE.match(element) or element.startswith(("\\\\", "/")):', 'if _DRIVE.match(element):'),
    ("manifest", 'if _DRIVE.match(element) or element.startswith(("\\\\", "/")):', 'if element.startswith(("\\\\", "/")):'),
    ("manifest", 'if not _finite(idle) or not 0 < idle <= IDLE_S_MAX:', 'if not _finite(idle) or not 0 < idle < IDLE_S_MAX:'),
    ("manifest", 'if not _finite(idle) or not 0 < idle <= IDLE_S_MAX:', 'if not _finite(idle) or not 0 <= idle <= IDLE_S_MAX:'),
    ("manifest", 'if not _finite(timeout) or not 0 < timeout <= TIMEOUT_S_MAX:', 'if not _finite(timeout) or not 0 < timeout < TIMEOUT_S_MAX:'),
    ("manifest", 'licence = _text_field(obj, "licence", MAX_LICENCE_CHARS, reasons, "licence_missing")', 'licence = _text_field(obj, "licence", MAX_LICENCE_CHARS, [], "licence_missing")'),
    ("manifest", 'if type(licence_class) is not str or licence_class not in LICENCE_CLASSES:', 'if False:'),
    ("manifest", '"licence": self.licence, "licence_class": self.licence_class, "kind"', '"licence": self.licence, "kind"'),
    ("manifest", '"scale": [float(self.scale[0]), float(self.scale[1])],', '"scale": [float(self.scale[0])],'),
    ("manifest", '"command": list(self.command),', '"command": list(self.command)[:3],'),
    ("manifest", '"idle_s": float(self.idle_s),', '"idle_s": 0.0,'),
    ("manifest", '"name": self.name, "version": self.version,', '"name": self.name,'),
    ("manifest", '.hexdigest()[:8]\n\n\ndef manifest_hash', '.hexdigest()[:7]\n\n\ndef manifest_hash'),
    ("manifest", 'if cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):', 'if cat in ("Cc", "Cs", "Co", "Cn", "Zl", "Zp"):'),
    ("manifest", 'if cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):', 'if cat in ("Cc", "Cf", "Co", "Cn", "Zl", "Zp"):'),
    ("manifest", 'elif index == 0:\n            argv.append(os.path.join(engine_dir, el))', 'elif index == 0:\n            argv.append(el)'),
    ("manifest", 'if type(kind) is not str or kind not in KINDS:', 'if False:'),
    ("manifest", 'elif el == "{python}" and index != 0:', 'elif False:'),
    ("manifest", 'if fps is not None and (not _finite(fps) or not 1 <= fps <= 240):\n        reasons.append("fps_hint_invalid")', 'if fps is not None and (not _finite(fps) or not 1 <= fps <= 241):\n        reasons.append("fps_hint_invalid")'),
    ("manifest", 'if type(obj.get("protocol")) is not int or obj.get("protocol") != 1:', 'if obj.get("protocol") != 1:'),
    ("manifest", 'if any(type(k) is not str or k not in _MANIFEST_KEYS for k in obj):', 'if False:'),
    ("manifest", 'or not scale[0] < scale[1]):\n        reasons.append("scale_invalid")', 'or not scale[0] <= scale[1]):\n        reasons.append("scale_invalid")'),
    ("manifest", 'if type(command) is not list or not 1 <= len(command) <= MAX_COMMAND_ELEMENTS:', 'if type(command) is not list or not 1 <= len(command) <= MAX_COMMAND_ELEMENTS + 1:'),
    ("manifest", 'or not 1 <= len(el) <= MAX_ARGUMENT_CHARS or _CONTROL.search(el) for el in command):', 'or not 1 <= len(el) <= MAX_ARGUMENT_CHARS + 1 or _CONTROL.search(el) for el in command):'),
    ("manifest", 'elif ":" in el and index == 0:\n            faults.append("command_path")', 'elif False:\n            faults.append("command_path")'),
    ("manifest", 'if not first.rstrip(" .").lower().endswith(".exe"):', 'if not first.lower().endswith(".exe") and False:'),
    ("manifest", 'if type(value) is not str or len(value) > 4 * limit:', 'if type(value) is not str:'),
    ("manifest", 'return f"Made by the program {manifest.name} {manifest.version}, licence: {manifest.licence} ({manifest.licence_class}, {DECLARED_TEXT})."', 'return f"Made by the program {manifest.name} {manifest.version}, licence: {manifest.licence}."'),
    # --- the gate
    ("gate", 'if code is not None:\n                self._void_locked(key, ident)', 'if code is not None:\n                pass'),
    ("gate", 'return Verdict(code is None, code, None if code is None else SENTENCES[code], void, ident)', 'return Verdict(code is None, code, None if code is None else SENTENCES[code], False, ident)'),
    ("gate", 'if mine.file != binding_now.file:', 'if mine.file.size != binding_now.file.size:'),
    ("gate", 'if mine.file != binding_now.file:', 'if mine.file.digest != binding_now.file.digest:'),
    ("gate", 'if mine.engine != binding_now.engine:', 'if (mine.engine is None) != (binding_now.engine is None):'),
    ("gate", 'if mine.engine != binding_now.engine:', 'if mine.engine and binding_now.engine and mine.engine.manifest != binding_now.engine.manifest:'),
    ("gate", 'if mine.key != binding_now.key:\n        return "not_confirmed"', 'if False:\n        return "not_confirmed"'),
    ("gate", 'if confirmation.text_version != CONFIRMATION_VERSION or confirmation.text_sha256 != CONFIRMATION_SHA256:', 'if confirmation.text_version != CONFIRMATION_VERSION:'),
    ("gate", 'if confirmation.text_version != CONFIRMATION_VERSION or confirmation.text_sha256 != CONFIRMATION_SHA256:', 'if confirmation.text_sha256 != CONFIRMATION_SHA256:'),
    ("gate", 'text = f"{self.file.size}:{self.file.mtime_ns}:{self.file.digest}|"', 'text = f"{self.file.size}:{self.file.digest}|"'),
    ("gate", 'if binding.engine is not None and binding.engine.licence_class != "permissive" and not licence_checked:', 'if False:'),
    ("gate", 'if seen_mark is not None and seen_mark != binding.mark():', 'if False:'),
    ("gate", 'if type(version) is not int or version != CONFIRMATION_VERSION:', 'if version != CONFIRMATION_VERSION:'),
    ("gate", 'self._voided.pop(ident, None)\n            self._adopt_locked', 'self._adopt_locked'),
    ("permit", 'if entry is not None and entry.binding == binding:', 'if False:'),
    ("gate", 'if ident in self._voided:', 'if False:'),
    ("permit", 'if entry is not None and (ident is None or entry.ident == ident):\n            del self._records[key]', 'if False:\n            del self._records[key]'),
    ("gate", 'entry = self._records.pop(key, None)\n            for ident', 'entry = self._records.get(key)\n            for ident'),
    ("gate", 'while len(self._records) >= self._max:', 'while len(self._records) > self._max:'),
    ("permit", 'self._counts[name] += 1', 'self._counts[name] += 2'),
    ("gate", 'return Verdict(False, "record_invalid", SENTENCES["record_invalid"], True, None)', 'return Verdict(False, "record_invalid", SENTENCES["record_invalid"], False, None)'),
    ("gate", 'except FaceError:\n            return Verdict(False, "record_invalid"', 'except KeyError:\n            return Verdict(False, "record_invalid"'),
    ("gate", 'if not _valid_key(key) or not _valid_binding(binding_now) or binding_now.key != key:', 'if not _valid_key(key) or not _valid_binding(binding_now):'),
    ("gate", 'if record is None:\n            return Verdict(False, "not_confirmed", SENTENCES["not_confirmed"], False, None)', 'if record is None:\n            return Verdict(False, "not_confirmed", SENTENCES["not_confirmed"], True, None)'),
    ("gate", 'raise self._refuse(v.code, void=v.void)', 'raise self._refuse(v.code)'),
    ("record", 'return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]', 'return hashlib.sha256(text.encode("ascii")).hexdigest()[:12]'),
    ("record", 'or check_reference(obj["reference"]) != obj["reference"]):', '):'),
    ("record", 'if type(obj) is not dict or set(obj) != _RECORD_KEYS:', 'if type(obj) is not dict:'),
    ("record", 'text = json.dumps(record, sort_keys=True', 'text = json.dumps(record, sort_keys=False'),
    ("gate", 'return (isinstance(fp, Fingerprint) and type(fp.size) is int and fp.size >= 1', 'return (isinstance(fp, Fingerprint) and type(fp.size) is int and fp.size >= 0'),
    ("gate", 'and type(s.exe_mtime_ns) is int and abs(s.exe_mtime_ns) < 2 ** 63 and type(s.licence_class) is str and s.licence_class in LICENCE_CLASSES)', 'and type(s.exe_mtime_ns) is int and type(s.licence_class) is str and s.licence_class in LICENCE_CLASSES)'),
    ("record", '"engine": None if e is None else {"manifest": e.manifest,', '"engine": None if True else {"manifest": e.manifest,'),
    ("gate", 'return {"text_version": CONFIRMATION_VERSION, "text_sha256": CONFIRMATION_SHA256, "key": binding.key, "reference": ref,', 'return {"text_version": CONFIRMATION_VERSION, "text_sha256": CONFIRMATION_SHA256, "key": binding.key, "reference": reference,'),
    ("permit", 'return permit._started and not permit._ended and entry is not None and entry.serial == permit._serial', 'return permit._started and not permit._ended and entry is not None'),
    ("permit", 'if not isinstance(permit, Permit) or not permit.live():\n        raise FaceError("not_confirmed")', 'if not isinstance(permit, Permit):\n        raise FaceError("not_confirmed")'),
    ("permit", 'with self._lock:\n                permit._ended = True\n            self._note("end")', 'with self._lock:\n                pass\n            self._note("end")'),
    ("permit", 'if permit._started or permit._ended:\n                code = "permit_used"', 'if permit._ended:\n                code = "permit_used"'),
    ("permit", 'permit._ended = True\n            self._void_locked(permit._key, permit._ident)', 'permit._ended = True'),
    ("permit", 'if not isinstance(permit, Permit) or permit._gate is not self or code not in ("file_changed", "engine_changed"):', 'if not isinstance(permit, Permit) or permit._gate is not self:'),
    ("permit", 'permit._started = True\n', 'permit._started = False\n'),
    ("no_read", 'if n % REQUIRE_EVERY == 0:\n            require(permit)', 'if n % REQUIRE_EVERY == 1:\n            require(permit)'),
    ("no_read", 'if n % REQUIRE_EVERY == 0:\n            require(permit)', 'if n % REQUIRE_EVERY == 0:\n            pass'),
    ("no_read", '    require(permit)\n    _check_scale(scale)\n    _check_start(start_ns)\n    if fps is not None', '    _check_scale(scale)\n    _check_start(start_ns)\n    if fps is not None'),
    ("no_read", '    require(permit)\n    if not binner.rows:', '    if not binner.rows:'),
    # --- the fingerprint and the scene video
    ("fingerprint", 'spread = [(size - BLOCK_BYTES) * i // (INTERIOR_BLOCKS + 1) for i in range(1, INTERIOR_BLOCKS + 1)]', 'spread = [size * i // (INTERIOR_BLOCKS + 1) for i in range(1, INTERIOR_BLOCKS + 1)]'),
    ("fingerprint", 'return tuple((offset, BLOCK_BYTES) for offset in [0, *spread, size - BLOCK_BYTES])', 'return tuple((offset, BLOCK_BYTES) for offset in [0, *spread])'),
    ("fingerprint", 'digest.update(data)\n', 'pass\n'),
    ("fingerprint", 'if not isinstance(data, (bytes, bytearray)) or len(data) != length:', 'if not isinstance(data, (bytes, bytearray)):'),
    ("fingerprint", 'size, mtime_ns = info.st_size, info.st_mtime_ns', 'size, mtime_ns = info.st_size, 0'),
    ("fingerprint", 'return hashlib.sha256(f"{self.size}:{self.mtime_ns}:{self.digest}".encode("ascii")).hexdigest()[:12]', 'return hashlib.sha256(f"{self.size}:{self.digest}".encode("ascii")).hexdigest()[:12]'),
    ("fingerprint", 'return isinstance(other, Fingerprint) and self.content_key() == other.content_key()', 'return isinstance(other, Fingerprint) and self == other'),
    ("fingerprint", 'return isinstance(other, Fingerprint) and self.content_key() == other.content_key()', 'return isinstance(other, Fingerprint) and self.size == other.size'),
    ("fingerprint", 'if type(mtime_ns) is not int or abs(mtime_ns) >= _INT_LIMIT:\n        raise FaceError("request_invalid")', 'if False:\n        raise FaceError("request_invalid")'),
    ("fingerprint", 'except (OSError, ValueError, AttributeError, TypeError):\n            unreadable = True', 'except (OSError, ValueError):\n            unreadable = True'),
    ("scene", 'if place.rstrip(" .").lower().endswith(".zip") or any(same_place(place, z) for z in zip_places):', 'if place.lower().endswith(".zip") or any(same_place(place, z) for z in zip_places):'),
    ("scene", 'if place.rstrip(" .").lower().endswith(".zip") or any(same_place(place, z) for z in zip_places):', 'if place.rstrip(" .").endswith(".zip") or any(same_place(place, z) for z in zip_places):'),
    ("scene", 'if place.rstrip(" .").lower().endswith(".zip") or any(same_place(place, z) for z in zip_places):', 'if place.rstrip(" .").lower().endswith(".zip"):'),
    ("scene", 'text = place.replace("\\\\", "/").lower()', 'text = place.replace("\\\\", "/")'),
    ("scene", 'if text.startswith("//?/"):\n        text = text[4:]', 'if False:\n        text = text[4:]'),
    ("scene", 'return text.rstrip("/")', 'return text'),
    ("scene", 'if any(fp.same_content(s) for s in scene_fps):\n        return "scene_video"', 'if any(fp == s for s in scene_fps):\n        return "scene_video"'),
    ("scene", 'code = scene_video_problem(place, fp, zip_places=zip_places, scene_fps=scene_fps)\n    if code is not None:\n        raise FaceError(code)', 'code = scene_video_problem(place, fp, zip_places=zip_places, scene_fps=scene_fps)\n    if code == "zip_file":\n        raise FaceError(code)'),
    # --- the reference, the date, the saved result
    ("reference", 'or not any(ch in "0123456789" for ch in tidy)', 'or False'),
    ("reference", 'or len(_LONG_WORD.findall(tidy)) > 2):', 'or len(_LONG_WORD.findall(tidy)) > 3):'),
    ("reference", 'or len(_LONG_WORD.findall(tidy)) > 2):', 'or len(_LONG_WORD.findall(tidy)) > 1):'),
    ("reference", 'if (not REFERENCE_MIN <= len(tidy) <= REFERENCE_MAX or', 'if (not REFERENCE_MIN <= len(tidy) < REFERENCE_MAX or'),
    ("reference", 'if (not REFERENCE_MIN <= len(tidy) <= REFERENCE_MAX or', 'if (not REFERENCE_MIN < len(tidy) <= REFERENCE_MAX or'),
    ("reference", 'or _UUID_LIKE.search(tidy)', 'or False'),
    ("reference", 'tidy = re.sub(r" {2,}", " ", text.strip(" "))', 'tidy = re.sub(r" {2,}", " ", text.strip())'),
    ("reference", 'tidy = re.sub(r" {2,}", " ", text.strip(" "))', 'tidy = text.strip(" ")'),
    ("reference", 'datetime.datetime(*(int(g) for g in m.groups()))', 'pass'),
    ("reference", '_UTC = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z")', '_UTC = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2}):([0-9]{2})Z?")'),
    ("result_json", 'elif _finite(v) and column.lo <= v <= column.hi:', 'elif _finite(v):'),
    ("result_json", 'if tracks[-1].id != SHARE_ID or len({t.id for t in tracks}) != len(tracks):', 'if False:'),
    ("result_json", 'or any(type(t) is not str or len(t) > 400 or clean_text(t) != t for t in notes)):', 'or any(type(t) is not str or len(t) > 400 for t in notes)):'),
    ("result_json", 'type(obj["version"]) is not int or obj["version"] != RESULT_VERSION', 'obj["version"] != RESULT_VERSION'),
    ("result_json", '"scales": {t.id: [t.lo, t.hi] for t in result.tracks}, "series": {t.id: [None if v != v else v for v in t.values] for t in result.tracks},', '"scales": {t.id: [t.lo, t.hi] for t in result.tracks}, "series": {t.id: [0.0 if v != v else v for v in t.values] for t in result.tracks},'),
    ("result_json", 'if suffix == "c" and [float(scale[0]), float(scale[1])] != [0.0, 1.0]:', 'if False:'),
    ("result_json", 'if scale != [0.0, 1.0] and scale != [0, 1]:', 'if False:'),
    ("result_json", 'or not 1 <= len(series) <= MAX_COLUMNS + 1 or SHARE_ID not in series:', 'or not 1 <= len(series) <= MAX_COLUMNS + 2 or SHARE_ID not in series:'),
    # --- the words
    ("words", 'They are guesses about facial movement, not measurements of muscles', 'They are measurements of facial movement, not guesses about muscles'),
    ("words", 'FACS_REVIEWED = False', 'FACS_REVIEWED = True'),
    ("words", 'label = f"{_au_name(au)} (estimated strength)"', 'label = f"{_au_name(au)}"'),
    ("words", 'unit = f"estimated strength (scale {lo:g} to {hi:g})"', 'unit = f"scale {lo:g} to {hi:g}"'),
    ("words", 'The recording may also contain other people\'s faces. " + ESTIMATE_SENTENCE)', '" + ESTIMATE_SENTENCE)'),
    ("words", 'ESTIMATE_SENTENCE = "The results are estimates of facial movement, not feelings."', 'ESTIMATE_SENTENCE = "The results are facial movement, not feelings."'),
    ("words", 'SHARE_ID = "face_usable_est"', 'SHARE_ID = "face_usable"'),
    ("words", 'DECLARED_TEXT = "declared by whoever set it up"', 'DECLARED_TEXT = "verified"'),
    ("words", 'GROUP = "Face camera (estimated)"', 'GROUP = "Face camera"'),
    ("words", 'ENGINE_SAYS = "The program says: "', 'ENGINE_SAYS = ""'),
    ("words", 'words = clean_text(text)[:MAX_MESSAGE_CHARS].strip()', 'words = text[:MAX_MESSAGE_CHARS]'),
    ("words", 'words = clean_text(text)[:MAX_MESSAGE_CHARS].strip()', 'words = clean_text(text).strip()'),
    ("words", 'return ENGINE_SAYS + words if words else ENGINE_SILENT', 'return ENGINE_SAYS + words'),
    ("words", 'SOURCE = "face camera"', 'SOURCE = "eye tracker"'),
    ("words", '4: "brow lowerer", 5: "upper lid raiser"', '4: "brow raiser", 5: "upper lid raiser"'),
    ("words", 'CAVEAT_IDS: tuple[str, ...] = tuple(c.id for c in CAVEATS)', 'CAVEAT_IDS: tuple[str, ...] = tuple(c.id for c in CAVEATS)[:7]'),
    ("words", '"the step, or a value could not be used. A still face is not the same as a gap, and gaps are not filled in."),', '"the step, or a value could not be used. Gaps are filled in."),'),
    ("words", 'no frame fell into "', 'no frame fell into the step "'),
    ("words", 'time_ms [start of each {BIN_MS / 1000:g} second step;', 'time_ms [end of each {BIN_MS / 1000:g} second step;'),
    ("words", 'each value is the mean of the usable frames of its step]"', 'each value is the mean of all the frames of its step]"'),
    ("words", 'less than half sure of it (a limit that GazeWake chose: 0.5)', 'less than half sure of it'),
    ("words", 'was at least half sure of it (a limit that GazeWake chose: a confidence of 0.5 or more)', 'found a face it could use'),
    ("words", 'FACS_REVIEW_NOTE = ("The names of the action units were entered from memory', 'FACS_REVIEW_NOTE = ("The names of the action units were checked against the manual by a person; no memory involved'),
    ("words", 'return Column(ident, kind, au, label, unit, f"{ident} [{unit}]", description, lo, hi)', 'return Column(ident, kind, au, label, unit, ident, description, lo, hi)'),
    ("words", 'if type(au) is not int or not 1 <= au <= 46 or suffix not in ("r", "c"):', 'if type(au) is not int or not 1 <= au <= 99 or suffix not in ("r", "c"):'),
    ("words", 'ident = f"face_au{au:02d}_{suffix}_est"', 'ident = f"face_au{au:02d}_{suffix}"'),
    ("csv", 'if fps is not None and (not _finite(fps) or not 1 <= fps <= 240):\n        raise FaceError("fps_invalid")', 'if fps is not None and (not _finite(fps) or not 1 <= fps <= 241):\n        raise FaceError("fps_invalid")'),
    ("csv", 'if plan.time_index is None and (plan.frame_index is None or fps is None):', 'if plan.time_index is None and (plan.frame_index is None and fps is None):'),
    ("csv_fuzz", 'if not (found is True and conf is not None and conf >= self._min_conf):', 'if not (conf is not None and conf >= self._min_conf):'),
    ("csv_fuzz", 'self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else _NAN)', 'self._out[i].append(min(max(round(self._sum[i] / c, VALUE_DECIMALS), lo), hi) + 0.0 if c else 0.0)'),
    ("csv_fuzz", 'SCALE_TOLERANCE = 0.02 ', 'SCALE_TOLERANCE = 0.05 '),
    ("csv_fuzz", 'self._sum[i] += min(max(float(x), lo), hi)', 'self._sum[i] += float(x)'),
    ("csv_fuzz", 'k = t_us // self._bin_us', 'k = (t_us - 1) // self._bin_us'),
    ("csv_fuzz", 'for out in self._out:\n                out.append(_NAN)', 'for out in self._out:\n                out.append(0.0)'),
    ("csv_fuzz", 'return round(v) if math.isfinite(v) else None', 'return int(v) if math.isfinite(v) else None'),
    ("csv_fuzz", 'if len(row) < width:', 'if len(row) < width + 1:'),
    ("permit", 'elif entry is None or entry.serial != permit._serial:\n                code = "confirmation_withdrawn"\n            elif binding_now != permit._binding:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                self._void_locked', 'elif entry is None:\n                code = "confirmation_withdrawn"\n            elif binding_now != permit._binding:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                self._void_locked'),
    ("permit", 'elif binding_now != permit._binding:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                self._void_locked', 'elif False:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                self._void_locked'),
    ("permit", 'code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                self._void_locked', 'code = "file_changed"\n                void = True\n                self._void_locked'),
    ("permit", 'if void and self._hook is not None:\n                self._hook("void")\n            raise self._refuse(code, void=void)\n        self._note("start")', 'if False:\n                self._hook("void")\n            raise self._refuse(code, void=void)\n        self._note("start")'),
    ("permit", 'elif binding_now != permit._binding:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                permit._ended = True', 'elif False:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                permit._ended = True'),
    ("permit", 'permit._ended = True\n                self._void_locked(permit._key, entry.ident)', 'permit._ended = True'),
    ("permit", 'if not permit._started or permit._ended:\n                code = "not_confirmed"', 'if not permit._started:\n                code = "not_confirmed"'),
    ("permit", 'if not permit._started or permit._ended:\n                code = "not_confirmed"', 'if permit._ended:\n                code = "not_confirmed"'),
    ("permit", 'self._note("verify")', 'pass'),
    ("permit", 'if void and self._hook is not None:\n                self._hook("void")\n            raise self._refuse(code, void=void)\n        self._note("verify")', 'if False:\n                self._hook("void")\n            raise self._refuse(code, void=void)\n        self._note("verify")'),
    ("permit", 'elif entry is None or entry.serial != permit._serial:\n                code = "confirmation_withdrawn"\n            elif binding_now != permit._binding:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                permit._ended = True', 'elif entry is None:\n                code = "confirmation_withdrawn"\n            elif binding_now != permit._binding:\n                code = "file_changed" if binding_now.file != permit._binding.file or binding_now.key != permit._binding.key else "engine_changed"\n                void = True\n                permit._ended = True'),
    ("hostile", 'return t is int and -_INT_LIMIT <= x <= _INT_LIMIT', 'return t is int and math.isfinite(x)'),
    ("hostile", '_INT_LIMIT = 2 ** 63 ', '_INT_LIMIT = 2 ** 5000 '),
    ("hostile", 'if self._stage != 2 or type(frames) is not int or not 0 <= frames <= MAX_ROWS:', 'if self._stage != 2 or type(frames) is not int or frames < 0:'),
    ("hostile", 'or not all(_finite(x) and abs(x) <= 1e6 for x in scale) or not scale[0] < scale[1]:\n            raise FaceError("scale_invalid")\n        lo, hi', 'or not all(_finite(x) for x in scale) or not scale[0] < scale[1]:\n            raise FaceError("scale_invalid")\n        lo, hi'),
    ("hostile", 'if type(size) is not int or not 0 < size <= 2 ** 62:', 'if type(size) is not int or not 0 < size:'),
    ("hostile", 'if x is None or not _finite(x):\n                self.gaps_nonfinite += 1', 'if x is None or not _is_number(x) or not math.isfinite(x):\n                self.gaps_nonfinite += 1'),
    ("hostile", 'if c is None or not _finite(c):\n        return None', 'if c is None or not _is_number(c) or not math.isfinite(c):\n        return None'),
    ("hostile", 'if not _finite(t) or type(found) is not int', 'if not _is_number(t) or not math.isfinite(t) or type(found) is not int'),
    ("hostile", 'if not _finite(done) or not 0 <= done <= 1:', 'if not _is_number(done) or not math.isfinite(done) or not 0 <= done <= 1:'),
    ("hostile", 'if type(mtime_ns) is not int or abs(mtime_ns) >= _INT_LIMIT:', 'if type(mtime_ns) is not int:'),
    ("stamp", 'STAMP_EXTENSIONS = (".exe", ".py", ".pyw",', 'STAMP_EXTENSIONS = (".exe", ".pyw",'),
    ("stamp", '".pyd", ".dll", ".onnx",', '".pyd", ".dll",'),
    ("stamp", 'if el in PLACEHOLDERS or "{" in el or "}" in el or el.startswith("-"):', 'if el in PLACEHOLDERS or "{" in el or "}" in el:'),
    ("stamp", 'if el.rstrip(" .").lower().endswith(STAMP_EXTENSIONS) and el not in out:', 'if el.rstrip(" .").endswith(STAMP_EXTENSIONS) and el not in out:'),
    ("stamp", 'if el.rstrip(" .").lower().endswith(STAMP_EXTENSIONS) and el not in out:', 'if el.lower().endswith(STAMP_EXTENSIONS) and el not in out:'),
    ("stamp", 'if el.rstrip(" .").lower().endswith(STAMP_EXTENSIONS) and el not in out:', 'if el.rstrip(" .").lower().endswith(STAMP_EXTENSIONS):'),
    ("stamp", 'return None if stamp_targets(manifest) else STAMP_LIMIT_TEXT', 'return STAMP_LIMIT_TEXT if stamp_targets(manifest) else None'),
    ("stamp", 'files = hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode("ascii")).hexdigest()', 'files = hashlib.sha256(json.dumps(pairs[:1], separators=(",", ":")).encode("ascii")).hexdigest()'),
    ("stamp", 'files = hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode("ascii")).hexdigest()', 'files = hashlib.sha256(json.dumps(sorted(pairs), separators=(",", ":")).encode("ascii")).hexdigest()'),
    ("stamp", 'return EngineStamp(manifest_hash(manifest), sum(i[0] for i in infos), max((i[1] for i in infos), default=0), manifest.licence_class, files)', 'return EngineStamp(manifest_hash(manifest), max((i[0] for i in infos), default=0), max((i[1] for i in infos), default=0), manifest.licence_class, files)'),
    ("stamp", 'return EngineStamp(manifest_hash(manifest), sum(i[0] for i in infos), max((i[1] for i in infos), default=0), manifest.licence_class, files)', 'return EngineStamp(manifest_hash(manifest), sum(i[0] for i in infos), min((i[1] for i in infos), default=0), manifest.licence_class, files)'),
    ("stamp", 'return EngineStamp(manifest_hash(manifest), sum(i[0] for i in infos), max((i[1] for i in infos), default=0), manifest.licence_class, files)', 'return EngineStamp(manifest_hash(manifest), sum(i[0] for i in infos), max((i[1] for i in infos), default=0), "permissive", files)'),
    ("stamp", 'ok = type(infos) in (list, tuple) and len(infos) == len(targets) and', 'ok = type(infos) in (list, tuple) and'),
    ("stamp", 'i[0] >= 0 and abs(i[1]) < _INT_LIMIT for i in infos)', 'abs(i[1]) < _INT_LIMIT for i in infos)'),
    ("stamp", 'if not isinstance(manifest, Manifest):\n        raise FaceError("request_invalid")\n    targets = stamp_targets(manifest)', 'targets = stamp_targets(manifest)'),
    ("gate", '("-" if e is None else f"{e.manifest}:{e.exe_size}:{e.exe_mtime_ns}:{e.licence_class}:{e.files}")', '("-" if e is None else f"{e.manifest}:{e.exe_size}:{e.exe_mtime_ns}:{e.licence_class}")'),
    ("record", '"files": e.files}}', '"files": e.manifest}}'),
    ("record", 'e["licence_class"], e["files"])', 'e["licence_class"], e["manifest"])'),
    ("manifest", 'faults = _check_command(list(manifest.command) if type(manifest.command) in (list, tuple) else None)[1]\n    if faults:\n        raise FaceError(faults[0])', 'faults = None'),
]


# ---------------------------------------------------------------------------------------------------------------------------------
# the harness: the checks are worth something only if they can fail
# ---------------------------------------------------------------------------------------------------------------------------------
def caught(exc) -> bool:
    """A mutant counts as caught only when the check SAYS so: an AssertionError, or a FaceError that the mutant raised where the check wanted none. A NameError, an AttributeError or a TypeError
    means that the mutant is broken, not that the check noticed anything."""
    return isinstance(exc, AssertionError) or type(exc).__name__ == "FaceError"


class Mutations(unittest.TestCase):
    """The checks are run on mutated copies of the module (never on the real file); each must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(F)

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL), {name for name, _, _ in MUTATIONS} - set(CENTRAL))
        before = set(threading.enumerate())
        self.addCleanup(lambda: self.assertEqual([t.name for t in threading.enumerate() if t not in before and t.is_alive()], [], "a faulty copy left a thread behind"))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]!r} -> {replacement[:50]!r}"):
                self.assertEqual(SOURCE.count(needle), 1, "the anchor of a mutant must occur exactly once in the source (a stale anchor is a failure, never a 'caught')")
                self.assertNotEqual(needle, replacement)
                mutant = load_mutant(needle, replacement)
                try:
                    CENTRAL[name](mutant)
                except BaseException as e:                                                                   # noqa: BLE001
                    self.assertTrue(caught(e), f"the mutant broke instead of being caught by the check {name!r}: {type(e).__name__}: {e}")
                else:
                    self.fail(f"the check {name!r} did not notice the change {replacement!r}")

    def test_every_central_check_has_mutants_and_most_have_several(self):
        counts = {name: sum(1 for n, _, _ in MUTATIONS if n == name) for name in CENTRAL}
        self.assertEqual(sorted(name for name, n in counts.items() if n == 0), [], "a central check that no mutant is aimed at")
        self.assertEqual(sorted(name for name, n in counts.items() if n < 3), [], counts)
        self.assertGreaterEqual(len(MUTATIONS), 200)

    def test_the_real_file_is_the_one_the_mutants_are_cut_from(self):
        self.assertEqual(SOURCE, Path(F.__file__).read_text(encoding="utf-8"))

    def test_a_stale_anchor_and_a_change_that_changes_nothing_are_refused_by_the_harness(self):
        with self.assertRaises(AssertionError):
            load_mutant("this text is not in the module " * 2, "x")
        with self.assertRaises(AssertionError):
            load_mutant("FEATURE = ", "FEATURE = ")
        with self.assertRaises(AssertionError):
            load_mutant("NS = ", "NS = ")                                                                      # two places have this text: not exactly once

    def test_a_mutant_that_merely_breaks_is_not_counted_as_caught(self):
        broken = load_mutant("        if self._finished:\n            raise FaceError(\"request_invalid\")\n        if type(t_us)", "        raise NameError('x')\n        if type(t_us)")
        with self.assertRaises(NameError) as ctx:
            chk_binner(broken)
        self.assertFalse(caught(ctx.exception))
        self.assertTrue(caught(AssertionError("x")))
        wrong = load_mutant("MIN_CONFIDENCE = 0.5 ", "MIN_CONFIDENCE = 0.6 ")
        with self.assertRaises(AssertionError) as ctx:
            chk_binner(wrong)
        self.assertTrue(caught(ctx.exception))
        self.assertTrue(caught(F.FaceError("request_invalid")) and caught(wrong.FaceError("request_invalid")))
        self.assertFalse(caught(ValueError("x")) or caught(TypeError("x")) or caught(KeyError("x")))


# ---------------------------------------------------------------------------------------------------------------------------------
# the names and shapes that the other modules build on
# ---------------------------------------------------------------------------------------------------------------------------------
class PublicNames(unittest.TestCase):
    def test_every_exported_name_exists_and_every_public_name_is_exported(self):
        exported = set(F.__all__)
        self.assertEqual(len(F.__all__), len(exported), "a name is exported twice")
        self.assertEqual(sorted(n for n in exported if not hasattr(F, n)), [])
        public = {n for n, v in vars(F).items() if not n.startswith("_") and ((isinstance(v, (types.FunctionType, type)) and getattr(v, "__module__", "") == F.__name__) or n.isupper())}
        self.assertEqual(sorted(public - exported), [], "a public name that is not in __all__")

    def test_the_shapes(self):
        import dataclasses
        self.assertEqual(F.Event._fields, ("kind", "value"))
        self.assertEqual(F.Column._fields, ("id", "kind", "au", "label", "unit", "header", "description", "lo", "hi"))
        self.assertEqual(F.BinnedTrack._fields, ("id", "kind", "au", "label", "unit", "header", "description", "lo", "hi", "times_ns", "values", "numbers"))
        self.assertEqual(F.BinnedResult._fields, ("bin_ms", "start_ns", "first_bin", "times_ns", "tracks", "rows", "rows_usable", "stats", "notes"))
        self.assertEqual(F.Manifest._fields, ("name", "version", "licence", "licence_class", "kind", "scale", "output", "command", "idle_s", "timeout_s", "fps_hint"))
        self.assertEqual(F.ManifestCheck._fields, ("usable", "manifest", "reasons", "why_not", "name", "version", "licence", "licence_class"))
        self.assertEqual(F.EngineStamp._fields, ("manifest", "exe_size", "exe_mtime_ns", "licence_class", "files"))
        self.assertEqual(F.Confirmation._fields, ("text_version", "text_sha256", "reference", "given_utc", "licence_checked", "binding"))
        self.assertEqual(F.Verdict._fields, ("valid", "code", "text", "void", "ident"))
        self.assertEqual(F.Caveat._fields, ("id", "text"))
        self.assertEqual([f.name for f in dataclasses.fields(F.Binding)], ["key", "file", "engine"])
        self.assertEqual([f.name for f in dataclasses.fields(F.Fingerprint)], ["size", "mtime_ns", "digest"])
        self.assertTrue(F.Binding.__dataclass_params__.frozen and F.Fingerprint.__dataclass_params__.frozen)
        self.assertEqual(sorted(F.limits()), ["bin_ms", "idle_s_max", "max_bins", "max_columns", "max_csv_bytes", "max_csv_columns", "max_invalid_lines", "max_line_bytes", "max_message_chars",
                                                "max_output_bytes", "max_rows", "max_time_s", "min_confidence", "reference", "scale_tolerance", "timeout_s_max"])
        self.assertEqual((F.FEATURE, F.NS, F.FACE_FOLDER, F.CSV_SUFFIX, F.VIDEO_SUFFIXES, F.RESULT_VERSION, F.MAX_VOIDED, F.MAX_RECORDS, F.MAX_KEY_LENGTH),
                         ("face", 1_000_000_000, "face_camera", ".csv", (".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"), 1, 1024, 256, 100))
        self.assertEqual((F.MAX_CSV_BYTES, F.MAX_CSV_COLUMNS, F.MAX_CSV_LINE_CHARS, F.MAX_ROWS, F.MAX_RESULT_BYTES), (200 * 1024 * 1024, 2000, 100_000, 1_500_000, 40 * 1024 * 1024))
        self.assertEqual((F.MAX_NAME_CHARS, F.MAX_VERSION_CHARS, F.MAX_LICENCE_CHARS, F.MAX_COMMAND_ELEMENTS, F.MAX_ARGUMENT_CHARS, F.IDLE_S_DEFAULT, F.TIMEOUT_S_DEFAULT),
                         (80, 40, 200, 32, 260, 180, 14400))
        self.assertEqual((F.DEFAULT_SCALE, F.PRESENCE_SCALE, F.VALUE_DECIMALS, F.BLOCK_BYTES, F.INTERIOR_BLOCKS, F.TIME_LIMIT_NS), ((0.0, 5.0), (0.0, 1.0), 3, 4096, 8, 9_000_000_000_000_000_000))
        self.assertEqual(F.MAX_TIME_S * 1000, F.MAX_BINS * F.BIN_MS)

    def test_the_error_is_a_value_error_with_a_fixed_sentence_and_a_status_a_route_can_use(self):
        e = F.FaceError("not_confirmed")
        self.assertIsInstance(e, ValueError)
        self.assertEqual((e.code, e.status, e.void), ("not_confirmed", 412, False))
        with self.assertRaises(KeyError):
            F.FaceError("no such code")
        for code in F.CODES:
            self.assertLessEqual(len(F.SENTENCES[code]), 400, code)                                           # the page shows at most 400 characters of an error (docs/INTERFACES.md section 9)
            self.assertTrue(F.SENTENCES[code].endswith("."), code)
            self.assertTrue(contract.CODE_RE.match(code), code)

    def test_a_result_can_be_given_to_a_track_builder_without_the_module(self):
        res = parse(F, mini(["0.0,1,1", "0.2,2,0"]))
        for t in res.tracks:
            self.assertIsInstance(t.values, array.array)
            self.assertEqual(len(t.values), len(t.times_ns))
            self.assertTrue(all(isinstance(x, float) for x in t.values))
            self.assertTrue(t.id and t.label and t.unit and t.header and t.description)
        self.assertEqual(res.t_ms().tolist(), [0.0, 200.0])
        self.assertEqual(res.tracks[0].times_ns.tolist(), [0, 200_000_000])


# ---------------------------------------------------------------------------------------------------------------------------------
# the oracles are right (so that a check against them means something)
# ---------------------------------------------------------------------------------------------------------------------------------
class OraclesAreRight(unittest.TestCase):
    def test_the_blocks_of_the_fingerprint(self):
        self.assertEqual(O.plan(1), [(0, 1)])
        self.assertEqual(O.plan(4097), [(0, 4096), (4096, 1)])
        self.assertEqual(len(O.plan(40960)), 10)
        # 40,961 bytes: the last block starts at 36,865; the interior ones at the exact ninths of that, rounded down
        self.assertEqual(O.plan(40961), [(o, 4096) for o in (0, 4096, 8192, 12288, 16384, 20480, 24576, 28672, 32768, 36865)])
        self.assertEqual(O.plan(1_000_000)[1], (math.floor(Fraction(1_000_000 - 4096, 9)), 4096))

    def test_exact_numbers_and_rounding(self):
        self.assertEqual((O.exact("1_0"), O.exact(" 2.5 "), O.exact("1e3"), O.exact(".5"), O.exact("5."), O.exact("+.5e-1")), (None, Fraction(5, 2), Fraction(1000), Fraction(1, 2), Fraction(5), Fraction(1, 20)))
        self.assertEqual((O.exact(chr(0x663)), O.exact("nan"), O.exact("inf"), O.exact(""), O.exact(None), O.exact("0x10"), O.exact("1.5.2")), (None,) * 7)
        self.assertEqual((O.time_us("0.6"), O.time_us("8.2"), O.time_us("0.0000004"), O.time_us("-0.5"), O.time_us("abc"), O.time_us("600", "ms")), (600_000, 8_200_000, 0, -500_000, None, 600_000))
        self.assertEqual([O.quantize(x) for x in (Fraction(2, 3), Fraction(1, 8), Fraction(1, 2000), Fraction(3, 2000), Fraction(5, 2000), Fraction(0))], [0.667, 0.125, 0.0, 0.002, 0.002, 0.0])

    def test_the_steps_of_the_hand_computed_example(self):
        F_ = Fraction
        lines = [(0, True, F_(9, 10), [F_(1), F_(1)]), (40_000, True, F_(8, 10), [F_(2), F_(1)]), (80_000, False, F_(99, 100), [F_(4), F_(1)]), (199_999, True, F_(1, 2), [F_(3), F_(0)]),
                 (200_000, True, F_(9, 10), [F_(5), F_(1)]), (240_000, True, F_(4999, 10000), [F_(4), F_(1)]), (250_000, None, F_(1), [F_(4), F_(1)]), (260_000, True, None, [F_(4), F_(1)]),
                 (600_000, True, F_(3, 10), [F_(1), F_(1)]), (610_000, False, F_(9, 10), [F_(2), F_(1)]), (800_000, True, F_(1), [None, F_(1)]),
                 (1_000_000, True, F_(1), [F_(509, 100), F_(1019, 1000)]), (1_100_000, True, F_(1), [F_(511, 100), F_(-21, 1000)])]
        first, bins = O.oracle_bins(lines, [(0, 5), (0, 1)])
        steps, cols, share = O.expected_series(first, bins, 2)
        nan = NAN
        self.assertEqual(steps, [0, 1, 2, 3, 4, 5])
        self.assertTrue(O.same_numbers(cols[0], [2.0, 5.0, nan, nan, nan, 5.0]))
        self.assertTrue(O.same_numbers(cols[1], [0.667, 1.0, nan, nan, 1.0, 1.0]))
        self.assertTrue(O.same_numbers(share, [0.75, 0.25, nan, 0.0, 1.0, 1.0]))
        self.assertEqual(O.oracle_bins([], [(0, 5)]), (None, []))
        self.assertFalse(O.same_numbers([1.0], [1.0, 2.0]) or O.same_numbers([nan], [1.0]) or O.same_numbers([1.0], [nan]) or O.same_numbers([1.0], [1.5]))
        self.assertTrue(O.same_numbers([1.0], [1.0005], tol=0.001))

    def test_the_generators(self):
        a, b = O.signal_rows("garbage", 3, 40), O.signal_rows("garbage", 3, 40)
        self.assertEqual(a, b)
        self.assertNotEqual(a, O.signal_rows("garbage", 4, 40))
        for kind in ("constant", "ramp", "spikes", "dropout", "all_nan", "one_row", "duplicates", "gappy", "vfr", "low_conf", "late", "garbage"):
            rows = O.signal_rows(kind, 1, 60)
            times = [float(r["t"]) for r in rows]
            self.assertEqual(times, sorted(times), kind)
            self.assertEqual(len(rows), 1 if kind == "one_row" else 60, kind)
        self.assertTrue(any(r["found"] == "0" for r in O.signal_rows("dropout", 1, 60)))
        self.assertTrue(all(c == "" for r in O.signal_rows("all_nan", 1, 20) for c in r["r"] + r["c"]))
        self.assertTrue(any(float(r["conf"]) < 0.5 for r in O.signal_rows("low_conf", 1, 60)))
        self.assertTrue(any(a["t"] == b["t"] for a, b in zip(O.signal_rows("duplicates", 1, 60), O.signal_rows("duplicates", 1, 60)[1:])))
        t = [float(r["t"]) for r in O.signal_rows("gappy", 1, 60)]
        self.assertTrue(any(y - x >= 0.4 for x, y in zip(t, t[1:])))
        t = [round((y - x) * 1000) for x, y in zip(*(lambda s: (s, s[1:]))([float(r["t"]) for r in O.signal_rows("vfr", 1, 60)]))]
        self.assertGreater(len(set(t)), 3)
        self.assertTrue(any(abs(float(r["t"]) - 8.2) < 1e-9 for r in O.signal_rows("late", 1, 60)))
        self.assertTrue(any(c in ("abc", "1_0", "nan", "inf") for r in O.signal_rows("garbage", 1, 60) for c in r["r"]))

    def test_the_table_generator(self):
        head = O.openface_header(O.OTHER_STRENGTH, O.OTHER_PRESENCE)
        self.assertEqual(head[0], "frame")
        self.assertTrue(all(c.startswith(" ") for c in head[1:]))
        self.assertEqual(len(head), 5 + 53 + len(O.OTHER_STRENGTH) + len(O.OTHER_PRESENCE))
        self.assertEqual(head[-1], " AU43_c")
        self.assertEqual(len(O.openface_header((12,), (), geometry=False)), 6)
        import csv as csv_module
        import io as io_module
        text = O.openface_csv(O.signal_rows("ramp", 1, 5), (12, 26), (12,), extra=(O.CANARY_NAME,))
        rows = list(csv_module.reader(io_module.StringIO(text, newline="")))
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(len(r) == len(rows[0]) for r in rows))
        self.assertEqual(sum(1 for c in rows[1] if c == O.CANARY_NUMBER), 53 + 1)
        self.assertTrue(O.openface_csv([], (12,), (), bom=True).startswith(chr(0xFEFF)))
        self.assertIn(";", O.openface_csv(O.signal_rows("ramp", 1, 2), (12,), (), sep=";"))
        self.assertNotIn(O.CANARY_NUMBER, O.openface_csv(O.signal_rows("ramp", 1, 2), (12,), (), geometry=False))

    def test_the_fakes(self):
        h = O.FakeHandle(b"abcdef")
        h.seek(2)
        self.assertEqual(h.read(3), b"cde")
        self.assertEqual(h.reads, [(2, 3)])
        lines = O.CountingLines(["a", "b"])
        it = iter(lines)
        self.assertEqual((lines.asked, lines.iterated), (0, 1))
        next(it)
        self.assertEqual(lines.asked, 1)
        b = O.binding(F, n=3, size=7, mtime=8)
        self.assertEqual((b.key, b.file.size, b.file.mtime_ns, b.file.digest, b.engine), (O.KEY, 7, 8, "%064x" % 3, None))
        self.assertEqual(O.stamp(F, n=2).manifest, "%064x" % (2 + 10 ** 6))
        gate, permit, binding, record = O.live_permit(F)
        self.assertTrue(permit.live() and record["key"] == O.KEY)


# ---------------------------------------------------------------------------------------------------------------------------------
# the wording: a lint that works both ways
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
        for word in ("emotion", "happy", "angry", "sad", "stress", "personality", "attractive", "lie", "truth", "identity", "recognition", "mood", "feelings", "consent"):
            self.assertNotEqual(O.wording_problems(f"a {word} here", exempt=()), [], word)

    def test_every_alternative_of_every_rule_of_the_add_on_has_a_known_bad_word_of_its_own_and_none_can_be_dropped_unseen(self):
        for rule in O.FACE_RULES:
            alts = O.alternatives(rule.pattern)
            self.assertTrue(alts and all(alts), rule.name)
            for alt in alts:
                witnesses = [w for w in O.KNOWN_BAD[rule.name] if re.fullmatch(alt, w, re.I) and not any(re.fullmatch(o, w, re.I) for o in alts if o != alt)]
                self.assertTrue(witnesses, f"no known-bad word that only the alternative {alt!r} of the rule {rule.name!r} catches: add one to KNOWN_BAD")
                reduced = contract.BannedRule(rule.name, "|".join(o for o in alts if o != alt) or "(?!)", rule.reason)
                for w in witnesses:
                    self.assertNotEqual(O.wording_problems(w, exempt=()), [], f"{w!r} was not caught by the lint ({alt!r} of {rule.name!r})")
                shows = [w for w in witnesses if contract.banned_hits(w, (reduced,)) == []]
                self.assertTrue(shows, f"every word of {witnesses} is also caught without the alternative {alt!r} of {rule.name!r}: none of them shows that the alternative is there")

    def test_the_alternatives_of_a_pattern_are_split_outside_brackets_groups_and_escapes_only(self):
        self.assertEqual(O.alternatives("a|b(c|d)|[|]x|e" + chr(92) + "|f|g"), ["a", "b(c|d)", "[|]x", "e" + chr(92) + "|f", "g"])
        self.assertEqual(O.alternatives("single"), ["single"])
        self.assertEqual(O.alternatives("(?:a|b)|c"), ["(?:a|b)", "c"])
        self.assertEqual(len(O.alternatives(O.FACE_RULES[0].pattern)), 7)                                      # the identity rule: the number of its words, written here

    def test_the_one_denylist_object_says_what_the_oracle_says(self):
        for good in O.KNOWN_GOOD:
            self.assertIsNone(O.BANNED.search(good), good)
        for texts in O.KNOWN_BAD.values():
            for bad in texts:
                self.assertIsNotNone(O.BANNED.search(bad), bad)
        self.assertIsNotNone(O.BANNED.search("the person's consent"))

    def test_the_lint_matches_whole_words_only(self):
        self.assertEqual(O.wording_problems(["a client", "believe", "families", "identical twins", "the traces", "intensity", "tensor", "shyness", "enjoy", "applies"]), [])
        for bad in ("the identity", "Identity", "IDENTITY", "face-recognition", "recognisers", "emotion;", "'emotion'", "FaceRecognition", "face_identity", "attractiveness", "the truth", "untruthful", "a lie detector",
                    "Personality", "stress_level", "HRVStress", "happy.", "(sad)", "consent_given"):
            self.assertNotEqual(O.wording_problems(bad, exempt=()), [], bad)

    def test_the_one_exemption_is_exactly_one_sentence(self):
        sentence = O.STATIC_CAVEATS[0]
        self.assertEqual(O.STATIC_CAVEATS, ("The results are estimates of facial movement, not feelings.",))
        self.assertEqual(sentence, F.ESTIMATE_SENTENCE)
        self.assertEqual(O.wording_problems(sentence), [])
        self.assertEqual(O.wording_problems("Some words. " + sentence + " More words."), [])
        self.assertNotEqual(O.wording_problems("The results are estimates of facial movement, not feelings, of the person."), [])
        self.assertNotEqual(O.wording_problems("The results are estimates of facial movement, not feelings"), [])
        self.assertNotEqual(O.wording_problems("They show the feelings of the person."), [])
        self.assertNotEqual(O.wording_problems(sentence + " It shows how the person felt."), [])
        self.assertNotEqual(O.wording_problems(sentence, exempt=()), [])

    def shown(self):
        columns = [F.make_column(a, s) for a in range(1, 47) for s in "rc"] + [F.SHARE_COLUMN]
        return [*F.SENTENCES.values(), *F.STATE_TEXT.values(), *(c.text for c in F.CAVEATS), F.CONFIRMATION_TEXT, F.LICENCE_STATEMENT, F.EXPERIMENTAL_TEXT, F.CANNOT_CHECK_TEXT, F.REFERENCE_HINT,
                F.NO_ENGINE_TEXT, F.FINGERPRINT_NOTE, F.SCENE_LIMIT_TEXT, F.ENGINE_LIMIT_TEXT, F.RELOAD_NOTE, F.ALIGN_TEXT, F.FACS_REVIEW_NOTE, *F.FACS_LABELS.values(), F.GROUP, F.SOURCE, F.SHARE_ID,
                *(c.label for c in columns), *(c.unit for c in columns), *(c.description for c in columns), *(c.header for c in columns), *(c.id for c in columns),
                F.session_note(GIVEN), F.session_note(GIVEN, F.engine_stamp_text(F.validate_manifest(GOOD_MANIFEST).manifest)), F.STAMP_LIMIT_TEXT, F.ENGINE_SAYS, F.ENGINE_SILENT, F.engine_message("x")]

    def test_every_sentence_label_and_description_of_the_module_passes_and_every_interpreting_sentence_is_hedged(self):
        shown = self.shown()
        self.assertEqual(O.wording_problems(shown), [])
        self.assertNotEqual(O.wording_problems(F.CONFIRMATION_TEXT, exempt=()), [])
        self.assertNotEqual(O.wording_problems(F.CAVEATS[0].text, exempt=()), [])
        self.assertEqual(O.hedge_problems(shown), [])
        info = F.confirmation_info("copyleft")
        self.assertEqual(O.wording_problems([v for v in info.values() if isinstance(v, str)]), [])
        notes = []
        for kind in ("garbage", "all_nan", "dropout", "vfr"):
            notes += parse(F, O.openface_csv(O.signal_rows(kind, 2, 80), (12, 26), (12,))).notes
        notes += parse(F, mini(["x,1,1", "0.0,1,1", "0.2,1,1"], header="timestamp,AU12_r,gaze_x")).notes
        self.assertGreater(len(notes), 5)
        self.assertEqual(O.wording_problems(notes), [])
        self.assertEqual(O.hedge_problems(notes), [])

    def test_the_caveats_are_hedged_name_the_limits_and_each_is_one_sentence_block_of_their_own(self):
        by_id = {c.id: c.text for c in F.CAVEATS}
        self.assertIn("not feelings", by_id["movement_only"])
        self.assertIn("guesses", by_id["estimates"])
        self.assertIn("Nobody has checked", by_id["unchecked_here"])
        self.assertIn("may be worse", by_id["conditions"])
        self.assertIn("scale of the program", by_id["scale"])
        self.assertIn("not filled in", by_id["gaps"])
        self.assertIn("own clock", by_id["clock"])
        self.assertIn("personal data", by_id["privacy"])
        self.assertEqual(len({c.id for c in F.CAVEATS}), 8)
        for c in F.CAVEATS:
            self.assertTrue(c.text.strip() == c.text and "  " not in c.text and "\n" not in c.text and len(c.text) < 400, c.id)
        for banned_id in ("emotion", "feeling", "mood", "stress", "consent"):
            self.assertFalse(any(banned_id in i for i in F.CAVEAT_IDS))

    def test_every_string_in_the_source_passes_too_docstrings_and_comments_included(self):
        tree = ast.parse(SOURCE)
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertGreater(len(strings), 300)
        self.assertEqual(O.wording_problems(strings), [])
        self.assertEqual(O.raw_problems(SOURCE), [], "a word in a comment or a name of the source")

    def test_no_word_for_what_the_operator_does_is_consent_anywhere(self):
        for rel in ("gazewake/face.py",):
            self.assertNotIn("consent", (ROOT / rel).read_text(encoding="utf-8").lower(), rel)
        for text in (F.CONFIRMATION_TEXT, *F.SENTENCES.values(), *F.STATE_TEXT.values(), *F.CODES, *F.__all__):
            self.assertNotIn("consent", text.lower())
        self.assertIn("confirm", F.CONFIRMATION_TEXT.lower())

    def test_the_names_rule_works_both_ways(self):
        self.assertEqual(O.name_problems(["face_au12_r_est", "face_usable_est", "face_au12_r_est [estimated strength (scale 0 to 5)]"]), [])
        self.assertEqual(len(O.name_problems(["face_au12_r"])), 1)
        self.assertEqual(len(O.name_problems(["au12_r_est"])), 1)
        self.assertEqual(len(O.name_problems(["au12_r"])), 2)
        self.assertEqual(O.name_problems(["face_au12_r"], hedge=False), [])

    def test_a_hostile_name_stays_text_and_never_reaches_a_label(self):
        markup = "<img src=x onerror=alert(1)>"
        res = F.validate_manifest(dict(GOOD_MANIFEST, name=markup, version="<b>1</b>", licence="<script>x</script>"))
        self.assertTrue(res.usable)
        self.assertEqual((res.manifest.name, res.manifest.version), (markup, "<b>1</b>"))                      # kept as plain text: the page shows it with textContent and never as markup
        self.assertIn(markup, F.engine_stamp_text(res.manifest))
        table = parse(F, mini(["0.0,1,1"], header="timestamp,AU12_r,AU12_c," + markup))
        self.assertNotIn("<", repr(table) + " ".join(table.notes))
        self.assertEqual(table.stats["columns_unknown"], 1)
        r, *_ = reader_for(F)
        ev = r.feed(jline({"type": "error", "message": markup}))
        self.assertEqual(ev, F.Event("error", markup))                                                          # text only: shown after 'The program says' and never as markup


# ---------------------------------------------------------------------------------------------------------------------------------
# the source guard, purity, dormancy
# ---------------------------------------------------------------------------------------------------------------------------------
class SourceGuard(unittest.TestCase):
    def test_every_forbidden_mention_is_found_and_clean_code_passes(self):
        planted = {"import socket": "socket", "import socket as s": "socket", "from socket import socket": "socket", "import urllib.request": "urllib", "from urllib import parse": "urllib",
                   "import http.client": "http.client", "from http import client": "http", "import ssl": "ssl", "import ftplib": "ftplib", "import smtplib": "smtplib", "import asyncio": "asyncio",
                   "import subprocess": "subprocess", "from subprocess import run": "subprocess", "import ctypes": "ctypes", "from ctypes import windll": "ctypes", "import multiprocessing": "multiprocessing",
                   "import cv2": "cv2", "import cv2 as c": "cv2", "from cv2 import imread": "cv2", "import mediapipe as mp": "mediapipe", "from mediapipe.tasks import python": "mediapipe",
                   "import dlib": "dlib", "import feat": "feat", "from feat import Detector": "feat", "import numpy": "numpy", "import numpy as np": "numpy", "import torch": "torch", "import deepface": "deepface",
                   "from hsemotion import facial": "hsemotion", "import openface": "openface", "import onnxruntime": "onnxruntime", "from PIL import Image": "PIL", "import yaml": "yaml", "import requests": "requests",
                   "import not_a_real_module": "not_a_real_module", "# a socket": "socket", "x = 'sockets'": "socket", "# see urllib": "urllib", "x = 'http . client'": "http.client", "# ssl": "ssl",
                   "# uses subprocess": "subprocess", "x = 'consent'": "consent", "# the consent of": "consent", "# ftplib": "ftplib", "x = 'smtplib'": "smtplib",
                   "__import__('socket')": "socket", "__import__('urllib.request')": "urllib", "import importlib\nimportlib.import_module('cv2')": "cv2", "import importlib\nimportlib.import_module('http.client')": "http.client",
                   "import importlib\nimportlib.import_module(name)": "import_module", "import importlib\nimportlib.import_module(name='x' + y)": "import_module", "__import__(name)": "__import__",
                   "exec('1')": "exec", "eval('1')": "eval", "compile('1', 'f', 'eval')": "compile", "def f():\n    import mediapipe": "mediapipe", "try:\n    import cv2\nexcept ImportError:\n    cv2 = None": "cv2"}
        for source, token in planted.items():
            with self.subTest(source):
                problems = O.source_problems(source + "\n", "planted.py")
                self.assertTrue(problems, source)
                self.assertTrue(any(token in p for p in problems), (source, problems))
        for clean in ("import os\nimport re\nimport math\nx = 1", "import re\nrx = re.compile('x')\nx = obj.eval(1)", "from . import timeutil", "from .face import Gate", "from gazewake import face", "import threading\nfrom dataclasses import dataclass",
                      "import array\nimport csv\nimport hashlib\nimport json\nimport struct", "text = 'the scene video is never read'", "# the sound of a websocket", "import typing",
                      "x = 'a process'", "import os.path as p", "__import__('os')", "import importlib\nm = importlib.import_module('gazewake.face_io')",
                      "import importlib\nm = importlib.import_module(name='gazewake.face_io')", "x = 'ctypes'"):
            with self.subTest(clean):
                self.assertEqual(O.source_problems(clean + "\n", "clean.py"), [], clean)
        self.assertEqual(len(O.source_problems("def broken(:\n", "bad.py")), 1)

    def test_only_the_runner_may_start_programs(self):
        for source in ("import subprocess\n", "from subprocess import Popen\n", "import ctypes\n", "import ctypes.wintypes\n"):
            self.assertEqual(O.source_problems(source, "gazewake/face_engine.py", allow=("subprocess", "ctypes")), [], source)
            self.assertNotEqual(O.source_problems(source, "gazewake/face_io.py"), [], source)
        for source in ("import socket\n", "import cv2\n", "import urllib.request\n", "import multiprocessing\n", "x = 'consent'\n"):
            self.assertNotEqual(O.source_problems(source, "gazewake/face_engine.py", allow=("subprocess", "ctypes")), [], source)
        self.assertEqual(O.RUNNER_FILE, "gazewake/face_engine.py")

    def test_the_guard_finds_the_files_of_the_add_on_by_their_names_and_the_real_ones_are_clean(self):
        files = O.face_module_files(ROOT)
        self.assertIn("gazewake/face.py", files)
        self.assertTrue(all(f.startswith("gazewake/face") or f.startswith("gazewake/api_face") for f in files))
        self.assertEqual(O.tree_problems(ROOT), {}, "a face module mentions or imports something it must not")

    def test_a_planted_module_in_a_copy_of_the_tree_is_found_without_being_listed_anywhere(self):
        with tempfile.TemporaryDirectory(prefix="gw_face_guard_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "gazewake").mkdir()
            for name in ("face.py", "face_io.py", "face_engine.py", "api_face.py", "api_face_extra.py", "other.py", "aoi_surface.py"):
                (root / "gazewake" / name).write_text("import re\n", encoding="utf-8")
            self.assertEqual(O.tree_problems(root), {})
            self.assertEqual(O.face_module_files(root), ["gazewake/api_face.py", "gazewake/api_face_extra.py", "gazewake/face.py", "gazewake/face_engine.py", "gazewake/face_io.py"])
            (root / "gazewake" / "face_engine.py").write_text("import subprocess\nimport ctypes\n", encoding="utf-8")                          # allowed in the runner
            self.assertEqual(O.tree_problems(root), {})
            (root / "gazewake" / "face_later.py").write_text("import cv2\n", encoding="utf-8")
            (root / "gazewake" / "api_face_x.py").write_text("import subprocess\n", encoding="utf-8")                                         # not the runner
            (root / "gazewake" / "face_io.py").write_text("x = 'a socket'\n", encoding="utf-8")
            (root / "gazewake" / "other.py").write_text("import socket\n", encoding="utf-8")                                                  # not a face module: not this guard's business
            self.assertEqual(sorted(O.tree_problems(root)), ["gazewake/api_face_x.py", "gazewake/face_io.py", "gazewake/face_later.py"])
            (root / "gazewake" / "face_engine.py").write_text("import subprocess\nimport socket\n", encoding="utf-8")
            self.assertIn("gazewake/face_engine.py", O.tree_problems(root))


class Purity(unittest.TestCase):
    ALLOWED_IMPORTS = {"__future__", "array", "csv", "datetime", "hashlib", "itertools", "json", "math", "os", "re", "struct", "threading", "unicodedata", "collections", "dataclasses", "typing"}

    def test_the_module_imports_only_what_a_pure_module_needs_and_no_import_is_unused(self):
        tree = ast.parse(SOURCE)
        found, names = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
                names |= {(a.asname or a.name).split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "no import of another module of the program")
                found.add((node.module or "").split(".")[0])
                names |= {a.asname or a.name for a in node.names}
        self.assertEqual(found - self.ALLOWED_IMPORTS, set())
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
        self.assertEqual(sorted(n for n in names if n not in used and n != "annotations"), [])

    def test_the_only_thing_it_asks_of_the_system_is_fstat_on_a_handle_it_was_given_and_the_joining_of_two_texts(self):
        tree = ast.parse(SOURCE)
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "os"}
        self.assertEqual(used, {"fstat", "path"})
        paths = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Attribute) and n.value.attr == "path"}
        self.assertEqual(paths, {"join"})
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertEqual(calls & {"open", "print", "input", "exec", "eval", "compile", "__import__", "breakpoint"}, set())
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertEqual(attrs & {"Thread", "Timer", "write", "write_text", "write_bytes", "mkdir", "makedirs", "open", "time", "monotonic", "perf_counter", "time_ns", "sleep", "now", "utcnow", "today", "fromtimestamp",
                                  "environ", "getenv", "listdir", "scandir", "walk", "Popen", "system", "startfile", "urlopen", "connect", "socket"}, set())
        dt = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "datetime"}
        self.assertEqual(dt, {"datetime"})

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
        if isinstance(args[0], str) and os.path.basename(args[0]).lower().startswith(("features", "face")) and "gazewake" not in args[0].lower():
            events.append("opened " + os.path.basename(args[0]))
    elif name in ("os.listdir", "os.scandir") and args and isinstance(args[0], str) and os.environ.get("GAZEWAKE_HOME", "?") in args[0]:
        events.append(name + " in the home folder")
sys.addaudithook(hook)
sys.path.insert(0, sys.argv[1])
real_out, real_err = sys.stdout, sys.stderr
sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
import gazewake.face as face
printed = sys.stdout.getvalue() + sys.stderr.getvalue()
sys.stdout, sys.stderr = real_out, real_err
print(json.dumps({"printed": printed, "events": events, "threads": threading.active_count(), "cwd": sorted(os.listdir(".")),
                  "loaded": sorted(m for m in sys.modules if m.startswith("gazewake"))}))
'''

    def test_importing_it_makes_nothing_prints_nothing_and_starts_nothing(self):
        with tempfile.TemporaryDirectory(prefix="gw_face_pure_", ignore_cleanup_errors=True) as tmp:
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
            self.assertEqual(report["loaded"], ["gazewake", "gazewake.face"], "importing face imported another module of the program")
            self.assertFalse(home.exists(), "a folder was made")

    def test_using_it_reads_and_writes_nothing_and_starts_nothing(self):
        # the whole flow in a child with an audit hook on files, folders, sockets and programs: only a handle that the caller gave is read
        child = r'''
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/tests")
events = []
def hook(name, args):
    if name in ("open", "os.listdir", "os.scandir", "os.mkdir", "os.remove", "os.rename", "socket.__new__", "socket.connect", "subprocess.Popen", "os.system", "ctypes.dlopen", "os.startfile"):
        events.append(name)
import face_oracle as O
from gazewake import face as F
gate, permit, b, rec = O.live_permit(F)
sys.addaudithook(hook)
res = F.parse_face_csv("timestamp,AU12_r\n0.0,1\n0.2,2\n", permit)
r = F.JsonlReader(permit)
r.feed(b'{"type": "header", "columns": ["AU12_r"]}'); r.feed(b'{"type": "row", "r": [0, 1, 1.0, 1]}'); r.feed(b'{"type": "done", "frames": 1}'); r.finish()
F.validate_manifest({"protocol": 1}); F.result_from_json(F.result_to_json(res)); F.fingerprint(None, 10, 1, block_reader=lambda h, o, n: bytes(n))
print(json.dumps(events))
'''
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", child, str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]), [])


class Dormancy(unittest.TestCase):
    """With the switch off nothing imports the module (the dormancy of the whole add-on is tested in the tests of its routes; this is the part that belongs to this file)."""
    CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from gazewake import features, routes, server
print(json.dumps({"on": sorted(n for n in features.OPTIONAL_FEATURES if features.enabled(n)), "face": sorted(m for m in sys.modules if m.startswith(("gazewake.face", "gazewake.api_face"))),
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
                 "malformed file": ({}, {"features.txt": "# face \u00e9\n".encode("latin-1") + b"face"}), "binary file": ({}, {"features.txt": bytes(range(256))}),
                 "oversize file": ({}, {"features.txt": b"# " + b"x" * 9000 + b"\nface"}), "comment only": ({}, {"features.txt": b"# face\n"}), "a similar word": ({"GAZEWAKE_FEATURES": "faces"}, None),
                 "the old switch of the design": ({"GAZEWAKE_FACE_OPTIN": "1"}, None), "the old marker file": ({}, {"enable_face_analysis.txt": b"1"})}
        for name, (env_extra, files) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory(prefix="gw_face_off_", ignore_cleanup_errors=True) as tmp:
                report = self.run_child(tmp, env_extra, files)
                self.assertNotIn("face", report["on"], name)
                self.assertEqual(report["face"], [], f"{name}: the module was imported while the switch was off")
                self.assertNotIn("face", report["routes"])
                self.assertFalse(any((Path(tmp) / "cwd").iterdir()))

    def test_the_switch_is_the_one_of_the_other_optional_features(self):
        for name, (env_extra, files) in {"environment": ({"GAZEWAKE_FEATURES": "Face"}, None), "file": ({}, {"features.txt": b"# on\r\nface\r\n"}), "bom": ({}, {"features.txt": b"\xef\xbb\xbfFACE"})}.items():
            with self.subTest(name), tempfile.TemporaryDirectory(prefix="gw_face_on_", ignore_cleanup_errors=True) as tmp:
                self.assertIn("face", self.run_child(tmp, env_extra, files)["on"])


class RepositoryRules(unittest.TestCase):
    def test_the_files_pass_the_data_check_that_runs_before_every_commit(self):
        for rel in ("gazewake/face.py", "tests/face_oracle.py", "tests/test_face.py"):
            data = (ROOT / rel).read_bytes()
            self.assertEqual(check_staged.check_file(rel, lambda data=data: data, len(data)), [], rel)
            self.assertLess(len(data), 300_000)
            data.decode("ascii")                                                                                   # no hidden character: every escape is written out

    def test_text_that_looks_like_a_recording_or_a_person_is_what_the_check_refuses(self):
        pieces = ("12345678", "1234", "1234", "1234", "123456789abc")
        self.assertTrue(check_staged.check_file("x.py", lambda: ('ID = "' + "-".join(pieces) + '"\n').encode()))
        path = "C:" + chr(92) + "Users" + chr(92) + "x"
        self.assertTrue(check_staged.check_file("x.py", lambda: ('path = "' + path + '"\n').encode()))
        self.assertTrue(check_staged.check_file("x.py", lambda: ('blob = "' + "A" * 220 + '"\n').encode()))
        self.assertEqual(check_staged.check_file("x.py", lambda: b'x = "A" * 220\n'), [])

    def test_no_picture_video_or_sound_and_no_engine_is_among_the_files_of_the_add_on(self):
        names = [p.name for p in (ROOT / "tests").iterdir()] + [p.name for p in (ROOT / "gazewake").iterdir()]
        self.assertEqual([n for n in names if "face" in n.lower() and n.lower().endswith((".wav", ".m4a", ".mp3", ".mp4", ".mov", ".avi", ".mkv", ".webm", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".npy", ".pkl",
                                                                                          ".onnx", ".pt", ".pth", ".h5", ".dat", ".bin", ".tflite", ".task", ".exe", ".dll"))], [])
        for forbidden in ("openface", "mediapipe", "dlib", "deepface", "hsemotion", "feat"):
            self.assertFalse(any(os.path.splitext(n)[0].lower() == forbidden for n in names), forbidden)


# ---------------------------------------------------------------------------------------------------------------------------------
# more than a check can hold: threads, a bigger table, what must never be in a result
# ---------------------------------------------------------------------------------------------------------------------------------
class GateThreads(unittest.TestCase):
    def test_many_threads_never_see_a_broken_gate_and_a_revoked_permit_never_lives(self):
        gate = F.Gate(max_records=8)
        bindings = [O.binding(F, key=f"K{i}", n=i + 1) for i in range(5)]
        store, errors, barrier = {}, [], threading.Barrier(8)

        def worker(seed):
            rnd = random.Random(seed)
            barrier.wait()
            for _ in range(250):
                b = rnd.choice(bindings)
                op = rnd.randrange(7)
                try:
                    if op == 0:
                        store[b.key] = gate.confirm(b, 1, "Form 12", GIVEN)
                    elif op == 1:
                        gate.verdict(b.key, store.get(b.key), b)
                    elif op == 2:
                        p = gate.authorize(b.key, store.get(b.key), b)
                        gate.start(p, b)
                        p.live()
                        gate.end(p)
                    elif op == 3:
                        gate.revoke(b.key, store.get(b.key))
                    elif op == 4:
                        gate.verdict(b.key, store.get(b.key), O.binding(F, key=b.key, n=99))
                    elif op == 5:
                        F.require(gate.authorize(b.key, store.get(b.key), b))
                    else:
                        gate.counts()
                except F.FaceError:
                    pass
                except BaseException as e:                                                                       # noqa: BLE001
                    errors.append(repr(e))
        threads = [threading.Thread(target=worker, args=(s,), name=f"gw-face-test-{s}") for s in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual([t.name for t in threads if t.is_alive()], [], "a thread did not come back (a deadlock?)")
        self.assertEqual(errors, [])
        self.assertGreater(sum(gate.counts().values()), 1000)
        # a permit that was made and started and then revoked is dead, whatever the threads did before
        gate2, permit, b, rec = O.live_permit(F)
        gate2.revoke(b.key)
        self.assertFalse(permit.live())

    def test_readers_of_one_permit_in_several_threads_stop_after_a_withdrawal(self):
        gate, permit, b, rec = O.live_permit(F)
        started, results = threading.Barrier(5), []

        def reader():
            started.wait()
            try:
                F.parse_face_csv("".join(["timestamp,AU12_r\n"] + [f"{i * 0.04:.2f},1\n" for i in range(3000)]), permit)
                results.append("done")
            except F.FaceError as e:
                results.append(e.code)
        threads = [threading.Thread(target=reader, name=f"gw-face-read-{i}") for i in range(4)]
        for t in threads:
            t.start()
        started.wait()
        gate.revoke(b.key)
        for t in threads:
            t.join(120)
        self.assertEqual([t.name for t in threads if t.is_alive()], [])
        self.assertEqual(len(results), 4)
        self.assertTrue(set(results) <= {"done", "not_confirmed"}, results)
        refused(F, "not_confirmed", F.parse_face_csv, mini(["0.0,1,1"]), permit)


class BiggerTables(unittest.TestCase):
    def test_a_table_of_thousands_of_lines_is_read_like_the_oracle_reads_it(self):
        for kind, seed in (("spikes", 1), ("vfr", 2), ("dropout", 3), ("low_conf", 4)):
            rows = O.signal_rows(kind, seed, 4000, n_r=6, n_c=3)
            text = O.openface_csv(rows, (1, 2, 4, 6, 12, 25), (1, 12, 28))
            scales = [(0, 5)] * 6 + [(0, 1)] * 3
            res = parse(F, text)
            first, bins = O.oracle_bins(lines_of(rows, scales, 6), scales)
            steps, cols, share = O.expected_series(first, bins, 9)
            self.assertEqual((res.first_bin, len(res.times_ns), res.rows), (first, len(steps), len(rows)), kind)
            for track, expected in zip(res.tracks[:-1], cols):
                self.assertTrue(O.same_numbers(track.values.tolist(), expected, tol=0.0010001), (kind, track.id))
            self.assertTrue(O.same_numbers(res.tracks[-1].values.tolist(), share, tol=0.0010001), kind)

    def test_no_text_cell_and_no_name_of_a_column_reaches_a_result(self):
        rows = O.signal_rows("garbage", 5, 300, n_r=2, n_c=1)
        res = parse(F, O.openface_csv(rows, (12, 26), (12,), extra=(O.CANARY_NAME,)))
        allowed_keys = {"version", "bin_ms", "start_ns", "first_bin", "n", "scales", "series", "rows", "rows_usable", "notes"}
        data = F.result_to_json(res)
        self.assertEqual(set(data), allowed_keys)
        for key in ("series", "scales"):
            self.assertTrue(all(F.TRACK_ID_RE.fullmatch(k) for k in data[key]))
        for series in data["series"].values():
            self.assertTrue(all(v is None or type(v) is float for v in series))
        strings = contract.strings_of(data, keys=True)
        self.assertEqual([s for s in strings if "canary" in s.lower() or "abc" in s or "nan" in s.lower().split()], [])

    def test_the_whole_flow_gate_table_result_and_back(self):
        gate = F.Gate()
        text = O.openface_csv(O.signal_rows("ramp", 7, 80, n_r=2, n_c=1), (12, 26), (12,))
        data = text.encode("utf-8")
        fp = F.fingerprint(O.FakeHandle(data), len(data), 123)
        b = F.Binding("walk-1", fp)
        record = gate.confirm(b, F.CONFIRMATION_VERSION, "Form 12", GIVEN, seen_mark=b.mark())
        permit = gate.authorize(b.key, record, b)
        gate.start(permit, F.Binding("walk-1", F.fingerprint(O.FakeHandle(data), len(data), 123)))
        res = F.parse_face_csv(text, permit, start_ns=O.START_NS)
        gate.end(permit)
        self.assertEqual(res.times_ns[0] % 200_000_000, 0)
        self.assertGreaterEqual(res.times_ns[0], O.START_NS)
        saved = json.loads(json.dumps({"confirmation": record, "result": F.result_to_json(res)}))
        self.assertTrue(gate.verdict(b.key, saved["confirmation"], b).valid)
        again = F.result_from_json(saved["result"])
        self.assertEqual([list(map(repr, t.values)) for t in again.tracks], [list(map(repr, t.values)) for t in res.tracks])
        # a swapped file voids it: the same bytes with another time are another file for the gate, and the same bytes are the same content
        other = F.Binding("walk-1", F.fingerprint(O.FakeHandle(data), len(data), 124))
        v = gate.verdict(b.key, saved["confirmation"], other)
        self.assertEqual((v.valid, v.code, v.void), (False, "file_changed", True))
        self.assertTrue(fp.same_content(other.file))
        refused(F, "confirmation_voided", gate.check, b.key, saved["confirmation"], b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
