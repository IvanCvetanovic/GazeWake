"""Tests of gazewake/stimulus.py (the pure part of the Stimulus feature): checking a study and the presenter's run log, the seeded shuffle, the wall-clock offset in integer
nanoseconds, the flash anchors (midpoint, median, spread), putting a run onto a recording (stimuli outside it counted, the uncertainty as a list), the notes for the timeline
with their caps and their confirmation, the two CSV files, and the wording of every sentence the module builds. Synthetic data only; no server, no file, no clock.
Expectations are written out or worked out by hand (the arithmetic is in a comment), or come from the independent oracle tests/stimulus_oracle.py (a JavaScript-style
generator, a recursive shuffle, simulated clocks with a known offset and drift), or from the PRESENTER'S OWN code: permutations and records that its scheduler produced
under node (JS_VECTORS, GOLDEN_COMPLETE, GOLDEN_STOPPED, STUDY_VERDICTS) and, when node is installed, a live run of that code (class RealPresenter). A result is never
judged by the code that made it. The central checks are also run on MUTATED copies of the module source (class Mutations): each must fail on its mutant.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_stimulus.py
"""
import ast
import copy
import csv
import hashlib
import io
import json
import math
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import stimulus_oracle as O  # noqa: E402
from gazewake import annotations, signals, stimulus as S  # noqa: E402

NS = 1_000_000_000
START = 1_700_000_000 * NS                    # 2023-11-14T22:13:20Z, a made-up recording start
RID = "0123456789abcdef"
SOURCE = (ROOT / "gazewake" / "stimulus.py").read_text(encoding="utf-8")
PRESENTER_CORE = ROOT / "gazewake" / "web" / "stimulus" / "stimulus_core.js"
PRESENTER_PAGE = ROOT / "gazewake" / "web" / "stimulus" / "present.js"
NODE = shutil.which("node")

# Permutations of 0 .. n-1 that the PRESENTER'S shuffle (stimulus_core.js, seededOrder) produced under node: (n, seed) -> order.
JS_VECTORS = {(0, 0): [], (1, 5): [0], (2, 0): [1, 0], (3, 0): [1, 2, 0], (3, 1): [2, 0, 1], (5, 12345): [0, 2, 3, 1, 4], (6, 0): [5, 2, 3, 4, 0, 1],
              (7, 4294967295): [0, 5, 2, 4, 3, 1, 6], (8, 4294967295): [0, 2, 6, 3, 5, 4, 1, 7], (10, 12345): [6, 4, 8, 0, 1, 7, 5, 3, 2, 9],
              (12, 1): [4, 10, 2, 6, 9, 3, 1, 11, 8, 5, 0, 7], (12, 2): [5, 6, 0, 10, 1, 9, 11, 7, 4, 2, 3, 8],
              (20, 2026): [6, 7, 15, 4, 8, 1, 13, 17, 18, 12, 0, 14, 16, 19, 3, 2, 10, 11, 5, 9]}
JS_BLOCKS = (["a", "a", "b", "c", "b", "a", "c"], 99, [5, 1, 0, 2, 4, 3, 6])      # groups, seed, the order under the rule "groups together, items shuffled inside"

# The 400 studies of O.study_corpus(): did the presenter's validateStudy accept them ("1") or not ("0")? and a SHA-256 of the studies it cleaned (canonical JSON).
STUDY_VERDICTS = (
    "1001000100010000010000000110101100000000100101100010101010111100110110101110010110000100001000001011"
    "0000010000001001001000010000010011010000100101111110110000010101000000010110000010111010000101100000"
    "1011111101111100101001101101011011101000001101011100011100000100100000110000001011000010001011010000"
    "0110111100010101100100010000010100110110101100001100011100111000111001101000100100101011100000011000"
)
STUDY_CLEANED_DIGEST = "1b66860300d4e1ab7e40b255d070bb0a1eb8ad004b7fa8124068d884a3ebcc0c"


GOLDEN_COMPLETE = (
    '[{"type":"clock","read_perf_ms":1000.123,"read_wall_ns":"1700000001000000000","step_ms":null},{"type":"refresh","raf_perf_ms":2016.667,"interval_ms":1'
    '6.667,"gaps_used":60,"min_gap_ms":16.667,"max_gap_ms":16.667,"reason":"warmup"},{"type":"on","step":1,"id":"FLASH_START","kind":"flash","frame_no":121'
    ',"raf_perf_ms":3016.667,"dom_perf_ms":3016.79,"dom_wall_ns":"1700000003016000000","planned_frames":4},{"type":"off","step":1,"id":"FLASH_START","frame'
    '_no":125,"raf_perf_ms":3083.333,"dom_perf_ms":3083.456,"dom_wall_ns":"1700000003083000000","next_raf_perf_ms":3100,"planned_frames":4,"actual_frames":'
    '4,"actual_duration_ms":66.667,"action":"timeout","flags":[]},{"type":"on","step":3,"id":"S01","kind":"text","frame_no":185,"raf_perf_ms":4083.333,"dom'
    '_perf_ms":4083.456,"dom_wall_ns":"1700000004083000000","planned_frames":6},{"type":"off","step":3,"id":"S01","frame_no":191,"raf_perf_ms":4183.333,"do'
    'm_perf_ms":4183.456,"dom_wall_ns":"1700000004183000000","next_raf_perf_ms":4200,"planned_frames":6,"actual_frames":6,"actual_duration_ms":100,"action"'
    ':"timeout","flags":[]},{"type":"on","step":5,"id":"S02","kind":"colour","frame_no":197,"raf_perf_ms":4283.333,"dom_perf_ms":4283.456,"dom_wall_ns":"17'
    '00000004283000000","planned_frames":3},{"type":"off","step":5,"id":"S02","frame_no":200,"raf_perf_ms":4333.333,"dom_perf_ms":4333.456,"dom_wall_ns":"1'
    '700000004333000000","next_raf_perf_ms":4350,"planned_frames":3,"actual_frames":3,"actual_duration_ms":50,"action":"timeout","flags":[]},{"type":"on","'
    'step":6,"id":"S03","kind":"image","frame_no":200,"raf_perf_ms":4333.333,"dom_perf_ms":4333.456,"dom_wall_ns":"1700000004333000000","planned_frames":nu'
    'll,"until":"key"},{"type":"off","step":6,"id":"S03","frame_no":205,"raf_perf_ms":4416.667,"dom_perf_ms":4416.79,"dom_wall_ns":"1700000004416000000","n'
    'ext_raf_perf_ms":4433.333,"planned_frames":null,"actual_frames":5,"actual_duration_ms":83.333,"action":"advance","flags":[],"action_perf_ms":4400.123}'
    ',{"type":"on","step":8,"id":"S04","kind":"video","frame_no":211,"raf_perf_ms":4516.667,"dom_perf_ms":4516.79,"dom_wall_ns":"1700000004516000000","plan'
    'ned_frames":null,"until":"end"},{"type":"video_gap","id":"S04","now_perf_ms":4583.333,"media_time_s":0.04,"presented_frames":4,"missed":2},{"type":"of'
    'f","step":8,"id":"S04","frame_no":216,"raf_perf_ms":4600,"dom_perf_ms":4600.123,"dom_wall_ns":"1700000004600000000","next_raf_perf_ms":4616.667,"plann'
    'ed_frames":null,"actual_frames":5,"actual_duration_ms":83.333,"action":"ended","flags":["video_frames_missed"],"video":{"callbacks":2,"first_media_tim'
    'e_s":0,"last_media_time_s":0.04,"first_presented_frames":1,"last_presented_frames":4,"missed_total":2,"events_logged":1,"events_dropped":0,"first_now_'
    'perf_ms":4583.333,"first_presentation_perf_ms":4578.333,"first_expected_display_perf_ms":4591.333}},{"type":"on","step":11,"id":"FLASH_END","kind":"fl'
    'ash","frame_no":282,"raf_perf_ms":5700,"dom_perf_ms":5700.123,"dom_wall_ns":"1700000005700000000","planned_frames":4},{"type":"off","step":11,"id":"FL'
    'ASH_END","frame_no":286,"raf_perf_ms":5766.667,"dom_perf_ms":5766.79,"dom_wall_ns":"1700000005766000000","next_raf_perf_ms":5783.333,"planned_frames":'
    '4,"actual_frames":4,"actual_duration_ms":66.667,"action":"timeout","flags":[]},{"type":"clock","read_perf_ms":6266.79,"read_wall_ns":"1700000006266000'
    '000","step_ms":null},{"type":"end","outcome":"complete","ended_perf_ms":6266.79}]'
)

GOLDEN_STOPPED = (
    '[{"type":"clock","read_perf_ms":1000.123,"read_wall_ns":"1700000001000000000","step_ms":null},{"type":"refresh","raf_perf_ms":2016.667,"interval_ms":1'
    '6.667,"gaps_used":60,"min_gap_ms":16.667,"max_gap_ms":16.667,"reason":"warmup"},{"type":"on","step":1,"id":"FLASH_START","kind":"flash","frame_no":121'
    ',"raf_perf_ms":3016.667,"dom_perf_ms":3016.79,"dom_wall_ns":"1700000003016000000","planned_frames":4},{"type":"off","step":1,"id":"FLASH_START","frame'
    '_no":125,"raf_perf_ms":3083.333,"dom_perf_ms":3083.456,"dom_wall_ns":"1700000003083000000","next_raf_perf_ms":3100,"planned_frames":4,"actual_frames":'
    '4,"actual_duration_ms":66.667,"action":"timeout","flags":[]},{"type":"on","step":3,"id":"S01","kind":"text","frame_no":185,"raf_perf_ms":4083.333,"dom'
    '_perf_ms":4083.456,"dom_wall_ns":"1700000004083000000","planned_frames":6},{"type":"off","step":3,"id":"S01","frame_no":191,"raf_perf_ms":4183.333,"do'
    'm_perf_ms":4183.456,"dom_wall_ns":"1700000004183000000","next_raf_perf_ms":4200,"planned_frames":6,"actual_frames":6,"actual_duration_ms":100,"action"'
    ':"timeout","flags":[]},{"type":"on","step":5,"id":"S02","kind":"colour","frame_no":197,"raf_perf_ms":4283.333,"dom_perf_ms":4283.456,"dom_wall_ns":"17'
    '00000004283000000","planned_frames":3},{"type":"off","step":5,"id":"S02","frame_no":200,"raf_perf_ms":4333.333,"dom_perf_ms":4333.456,"dom_wall_ns":"1'
    '700000004333000000","next_raf_perf_ms":4350,"planned_frames":3,"actual_frames":3,"actual_duration_ms":50,"action":"timeout","flags":[]},{"type":"on","'
    'step":6,"id":"S03","kind":"image","frame_no":200,"raf_perf_ms":4333.333,"dom_perf_ms":4333.456,"dom_wall_ns":"1700000004333000000","planned_frames":nu'
    'll,"until":"key"},{"type":"off","step":6,"id":"S03","frame_no":205,"raf_perf_ms":4416.667,"dom_perf_ms":4416.79,"dom_wall_ns":"1700000004416000000","n'
    'ext_raf_perf_ms":4433.333,"planned_frames":null,"actual_frames":5,"actual_duration_ms":83.333,"action":"advance","flags":[],"action_perf_ms":4400.123}'
    ',{"type":"on","step":8,"id":"S04","kind":"video","frame_no":211,"raf_perf_ms":4516.667,"dom_perf_ms":4516.79,"dom_wall_ns":"1700000004516000000","plan'
    'ned_frames":null,"until":"end"},{"type":"off","step":8,"id":"S04","frame_no":213,"raf_perf_ms":null,"dom_perf_ms":4550.123,"dom_wall_ns":"170000000455'
    '0000000","next_raf_perf_ms":null,"planned_frames":null,"actual_frames":2,"actual_duration_ms":null,"action":"stopped","flags":[],"video":{"callbacks":'
    '0,"first_media_time_s":null,"last_media_time_s":null,"first_presented_frames":null,"last_presented_frames":null,"missed_total":0,"events_logged":0,"ev'
    'ents_dropped":0,"first_now_perf_ms":null,"first_presentation_perf_ms":null,"first_expected_display_perf_ms":null}},{"type":"clock","read_perf_ms":4550'
    '.123,"read_wall_ns":"1700000004550000000","step_ms":null},{"type":"end","outcome":"stopped","ended_perf_ms":4550.123}]'
)

# The scheduler of the presenter wrote these records for a 4-stimulus study (text 100 ms, colour 50 ms, image until a key, video to its end; flashes on; blank 100 ms) under a
# scripted 60 Hz frame source with virtual clocks, node, tests/stimulus_wire_driver.mjs; the second run was stopped in the middle of the video. (The summary of the end record is left out.)


# ---------------------------------------------------------------------------------------------------------------------------------
# hand-made fixtures in the presenter's wire format
# ---------------------------------------------------------------------------------------------------------------------------------
def hand_study(**over):
    study = {"version": 1, "title": "T", "order": "fixed", "seed": 1, "blank_ms": 500, "fixation_ms": 0, "flash": True,
             "items": [{"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 1000},
                       {"id": "S02", "kind": "colour", "colour": "#ff0000", "duration_ms": 500},
                       {"id": "S03", "kind": "image", "file": "a.png", "until": "key"},
                       {"id": "S04", "kind": "video", "file": "c.mp4", "until": "end"}]}
    study.update(over)
    return study


def hand_header(**over):
    header = {"format": 1, "wording": "callbacks logged, gaps flagged", "study": hand_study(), "plan": {"order_ids": ["S01", "S02", "S03", "S04"], "stimuli": 4, "steps": 13},
              "label": "P07", "display": {"refresh_interval_ms": 16.667, "refresh_estimate_callbacks": 60, "window_width_px": 1280, "window_height_px": 720, "screen_width_px": 1920,
                                          "screen_height_px": 1080, "device_pixel_ratio": 1, "fullscreen": True, "browser": "Edge 130", "os": "Windows"},
              "time_origin_wall_ns": "1700000000000000000", "started_perf_ms": 0.5}
    header.update(over)
    return header


def hand_events():
    """What the page logged, in the order it wrote it. The readings of the two clocks (offset = wall minus browser, relative to START):
         perf 1000.0   wall START + 2 s                 -> offset START + 1.000 s
         perf 31000.25 wall START + 32.000250 s + 4 ms  -> offset START + 1.004 s
         perf 61000.5  wall START + 62.000500 s + 1 ms  -> offset START + 1.001 s
       median START + 1.001 s, spread 4 ms: recording ms = browser ms + 1001.0 when the recording starts at START. The changes themselves carry no PC clock reading here.
       The last stimulus (S04) has no "off": a part of the log is missing."""
    return [
        O.r_clock(1000.0, str(START + 2 * NS)),
        {"type": "refresh", "raf_perf_ms": 1100.0, "interval_ms": 16.667, "gaps_used": 60, "min_gap_ms": 16.6, "max_gap_ms": 16.7, "reason": "warmup"},
        O.r_on(1, "FLASH_START", "flash", 10, 1500.0, planned=4),
        O.r_off(1, "FLASH_START", 14, 1566.667, planned=4, actual=4, dur=66.667),
        O.r_on(3, "S01", "text", 300, 5000.0, dom=5000.2, planned=60),
        O.r_off(3, "S01", 360, 6000.0, nxt=6016.7, planned=60, actual=60, dur=1000.0),
        O.r_on(5, "S02", "colour", 390, 6500.0, planned=30),
        O.r_off(5, "S02", 420, 7000.0, planned=30, actual=30, dur=500.0, flags=["frame_gap_gt_1p5x"], max_gap_ms=41.5),
        O.r_on(7, "S03", "image", 450, 7500.5, until="key"),
        O.r_off(7, "S03", 540, 9000.25, actual=90, action="advance", action_perf_ms=9000.0),
        O.r_on(9, "S04", "video", 570, 9500.0, until="end"),
        O.r_on(12, "FLASH_END", "flash", 900, 9800.0, planned=4),
        O.r_off(12, "FLASH_END", 904, 9866.667, planned=4, actual=4),
        O.r_clock(31000.25, str(START + 32_000_250_000 + 4_000_000)),
        O.r_clock(61000.5, str(START + 62_000_500_000 + 1_000_000)),
        {"type": "end", "outcome": "complete", "ended_perf_ms": 61100.0},
    ]


def hand_run(**over):
    run = {"header": hand_header(), "events": hand_events()}
    run.update(over)
    return run


def golden_run(which="complete", **header_over):
    records = json.loads(GOLDEN_COMPLETE if which == "complete" else GOLDEN_STOPPED)
    study = {"version": 1, "title": "G", "order": "fixed", "blank_ms": 100, "flash": True, "items": [
        {"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 100}, {"id": "S02", "kind": "colour", "colour": "#FF0000", "duration_ms": 50, "interval_ms": 0},
        {"id": "S03", "kind": "image", "file": "a.png", "until": "key"}, {"id": "S04", "kind": "video", "file": "c.mp4"}]}
    return {"header": hand_header(study=study, plan={"order_ids": ["S01", "S02", "S03", "S04"], "stimuli": 4, "steps": 13}, **header_over), "events": records}


ANCHORS = [{"flash": "start", "t_ms": 2000.0, "interval_ms": 33.3}, {"flash": "end", "t_ms": 10304.0, "interval_ms": 33.4}]
# flash offsets: start 2000 - 1500 = 500.0, end 10304 - 9800 = 504.0: median 502.0, spread 4.0


def code_of(fn, *args, **kw):
    """The error code of the StimulusError that fn raises (the test fails when it does not raise one)."""
    try:
        fn(*args, **kw)
    except S.StimulusError as e:
        return e.code
    raise AssertionError("no StimulusError was raised")


def code_of_in(M, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except M.StimulusError as e:
        return e.code
    raise AssertionError("no StimulusError was raised")


def message_of(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except S.StimulusError as e:
        return str(e)
    raise AssertionError("no StimulusError was raised")


def numbers_in(obj):
    if isinstance(obj, bool):
        return []
    if isinstance(obj, (int, float)):
        return [obj]
    if isinstance(obj, dict):
        return [n for v in obj.values() for n in numbers_in(v)]
    if isinstance(obj, (list, tuple)):
        return [n for v in obj for n in numbers_in(v)]
    return []


def rows_of(data: bytes):
    assert data.startswith(b"\xef\xbb\xbf"), "a byte-order mark comes first"
    text = data.decode("utf-8")[1:]
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", ""), "CRLF line ends"
    return list(csv.reader(io.StringIO(text, newline="")))


def long_run(n):
    """A log of n short colour stimuli, one after the other (no flash, no end): for the caps."""
    run = hand_run()
    run["header"]["study"] = {"items": [{"id": f"S{i:03d}", "kind": "colour", "colour": "#000000", "duration_ms": 100} for i in range(n)]}
    run["header"]["plan"] = None
    events = [e for e in run["events"] if e["type"] == "clock"]
    for i in range(n):
        events += [O.r_on(2 * i + 3, f"S{i:03d}", "colour", i, 1000.0 + 10 * i, planned=6), O.r_off(2 * i + 3, f"S{i:03d}", i + 1, 1005.0 + 10 * i, planned=6)]
    run["events"] = events
    return run


def event_index(events, kind, id_):
    return next(i for i, e in enumerate(events) if e["type"] == kind and e.get("id") == id_)


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks: each is run on the real module (it must pass) and on mutated copies of the source (each mutant must fail one; class Mutations)
# ---------------------------------------------------------------------------------------------------------------------------------
def clock_records():
    return [e for e in hand_events() if e["type"] == "clock"]


def chk_clock_median(M):
    co = M.clock_offset(clock_records())
    assert co["offset_ns"] == START + 1_001_000_000, co           # the median of 1.000, 1.004 and 1.001 s; the mean would be 1.001666 s
    assert co["spread_ns"] == 4_000_000 and co["n"] == 3 and co["step"] is False, co
    two = M.clock_offset(clock_records()[:2])                     # an even count: the two middle values added and halved, 1.000 and 1.004 -> 1.002
    assert two["offset_ns"] == START + 1_002_000_000 and two["spread_ns"] == 4_000_000, two
    assert M.clock_offset(clock_records()[:1])["spread_ns"] == 0


def chk_clock_exact_ns(M):
    # 8.2 ms is 8,200,000 ns; in floating point 8.2 * 1e6 is 8199999.999999999, which int() would cut to 8,199,999
    co = M.clock_offset([{"read_perf_ms": 8.2, "read_wall_ns": str(START + 8_200_000)}])
    assert co["offset_ns"] == START, co


def chk_anchor_midpoint(M):
    a = M.flash_anchor([0, 33.3, 66.7, 100.0], 2)
    assert a["t_ms"] == 50.0 and a["frame"] == 2 and abs(a["interval_ms"] - 33.4) < 1e-9, a
    assert code_of_in(M, M.flash_anchor, [0, 33.3, 66.7, 100.0], 0) == "anchor_invalid"          # the first frame has no frame before it ...
    try:
        M.flash_anchor([0, 33.3, 66.7, 100.0], 0)
    except M.StimulusError as e:
        assert "first frame" in str(e), str(e)                                                      # ... and the sentence says so (frame 0 would otherwise look at the LAST frame)


def chk_anchor_median_spread(M):
    c = M.combine_anchor_offsets([100, 102, 98])
    assert c == {"median": 100.0, "spread": 4.0, "n": 3}, c
    assert M.combine_anchor_offsets([1, 2, 3, 4]) == {"median": 2.5, "spread": 3.0, "n": 4}


def chk_map_flash_median(M):
    m = M.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS)
    assert m["offset_ms"] == 502.0 and m["spread_ms"] == 4.0 and m["basis_text"] == "flash anchors, spread 4.0 ms", m
    assert [(s["item_id"], s["t0_ms"], s["t1_ms"]) for s in m["stimuli"]] == [("S01", 5502.0, 6502.0), ("S02", 7002.0, 7502.0), ("S03", 8002.5, 9502.25)]


def chk_map_flash_nearest(M):
    m = M.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS, anchor_rule="nearest")
    # S01 starts at 5000.0 and ends at 6000.0, on either side of the middle between the flashes (5650.0). Its START is nearer to the start flash (1500.0, offset 500), so the
    # whole stimulus takes that offset and keeps the 1000.0 ms the log gives it (the end alone is nearer to the end flash, offset 504: it would be stretched to 1004.0).
    # S02 starts at 6500.0 and S03 at 7500.5, both nearer to the end flash (9800.0): offset 504.
    assert [(s["item_id"], s["t0_ms"], s["t1_ms"]) for s in m["stimuli"]] == [("S01", 5500.0, 6500.0), ("S02", 7004.0, 7504.0), ("S03", 8004.5, 9504.25)], m["stimuli"]
    assert [round(s["t1_ms"] - s["t0_ms"], 3) for s in m["stimuli"]] == [1000.0, 500.0, 1499.75], "the length of every stimulus is the one the log gives"
    # anchors that disagree by 1.7 s (start offset 500, end offset -1200): S01 still lasts 1000.0 ms; mapping its two ends by two offsets would end it before it starts
    wide = M.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=[{"flash": "start", "t_ms": 2000.0}, {"flash": "end", "t_ms": 8600.0}], anchor_rule="nearest")
    assert [(s["item_id"], s["t0_ms"], s["t1_ms"]) for s in wide["stimuli"]] == [("S01", 5500.0, 6500.0), ("S02", 5300.0, 5800.0), ("S03", 6300.5, 7800.25)], wide["stimuli"]
    # a tie: S01 starts at 5650.0, exactly as far from the start flash (1500.0, offset 500) as from the end flash (9800.0, offset 480): the EARLIER anchor is taken
    run = hand_run()
    run["events"][event_index(run["events"], "on", "S01")]["raf_perf_ms"] = 5650.0
    tie = M.map_run(run, "flash_anchors", duration_ms=12000, anchors=[{"flash": "start", "t_ms": 2000.0}, {"flash": "end", "t_ms": 10280.0}], anchor_rule="nearest")
    assert (tie["stimuli"][0]["item_id"], tie["stimuli"][0]["t0_ms"], tie["stimuli"][0]["t1_ms"]) == ("S01", 6150.0, 6500.0), tie["stimuli"][0]
    assert tie["stimuli"][1]["t0_ms"] == 6980.0, "the stimulus after it is nearer to the end flash: offset 480"


def chk_map_notes(M):
    """The sentences map_run puts in `notes`, worked out by hand for hand_run (4 stimuli shown: S01 and S02 are inside a 10 s recording, S03 ends at 10001.25, S04 has no end;
    only S02 has a flag), and for the nothing-inside case."""
    OUT = "Stimuli outside the recording were left out: 1 of 4 (0 before it, 0 after it, 1 partly inside)."
    NO_END = "Stimuli with no end in the log were left out: 1 of 4 (the run stopped before they ended, a part of the log is missing, or the end is written before the start)."
    wall = M.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)["notes"]
    assert wall == ["The PC clock is assumed to equal the eye-tracker clock. This was not measured, and the two may differ (the difference can be large).",
                    "The PC clock is read in whole milliseconds, so times on this basis are not finer than that.", OUT, NO_END,
                    "Flags from the page (late or missing callbacks, a hidden page and so on) are named in the notes of 1 of the 2 stimuli."], wall
    assert "No stimulus of this run falls inside the recording." not in wall, "two stimuli are inside: the sentence that none is must not be there"
    flash = M.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS)["notes"]
    assert flash == [NO_END, "Flags from the page (late or missing callbacks, a hidden page and so on) are named in the notes of 1 of the 3 stimuli."], flash
    unflagged = hand_run()
    unflagged["events"][event_index(unflagged["events"], "off", "S02")]["flags"] = []
    assert not any("Flags from the page" in n for n in M.map_run(unflagged, "wall_clock", start_ns=START, duration_ms=10000)["notes"]), "no stimulus is flagged: no such sentence"
    nothing = M.map_run(hand_run(), "wall_clock", start_ns=START + 100 * NS, duration_ms=5000)["notes"]       # everything lies before the recording
    assert nothing[2:] == ["Stimuli outside the recording were left out: 3 of 4 (3 before it, 0 after it, 0 partly inside).", NO_END, "No stimulus of this run falls inside the recording."], nothing
    assert not any("Flags from the page" in n for n in nothing)


