"""Tests for tools/spike_markers.py, the developer spike that measures whether a browser could find square tags in the scene video (nothing of it is shipped).
Run:  python -I -B -X utf8 tests/test_spike_markers.py        (the part that starts Microsoft Edge needs GAZEWAKE_BROWSER=1, see the last class)

What is checked, and against what:
  * the homography and camera maths against numbers worked out by hand and against an exact (Fraction) solution written in this file;
  * the tag dictionary against a brute-force search written in this file, the tag drawing against the area of the polygon the truth corners enclose, and the
    JavaScript drawing against the independent Python drawing of the same tag;
  * the corner detector (run by node, when node is installed) on pictures drawn from the generator's matrices, with the truth from Python, for four tags and
    five rolls (corner ORDER matters), the frame-number strip, a picture without tags (no tag may be found), and the half-pixel convention;
  * every central check is also run on a MUTATED copy of the program (a half-pixel convention slip, a wrong corner order, a flipped strip bit, a shifted truth)
    and must then report a problem;
  * the page is served by GazeWake's own server code with the real Content-Security-Policy string; the page carries no inline script, style or handler;
  * nothing of the spike is in the release zip, no shipped file mentions it, it imports only the standard library (and GazeWake's own pieces, late);
  * the output is numbers only, and the wording lint finds nothing in the texts the tool can print.
"""
import ast
import copy
import html.parser
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import contract  # noqa: E402
import spike_markers as sm  # noqa: E402

TOOL = ROOT / "tools" / "spike_markers.py"
NODE = shutil.which("node")
BROWSER = os.environ.get("GAZEWAKE_BROWSER") == "1"
HOME = tempfile.mkdtemp(prefix="gw_spike_test_home_")
os.environ["GAZEWAKE_HOME"] = HOME                         # before anything of GazeWake is imported: the spike's server must not touch the real folder


def tearDownModule():
    shutil.rmtree(HOME, ignore_errors=True)


# ------------------------------------------------------------------------------------------------------------------------------------ oracles written here
def fraction_inverse(m):
    """Inverse of a 3 x 3 matrix by Gauss-Jordan in exact arithmetic (a float is a Fraction, exactly)."""
    a = [[Fraction(m[3 * r + c]) for c in range(3)] + [Fraction(1 if r == k else 0) for k in range(3)] for r in range(3)]
    for col in range(3):
        piv = next(r for r in range(col, 3) if a[r][col] != 0)
        a[col], a[piv] = a[piv], a[col]
        a[col] = [v / a[col][col] for v in a[col]]
        for r in range(3):
            if r != col:
                f = a[r][col]
                a[r] = [x - f * y for x, y in zip(a[r], a[col])]
    return [float(a[r][3 + c]) for r in range(3) for c in range(3)]


def fraction_square_to_quad(quad):
    """The homography (flat, h33 = 1) that takes (0,0), (1,0), (1,1), (0,1) to the four given points, from the 8 x 8 linear system, solved exactly."""
    rows, rhs = [], []
    for (u, v), (x, y) in zip(((0, 0), (1, 0), (1, 1), (0, 1)), quad):
        x, y = Fraction(x), Fraction(y)
        rows.append([Fraction(u), Fraction(v), Fraction(1), Fraction(0), Fraction(0), Fraction(0), -u * x, -v * x])
        rhs.append(x)
        rows.append([Fraction(0), Fraction(0), Fraction(0), Fraction(u), Fraction(v), Fraction(1), -u * y, -v * y])
        rhs.append(y)
    n = 8
    a = [rows[i] + [rhs[i]] for i in range(n)]
    for col in range(n):
        piv = next(r for r in range(col, n) if a[r][col] != 0)
        a[col], a[piv] = a[piv], a[col]
        a[col] = [v / a[col][col] for v in a[col]]
        for r in range(n):
            if r != col:
                f = a[r][col]
                a[r] = [x - f * y for x, y in zip(a[r], a[col])]
    return [float(a[i][n]) for i in range(n)] + [1.0]


def hamming(a, b):
    return sum(1 for x, y in zip(a, b) if x != y)


def turned(bits2d):
    """A 4 x 4 list of lists turned a quarter turn clockwise, written with explicit coordinates (a different way than the module's index formula)."""
    out = [[0] * 4 for _ in range(4)]
    for r in range(4):
        for c in range(4):
            out[c][3 - r] = bits2d[r][c]                    # the cell in row r, column c moves to row c, column 3 - r
    return out


def to2d(bits):
    return [bits[4 * r:4 * r + 4] for r in range(4)]


# ------------------------------------------------------------------------------------------------------------------------------------ node helpers
SCENE_JS = r"""
const D = require('./detect.js'), fs = require('fs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const plan = input.plan, w = plan.w, h = plan.h;
const bg = input.flat_bg !== undefined ? new Uint8Array(w * h).fill(input.flat_bg) : D.makeBackground(w, h, plan.seed);
const recs = [], grey = [];
for (const i of (input.frames || plan.per_frame.map((_, k) => k))) {
  const rgba = D.renderFrame(w, h, bg, plan, i);
  const det = D.detect(rgba, w, h, plan.dict, input.options);
  recs.push({ f: D.readIndex(rgba, w, plan.strip), tags: det.tags.map((t) => ({ id: t.id, corners: t.corners })), rejected: det.rejected, blobs: det.blobs });
  if (input.want_grey) for (let p = 0; p < w * h; p++) grey.push(rgba[p * 4]);
}
console.log(JSON.stringify({ recs, grey }));
"""
STRIP_JS = r"""
const D = require('./detect.js'), fs = require('fs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const w = 640, h = 60, st = input.strip, out = [];
for (const v of input.values) {
  const rgba = new Uint8ClampedArray(w * h * 4).fill(128);
  D.drawIndex(rgba, w, st, v);
  out.push(D.readIndex(rgba, w, st));
}
const blank = new Uint8ClampedArray(w * h * 4).fill(128);
console.log(JSON.stringify({ read: out, blank: D.readIndex(blank, w, st) }));
"""
QUAD_JS = r"""
const D = require('./detect.js'), fs = require('fs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
console.log(JSON.stringify(input.quads.map((q) => D.squareToQuad(q))));
"""


