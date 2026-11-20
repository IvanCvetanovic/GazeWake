"""Tests of the areas-of-interest document and its store (gazewake/aoi_store.py): every rule of the validator with a bad and a good case, the
rounding, the maximal document under the byte cap (hand-computed byte counts), and the store (file, revision, conflict, damaged file set aside, shared
store, interrupted write, threads). Synthetic data only. Every expected number is written out in the test (arithmetic in a comment) or comes from the
test's own json.dumps, never from the code under test.
Run:  python -I -B -X utf8 tests/test_aoi_store.py"""
import copy
import json
import math
import os
import random
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
from gazewake import alignment, annotations, aoi, aoi_store, server  # noqa: E402
from gazewake.aoi_store import AoiStore, SceneMismatch, TooLarge, validate_document  # noqa: E402

KEY = "0123456789abcdef"                              # an arbitrary store key (16 hex characters)
SCENE = (640, 480)                                    # x may range over [-640, 1280], y over [-480, 960]
SQUARE = [[100.0, 100.0], [200.0, 100.0], [200.0, 200.0], [100.0, 200.0]]
MISSING = object()                                    # a field that is left out


def _strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not MISSING}


def frame(**fields) -> dict:
    """One keyframe (clean, already rounded); `fields` replace or add fields, MISSING removes one."""
    return _strip({"t_ms": 1000.0, "gap_after": False, "points": [list(p) for p in SQUARE], **fields})


def area(**fields) -> dict:
    return _strip({"id": "door1", "label": "Door", "keyframes": [frame(), frame(t_ms=2000.0)], **fields})


def doc(*areas, **fields) -> dict:
    return _strip({"version": 1, "scene_px": [640, 480], "areas": list(areas), **fields})


def points_with(bad, n: int = 3) -> list:
    """A shape of 3 good corners plus `bad` as the 4th (`n` = how many good ones)."""
    return [list(p) for p in SQUARE[:n]] + [bad]