def chk_map_one_reading(M):
    """One reading of the two clocks: the offset is that reading's (perf 1000.0, PC clock START + 2 s -> the recording, which starts at START, is 1000.0 ms ahead of the browser clock),
    and there is no spread to show: None, not a spread of 0.0 that would read as 'the clocks agreed'."""
    run = hand_run()
    run["events"] = [e for e in run["events"] if e["type"] != "clock"] + [O.r_clock(1000.0, str(START + 2 * NS))]
    m = M.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)
    assert (m["offset_ms"], m["offset_ns"], m["n_sources"], m["spread_ms"]) == (1000.0, 1_000_000_000, 1, None), (m["offset_ms"], m["n_sources"], m["spread_ms"])
    assert not any("stepped" in n for n in m["notes"]), "one reading cannot show a step"


def chk_map_outside(M):
    m = M.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)
    assert [s["item_id"] for s in m["stimuli"]] == ["S01", "S02"], m["stimuli"]          # S03 ends at 10001.25: partly outside
    assert m["outside"] == {"total": 1, "before": 0, "after": 0, "straddling": 1}, m["outside"]
    assert M.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=7001.0)["stimuli"][0]["t1_ms"] == 7001.0      # an end exactly at the end of the recording is inside


def chk_map_boundary_start(M):
    # the recording starts exactly when S01 starts (6001.0 ms after START): a start at 0 is inside
    m = M.map_run(hand_run(), "wall_clock", start_ns=START + 6_001_000_000, duration_ms=5000)
    assert m["stimuli"][0]["item_id"] == "S01" and m["stimuli"][0]["t0_ms"] == 0.0, m["stimuli"]


def chk_map_before(M):
    m = M.map_run(hand_run(), "wall_clock", start_ns=START + 8 * NS, duration_ms=5000)      # recording ms = browser ms - 6999
    assert [s["item_id"] for s in m["stimuli"]] == ["S03"] and m["stimuli"][0]["t0_ms"] == 501.5, m["stimuli"]
    assert m["outside"] == {"total": 2, "before": 1, "after": 0, "straddling": 1}, m["outside"]
    assert M.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=6500)["outside"] == {"total": 3, "before": 0, "after": 2, "straddling": 1}


def chk_no_end_dropped(M):
    m = M.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=20000)
    assert m["no_end"] == 1 and [s["item_id"] for s in m["stimuli"]] == ["S01", "S02", "S03"], m
    # a stimulus whose end is written BEFORE its start (a stopped one: no callback, the reading right after the change is 7000.0, its start is 7500.5) is no usable end
    run = hand_run()
    run["events"][event_index(run["events"], "off", "S03")].update(raf_perf_ms=None, dom_perf_ms=7000.0, action="stopped", next_raf_perf_ms=None, actual_duration_ms=None)
    back = M.map_run(run, "wall_clock", start_ns=START, duration_ms=20000)
    assert back["no_end"] == 2 and [(s["item_id"], s["t0_ms"], s["t1_ms"]) for s in back["stimuli"]] == [("S01", 6001.0, 7001.0), ("S02", 7501.0, 8001.0)], back["stimuli"]


def chk_pairing_by_step(M):
    """An "off" can come after the next step's "on" (it is written one callback late) or in another part: it belongs to its "on" by step, not by its place."""
    run = hand_run()
    ev = run["events"]
    off = ev.pop(event_index(ev, "off", "S01"))
    ev.insert(event_index(ev, "on", "S02") + 1, off)                                  # off S01 now stands after on S02
    m = M.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)
    assert [(s["item_id"], s["t0_ms"], s["t1_ms"]) for s in m["stimuli"]] == [("S01", 6001.0, 7001.0), ("S02", 7501.0, 8001.0)], m["stimuli"]


def chk_stopped_end(M):
    """A run stopped while a stimulus was on has no callback at its end (raf_perf_ms is null): the reading right after the change is its end."""
    run = golden_run("stopped")
    m = M.map_run(run, "flash_anchors", duration_ms=10000, anchors=[{"flash": "start", "t_ms": 3050.0}])
    last = m["stimuli"][-1]
    # offset 3050.0 - 3016.667 = 33.333: S04 starts at 4516.667 (-> 4550.0) and ends at the reading 4550.123 (-> 4583.456)
    assert (last["item_id"], last["t0_ms"], last["t1_ms"], last["action"]) == ("S04", 4550.0, 4583.456, "stopped"), last


def chk_dom_pairs(M):
    run = hand_run()
    ev = run["events"]
    ev[event_index(ev, "on", "S01")]["dom_wall_ns"] = str(START + 6_500_200_000)       # a fourth reading: perf 5000.2 ms, wall START + 6.5002 s -> offset START + 1.5 s
    pairs = M.run_clock_pairs(run)
    assert len(pairs) == 4 and {"read_perf_ms": 5000.2, "read_wall_ns": str(START + 6_500_200_000)} in pairs, pairs
    assert M.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)["stimuli"][0]["t0_ms"] == 6002.5      # four offsets 1.000 1.001 1.004 1.500: median 1.0025


def chk_min_duration(M):
    item = {"id": "A", "kind": "colour", "colour": "#000000"}
    M.validate_study({"items": [dict(item, duration_ms=16)]})
    for ms in (15, 15.9, 0, -5):
        assert code_of_in(M, M.validate_study, {"items": [dict(item, duration_ms=ms)]}) == "study_invalid", ms


def chk_study_rules(M):
    def refused(items=None, **top):
        study = dict({"items": [{"id": "A", "kind": "text", "text": "x", "duration_ms": 100}] if items is None else items}, **top)
        try:
            M.validate_study(study)
        except M.StimulusError:
            return True
        return False
    item = {"id": "A", "kind": "image", "file": "a.png", "duration_ms": 100}
    assert refused([dict(item, duration_ms=None, until="end")]), "only a video can play to its end"
    assert not refused([dict(item, kind="video", duration_ms=None, until="end")])
    assert refused([item, dict(item)]), "a duplicate id"
    assert refused([dict(item, duration_ms=15)]), "15 ms is too short"
    assert not refused([dict(item, duration_ms=16)])
    for name in ("a/b.png", "a\\b.png", "C:x.png", "a*.png", "a?.png", "a<b.png", 'a"b.png', "a|b.png"):
        assert refused([dict(item, file=name)]), name
    assert refused(items=[item, dict(item, id="B", duration_ms=600_001)])
    assert not refused(items=[item, dict(item, id="B", duration_ms=600_000)])
    assert refused([dict(item, until="key")]), "a time and until together"
    assert not refused([dict(item, id="-a.b")]), "an id may start with a dash or a dot: the presenter accepts it"
    assert not refused([dict(item, duration_ms=100.0)]), "a whole number written 100.0 is a whole number to the presenter"
    assert not refused(title="a\tb"), "a tab in a title is fine for the presenter"
    assert refused(items=[]), "no stimulus"
    assert refused([dict(item, file="a\ud800.png")]), "a lone surrogate in a file name cannot be written down as UTF-8"
    assert refused([{"id": "T", "kind": "text", "text": "a\udc00b", "duration_ms": 100}]), "a lone surrogate in a text"
    assert not refused([{"id": "T", "kind": "text", "text": "a\U0001F600b", "duration_ms": 100}]), "a whole emoji (a pair) is fine"


def chk_run_rules(M):
    def refused(mutate):
        run = hand_run()
        mutate(run)
        try:
            M.validate_run(run)
        except M.StimulusError:
            return True
        return False
    assert not refused(lambda r: None)
    ev = lambda r: r["events"]                                                                      # noqa: E731
    assert refused(lambda r: ev(r).insert(5, copy.deepcopy(ev(r)[4]))), "a step that goes on twice"
    assert refused(lambda r: ev(r)[event_index(ev(r), "off", "S01")].update(step=99)), "an off without its on"
    assert refused(lambda r: ev(r).insert(7, copy.deepcopy(ev(r)[event_index(ev(r), "off", "S01")]))), "an off twice"
    assert refused(lambda r: ev(r)[event_index(ev(r), "off", "S01")].update(id="S02")), "an off under another id than its on"
    assert refused(lambda r: ev(r)[event_index(ev(r), "off", "S01")].update(raf_perf_ms=4999.0)), "an end before the start"
    assert refused(lambda r: ev(r)[event_index(ev(r), "on", "S02")].update(id="S99")), "a stimulus that is not in the study"
    assert refused(lambda r: ev(r)[event_index(ev(r), "on", "S02")].update(kind="video")), "a stimulus of another kind than the study says"
    assert refused(lambda r: ev(r).append({"type": "end", "outcome": "stopped"})), "two ends"
    assert refused(lambda r: ev(r)[0].update(read_wall_ns="12ab")), "a wall reading that is no number"
    assert refused(lambda r: ev(r)[event_index(ev(r), "on", "S01")].update(raf_perf_ms=-1.0)), "a negative time"
    assert refused(lambda r: ev(r)[event_index(ev(r), "on", "S01")].update(raf_perf_ms=1e11)), "a time beyond the range of the browser clock"
    assert refused(lambda r: ev(r).insert(0, {"type": "on", "step": 40, "id": "FLASH_START", "kind": "flash", "frame_no": 1})), "a record without its time"
    assert refused(lambda r: ev(r).insert(0, O.r_on(40, "FLASH_START", "flash", 1, 1.0))), "a second start flash"
    assert refused(lambda r: ev(r).insert(0, O.r_on(40, "S09", "flash", 1, 1.0))), "a flash that is neither start nor end"
    assert refused(lambda r: r["header"].__setitem__("display", {k: v for k, v in r["header"]["display"].items() if k != "browser"})), "a missing display fact"
    assert refused(lambda r: r["header"].__setitem__("label", "x" * 61)), "a label above 60"
    assert refused(lambda r: r["header"].__setitem__("label", "a\ud800b")), "a label with a lone surrogate cannot be written down as UTF-8"
    assert not refused(lambda r: r["header"].__setitem__("label", "P07 \u00e4\U0001F600"))


def chk_caps(M):
    assert M.cap_problem(300, 0, 0) is None and M.cap_problem(1, 999, 0) is None and M.cap_problem(300, 800, 300) is None
    code = lambda *a: (M.cap_problem(*a) or {}).get("code")                          # noqa: E731
    assert code(301) == "too_many_notes", code(301)
    assert code(1, 1000, 0) == "timeline_full" and code(300, 701, 0) == "timeline_full", (code(1, 1000, 0), code(300, 701, 0))


def chk_summed_uncertainty(M):
    part = lambda ms, what="a part": {"what": what, "ms": ms}                      # noqa: E731
    assert M.check_uncertainty({"known": [part(1.0), part(2.0)], "unmeasured": ["the delay (not measured)"]}) == []
    assert M.check_uncertainty({"known": [part(1.0), part(2.0), part(3.0)], "unmeasured": ["x"]}), "a part that equals the sum of the others is a summed number"
    assert M.check_uncertainty({"known": [part(1.0, "the total of all parts")], "unmeasured": ["x"]}), "a part that calls itself a total"
    assert M.check_uncertainty({"known": [part(1.0)], "unmeasured": ["x"], "total_ms": 1.0}), "a field of its own for the total"
    assert M.check_uncertainty({"known": [part(1.0)], "unmeasured": ["it may be 20 ms"]}), "a number among the unmeasured parts"
    assert M.check_uncertainty({"known": [part(1.0)], "unmeasured": ["x"], "note": "hi"}), "a field that the block does not have"


def chk_prefix(M):
    assert M.group_prefix(RID) == "stim-01234567-"


def chk_confirmation(M):
    m = M.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)
    assert code_of_in(M, M.annotation_items, m, RID) == "not_confirmed"
    assert code_of_in(M, M.annotation_items, m, RID, confirmed="yes") == "not_confirmed"
    assert [a["id"] for a in M.annotation_items(m, RID, confirmed=True)] == ["stim-01234567-001", "stim-01234567-002"]
    f = M.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS)
    assert len(M.annotation_items(f, RID)) == 3                                    # a flash anchor is the confirmation


def chk_wall_unmeasured(M):
    m = M.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)
    u = m["uncertainty"]
    assert u["known"] == [] and any("eye-tracker clock" in t for t in u["unmeasured"]), u
    assert not numbers_in(u), "the wall_clock basis carries no number"
    assert m["basis_text"] == "PC clock assumed equal to the eye-tracker clock, not measured"


def chk_csv_guard(M):
    run = hand_run()
    run["header"]["study"]["items"][0]["group"] = "=SUM(A1)"
    run["header"]["study"]["items"][1]["group"] = "@x"
    rows = rows_of(M.log_csv(run))
    assert rows[2][4] == "'=SUM(A1)" and rows[3][4] == "'@x", (rows[2], rows[3])
    run["events"][event_index(run["events"], "off", "S01")]["max_gap_ms"] = -3.5
    assert rows_of(M.log_csv(run))[2][20] == "-3.5", "a number is never guarded"


def chk_signal_two_rows(M):
    lines = M.signal_csv(hand_run()).decode("utf-8-sig").split("\r\n")
    assert len(lines) == 16 and lines[0] == "time_utc,stimulus_code_pc_clock" and lines[-1] == "", lines
    assert lines[1] == "2023-11-14T22:13:26.000999000Z,0" and lines[2] == "2023-11-14T22:13:26.001000000Z,1", lines[:3]


def chk_shuffle(M):
    for (n, seed), want in JS_VECTORS.items():
        assert M.shuffle_indices(n, seed) == want, (n, seed)


def chk_blocks(M):
    assert M.planned_order(M.EXAMPLE_STUDY) == [0, 1, 3, 2]
    groups, seed, want = JS_BLOCKS
    study = {"order": "blocks", "seed": seed, "items": [{"id": f"I{i}", "kind": "colour", "colour": "#000000", "duration_ms": 100, "group": g} for i, g in enumerate(groups)]}
    assert M.planned_order(study) == want


def chk_iso(M):
    assert M.iso_utc(START + 6_001_000_000, 6) == "2023-11-14T22:13:26.001000Z"
    assert M.iso_utc(START + 6_001_234_567, 9) == "2023-11-14T22:13:26.001234567Z" and M.iso_utc(START, 0) == "2023-11-14T22:13:20Z"


CENTRAL = {name[4:]: fn for name, fn in sorted(globals().items()) if name.startswith("chk_")}