def node_run(script, payload, detect_source=None):
    """Run a node script on a copy of the spike's detect.js (or a mutated source) and return what it printed as JSON."""
    with tempfile.TemporaryDirectory(prefix="gw_spike_node_") as d:
        dp = Path(d)
        (dp / "detect.js").write_text(detect_source if detect_source is not None else sm.DETECT_JS, encoding="utf-8")
        (dp / "run.js").write_text(script, encoding="utf-8")
        (dp / "input.json").write_text(json.dumps(payload), encoding="utf-8")
        r = subprocess.run([NODE, "run.js", "input.json"], cwd=d, capture_output=True, text=True, encoding="utf-8", timeout=300, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise AssertionError("node failed:\n" + r.stderr[-1500:])
        return json.loads(r.stdout)


def mutate(source, old, new):
    """The source with exactly one place changed (a mutation that matches nothing would prove nothing)."""
    assert source.count(old) == 1, f"the mutation target occurs {source.count(old)} times: {old!r}"
    return source.replace(old, new)


def scene_problems(detect_source=None, truth_shift=0.0):
    """Draw frames of a real plan in node, find the tags, and judge the answer against the truth that Python worked out. [] = fine. `truth_shift` moves the truth
    by that many pixels in x and y before judging (a mutation of the judge)."""
    plan = sm.make_plan(640, 480, 30, 16, 8)
    got = node_run(SCENE_JS, {"plan": plan, "frames": [0, 3, 6, 9, 12, 15]}, detect_source)
    judge = copy.deepcopy(plan)
    if truth_shift:
        for fr in judge["per_frame"]:
            fr["truth"] = [[v + truth_shift for v in tag] for tag in fr["truth"]]
    j = sm.judged(judge, got["recs"], 40)
    problems = []
    if j["tags"] < 2:
        problems.append("fewer than two tags are big enough to be judged")
    if j["found_rate"] < 1.0:
        problems.append(f"found_rate {j['found_rate']}")
    if j["median_px"] > 0.1:
        problems.append(f"median error {j['median_px']:.3f} px")
    if j["p95_px"] > 0.35:
        problems.append(f"p95 error {j['p95_px']:.3f} px")
    if j["wrong_id_per_frame"] > 0:
        problems.append(f"{j['wrong_id_per_frame']} wrong-id detections per frame")
    return problems


def custom_plan(w, h, scenes):
    """A plan made of hand-placed tags: scenes = [[(tag id, left, top, edge)]] with the camera and pose given per scene as (yaw, pitch, roll, t)."""
    focal = 0.9 * w
    per_frame = []
    for tags, pose in scenes:
        yaw, pitch, roll, t = pose
        hp = sm.plane_homography(focal, w / 2.0, h / 2.0, sm.rotation(yaw, pitch, roll), t)
        hs = [sm.tag_homography(hp, left, top, edge) for (_i, left, top, edge) in tags]
        per_frame.append({"seg": 0, "ss": 3, "blur_px": 0.0, "subs": [hs], "truth": [[v for xy in sm.corners_of(hh) for v in xy] for hh in hs]})
    return {"w": w, "h": h, "fps": 30, "frames": len(per_frame), "sharp_frames": len(per_frame), "seed": 3, "strip": sm.strip_geometry(w), "dict": sm.dictionary_bits(),
            "tags": [{"id": i} for (i, *_rest) in scenes[0][0]], "per_frame": per_frame}


def rotation_problems(detect_source=None):
    """Four tags (ids 0 to 3), the whole wall turned by 0, 90, 180, 270 and 37 degrees about the view axis: every tag must be found with its own corner order."""
    layout = [(0, -0.45, -0.40, 0.30), (1, 0.15, -0.40, 0.30), (2, -0.45, 0.10, 0.30), (3, 0.15, 0.10, 0.30)]
    scenes = [(layout, (0.0, 0.0, math.radians(a), (0.0, 0.0, 2.0))) for a in (0, 90, 180, 270, 37)]
    plan = custom_plan(640, 480, scenes)
    got = node_run(SCENE_JS, {"plan": plan, "flat_bg": 150}, detect_source)
    problems = []
    for rec in got["recs"]:
        f = rec["f"]
        by_id = {t["id"]: t["corners"] for t in rec["tags"]}
        for ti, tag in enumerate(plan["tags"]):
            if tag["id"] not in by_id:
                problems.append(f"roll scene {f}: tag {tag['id']} not found")
                continue
            truth = plan["per_frame"][f]["truth"][ti]
            worst = max(math.hypot(by_id[tag["id"]][k][0] - truth[2 * k], by_id[tag["id"]][k][1] - truth[2 * k + 1]) for k in range(4))
            if worst > 0.35:
                problems.append(f"roll scene {f}: tag {tag['id']} worst corner off by {worst:.2f} px")
        if len(rec["tags"]) != len(plan["tags"]):
            problems.append(f"roll scene {f}: {len(rec['tags'])} tags found for {len(plan['tags'])}")
    return problems


def strip_problems(detect_source=None):
    values = [0, 1, 255, 256, 43690, 21845, 65535, 12345]
    got = node_run(STRIP_JS, {"strip": sm.strip_geometry(640), "values": values}, detect_source)
    problems = [f"{v} was read as {r}" for v, r in zip(values, got["read"]) if v != r]
    if got["blank"] != -1:
        problems.append(f"a picture without a strip was read as {got['blank']}")
    return problems


NEEDS_NODE = unittest.skipUnless(NODE, "node is not installed")


# ------------------------------------------------------------------------------------------------------------------------------------ maths
class Geometry(unittest.TestCase):
    def test_apply_h_hand_computed(self):
        self.assertEqual(sm.apply_h([2, 0, 10, 0, 3, 20, 0, 0, 1], 1, 1), (12.0, 23.0))               # scale 2 and 3, move by 10 and 20
        x, y = sm.apply_h([1, 0, 0, 0, 1, 0, 0.1, 0, 1], 10, 5)                                       # third coordinate 0.1 * 10 + 1 = 2
        self.assertAlmostEqual(x, 5.0)
        self.assertAlmostEqual(y, 2.5)
        with self.assertRaises(ValueError):
            sm.apply_h([1, 0, 0, 0, 1, 0, -0.1, 0, 1], 10, 5)                                         # third coordinate 0: a point at infinity

    def test_inverse_agrees_with_the_exact_solution(self):
        for m in ([2, 0, 10, 0, 3, 20, 0, 0, 1], [1, 0.2, -3, -0.1, 1.5, 4, 0.001, -0.002, 1], [500, 12, 320, -7, 480, 240, 0.0003, 0.0001, 1.2]):
            got, want = sm.mat3_inv(m), fraction_inverse(m)
            for g, w in zip(got, want):
                self.assertAlmostEqual(g, w, places=9)
            prod = sm.mat3_mul(m, got)
            for r in range(3):
                for c in range(3):
                    self.assertAlmostEqual(prod[3 * r + c], 1.0 if r == c else 0.0, places=9)
        with self.assertRaises(ValueError):
            sm.mat3_inv([1, 2, 3, 2, 4, 6, 0, 0, 1])                                                  # two proportional rows

    def test_rotation_is_the_product_of_the_three_axis_turns(self):
        for yaw, pitch, roll in ((0.3, -0.2, 0.5), (0.0, 0.0, 0.0), (-0.4, 0.1, -0.2)):
            cy, sy, cp, sp, cr, sr = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch), math.cos(roll), math.sin(roll)
            # Rz(roll) Ry(yaw) Rx(pitch), each element written out
            want = [cr * cy, cr * sy * sp - sr * cp, cr * sy * cp + sr * sp,
                    sr * cy, sr * sy * sp + cr * cp, sr * sy * cp - cr * sp,
                    -sy, cy * sp, cy * cp]
            for g, w in zip(sm.rotation(yaw, pitch, roll), want):
                self.assertAlmostEqual(g, w, places=12)

    def test_camera_in_front_of_the_wall_hand_computed(self):
        # focal 500 px, picture centre (320, 240), wall 2 m away, tag 0.4 m wide with its top-left corner at (-0.2, -0.1): x = 320 + 500 * X / 2, y = 240 + 500 * Y / 2
        hp = sm.plane_homography(500, 320, 240, sm.rotation(0, 0, 0), (0, 0, 2))
        h = sm.tag_homography(hp, -0.2, -0.1, 0.4)
        want = [(270, 215), (370, 215), (370, 315), (270, 315)]
        for (gx, gy), (wx, wy) in zip(sm.corners_of(h), want):
            self.assertAlmostEqual(gx, wx, places=9)
            self.assertAlmostEqual(gy, wy, places=9)

    def test_a_quarter_turn_about_the_view_axis_and_a_turn_about_the_vertical_axis_hand_computed(self):
        hp = sm.plane_homography(100, 0, 0, sm.rotation(0, 0, math.pi / 2), (0, 0, 1))
        x, y = sm.apply_h(hp, 1, 0)                                    # (1, 0) turns to (0, 1) at 1 m: pixel (0, 100)
        self.assertAlmostEqual(x, 0.0, places=9)
        self.assertAlmostEqual(y, 100.0, places=9)
        x, y = sm.apply_h(hp, 0, 1)                                    # (0, 1) turns to (-1, 0): pixel (-100, 0)
        self.assertAlmostEqual(x, -100.0, places=9)
        self.assertAlmostEqual(y, 0.0, places=9)
        hp = sm.plane_homography(100, 0, 0, sm.rotation(math.radians(30), 0, 0), (0, 0, 2))
        x, y = sm.apply_h(hp, 1, 0)                                    # camera coordinates (cos 30, 0, 2 - sin 30) = (0.8660254, 0, 1.5): pixel 100 * 0.8660254 / 1.5
        self.assertAlmostEqual(x, 57.73502692, places=6)
        self.assertAlmostEqual(y, 0.0, places=9)

    def test_corner_order_is_top_left_top_right_bottom_right_bottom_left(self):
        hp = sm.plane_homography(500, 320, 240, sm.rotation(0.2, 0.1, 0.3), (0.05, 0.02, 1.5))
        c = sm.corners_of(sm.tag_homography(hp, -0.1, -0.1, 0.2))
        area2 = sum(c[i][0] * c[(i + 1) % 4][1] - c[(i + 1) % 4][0] * c[i][1] for i in range(4))
        self.assertGreater(area2, 0, "the corners must run in the order of a tag read left to right, top to bottom (positive with y down)")

    def test_shoelace_hand_computed(self):
        self.assertEqual(sm.shoelace([(0, 0), (4, 0), (4, 3), (0, 3)]), 12.0)
        self.assertEqual(sm.shoelace([(0, 0), (4, 0), (0, 3)]), 6.0)