def compact(value) -> bytes:
    """The test's own idea of compact JSON (an oracle for the size of a document)."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def one_sentence(testcase: unittest.TestCase, message: str) -> None:
    """The message is ONE plain sentence: no line break, one full stop (decimal points and '...' of a shortened label do not count), at most 400 characters."""
    text = message.replace("...", "")
    text = re.sub(r"(?<=\d)\.(?=\d)", "", text)
    testcase.assertNotIn("\n", message)
    testcase.assertTrue(message.endswith(".") and text.count(".") == 1 and "!" not in message, message)
    testcase.assertLessEqual(len(message), 400, message)


# =====================================================================================================================
# the rules of the validator: one defect per case, each with the words that must be in the sentence
# =====================================================================================================================
def bad_cases() -> list[tuple[str, object, tuple[str, ...]]]:
    """(name, document, regular expressions that must ALL be found in the refusal). One defect per case. The rule keyword is asserted besides the label, so a
    refusal for another reason cannot pass."""
    cases: list[tuple[str, object, tuple[str, ...]]] = []

    def add(name, document, *patterns):
        cases.append((name, document, patterns))

    DOOR = r'area "Door"'
    # ---- the document
    add("a list instead of an object", [doc()], r"one object")
    add("an unknown top-level field", doc(area(), extra=1), r'field that GazeWake does not know \("extra"\)')
    for v in (2, 0, True, "1", 1.0, None):
        add(f"version {v!r}", doc(area(), version=v), r"version number")
    for r in (-1, "3", True, 1.5):
        add(f"revision {r!r}", doc(area(), revision=r), r"revision must be a whole number or null")
    add("no picture size", doc(area(), scene_px=MISSING), r"size of the picture.*missing")
    for s in ([640], [640, 480, 1], "640x480", None, {"w": 640, "h": 480}, [0, 480], [640, -1], [640.5, 480], [True, 480], ["640", 480],
              [math.nan, 480], [math.inf, 480], [10 ** 400, 480], [100_001, 480]):
        add(f"picture size {s!r}", doc(area(), scene_px=s), r"two whole numbers")
    add("no list of areas", doc(area(), areas=MISSING), r"list of areas is missing")
    for v in ({}, None, "x", 5):
        add(f"areas {v!r}", doc(area(), areas=v), r"areas must come as a list")
    add("31 areas", doc(*[area(id=f"id{i:03d}x", label=f"A{i}") for i in range(31)]), r"31 areas", r"at most 30")
    # ---- an area
    add("an area that is not an object", doc(area(), 5), r"Area number 2 is not an object")
    for v in (MISSING, None, 5, ["Door"]):
        add(f"label {v!r}", doc(area(label=v)), r"Area number 1 has no label", r"at most 60 characters")
    add("a label of 61 characters", doc(area(label="L" * 61)), r'area "L{40}\.\.\."', r"61 characters", r"most GazeWake accepts is 60")
    for bad in ("Do\nor", "Do\x00or", "Do\x7for", "Do\x85or", "Do\u2028or", "Do\u2029or", "Do\tor",
                "Do\u202eor", "Do\u202aor", "Do\u202cor", "Do\u2066or", "Do\u2069or", "Do\u200eor", "Do\u200for", "Do\u061cor"):        # (the last nine change the direction of the text)
        add(f"label with {bad!r}", doc(area(label=bad)), r'area "Do\?or"', r"control character")
    add("a label with an unsaveable character", doc(area(label="Do\ud800or")), r'area "Do\?or"', r"cannot be saved")
    add("an unknown field in an area", doc(area(color="red")), DOOR, r'field that GazeWake does not know \("color"\)')
    for v in (MISSING, None, 5, "abc", "a" * 13, "ABCD", "ab-cd", "ab cd", "abcd\n", "123e4567-e89b-12d3-a456-426614174000", "\u00e1bcd"):  # synthetic-ok (UUID-shaped)
        add(f"id {v!r}", doc(area(id=v)), DOOR, r"no valid id", r"4 to 12 lowercase letters or digits")
    add("the same id twice", doc(area(), area(label="Window")), r'area "Window"', r"same id as the area \"Door\"")
    add("the same id as an area without a name", doc(area(label=""), area(label="Window")), r'area "Window"', r"same id as the area number 1 \(no name\)")
    for v in (MISSING, None, {}, "x", 5):
        add(f"keyframes {v!r}", doc(area(keyframes=v)), DOOR, r"needs a list of keyframes")
    add("no keyframe at all", doc(area(keyframes=[])), DOOR, r"no keyframes; it needs at least one")
    # ---- a keyframe
    add("a keyframe that is not an object", doc(area(keyframes=[5])), DOOR, r"keyframe number 1 is not an object")
    add("an unknown field in a keyframe", doc(area(keyframes=[frame(), frame(t_ms=2000.0, speed=1)])), DOOR, r"keyframe number 2 has a field", r'"speed"')
    for v in (MISSING, None, "5", True, math.nan, math.inf, -math.inf, 10 ** 400, 2e10, -2e10):
        add(f"t_ms {v!r}", doc(area(keyframes=[frame(t_ms=v)])), DOOR, r"keyframe number 1 has no usable time", r"milliseconds")
    add("equal times", doc(area(keyframes=[frame(t_ms=1000.0), frame(t_ms=1000.0)])), DOOR, r"keyframe at 1\.000 s is not later than the one before it",
        r"times must increase")
    add("times going back", doc(area(keyframes=[frame(t_ms=2000.0), frame(t_ms=1000.0)])), DOOR, r"keyframe at 1\.000 s is not later than the one before it")
    add("times equal after rounding to 0.001 ms", doc(area(keyframes=[frame(t_ms=1.0001), frame(t_ms=1.0004)])), DOOR, r"keyframe at 0\.001 s is not later")
    for v in (1, 0, "false", None, "true"):
        add(f"gap_after {v!r}", doc(area(keyframes=[frame(gap_after=v), frame(t_ms=2000.0)])), DOOR, r"keyframe at 1\.000 s must say true or false", r"gap_after")
    add("a gap mark that is not true or false on the last keyframe", doc(area(keyframes=[frame(), frame(t_ms=2000.0, gap_after="yes")])), DOOR,
        r"keyframe at 2\.000 s must say true or false")             # (a TRUE gap_after on the last keyframe is accepted and cleared: see test_a_gap_after_the_last_keyframe...)
    # ---- a shape
    for v in (MISSING, None, "abcd", 5, {}):
        add(f"points {v!r}", doc(area(keyframes=[frame(points=v)])), DOOR, r"corners of the shape at 1\.000 s must come as a list")
    for n in (0, 1, 2, 25, 100):
        add(f"{n} corners", doc(area(keyframes=[frame(points=[[10.0 + i, 20.0] for i in range(n)])])), DOOR, rf"shape at 1\.000 s has {n} corners; it needs 3 to 24")
    for bad in ([1.0], [1.0, 2.0, 3.0], "ab", {"x": 1, "y": 2}, 5, None, ["1", "2"], [True, 2], [None, 2], []):
        add(f"corner {bad!r}", doc(area(keyframes=[frame(points=points_with(bad))])), DOOR, r"corner of the shape at 1\.000 s is not a pair of numbers")
    for bad in ([math.nan, 1.0], [1.0, math.inf], [-math.inf, 1.0], [10 ** 400, 1.0], [1.0, -(10 ** 400)]):
        add(f"corner {bad!r}", doc(area(keyframes=[frame(points=points_with(bad))])), DOOR, r"corner of the shape at 1\.000 s is not a usable number")
    # 640 x 480: x in [-640, 1280], y in [-480, 960]; the values below are the first ones beyond an edge after rounding to 0.1
    for bad in ([1280.1, 100.0], [-640.1, 100.0], [100.0, 960.1], [100.0, -480.1], [1e9, 1e9], [-1e300, 0.0]):
        add(f"corner {bad!r}", doc(area(keyframes=[frame(points=points_with(bad))])), DOOR, r"corner of the shape at 1\.000 s is too far outside the picture",
            r"x may range from -640 to 1280 and y from -480 to 960")
    add("5 corners after a shape of 4", doc(area(keyframes=[frame(), frame(t_ms=2000.0, points=SQUARE + [[300.0, 300.0]])])), DOOR,
        r"shape at 2\.000 s has 5 corners but the first shape has 4", r"same number of corners")
    add("another number of corners after a gap", doc(area(keyframes=[frame(gap_after=True), frame(t_ms=2000.0, points=SQUARE[:3])])), DOOR,
        r"shape at 2\.000 s has 3 corners but the first shape has 4")
    return cases


class ValidatorRules(unittest.TestCase):
    def refusal(self, document, scene=SCENE) -> str:
        with self.assertRaises(ValueError) as cm:
            validate_document(document, scene)
        return str(cm.exception)

    def test_every_bad_case_is_refused_in_one_plain_sentence_that_names_the_area_and_the_rule(self):
        cases = bad_cases()
        self.assertGreater(len(cases), 120)
        for name, document, patterns in cases:
            with self.subTest(name):
                message = self.refusal(copy.deepcopy(document))
                for pattern in patterns:
                    self.assertRegex(message, pattern)
                one_sentence(self, message)
                self.assertNotRegex(message, r"\bindex\b|\[\d+\]|\bNone\b|Traceback|keyframes\[")      # nothing in the words of a programmer
                self.assertNotRegex(message, r"[A-Za-z]:\\|\\\\|/Users/|\.py\b")                         # and no path

    def test_the_sentences_pass_the_wording_lint_of_the_program(self):
        messages = [self.refusal(copy.deepcopy(document)) for _, document, _ in bad_cases()]
        self.assertEqual(contract.check_banned_words(messages, where="aoi refusal"), [])
        self.assertEqual(contract.check_hedged(messages, where="aoi refusal"), [])

    def test_a_label_in_a_sentence_is_shortened_and_cannot_break_it(self):
        message = self.refusal(doc(area(label="Q" * 41, keyframes=[])))                  # 41 characters is still a legal label: the keyframes are the defect
        self.assertIn('"' + "Q" * 40 + '..."', message)
        self.assertNotIn("Q" * 41, message)
        message = self.refusal(doc(area(label="Do\nor\u0085x", keyframes=[])))
        self.assertIn('"Do?or?x"', message)
        self.assertNotIn("\n", message)
        message = self.refusal(doc(area(label="  ", keyframes=[])))                      # a blank label has nothing to show: the position is named
        self.assertIn("area number 1 (no name)", message)
        message = self.refusal(doc(area(), area(id="door2", label="He said \"hi\" \u00e9", keyframes=[])))
        self.assertIn('area "He said "hi" \u00e9"', message)
        message.encode("utf-8")                                                           # always a sentence that can be sent

    def test_the_first_defect_found_is_named_and_a_valid_neighbour_does_not_matter(self):
        bad = doc(area(label="First"), area(id="door2", label="Second", keyframes=[frame(), frame(t_ms=500.0)]))
        self.assertRegex(self.refusal(bad), r'area "Second".*keyframe at 0\.500 s')
        self.assertNotIn("First", self.refusal(bad))

    # ---- the good cases: the edge of every rule is allowed
    def good(self, document, scene=SCENE) -> dict:
        return validate_document(copy.deepcopy(document), scene)

    def test_the_edges_of_the_rules_are_allowed(self):
        self.good(doc())                                                                  # no area at all
        self.good(doc(area(keyframes=[frame()])))                                         # one keyframe: "defined at one moment only"
        self.good(doc(area(keyframes=[frame(points=SQUARE[:3])])))                        # 3 corners
        self.good(doc(area(keyframes=[frame(points=[[10.0 + i, 20.0 + i * i] for i in range(24)])])))      # 24 corners
        self.good(doc(*[area(id=f"id{i:03d}x", label=f"A{i}") for i in range(30)]))       # 30 areas
        for ident in ("abcd", "a1b2c3d4e5f6", "1234", "zzzz9999"):
            self.good(doc(area(id=ident)))
        for label in ("", "   ", "L" * 60, "Caf\u00e9 \U0001F600", 'He said "hi"', "a/b\\c", "=1+1", "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
                      "\U0001F468\u200d\U0001F469\u200d\U0001F467"):
            self.good(doc(area(label=label)))
        self.assertEqual(self.good(doc(area(label="L" * 60)))["areas"][0]["label"], "L" * 60)
        self.good(doc(area(keyframes=[frame(gap_after=True), frame(t_ms=2000.0), frame(t_ms=3000.0, gap_after=True), frame(t_ms=4000.0)])))    # two runs
        self.good(doc(area(keyframes=[frame(t_ms=0.0), frame(t_ms=0.001)])))              # 1 microsecond apart
        self.good(doc(area(keyframes=[frame(t_ms=-5.0), frame(t_ms=0.0), frame(t_ms=1e10)])))           # about 115 days is the edge
        self.good(doc(area(), area(id="door2", label="Door")))                            # two areas may share a label
        self.good(doc(area(), area(id="door2", label="Other")))                           # and the same times
        # the corners on the very edge of the allowed range of a 640 x 480 picture: x in [-640, 1280], y in [-480, 960]
        self.good(doc(area(keyframes=[frame(points=[[-640.0, -480.0], [1280.0, -480.0], [1280.0, 960.0], [-640.0, 960.0]])])))
        # 1280.04 rounds to 1280.0 first, and only then is the range checked
        self.assertEqual(self.good(doc(area(keyframes=[frame(points=points_with([1280.04, 960.04]))])))["areas"][0]["keyframes"][0]["points"][3], [1280.0, 960.0])
        # shapes without a geometry rule: no area, a line, repeated corners, a bow tie
        self.good(doc(area(keyframes=[frame(points=[[5.0, 5.0], [5.0, 5.0], [5.0, 5.0]])])))
        self.good(doc(area(keyframes=[frame(points=[[0.0, 0.0], [10.0, 10.0], [20.0, 20.0]])])))
        self.good(doc(area(keyframes=[frame(points=[[0.0, 0.0], [10.0, 10.0], [10.0, 0.0], [0.0, 10.0]])])))

    def test_version_revision_and_gap_after_may_be_left_out_or_given(self):
        no_extras = doc(area(keyframes=[frame(gap_after=MISSING), frame(t_ms=2000.0, gap_after=MISSING)]), version=MISSING)
        got = self.good(no_extras)
        self.assertEqual([k["gap_after"] for k in got["areas"][0]["keyframes"]], [False, False])
        self.assertEqual(got["version"], 1)
        for revision in (None, 0, 7):
            self.assertNotIn("revision", self.good(doc(area(), revision=revision)))        # accepted for its type, never returned

    def test_a_gap_after_the_last_keyframe_is_accepted_and_stored_as_false(self):
        # The page lets a person mark ANY keyframe, and the last one is where they stand after deleting the keyframes behind a marked one. Nothing follows it, so
        # there is no gap to mark: the mark is cleared, the other marks stay, and the whole save is not refused.
        d = doc(area(keyframes=[frame(gap_after=True), frame(t_ms=2000.0), frame(t_ms=3000.0, gap_after=True)]),
                area(id="door2", label="One", keyframes=[frame(gap_after=True)]))
        got = self.good(d)
        self.assertEqual([k["gap_after"] for k in got["areas"][0]["keyframes"]], [True, False, False])        # the first mark is a real gap, the last one is cleared
        self.assertEqual([k["gap_after"] for k in got["areas"][1]["keyframes"]], [False])
        self.assertEqual(d["areas"][0]["keyframes"][2]["gap_after"], True)                                    # (the input is not changed)
        with self.assertRaisesRegex(ValueError, "must say true or false"):                                    # the type is checked first, on every keyframe
            self.good(doc(area(keyframes=[frame(), frame(t_ms=2000.0, gap_after="yes")])))

    def test_a_label_with_nothing_to_see_is_kept_as_the_empty_label_and_joiners_stay(self):
        for blank in ("   ", "\u200b", "\u200d", "\u200c\u200d", "\ufeff", "\u00ad", "\u2060", " \u200b ", "\u3000", "\u00a0"):
            self.assertEqual(self.good(doc(area(label=blank)))["areas"][0]["label"], "", repr(blank))
        for kept in ("a\u200b", "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645", "\U0001F468\u200d\U0001F469\u200d\U0001F467", " x "):
            self.assertEqual(self.good(doc(area(label=kept)))["areas"][0]["label"], kept, repr(kept))      # a joiner beside a visible character is the person's own text
        for blank in ("\u200b", "\ufeff", "   "):                                                         # a sentence names such an area by its position, not by nothing
            self.assertIn("area number 1 (no name)", self.refusal(doc(area(label=blank, keyframes=[]))))

    def test_the_label_class_is_written_with_escapes_not_with_raw_separators(self):
        source = (ROOT / "gazewake" / "aoi_store.py").read_text(encoding="utf-8")
        self.assertEqual([c for c in source if c in "\u2028\u2029\u202e\u200e\u200f\u061c\ufeff\u200b"], [])

    def test_the_picture_size_may_come_as_whole_floats_and_as_a_tuple(self):
        self.assertEqual(self.good(doc(area(), scene_px=[640.0, 480.0]))["scene_px"], [640, 480])
        self.assertEqual(self.good(doc(area(), scene_px=(640, 480)), scene=[640, 480])["scene_px"], [640, 480])
        self.assertEqual(type(self.good(doc(area(), scene_px=[640.0, 480.0]))["scene_px"][0]), int)
        for scene in (None, "640x480", (640,), (0, 480), (True, 480), (math.nan, 1)):          # the recording's size is the caller's duty
            with self.subTest(scene), self.assertRaisesRegex(ValueError, "does not know the size of this recording's picture"):
                validate_document(doc(area()), scene)

    def test_a_picture_of_another_size_is_a_scene_mismatch_and_nothing_else(self):
        for drawn in ([641, 480], [640, 481], [1600, 1200], [480, 640]):
            with self.subTest(drawn), self.assertRaises(SceneMismatch) as cm:
                validate_document(doc(area(), scene_px=drawn), SCENE)
            self.assertIsInstance(cm.exception, ValueError)
            self.assertEqual(cm.exception.code, "scene_mismatch")
            self.assertIn(f"{drawn[0]} x {drawn[1]}", str(cm.exception))                # what the areas were drawn on
            self.assertIn("640 x 480", str(cm.exception))                               # what the recording has
            one_sentence(self, str(cm.exception))
        self.assertEqual(aoi_store.check_scene([640, 480], (640, 480)), (640, 480))
        with self.assertRaises(SceneMismatch):
            aoi_store.check_scene([1600, 1200], (640, 480))
        with self.assertRaisesRegex(ValueError, "two whole numbers"):
            aoi_store.check_scene("big", (640, 480))

    def test_the_code_word_of_a_refusal(self):
        codes = [aoi_store.error_code(self.getting(lambda d=d: validate_document(d, SCENE)))
                 for d in (doc(area(), scene_px=[1, 1]), maximal_document(6), doc(area(keyframes=[])))]
        self.assertEqual(codes, ["scene_mismatch", "too_large", "invalid_areas"])
        for code in codes:
            self.assertRegex(code, contract.CODE_RE)                                          # a short snake_case word, as the status-code rule asks

    def getting(self, action) -> ValueError:
        with self.assertRaises(ValueError) as cm:
            action()
        return cm.exception

    def test_the_limits_have_the_documented_values(self):
        self.assertEqual((aoi_store.MAX_AREAS, aoi_store.MIN_POINTS, aoi_store.MAX_POINTS, aoi_store.MAX_BYTES, aoi_store.MAX_LABEL_CHARS), (30, 3, 24, 900_000, 60))
        self.assertEqual(aoi_store.limits(), {"areas": 30, "points_min": 3, "points_max": 24, "bytes": 900_000, "label_chars": 60})


class Cleaning(unittest.TestCase):
    def test_numbers_are_rounded_to_a_tenth_of_a_pixel_and_a_microsecond(self):
        raw = doc(area(keyframes=[frame(t_ms=1.23456, points=[[10.04, 10.06], [-0.04, -7.26], [33.349, 33.351], [100, 200]]),
                                  frame(t_ms=1.2344 + 5, points=[[1, 2], [3, 4], [5, 6], [7, 8]])]))
        got = validate_document(raw, SCENE)["areas"][0]["keyframes"]
        # 10.04 -> 10.0; 10.06 -> 10.1; -0.04 -> -0.0 -> 0.0; -7.26 -> -7.3; 33.349 -> 33.3; 33.351 -> 33.4; whole numbers become floats
        self.assertEqual(got[0]["points"], [[10.0, 10.1], [0.0, -7.3], [33.3, 33.4], [100.0, 200.0]])
        self.assertEqual(got[0]["t_ms"], 1.235)                                           # 1.23456 -> 1.235
        self.assertEqual(got[1]["t_ms"], 6.234)                                           # 6.2344 -> 6.234
        self.assertEqual(got[1]["points"], [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0], [7.0, 8.0]])
        for kf in got:
            self.assertIs(type(kf["t_ms"]), float)
            self.assertTrue(all(type(v) is float for p in kf["points"] for v in p))

    def test_minus_zero_never_survives(self):
        got = validate_document(doc(area(keyframes=[frame(t_ms=-0.0004, points=[[-0.04, -0.0], [-0.0, 5.0], [1.0, 1.0]]),
                                                    frame(t_ms=1.0, points=[[1.0, 1.0], [2.0, 2.0], [3.0, 3.0]])])), SCENE)
        kf = got["areas"][0]["keyframes"][0]
        values = [kf["t_ms"]] + [v for p in kf["points"] for v in p]
        self.assertEqual(values[:4], [0.0, 0.0, 0.0, 0.0])
        self.assertTrue(all(math.copysign(1.0, v) == 1.0 for v in values[:4]))             # +0.0, not -0.0
        self.assertNotIn(b"-0.0", compact(got))

    def test_the_result_has_a_fixed_shape_and_key_order(self):
        got = validate_document(doc(area(), revision=3, version=MISSING), SCENE)
        self.assertEqual(list(got), ["version", "scene_px", "areas"])
        self.assertEqual(list(got["areas"][0]), ["id", "label", "keyframes"])
        self.assertEqual(list(got["areas"][0]["keyframes"][0]), ["t_ms", "gap_after", "points"])

    def test_the_input_is_not_changed_and_not_shared_with_the_result(self):
        raw = doc(area(keyframes=[frame(t_ms=1.23456, points=[[10.04, 10.06], [1, 2], [3, 4], [5, 6]]), frame(t_ms=2000.0)]))
        before = copy.deepcopy(raw)
        got = validate_document(raw, SCENE)
        self.assertEqual(raw, before)                                                      # not touched
        got["areas"][0]["keyframes"][0]["points"][0][0] = 999.0                            # change the result ...
        got["areas"][0]["label"] = "changed"
        self.assertEqual(raw, before)                                                      # ... and the input stays
        again = validate_document(raw, SCENE)
        raw["areas"][0]["keyframes"][1]["points"][0][0] = 555.0                            # change the input after the check ...
        raw["areas"][0]["id"] = "zzzz"
        self.assertEqual(again["areas"][0]["id"], "door1")                                 # ... and the result stays
        self.assertEqual(again["areas"][0]["keyframes"][1]["points"][0][0], 100.0)

    def test_checking_a_clean_document_again_changes_nothing_for_random_documents(self):
        rng = random.Random(20240607)
        labels = ["Door", "Shop window", "Caf\u00e9", "", "Sign 1"]
        for n in range(40):
            areas = []
            for a in range(rng.randint(0, 5)):
                count = rng.randint(3, 24)
                t = rng.uniform(-50, 5000)
                frames = []
                for k in range(rng.randint(1, 6)):
                    t += rng.uniform(0.002, 500)                                           # at least 2 microseconds apart: they stay apart after rounding
                    frames.append({"t_ms": t, "gap_after": k % 3 == 1,
                                   "points": [[rng.uniform(-640, 1280), rng.uniform(-480, 960)] for _ in range(count)]})
                frames[-1]["gap_after"] = False
                areas.append({"id": f"r{n}x{a}ab", "label": rng.choice(labels), "keyframes": frames})
            first = validate_document({"scene_px": [640, 480], "areas": areas}, SCENE)
            second = validate_document({"version": 1, "scene_px": [640, 480], "areas": copy.deepcopy(first["areas"])}, SCENE)
            self.assertEqual(second, first)
            self.assertEqual(compact(second), compact(first))


# =====================================================================================================================
# the byte cap: the maximal document
# =====================================================================================================================
def maximal_document(extra_in_first: int = 5) -> dict:
    """30 areas of 24 corners; 78 keyframes each, `extra_in_first` more in the first area. Built so that every piece has a FIXED number of bytes:
      a corner      [xxx.x,yyy.y]                          13 bytes   (x from 100.0 to 999.9, y from 100.0 to 959.9: five characters each)
      a shape       [ 24 corners and 23 commas ]           24 * 13 + 23 + 2 = 337 bytes
      a keyframe    {"t_ms":tttttt.t,"gap_after":false,"points":[...]}
                    = 8 ({"t_ms":) + 8 (100000.0 ... 100041.0) + 13 (,"gap_after":) + 5 (false) + 10 (,"points":) + 337 + 1 (}) = 382 bytes
      an area       {"id":"aaaa0001","label":"Area 01","keyframes":[ K keyframes, K-1 commas ]}
                    = 48 (up to and with the first "[") + K * 382 + (K - 1) + 2 (]}) = 49 + 383 * K bytes
      the document  {"version":1,"scene_px":[640,480],"areas":[ 30 areas, 29 commas ]}  = 45 + 29 + sum of the areas
    With K = 78 for every area: 45 + 29 + 30 * (49 + 383 * 78) = 74 + 30 * 29,923 = 897,764 bytes. The room left under 900,000 is 2,236 bytes, which is
    5 more keyframes (5 * 383 = 1,915; 6 * 383 = 2,298 is too much): 897,764 + 1,915 = 899,679 bytes; one more keyframe gives 900,062 bytes."""
    areas = []
    for a in range(30):
        frames = []
        for k in range(78 + (extra_in_first if a == 0 else 0)):
            pts = [[(1000 + (a * 131 + k * 17 + j * 53) % 9000) / 10, (1000 + (a * 151 + k * 19 + j * 59) % 8600) / 10] for j in range(24)]
            frames.append({"t_ms": 100000.0 + 0.5 * k, "gap_after": False, "points": pts})
        areas.append({"id": f"aaaa{a + 1:04d}", "label": f"Area {a + 1:02d}", "keyframes": frames})
    return {"version": 1, "scene_px": [640, 480], "areas": areas}


class ByteCap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw-aoi-cap ")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "notes"

    def test_the_hand_computed_sizes_are_right(self):
        self.assertEqual(len(compact(maximal_document(0))), 897_764)
        self.assertEqual(len(compact(maximal_document(5))), 899_679)
        self.assertEqual(len(compact(maximal_document(6))), 900_062)
        self.assertEqual(len(compact(maximal_document(5)["areas"][0]["keyframes"][0])), 382)
        self.assertEqual(len(compact(maximal_document(0)["areas"][1])), 49 + 383 * 78)

    def test_the_maximal_document_is_accepted_saved_and_read_back_in_full(self):
        maximal = maximal_document(5)
        size = len(compact(maximal))
        self.assertEqual(size, 899_679)
        self.assertLessEqual(size, aoi_store.MAX_BYTES)
        self.assertGreater(size + 383, aoi_store.MAX_BYTES)                               # no room for one more keyframe of 24 corners
        started = time.perf_counter()
        clean = validate_document(copy.deepcopy(maximal), SCENE)
        self.assertLess(time.perf_counter() - started, 10.0)                              # a ceiling that only a quadratic mistake would break
        self.assertEqual(clean["areas"], maximal["areas"])                                 # the numbers were clean already: nothing changed
        self.assertEqual(len(compact(clean)), 899_679)
        self.assertEqual(sum(len(a["keyframes"]) for a in clean["areas"]), 78 * 30 + 5)
        self.assertTrue(all(len(k["points"]) == 24 for a in clean["areas"] for k in a["keyframes"]))
        # the request as the page would send it fits the 1 MB check of the server: the document plus the revision
        body = compact({"revision": 0, "scene_px": maximal["scene_px"], "areas": maximal["areas"]})
        self.assertEqual(len(body), 899_679 - len(b'"version":1,') + len(b'"revision":0,'))
        self.assertLess(len(body), server.MAX_BODY)
        store = AoiStore(self.dir, KEY)
        self.assertEqual(store.replace(maximal, 0, SCENE), 1)
        on_disk = (self.dir / f"aoi_{KEY}.json").read_bytes()
        self.assertEqual(len(on_disk), 899_679 + len(b'"revision":1,'))                    # the file also holds the revision: 13 bytes more, still compact
        self.assertNotIn(b"\n", on_disk)
        self.assertNotIn(b": ", on_disk)
        self.assertEqual(json.loads(on_disk), {**maximal, "revision": 1, "version": 1})
        fresh = AoiStore(self.dir, KEY)                                                   # another window, another store: reads the same file
        got = fresh.document()
        self.assertEqual((got["revision"], got["scene_px"], got["areas"]), (1, [640, 480], maximal["areas"]))
        self.assertIsNone(fresh.load_note)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [f"aoi_{KEY}.json"])

    def test_a_maximal_document_survives_every_revision_number_and_is_never_set_aside(self):
        maximal = maximal_document(5)
        store = AoiStore(self.dir, KEY)
        for n in range(1, 13):                                                            # revision 1 has one digit, 10 to 12 have two
            self.assertEqual(store.replace(maximal, n - 1, SCENE), n)
        fresh = AoiStore(self.dir, KEY)
        self.assertEqual((fresh.revision, fresh.document()["areas"] == maximal["areas"], fresh.load_note), (12, True, None))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [f"aoi_{KEY}.json"])   # no .bad

    def test_the_cap_is_exact_900000_bytes_pass_and_900001_do_not(self):
        # a label may be padded to 60 characters, one byte per ASCII character: 53 more bytes per area. 899,679 + 6 * 53 + 3 = 900,000.
        def padded(extra: int) -> dict:
            d = maximal_document(5)
            for i, a in enumerate(d["areas"]):
                pad = 53 if i < 6 else (3 + extra if i == 6 else 0)
                a["label"] += "x" * pad
            return d
        exact, one_over = padded(0), padded(1)
        self.assertEqual(len(compact(exact)), 900_000)
        self.assertEqual(len(compact(one_over)), 900_001)
        self.assertEqual(max(len(a["label"]) for a in one_over["areas"]), 60)
        self.assertEqual(validate_document(exact, SCENE)["areas"], exact["areas"])
        with self.assertRaises(TooLarge):
            validate_document(one_over, SCENE)
        store = AoiStore(self.dir, KEY)
        self.assertEqual(store.replace(exact, 0, SCENE), 1)                                # the very largest document is saved ...
        self.assertEqual(AoiStore(self.dir, KEY).revision, 1)                              # ... and read back
        for n in range(2, 100):                                                           # the revision gets two, then three digits: the file grows by 2 bytes
            store.replace(doc(), n - 1, SCENE)
        self.assertEqual(store.replace(exact, 99, SCENE), 100)
        again = AoiStore(self.dir, KEY)
        self.assertEqual((again.revision, again.document()["areas"] == exact["areas"], again.load_note), (100, True, None))

    def test_one_more_keyframe_over_the_cap_is_refused_and_nothing_changes(self):
        over = maximal_document(6)
        self.assertEqual(len(compact(over)), 900_062)
        self.assertGreater(len(compact(over)), aoi_store.MAX_BYTES)
        store = AoiStore(self.dir, KEY)
        store.replace(maximal_document(5), 0, SCENE)
        before = (self.dir / f"aoi_{KEY}.json").read_bytes()
        with self.assertRaises(TooLarge) as cm:
            store.replace(over, 1, SCENE)
        self.assertIsInstance(cm.exception, ValueError)
        self.assertEqual(cm.exception.code, "too_large")
        message = str(cm.exception)
        self.assertIn("900,000 bytes", message)
        self.assertIn('area "Area 01"', message)                                          # the area that takes the most room (84 keyframes, the others 78)
        one_sentence(self, message)
        self.assertEqual((self.dir / f"aoi_{KEY}.json").read_bytes(), before)
        self.assertEqual(store.current_revision(), 1)

    def test_the_early_bail_never_refuses_a_document_that_would_fit(self):
        # The validator stops looking at a document as soon as its corners ALONE cannot fit: it assumes the shortest a cleaned corner can be written, [0.0,0.0] = 9 bytes
        # (MIN_POINT_BYTES). A guess of more (13 bytes, the length of the corners of maximal_document) would refuse documents that fit. Here every corner is [d.5,d.5],
        # 9 bytes; one area of K keyframes of 24 corners. Sizes (the test's own json.dumps, measured once): K = 3,161 -> 899,863 bytes, K = 3,162 -> 900,148 bytes.
        # 3,161 * 24 = 75,864 corners; at 13 bytes each that would be 986,232 > 900,000 (a 13-byte guess refuses it), at 9 bytes 682,776 (fits the guess).
        pts = [[float(j % 10) + 0.5, float((j * 7) % 10) + 0.5] for j in range(24)]
        fits = doc(area(keyframes=[frame(t_ms=float(k), points=pts) for k in range(3161)]))
        self.assertEqual(len(compact(fits)), 899_863)
        self.assertGreater(3161 * 24 * 13, aoi_store.MAX_BYTES)                           # more corners than 900,000 / 13 = 69,230: the guess of 13 would have bailed
        got = validate_document(copy.deepcopy(fits), SCENE)
        self.assertEqual(got, fits)                                                        # accepted, and already clean: unchanged
        over = doc(area(keyframes=[frame(t_ms=float(k), points=pts) for k in range(3162)]))
        self.assertEqual(len(compact(over)), 900_148)
        with self.assertRaises(TooLarge):
            validate_document(over, SCENE)                                                 # one keyframe more is over the cap: refused by the real size
        # and it goes through the store as well
        self.assertEqual(AoiStore(self.dir, KEY).replace(fits, 0, SCENE), 1)

    def test_the_cap_counts_the_cleaned_numbers_not_the_ones_sent(self):
        # a keyframe written with long numbers is cleaned to 13-byte corners first: the document that fits after the cleaning is accepted
        maximal = maximal_document(5)
        sloppy = copy.deepcopy(maximal)
        for k in sloppy["areas"][3]["keyframes"]:
            k["points"] = [[x + 0.0123456789, y - 0.0123456789] for x, y in k["points"]]
        self.assertGreater(len(compact(sloppy)), aoi_store.MAX_BYTES)                      # as sent: over the cap ...
        self.assertEqual(len(compact(validate_document(sloppy, SCENE))), 899_679)           # ... as cleaned: not (x + 0.0123 rounds back to x, y - 0.0123 to y)

    def test_a_huge_document_is_refused_without_looking_at_all_of_it(self):
        # one area of 6,300 keyframes of 24 corners = 151,200 corners; no document can hold more than 900,000 / 9 = 100,000 corners, so the refusal comes at
        # keyframe 4,168. The keyframe at position 6,000 is broken: it is never reached, so the answer is TooLarge, not a complaint about that keyframe.
        frames = [frame(t_ms=float(i), points=[[10.0 + j, 20.0] for j in range(24)]) for i in range(6300)]
        frames[6000] = frame(t_ms=6000.0, points=[[1.0]] * 24)
        with self.assertRaises(TooLarge) as cm:
            validate_document(doc(area(label="Big", keyframes=frames)), SCENE)
        self.assertIn('area "Big"', str(cm.exception))


# =====================================================================================================================
# the store
# =====================================================================================================================
def messages_of(testcase, action, exc=Exception) -> str:
    with testcase.assertRaises(exc) as cm:
        action()
    return str(cm.exception)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw-aoi-secret-folder ")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "notes"
        self.path = self.dir / f"aoi_{KEY}.json"
        self.store = AoiStore(self.dir, KEY)

    def listing(self) -> list[str]:
        return sorted(p.name for p in self.dir.iterdir())

    # ---- the file and the answers
    def test_a_new_store_is_empty_and_a_read_creates_nothing_not_even_the_folder(self):
        self.assertEqual(self.store.document(), {"version": 1, "revision": 0, "scene_px": None, "areas": []})
        self.assertEqual(self.store.document(SCENE), {"version": 1, "revision": 0, "scene_px": [640, 480], "areas": []})       # the caller fills the size in
        self.assertEqual(self.store.document((1600, 1200))["scene_px"], [1600, 1200])
        self.assertEqual(self.store.document("big")["scene_px"], None)
        self.assertEqual((self.store.current_revision(), self.store.revision, self.store.load_note), (0, 0, None))
        aoi_store.shared_store(self.dir, KEY).document()
        self.assertFalse(self.dir.exists())                                               # a GET never creates a file or a folder
        self.dir.mkdir()
        AoiStore(self.dir, KEY).document()
        self.assertEqual(self.listing(), [])

    def test_replace_writes_the_documented_file_and_the_answer_matches(self):
        d = doc(area(label="Caf\u00e9"), area(id="win2", label="Window", keyframes=[frame(t_ms=5.5, gap_after=True), frame(t_ms=9.25)]))
        self.assertEqual(self.store.replace(d, 0, SCENE), 1)
        expected = {"version": 1, "revision": 1, "scene_px": [640, 480], "areas": d["areas"]}
        self.assertEqual(self.path.read_bytes(), compact(expected))                       # the bytes, compared with the test's own serialisation
        self.assertEqual(self.store.document(), expected)
        self.assertEqual(self.listing(), [f"aoi_{KEY}.json"])                             # no temporary file is left
        self.assertEqual(self.store.replace(doc(), 1, SCENE), 2)
        self.assertEqual(self.store.document(), {"version": 1, "revision": 2, "scene_px": [640, 480], "areas": []})
        self.assertEqual(self.store.document((1600, 1200))["scene_px"], [640, 480])        # the saved size wins over the argument

    def test_the_file_is_named_after_the_hashed_key_and_holds_no_recording_id(self):
        recording_id = "recording " + "synthetic-ok" + " id 7731"                           # synthetic-ok (made up at run time)
        key = annotations.store_key(recording_id)
        self.assertRegex(key, r"^[0-9a-f]{16}$")
        store = AoiStore(self.dir, key)
        store.replace(doc(area(label="Window")), 0, SCENE)
        self.assertEqual(self.listing(), [f"aoi_{key}.json"])
        self.assertRegex(self.listing()[0], r"^aoi_[0-9a-f]{16}\.json$")
        self.assertNotIn(recording_id, self.listing()[0])
        self.assertNotIn(recording_id.encode("utf-8"), (self.dir / self.listing()[0]).read_bytes())
        self.assertEqual(store.path.name, f"aoi_{key}.json")
        self.assertEqual(store.path.parent, store.folder)

    def test_the_answers_are_copies_the_caller_may_change(self):
        self.store.replace(doc(area()), 0, SCENE)
        first = self.store.document()
        first["areas"][0]["keyframes"][0]["points"][0][0] = 999.0
        first["areas"][0]["label"] = "changed"
        first["areas"].append({"x": 1})
        again = self.store.document()
        self.assertEqual(again["areas"][0]["keyframes"][0]["points"][0], [100.0, 100.0])
        self.assertEqual((again["areas"][0]["label"], len(again["areas"])), ("Door", 1))
        d = doc(area())
        self.store.replace(d, 1, SCENE)
        d["areas"][0]["label"] = "changed after the save"
        self.assertEqual(self.store.document()["areas"][0]["label"], "Door")                # what was saved is not the caller's object

    def test_a_refused_save_changes_nothing_and_creates_no_file(self):
        for bad in (doc(area(keyframes=[])), doc(area(), scene_px=[641, 480]), [], doc(area(), extra=1)):
            with self.subTest(str(bad)[:40]), self.assertRaises(ValueError):
                self.store.replace(bad, 0, SCENE)
        with self.assertRaises(SceneMismatch):
            self.store.replace(doc(area(), scene_px=[1600, 1200]), None, SCENE)
        self.assertEqual((self.store.revision, self.path.exists(), self.dir.exists()), (0, False, False))

    # ---- revisions and conflicts
    def test_conflicts(self):
        self.store.replace(doc(area(label="One")), 0, SCENE)
        with self.assertRaises(aoi_store.Conflict) as cm:
            self.store.replace(doc(area(label="Two")), 0, SCENE)                          # based on revision 0, the file is at 1
        self.assertEqual(cm.exception.revision, 1)
        self.assertIs(aoi_store.Conflict, annotations.Conflict)                           # the very class the route of the alignment catches, too
        self.assertEqual(self.store.document()["areas"][0]["label"], "One")                # a refused save changes nothing
        self.assertEqual(self.store.replace(doc(area(label="Three")), None, SCENE), 2)    # None: overwrite, but build on the newest revision
        with self.assertRaises(aoi_store.Conflict) as cm:
            self.store.replace(doc(), 5, SCENE)                                           # a revision from the future is no better than an old one
        self.assertEqual(cm.exception.revision, 2)
        for bad in (True, "1", 1.0, [1]):
            with self.subTest(repr(bad)), self.assertRaisesRegex(ValueError, "whole number or null"):
                self.store.replace(doc(), bad, SCENE)
        self.assertIs(aoi_store.StoreError, annotations.StoreError)

    def test_another_window_saves_and_a_stale_save_is_refused_even_with_the_same_revision_number(self):
        other = AoiStore(self.dir, KEY)                                                   # two stores on one file (two GazeWake windows)
        self.store.replace(doc(area(label="A")), 0, SCENE)
        seen = other.document()
        self.assertEqual((seen["revision"], seen["areas"][0]["label"]), (1, "A"))
        other.replace(doc(area(label="B")), 1, SCENE)                                     # revision 2 now; self.store still believes in 1
        with self.assertRaises(aoi_store.Conflict) as cm:
            self.store.replace(doc(area(label="C")), 1, SCENE)
        self.assertEqual(cm.exception.revision, 2)
        self.assertEqual(self.store.document()["areas"][0]["label"], "B")                  # it took the newer file over
        # the same revision NUMBER, different content: window 1 saves 3, window 2 (still at 2) overwrites its own copy via a copy of the file
        self.store.replace(doc(area(label="D")), 2, SCENE)                                 # 3
        copy_of_3 = self.path.read_bytes()
        self.store.replace(doc(area(label="E")), 3, SCENE)                                 # 4
        self.path.write_bytes(copy_of_3.replace(b'"revision":3', b'"revision":4'))         # somebody puts another file there that is also "revision 4"
        with self.assertRaises(aoi_store.Conflict):
            self.store.replace(doc(area(label="F")), 4, SCENE)                             # the fingerprint of the bytes differs: still a conflict
        self.assertEqual(self.store.document()["areas"][0]["label"], "D")

    def test_eight_threads_saving_at_once_get_eight_different_revisions(self):
        results, errors = [], []
        barrier = threading.Barrier(8)

        def save(i):
            barrier.wait()
            try:
                results.append((self.store.replace(doc(area(label=f"T{i}")), None, SCENE), i))
            except Exception as e:                                                         # pragma: no cover (the test fails on it)
                errors.append(e)
        threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(sorted(r for r, _ in results), [1, 2, 3, 4, 5, 6, 7, 8])
        winner = max(results)[1]                                                          # the save that got revision 8 is what the file holds
        self.assertEqual(self.store.document()["areas"][0]["label"], f"T{winner}")
        self.assertEqual(AoiStore(self.dir, KEY).revision, 8)

    def test_eight_threads_all_based_on_revision_zero_exactly_one_wins(self):
        outcomes = []
        barrier = threading.Barrier(8)

        def save(i):
            barrier.wait()
            try:
                outcomes.append(("ok", i, self.store.replace(doc(area(label=f"T{i}")), 0, SCENE)))
            except aoi_store.Conflict as c:
                outcomes.append(("conflict", i, c.revision))
        threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        won = [o for o in outcomes if o[0] == "ok"]
        self.assertEqual((len(won), len(outcomes)), (1, 8))
        self.assertEqual(won[0][2], 1)
        self.assertEqual([o[2] for o in outcomes if o[0] == "conflict"], [1] * 7)
        self.assertEqual(self.store.document()["areas"][0]["label"], f"T{won[0][1]}")

    # ---- a damaged file is set aside, never dropped
    def test_a_damaged_file_is_set_aside_as_bad_with_a_plain_note(self):
        good_area = {"id": "abcd", "label": "x", "keyframes": [{"t_ms": 1.0, "gap_after": False, "points": [[1, 1], [2, 2], [3, 3]]}]}

        def file_with(**changes):
            d = {"version": 1, "revision": 1, "scene_px": [640, 480], "areas": [copy.deepcopy(good_area)]}
            d.update(changes)
            return json.dumps(d).encode("utf-8")
        two_points = copy.deepcopy(good_area)
        two_points["keyframes"][0]["points"] = [[1, 1], [2, 2]]
        unknown = dict(good_area, color="red")
        cases = {
            "not json": b"{not json at all",
            "empty": b"",
            "binary": bytes(range(256)),
            "a list": b"[1, 2, 3]",
            "not utf-8": b'{"version": 1, "revision": 1, "x": "\xff\xfe"}',
            "NaN": file_with().replace(b'"t_ms": 1.0', b'"t_ms": NaN'),
            "Infinity": file_with().replace(b'"t_ms": 1.0', b'"t_ms": Infinity'),
            "version 2": file_with(version=2),
            "no version": json.dumps({"revision": 1, "scene_px": [640, 480], "areas": []}).encode("utf-8"),
            "version true": file_with(version=True),
            "no revision": json.dumps({"version": 1, "scene_px": [640, 480], "areas": []}).encode("utf-8"),
            "revision -1": file_with(revision=-1),
            "revision true": file_with(revision=True),
            "revision 1.0": file_with(revision=1.0),
            "no picture size": json.dumps({"version": 1, "revision": 1, "areas": []}).encode("utf-8"),
            "a rule broken: 2 corners": file_with(areas=[two_points]),
            "a rule broken: an unknown field": file_with(areas=[unknown]),
            "a rule broken: a double id": file_with(areas=[good_area, good_area]),
            "a rule broken: 31 areas": file_with(areas=[dict(good_area, id=f"id{i:03d}x") for i in range(31)]),
            "a corner outside the picture": file_with(areas=[dict(good_area, keyframes=[dict(good_area["keyframes"][0], points=[[9999, 1], [2, 2], [3, 3]])])]),
            "deeply nested": b"[" * 100_000,
            "a good document padded beyond any size": file_with() + b" " * aoi_store.MAX_FILE_BYTES,       # valid JSON, but never parsed: too large to be one of ours
        }
        control = Path(self.tmp.name) / "control"                                           # the same file without a defect is read, not set aside
        control.mkdir()
        (control / f"aoi_{KEY}.json").write_bytes(file_with())
        good = AoiStore(control, KEY)
        self.assertEqual((good.revision, good.document()["areas"][0]["label"], good.load_note), (1, "x", None))
        self.assertEqual([p.name for p in control.iterdir()], [f"aoi_{KEY}.json"])
        for number, (name, content) in enumerate(cases.items()):
            with self.subTest(name):
                folder = Path(self.tmp.name) / f"damaged {number}"
                folder.mkdir()
                path = folder / f"aoi_{KEY}.json"
                path.write_bytes(content)
                store = AoiStore(folder, KEY)
                self.assertEqual(store.document(SCENE), {"version": 1, "revision": 0, "scene_px": [640, 480], "areas": []})
                self.assertIn(".bad", store.load_note)
                self.assertIn("starts empty", store.load_note)
                self.assertEqual(store.load_note.count(". "), 1)                            # two sentences: what happened, and where the file is
                self.assertEqual(sorted(p.name for p in folder.iterdir()), [f"aoi_{KEY}.json.bad"])
                self.assertEqual((folder / f"aoi_{KEY}.json.bad").read_bytes(), content)    # kept byte for byte, never dropped
                self.assertEqual(store.replace(doc(area()), 0, SCENE), 1)                   # the next save starts a new file
                self.assertEqual(sorted(p.name for p in folder.iterdir()), [f"aoi_{KEY}.json", f"aoi_{KEY}.json.bad"])
                self.assertEqual(AoiStore(folder, KEY).document()["areas"][0]["label"], "Door")

    def test_a_file_with_a_gap_mark_on_the_last_keyframe_is_read_not_set_aside(self):
        # a hand-written (or older) file that marks the final keyframe: nothing follows it, so the mark is read as false and the file is a good file
        kf = {"t_ms": 1.0, "gap_after": True, "points": [[1, 1], [2, 2], [3, 3]]}
        folder = Path(self.tmp.name) / "marked"
        folder.mkdir()
        (folder / f"aoi_{KEY}.json").write_text(json.dumps({"version": 1, "revision": 4, "scene_px": [640, 480], "areas": [
            {"id": "abcd", "label": "x", "keyframes": [dict(kf), dict(kf, t_ms=2.0)]}]}), encoding="utf-8")
        store = AoiStore(folder, KEY)
        self.assertEqual((store.revision, store.load_note), (4, None))
        self.assertEqual([k["gap_after"] for k in store.document()["areas"][0]["keyframes"]], [True, False])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [f"aoi_{KEY}.json"])                  # nothing was set aside

    def test_a_huge_file_is_read_only_up_to_the_limit(self):
        self.dir.mkdir()
        self.path.write_bytes(b"x" * (aoi_store.MAX_FILE_BYTES + 5000))
        self.assertEqual(len(self.store._read_file()), aoi_store.MAX_FILE_BYTES + 1)          # one byte more than allowed is enough to know, no more is read
        self.path.write_bytes(b"x" * 100)
        self.assertEqual(len(self.store._read_file()), 100)

    def test_a_second_damaged_file_gets_its_own_bad_name(self):
        self.dir.mkdir()
        for n, name in enumerate(["aoi_%s.json.bad", "aoi_%s.json.bad2", "aoi_%s.json.bad3"], 1):
            self.path.write_bytes(b"damage number %d" % n)
            AoiStore(self.dir, KEY)
            self.assertEqual((self.dir / (name % KEY)).read_bytes(), b"damage number %d" % n)
        self.assertEqual(len(self.listing()), 3)

    def test_a_hand_edited_file_with_a_bom_and_indentation_is_read(self):
        self.dir.mkdir()
        content = {"version": 1, "revision": 5, "scene_px": [640, 480],
                   "areas": [{"id": "hand1", "label": "By hand", "keyframes": [{"t_ms": 1000, "gap_after": False, "points": [[10, 10], [20.04, 10], [20, 20]]}]}]}
        self.path.write_bytes(b"\xef\xbb\xbf" + json.dumps(content, indent=2).encode("utf-8"))
        store = AoiStore(self.dir, KEY)
        got = store.document()
        self.assertEqual((got["revision"], store.load_note), (5, None))
        self.assertEqual(got["areas"][0]["keyframes"][0], {"t_ms": 1000.0, "gap_after": False, "points": [[10.0, 10.0], [20.0, 10.0], [20.0, 20.0]]})
        self.assertEqual(store.replace(doc(), 5, SCENE), 6)
        self.assertNotIn(b" ", self.path.read_bytes())                                    # the next save writes the compact form

    def test_a_file_that_is_damaged_while_the_program_runs_keeps_the_work_in_memory(self):
        self.store.replace(doc(area(label="Mine")), 0, SCENE)
        self.path.write_bytes(b"somebody wrote rubbish here")
        got = self.store.document()
        self.assertEqual((got["revision"], got["areas"][0]["label"]), (1, "Mine"))         # what the person drew is still there
        self.assertIn("the areas from before are kept", self.store.load_note)
        self.assertIn(".bad", self.store.load_note)
        self.assertEqual(self.listing(), [f"aoi_{KEY}.json.bad"])
        self.assertEqual(self.store.replace(doc(area(label="Mine again")), 1, SCENE), 2)  # and the next save writes it out again
        self.assertEqual(AoiStore(self.dir, KEY).document()["areas"][0]["label"], "Mine again")

    def test_a_file_that_vanishes_leaves_the_work_in_memory(self):
        self.store.replace(doc(area(label="Mine")), 0, SCENE)
        self.path.unlink()
        self.assertEqual(self.store.document()["areas"][0]["label"], "Mine")
        self.assertEqual(self.store.replace(doc(area(label="Back")), 1, SCENE), 2)
        self.assertTrue(self.path.exists())

    # ---- the write is atomic
    def test_a_damaged_file_that_a_scanner_still_holds_is_set_aside_after_a_short_wait(self):
        folder = Path(self.tmp.name) / "scanned"
        folder.mkdir()
        (folder / f"aoi_{KEY}.json").write_bytes(b"rubbish")
        real, calls = os.replace, []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) <= 2:
                raise PermissionError(13, "in use by a virus scanner")
            return real(src, dst)
        with mock.patch.object(os, "replace", flaky), mock.patch.object(annotations.time, "sleep") as nap:
            store = AoiStore(folder, KEY)
        self.assertEqual((len(calls), nap.call_count), (3, 2))                              # tried again twice, then it went through
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [f"aoi_{KEY}.json.bad"])
        self.assertIn(".bad", store.load_note)
        # a file that stays locked: six attempts (the same helper as the atomic write), then the plain refusal
        other = Path(self.tmp.name) / "locked"
        other.mkdir()
        (other / f"aoi_{KEY}.json").write_bytes(b"rubbish")
        locked = mock.Mock(side_effect=PermissionError(13, "in use"))
        with mock.patch.object(os, "replace", locked), mock.patch.object(annotations.time, "sleep") as nap:
            message = messages_of(self, lambda: AoiStore(other, KEY), aoi_store.StoreError)
        self.assertEqual((locked.call_count, nap.call_count), (6, 5))
        self.assertIn("could not be set aside", message)
        one_sentence(self, message)

    def test_an_interrupted_write_leaves_the_old_file_and_the_old_state(self):
        self.store.replace(doc(area(label="Old")), 0, SCENE)
        before = self.path.read_bytes()
        secret = r"C:\secret\place\of\the\disk"
        for what in ("the swap fails", "the data cannot be written"):
            with self.subTest(what):
                patch = (mock.patch.object(annotations, "_replace", side_effect=OSError(secret)) if what == "the swap fails"
                         else mock.patch.object(annotations.os, "fsync", side_effect=OSError(secret)))
                with patch:
                    message = messages_of(self, lambda: self.store.replace(doc(area(label="New")), 1, SCENE), aoi_store.StoreError)
                self.assertNotIn("secret", message)
                self.assertNotIn(self.tmp.name, message)
                one_sentence(self, message)
                self.assertEqual(self.path.read_bytes(), before)                            # the old file, byte for byte
                self.assertEqual(self.listing(), [f"aoi_{KEY}.json"])                       # and no temporary file left behind
                self.assertEqual((self.store.revision, self.store.document()["areas"][0]["label"]), (1, "Old"))
                self.assertEqual(AoiStore(self.dir, KEY).document()["areas"][0]["label"], "Old")
        self.assertEqual(self.store.replace(doc(area(label="New")), 1, SCENE), 2)           # after the disk is back, the same save works

    def test_a_write_that_never_finished_is_ignored_and_cleaned_up_when_old_enough(self):
        self.store.replace(doc(area(label="Old")), 0, SCENE)
        stale = self.dir / f"aoi_{KEY}.json.abc123.tmp"                                     # what a crash between "written" and "swapped in" leaves
        fresh = self.dir / f"aoi_{KEY}.json.def456.tmp"                                     # what another window is writing right now
        stale.write_bytes(b'{"version":1,"revision":2,"scene_px":[640,4')
        fresh.write_bytes(b'{"version":1,"revi')
        old = time.time() - 3600
        os.utime(stale, (old, old))
        again = AoiStore(self.dir, KEY)
        self.assertEqual((again.revision, again.document()["areas"][0]["label"], again.load_note), (1, "Old", None))         # the partial file is not read
        self.assertEqual(again.replace(doc(area(label="New")), 1, SCENE), 2)
        self.assertEqual(self.listing(), [f"aoi_{KEY}.json", fresh.name])                    # the old leftover is gone, the young one is left alone

    # ---- shared stores
    def test_two_entries_of_one_export_share_one_store(self):
        recording_id = "one export " + "synthetic-ok " + "42"                                # synthetic-ok (made up)
        key_a, key_b = annotations.store_key(recording_id), annotations.store_key(recording_id)    # two library entries with the same export: the same key
        a = aoi_store.shared_store(self.dir, key_a)
        b = aoi_store.shared_store(self.dir, key_b)
        self.assertIs(a, b)
        self.assertIs(aoi_store.shared_store(os.path.join(str(self.dir), "..", "notes"), key_a), a)       # the same folder spelled another way
        self.assertIsNot(aoi_store.shared_store(self.dir, "fedcba9876543210"), a)                          # another recording
        self.assertIsNot(aoi_store.shared_store(Path(self.tmp.name) / "elsewhere", key_a), a)              # another folder
        entry_a_saw = a.revision
        a.replace(doc(area(label="Drawn in entry A")), entry_a_saw, SCENE)
        self.assertEqual((b.document()["revision"], b.document()["areas"][0]["label"]), (1, "Drawn in entry A"))      # entry B sees it at once
        with self.assertRaises(aoi_store.Conflict) as cm:
            b.replace(doc(area(label="Drawn in entry B")), 0, SCENE)                         # entry B was still looking at revision 0
        self.assertEqual(cm.exception.revision, 1)
        self.assertEqual(b.replace(doc(area(label="Drawn in entry B")), 1, SCENE), 2)
        self.assertEqual(a.document()["areas"][0]["label"], "Drawn in entry B")

    def test_the_registry_is_not_the_one_of_the_alignment(self):
        aoi_store.shared_store(self.dir, KEY)
        self.assertIsNot(aoi_store._STORES, alignment._STORES)
        self.assertIsNot(aoi_store.shared_store(self.dir, KEY), alignment.shared_store(self.dir, KEY))
        self.assertIsNot(aoi_store._STORES_LOCK, alignment._STORES_LOCK)

    # ---- no path in any message
    def test_no_message_of_the_store_holds_a_path_or_a_key(self):
        secret = r"C:\secret\place\of\the\disk"
        texts = []
        # a file that cannot be read (a folder stands where the file should be); the retries wait a moment: not here
        blocked = Path(self.tmp.name) / "blocked"
        (blocked / f"aoi_{KEY}.json").mkdir(parents=True)
        with mock.patch.object(aoi_store.time, "sleep"):
            texts.append(messages_of(self, lambda: AoiStore(blocked, KEY), aoi_store.StoreError))
        # a damaged file that cannot be set aside
        broken = Path(self.tmp.name) / "broken"
        broken.mkdir()
        (broken / f"aoi_{KEY}.json").write_bytes(b"rubbish")
        with mock.patch.object(aoi_store.os, "replace", side_effect=OSError(secret)):
            texts.append(messages_of(self, lambda: AoiStore(broken, KEY), aoi_store.StoreError))
        # a save that fails
        with mock.patch.object(annotations, "_replace", side_effect=OSError(secret)):
            texts.append(messages_of(self, lambda: self.store.replace(doc(area()), 0, SCENE), aoi_store.StoreError))
        # a folder on a network (the text of the name is judged, nothing is asked of the other computer) and one inside the program folder
        texts.append(messages_of(self, lambda: AoiStore(r"\\fileserver7\share9\notes", KEY), aoi_store.StoreError))
        texts.append(messages_of(self, lambda: AoiStore(annotations.PROGRAM_FOLDER / "notes", KEY), aoi_store.StoreError))
        # a bad key, and every refusal of the validator
        texts.append(messages_of(self, lambda: AoiStore(self.dir, "not-a-key"), ValueError))
        texts += [messages_of(self, lambda d=d: validate_document(copy.deepcopy(d), SCENE), ValueError) for _, d, _ in bad_cases()]
        # the set-aside note of a damaged file
        damaged = Path(self.tmp.name) / "damaged"
        damaged.mkdir()
        (damaged / f"aoi_{KEY}.json").write_bytes(b"rubbish")
        texts.append(AoiStore(damaged, KEY).load_note)
        self.assertGreater(len(texts), 120)
        for text in texts:
            self.assertNotIn("secret", text)
            self.assertNotIn("fileserver7", text)
            self.assertNotIn("share9", text)
            self.assertNotIn(self.tmp.name, text)
            self.assertNotIn("gw-aoi-secret-folder", text)
            self.assertNotIn(KEY, text)
            self.assertNotRegex(text, r"[A-Za-z]:[\\/]|\\\\|/Users/|/tmp/|Traceback")
        self.assertIn("network", texts[3])
        self.assertEqual(contract.check_banned_words(texts[:5] + texts[-1:], where="aoi store"), [])

    def test_a_key_must_be_16_lowercase_hex_characters(self):
        for bad in ("", "0123", "0123456789ABCDEF", "0123456789abcdeg", "0123456789abcdef0", "../../etc/passwd0", None, 5):
            with self.subTest(repr(bad)), self.assertRaisesRegex(ValueError, "16 lowercase hex"):
                AoiStore(self.dir, bad)
        self.assertFalse(self.dir.exists())


class StoreAndEngineAgree(unittest.TestCase):
    """gazewake/aoi.py (the engine) and gazewake/aoi_store.py (the checks and the file) keep their own copies of the limits, because the store must not import the
    engine; and the engine's own checks are a second, smaller set. These tests keep the two from drifting apart: a limit changed in one place only, or a document the
    store saves but the engine then refuses (the route would answer 400 "invalid_areas" for a file it saved itself), turns this red."""

    def test_the_two_copies_of_every_limit_are_the_same(self):
        self.assertEqual((aoi.MAX_AREAS, aoi.MIN_POINTS, aoi.MAX_POINTS, aoi.MAX_DOCUMENT_BYTES, aoi.LABEL_MAX_CHARS),
                         (aoi_store.MAX_AREAS, aoi_store.MIN_POINTS, aoi_store.MAX_POINTS, aoi_store.MAX_BYTES, aoi_store.MAX_LABEL_CHARS))
        self.assertEqual(aoi.ID_PATTERN, aoi_store.ID_RE.pattern)

    def test_the_coordinate_range_of_the_engine_is_the_one_the_store_enforces(self):
        """aoi.coordinate_limits(W, H) = (-W, 2W, -H, 2H). The store accepts a corner exactly on each of the four limits and refuses 0.1 px beyond each of them."""
        x0, x1, y0, y1 = aoi.coordinate_limits(*SCENE)
        self.assertEqual((x0, x1, y0, y1), (-640.0, 1280.0, -480.0, 960.0))               # written out: 2 x 640 = 1280, 2 x 480 = 960
        on = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        validate_document(doc(area(keyframes=[frame(points=on)])), SCENE)
        for k, beyond in enumerate(([x0 - 0.1, y0], [x1 + 0.1, y0], [x1, y1 + 0.1], [x0, y0 - 0.1])):
            with self.subTest(side=k):
                bad = [list(p) for p in on]
                bad[k] = beyond
                with self.assertRaises(ValueError):
                    validate_document(doc(area(keyframes=[frame(points=bad)])), SCENE)

    @staticmethod
    def random_document(rng: random.Random, width: int, height: int) -> dict:
        x0, x1, y0, y1 = aoi.coordinate_limits(width, height)
        areas = []
        for n in range(rng.randint(0, 6)):
            corners = rng.randint(aoi.MIN_POINTS, aoi.MAX_POINTS)
            t = rng.choice([0.0, 1234.5678, -2500.0, 3.0e9])
            keyframes = []
            for _ in range(rng.randint(1, 7)):
                keyframes.append({"t_ms": t, "gap_after": rng.random() < 0.3,
                                  "points": [[rng.choice([x0, x1, rng.uniform(x0, x1)]), rng.choice([y0, y1, rng.uniform(y0, y1)])] for _ in range(corners)]})
                t += rng.choices([0.001, 33.3, 5000.0, 0.0004], weights=[3, 3, 3, 0.2])[0]       # (0.0004 rounds away: such a pair is one the store refuses)
            keyframes[-1]["gap_after"] = False
            areas.append({"id": f"a{n}b{rng.randrange(10 ** 6):06d}", "label": rng.choice(["", "Shop window", "äöü ☃", "x" * 60]), "keyframes": keyframes})
        return {"version": 1, "scene_px": [width, height], "areas": areas}

    def test_every_document_the_store_accepts_compiles_in_the_engine(self):
        rng = random.Random(20240611)
        accepted = refused = corners_seen = 0
        for _ in range(300):
            width, height = rng.choice([(640, 480), (1600, 1200), (1, 1), (100_000, 100_000)])
            raw = self.random_document(rng, width, height)
            try:
                clean = validate_document(raw, (width, height))
            except ValueError:
                refused += 1                                                                  # (a keyframe pair closer than 0.001 ms after rounding)
                continue
            accepted += 1
            compiled = aoi.compile_areas(clean["areas"])                                      # must not raise
            self.assertEqual([a.id for a in compiled], [a["id"] for a in clean["areas"]])
            for a, src in zip(compiled, clean["areas"]):
                corners_seen += a.n_points
                self.assertEqual(a.keyframes, len(src["keyframes"]))
                self.assertEqual(list(a.t), [k["t_ms"] for k in src["keyframes"]])
        self.assertGreater(accepted, 150, "the generator should produce mostly good documents")
        self.assertGreater(refused, 0, "and some that the store refuses, or this test never saw a refusal")
        self.assertGreater(corners_seen, 500)

    def test_the_extreme_but_allowed_document_compiles(self):
        """The biggest picture, the earliest and the latest time the store allows, and 24 corners on the corners of the allowed range."""
        w = h = aoi_store.MAX_SCENE_PX
        x0, x1, y0, y1 = aoi.coordinate_limits(w, h)
        pts = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]] * 6                                     # 24 corners
        edge = annotations.MAX_T_MS
        clean = validate_document({"scene_px": [w, h], "areas": [{"id": "wide", "label": "", "keyframes": [
            {"t_ms": -edge, "gap_after": False, "points": pts}, {"t_ms": edge, "gap_after": False, "points": pts}]}]}, (w, h))
        (compiled,) = aoi.compile_areas(clean["areas"])
        self.assertEqual((compiled.t, compiled.n_points), ((-edge, edge), 24))


if __name__ == "__main__":
    unittest.main()