# (check that must fail, the text to change (it must occur once in the source), what it is changed to)
MUTATIONS = [
    ("clock_median", 'return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) // 2', 'return sum(ordered) // n'),
    ("clock_median", 'offsets.append(int(wall) - _perf_ns(perf))', 'offsets.append(int(wall) + _perf_ns(perf))'),
    ("clock_median", '"spread_ns": max(offsets) - min(offsets), "min_ns"', '"spread_ns": max(offsets), "min_ns"'),
    ("clock_exact_ns", 'return round(_exact(perf_ms) * 1_000_000)', 'return int(perf_ms * 1_000_000)'),
    ("anchor_midpoint", '"t_ms": float((before + at) / 2 / scale)', '"t_ms": float(at / scale)'),
    ("anchor_midpoint", 'if marked_frame == 0:', 'if False:'),
    ("anchor_median_spread", 'return {"median": float(median), "spread": float(values[-1] - values[0]), "n": n}', 'return {"median": float(values[0]), "spread": float(values[-1] - values[0]), "n": n}'),
    ("map_flash_median", 'median = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2      # the same rule as combine_anchor_offsets, kept exact',
     'median = values[0]'),
    ("map_flash_nearest", 'return min(pairs, key=lambda po: (abs(_exact(perf) - po[0]), po[0]))[1]', 'return median'),
    ("map_flash_nearest", '(abs(_exact(perf) - po[0]), po[0]))[1]', '(-abs(_exact(perf) - po[0]), po[0]))[1]'),
    ("map_flash_nearest", 'return _exact(perf) + offset_for(perf if onset is None else onset)', 'return _exact(perf) + offset_for(perf)'),
    ("map_flash_nearest", '(abs(_exact(perf) - po[0]), po[0]))[1]', '(abs(_exact(perf) - po[0]), po[1]))[1]'),
    ("map_notes", 'if not kept and n_shown:', 'if not kept or n_shown:'),
    ("map_notes", 'flagged = sum(1 for s in kept if s["flags"])', 'flagged = sum(0 for s in kept if s["flags"])'),
    ("map_notes", 'if flagged:\n        notes.append(', 'if not flagged:\n        notes.append('),
    ("map_notes", 'if outside["total"]:\n        notes.append(', 'if False:\n        notes.append('),
    ("map_notes", '{outside[\'total\']} of {n_shown} ({before} before it, {after} after it, {straddling} partly inside)', '{outside[\'total\']} of {n_shown} ({after} before it, {before} after it, {straddling} partly inside)'),
    ("map_one_reading", 'if co["n"] > 1 else None', 'if co["n"] >= 1 else None'),
    ("map_outside", 'if t0 >= 0 and t1 <= length:', 'if t0 >= 0:'),
    ("map_outside", 'if t0 >= 0 and t1 <= length:', 'if t0 >= 0 and t1 < length:'),
    ("map_boundary_start", 'if t0 >= 0 and t1 <= length:', 'if t0 > 0 and t1 <= length:'),
    ("map_before", 'elif t1 < 0:', 'elif t1 < -1e12:'),
    ("map_before", 'elif t0 > length:', 'elif t0 > 10 * length:'),
    ("no_end_dropped", 'if end is None:\n            no_end += 1\n            continue', 'if end is None:\n            no_end += 1'),
    ("no_end_dropped", 'if t1 < t0:  ', 'if False:  '),
    ("pairing_by_step", 'offs = {e["step"]: e for e in run["events"] if e["type"] == "off"}\n    stimuli, flashes = [], {}',
     'offs = {e["step"] + (1 if e["id"] == "S01" else 0): e for e in run["events"] if e["type"] == "off"}\n    stimuli, flashes = [], {}'),
    ("stopped_end", 'return off["raf_perf_ms"] if off["raf_perf_ms"] is not None else off.get("dom_perf_ms")', 'return off["raf_perf_ms"]'),
    ("dom_pairs", 'elif e["type"] in ("on", "off") and e.get("dom_perf_ms") is not None and e.get("dom_wall_ns") is not None:', 'elif False:'),
    ("min_duration", '_whole(raw["duration_ms"], MIN_DURATION_MS, MAX_DURATION_MS)', '_whole(raw["duration_ms"], 1, MAX_DURATION_MS)'),
    ("caps", 'if n_new > MAX_GENERATED:', 'if n_new > 10 * MAX_GENERATED:'),
    ("caps", 'if after > MAX_TOTAL_NOTES:', 'if after > 10 * MAX_TOTAL_NOTES:'),
    ("caps", 'after = existing_total - replaced + n_new', 'after = existing_total + n_new'),
    ("summed_uncertainty", 'if len(others) >= 2 and sum(others) > 0 and abs(sum(others) - v) <= 1e-9 * max(1.0, abs(v)):', 'if False:'),
    ("summed_uncertainty", 'elif _SUMMED_WORD.search(part["what"]):', 'elif False:'),
    ("summed_uncertainty", 'elif re.search(r"\\d", text):', 'elif False:'),
    ("summed_uncertainty", 'if set(block) != {"known", "unmeasured"}:', 'if False:'),
    ("prefix", 'return f"{ID_PREFIX}{run_id[:8]}-"', 'return f"{ID_PREFIX}{run_id[:6]}-"'),
    ("confirmation", 'if confirmed is not True:', 'if False:'),
    ("confirmation", 'if confirmed is not True:', 'if not confirmed:'),
    ("wall_unmeasured", 'unmeasured = [TRACKER_CLOCK_UNMEASURED, SCREEN_DELAY_UNMEASURED]', 'unmeasured = [SCREEN_DELAY_UNMEASURED]'),
    ("wall_unmeasured", 'known: list[dict] = []', 'known: list[dict] = [{"what": "the clock readings", "ms": spread or 0.0}]'),
    ("wall_unmeasured", 'BASIS_WALL_TEXT = "PC clock assumed equal to the eye-tracker clock, not measured"', 'BASIS_WALL_TEXT = "PC clock equal to the eye-tracker clock"'),
    ("csv_guard", 'return "\'" + text if text[:1] in FORMULA_START else text', 'return text'),
    ("csv_guard", 'return "0" if text in ("", "-0") else text', 'return "\'" + text if text[:1] == "-" else text'),
    ("signal_two_rows", 'rows.append((t - SIGNAL_STEP_NS, previous))', 'pass'),
    ("signal_two_rows", 'rows.append((t, value))', 'rows.append((t, previous))'),
    ("shuffle", 'j = (next(stream) * (i + 1)) >> 32', 'j = (next(stream) * i) >> 32'),
    ("shuffle", 'for i in range(len(out) - 1, 0, -1):', 'for i in range(1, len(out)):'),
    ("shuffle", 'state = (state + 0x6D2B79F5) & _MASK', 'state = (state + 0x6D2B79F4) & _MASK'),
    ("blocks", 'groups.setdefault(item.get("group", ""), []).append(i)', 'groups.setdefault("", []).append(i)'),
    ("iso", 'return text + (("." + f"{rest:09d}"[:digits]) if digits else "") + "Z"', 'return text + (("." + f"{rest:09d}"[-digits:]) if digits else "") + "Z"'),
    ("study_rules", 'elif raw["until"] == "end" and kind != "video":', 'elif False:'),
    ("study_rules", 'elif sid in seen:', 'elif False:'),
    ("study_rules", r'''re.search(r'[\\/:*?"<>|]', name)''', r'''re.search(r'[*?]', name)'''),
    ("study_rules", 'if has_ms and has_until:', 'if False:'),
    ("study_rules", 'if ms is None:', 'if False:'),
    ("study_rules", 'ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,40}")', 'ID_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,39}")'),
    ("study_rules", 'if isinstance(x, float) and math.isfinite(x) and x == int(x):', 'if False:'),
    ("study_rules", 'if _bad_text(study["title"], MAX_TITLE_CHARS, allow_empty=True):', 'if not isinstance(study["title"], str) or "\\t" in study["title"]:'),
    ("study_rules", 'if not isinstance(items, list) or not items:', 'if not isinstance(items, list):'),
    ("run_rules", 'if e["step"] in ons:', 'if False:'),
    ("run_rules", 'if on is None or e["step"] in offs:', 'if False:'),
    ("run_rules", 'if on["id"] != e["id"]:', 'if False:'),
    ("run_rules", 'if e["raf_perf_ms"] is not None and e["raf_perf_ms"] < on["raf_perf_ms"]:', 'if False:'),
    ("run_rules", 'if ends > 1:', 'if False:'),
    ("run_rules", 'elif study is not None and kinds.get(e["id"]) != e["kind"]:', 'elif False:'),
    ("run_rules", 'if flashes > MAX_FLASHES or len({e["id"] for e in ons.values() if e["kind"] == "flash"}) != flashes:', 'if False:'),
    ("run_rules", 'if not isinstance(v, str) or not WALL_RE.fullmatch(v) or int(v) >= 2 ** 63:', 'if not isinstance(v, str):'),
    ("run_rules", 'if not _finite(v) or abs(v) > MAX_PERF_MS or (base == "perf" and v < 0):', 'if not _finite(v):'),
    ("run_rules", 'if required:\n                raise _run_error(f"The display facts need {field}.")', 'if False:\n                raise _run_error(f"The display facts need {field}.")'),
    ("run_rules", 'if not isinstance(label, str) or _js_len(label) > MAX_RUN_LABEL_CHARS or not _encodable(label):', 'if False:'),
    ("run_rules", 'if not isinstance(label, str) or _js_len(label) > MAX_RUN_LABEL_CHARS or not _encodable(label):', 'if not isinstance(label, str) or _js_len(label) > MAX_RUN_LABEL_CHARS:'),
    ("study_rules", '        text.encode("utf-8")\n    except UnicodeEncodeError:\n        return False', '        pass\n    except UnicodeEncodeError:\n        return False'),
    ("study_rules", 'or _CONTROL.search(text) or not _encodable(text):', 'or _CONTROL.search(text):'),
    ("study_rules", 'and not name.endswith(".") and _encodable(name))', 'and not name.endswith("."))'),
]


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("stimulus_mutant")
    exec(compile(SOURCE.replace(needle, replacement), "stimulus_mutant.py", "exec"), module.__dict__)
    return module


class Mutations(unittest.TestCase):
    """The checks above are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(S)

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL), {name for name, _, _ in MUTATIONS} - set(CENTRAL))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]}"):
                mutant = load_mutant(needle, replacement)
                with self.assertRaises(Exception, msg=f"the check {name!r} did not notice the change {replacement!r}"):
                    CENTRAL[name](mutant)

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CENTRAL) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")

    def test_the_real_file_is_the_one_the_mutants_are_cut_from(self):
        self.assertEqual(SOURCE, (ROOT / "gazewake" / "stimulus.py").read_text(encoding="utf-8"))
        self.assertEqual(S.__file__ and Path(S.__file__).resolve(), (ROOT / "gazewake" / "stimulus.py").resolve())


# ---------------------------------------------------------------------------------------------------------------------------------
# the study
# ---------------------------------------------------------------------------------------------------------------------------------
class Study(unittest.TestCase):
    def test_the_limits_are_the_ones_the_task_names_and_agree_with_the_annotation_store(self):
        self.assertEqual((S.MIN_DURATION_MS, S.MAX_DURATION_MS, S.MAX_GENERATED, S.MAX_TOTAL_NOTES), (16, 600_000, 300, 1000))
        self.assertLessEqual(S.MAX_TOTAL_NOTES, annotations.MAX_ITEMS)
        self.assertLessEqual(len(S.group_prefix(RID)) + len("999"), annotations.LIMITS["id"])
        self.assertEqual(S.LANE, "Stimulus")
        self.assertLessEqual(len(S.LANE), annotations.LIMITS["lane"])
        self.assertLess(S.LOG_BUDGET_BYTES, S.MAX_LOG_BYTES)
        self.assertLessEqual(S.MAX_LOG_BYTES, 1_000_000, "the server accepts at most 1,000,000 bytes of body")
        for code in S.CODES:
            self.assertRegex(code, contract.CODE_RE)

    def test_the_limits_are_those_written_in_the_presenters_source(self):
        """Read as text (no node needed): a limit changed on the presenter's side without a change here shows at once."""
        if not PRESENTER_CORE.is_file():
            self.skipTest("the presenter's source is not in this tree")
        text = PRESENTER_CORE.read_text(encoding="utf-8")
        found = dict(re.findall(r"(\w+): (\d+)", text[text.index("export const LIMITS"):text.index("export const TIMING")]))
        want = {"minDurationMs": S.MIN_DURATION_MS, "maxDurationMs": S.MAX_DURATION_MS, "maxItems": S.MAX_ITEMS, "maxIdChars": S.MAX_ID_CHARS, "maxTextChars": S.MAX_TEXT_CHARS,
                "maxTitleChars": S.MAX_TITLE_CHARS, "maxLabelChars": S.MAX_RUN_LABEL_CHARS, "maxGroupChars": S.MAX_GROUP_CHARS, "maxFileNameChars": S.MAX_FILE_NAME_CHARS,
                "maxIntervalMs": S.MAX_INTERVAL_MS, "maxFixationMs": S.MAX_FIXATION_MS, "maxSeed": S.MAX_SEED}
        self.assertEqual({k: int(found[k]) for k in want}, want)
        budget = dict(re.findall(r"(\w+): (\d+)", text[text.index("export const BUDGET"):text.index("export const FLAGS")]))
        self.assertEqual((int(budget["warnBytes"]), int(budget["refuseBytes"])), (S.LOG_BUDGET_BYTES, S.MAX_LOG_BYTES))
        flags = re.findall(r'"(\w+)"', text[text.index("export const FLAGS"):text.index("/** What each flag says")])
        self.assertEqual(tuple(flags), S.FLAG_CODES)

    def test_the_example_study_is_valid_and_cleaning_twice_changes_nothing(self):
        clean = S.validate_study(S.EXAMPLE_STUDY)
        self.assertEqual(S.validate_study(clean), clean)
        self.assertEqual([i["id"] for i in clean["items"]], ["S01", "S02", "S03", "S04"])
        self.assertEqual([i.get("duration_ms") for i in clean["items"]], [1000, 500, None, None])
        self.assertEqual([i.get("until") for i in clean["items"]], [None, None, "key", "end"])
        self.assertEqual(clean["items"][1]["colour"], "#808080")
        self.assertEqual(set(clean), {"version", "title", "order", "seed", "blank_ms", "fixation_ms", "flash", "items"})
        self.assertEqual(set(clean["items"][0]), {"id", "kind", "text", "duration_ms", "group"})
        self.assertEqual(set(clean["items"][1]), {"id", "kind", "colour", "duration_ms", "group", "interval_ms"})

    def test_defaults_and_cleaning(self):
        clean = S.validate_study({"items": [{"id": "A", "kind": "colour", "colour": "#ABCDEF", "duration_ms": 20}, {"id": "B", "kind": "video", "file": "v.mp4"}]})
        self.assertEqual({k: v for k, v in clean.items() if k != "items"}, {"version": 1, "title": "", "order": "fixed", "seed": 1, "blank_ms": 500, "fixation_ms": 0, "flash": True})
        self.assertEqual(clean["items"], [{"id": "A", "kind": "colour", "colour": "#abcdef", "duration_ms": 20}, {"id": "B", "kind": "video", "file": "v.mp4", "until": "end"}])
        self.assertEqual(S.validate_study({"title": " \u00a0Title\t\ufeff", "items": [{"id": "A", "kind": "text", "text": " hi ", "duration_ms": 20}]})["title"], "Title")
        self.assertEqual(S.validate_study({"items": [{"id": "A", "kind": "text", "text": " hi ", "duration_ms": 20, "group": "", "interval_ms": None, "extra": 1}], "extra": 2})["items"],
                         [{"id": "A", "kind": "text", "text": " hi ", "duration_ms": 20}])             # unknown fields are dropped, an empty group is no group

    def test_what_the_presenter_accepts_this_accepts(self):
        """The presenter drops unknown fields, counts a whole number written 5.0 as whole, allows a tab or a line feed in a title and a group, and lets an id start with a
        dash or a dot: none of these may be refused here."""
        item = {"id": "-a.b_c", "kind": "text", "text": "line\nbreak\ttab", "duration_ms": 100.0, "group": "a\tb", "interval_ms": 0.0}
        clean = S.validate_study({"title": "a\nb", "seed": 5.0, "blank_ms": 100.0, "fixation_ms": 0.0, "order": "shuffle", "version": 1.0, "items": [item]})
        self.assertEqual((clean["title"], clean["seed"], clean["items"][0]["duration_ms"], clean["items"][0]["group"]), ("a\nb", 5, 100, "a\tb"))
        self.assertIsInstance(clean["seed"], int)
        self.assertIsInstance(clean["items"][0]["duration_ms"], int)

    def test_lengths_are_counted_as_the_presenter_counts_them(self):
        """JavaScript counts UTF-16 code units: a character outside the basic plane counts twice. 250 of them make 500 (fine), 251 make 502 (too long)."""
        item = lambda text: {"items": [{"id": "A", "kind": "text", "text": text, "duration_ms": 100}]}                      # noqa: E731
        S.validate_study(item("\U0001F600" * 250))
        S.validate_study(item("x" * 500))
        for text in ("\U0001F600" * 251, "x" * 501):
            self.assertEqual(code_of(S.validate_study, item(text)), "study_invalid")
        S.validate_study({"title": "x" * 80, "items": item("a")["items"]})
        self.assertEqual(code_of(S.validate_study, {"title": "x" * 81, "items": item("a")["items"]}), "study_invalid")
        self.assertEqual(code_of(S.validate_study, {"title": "\U0001F600" * 41, "items": item("a")["items"]}), "study_invalid")

    def test_the_shortest_and_the_longest_duration_and_the_blank_times(self):
        def one(**kw):
            return S.validate_study({"items": [dict({"id": "A", "kind": "colour", "colour": "#000000", "duration_ms": 100}, **kw)]})
        one(duration_ms=16)
        one(duration_ms=600_000)
        one(interval_ms=0)
        one(interval_ms=60_000)
        for kw in ({"duration_ms": 15}, {"duration_ms": 15.999}, {"duration_ms": 16.5}, {"duration_ms": 600_001}, {"duration_ms": float("nan")}, {"duration_ms": float("inf")},
                   {"duration_ms": True}, {"duration_ms": "500"}, {"duration_ms": [100]}, {"interval_ms": -1}, {"interval_ms": 60_001}, {"interval_ms": 1.5}, {"interval_ms": True},
                   {"interval_ms": "5"}):
            with self.subTest(kw):
                self.assertEqual(code_of(S.validate_study, {"items": [dict({"id": "A", "kind": "colour", "colour": "#000000", "duration_ms": 100}, **kw)]}), "study_invalid")
        for key, ok, bad in (("blank_ms", (0, 60_000), (-1, 60_001, 1.5)), ("fixation_ms", (0, 5000), (-1, 5001, 1.5)), ("seed", (0, 2 ** 32 - 1), (-1, 2 ** 32, 1.5))):
            for value in ok:
                S.validate_study({key: value, "items": one()["items"]})
            for value in bad:
                self.assertEqual(code_of(S.validate_study, {key: value, "items": one()["items"]}), "study_invalid", (key, value))

    def test_until_key_and_until_end(self):
        def one(item):
            return S.validate_study({"items": [dict({"id": "A"}, **item)]})
        self.assertEqual(one({"kind": "image", "file": "a.png", "until": "key"})["items"][0]["until"], "key")
        self.assertEqual(one({"kind": "text", "text": "x", "until": "key"})["items"][0]["until"], "key")
        self.assertEqual(one({"kind": "video", "file": "a.mp4", "until": "end"})["items"][0]["until"], "end")
        self.assertEqual(one({"kind": "video", "file": "a.mp4", "until": "key"})["items"][0]["until"], "key")
        self.assertEqual(one({"kind": "video", "file": "a.mp4"})["items"][0]["until"], "end")                 # a video without a time plays to its end
        self.assertEqual(one({"kind": "video", "file": "a.mp4", "duration_ms": 3000})["items"][0]["duration_ms"], 3000)
        self.assertEqual(one({"kind": "text", "text": "x", "duration_ms": 100, "until": None})["items"][0]["duration_ms"], 100)
        for item in ({"kind": "image", "file": "a.png", "until": "end"}, {"kind": "text", "text": "x", "until": "end"}, {"kind": "colour", "colour": "#000000", "until": "end"},
                     {"kind": "image", "file": "a.png", "until": "key", "duration_ms": 500}, {"kind": "video", "file": "a.mp4", "until": "end", "duration_ms": 500},
                     {"kind": "image", "file": "a.png", "until": "forever"}, {"kind": "image", "file": "a.png"}, {"kind": "text", "text": "x"}):
            with self.subTest(item):
                self.assertEqual(code_of(S.validate_study, {"items": [dict({"id": "A"}, **item)]}), "study_invalid")
        self.assertIn("only a video can play to its end", message_of(S.validate_study, {"items": [{"id": "A", "kind": "image", "file": "a.png", "until": "end"}]}))

    def test_refusals_by_field(self):
        base = hand_study()
        cases = {"not an object": [], "version 2": dict(base, version=2), "version true": dict(base, version=True), "version text": dict(base, version="1"),
                 "title too long": dict(base, title="x" * 81), "title with a control character": dict(base, title="a\x00b"), "title with a carriage return": dict(base, title="a\rb"),
                 "title is a number": dict(base, title=5), "title is null": dict(base, title=None), "unknown order": dict(base, order="random"), "order is null": dict(base, order=None),
                 "negative seed": dict(base, seed=-1), "seed too big": dict(base, seed=2 ** 32), "seed is a float": dict(base, seed=1.5), "seed is a bool": dict(base, seed=True),
                 "seed is text": dict(base, seed="1"), "flash is a number": dict(base, flash=1), "no items": dict(base, items=[]), "items is a dict": dict(base, items={}),
                 "items missing": {"title": "x"}}
        for label, study in cases.items():
            with self.subTest(label):
                self.assertEqual(code_of(S.validate_study, study), "study_invalid")
        S.validate_study(dict(base, order="shuffle", seed=0))
        S.validate_study(dict(base, order="shuffle", seed=2 ** 32 - 1))
        S.validate_study({k: v for k, v in base.items() if k != "seed"})                      # a seed is optional: the presenter's default is 1

    def test_refusals_by_item(self):
        text = {"id": "A", "kind": "text", "text": "hi", "duration_ms": 100}
        image = {"id": "A", "kind": "image", "file": "a.png", "duration_ms": 100}
        cases = {"item is a list": [], "item is text": "A", "id empty": dict(text, id=""), "id with a space": dict(text, id="a b"), "id with a slash": dict(text, id="a/b"),
                 "id 41 characters": dict(text, id="a" * 41), "id is a number": dict(text, id=5), "id missing": {k: v for k, v in text.items() if k != "id"},
                 "kind unknown": dict(text, kind="audio"), "kind flash": dict(text, kind="flash"), "kind missing": {k: v for k, v in text.items() if k != "kind"},
                 "text missing": {k: v for k, v in text.items() if k != "text"}, "text empty": dict(text, text=""), "text blank": dict(text, text=" \t\n "),
                 "text too long": dict(text, text="x" * 501), "text with a control character": dict(text, text="a\x07b"), "text with a carriage return": dict(text, text="a\rb"),
                 "text is a number": dict(text, text=7), "group too long": dict(text, group="x" * 41), "group with a control character": dict(text, group="a\x00b"),
                 "group is a number": dict(text, group=5), "colour name": {"id": "A", "kind": "colour", "colour": "red", "duration_ms": 100},
                 "colour five digits": {"id": "A", "kind": "colour", "colour": "#12345", "duration_ms": 100}, "colour not hex": {"id": "A", "kind": "colour", "colour": "#GGGGGG", "duration_ms": 100},
                 "colour missing": {"id": "A", "kind": "colour", "duration_ms": 100}, "file missing": {k: v for k, v in image.items() if k != "file"}, "file empty": dict(image, file="")}
        for name in ("a/b.png", "a\\b.png", "C:\\x.png", "c:x.png", "..", ".", "a.png ", " a.png", "a.", "a*.png", "a?.png", "a<b.png", "a|b.png", 'a"b.png', "a\x00.png", "x" * 121,
                     "\u00a0a.png", "a.png\u3000", "\ufeffa.png"):
            cases[f"file {name!r}"] = dict(image, file=name)
        for label, item in cases.items():
            with self.subTest(label):
                self.assertEqual(code_of(S.validate_study, {"items": [item]}), "study_invalid")
        S.validate_study({"items": [dict(image, file="x" * 120), dict(text, id="B", text="x" * 500), dict(image, id="C", file="a b.png"), dict(text, id="D" * 40)]})

    def test_a_duplicate_id_is_refused_and_named_by_number(self):
        item = {"id": "A", "kind": "text", "text": "x", "duration_ms": 100}
        message = message_of(S.validate_study, {"items": [item, dict(item, id="B"), dict(item)]})
        self.assertIn("Stimulus 3", message)
        self.assertEqual(code_of(S.validate_study, {"items": [item, dict(item)]}), "study_invalid")
        S.validate_study({"items": [item, dict(item, id="a")]})                    # ids are case-sensitive

    def test_the_most_stimuli_and_one_more(self):
        item = {"kind": "colour", "colour": "#000000", "duration_ms": 100}
        S.validate_study({"items": [dict(item, id=f"S{i}") for i in range(S.MAX_ITEMS)]})
        too_many = {"items": [dict(item, id=f"S{i}") for i in range(S.MAX_ITEMS + 1)]}
        self.assertEqual(code_of(S.validate_study, too_many), "study_too_big")
        self.assertIn(f"{S.MAX_ITEMS:,}", message_of(S.validate_study, too_many))

    def test_several_problems_are_listed_and_the_first_is_the_sentence(self):
        with self.assertRaises(S.StimulusError) as cm:
            S.validate_study({"title": 5, "order": "x", "items": [{"id": "", "kind": "text"}]})
        self.assertGreaterEqual(len(cm.exception.errors), 4)
        self.assertTrue(str(cm.exception).startswith(cm.exception.errors[0].rstrip(".")))
        self.assertIn("more problem", str(cm.exception))
        self.assertTrue(str(cm.exception).endswith("."))

    def test_sentences_name_the_stimulus_by_number_and_never_repeat_what_was_typed(self):
        secret = "SECRET_FILE_NAME_QZ"
        for study in ({"items": [{"id": "A", "kind": "image", "file": secret + "/x.png", "duration_ms": 100}]},
                      {"items": [{"id": "A", "kind": "image", "file": secret + ":x.png", "duration_ms": 100}]},
                      {"items": [{"id": "A", "kind": "text", "text": secret + "\x00", "duration_ms": 100}]},
                      {"items": [{"id": secret + "/", "kind": "text", "text": "x", "duration_ms": 100}]},
                      {"title": secret + "\x00", "items": []}):
            with self.subTest(study):
                message = message_of(S.validate_study, study)
                self.assertNotIn(secret, message)
                self.assertNotIn(secret.lower(), message.lower())

    def test_the_clean_copy_is_a_copy(self):
        study = hand_study()
        before = copy.deepcopy(study)
        clean = S.validate_study(study)
        clean["items"][0]["id"] = "CHANGED"
        self.assertEqual(study, before)