class DictionaryAndStrip(unittest.TestCase):
    def test_bits_are_read_with_the_first_bit_at_the_top_left(self):
        self.assertEqual(sm.dictionary_bits()[0], [(sm.DICTIONARY_INTS[0] >> (15 - i)) & 1 for i in range(16)])
        self.assertEqual(len(sm.dictionary_bits()), 4)
        self.assertEqual(int("".join(str(b) for b in sm.dictionary_bits()[1]), 2), sm.DICTIONARY_INTS[1])

    def test_turning_a_pattern_moves_the_top_left_cell_to_the_top_right(self):
        one = [1] + [0] * 15
        self.assertEqual(sm.rotate_bits(one), [0, 0, 0, 1] + [0] * 12)
        x = sm.dictionary_bits()[2]
        y = x
        for _ in range(4):
            y = sm.rotate_bits(y)
        self.assertEqual(y, x)
        flat_turned = [v for row in turned(to2d(x)) for v in row]
        self.assertEqual(sm.rotate_bits(x), flat_turned)                    # the module's index formula and the explicit coordinates agree

    def test_every_pattern_in_every_turn_is_far_from_every_other_and_from_a_plain_square(self):
        pats = sm.dictionary_bits()
        turns = []
        for pid, p in enumerate(pats):
            grid = to2d(p)
            for k in range(4):
                turns.append((pid, k, [v for row in grid for v in row]))
                grid = turned(grid)
        for a in range(len(turns)):
            for b in range(a + 1, len(turns)):
                self.assertGreaterEqual(hamming(turns[a][2], turns[b][2]), 5, f"pattern {turns[a][:2]} and {turns[b][:2]}")      # one error can never turn one into another
        for pid, k, bits in turns:
            self.assertGreaterEqual(hamming(bits, [0] * 16), 5)
            self.assertGreaterEqual(hamming(bits, [1] * 16), 5)

    def test_strip_geometry_scales_and_keeps_a_whole_cell(self):
        a, b = sm.strip_geometry(640), sm.strip_geometry(1600)
        self.assertEqual((a["cell"], a["n"]), (12, 18))
        self.assertEqual(b["cell"], 30)
        self.assertEqual(a["n"], 2 + 16)


class Drawing(unittest.TestCase):
    def test_a_black_tag_covers_exactly_the_area_of_the_polygon_of_its_corners(self):
        w, h = 200, 150
        hp = sm.plane_homography(0.9 * w, w / 2, h / 2, sm.rotation(math.radians(25), math.radians(10), math.radians(12)), (0.02, 0.05, 1.3))
        th = sm.tag_homography(hp, -0.2, -0.15, 0.4)
        corners = sm.corners_of(th)
        img = sm.render_reference(w, h, 255, [([1] * 16, th)], ss=4)                   # a plain black square: ring and all sixteen inner cells black
        covered = sum((255 - v) / 255.0 for v in img)
        want = sm.shoelace(corners)                                                    # a projective map takes a polygon to the polygon of the mapped corners
        self.assertGreater(want, 2000)
        self.assertAlmostEqual(covered / want, 1.0, delta=0.01)

    def test_reference_drawing_hand_computed_cells(self):
        pat = [1] + [0] * 15                                                           # only the top-left inner cell is black
        h = [60, 0, 10, 0, 60, 10, 0, 0, 1]                                            # a tag 60 px wide with its top-left corner at (10, 10): a cell is 10 px, the paper is 10 px wide
        img = sm.render_reference(100, 100, 128, [(pat, h)], ss=2)
        px = lambda x, y: img[y * 100 + x]                                             # noqa: E731
        self.assertEqual(px(15, 15), 0)                                                # ring cell, row 0 col 0
        self.assertEqual(px(25, 25), 0)                                                # inner cell row 1 col 1: black
        self.assertEqual(px(35, 25), 255)                                              # inner cell row 1 col 2: white
        self.assertEqual(px(65, 65), 0)                                                # ring cell, row 5 col 5
        self.assertEqual(px(5, 5), 255)                                                # paper: it reaches 10 px beyond the tag on every side, from 0 to 80
        self.assertEqual(px(2, 50), 255)
        self.assertEqual(px(85, 50), 128)                                              # beyond the paper (80 is the first background column): the background stays
        self.assertEqual(px(50, 90), 128)

    def test_the_plan_keeps_every_tag_inside_apart_and_clear_of_the_strip_over_a_long_camera_path(self):
        for args in ((640, 480, 30, 400, 10), (1600, 1200, 15, 90, 45)):
            plan = sm.make_plan(*args)                                                 # raises when a frame breaks a rule; the fast part of the path reaches scene time 3000
            self.assertEqual(len(plan["per_frame"]), args[3])
            self.assertEqual(len(plan["per_frame"][0]["subs"]), 1)
            self.assertEqual(len(plan["per_frame"][-1]["subs"]), 9)
            self.assertEqual(plan["per_frame"][0]["blur_px"], 0.0)
            self.assertGreater(plan["per_frame"][-1]["blur_px"], plan["per_frame"][args[4]]["blur_px"])           # the blur grows along the ramp
        extent = sm.blur_extent_px(sm.make_plan(640, 480, 30, 240, 120))
        self.assertEqual(extent["sharp"], 0.0)
        self.assertGreater(extent["blur"], 1.0)

    def test_the_plan_refuses_a_layout_that_leaves_the_picture_or_makes_two_tags_touch(self):
        saved = sm.SCENE_TAGS
        try:
            sm.SCENE_TAGS = ((0, -2.0, -0.18, 0.30), (1, 0.05, -0.22, 0.16), (2, 0.26, 0.10, 0.08))
            with self.assertRaises(ValueError):
                sm.make_plan(640, 480, 30, 4, 2)
            sm.SCENE_TAGS = ((0, -0.2, -0.18, 0.30), (1, 0.05, -0.22, 0.16), (2, 0.26, 0.10, 0.08))
            with self.assertRaises(ValueError):
                sm.make_plan(640, 480, 30, 4, 2)
        finally:
            sm.SCENE_TAGS = saved

    def test_truth_of_a_sharp_frame_is_the_corners_of_its_single_exposure(self):
        plan = sm.make_plan(640, 480, 30, 6, 6)
        fr = plan["per_frame"][3]
        for ti in range(3):
            corners = sm.corners_of(fr["subs"][0][ti])
            for k in range(4):
                self.assertAlmostEqual(fr["truth"][ti][2 * k], corners[k][0], places=6)
                self.assertAlmostEqual(fr["truth"][ti][2 * k + 1], corners[k][1], places=6)