# ---------------------------------------------------------------------------------------------------------------------------------
# the study against the presenter's validateStudy
# ---------------------------------------------------------------------------------------------------------------------------------
class StudyAgainstThePresenter(unittest.TestCase):
    """O.study_corpus(): 400 studies, a valid base with up to three strange changes. The presenter's own validateStudy (run under node) said which it accepts and what it
    cleans them to: the verdicts and a digest of the cleaned studies are pinned here. The rule: everything the presenter accepts must be accepted here (being stricter is the
    bug), and what comes out must be the same."""

    def python_side(self):
        verdicts, cleaned = "", []
        for study in O.study_corpus():
            try:
                cleaned.append(S.validate_study(study))
                verdicts += "1"
            except S.StimulusError:
                verdicts += "0"
        return verdicts, cleaned

    def test_the_verdicts_and_the_cleaned_studies_are_those_the_presenter_gave(self):
        verdicts, cleaned = self.python_side()
        self.assertEqual(len(STUDY_VERDICTS), 400)
        self.assertEqual([i for i, (a, b) in enumerate(zip(verdicts, STUDY_VERDICTS)) if a != b], [], "the studies on which this module and the presenter disagree")
        digest = hashlib.sha256(json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
        self.assertEqual(digest, STUDY_CLEANED_DIGEST)

    def test_the_corpus_is_broad_enough_to_mean_something(self):
        self.assertTrue(120 < STUDY_VERDICTS.count("1") < 280)
        corpus = O.study_corpus()
        self.assertEqual(corpus, O.study_corpus(), "seeded")
        self.assertGreater(len({json.dumps(s, sort_keys=True) for s in corpus}), 250)


# ---------------------------------------------------------------------------------------------------------------------------------
# the seeded shuffle
# ---------------------------------------------------------------------------------------------------------------------------------
def colour_study(groups, order, seed):
    return {"order": order, "seed": seed, "items": [dict({"id": f"I{i}", "kind": "colour", "colour": "#000000", "duration_ms": 100}, **({"group": g} if g else {}))
                                                  for i, g in enumerate(groups)]}


class Shuffle(unittest.TestCase):
    def test_permutations_that_the_presenters_shuffle_produced(self):
        for (n, seed), want in JS_VECTORS.items():
            with self.subTest((n, seed)):
                self.assertEqual(S.shuffle_indices(n, seed), want)

    def test_equal_to_the_independent_reference_for_many_seeded_cases(self):
        rng = random.Random(20260101)
        cases = [(n, seed) for n in (0, 1, 2, 3, 4, 5, 10, 50, S.MAX_ITEMS) for seed in (0, 1, 2 ** 31, 2 ** 32 - 1)]
        cases += [(rng.randint(0, S.MAX_ITEMS), rng.randint(0, 2 ** 32 - 1)) for _ in range(300)]
        for n, seed in cases:
            self.assertEqual(S.shuffle_indices(n, seed), O.shuffle_reference(range(n), O.JsMulberry32(seed)), (n, seed))

    def test_the_reference_itself_gives_the_presenters_permutations(self):
        """The oracle is only an oracle if it reproduces what the presenter's JavaScript gave."""
        for (n, seed), want in JS_VECTORS.items():
            self.assertEqual(O.shuffle_reference(range(n), O.JsMulberry32(seed)), want, (n, seed))
        groups, seed, want = JS_BLOCKS
        self.assertEqual(O.order_reference(groups, "blocks", seed), want)

    def test_it_is_a_permutation_it_is_repeatable_and_the_seed_matters(self):
        for n, seed in ((7, 3), (100, 5), (S.MAX_ITEMS, 2 ** 32 - 1)):
            order = S.shuffle_indices(n, seed)
            self.assertEqual(sorted(order), list(range(n)))
            self.assertEqual(order, S.shuffle_indices(n, seed))
        self.assertNotEqual(S.shuffle_indices(20, 1), S.shuffle_indices(20, 2))
        self.assertNotEqual(S.shuffle_indices(20, 1), list(range(20)))
        self.assertEqual({S.shuffle_indices(5, seed)[0] for seed in range(200)}, {0, 1, 2, 3, 4})          # every place is reachable

    def test_refuses_what_is_no_count_and_no_seed(self):
        for n, seed in ((-1, 0), (S.MAX_ITEMS + 1, 0), (3, -1), (3, 2 ** 32), (3, True), (True, 3), (2.5, 3), (3, 1.0), ("3", 1)):
            with self.subTest((n, seed)):
                self.assertEqual(code_of(S.shuffle_indices, n, seed), "study_invalid")

    def test_planned_order_fixed_shuffle_and_blocks_against_the_reference(self):
        rng = random.Random(77)
        names = ["", "a", "b", "c"]
        for case in range(40):
            n = rng.randint(1, 40)
            groups = [rng.choice(names) for _ in range(n)]
            seed = rng.randint(0, 2 ** 32 - 1)
            for order in S.ORDERS:
                self.assertEqual(S.planned_order(colour_study(groups, order, seed)), O.order_reference(groups, order, seed), (case, order))

    def test_blocks_keep_each_group_together_and_the_groups_in_the_order_they_first_appear(self):
        groups = ["x", "y", "x", "", "y", "x", ""]
        study = colour_study(groups, "blocks", 5)
        order = S.planned_order(study)
        self.assertEqual(sorted(order), list(range(7)))
        self.assertEqual([groups[i] for i in order], ["x", "x", "x", "y", "y", "", ""])
        self.assertEqual(S.planned_order(dict(study, order="fixed")), list(range(7)))

    def test_the_seed_is_ignored_for_the_fixed_order_and_defaults_to_one(self):
        self.assertEqual(S.planned_order(hand_study(order="fixed", seed=99)), [0, 1, 2, 3])
        no_seed = {k: v for k, v in hand_study(order="shuffle").items() if k != "seed"}
        self.assertEqual(S.planned_order(no_seed), S.planned_order(dict(no_seed, seed=1)))


# ---------------------------------------------------------------------------------------------------------------------------------
# the run log
# ---------------------------------------------------------------------------------------------------------------------------------
class RunLog(unittest.TestCase):
    def test_the_hand_run_is_valid_and_cleaning_twice_changes_nothing(self):
        clean = S.validate_run(hand_run())
        self.assertEqual(S.validate_run(clean), clean)
        self.assertEqual(clean["status"], "complete")
        self.assertEqual([e["type"] for e in clean["events"]].count("on"), 6)
        self.assertEqual(clean["header"]["display"]["refresh_interval_ms"], 16.667)
        self.assertEqual(clean["header"]["display"]["os"], "Windows")
        self.assertEqual(clean["header"]["plan"], {"order_ids": ["S01", "S02", "S03", "S04"], "stimuli": 4, "steps": 13})
        self.assertEqual(clean["header"]["label"], "P07")
        self.assertEqual(clean["header"]["study"], S.validate_study(hand_study()))

    def test_a_log_is_what_save_a_copy_writes_and_unknown_fields_and_records_are_left_out(self):
        run = hand_run()
        run["header"]["budget_estimate_bytes"] = 99999
        run["header"]["run_id_known"] = True
        run["events"].insert(3, {"type": "future_thing", "x": 1})
        run["events"][event_index(run["events"], "on", "S01")]["something_new"] = {"a": 1}
        clean = S.validate_run(run)
        self.assertEqual(len(clean["events"]), len(hand_events()))
        self.assertNotIn("something_new", clean["events"][event_index(clean["events"], "on", "S01")])
        self.assertNotIn("run_id_known", clean["header"])
        self.assertEqual(code_of(S.validate_run, {"header": hand_header()}), "run_invalid")
        self.assertEqual(code_of(S.validate_run, hand_events()), "run_invalid")

    def test_a_run_that_has_only_started_is_valid_and_running(self):
        clean = S.validate_run({"header": hand_header(), "events": hand_events()[:3]})
        self.assertEqual(clean["status"], "running")
        self.assertEqual(S.validate_run({"header": hand_header(), "events": []})["status"], "running")

    def test_the_status_follows_the_end_record(self):
        self.assertEqual(S.validate_run(golden_run("complete"))["status"], "complete")
        self.assertEqual(S.validate_run(golden_run("stopped"))["status"], "aborted")

    def test_the_display_facts_are_needed_and_checked(self):
        for key in ("refresh_interval_ms", "window_width_px", "window_height_px", "device_pixel_ratio", "fullscreen", "browser"):
            header = hand_header()
            del header["display"][key]
            with self.subTest("missing " + key):
                self.assertEqual(code_of(S.validate_header, header), "run_invalid")
        header = hand_header()
        del header["display"]
        self.assertEqual(code_of(S.validate_header, header), "run_invalid")
        for key, value in (("refresh_interval_ms", "60"), ("window_width_px", -1), ("window_width_px", 12.5), ("window_height_px", "big"), ("device_pixel_ratio", "1"), ("fullscreen", "yes"),
                           ("browser", 5), ("browser", "x" * 81), ("browser", "a\x00"), ("os", 7)):
            header = hand_header()
            header["display"][key] = value
            with self.subTest((key, value)):
                self.assertEqual(code_of(S.validate_header, header), "run_invalid")
        header = hand_header()
        header["display"].update({"refresh_interval_ms": None, "screen_width_px": None})
        self.assertIsNone(S.validate_header(header)["display"]["refresh_interval_ms"])

    def test_refusals_of_the_header(self):
        cases = {"not an object": [], "format 2": hand_header(format=2), "format true": hand_header(format=True), "label too long": hand_header(label="x" * 61),
                 "label is a number": hand_header(label=3), "wording too long": hand_header(wording="x" * 101),
                 "no study": {k: v for k, v in hand_header().items() if k != "study"}, "an invalid study": hand_header(study={"items": []}),
                 "plan is a list": hand_header(plan=[]), "planned ids that are no ids": hand_header(plan={"order_ids": ["a b"]}), "planned ids that are no list": hand_header(plan={"order_ids": "S01"}),
                 "plan stimuli is text": hand_header(plan={"order_ids": [], "stimuli": "4"}), "time origin that is no number": hand_header(time_origin_wall_ns="12ab"),
                 "start time negative": hand_header(started_perf_ms=-1.0)}
        for label, header in cases.items():
            with self.subTest(label):
                self.assertEqual(code_of(S.validate_header, header), "run_invalid")
        self.assertIn("The study inside the log is not valid", message_of(S.validate_header, hand_header(study={"items": []})))
        S.validate_header(hand_header(label="x" * 60, plan=None))

    def test_a_label_with_a_control_character_is_cleaned_not_refused(self):
        """The presenter checks only the length of the run's label: a refusal here would stop the saving of a run that cannot be repeated."""
        header = S.validate_header(hand_header(label="P\x0707\r\x00"))
        self.assertEqual(header["label"], "P 07  ")
        self.assertEqual(S.validate_header(hand_header(label="a\tb"))["label"], "a\tb")
        self.assertEqual(code_of(S.validate_header, hand_header(label="\x07" * 61)), "run_invalid")
        self.assertEqual(S.validate_header(hand_header(label="\x07" * 60))["label"], " " * 60)
        self.assertEqual(S.run_meta(hand_run(header=hand_header(label="x\x07y")))["label"], "x y")

    def test_refusals_of_the_records(self):
        def with_events(mutate):
            run = hand_run()
            mutate(run["events"])
            return run
        s01_on = lambda ev: ev[event_index(ev, "on", "S01")]                                             # noqa: E731
        s01_off = lambda ev: ev[event_index(ev, "off", "S01")]                                           # noqa: E731
        cases = {
            "a record that is no object": lambda ev: ev.insert(2, 5),
            "an unknown stimulus": lambda ev: s01_on(ev).update(id="S99"),
            "an id that is no id": lambda ev: s01_on(ev).update(id="a b"),
            "a stimulus of another kind than the study's": lambda ev: s01_on(ev).update(kind="video"),
            "an unknown kind": lambda ev: s01_on(ev).update(kind="audio"),
            "a step that goes on twice": lambda ev: ev.insert(5, copy.deepcopy(s01_on(ev))),
            "an off without an on": lambda ev: s01_off(ev).update(step=99),
            "an off twice": lambda ev: ev.insert(7, copy.deepcopy(s01_off(ev))),
            "an off under another id": lambda ev: s01_off(ev).update(id="S02"),
            "an end before the start": lambda ev: s01_off(ev).update(raf_perf_ms=4999.0),
            "a negative time": lambda ev: s01_on(ev).update(raf_perf_ms=-1.0),
            "a time that is not a number": lambda ev: s01_on(ev).update(raf_perf_ms=float("nan")),
            "an infinite time": lambda ev: s01_on(ev).update(raf_perf_ms=float("inf")),
            "a time that is text": lambda ev: s01_on(ev).update(raf_perf_ms="5000"),
            "a time that is a bool": lambda ev: s01_on(ev).update(raf_perf_ms=True),
            "a time beyond the browser clock's range": lambda ev: s01_on(ev).update(raf_perf_ms=2e10),
            "a missing step": lambda ev: s01_on(ev).pop("step"),
            "a missing id": lambda ev: s01_on(ev).pop("id"),
            "a missing raf time of an on": lambda ev: s01_on(ev).pop("raf_perf_ms"),
            "a missing raf time of an off": lambda ev: s01_off(ev).pop("raf_perf_ms"),
            "a missing read time of a clock record": lambda ev: ev[0].pop("read_perf_ms"),
            "a missing wall reading of a clock record": lambda ev: ev[0].pop("read_wall_ns"),
            "a wall reading that is a number": lambda ev: ev[0].update(read_wall_ns=START),
            "a wall reading with a sign": lambda ev: ev[0].update(read_wall_ns="-5"),
            "a wall reading with letters": lambda ev: ev[0].update(read_wall_ns="12ab"),
            "a wall reading of 20 digits": lambda ev: ev[0].update(read_wall_ns="1" * 20),
            "a wall reading beyond 2^63": lambda ev: ev[0].update(read_wall_ns=str(2 ** 63)),
            "a frame number that is a float": lambda ev: s01_on(ev).update(frame_no=3.5),
            "a frame number that is negative": lambda ev: s01_on(ev).update(frame_no=-1),
            "an until that is unknown": lambda ev: s01_on(ev).update(until="forever"),
            "an action that is unknown": lambda ev: s01_off(ev).update(action="vanished"),
            "flags that are no list": lambda ev: s01_off(ev).update(flags="page_hidden"),
            "a video summary that is no object": lambda ev: s01_off(ev).update(video=5),
            "a video field that is text": lambda ev: s01_off(ev).update(video={"callbacks": "2"}),
            "an end with an unknown outcome": lambda ev: ev[-1].update(outcome="crashed"),
            "an end without an outcome": lambda ev: ev[-1].pop("outcome"),
            "two end records": lambda ev: ev.append({"type": "end", "outcome": "complete"}),
            "a third flash": lambda ev: ev.insert(0, O.r_on(40, "FLASH_START", "flash", 1, 1.0)),
            "a flash with an id that is no flash id": lambda ev: ev.insert(0, O.r_on(40, "S09", "flash", 1, 1.0)),
            "a flash id on a stimulus kind": lambda ev: ev.insert(0, O.r_on(40, "FLASH_START", "text", 1, 1.0)),
            "too many records": lambda ev: ev.extend([{"type": "gap"}] * S.MAX_EVENTS),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                self.assertEqual(code_of(S.validate_run, with_events(mutate)), "run_invalid")

    def test_nulls_are_allowed_where_the_presenter_writes_them(self):
        """key and end steps have no planned frames, a stopped step has no callback time, the wall reading can be null, the next callback can be missing."""
        run = hand_run()
        ev = run["events"]
        ev[0]["read_wall_ns"] = None
        ev[event_index(ev, "on", "S03")]["planned_frames"] = None
        ev[event_index(ev, "off", "S03")].update(raf_perf_ms=None, next_raf_perf_ms=None, dom_wall_ns=None, actual_duration_ms=None, planned_frames=None)
        clean = S.validate_run(run)
        self.assertIsNone(clean["events"][0]["read_wall_ns"])
        self.assertIsNone(clean["events"][event_index(clean["events"], "off", "S03")]["raf_perf_ms"])

    def test_the_real_records_of_the_presenters_scheduler_are_valid(self):
        for which in ("complete", "stopped"):
            clean = S.validate_run(golden_run(which))
            self.assertEqual(len(clean["events"]), len(json.loads(GOLDEN_COMPLETE if which == "complete" else GOLDEN_STOPPED)))
        full = S.validate_run(golden_run())
        off = full["events"][event_index(full["events"], "off", "S04")]
        self.assertEqual(off["video"]["missed_total"], 2)
        self.assertEqual(off["flags"], ["video_frames_missed"])
        self.assertEqual({e["type"] for e in full["events"]}, {"clock", "refresh", "on", "off", "video_gap", "end"})

    def test_an_unknown_flag_is_left_out_not_refused(self):
        run = hand_run()
        run["events"][event_index(run["events"], "off", "S02")]["flags"] = ["frame_gap_gt_1p5x", "a_flag_of_a_later_version", "page_hidden", "page_hidden"]
        self.assertEqual(S.validate_run(run)["events"][event_index(run["events"], "off", "S02")]["flags"], ["frame_gap_gt_1p5x", "page_hidden"])

    def test_browser_times_are_rounded_to_the_nanosecond_and_integers_stay_integers(self):
        run = hand_run()
        ev = run["events"]
        ev[event_index(ev, "on", "S01")]["raf_perf_ms"] = 5000.1234567891
        ev[event_index(ev, "off", "S01")]["raf_perf_ms"] = 6000
        clean = S.validate_run(run)
        self.assertEqual(clean["events"][event_index(ev, "on", "S01")]["raf_perf_ms"], 5000.123457)
        self.assertIsInstance(clean["events"][event_index(ev, "off", "S01")]["raf_perf_ms"], int)

    def test_parts_are_checked_one_by_one_and_an_off_may_come_in_a_later_part(self):
        events = hand_events()
        for cut in range(1, len(events)):
            first = S.validate_part({"n": 0, "events": events[:cut]})
            second = S.validate_part({"n": 1, "events": events[cut:]})
            self.assertEqual((first["n"], second["n"]), (0, 1))
            joined = S.validate_run({"header": hand_header(), "events": first["events"] + second["events"]})
            self.assertEqual(joined, S.validate_run(hand_run()), cut)
        for bad in ({"events": []}, {"n": -1, "events": []}, {"n": 1.5, "events": []}, {"n": 0}, {"n": 0, "events": "x"}, [], {"n": 0, "events": [{"type": "on"}]}):
            with self.subTest(bad):
                self.assertEqual(code_of(S.validate_part, bad), "run_invalid")

    def test_a_log_over_the_limit_is_refused(self):
        run = hand_run()
        with mock.patch.object(S, "MAX_LOG_BYTES", 100):
            self.assertEqual(code_of(S.validate_run, run), "run_invalid")
            self.assertIn("at most", message_of(S.validate_run, run))
        self.assertTrue(S.validate_run(run))

    def test_a_long_log_of_the_presenters_kind_stays_below_the_limit(self):
        """700 videos with every record the presenter writes (every flag, a video summary, the longest numbers ...) take about 820,000 bytes; the limit is 1,000,000. (The
        presenter itself refuses to start a study whose largest possible log would pass the limit.)"""
        items = [{"id": f"V{i:04d}", "kind": "video", "file": "clip.mp4"} for i in range(700)]
        study = {"title": "big", "items": items}
        big = 9999999999.999999
        wall = "9" + "0" * 18                                                           # 9e18, just below 2^63
        events = [O.r_clock(1.0, wall)]
        for i, item in enumerate(items):
            events.append(O.r_on(2 * i + 1, item["id"], "video", 999999999, big, dom=big, wall=wall, until="end"))
            events.append(O.r_off(2 * i + 1, item["id"], 999999999, big, dom=big, wall=wall, nxt=big, actual=999999999, dur=big, action="ended", flags=list(S.FLAG_CODES), max_gap_ms=big,
                                  hidden_ms=big, video={"callbacks": 999999999, "first_media_time_s": big, "last_media_time_s": big, "first_presented_frames": 999999999,
                                                        "last_presented_frames": 999999999, "missed_total": 999999999, "events_logged": 25, "events_dropped": 999999999,
                                                        "first_now_perf_ms": big, "first_presentation_perf_ms": big, "first_expected_display_perf_ms": big}))
        events.append({"type": "end", "outcome": "complete", "ended_perf_ms": big})
        clean = S.validate_run({"header": hand_header(study=study), "events": events})
        size = len(json.dumps(clean, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLess(size, S.MAX_LOG_BYTES)
        self.assertGreater(size, 700_000, "a long log; the limit of 1,000,000 is far enough away that a real run never reaches it")

    def test_run_clock_pairs_use_the_clock_records_and_the_reading_after_each_change(self):
        self.assertEqual(S.run_clock_pairs(hand_run()), [{"read_perf_ms": e["read_perf_ms"], "read_wall_ns": e["read_wall_ns"]} for e in clock_records()])
        chk_dom_pairs(S)
        run = golden_run()
        pairs = S.run_clock_pairs(run)
        # 3 clock records (one has no wall reading? no: all three have one) + the readings after the 12 changes of 6 steps
        self.assertEqual(len(pairs), 2 + 12)
        run["events"][0]["read_wall_ns"] = None
        self.assertEqual(len(S.run_clock_pairs(run)), 1 + 12)

    def test_run_meta(self):
        meta = S.run_meta(hand_run())
        # first stimulus on at 5000.0, the last callback of the last one (S04, no end logged) 9500.0: 4.5 s; first on the PC clock: START + 5.000 s + 1.001 s
        self.assertEqual(meta, {"label": "P07", "study_title": "T", "status": "complete", "n_items": 4, "n_shown": 4, "started_iso": "2023-11-14T22:13:26Z", "duration_s": 4.5,
                                "flags_count": 1, "flag_counts": {"frame_gap_gt_1p5x": 1}, "max_gap_ms": 41.5, "refresh_ms_est": 16.667, "notes": []})
        run = hand_run()
        run["events"][-1] = {"type": "end", "outcome": "stopped"}
        run["events"][event_index(run["events"], "off", "S02")]["flags"] = ["page_hidden", "decode_late"]
        meta = S.run_meta(run)
        self.assertEqual((meta["status"], meta["flags_count"], meta["flag_counts"]), ("aborted", 2, {"page_hidden": 1, "decode_late": 1}))
        self.assertEqual(meta["notes"], ["The run was stopped after 4 of 4 stimuli."])
        empty = S.run_meta({"header": hand_header(), "events": []})
        self.assertEqual((empty["n_shown"], empty["started_iso"], empty["duration_s"], empty["status"], empty["max_gap_ms"]), (0, None, None, "running", None))
        golden = S.run_meta(golden_run())
        self.assertEqual((golden["n_shown"], golden["flag_counts"], golden["started_iso"], golden["duration_s"], golden["notes"]),
                         (4, {"video_frames_missed": 1}, "2023-11-14T22:13:24Z", 0.5, []))

    def test_run_meta_says_when_the_order_is_not_the_one_the_seed_gives(self):
        study = hand_study(order="shuffle", seed=12345)
        order = [study["items"][i]["id"] for i in S.planned_order(study)]
        self.assertNotEqual(order, ["S01", "S02", "S03", "S04"])
        kinds = {item["id"]: item["kind"] for item in study["items"]}

        def run_in(ids, planned):
            events = clock_records()
            for k, sid in enumerate(ids):
                events += [O.r_on(2 * k + 3, sid, kinds[sid], k, 1000.0 + 100 * k, planned=6), O.r_off(2 * k + 3, sid, k + 1, 1050.0 + 100 * k, planned=3)]
            return {"header": hand_header(study=study, plan={"order_ids": planned, "stimuli": 4, "steps": 13}), "events": events}

        self.assertEqual(S.run_meta(run_in(order, order))["notes"], [])
        self.assertEqual(S.run_meta(run_in(order[:2], order))["notes"], [])                       # a run that stopped early shows a first part of the order
        both = ["S01", "S02", "S03", "S04"]
        self.assertEqual(S.run_meta(run_in(both, both))["notes"], ["The order planned by the presenter is not the order that the seed of the study gives.",
                                                                    "The stimuli were not shown in the order that the seed of the study gives."])
        self.assertEqual(S.run_meta(run_in(both, order))["notes"], ["The stimuli were not shown in the order that the seed of the study gives."])


# ---------------------------------------------------------------------------------------------------------------------------------
# clocks, anchors
# ---------------------------------------------------------------------------------------------------------------------------------
class Clocks(unittest.TestCase):
    def test_the_hand_computed_offset_and_spread(self):
        chk_clock_median(S)
        chk_clock_exact_ns(S)

    def test_a_step_of_the_pc_clock_is_a_step_above_five_milliseconds(self):
        def pairs(step_ns):
            return [{"read_perf_ms": 1000.0, "read_wall_ns": str(START + 2 * NS)}, {"read_perf_ms": 61000.5, "read_wall_ns": str(START + 62_000_500_000 + step_ns)}]
        self.assertFalse(S.clock_offset(pairs(5_000_000))["step"])
        self.assertTrue(S.clock_offset(pairs(5_000_001))["step"])
        self.assertTrue(S.clock_offset(pairs(-8_000_000))["step"])
        co = S.clock_offset(pairs(8_000_000))                          # offsets START+1.000 and START+1.008 s: median START+1.004, spread 8 ms
        self.assertEqual((co["offset_ns"], co["spread_ns"], co["min_ns"], co["max_ns"]), (START + 1_004_000_000, 8_000_000, START + 1_000_000_000, START + 1_008_000_000))

    def test_integer_nanoseconds_against_an_independent_computation_with_huge_and_odd_values(self):
        rng = random.Random(5)
        for _ in range(60):
            n = rng.randint(1, 9)
            perf, pairs, offsets = 0.0, [], []
            for _ in range(n):
                perf += rng.randint(1, 600_000) / 1000 + rng.randint(0, 999_999) / 1_000_000
                perf = float(round(perf, 6))
                wall = START + rng.randint(-5_000_000_000, 5_000_000_000) + round(Fraction(str(perf)) * 10 ** 6)
                pairs.append({"read_perf_ms": perf, "read_wall_ns": str(wall)})
                offsets.append(wall - round(Fraction(str(perf)) * 10 ** 6))
            ordered = sorted(offsets)
            want = ordered[len(ordered) // 2] if len(ordered) % 2 else math.floor(Fraction(ordered[len(ordered) // 2 - 1] + ordered[len(ordered) // 2], 2))
            co = S.clock_offset(pairs)
            self.assertEqual((co["offset_ns"], co["spread_ns"], co["n"]), (want, ordered[-1] - ordered[0], len(pairs)))
            self.assertIsInstance(co["offset_ns"], int)

    def test_there_is_no_floating_point_drift_after_a_long_time(self):
        # 100 hours of browser clock: 3.6e8 ms; a wall reading near 1.7e18 ns. A float would lose about 256 ns here.
        perf = 360_000_000.123457
        wall = START + 123_456_789_012_345
        co = S.clock_offset([{"read_perf_ms": perf, "read_wall_ns": str(wall)}])
        self.assertEqual(co["offset_ns"], wall - 360_000_000_123_457)

    def test_no_reading_gives_a_plain_refusal(self):
        self.assertEqual(code_of(S.clock_offset, []), "no_clock_pairs")
        run = hand_run()
        run["events"] = [e for e in run["events"] if e["type"] != "clock"]
        self.assertEqual(code_of(S.map_run, run, "wall_clock", start_ns=START, duration_ms=1000), "no_clock_pairs")
        self.assertEqual(code_of(S.signal_csv, run), "no_clock_pairs")
        for bad in ([{"read_perf_ms": 1.0}], [{"read_wall_ns": "5"}], [5], "x", [{"read_perf_ms": -1.0, "read_wall_ns": "5"}], [{"read_perf_ms": 1.0, "read_wall_ns": 5}]):
            with self.subTest(bad):
                self.assertEqual(code_of(S.clock_offset, bad), "run_invalid")

    def test_iso_text_against_the_independent_reading(self):
        rng = random.Random(8)
        for _ in range(200):
            ns = rng.randint(0, 4_000_000_000 * NS)
            for digits in (0, 3, 6, 9):
                self.assertEqual(S.iso_utc(ns, digits), O.iso_reference(ns, digits))
        chk_iso(S)


class Anchors(unittest.TestCase):
    def test_the_midpoint_of_the_frame_before_and_the_marked_frame(self):
        chk_anchor_midpoint(S)
        stamps = [0, 33.3, 66.7, 100.0]
        self.assertEqual(S.flash_anchor(stamps, 1), {"t_ms": 16.65, "interval_ms": 33.3, "frame": 1})            # (0 + 33.3) / 2
        self.assertEqual(S.flash_anchor(stamps, 3)["t_ms"], 83.35)                                                # (66.7 + 100.0) / 2
        self.assertEqual(S.flash_anchor([0, 33_300_000, 66_700_000], 2, unit="ns")["t_ms"], 50.0)
        self.assertEqual(S.flash_anchor([10, 20], 1), {"t_ms": 15.0, "interval_ms": 10.0, "frame": 1})

    def test_the_midpoint_equals_the_independent_reading_for_many_seeded_stamps(self):
        rng = random.Random(3)
        for _ in range(200):
            stamps, t = [], rng.randint(0, 5000) / 10
            for _ in range(rng.randint(2, 30)):
                stamps.append(round(t, 3))
                t += rng.randint(20, 50) + rng.randint(0, 999) / 1000
            k = rng.randint(1, len(stamps) - 1)
            self.assertEqual(S.flash_anchor(stamps, k)["t_ms"], float(O.midpoint_reference(stamps[k - 1], stamps[k])))

    def test_refusals(self):
        stamps = [0, 33.3, 66.7, 100.0]
        for args in ((stamps, 0), (stamps, 4), (stamps, -1), (stamps, 2.0), (stamps, True), ([5], 0), ([], 0), ("abc", 1), ([0, float("nan"), 2], 1), ([0, 10, 10], 2), ([0, 10, 5], 2)):
            with self.subTest(args):
                self.assertEqual(code_of(S.flash_anchor, *args), "anchor_invalid")
        self.assertEqual(code_of(S.flash_anchor, stamps, 1, unit="s"), "anchor_invalid")
        self.assertIn("first frame", message_of(S.flash_anchor, stamps, 0))

    def test_the_median_and_the_spread(self):
        chk_anchor_median_spread(S)
        self.assertEqual(S.combine_anchor_offsets([5]), {"median": 5.0, "spread": 0.0, "n": 1})
        self.assertEqual(S.combine_anchor_offsets([0.1, 0.2])["median"], 0.15)                     # a float sum would give 0.15000000000000002
        self.assertEqual(S.combine_anchor_offsets([-3, 4, 1])["median"], 1.0)
        self.assertEqual(S.combine_anchor_offsets([9.5, 9.5, 9.5, 9.5])["spread"], 0.0)
        for bad in ([], "abc", [1, "2"], [1, float("nan")], [True], None):
            with self.subTest(bad):
                self.assertEqual(code_of(S.combine_anchor_offsets, bad), "no_anchors")

    def test_median_against_the_independent_reading(self):
        rng = random.Random(21)
        for _ in range(200):
            values = [rng.randint(-5000, 5000) / 100 for _ in range(rng.randint(1, 9))]
            c = S.combine_anchor_offsets(values)
            self.assertEqual(c["median"], float(O.median_reference(values)))
            self.assertEqual(c["spread"], float(max(map(lambda v: Fraction(str(v)), values)) - min(map(lambda v: Fraction(str(v)), values))))

    def test_anchors_are_checked(self):
        self.assertEqual(S.validate_anchors(ANCHORS), [{"flash": "start", "t_ms": 2000.0, "interval_ms": 33.3, "frame": None}, {"flash": "end", "t_ms": 10304.0, "interval_ms": 33.4, "frame": None}])
        self.assertEqual(S.validate_anchors([]), [])
        for bad in ([{"flash": "middle", "t_ms": 1.0}], [{"flash": "start"}], [{"flash": "start", "t_ms": "1"}], [{"flash": "start", "t_ms": float("nan")}],
                    [{"flash": "start", "t_ms": 1e11}], [{"flash": "start", "t_ms": 1.0, "x": 1}], [{"flash": "start", "t_ms": 1.0}, {"flash": "start", "t_ms": 2.0}],
                    [{"flash": "start", "t_ms": 1.0, "interval_ms": -1}], [{"flash": "start", "t_ms": 1.0, "frame": 1.5}], ["start"], {"flash": "start"},
                    [{"flash": "start", "t_ms": 1.0}] * 3):
            with self.subTest(bad):
                self.assertEqual(code_of(S.validate_anchors, bad), "anchor_invalid")


# ---------------------------------------------------------------------------------------------------------------------------------
# mapping a run onto a recording
# ---------------------------------------------------------------------------------------------------------------------------------
class Mapping(unittest.TestCase):
    def test_the_wall_clock_basis_by_hand(self):
        m = S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)
        # recording ms = browser ms + 1001.0: S01 5000..6000 -> 6001..7001; S02 6500..7000 -> 7501..8001; S03 7500.5..9000.25 -> 8501.5..10001.25 (ends after 10000: out);
        # S04 has no end in the log
        self.assertEqual(m["basis"], "wall_clock")
        self.assertEqual(m["basis_text"], "PC clock assumed equal to the eye-tracker clock, not measured")
        self.assertEqual((m["offset_ms"], m["offset_ns"], m["spread_ms"], m["n_sources"], m["anchor_rule"]), (1001.0, 1_001_000_000, 4.0, 3, None))
        self.assertEqual([(s["position"], s["item_id"], s["kind"], s["label"], s["code"], s["t0_ms"], s["t1_ms"], s["planned_frames"], s["action"], s["flags"]) for s in m["stimuli"]],
                         [(0, "S01", "text", "S01 (text)", 1, 6001.0, 7001.0, 60, "timeout", []), (1, "S02", "colour", "S02 (colour)", 2, 7501.0, 8001.0, 30, "timeout", ["frame_gap_gt_1p5x"])])
        self.assertEqual((m["n_shown"], m["no_end"], m["outside"]), (4, 1, {"total": 1, "before": 0, "after": 0, "straddling": 1}))
        chk_map_outside(S)
        chk_map_boundary_start(S)
        chk_map_before(S)
        chk_no_end_dropped(S)
        chk_pairing_by_step(S)

    def test_a_run_that_lies_wholly_outside_says_so(self):
        m = S.map_run(hand_run(), "wall_clock", start_ns=START + 100 * NS, duration_ms=5000)           # the recording starts 100 s later: everything is before it
        self.assertEqual((m["stimuli"], m["outside"]["before"], m["no_end"], m["outside"]["total"]), ([], 3, 1, 3))
        self.assertIn("No stimulus of this run falls inside the recording.", m["notes"])

    def test_the_wall_clock_basis_gives_the_unmeasured_list_and_no_number(self):
        chk_wall_unmeasured(S)
        m = S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)
        self.assertEqual(S.check_uncertainty(m["uncertainty"], "wall_clock"), [])
        self.assertEqual(numbers_in(m["uncertainty"]), [])
        self.assertEqual(set(m["uncertainty"]), {"known", "unmeasured"})
        self.assertNotIn("uncertainty_ms", m)
        self.assertEqual([k for k in m if re.search(r"total|sum|error|bound|uncertain|accura", k)], ["uncertainty"])

    def test_the_pc_clock_is_read_in_whole_milliseconds_and_the_basis_says_so(self):
        notes = S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)["notes"]
        self.assertIn("The PC clock is read in whole milliseconds, so times on this basis are not finer than that.", notes)

    def test_a_clock_step_is_said_in_a_note_without_a_number_and_a_small_spread_is_not(self):
        run = hand_run()
        self.assertEqual([n for n in S.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)["notes"] if "stepped" in n], [])
        run["events"][-2]["read_wall_ns"] = str(START + 62_000_500_000 + 13_000_000)          # 13 ms against the other readings: offsets 1.000, 1.004, 1.013 s
        m = S.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)
        step = [n for n in m["notes"] if "stepped" in n]
        self.assertEqual(step, ["The PC clock stepped against the browser clock during the run; the clock records of the log show the step. This says nothing about the difference "
                                "to the eye-tracker clock, which is not measured."])
        # the wall_clock basis never states an error size: not 13 ms, not 'off by about that much', not one digit followed by ms in any note or in the unmeasured list
        for text in m["notes"] + m["uncertainty"]["unmeasured"]:
            self.assertNotRegex(text, r"\d\s*ms\b", text)
            self.assertNotIn("that much", text)
        self.assertEqual(m["uncertainty"]["known"], [])

    def test_the_flash_basis_with_the_median_and_with_the_nearest_anchor(self):
        chk_map_flash_median(S)
        chk_map_flash_nearest(S)
        m = S.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS)
        self.assertEqual((m["offset_ns"], m["n_sources"], m["anchor_rule"], m["no_end"], m["outside"]["total"]), (None, 2, "median", 1, 0))
        self.assertEqual(m["uncertainty"]["known"], [{"what": "the spread of the offsets that the flash anchors give", "ms": 4.0},
                                                     {"what": "the interval between the video frames at the marked frames (the flash happened somewhere between two frames)", "ms": 33.4}])
        self.assertEqual(S.check_uncertainty(m["uncertainty"], "flash_anchors"), [])
        n = S.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS, anchor_rule="nearest")
        self.assertEqual((n["offset_ms"], n["spread_ms"], n["anchor_rule"]), (502.0, 4.0, "nearest"))         # the report is the median in either rule

    def test_one_anchor_has_no_spread_and_says_so(self):
        m = S.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=[{"flash": "start", "t_ms": 2000.0}])
        self.assertEqual((m["offset_ms"], m["spread_ms"], m["basis_text"]), (500.0, None, "flash anchors, one anchor, spread not known"))
        self.assertEqual([s["t0_ms"] for s in m["stimuli"]], [5500.0, 7000.0, 8000.5])
        self.assertEqual(m["uncertainty"]["known"], [])
        self.assertTrue(any("second flash" in t for t in m["uncertainty"]["unmeasured"]))
        self.assertTrue(any("Only one flash anchor" in n for n in m["notes"]))
        self.assertEqual(S.check_uncertainty(m["uncertainty"], "flash_anchors"), [])
        only_end = S.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=[{"flash": "end", "t_ms": 10304.0, "interval_ms": 33.4}])
        self.assertEqual(only_end["offset_ms"], 504.0)
        self.assertEqual(only_end["uncertainty"]["known"], [{"what": "the interval between the video frames at the marked frames (the flash happened somewhere between two frames)", "ms": 33.4}])

    def test_the_flash_basis_needs_its_anchors_and_the_flashes_in_the_log(self):
        self.assertEqual(code_of(S.map_run, hand_run(), "flash_anchors", duration_ms=12000), "no_anchors")
        self.assertEqual(code_of(S.map_run, hand_run(), "flash_anchors", duration_ms=12000, anchors=[]), "no_anchors")
        no_end_flash = hand_run()
        no_end_flash["events"] = [e for e in no_end_flash["events"] if e.get("id") != "FLASH_END"]
        self.assertEqual(code_of(S.map_run, no_end_flash, "flash_anchors", duration_ms=12000, anchors=ANCHORS), "anchor_invalid")
        no_flash = hand_run()
        no_flash["events"] = [e for e in no_flash["events"] if e.get("kind") != "flash" and not str(e.get("id", "")).startswith("FLASH")]
        self.assertEqual(code_of(S.map_run, no_flash, "flash_anchors", duration_ms=12000, anchors=ANCHORS[:1]), "anchor_invalid")
        self.assertEqual(code_of(S.map_run, hand_run(), "flash_anchors", duration_ms=12000, anchors=[{"flash": "start"}]), "anchor_invalid")

    def test_refusals_of_the_call(self):
        run = hand_run()
        self.assertEqual(code_of(S.map_run, run, "gaze", start_ns=START, duration_ms=1000), "basis_invalid")
        self.assertEqual(code_of(S.map_run, run, "flash", duration_ms=1000, anchors=ANCHORS), "basis_invalid")
        self.assertEqual(code_of(S.map_run, run, "wall_clock", start_ns=START, duration_ms=1000, anchor_rule="mean"), "basis_invalid")
        for kw in ({"duration_ms": 0}, {"duration_ms": -5}, {"duration_ms": float("nan")}, {"duration_ms": None}, {"duration_ms": "1000"}, {"duration_ms": 2e10},
                   {"duration_ms": 1000, "start_ns": None}, {"duration_ms": 1000, "start_ns": "1700000000000000000"}, {"duration_ms": 1000, "start_ns": -1},
                   {"duration_ms": 1000, "start_ns": 2 ** 63}, {"duration_ms": 1000, "start_ns": True}):
            with self.subTest(kw):
                self.assertEqual(code_of(S.map_run, run, "wall_clock", **dict({"start_ns": START}, **kw)), "recording_invalid")
        self.assertEqual(code_of(S.map_run, dict(run, header=hand_header(format=9)), "wall_clock", start_ns=START, duration_ms=1000), "run_invalid")

    def test_the_input_is_not_changed_and_the_answer_is_repeatable(self):
        run = hand_run()
        before = copy.deepcopy(run)
        a = S.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)
        b = S.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)
        self.assertEqual(run, before)
        self.assertEqual(a, b)
        json.dumps(a, allow_nan=False)                                                              # JSON-safe: no Fraction, no NaN

    def test_the_wall_clock_mapping_against_an_independent_exact_computation(self):
        rng = random.Random(11)
        for _ in range(40):
            offset = rng.randint(0, 3 * NS)
            perf = sorted(round(rng.randint(1000, 900_000) + rng.randint(0, 999_999) / 1_000_000, 6) for _ in range(2))
            clocks = [O.r_clock(1000.0 + 1000 * k, str(START + offset + round(Fraction(str(1000.0 + 1000 * k)) * 10 ** 6))) for k in range(3)]
            run = hand_run()
            run["events"] = clocks + [O.r_on(3, "S01", "text", 1, perf[0], planned=1), O.r_off(3, "S01", 2, perf[1], planned=1)]
            m = S.map_run(run, "wall_clock", start_ns=START, duration_ms=2_000_000)
            want = [float(round(Fraction(round(Fraction(str(p)) * 10 ** 6) + offset, 10 ** 6), 3)) for p in perf]
            self.assertEqual([m["stimuli"][0]["t0_ms"], m["stimuli"][0]["t1_ms"]], want, (offset, perf))