class Numbers(unittest.TestCase):
    def test_describe_hand_computed(self):
        d = sm.describe(list(range(1, 11)))
        self.assertEqual((d["n"], d["mean"], d["median"], d["p95"], d["max"]), (10, 5.5, 5.5, 10.0, 10.0))     # nearest rank: ceil(0.95 * 10) = 10th value
        self.assertAlmostEqual(d["rms"], math.sqrt(38.5), places=9)                                              # (1 + 4 + ... + 100) / 10 = 38.5
        self.assertEqual(sm.describe([]), {"n": 0})
        self.assertEqual(sm.describe([0.25] * 20)["p95"], 0.25)

    @staticmethod
    def toy_plan():
        sq = [0, 0, 10, 0, 10, 10, 0, 10]
        frame = {"seg": 0, "ss": 3, "blur_px": 0.0, "subs": [], "truth": [sq, [v + 100 for v in sq]]}
        return {"sharp_frames": 2, "per_frame": [frame, copy.deepcopy(frame), dict(copy.deepcopy(frame), seg=1, blur_px=3.0)], "tags": [{"id": 0}, {"id": 1}]}

    def test_error_of_detections_hand_computed(self):
        plan = self.toy_plan()
        sq = [[0, 0], [10, 0], [10, 10], [0, 10]]
        shifted = [[x + 0.3, y + 0.4] for x, y in sq]                                  # every corner 0.5 px off (a 3-4-5 triangle)
        far = [[x + 100, y + 100] for x, y in sq]
        one_off = [[x + 100 + (3 if k == 0 else 0), y + 100 + (4 if k == 0 else 0)] for k, (x, y) in enumerate(sq)]       # one corner 5 px off
        records = [{"f": 0, "tags": [{"id": 0, "corners": shifted}]},                  # tag 1 is missed in frame 0
                   {"f": 1, "tags": [{"id": 0, "corners": sq}, {"id": 1, "corners": one_off}, {"id": 7, "corners": far}]},          # id 7 is nobody's
                   {"f": 1, "tags": []},                                               # the same frame twice
                   {"f": -1, "tags": []}, {"f": 99, "tags": []}]
        ev = sm.evaluate_detections(plan, records)
        self.assertEqual((ev["unreadable"], ev["unknown_frame"], ev["duplicate_frames"], ev["frames_with_number"]), (1, 1, 1, 2))
        self.assertEqual((ev["sharp.expected"], ev["sharp.found"]), (4, 3))
        self.assertAlmostEqual(ev["sharp.found_rate"], 0.75)
        self.assertAlmostEqual(ev["sharp.wrong_id_per_frame"], 0.5)                       # one wrong tag in two frames
        self.assertEqual(ev["sharp.error_px.n"], 12)
        self.assertAlmostEqual(ev["sharp.error_px.mean"], (4 * 0.5 + 5.0) / 12, places=9)
        self.assertAlmostEqual(ev["sharp.error_px.median"], 0.0)                       # sorted: seven 0, four 0.5, one 5
        self.assertAlmostEqual(ev["sharp.error_px.p95"], 5.0)
        self.assertAlmostEqual(ev["sharp.error_px.max"], 5.0)
        self.assertAlmostEqual(ev["sharp.tag0.error_px.mean"], 0.25, places=9)
        self.assertAlmostEqual(ev["sharp.tag1.found_rate"], 0.5)
        self.assertAlmostEqual(ev["sharp.tag0.edge_px"], 10.0)
        self.assertEqual(ev["blur.frames"], 0)

    def test_a_tag_read_with_its_corners_in_another_order_has_a_large_error(self):
        plan = self.toy_plan()
        sq = [[0, 0], [10, 0], [10, 10], [0, 10]]
        turned_corners = sq[1:] + sq[:1]                                              # right tag, corners one place on
        ev = sm.evaluate_detections(plan, [{"f": 0, "tags": [{"id": 0, "corners": turned_corners}]}])
        self.assertAlmostEqual(ev["sharp.error_px.median"], 10.0, places=9)           # each corner sits one side length (10 px) from its own, except the diagonal ones
        self.assertGreaterEqual(ev["sharp.error_px.max"], 10.0)

    def test_judged_uses_only_big_tags_and_the_sharp_part(self):
        plan = self.toy_plan()
        for fr in plan["per_frame"]:                                                  # make tag 1 a small tag (edge 2 px)
            fr["truth"][1] = [100, 100, 102, 100, 102, 102, 100, 102]
        sq = [[0, 0], [10, 0], [10, 10], [0, 10]]
        off = [[x + 1, y] for x, y in sq]
        records = [{"f": 0, "tags": [{"id": 0, "corners": off}, {"id": 1, "corners": [[0, 0]] * 4}]}, {"f": 1, "tags": [{"id": 0, "corners": sq}]},
                   {"f": 2, "tags": [{"id": 0, "corners": [[x + 50, y] for x, y in sq]}]}]            # frame 2 is in the blurred part: left out
        j = sm.judged(plan, records, 5.0)
        self.assertEqual((j["tags"], j["corners"]), (1, 8))
        self.assertAlmostEqual(j["median_px"], 0.5, places=9)                         # four errors of 1 and four of 0
        self.assertAlmostEqual(j["p95_px"], 1.0, places=9)
        self.assertAlmostEqual(j["found_rate"], 1.0)

    def test_errors_by_blur_bins_hand_computed(self):
        sq = [0, 0, 50, 0, 50, 50, 0, 50]                                              # a tag 50 px wide: big enough to be judged
        blurs = [0.0, 1.0, 3.0, 6.0, 9.0]
        plan = {"sharp_frames": 1, "tags": [{"id": 0}], "per_frame": [{"seg": 0 if i == 0 else 1, "blur_px": b, "truth": [sq]} for i, b in enumerate(blurs)]}
        pts = [[0, 0], [50, 0], [50, 50], [0, 50]]
        records = [{"f": i, "tags": [{"id": 0, "corners": [[x + 0.1 * i, y] for x, y in pts]}] if i != 3 else []} for i in range(5)]      # frame 3 (blur 6 px) is missed
        out = sm.errors_by_blur(plan, records)
        self.assertEqual([out[k]["frames"] for k in ("sharp", "le2", "2_4", "4_8", "gt8")], [1, 1, 1, 1, 1])
        self.assertAlmostEqual(out["4_8"]["found_rate"], 0.0)
        self.assertAlmostEqual(out["gt8"]["error_px_median"], 0.4, places=9)
        self.assertAlmostEqual(out["le2"]["error_px_median"], 0.1, places=9)

    def test_keyframes_from_a_hand_made_box(self):
        box = b"\x00\x00\x00\x20stss" + (0).to_bytes(4, "big") + (3).to_bytes(4, "big") + b"".join(n.to_bytes(4, "big") for n in (1, 31, 61))
        self.assertEqual(sm.sync_samples(b"xxxx" + box), [1, 31, 61])
        self.assertEqual(sm.keyframe_numbers(b"xxxx" + box, 90), {"count": 3, "max_gap_frames": 30})
        self.assertEqual(sm.keyframe_numbers(b"xxxx" + box, 100), {"count": 3, "max_gap_frames": 40})              # the last run ends with the file
        self.assertIsNone(sm.sync_samples(b"no such box here"))
        self.assertEqual(sm.keyframe_numbers(b"no such box here", 12), {"count": 12, "max_gap_frames": 1})

    def test_the_output_is_numbers_only(self):
        flat = {}
        sm.flatten("", {"a": {"b": 0.5, "c": True}, "d": 3}, flat)
        self.assertEqual(flat, {"a.b": 0.5, "a.c": 1, "d": 3})
        self.assertEqual(sm.format_lines(flat), ["a.b 0.5", "a.c 1", "d 3"])
        for bad in ({"x": "text"}, {"x": float("nan")}, {"x": float("inf")}, {"x": None}, {"bad name": 1}, {"x": [1]}):
            with self.assertRaises(ValueError, msg=str(bad)):
                sm.flatten("", bad, {})
        line = re.compile(r"[A-Za-z0-9_.]+ -?\d+(\.\d+)?(e[+-]?\d+)?")
        for text in sm.format_lines({"x": 1234567.891, "y": 1e-9, "z": 0.1 + 0.2}):
            self.assertRegex(text, line)

    def test_bar_flags_follow_the_bars(self):
        block = {"judged": {"tags": 2, "median_px": 0.2, "p95_px": 1.0, "found_rate": 1.0, "wrong_id_per_frame": 0.0}, "step": {"errors": {"frames_read_rate": 1.0}, "fps_wall": 40.0}}
        self.assertEqual(sm.bar_flags(block, True), {"median_error": 1, "p95_error": 1, "detect_rate": 1, "wrong_ids": 1, "frames_read": 1, "pipeline_fps": 1})
        bad = copy.deepcopy(block)
        bad["judged"].update(median_px=0.6, p95_px=2.0, found_rate=0.9, wrong_id_per_frame=0.1)
        bad["step"] = {"errors": {"frames_read_rate": 0.9}, "fps_wall": 10.0}
        self.assertEqual(sm.bar_flags(bad, True), {"median_error": 0, "p95_error": 0, "detect_rate": 0, "wrong_ids": 0, "frames_read": 0, "pipeline_fps": 0})
        none = copy.deepcopy(block)
        none["judged"]["tags"] = 0
        self.assertEqual(sm.bar_flags(none, False)["median_error"], 0)                  # no tag big enough to judge is not a pass