# ---------------------------------------------------------------------------------------------------------------------------------
# the records of the presenter's own scheduler
# ---------------------------------------------------------------------------------------------------------------------------------
class PinnedRecordsOfThePresenter(unittest.TestCase):
    """GOLDEN_COMPLETE and GOLDEN_STOPPED are what stimulus_core.js wrote for a 4-stimulus study under a scripted 60 Hz frame source (copied here, under node, when this was
    written). The expectations are worked out by hand from the numbers in them."""

    def test_the_wall_offset_is_the_median_of_the_clock_records_and_the_readings_after_each_change(self):
        run = golden_run()
        want = sorted(int(e["read_wall_ns"]) - round(Fraction(str(e["read_perf_ms"])) * 10 ** 6) for e in run["events"] if e["type"] == "clock") \
            + sorted(int(e["dom_wall_ns"]) - round(Fraction(str(e["dom_perf_ms"])) * 10 ** 6) for e in run["events"] if e["type"] in ("on", "off"))
        want.sort()
        self.assertEqual(len(want), 14)
        median = math.floor(Fraction(want[6] + want[7], 2))                                    # an even count
        m = S.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)
        self.assertEqual(m["offset_ns"], median - START)
        self.assertEqual(m["n_sources"], 14)
        # the PC clock is read in whole milliseconds: every offset is START minus the part of a millisecond that was cut off (0.123 to 0.790 ms), so the median is below START
        self.assertTrue(-1_000_000 < m["offset_ns"] <= 0, m["offset_ns"])

    def test_the_flash_basis_by_hand(self):
        # the start flash went on in the callback at 3016.667, the end flash at 5700.0; the person marks flashes at 3050.0 and 5730.0 in the recording:
        # offsets 33.333 and 30.0, median 31.6665, spread 3.333
        m = S.map_run(golden_run(), "flash_anchors", duration_ms=10000, anchors=[{"flash": "start", "t_ms": 3050.0, "interval_ms": 33.3}, {"flash": "end", "t_ms": 5730.0, "interval_ms": 33.3}])
        self.assertEqual((m["offset_ms"], m["spread_ms"], m["basis_text"]), (31.6665, 3.333, "flash anchors, spread 3.3 ms"))
        self.assertEqual([(s["item_id"], s["t0_ms"], s["t1_ms"], s["action"], s["planned_frames"]) for s in m["stimuli"]],
                         [("S01", 4115.0, 4215.0, "timeout", 6), ("S02", 4315.0, 4365.0, "timeout", 3), ("S03", 4365.0, 4448.334, "advance", None),
                          ("S04", 4548.334, 4631.666, "ended", None)])                 # e.g. 4083.333 + 31.6665 = 4114.9995, which rounds (half to even) to 4115.0
        self.assertEqual(m["stimuli"][3]["flags"], ["video_frames_missed"])
        self.assertEqual((m["no_end"], m["outside"]["total"], m["n_shown"]), (0, 0, 4))

    def test_a_stimulus_with_no_callback_at_its_end_ends_at_the_reading_after_the_change(self):
        chk_stopped_end(S)
        run = golden_run("stopped")
        m = S.map_run(run, "flash_anchors", duration_ms=10000, anchors=[{"flash": "start", "t_ms": 3050.0}])
        self.assertEqual([s["item_id"] for s in m["stimuli"]], ["S01", "S02", "S03", "S04"])
        items = S.annotation_items(m, RID)
        self.assertTrue(items[-1]["note"].endswith("The run was stopped while this stimulus was on."))
        self.assertNotIn("The run was stopped", items[0]["note"])
        meta = S.run_meta(run)
        self.assertEqual((meta["status"], meta["n_shown"], meta["notes"]), ("aborted", 4, ["The run was stopped after 4 of 4 stimuli."]))

    def test_the_csv_of_the_real_records(self):
        rows = rows_of(S.log_csv(golden_run()))
        self.assertEqual(rows[0], list(S.LOG_CSV_HEADER))
        self.assertEqual([r[2] for r in rows[1:]], ["FLASH_START", "S01", "S02", "S03", "S04", "FLASH_END"])
        self.assertEqual([r[0] for r in rows[1:]], ["", "0", "1", "2", "3", ""])
        s04 = rows[5]
        self.assertEqual((s04[3], s04[5], s04[6], s04[9], s04[11], s04[13], s04[16], s04[18], s04[19], s04[22]),
                         ("video", "4", "", "4516.667", "2023-11-14T22:13:24.516Z", "4600", "83.333", "ended", "video_frames_missed", "2"))
        signal = signals.parse_signals(S.signal_csv(golden_run()), "UTC", name="x.csv")
        self.assertEqual(signal.notes, [])
        self.assertEqual([int(v) for v in signal[0].v], [0, 1, 1, 0, 0, 2, 2, 3, 3, 0, 0, 4, 4, 0])


# ---------------------------------------------------------------------------------------------------------------------------------
# the presenter's page: what it sends, read as text (no node needed)
# ---------------------------------------------------------------------------------------------------------------------------------
@unittest.skipUnless(PRESENTER_PAGE.is_file(), "the presenter's page is not in this tree")
class PresenterPageSource(unittest.TestCase):
    """The header that present.js sends to start a run and the display facts in it, read as text. A key renamed there would make the server refuse the log in the middle of a
    run, where nothing else would notice: these keys must be those of validate_header."""

    def function_body(self, text, start):
        body = text[text.index(start):]
        return body[:body.index("\n}\n")]

    def test_the_display_facts_it_sends_are_the_ones_the_tables_name(self):
        text = PRESENTER_PAGE.read_text(encoding="utf-8")
        keys = set(re.findall(r"\b([a-z_]+):", self.function_body(text, "function displayFacts")))
        self.assertEqual(keys, set(S.DISPLAY_SPEC), "a display fact that the presenter sends and this module does not know, or the other way round")
        self.assertLessEqual({k for k, (_, required) in S.DISPLAY_SPEC.items() if required}, keys)

    def test_the_header_it_sends_has_the_keys_validate_header_reads(self):
        text = PRESENTER_PAGE.read_text(encoding="utf-8")
        start = text.index("r.header = {")
        header = text[start:text.index("};", start)]
        keys = set(re.findall(r"\b([a-z_]+):", header))
        self.assertLessEqual({"format", "wording", "study", "plan", "display", "label", "time_origin_wall_ns", "started_perf_ms", "order_ids"} | set(S.PLAN_SPEC), keys)
        sent = {"format", "wording", "study", "plan", "display", "label", "time_origin_wall_ns", "started_perf_ms"}
        self.assertEqual(S.validate_header(hand_header())["format"], 1)
        self.assertEqual(set(S.validate_header(hand_header())) - {"format"}, sent - {"format"})
        for needed in ("study", "display"):
            self.assertIn(needed, keys)

    def test_the_routes_it_calls_are_the_ones_the_contract_names(self):
        text = PRESENTER_PAGE.read_text(encoding="utf-8")
        for call in ('postJson("api/stimulus/runs"', "`api/stimulus/runs/${r.id}/parts/${part.n}`", "`api/stimulus/runs/${r.id}/finish`"):
            self.assertIn(call, text)
        self.assertIn('{"n":${nextN},"events":[', PRESENTER_CORE.read_text(encoding="utf-8"))               # the part: {n, events}


# ---------------------------------------------------------------------------------------------------------------------------------
# the presenter's own code, run under node (skipped when node is not installed)
# ---------------------------------------------------------------------------------------------------------------------------------
@unittest.skipUnless(NODE and PRESENTER_CORE.is_file(), "node is not installed, or the presenter's source is not in this tree")
class RealPresenter(unittest.TestCase):
    """Runs gazewake/web/stimulus/stimulus_core.js itself (copied to a temporary folder as a .mjs file) through tests/stimulus_wire_driver.mjs and feeds what it writes to the
    functions of this module. If the presenter's field names, rules or shuffle change, this is the test that fails; fix the tables RECORD_SPEC, DISPLAY_SPEC (stimulus.py) and
    the pinned values above, then run it again."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gw_wire_"))
        shutil.copy(PRESENTER_CORE, cls.tmp / "core.mjs")
        shutil.copy(ROOT / "tests" / "stimulus_wire_driver.mjs", cls.tmp / "driver.mjs")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def node(self, spec):
        done = subprocess.run([NODE, str(self.tmp / "driver.mjs"), str(self.tmp / "core.mjs")], input=json.dumps(spec), capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        return json.loads(done.stdout)

    def test_studies_are_accepted_and_cleaned_as_the_presenter_does(self):
        corpus = O.study_corpus()
        answers = self.node({"mode": "validate", "studies": corpus})
        for i, (study, answer) in enumerate(zip(corpus, answers)):
            try:
                clean = S.validate_study(study)
            except S.StimulusError:
                clean = None
            self.assertEqual(clean is not None, answer["ok"], f"study {i}: the presenter says {answer['ok']}")
            if clean is not None:
                self.assertEqual(clean, answer["study"], f"study {i}")

    def test_the_shuffle_and_the_order_are_the_presenters(self):
        rng = random.Random(20260101)
        cases = [[0, 0], [1, 5], [3, 0], [10, 12345], [1000, 4294967295]] + [[rng.randint(0, 1000), rng.randint(0, 2 ** 32 - 1)] for _ in range(100)]
        self.assertEqual(self.node({"mode": "shuffle", "cases": cases}), [S.shuffle_indices(n, seed) for n, seed in cases])
        studies = []
        for _ in range(40):
            groups = [rng.choice(["", "a", "b", "c"]) for _ in range(rng.randint(1, 30))]
            for order in S.ORDERS:
                studies.append(colour_study(groups, order, rng.randint(0, 2 ** 32 - 1)))
        theirs = self.node({"mode": "order", "cases": [{"study": s} for s in studies]})
        self.assertEqual(theirs, [[s["items"][i]["id"] for i in S.planned_order(s)] for s in studies])

    def run_presenter(self, **spec):
        study = {"version": 1, "title": "Live", "order": "shuffle", "seed": 99, "blank_ms": 100, "flash": True, "items": [
            {"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 100, "group": "a"}, {"id": "S02", "kind": "colour", "colour": "#FF0000", "duration_ms": 50, "interval_ms": 0},
            {"id": "S03", "kind": "image", "file": "a.png", "until": "key"}, {"id": "S04", "kind": "video", "file": "c.mp4"}, {"id": "S05", "kind": "text", "text": "x", "duration_ms": 16}]}
        answer = self.node(dict({"mode": "run", "study": study}, **spec))
        self.assertTrue(answer["ok"], answer)
        header = hand_header(study=answer["study"], plan=answer["plan"])
        return {"header": header, "events": answer["records"]}, answer

    def test_what_the_scheduler_writes_is_read_whole_and_maps_without_a_refusal(self):
        run, answer = self.run_presenter()
        clean = S.validate_run(run)
        self.assertEqual(clean["status"], "complete")
        self.assertEqual(len(clean["events"]), len(answer["records"]), "every record the scheduler wrote is known to this module")
        self.assertEqual({e["type"] for e in answer["records"]} - set(S.RECORD_SPEC), set(), "a kind of record this module does not know")
        meta = S.run_meta(run)
        self.assertEqual((meta["n_shown"], meta["notes"]), (5, []), meta)               # the order shown is the order planned by the presenter AND the one the seed gives here
        m = S.map_run(run, "wall_clock", start_ns=START, duration_ms=60_000)
        self.assertEqual((m["n_shown"], len(m["stimuli"]), m["no_end"], m["outside"]["total"]), (5, 5, 0, 0))
        flash = S.map_run(run, "flash_anchors", duration_ms=60_000, anchors=[{"flash": "start", "t_ms": 3000.0}, {"flash": "end", "t_ms": 9000.0}])
        self.assertEqual(len(flash["stimuli"]), 5)
        self.assertEqual(len(S.annotation_items(flash, RID)), 5)
        self.assertEqual(len(rows_of(S.log_csv(run))), 1 + 7)                          # five stimuli and two flashes
        self.assertEqual(signals.parse_signals(S.signal_csv(run), "UTC", name="x.csv").notes, [])
        self.assertEqual(S.validate_run(run), clean)

    def test_a_run_that_is_stopped_is_read_as_one(self):
        run, _ = self.run_presenter(stop_after_frames=230)
        clean = S.validate_run(run)
        self.assertEqual(clean["status"], "aborted")
        m = S.map_run(run, "flash_anchors", duration_ms=60_000, anchors=[{"flash": "start", "t_ms": 3000.0}])
        self.assertGreaterEqual(m["n_shown"], 1)
        self.assertTrue(all(s["t1_ms"] >= s["t0_ms"] for s in m["stimuli"]))

    def test_the_numbered_parts_and_the_copy_text_of_the_presenters_log_keeper_are_read_whole(self):
        """The presenter's own log keeper cuts the records into numbered parts ({n, events}, an "off" can land in a later part than its "on") and writes the text of 'Save a copy'
        ({header, events}). Every part must pass validate_part, the parts together must be the log, and the copy must be the log."""
        run = golden_run()
        whole = S.validate_run(run)
        records = run["events"]
        for part_bytes, cut_after in ((250, "none"), (700, "on"), (200_000, "on"), (200_000, "none")):
            answer = self.node({"mode": "keeper", "records": records, "header": run["header"], "part_max_bytes": part_bytes, "cut_after": cut_after})
            parts = [json.loads(text) for text in answer["parts"]]
            self.assertEqual([p["n"] for p in parts], list(range(len(parts))))
            self.assertEqual(set(parts[0]), {"n", "events"})
            cleaned = [S.validate_part(p) for p in parts]
            self.assertEqual(sum(len(p["events"]) for p in cleaned), len(records))
            joined = S.validate_run({"header": run["header"], "events": [e for p in cleaned for e in p["events"]]})
            self.assertEqual(joined, whole, (part_bytes, cut_after))
            self.assertEqual(S.validate_run(json.loads(answer["copy"])), whole)
            if cut_after == "on":
                part_of = {}
                for p in cleaned:
                    for e in p["events"]:
                        if e["type"] in ("on", "off"):
                            part_of[(e["type"], e["step"])] = p["n"]
                self.assertTrue(any(part_of[("on", step)] != part_of[("off", step)] for (kind, step) in part_of if kind == "on" and ("off", step) in part_of),
                                "a part boundary between an on and its off")
            if part_bytes < 100_000 or cut_after == "on":
                self.assertGreater(len(parts), 1, (part_bytes, cut_after))
            else:
                self.assertEqual(len(parts), 1)

    def test_the_shape_of_the_records_is_the_one_pinned_here(self):
        """Every field of every record that the scheduler writes is named in RECORD_SPEC (or is an object the module summarises): a renamed or a new field shows here."""
        run, answer = self.run_presenter()
        for record in answer["records"]:
            spec = S.RECORD_SPEC[record["type"]]
            self.assertEqual(set(record) - set(spec) - {"type", "summary"}, set(), record["type"])


# ---------------------------------------------------------------------------------------------------------------------------------
# simulated clocks
# ---------------------------------------------------------------------------------------------------------------------------------
class SimulatedClocks(unittest.TestCase):
    """A PC whose wall clock is 37.5 ms ahead of the eye tracker's and whose browser clock runs fast by 10 ppm, a presenter whose callbacks fall on a 60 Hz grid, a scene
    camera that stamps frames on a grid of its own. The module never sees the true times; the oracle does."""

    def anchors_for(self, sim, names):
        """What the person's marks give: the first bright frame of each flash, through flash_anchor (with the whole list of stamps when the camera is slow enough to have one)."""
        out = []
        for w in names:
            j = O.marked_frame(sim, w)
            if sim.frames_ms is not None:
                a = S.flash_anchor(sim.frames_ms, j)
            else:
                a = S.flash_anchor([O.stamp(sim, j - 1), O.stamp(sim, j)], 1)
            out.append({"flash": w, "t_ms": a["t_ms"], "interval_ms": a["interval_ms"], "frame": j})
        return out

    def errors(self, sim, m):
        """For each mapped stimulus: (error of its start in ms, true time of its start, error of its end)."""
        out = []
        for s in m["stimuli"]:
            on, off = sim.truth["events"][s["position"]]
            out.append((s["t0_ms"] - float(on), float(on), s["t1_ms"] - float(off)))
        return out

    def test_the_simulation_is_what_it_claims_to_be(self):
        sim = O.simulate()
        run = S.validate_run(sim.run)
        self.assertEqual(len([e for e in run["events"] if e["type"] == "on" and e["kind"] != "flash"]), 31)
        self.assertGreaterEqual(len([e for e in run["events"] if e["type"] == "clock"]), 30)
        d = float(sim.d)
        self.assertAlmostEqual(d, 1e-5, places=12)
        # the browser clock gains about 18 ms over about 1,800 s
        span = float(sim.truth["flash"]["end"] - sim.truth["flash"]["start"])
        flashes = {e["id"]: e["raf_perf_ms"] for e in run["events"] if e["type"] == "on" and e["kind"] == "flash"}
        self.assertAlmostEqual(flashes["FLASH_END"] - flashes["FLASH_START"] - span, d * span, places=3)
        self.assertGreater(span, 1_790_000)
        self.assertLess(span, 1_820_000)

    def test_one_anchor_recovers_every_time_within_the_noise_plus_drift_times_the_distance(self):
        for hz in (30.0, 1000.0):                                            # the camera's frame rate; the noise of an anchor is at most half a frame
            sim = O.simulate(scene_interval_ms=Fraction(1000) / Fraction(str(hz)))
            anchor = self.anchors_for(sim, ["start"])
            m = S.map_run(sim.run, "flash_anchors", duration_ms=sim.duration_ms, anchors=anchor)
            noise = float(sim.interval_ms) / 2
            d = float(sim.d)
            tau_a = float(sim.truth["flash"]["start"])
            worst = 0.0
            for err, tau, _ in self.errors(sim, m):
                bound = noise + d * abs(tau - tau_a) + 2e-3                   # the nearest (and only) anchor is the start flash
                self.assertLessEqual(abs(err), bound, (hz, tau))
                worst = max(worst, abs(err))
            self.assertEqual(len(m["stimuli"]), 31)
            if hz == 1000.0:
                # with a fine camera the drift is what is left: the last stimulus is about 1,800 s from the anchor, 18 ms of drift
                self.assertGreater(worst, 16.0)
                self.assertLess(worst, 19.0)

    def test_two_anchors_with_the_nearest_rule_stay_within_drift_times_the_distance_from_the_nearest_anchor(self):
        for hz in (30.0, 1000.0):
            sim = O.simulate(scene_interval_ms=Fraction(1000) / Fraction(str(hz)))
            anchors = self.anchors_for(sim, ["start", "end"])
            m = S.map_run(sim.run, "flash_anchors", duration_ms=sim.duration_ms, anchors=anchors, anchor_rule="nearest")
            noise = float(sim.interval_ms) / 2
            d = float(sim.d)
            taus = [float(sim.truth["flash"]["start"]), float(sim.truth["flash"]["end"])]
            worst, bounds = 0.0, []
            for err, tau, _ in self.errors(sim, m):
                nearest = min(abs(tau - t) for t in taus)
                bounds.append(noise + d * nearest + 2e-3)
                self.assertLessEqual(abs(err), bounds[-1], (hz, tau))
                worst = max(worst, abs(err))
            if hz == 1000.0:
                self.assertLessEqual(worst, max(bounds))
                self.assertGreater(worst, 8.0)                                  # halfway between the two anchors (about 900 s): about 9 ms of drift is what is left

    def test_two_anchors_with_the_median_rule_are_off_by_drift_times_the_distance_from_the_middle_and_the_tolerance_is_not_tighter(self):
        sim = O.simulate(scene_interval_ms=Fraction(1000, 1000))              # a 1 kHz camera: the anchors are good to half a millisecond
        anchors = self.anchors_for(sim, ["start", "end"])
        m = S.map_run(sim.run, "flash_anchors", duration_ms=sim.duration_ms, anchors=anchors)
        d, noise = float(sim.d), float(sim.interval_ms) / 2
        a, b = float(sim.truth["flash"]["start"]), float(sim.truth["flash"]["end"])
        middle = (a + b) / 2
        errs = self.errors(sim, m)
        for err, tau, _ in errs:
            self.assertLessEqual(abs(err), noise + d * abs(tau - middle) + 2e-3, tau)        # the bound that the median rule really keeps
        first_err, first_tau, _ = errs[0]
        nearest_bound = noise + d * min(abs(first_tau - a), abs(first_tau - b)) + 2e-3
        self.assertGreater(abs(first_err), 5 * nearest_bound, "at the first stimulus the median is off by about 9 ms, far beyond drift times the distance to the nearest anchor: "
                           "that tolerance belongs to the nearest rule, and this case fails if it is asserted for the median")
        self.assertGreater(abs(first_err), 8.0)
        self.assertLess(abs(first_err), 10.0)

    def test_the_spread_shows_the_drift(self):
        sim = O.simulate(scene_interval_ms=Fraction(1000, 1000))
        anchors = self.anchors_for(sim, ["start", "end"])
        m = S.map_run(sim.run, "flash_anchors", duration_ms=sim.duration_ms, anchors=anchors)
        span = float(sim.truth["flash"]["end"] - sim.truth["flash"]["start"])
        self.assertLessEqual(abs(m["spread_ms"] - float(sim.d) * span), float(sim.interval_ms) + 2e-3)         # two anchors, each good to half a frame
        self.assertGreater(m["spread_ms"], 16.5)
        self.assertEqual(m["basis_text"], f"flash anchors, spread {m['spread_ms']:.1f} ms")

    def test_the_flash_basis_removes_the_pc_clock_error_that_the_wall_clock_basis_cannot_see(self):
        sim = O.simulate(scene_interval_ms=Fraction(1000, 1000))
        wall = S.map_run(sim.run, "wall_clock", start_ns=sim.start_ns, duration_ms=sim.duration_ms)
        d = float(sim.d)
        # the wall clock basis takes the PC clock for the eye tracker's: every time is 37.5 ms off, plus the drift of the browser clock against the wall clock since the
        # moment of the median clock reading (the offsets fall steadily with time, so the median belongs to the reading in the middle of the run)
        taus = sorted(float(t) for t in sim.pair_taus)
        n = len(taus)
        middle = taus[n // 2] if n % 2 else (taus[n // 2 - 1] + taus[n // 2]) / 2
        for err, tau, _ in self.errors(sim, wall):
            self.assertAlmostEqual(err, 37.5 + d * (tau - middle), delta=2e-3)
        self.assertEqual(wall["uncertainty"]["known"], [])
        anchors = self.anchors_for(sim, ["start", "end"])
        flash = S.map_run(sim.run, "flash_anchors", duration_ms=sim.duration_ms, anchors=anchors, anchor_rule="nearest")
        taus_flash = [float(sim.truth["flash"]["start"]), float(sim.truth["flash"]["end"])]
        for w, f in zip(wall["stimuli"], flash["stimuli"]):
            on = float(sim.truth["events"][w["position"]][0])
            wall_err, flash_err = abs(w["t0_ms"] - on), abs(f["t0_ms"] - on)
            self.assertGreater(wall_err, 20.0)                                                       # the unmeasured 37.5 ms, less or more with the drift
            self.assertLessEqual(flash_err, 0.5 + d * min(abs(on - t) for t in taus_flash) + 2e-3)      # the anchors measured it
            self.assertLess(flash_err, wall_err - 15.0)
        # the clock readings themselves show the drift between the browser clock and the wall clock: the spread is the drift over the span of the readings
        self.assertAlmostEqual(wall["spread_ms"], d * (taus[-1] - taus[0]), delta=0.01)

    def test_a_hand_computed_drift_case(self):
        """10 ppm for 1,800 s is 18 ms: the offset of the start flash and of the end flash differ by exactly that when the camera is exact."""
        run = hand_run()
        run["events"][event_index(run["events"], "on", "FLASH_END")]["raf_perf_ms"] = 1_801_500.0 + 18.0         # the browser clock reads 18 ms more after 1,800 s (start flash at 1500.0)
        run["events"][event_index(run["events"], "off", "FLASH_END")]["raf_perf_ms"] = 1_801_600.0
        m = S.map_run(run, "flash_anchors", duration_ms=2_000_000, anchors=[{"flash": "start", "t_ms": 2000.0}, {"flash": "end", "t_ms": 1_802_000.0}])
        # offsets: start 2000 - 1500 = 500.0; end 1,802,000 - 1,801,518 = 482.0 -> median 491.0, spread 18.0
        self.assertEqual((m["offset_ms"], m["spread_ms"]), (491.0, 18.0))


# ---------------------------------------------------------------------------------------------------------------------------------
# the uncertainty validator
# ---------------------------------------------------------------------------------------------------------------------------------
class Uncertainty(unittest.TestCase):
    GOOD = {"known": [{"what": "the spread of the anchors", "ms": 4.0}, {"what": "the frame interval", "ms": 33.4}], "unmeasured": ["the screen delay (not measured)"]}

    def test_the_block_that_the_module_builds_is_accepted_and_so_is_an_empty_known_list(self):
        self.assertEqual(S.check_uncertainty(self.GOOD), [])
        self.assertEqual(S.check_uncertainty({"known": [], "unmeasured": ["the screen delay (not measured)"]}), [])
        chk_summed_uncertainty(S)

    def test_every_way_of_smuggling_a_summed_number_is_refused(self):
        good = copy.deepcopy(self.GOOD)
        cases = {
            "a field for the total": dict(good, total_ms=37.4),
            "a field called sum": dict(good, sum=37.4),
            "a field called combined": dict(good, combined_ms=37.4),
            "a field called overall": dict(good, overall=37.4),
            "a field called plus_minus": dict(good, plus_minus=5),
            "a field called margin": dict(good, margin_ms=5),
            "a field called uncertainty_ms": dict(good, uncertainty_ms=5),
            "a field called error_bound": dict(good, error_bound=5),
            "a plain number instead of the block": 37.4,
            "a list instead of the block": [4.0, 33.4],
            "a number as the known list": {"known": 37.4, "unmeasured": ["x (not measured)"]},
            "a part with a third field": dict(good, known=[{"what": "a", "ms": 1.0, "total": 5.0}]),
            "a part without ms": dict(good, known=[{"what": "a"}]),
            "a part that is a number": dict(good, known=[4.0]),
            "a part named total": dict(good, known=[{"what": "the total of the parts", "ms": 5.0}]),
            "a part named sum": dict(good, known=[{"what": "sum", "ms": 5.0}]),
            "a part named combined": dict(good, known=[{"what": "all parts combined", "ms": 5.0}]),
            "a part named overall": dict(good, known=[{"what": "the overall uncertainty", "ms": 5.0}]),
            "a part named altogether": dict(good, known=[{"what": "altogether", "ms": 5.0}]),
            "a part named in all": dict(good, known=[{"what": "in all", "ms": 5.0}]),
            "a part with plus or minus": dict(good, known=[{"what": "plus or minus", "ms": 5.0}]),
            "a part with the plus-minus sign": dict(good, known=[{"what": "\u00b1 the frame interval", "ms": 5.0}]),
            "a part that is the sum of the others": dict(good, known=[{"what": "a", "ms": 1.5}, {"what": "b", "ms": 2.5}, {"what": "c", "ms": 4.0}]),
            "a part that is the sum, listed first": dict(good, known=[{"what": "c", "ms": 4.0}, {"what": "a", "ms": 1.5}, {"what": "b", "ms": 2.5}]),
            "a negative part": dict(good, known=[{"what": "a", "ms": -1.0}]),
            "a part that is not finite": dict(good, known=[{"what": "a", "ms": float("nan")}]),
            "a part that is infinite": dict(good, known=[{"what": "a", "ms": float("inf")}]),
            "a part that is text": dict(good, known=[{"what": "a", "ms": "4"}]),
            "a part that is a bool": dict(good, known=[{"what": "a", "ms": True}]),
            "an empty part name": dict(good, known=[{"what": "", "ms": 1.0}]),
            "a number among the unmeasured": dict(good, unmeasured=["the screen delay (about 20 ms)"]),
            "a number as an unmeasured part": dict(good, unmeasured=[20]),
            "a dict as an unmeasured part": dict(good, unmeasured=[{"what": "x", "ms": 20}]),
            "unmeasured parts that name a total": dict(good, unmeasured=["the total of the rest (not measured)"]),
            "no unmeasured parts": dict(good, unmeasured=[]),
            "unmeasured is a number": dict(good, unmeasured=5),
            "an unmeasured part that is empty": dict(good, unmeasured=[" "]),
            "a field that is not allowed": dict(good, note="x"),
            "known missing": {"unmeasured": ["x (not measured)"]},
            "unmeasured missing": {"known": []},
        }
        for label, block in cases.items():
            with self.subTest(label):
                self.assertTrue(S.check_uncertainty(block), "a summed or malformed uncertainty must be refused")

    def test_the_sum_rule_needs_two_other_parts_and_does_not_refuse_equal_parts(self):
        two_equal = {"known": [{"what": "a", "ms": 2.0}, {"what": "b", "ms": 2.0}], "unmeasured": ["x (not measured)"]}
        self.assertEqual(S.check_uncertainty(two_equal), [])
        zeros = {"known": [{"what": "a", "ms": 0.0}, {"what": "b", "ms": 0.0}, {"what": "c", "ms": 0.0}], "unmeasured": ["x (not measured)"]}
        self.assertEqual(S.check_uncertainty(zeros), [])

    def test_the_wall_clock_basis_has_no_number_and_names_the_eye_tracker_clock(self):
        wall = {"known": [], "unmeasured": [S.TRACKER_CLOCK_UNMEASURED, S.SCREEN_DELAY_UNMEASURED]}
        self.assertEqual(S.check_uncertainty(wall, "wall_clock"), [])
        self.assertTrue(S.check_uncertainty(self.GOOD, "wall_clock"), "a number for the wall clock basis")
        self.assertTrue(S.check_uncertainty({"known": [], "unmeasured": [S.SCREEN_DELAY_UNMEASURED]}, "wall_clock"), "the difference to the eye-tracker clock must be named")
        self.assertEqual(S.check_uncertainty(self.GOOD, "flash_anchors"), [])

    def test_the_constant_texts_are_clean(self):
        for text in (S.TRACKER_CLOCK_UNMEASURED, S.SCREEN_DELAY_UNMEASURED, S.CAMERA_UNMEASURED, S.DRIFT_UNMEASURED, S.SECOND_ANCHOR_UNMEASURED):
            self.assertFalse(re.search(r"\d", text), text)
            self.assertIn("not measured", text)
        block = {"known": [], "unmeasured": [S.TRACKER_CLOCK_UNMEASURED, S.SCREEN_DELAY_UNMEASURED, S.CAMERA_UNMEASURED, S.DRIFT_UNMEASURED, S.SECOND_ANCHOR_UNMEASURED]}
        self.assertEqual(S.check_uncertainty(block), [])

    def test_nothing_the_module_builds_has_a_summed_field(self):
        for basis, kw in (("wall_clock", {"start_ns": START}), ("flash_anchors", {"anchors": ANCHORS})):
            m = S.map_run(hand_run(), basis, duration_ms=12000, **kw)
            self.assertEqual(S.check_uncertainty(m["uncertainty"], basis), [])
            for key in m:
                self.assertIsNone(re.search(r"total|sum|combined|overall|plus_minus|margin|error", key), key)


# ---------------------------------------------------------------------------------------------------------------------------------
# the notes for the timeline
# ---------------------------------------------------------------------------------------------------------------------------------
class Notes(unittest.TestCase):
    def wall(self, **kw):
        return S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=kw.pop("duration_ms", 10000), **kw)

    def test_the_ids_labels_times_and_notes_by_hand(self):
        chk_prefix(S)
        chk_confirmation(S)
        items = S.annotation_items(self.wall(), RID, confirmed=True)
        self.assertEqual([i["id"] for i in items], ["stim-01234567-001", "stim-01234567-002"])          # the position among the stimuli (a flash is none) + 1, three digits
        self.assertEqual([(i["lane"], i["label"], i["t0_ms"], i["t1_ms"]) for i in items], [("Stimulus", "S01 (text)", 6001.0, 7001.0), ("Stimulus", "S02 (colour)", 7501.0, 8001.0)])
        base = "Time basis: PC clock assumed equal to the eye-tracker clock, not measured. Logged from the page's frame callbacks; this is not the moment light left the screen."
        self.assertEqual(items[0]["note"], base)
        self.assertEqual(items[1]["note"], base + " Flags: a gap between callbacks of more than one and a half refreshes.")
        for item in items:
            self.assertEqual(set(item), {"id", "lane", "label", "t0_ms", "t1_ms", "note"})
            self.assertNotIn("created", item)

    def test_every_note_carries_its_basis_in_the_words_of_the_specification(self):
        for item in S.annotation_items(self.wall(), RID, confirmed=True):
            self.assertIn("PC clock assumed equal to the eye-tracker clock, not measured", item["note"])
        flash = S.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS)
        items = S.annotation_items(flash, RID)
        self.assertEqual(len(items), 3)
        for item in items:
            self.assertIn("flash anchors, spread 4.0 ms", item["note"])
            self.assertTrue(item["note"].startswith("Time basis: flash anchors, spread 4.0 ms."))
        one = S.annotation_items(S.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=ANCHORS[:1]), RID)
        self.assertIn("flash anchors, one anchor, spread not known", one[0]["note"])

    def test_the_store_accepts_them_and_the_limits_hold(self):
        for basis, kw, confirmed in (("wall_clock", {"start_ns": START}, True), ("flash_anchors", {"anchors": ANCHORS}, False)):
            items = S.annotation_items(S.map_run(hand_run(), basis, duration_ms=12000, **kw), RID, confirmed=confirmed)
            clean = annotations.validate_items(items)                                # the real validator: unknown fields, limits, id twice, end before start
            self.assertEqual([(a["id"], a["t0_ms"], a["t1_ms"]) for a in clean], [(i["id"], i["t0_ms"], i["t1_ms"]) for i in items])
            for item in items:
                self.assertLessEqual(len(item["id"]), annotations.LIMITS["id"])
                self.assertLessEqual(len(item["label"]), annotations.LIMITS["label"])
                self.assertLessEqual(len(item["note"]), annotations.LIMITS["note"])
                self.assertTrue(item["id"].startswith("stim-01234567-"))

    def test_labels_never_carry_the_stimulus_text_the_run_label_or_the_file_name(self):
        run = hand_run()
        run["header"]["label"] = "PARTICIPANT_Q7"
        run["header"]["study"]["items"][0]["text"] = "SECRET TEXT"
        run["header"]["study"]["items"][2]["file"] = "private_clip_name.png"
        items = S.annotation_items(S.map_run(run, "wall_clock", start_ns=START, duration_ms=12000), RID, confirmed=True)
        blob = json.dumps(items)
        for forbidden in ("PARTICIPANT_Q7", "SECRET TEXT", "private_clip_name", "P07"):
            self.assertNotIn(forbidden, blob)
        self.assertEqual([i["label"] for i in items], ["S01 (text)", "S02 (colour)", "S03 (image)"])

    def test_the_run_id_is_checked(self):
        for bad in ("", "0123456789ABCDEF", "0123456789abcde", "0123456789abcdef0", "0123456789abcdeg", None, 5, "../../etc/passwd"):
            with self.subTest(bad):
                self.assertEqual(code_of(S.group_prefix, bad), "run_id_invalid")
        self.assertEqual(code_of(S.annotation_items, self.wall(), "short", confirmed=True), "run_id_invalid")

    def test_the_wall_clock_basis_is_not_written_without_the_explicit_confirmation(self):
        m = self.wall()
        for confirmed in (False, None, 0, 1, "yes", "true", [], {"confirmed": True}):
            with self.subTest(confirmed):
                self.assertEqual(code_of(S.annotation_items, m, RID, confirmed=confirmed), "not_confirmed")
        self.assertEqual(code_of(S.check_write_allowed, "wall_clock"), "not_confirmed")
        S.check_write_allowed("wall_clock", True)
        self.assertEqual(code_of(S.check_write_allowed, "flash_anchors", False, 0), "no_anchors")
        S.check_write_allowed("flash_anchors", False, 1)
        self.assertEqual(code_of(S.check_write_allowed, "gaze"), "basis_invalid")
        self.assertIn("nothing was written", message_of(S.check_write_allowed, "wall_clock"))
        self.assertIn("eye-tracker clock", S.WALL_CLOCK_CONFIRMATION)
        self.assertIn("not measured", S.WALL_CLOCK_CONFIRMATION)

    def test_the_caps(self):
        chk_caps(S)
        self.assertEqual(S.cap_problem(301), {"code": "too_many_notes", "error": "This run would add 301 notes at once; GazeWake adds at most 300 at a time. Nothing was added."})
        self.assertEqual(S.cap_problem(10, 995, 0), {"code": "timeline_full", "error": "The timeline would then hold 1,005 notes; GazeWake keeps at most 1,000 on a recording "
                                                                                       "when stimuli are added. Delete some notes first. Nothing was added."})
        self.assertIsNone(S.cap_problem(10, 995, 5))                       # re-applying replaces the 5 notes that carry the prefix: 995 - 5 + 10 = 1000
        self.assertIsNone(S.cap_problem(0, 1000, 0))
        self.assertEqual(S.cap_problem(1, 1000, 0)["code"], "timeline_full")

    def test_a_run_of_more_than_300_stimuli_inside_the_recording_is_refused_not_cut(self):
        run = long_run(301)
        m = S.map_run(run, "wall_clock", start_ns=START, duration_ms=100_000)
        self.assertEqual(len(m["stimuli"]), 301)
        self.assertEqual(code_of(S.annotation_items, m, RID, confirmed=True), "too_many_notes")
        message = message_of(S.annotation_items, m, RID, confirmed=True)
        self.assertIn("301", message)
        self.assertIn("300", message)
        # the stimuli outside the recording are dropped BEFORE the cap: stimulus i ends at 2006 + 10 i ms, so a recording of 4996 ms holds the first 300 (i = 299 ends at 4996.0)
        m = S.map_run(run, "wall_clock", start_ns=START, duration_ms=4996.0)
        self.assertEqual((len(m["stimuli"]), m["outside"]["after"]), (300, 1))
        self.assertEqual(len(S.annotation_items(m, RID, confirmed=True)), 300)

    def test_preview_before_and_after_the_confirmation_and_with_the_caps(self):
        p = S.preview(hand_run(), "wall_clock", run_id=RID, start_ns=START, duration_ms=10000)
        self.assertEqual((p["count"], p["items"], p["needs_confirmation"], p["confirmed"], p["problem"], p["group"]), (2, [], True, False, None, "stim-01234567-"))
        self.assertEqual(p["confirmation_text"], S.WALL_CLOCK_CONFIRMATION)
        self.assertEqual(len(S.preview(hand_run(), "wall_clock", run_id=RID, start_ns=START, duration_ms=10000, confirmed=True)["items"]), 2)
        self.assertEqual(S.preview(hand_run(), "wall_clock", run_id=RID, start_ns=START, duration_ms=10000, confirmed="yes")["items"], [])
        f = S.preview(hand_run(), "flash_anchors", run_id=RID, duration_ms=12000, anchors=ANCHORS)
        self.assertEqual((f["count"], len(f["items"]), f["needs_confirmation"], f["confirmation_text"], f["problem"]), (3, 3, False, None, None))
        full = S.preview(hand_run(), "flash_anchors", run_id=RID, duration_ms=12000, anchors=ANCHORS, existing_total=999, existing_in_group=0)
        self.assertEqual((full["items"], full["count"], full["problem"]["code"]), ([], 3, "timeline_full"))
        again = S.preview(hand_run(), "flash_anchors", run_id=RID, duration_ms=12000, anchors=ANCHORS, existing_total=1000, existing_in_group=3)
        self.assertEqual((again["problem"], len(again["items"])), (None, 3))
        nothing = S.preview(hand_run(), "wall_clock", run_id=RID, start_ns=START + 100 * NS, duration_ms=5000, confirmed=True)
        self.assertEqual((nothing["count"], nothing["items"], nothing["problem"]["code"]), (0, [], "nothing_inside"))
        self.assertEqual(code_of(S.preview, hand_run(), "wall_clock", run_id="bad", start_ns=START, duration_ms=10000), "run_id_invalid")

    def test_re_applying_replaces_by_the_prefix_and_keeps_the_count(self):
        """The rule the page follows, written the way the page does it: remove every note whose id starts with the prefix, add the new ones."""
        mine = [{"id": f"u{i}", "lane": "Notes", "label": "mine", "t0_ms": float(i), "t1_ms": None, "note": ""} for i in range(5)]
        first = S.annotation_items(self.wall(), RID, confirmed=True)
        store = mine + first
        prefix = S.group_prefix(RID)
        replaced = sum(1 for a in store if a["id"].startswith(prefix))
        self.assertEqual(replaced, 2)
        self.assertIsNone(S.cap_problem(len(first), len(store), replaced))
        second = S.annotation_items(S.map_run(hand_run(), "wall_clock", start_ns=START + NS, duration_ms=10000), RID, confirmed=True)
        store = [a for a in store if not a["id"].startswith(prefix)] + second
        self.assertEqual((len(second), len(store)), (3, 5 + 3))                               # one more stimulus is inside the shifted recording; the count follows the new items
        self.assertEqual(len({a["id"] for a in store}), len(store))
        self.assertEqual([a["id"] for a in second][:2], [a["id"] for a in first])                      # the same stimulus gets the same id again
        other = S.annotation_items(self.wall(), "fedcba9876543210", confirmed=True)                    # another run keeps its own group
        self.assertTrue(all(a["id"].startswith("stim-fedcba98-") for a in other))
        self.assertFalse(set(a["id"] for a in other) & set(a["id"] for a in first))

    def test_the_id_follows_the_position_shown_not_the_place_among_those_that_were_kept(self):
        items = S.annotation_items(S.map_run(hand_run(), "wall_clock", start_ns=START + 8 * NS, duration_ms=5000), RID, confirmed=True)         # only S03 is inside
        self.assertEqual([i["id"] for i in items], ["stim-01234567-003"])

    def test_a_stimulus_with_no_logged_end_is_not_written_as_a_mark(self):
        """The Annotations row widens a mark without an end to five seconds, which would claim a duration the run never had."""
        m = S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=20000)
        self.assertNotIn("S04", [s["item_id"] for s in m["stimuli"]])
        self.assertTrue(all(i["t1_ms"] is not None for i in S.annotation_items(m, RID, confirmed=True)))
        self.assertTrue(any("no end in the log" in n for n in m["notes"]))