# ------------------------------------------------------------------------------------------------------------------------------------ the JavaScript, run by node
@NEEDS_NODE
class Detector(unittest.TestCase):
    def test_the_scripts_have_no_syntax_error(self):
        with tempfile.TemporaryDirectory(prefix="gw_spike_syntax_") as d:
            for name, src in (("detect.js", sm.DETECT_JS), ("page.js", sm.PAGE_JS), ("ping_worker.js", sm.PING_WORKER_JS)):
                (Path(d) / name).write_text(src, encoding="utf-8")
                r = subprocess.run([NODE, "--check", name], cwd=d, capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, name + ": " + r.stderr[-500:])

    def test_the_unit_square_to_quad_matrix_agrees_with_the_exact_solution(self):
        quads = [[[0, 0], [2, 0], [2, 2], [0, 2]], [[10, 20], [110, 30], [100, 140], [5, 120]], [[100, 100], [300, 120], [280, 260], [90, 310]]]
        got = node_run(QUAD_JS, {"quads": quads})
        for quad, h in zip(quads, got):
            for g, w in zip(h, fraction_square_to_quad(quad)):
                self.assertAlmostEqual(g, w, places=7)
        for k, (x, y) in enumerate(quads[1]):                                               # and it takes the unit square's corners to the quad's corners
            u, v = ((0, 0), (1, 0), (1, 1), (0, 1))[k]
            hh = got[1]
            d = hh[6] * u + hh[7] * v + hh[8]
            self.assertAlmostEqual((hh[0] * u + hh[1] * v + hh[2]) / d, x, places=7)
            self.assertAlmostEqual((hh[3] * u + hh[4] * v + hh[5]) / d, y, places=7)

    def test_the_javascript_drawing_agrees_with_the_independent_python_drawing(self):
        w, h = 200, 150
        pose = (math.radians(20), math.radians(10), math.radians(12), (0.0, 0.1, 2.0))
        plan = custom_plan(w, h, [([(0, -0.2, -0.2, 0.4)], pose)])
        th = plan["per_frame"][0]["subs"][0][0]
        for x, y in sm.paper_of(th):
            self.assertTrue(30 < y < h - 5 and 5 < x < w - 5, "the test tag has to sit clear of the number strip and the border")
        got = node_run(SCENE_JS, {"plan": plan, "flat_bg": 128, "want_grey": True, "frames": [0]})["grey"]
        want = sm.render_reference(w, h, 128, [(sm.dictionary_bits()[0], th)], ss=3)
        diffs = [abs(got[y * w + x] - want[y * w + x]) for y in range(24, h) for x in range(w)]                              # the rows below the strip
        self.assertLessEqual(max(diffs), 2)
        self.assertLess(sum(1 for d in diffs if d > 1) / len(diffs), 0.005)
        self.assertGreater(sum(1 for y in range(24, h) for x in range(w) if want[y * w + x] == 0), 500, "the test tag must really be drawn")

    def test_tags_are_found_where_the_truth_says_within_a_third_of_a_pixel(self):
        self.assertEqual(scene_problems(), [])

    def test_all_four_tags_in_all_turns_keep_their_own_corner_order(self):
        self.assertEqual(rotation_problems(), [])

    def test_the_frame_number_strip_round_trips(self):
        self.assertEqual(strip_problems(), [])

    def test_every_threshold_is_a_printed_parameter_and_each_one_is_wired(self):
        defaults = node_run("const D = require('./detect.js'); console.log(JSON.stringify(D.DEFAULTS));", {})
        self.assertGreaterEqual(len(defaults), 20)
        for k, v in defaults.items():
            self.assertIsInstance(v, (int, float), k)
        plan = sm.make_plan(640, 480, 30, 4, 4)
        base = node_run(SCENE_JS, {"plan": plan, "frames": [0]})["recs"][0]
        self.assertGreaterEqual(len(base["tags"]), 2)
        # each override makes the thing impossible (or, for the sizes, too strict) and the tags must then be gone: the parameter is really what the detector reads
        for name, value in (("minRingCells", 99), ("codeContrast", 500), ("edgeContrast", 500), ("maxBitErrors", -1), ("minSide", 500), ("minHullFill", 5.0), ("maxSideRatio", 0.5),
                            ("minEdgePoints", 500), ("minBlobArea", 10 ** 7), ("cornerShiftPx", -50)):
            got = node_run(SCENE_JS, {"plan": plan, "frames": [0], "options": {name: value}})["recs"][0]
            self.assertEqual(got["tags"], [], f"{name} = {value} should have stopped the detector")
        # and a harmless change leaves the answer as it was
        same = node_run(SCENE_JS, {"plan": plan, "frames": [0], "options": {"edgeSamplesMax": 60, "C": 12}})["recs"][0]
        self.assertEqual(same["tags"], base["tags"])

    def test_a_wall_without_tags_gives_no_tag_although_dark_shapes_are_examined(self):
        plan = custom_plan(640, 480, [([], (0.0, 0.0, 0.0, (0.0, 0.0, 2.0)))])
        got = node_run(SCENE_JS, {"plan": plan})["recs"][0]
        self.assertEqual(got["tags"], [])
        r = got["rejected"]
        self.assertGreaterEqual(r["shape"] + r["code"] + r["edge"], 3, "the dark squares and bars of the wall must have been looked at and turned down")

    def test_the_central_checks_fail_on_mutated_copies(self):
        src = sm.DETECT_JS
        # a half-pixel slip in the convention (index coordinates handed out as picture coordinates)
        half = mutate(src, "corners.push([p[0] + 0.5, p[1] + 0.5]);", "corners.push([p[0], p[1]]);")
        problems = scene_problems(half)
        self.assertTrue(any("median error" in p or "p95 error" in p for p in problems), problems)
        # corner order after a quarter turn read the wrong way round
        order = mutate(src, "const p = quad[(m - best.j + 4) % 4];", "const p = quad[(m + best.j) % 4];")
        self.assertNotEqual(rotation_problems(order), [])
        # a strip bit read the wrong way round
        flip = mutate(src, "idx = (idx << 1) | (val(c) < thr ? 1 : 0);", "idx = (idx << 1) | (val(c) < thr ? 0 : 1);")
        self.assertNotEqual(strip_problems(flip), [])
        # the judge itself: a truth that is wrong by half a pixel in x and y must be noticed in the real detector's answers
        self.assertNotEqual(scene_problems(truth_shift=0.5), [])
        self.assertEqual(scene_problems(truth_shift=0.0), [])


# ------------------------------------------------------------------------------------------------------------------------------------ the page and the server
class PageParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts, self.bad = [], []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        names = dict(attrs)
        if tag == "script":
            self.scripts.append(names.get("src"))
            self._in_script = True
        if tag in ("style", "link"):
            self.bad.append(f"<{tag}>")
        for k in names:
            if k.lower().startswith("on") or k.lower() == "style":
                self.bad.append(f"{tag} {k}=")

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.bad.append("inline script text")


class PageFollowsThePolicy(unittest.TestCase):
    def test_the_page_has_no_inline_script_style_or_handler(self):
        p = PageParser()
        p.feed(sm.PAGE_HTML)
        self.assertEqual(p.bad, [])
        self.assertEqual(p.scripts, ["detect.js", "page.js"])

    def test_the_scripts_use_no_outside_address_and_no_code_made_from_text(self):
        for name, src in (("DETECT_JS", sm.DETECT_JS), ("PAGE_JS", sm.PAGE_JS), ("PING_WORKER_JS", sm.PING_WORKER_JS)):
            self.assertIsNone(re.search(r"['\"`]\s*(?:https?|wss?|ftp)://", src), name + " names an address")
            for bad in (r"\beval\s*\(", r"new\s+Function\b", r"\bimportScripts\s*\(\s*[^\s)]", r"\bimport\s*\(", r"^\s*import\s", r"\bXMLHttpRequest\b", r"\bWebSocket\b", r"\bsendBeacon\b",
                        r"\bEventSource\b", r"\binnerHTML\b", r"document\.write", r"\blocalStorage\b", r"\bindexedDB\b"):
                self.assertIsNone(re.search(bad, src, re.M), f"{name}: {bad}")

    def test_the_python_file_imports_only_the_standard_library_and_late_the_programs_own_pieces(self):
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        std = set(sys.stdlib_module_names)
        late_ok = {"gazewake", "cdp", "fmp4"}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for n in names:
                    top = n.split(".")[0]
                    self.assertTrue(top in std or top in late_ok, f"line {node.lineno}: {n}")
        top_level = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        for node in top_level:
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for n in names:
                self.assertIn(n.split(".")[0], std | {"__future__"}, f"line {node.lineno}: {n} must be imported late, inside runtime()")


class ServerWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = sm.start_server(Path(HOME))
        cls.files = tempfile.TemporaryDirectory(prefix="gw_spike_files_")
        cls.clip = Path(cls.files.name) / "t.mp4"
        cls.clip.write_bytes(bytes(range(256)) * 4)                                      # 1024 bytes; no real video is needed to see the headers
        cls.srv.videos["t"] = cls.clip
        from gazewake import server
        cls.policy = server.CSP

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.files.cleanup()

    def get(self, path="", headers=None, method="GET", data=None):
        req = urllib.request.Request(self.srv.url + path, headers=headers or {}, method=method, data=data)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            try:
                return e.code, dict(e.headers), e.read()
            finally:
                e.close()

    def test_the_page_carries_the_real_policy_and_its_scripts_do_not(self):
        status, headers, body = self.get("")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Security-Policy"], self.policy)
        self.assertIn("script-src 'self'", self.policy)
        self.assertIn(b'src="detect.js"', body)
        for name in ("detect.js", "page.js", "ping_worker.js"):
            status, headers, body = self.get(name)
            self.assertEqual((status, headers["Content-Type"].split(";")[0], headers["X-Content-Type-Options"]), (200, "text/javascript", "nosniff"))
            self.assertNotIn("Content-Security-Policy", headers, "the real server sends no policy with a script; the spike has to measure under the same facts")
        status, headers, _ = self.get("ping_worker_csp.js")
        self.assertEqual(headers["Content-Security-Policy"], self.policy)
        status, headers, _ = self.get("control.html")
        self.assertEqual(status, 200)
        self.assertNotIn("Content-Security-Policy", headers, "the control page must be free of the policy, or it could not load a video from another origin")

    def test_the_video_is_served_with_the_real_range_answer(self):
        status, headers, body = self.get("video_t.mp4", {"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(headers["Content-Range"], "bytes 10-19/1024")
        self.assertEqual(body, bytes(range(10, 20)))
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        status, headers, body = self.get("video_t.mp4")
        self.assertEqual((status, len(body)), (200, 1024))
        self.assertEqual(self.get("video_nothing.mp4")[0], 404)

    def test_a_wrong_secret_address_is_refused_and_a_post_is_taken_only_where_expected(self):
        bad = self.srv.url.replace(self.srv.token, "x" * len(self.srv.token))
        try:
            urllib.request.urlopen(bad, timeout=20)
            self.fail("a wrong token must be refused")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 404)
            e.close()
        self.assertEqual(self.get("out/clip_a", method="POST", data=b"abc")[0], 204)
        self.assertEqual(self.srv.uploads.pop("clip_a"), b"abc")
        self.assertEqual(self.get("out/a/b", method="POST", data=b"abc")[0], 405)
        self.assertEqual(self.get("page.js", method="POST", data=b"abc")[0], 405)

    def test_nothing_was_written_to_the_programs_folder(self):
        self.assertEqual(os.listdir(HOME), [])


# ------------------------------------------------------------------------------------------------------------------------------------ not shipped
class NotShipped(unittest.TestCase):
    def test_the_release_zip_holds_nothing_of_the_spike(self):
        import make_release
        try:
            files, _left_out = make_release.collect(ROOT)
        except make_release.ReleaseError:
            files = None                                                          # the file list cannot be made just now; the zip below is the other look
        if files is not None:
            self.assertEqual([n for n in files if "spike_markers" in n or n.startswith(("tools/", "tests/"))], [])
        with tempfile.TemporaryDirectory(prefix="gw_spike_release_") as d:
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "make_release.py"), "--out", d], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", stdin=subprocess.DEVNULL, timeout=300)
            if r.returncode != 0:
                self.skipTest("the release could not be built just now (another change in progress?); the file list above was checked: " + (r.stdout + r.stderr)[-300:])
            import zipfile
            zips = list(Path(d).glob("GazeWake-*.zip"))
            self.assertEqual(len(zips), 1)
            with zipfile.ZipFile(zips[0]) as z:
                for name in z.namelist():
                    self.assertNotIn("spike_markers", name)
                    self.assertNotIn("/tools/", name)
                    self.assertNotIn("/tests/", name)
                    if name.endswith((".py", ".js", ".html", ".md", ".bat", ".css", ".json", ".txt")):
                        self.assertNotIn(b"spike_markers", z.read(name), name)

    def test_no_shipped_file_and_no_other_tool_or_test_mentions_the_spike(self):
        shipped = [p for p in (ROOT / "gazewake").rglob("*") if p.is_file() and p.suffix.lower() in {".py", ".js", ".html", ".css", ".md", ".json", ".txt", ".svg"} and "__pycache__" not in p.parts]
        shipped += [ROOT / "run_gazewake.py", ROOT / "Start_GazeWake.bat", ROOT / "README.md"]
        self.assertGreater(len(shipped), 20)
        for p in shipped:
            if p.is_file():
                self.assertNotIn("spike_markers", p.read_text(encoding="utf-8", errors="replace"), str(p.relative_to(ROOT)))
        others = [p for p in list((ROOT / "tools").glob("*.py")) + list((ROOT / "tests").glob("*.py")) if p.name not in ("spike_markers.py", "test_spike_markers.py")]
        for p in others:
            self.assertNotIn("spike_markers", p.read_text(encoding="utf-8", errors="replace"), p.name)

    def test_the_standard_library_guard_does_not_see_it(self):
        import test_stdlib_guard
        self.assertEqual([p for p in test_stdlib_guard.program_files(ROOT) if "spike" in p.name], [])
        self.assertEqual(TOOL.parent.name, "tools")