# ---------------------------------------------------------------------------------------------------------------------------------
# the CSV files
# ---------------------------------------------------------------------------------------------------------------------------------
LOG_HEADER = ["position", "step", "id", "kind", "group", "code", "planned_frames", "actual_frames",
              "on_frame_no", "on_raf_perf_ms", "on_dom_perf_ms", "on_dom_wall_utc", "off_frame_no", "off_raf_perf_ms", "off_dom_perf_ms", "next_raf_perf_ms",
              "span_raf_perf_ms", "actual_duration_ms", "action", "flags", "max_gap_ms", "hidden_ms", "video_missed_total"]


class Csv(unittest.TestCase):
    def test_the_header_is_written_out_and_the_rows_are_the_hand_computed_ones(self):
        self.assertEqual(list(S.LOG_CSV_HEADER), LOG_HEADER)
        self.assertEqual(list(S.SIGNAL_CSV_HEADER), ["time_utc", "stimulus_code_pc_clock"])
        data = S.log_csv(hand_run())
        rows = rows_of(data)
        self.assertEqual(rows[0], LOG_HEADER)
        self.assertEqual([r[2] for r in rows[1:]], ["FLASH_START", "S01", "S02", "S03", "S04", "FLASH_END"])       # one row per "on", in the order they went on
        self.assertEqual(rows[1], ["", "1", "FLASH_START", "flash", "", "", "4", "4", "10", "1500", "", "", "14", "1566.667", "", "", "66.667", "66.667", "timeout", "", "", "", ""])
        self.assertEqual(rows[2], ["0", "3", "S01", "text", "", "1", "60", "60", "300", "5000", "5000.2", "", "360", "6000", "", "6016.7", "1000", "1000", "timeout", "", "", "", ""])
        self.assertEqual(rows[3], ["1", "5", "S02", "colour", "", "2", "30", "30", "390", "6500", "", "", "420", "7000", "", "", "500", "500", "timeout", "frame_gap_gt_1p5x", "41.5", "", ""])
        # the span is the difference of the callback times: 9000.25 - 7500.5 = 1499.75
        self.assertEqual(rows[4], ["2", "7", "S03", "image", "", "3", "", "90", "450", "7500.5", "", "", "540", "9000.25", "", "", "1499.75", "", "advance", "", "", "", ""])
        self.assertEqual(rows[5], ["3", "9", "S04", "video", "", "4", "", "", "570", "9500", "", "", "", "", "", "", "", "", "", "", "", "", ""])
        self.assertEqual(len(rows), 7)
        self.assertEqual(data.count(b"\r\n"), 7)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))

    def test_the_wall_time_of_a_change_is_the_reading_taken_with_it(self):
        run = hand_run()
        run["events"][event_index(run["events"], "on", "S01")]["dom_wall_ns"] = str(START + 6_001_234_567)
        self.assertEqual(rows_of(S.log_csv(run))[2][11], "2023-11-14T22:13:26.001Z")                       # milliseconds, cut off

    def test_text_columns_are_guarded_numbers_are_not(self):
        chk_csv_guard(S)
        self.assertEqual(set(S.LOG_CSV_TEXT_COLUMNS), {"id", "kind", "group", "on_dom_wall_utc", "action", "flags"})
        self.assertTrue(set(S.LOG_CSV_TEXT_COLUMNS) <= set(S.LOG_CSV_HEADER))
        run = hand_run()
        for group in ("=A1", "+A1", "-A1", "@A1", "plain", "a=b", "", "1-2", "- minus"):
            run["header"]["study"]["items"][0]["group"] = group
            self.assertEqual(rows_of(S.log_csv(run))[2][4], O.guard_reference(group), group)
        run = hand_run()
        run["events"][event_index(run["events"], "off", "S01")].update(max_gap_ms=-41.25, hidden_ms=0)
        row = rows_of(S.log_csv(run))[2]
        self.assertEqual((row[20], row[21]), ("-41.25", "0"))
        self.assertFalse(any(cell.startswith("'") for cell in row))

    def test_commas_and_quotes_in_a_text_are_quoted_and_read_back(self):
        run = hand_run()
        run["header"]["study"]["items"][0]["group"] = 'a, "b"'
        rows = rows_of(S.log_csv(run))
        self.assertEqual(rows[2][4], 'a, "b"')
        self.assertEqual(len(rows), 7)

    def test_numbers_are_written_plainly(self):
        run = hand_run()
        ev = run["events"]
        ev[event_index(ev, "on", "S01")].update(raf_perf_ms=5000.1234567, dom_perf_ms=5000.0)
        ev[event_index(ev, "off", "S01")].update(next_raf_perf_ms=0.000001)
        row = rows_of(S.log_csv(run))[2]
        self.assertEqual((row[9], row[10], row[15]), ("5000.123457", "5000", "0.000001"))

    def test_a_run_without_a_pc_clock_reading_leaves_the_wall_time_empty(self):
        self.assertEqual({r[11] for r in rows_of(S.log_csv(hand_run()))[1:]}, {""})

    def test_signal_csv_has_two_rows_at_each_transition_and_the_importer_reads_exactly_them(self):
        chk_signal_two_rows(S)
        data = S.signal_csv(hand_run())
        # milliseconds after START of each change (the offset 1.001 s is in them): S01 6001.0 .. 7001.0, S02 7501.0 .. 8001.0, S03 8501.5 .. 10001.25, S04 10501.0 (no end);
        # a flash is not a stimulus and writes nothing
        changes = [(6001.0, 1), (7001.0, 0), (7501.0, 2), (8001.0, 0), (8501.5, 3), (10001.25, 0), (10501.0, 4)]
        want, previous = [], 0
        for ms, value in changes:
            t = START + round(ms * 1_000_000)
            want += [(t - 1000, previous), (t, value)]
            previous = value
        self.assertEqual(len(want), 14)
        f = signals.parse_signals(data, "UTC", name="stimulus.csv")
        self.assertEqual(f.notes, [], "no row was dropped for sharing its time with another")
        self.assertEqual(f.rows, 14)
        self.assertEqual(len(f), 1)
        track = f[0]
        self.assertEqual((track.kind, track.label), ("line", "stimulus_code_pc_clock"))
        self.assertEqual(list(zip(track.t_ns, (int(v) for v in track.v))), want)
        self.assertEqual(O.iso_reference(want[0][0]), "2023-11-14T22:13:26.000999000Z")

    def test_a_change_at_the_same_callback_as_the_end_of_the_one_before_is_one_transition(self):
        run = hand_run()
        ev = run["events"]
        ev[event_index(ev, "on", "S02")]["raf_perf_ms"] = 6000.0                       # S02 starts at 6000.0, the callback in which S01 ends
        f = signals.parse_signals(S.signal_csv(run), "UTC", name="x.csv")
        pairs = list(zip(f[0].t_ns, (int(v) for v in f[0].v)))
        t = START + 7_001_000_000                                                                 # 6000.0 + 1001.0 ms
        self.assertEqual(pairs[:4], [(START + 6_001_000_000 - 1000, 0), (START + 6_001_000_000, 1), (t - 1000, 1), (t, 2)])
        self.assertEqual(f.notes, [])

    def test_the_signal_has_no_row_before_the_first_change_and_ends_with_the_last_one(self):
        run = hand_run()
        run["events"] = [e for e in run["events"] if e["type"] == "clock" or e.get("id") == "S01"]
        lines = S.signal_csv(run).decode("utf-8-sig").split("\r\n")
        self.assertEqual(lines[1:-1], ["2023-11-14T22:13:26.000999000Z,0", "2023-11-14T22:13:26.001000000Z,1", "2023-11-14T22:13:27.000999000Z,1", "2023-11-14T22:13:27.001000000Z,0"])
        run["events"] = [e for e in run["events"] if e["type"] == "clock"]
        self.assertEqual(S.signal_csv(run).decode("utf-8-sig"), "time_utc,stimulus_code_pc_clock\r\n")

    def test_the_signal_code_is_the_place_in_the_study_not_the_place_shown(self):
        run = hand_run(header=hand_header(study=hand_study(order="shuffle", seed=1), plan=None))
        run["events"] = clock_records() + [O.r_on(3, "S03", "image", 1, 5000.0, until="key"), O.r_off(3, "S03", 2, 5500.0, action="advance")]
        values = [int(row.split(",")[1]) for row in S.signal_csv(run).decode("utf-8-sig").split("\r\n")[1:-1]]
        self.assertEqual(values, [0, 3, 3, 0])

    def test_the_basis_is_in_the_name_of_the_column(self):
        self.assertIn("pc_clock", S.SIGNAL_CSV_HEADER[1])