class Wording(unittest.TestCase):
    def test_the_texts_the_tool_can_print_pass_the_wording_lint(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                sm.main(["--help"])
            except SystemExit:
                pass
        flat = {}
        sm.flatten("", {"bar": sm.BARS, "x": {"tag0": {"error_px": {"median": 1.0}}, "meets": {"median_error": 1, "pipeline_fps": 1}, "csp": {"worker": {"module": {"started": 1}}},
                                               "taint": {"cross_origin_control": {"tainted": 1}}, "errors_by_blur": {"gt8": {"found_rate": 1.0}}}}, flat)
        texts = [sm.__doc__, buf.getvalue(), "Microsoft Edge was not found; give its path with --edge.", "the page did not hand over a recording", *flat.keys()]
        self.assertEqual(contract.check_banned_words(texts, where="spike"), [])
        self.assertEqual(contract.check_hedged([sm.__doc__, buf.getvalue()], where="spike"), [])


# ------------------------------------------------------------------------------------------------------------------------------------ Edge
@unittest.skipUnless(os.name == "nt" and BROWSER, "browser test: take the Edge lock, then run tools/run_tests.py --browser spike_markers (or set GAZEWAKE_BROWSER=1)")
class InEdge(unittest.TestCase):
    def test_a_short_run_prints_numbers_only_and_every_control_behaves(self):
        with tempfile.TemporaryDirectory(prefix="gw_spike_out_") as out:
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(TOOL), "--out", out, "--quick"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               stdin=subprocess.DEVNULL, timeout=900)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertEqual(r.stderr, "")
            self.assertEqual(sorted(p.name for p in Path(out).iterdir()), ["c640.frames.json", "c640.mp4"], "the run wrote something besides the clip")
        n = {}
        for line in r.stdout.splitlines():
            self.assertRegex(line, r"^[A-Za-z0-9_.]+ -?\d+(\.\d+)?(e[+-]?\d+)?$")
            k, v = line.split()
            n[k] = float(v)
        # the controls: each must behave as the facts say, or the measurements beside it mean nothing
        self.assertEqual(n["taint.cross_origin_control.video_loaded"], 1)
        self.assertEqual(n["taint.cross_origin_control.tainted"], 1)                      # a video from another origin DOES taint the canvas: the readback test can fail
        self.assertEqual(n["taint.same_origin.readback_ok"], 1)
        self.assertEqual(n["csp.worker.blob.started"], 0)                                 # a blob: worker is refused by the policy ...
        self.assertGreaterEqual(n["csp.worker.blob.worker_src_violations"], 1)
        self.assertEqual(n["csp.worker.module.started"], 1)                               # ... and a same-origin file worker is not
        self.assertEqual(n["csp.worker.classic.started"], 1)
        self.assertEqual(n["csp.worker.module.module_scope"], 1)                          # the "module" worker really ran as a module, the "classic" one as a classic script
        self.assertEqual(n["csp.worker.classic.module_scope"], 0)
        self.assertEqual(n["csp.other_origin_requests_from_page"], 0)                     # the page is held to connect-src ...
        self.assertEqual(n["csp.policy_connect_src_is_self"], 1)
        self.assertEqual(n["csp.other_origin_requests_from_worker_with_header"], 0)       # ... a worker whose script carries the policy as a header is too
        self.assertEqual(n["side_effects.home_entries_left"], 0)
        for key in ("detector.C", "detector.edgeContrast", "detector.minRingCells", "detector.maxBitErrors", "bar.median_error_px", "settings.without_disable_gpu_flag"):
            self.assertIn(key, n, "the thresholds have to be printed with the numbers")
        self.assertGreaterEqual(n["c640.step.errors.frames_read_rate"], 0.95)
        self.assertEqual(n["c640.step.errors.unreadable"], 0)
        self.assertLessEqual(n["c640.worker_vs_main.max_abs_diff_px"], 1e-6)
        for key in ("median_error", "p95_error", "detect_rate", "wrong_ids", "frames_read"):               # (what the program decodes: the same on every PC)
            self.assertEqual(n[f"c640.meets.{key}"], 1, key)
        # How fast the PC reads frames is a property of the PC and not of the program: the number must be PRINTED, finite and positive, and the flag must be a flag. The bar (at least
        # 15 frames a second) is reported for the person who runs the script; it is not asserted, or a slow or busy PC would turn this test red with the program correct.
        self.assertIn(n["c640.meets.pipeline_fps"], (0.0, 1.0))
        self.assertGreater(n["c640.step.fps_wall"], 0.0)
        self.assertEqual(n["c640.meets.pipeline_fps"] == 1.0, n["c640.step.fps_wall"] >= 15.0, "the flag has to follow the number and the bar")


if __name__ == "__main__":
    unittest.main(verbosity=2)