# ---------------------------------------------------------------------------------------------------------------------------------
# junk in, plain refusal out
# ---------------------------------------------------------------------------------------------------------------------------------
JUNK = [None, True, False, 0, -1, 1, 2 ** 70, 10 ** 400, 1e400, -1e400, float("nan"), 0.5, "", "x", "S01", "0123456789abcdef", "9" * 30, [], [1], [None], {}, {"a": 1}, [[]],
        "a\x00b", "z" * 5000, {"frame_no": 1}, {"raf_perf_ms": 1.0}, ["page_hidden"], [{}], 1e-320, 5e9, "\U0001F4A5"]


def junk_paths(obj, prefix=()):
    yield prefix
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from junk_paths(v, prefix + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from junk_paths(v, prefix + (i,))


class Robustness(unittest.TestCase):
    """Whatever a browser, a damaged file or a hostile page sends, the functions answer with a StimulusError (a plain sentence and a code) or with a result: never with
    a TypeError, KeyError or OverflowError that the routes would turn into a 500."""

    def refuses_or_answers(self, fn, label):
        try:
            fn()
        except S.StimulusError as e:
            self.assertRegex(e.code, contract.CODE_RE)
        except Exception as e:                                           # noqa: BLE001 - the point of the test
            self.fail(f"{label}: {type(e).__name__}: {e}")

    def test_junk_put_into_any_field_of_a_run_is_refused_cleanly_by_every_function(self):
        rng = random.Random(4321)
        for _ in range(250):
            run = hand_run()
            for _ in range(rng.randint(1, 3)):
                path = rng.choice(list(junk_paths(run)))
                if not path:
                    continue
                target = run
                for key in path[:-1]:
                    target = target[key]
                if isinstance(target, dict) and rng.random() < 0.2:
                    target.pop(path[-1], None)
                else:
                    target[path[-1]] = copy.deepcopy(rng.choice(JUNK))
            for label, fn in (("validate_run", lambda: S.validate_run(run)), ("log_csv", lambda: S.log_csv(run)), ("signal_csv", lambda: S.signal_csv(run)),
                              ("run_meta", lambda: S.run_meta(run)), ("map wall", lambda: S.map_run(run, "wall_clock", start_ns=START, duration_ms=10000)),
                              ("map flash", lambda: S.map_run(run, "flash_anchors", duration_ms=12000, anchors=ANCHORS)),
                              ("preview", lambda: S.preview(run, "wall_clock", run_id=RID, start_ns=START, duration_ms=10000, confirmed=True)),
                              ("clock pairs", lambda: S.run_clock_pairs(run)),
                              ("part", lambda: S.validate_part({"n": 0, "events": run.get("events") if isinstance(run, dict) else run})),
                              ("study", lambda: S.validate_study(run["header"].get("study") if isinstance(run, dict) and isinstance(run.get("header"), dict) else None))):
                self.refuses_or_answers(fn, label)

    def test_junk_given_as_any_argument_is_refused_cleanly(self):
        for junk in JUNK:
            for label, fn in (("validate_study", lambda: S.validate_study(junk)), ("validate_run", lambda: S.validate_run(junk)), ("validate_header", lambda: S.validate_header(junk)),
                              ("validate_part", lambda: S.validate_part(junk)), ("clock_offset", lambda: S.clock_offset(junk)),
                              ("flash_anchor", lambda: S.flash_anchor(junk, junk)), ("combine", lambda: S.combine_anchor_offsets(junk)),
                              ("validate_anchors", lambda: S.validate_anchors(junk)), ("check_uncertainty", lambda: S.check_uncertainty(junk)),
                              ("group_prefix", lambda: S.group_prefix(junk)), ("cap_problem", lambda: S.cap_problem(junk, junk, junk)),
                              ("check_write_allowed", lambda: S.check_write_allowed(junk, junk, junk)), ("iso_utc", lambda: S.iso_utc(junk, junk)),
                              ("shuffle_indices", lambda: S.shuffle_indices(junk, junk)), ("planned_order", lambda: S.planned_order(junk)),
                              ("validate_events", lambda: S.validate_events(junk, junk)), ("run_meta", lambda: S.run_meta(junk)), ("log_csv", lambda: S.log_csv(junk)),
                              ("map_run", lambda: S.map_run(junk, junk, duration_ms=junk, start_ns=junk, anchors=junk, anchor_rule=junk)),
                              ("annotation_items", lambda: S.annotation_items(junk, junk, confirmed=junk)), ("preview", lambda: S.preview(junk, junk, run_id=junk, duration_ms=junk))):
                self.refuses_or_answers(fn, f"{label}({junk!r:.40})")

    def test_an_id_that_is_not_text_is_a_plain_refusal_not_a_crash(self):
        for bad in (["S01"], {"a": 1}, 5, None, 1.5):
            run = hand_run()
            run["events"][event_index(run["events"], "on", "S02")]["id"] = bad
            self.assertEqual(code_of(S.validate_run, run), "run_invalid", bad)

    def test_the_numbers_of_notes_and_the_time_are_checked(self):
        for args in ((None, 0, 0), (1.5, 0, 0), (-1, 0, 0), (1, "5", 0), (True, 0, 0)):
            self.assertEqual(code_of(S.cap_problem, *args), "recording_invalid", args)
        for ns, digits in ((None, 3), (1.5, 3), (True, 3), (2 ** 63, 3), (0, 10), (0, -1), (0, True), (float("nan"), 3)):
            self.assertEqual(code_of(S.iso_utc, ns, digits), "recording_invalid", (ns, digits))
        self.assertEqual(S.iso_utc(0, 0), "1970-01-01T00:00:00Z")
        self.assertEqual(S.iso_utc(-1, 9), "1969-12-31T23:59:59.999999999Z")


# ---------------------------------------------------------------------------------------------------------------------------------
# wording
# ---------------------------------------------------------------------------------------------------------------------------------
def refusals() -> list[tuple[str, str]]:
    """(code, sentence) of a wide set of refusals."""
    out = []

    def collect(fn, *args, **kw):
        try:
            fn(*args, **kw)
        except S.StimulusError as e:
            out.append((e.code, str(e)))

    item = {"id": "A", "kind": "text", "text": "x", "duration_ms": 100}
    for study in ([], {"version": 3, "items": [item]}, {"title": 5, "items": [item]}, {"order": "x", "items": [item]}, {"seed": -1, "items": [item]}, {"blank_ms": -1, "items": [item]},
                  {"fixation_ms": 99999, "items": [item]}, {"flash": 1, "items": [item]}, {"items": []}, {"items": [item] * 2}, {"items": [5]}, {"items": [dict(item, id="")]},
                  {"items": [dict(item, kind="x")]}, {"items": [dict(item, group="x" * 200)]}, {"items": [{"id": "A", "kind": "text", "duration_ms": 1}]},
                  {"items": [dict(item, duration_ms=1)]}, {"items": [dict(item, duration_ms=10 ** 9)]}, {"items": [dict(item, duration_ms=None)]},
                  {"items": [dict(item, until="x", duration_ms=None)]}, {"items": [dict(item, until="end", duration_ms=None)]}, {"items": [dict(item, until="key")]},
                  {"items": [dict(item, interval_ms=-3)]}, {"items": [dict(item, text="")]}, {"items": [{"id": "A", "kind": "colour", "colour": "red", "duration_ms": 100}]},
                  {"items": [{"id": "A", "kind": "image", "file": "a/b", "duration_ms": 100}]}, {"items": [dict(item, id=f"S{i}") for i in range(S.MAX_ITEMS + 1)]}):
        collect(S.validate_study, study)
    bad_runs = [[], {"header": hand_header()}, {"events": []}, {"header": hand_header(format=9), "events": []}, {"header": hand_header(label="x" * 99), "events": []},
                {"header": hand_header(study={"items": []}), "events": []}, {"header": hand_header(plan=[]), "events": []}, {"header": {"study": hand_study()}, "events": []},
                {"header": hand_header(), "events": {}}]
    display = hand_header()["display"]
    for key in ("browser", "fullscreen"):
        bad_runs.append({"header": hand_header(display={k: v for k, v in display.items() if k != key}), "events": []})
    bad_runs.append({"header": hand_header(display=dict(display, window_width_px=-1)), "events": []})
    for mutate in (lambda e: e[4].update(id="S99"), lambda e: e[4].update(kind="video"), lambda e: e[4].update(raf_perf_ms=-1.0), lambda e: e[4].update(raf_perf_ms=float("nan")),
                   lambda e: e[4].update(raf_perf_ms=2e10), lambda e: e[4].update(until="x"), lambda e: e[4].pop("step"), lambda e: e[4].update(frame_no=1.5),
                   lambda e: e[5].update(step=99), lambda e: e[5].update(id="S02"), lambda e: e[5].update(raf_perf_ms=1.0), lambda e: e[5].update(action="x"),
                   lambda e: e[5].update(flags="x"), lambda e: e[5].update(video=3), lambda e: e[5].update(video={"callbacks": "x"}), lambda e: e[0].update(read_wall_ns="x"),
                   lambda e: e[0].pop("read_perf_ms"), lambda e: e.insert(5, copy.deepcopy(e[4])), lambda e: e.insert(5, copy.deepcopy(e[5])),
                   lambda e: e.append({"type": "end", "outcome": "x"}), lambda e: e.append({"type": "end", "outcome": "complete"}), lambda e: e.insert(0, O.r_on(40, "FLASH_START", "flash", 1, 1.0)),
                   lambda e: e.insert(0, O.r_on(40, "S09", "flash", 1, 1.0)), lambda e: e.insert(0, O.r_on(40, "FLASH_START", "text", 1, 1.0)), lambda e: e.insert(0, 5)):
        run = hand_run()
        mutate(run["events"])
        bad_runs.append(run)
    for run in bad_runs:
        collect(S.validate_run, run)
    for part in ([], {"n": 0}, {"n": -1, "events": []}, {"n": 0, "events": [{"type": "on"}]}):
        collect(S.validate_part, part)
    for args in (([0, 1], 0), ([0, 1], 5), ([0], 0), ([0, 5, 5], 2), ([0, "x"], 1)):
        collect(S.flash_anchor, *args)
    collect(S.flash_anchor, [0, 1], 1, unit="x")
    collect(S.combine_anchor_offsets, [])
    for anchors in ([{"flash": "x", "t_ms": 1}], [{"flash": "start", "t_ms": "x"}], [{"flash": "start", "t_ms": 1, "interval_ms": -1}], [{"flash": "start", "t_ms": 1, "frame": 1.5}],
                    [{"flash": "start", "t_ms": 1}] * 2, [{"flash": "start", "t_ms": 1}] * 3, "x"):
        collect(S.validate_anchors, anchors)
    collect(S.clock_offset, [])
    collect(S.clock_offset, [{"read_perf_ms": 1.0}])
    collect(S.map_run, hand_run(), "x", duration_ms=1)
    collect(S.map_run, hand_run(), "wall_clock", duration_ms=1, start_ns=START, anchor_rule="x")
    collect(S.map_run, hand_run(), "wall_clock", duration_ms=0, start_ns=START)
    collect(S.map_run, hand_run(), "wall_clock", duration_ms=1)
    collect(S.map_run, hand_run(), "flash_anchors", duration_ms=1)
    no_clock = hand_run()
    no_clock["events"] = [e for e in no_clock["events"] if e["type"] != "clock"]
    collect(S.map_run, no_clock, "wall_clock", duration_ms=1, start_ns=START)
    no_flash = hand_run()
    no_flash["events"] = [e for e in no_flash["events"] if "FLASH" not in str(e.get("id"))]
    collect(S.map_run, no_flash, "flash_anchors", duration_ms=1, anchors=ANCHORS)
    collect(S.group_prefix, "x")
    collect(S.check_write_allowed, "wall_clock")
    collect(S.check_write_allowed, "flash_anchors")
    collect(S.check_write_allowed, "x")
    collect(S.annotation_items, {"x": 1}, RID)
    collect(S.annotation_items, S.map_run(long_run(301), "wall_clock", start_ns=START, duration_ms=100_000), RID, confirmed=True)
    collect(S.signal_csv, no_clock)
    collect(S.cap_problem, None)
    collect(S.iso_utc, None)
    collect(S.shuffle_indices, -1, 0)
    for problem in (S.cap_problem(301), S.cap_problem(1, 1000, 0), S.preview(hand_run(), "wall_clock", run_id=RID, start_ns=START + 100 * NS, duration_ms=5000)["problem"]):
        out.append((problem["code"], problem["error"]))
    return out


def all_sentences() -> list[str]:
    """Every sentence and label the module builds from data, in a wide range of cases."""
    texts = [message for _, message in refusals()]
    texts += [S.WALL_CLOCK_CONFIRMATION, S.TIMING_SENTENCE, S.BASIS_WALL_TEXT, S.TRACKER_CLOCK_UNMEASURED, S.SCREEN_DELAY_UNMEASURED, S.CAMERA_UNMEASURED, S.DRIFT_UNMEASURED,
              S.SECOND_ANCHOR_UNMEASURED] + list(S.FLAG_TEXT.values())
    mappings = [S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=d) for d in (10000, 6500, 20000, 7001.0)]
    mappings += [S.map_run(hand_run(), "wall_clock", start_ns=START + 8 * NS, duration_ms=5000), S.map_run(hand_run(), "wall_clock", start_ns=START + 100 * NS, duration_ms=5000)]
    stepped = hand_run()
    stepped["events"][-2]["read_wall_ns"] = str(START + 62_000_500_000 + 13_000_000)
    mappings.append(S.map_run(stepped, "wall_clock", start_ns=START, duration_ms=10000))
    mappings += [S.map_run(hand_run(), "flash_anchors", duration_ms=12000, anchors=a, anchor_rule=r) for a in (ANCHORS, ANCHORS[:1], ANCHORS[1:]) for r in S.ANCHOR_RULES]
    mappings.append(S.map_run(golden_run("stopped"), "flash_anchors", duration_ms=10000, anchors=[{"flash": "start", "t_ms": 3050.0}]))
    for m in mappings:
        texts += m["notes"] + [m["basis_text"]] + m["uncertainty"]["unmeasured"] + [k["what"] for k in m["uncertainty"]["known"]] + [s["label"] for s in m["stimuli"]]
        if m["stimuli"]:
            items = S.annotation_items(m, RID, confirmed=True)
            texts += [i["note"] for i in items] + [i["label"] for i in items]
    runs = [hand_run(), golden_run("stopped"), {"header": hand_header(), "events": []}]
    texts += [n for r in runs for n in S.run_meta(r)["notes"]]
    texts += S.run_meta(hand_run(header=hand_header(study=hand_study(order="shuffle", seed=12345))))["notes"]
    p = S.preview(hand_run(), "wall_clock", run_id=RID, start_ns=START + 100 * NS, duration_ms=5000)
    texts.append(p["problem"]["error"])
    return [t for t in texts if t]


class Wording(unittest.TestCase):
    def test_the_refusals_are_whole_sentences_with_a_code_and_fit_the_status_convention(self):
        found = refusals()
        self.assertGreater(len(found), 80)
        for code, message in found:
            self.assertIn(code, S.CODES, message)
            self.assertEqual(contract.check_gate_refusal(400, {"error": message, "code": code}), [], message)
            self.assertEqual(contract.check_gate_refusal(412, {"error": message, "code": code}), [], message)
        self.assertEqual({code for code, _ in found}, set(S.CODES), "every code is reached by some refusal")

    def test_every_sentence_passes_the_banned_word_and_hedge_lint(self):
        texts = all_sentences()
        self.assertGreater(len(texts), 120)
        contract.assert_ok(contract.check_wording(texts, where="stimulus sentence"))
        contract.assert_ok(contract.check_wording(list(S.FLAG_CODES), where="flag"))
        contract.assert_ok(contract.check_wording(list(S.LOG_CSV_HEADER) + list(S.SIGNAL_CSV_HEADER), where="column"))

    def test_nothing_claims_exact_or_precise_screen_timing_or_names_a_path_or_an_id(self):
        claim = re.compile(r"\b(exact|exactly|precise|precisely|accurate|accurately|accuracy|perfect|perfectly|guarantee[sd]?|millisecond-accurate|true timing|real timing)\b", re.IGNORECASE)
        leak = re.compile(r"[A-Za-z]:[\\/]|/Users/|\\Users\\|[0-9a-f]{16}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}|\.mp4|\.png|\.jpg|SECRET")
        for text in all_sentences():
            self.assertIsNone(claim.search(text), text)
            self.assertIsNone(leak.search(text), text)

    def test_the_notes_say_what_the_log_is_and_is_not(self):
        for item in S.annotation_items(S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000), RID, confirmed=True):
            self.assertIn("frame callbacks", item["note"])
            self.assertIn("not the moment light left the screen", item["note"])

    def test_the_names_of_the_log_fields_follow_the_naming_rule(self):
        """Browser clock fields end in _perf_ms, absolute instants end in _wall_ns, and t_ms / t0_ms / t1_ms exist only after a mapping."""
        def keys(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield k
                    yield from keys(v)
            elif isinstance(obj, list):
                for v in obj:
                    yield from keys(v)
        names = set(keys(S.validate_run(golden_run())))
        self.assertFalse({"t_ms", "t0_ms", "t1_ms"} & names)
        for name in names:
            if re.search(r"perf|wall", name) and name != "time_origin_wall_ns":
                self.assertRegex(name, r"(_perf_ms|_wall_ns)$", name)
        self.assertTrue({"raf_perf_ms", "dom_perf_ms", "next_raf_perf_ms", "read_perf_ms", "read_wall_ns", "dom_wall_ns"} <= names)
        m = S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000)
        self.assertEqual(set(m["stimuli"][0]) & {"t0_ms", "t1_ms"}, {"t0_ms", "t1_ms"})
        self.assertFalse({k for s in m["stimuli"] for k in s if k.endswith("perf_ms") or k.endswith("wall_ns")})


# ---------------------------------------------------------------------------------------------------------------------------------
# the module is pure
# ---------------------------------------------------------------------------------------------------------------------------------
class Purity(unittest.TestCase):
    def test_it_imports_only_the_standard_library_and_nothing_that_does_input_output_or_reads_a_clock_or_draws_a_random_number(self):
        tree = ast.parse(SOURCE)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0] or "." * node.level)
        self.assertEqual(imported - set(sys.stdlib_module_names), set())
        self.assertEqual(imported & {"os", "sys", "pathlib", "socket", "time", "random", "secrets", "subprocess", "tempfile", "shutil", "urllib", "http", "threading", "ctypes", "gazewake"}, set())
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertEqual(calls & {"open", "exec", "eval", "compile", "__import__", "input", "print"}, set())
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertEqual(attrs & {"now", "utcnow", "today", "time", "perf_counter", "monotonic", "random", "urandom", "write_text", "read_text", "write_bytes", "read_bytes"}, set())

    def test_two_calls_give_the_same_answer_and_nothing_is_kept_between_them(self):
        a = (S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000), S.log_csv(hand_run()), S.signal_csv(hand_run()), S.planned_order(S.EXAMPLE_STUDY))
        b = (S.map_run(hand_run(), "wall_clock", start_ns=START, duration_ms=10000), S.log_csv(hand_run()), S.signal_csv(hand_run()), S.planned_order(S.EXAMPLE_STUDY))
        self.assertEqual(a, b)

    def test_the_names_the_module_promises_are_all_there(self):
        for name in S.__all__:
            self.assertTrue(hasattr(S, name), name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
