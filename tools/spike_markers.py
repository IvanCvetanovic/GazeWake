"""Developer spike (NOT part of GazeWake, never shipped): can the browser find square black-and-white tags in the scene video, and how well?

    python -I -B -X utf8 tools/spike_markers.py --out "<scratch folder>" [--quick] [--no-big] [--gpu] [--reuse] [--edge "<msedge.exe>"]
    (--gpu only leaves out Edge's --disable-gpu flag; the run does not check whether a graphics card was used)

It exists to put numbers behind one question: could a later version of the Areas feature find tags in the scene video inside the browser, with code that
GazeWake writes itself (no library, no install)? Nothing in gazewake/ imports this file, the release zip does not contain it, and it writes only below
the folder given with --out (the clips, the plans and nothing else). It prints NUMBERS ONLY: one "name value" per line, no sentence and no verdict.
The names say what the number is (px = pixels, ms = milliseconds, fps = frames per second, rate = share between 0 and 1, n = a count).

What happens (all on MADE-UP pictures; no recording, no real video and no real person is involved):
  1. This file works out, in Python, where every tag is in every frame: a camera that turns and moves in front of a flat wall that carries three tags of
     different sizes (a known 3 x 3 homography per tag and frame, built from a pinhole camera). The corners of each tag in the picture follow from that
     matrix alone. That list is the TRUTH; the detector never sees it.
  2. A page, served by GazeWake's own server code (the same Handler, the same Content-Security-Policy string, the same Range answers for the video), draws
     those frames (anti-aliased, by inverse mapping of every pixel), burns the frame number into the picture as a strip of black and white cells, and
     records the canvas with MediaRecorder in headless Microsoft Edge. The first part of every clip is sharp, the second part is rendered with motion
     blur (several sub-exposures averaged). The recording is turned into a classic mp4 by tools/fmp4.py, as tools/make_synthetic_video.py does.
  3. Another page, under the same policy, measures: how fast a hidden <video> element is decoded (several ways of hiding it, several playback speeds,
     stepping from frame to frame), how fast frames are read back from a canvas (getImageData), whether that readback is allowed for a video that the
     local server serves (and, as a control that must fail, for a video from another origin), whether a same-origin Worker starts under the policy
     (module, classic, and a blob: Worker as a control that the policy must refuse), whether such a worker is held to the policy's connect-src, how long a
     message with a full frame takes, and the corner error in pixels of a minimal tag detector (written in this file, in JavaScript) on the ideal drawing
     and on the frames that came back through the video.
  Every frame that is read back is identified by the number burned into its pixels, never by the video clock, and the error is measured against the
  truth of step 1.

What is NOT in the numbers: real footage (blur and noise of a real camera, a wide-angle lens, another encoder, markers that are really there), a
published tag family (the 4 tags here use a 4 x 4 bit pattern invented for this file; it says nothing about the layout of tag36h11 or any other
family), and any third-party code (none was read, run or copied). What a library would still have to give, because this detector does not:
  * a published, error-correcting dictionary with its exact bit layout (here: 4 invented patterns, 1 bit corrected);
  * contour tracing and polygon fitting that survive occlusion, partial tags and a tag at the picture border (here: dark blobs, their convex hull, the
    four farthest hull corners; a blob that touches the picture border is dropped);
  * a camera model (undistortion of a wide-angle lens) and a pose or surface estimate from several tags;
  * tracking over time and a rule for a tag that is seen in some frames only;
  * decimation or other speed-ups for large pictures, and tests on blurred real footage.
The pass bars below were written down before any number was read; they are printed with the numbers (names starting "bar.") together with a 0 or 1
for each ("meets."). The detector's own thresholds are printed too ("detector.*"; the table DEFAULTS in the script) and were not changed after the first numbers were read.
"quality_total" and "quality_dropped" are the browser's own frame counters (getVideoPlaybackQuality); in this headless setting "dropped" is close to "total" while every
frame reached the frame callback, so they are printed but not used. "wrong_id" counts detections whose id is not one of the scene's tags.

Exit code 0 = the run finished, 1 = it could not finish (no Edge, no mp4 recording, a page that did not answer).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]

# ------------------------------------------------------------------------------------------------------------------------------------ pass bars
# Written down before the first number was read. A tag counts for the bars when its edge is at least MIN_EDGE_PX long in the picture.
BARS = {
    "min_edge_px": 40.0,              # tags smaller than this in the picture are reported but not judged
    "median_error_px": 0.5,           # median corner error of the sharp part, through the video
    "p95_error_px": 1.5,              # 95th percentile of the same
    "detect_rate": 0.95,              # share of the expected tags that were found (sharp part, through the video)
    "wrong_id_rate": 0.0,            # detections with an id that is not one of the scene's tags, per frame (sharp part); a repeated id is merged by the detector first
    "pipeline_fps_min": 15.0,         # frames per second of seek + draw + readback + detect on the biggest clip
    "frames_read_rate": 0.95,         # share of the frames of the video whose burned-in number could be read
}
SEED = 20260519
TAG_CELLS = 6                          # a tag is 6 x 6 cells: a black ring of cells and a 4 x 4 pattern inside
MARGIN = 1.0 / TAG_CELLS               # white paper around the tag, one cell wide
DICTIONARY_INTS = (29589, 11969, 19860, 42786)      # four invented 16-bit patterns, row-major, first bit = top-left cell, 1 = black. Checked in the tests
UNIT_CORNERS = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
# id, left, top, edge (metres, on the wall plane at z = 0)
SCENE_TAGS = ((0, -0.52, -0.18, 0.30), (1, 0.05, -0.22, 0.16), (2, 0.26, 0.10, 0.08))
STRIP_CELLS = 18                       # frame-number strip: a black reference cell, a white reference cell and 16 bits of the frame number


# ------------------------------------------------------------------------------------------------------------------------------------ geometry
def mat3_mul(a, b):
    """Product of two 3 x 3 matrices given as flat lists of 9 numbers (row-major)."""
    return [sum(a[3 * r + k] * b[3 * k + c] for k in range(3)) for r in range(3) for c in range(3)]


def mat3_inv(m):
    """Inverse of a flat 3 x 3 matrix (adjugate over determinant). ValueError for a singular matrix."""
    a, b, c, d, e, f, g, h, i = m
    cof = [e * i - f * h, -(d * i - f * g), d * h - e * g,
           -(b * i - c * h), a * i - c * g, -(a * h - b * g),
           b * f - c * e, -(a * f - c * d), a * e - b * d]
    det = a * cof[0] + b * cof[1] + c * cof[2]
    if abs(det) < 1e-18:
        raise ValueError("singular matrix")
    return [cof[0] / det, cof[3] / det, cof[6] / det, cof[1] / det, cof[4] / det, cof[7] / det, cof[2] / det, cof[5] / det, cof[8] / det]


def apply_h(h, x, y):
    """The point (x, y) moved by the homography h (flat 3 x 3): divide by the third coordinate."""
    w = h[6] * x + h[7] * y + h[8]
    if abs(w) < 1e-12:
        raise ValueError("point at infinity")
    return ((h[0] * x + h[1] * y + h[2]) / w, (h[3] * x + h[4] * y + h[5]) / w)


def rotation(yaw, pitch, roll):
    """Rotation matrix Rz(roll) * Ry(yaw) * Rx(pitch), angles in radians (flat, row-major)."""
    cy, sy, cp, sp, cr, sr = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch), math.cos(roll), math.sin(roll)
    rx = [1, 0, 0, 0, cp, -sp, 0, sp, cp]
    ry = [cy, 0, sy, 0, 1, 0, -sy, 0, cy]
    rz = [cr, -sr, 0, sr, cr, 0, 0, 0, 1]
    return mat3_mul(rz, mat3_mul(ry, rx))


def plane_homography(focal, cx, cy, rot, t):
    """Wall plane (X, Y metres, z = 0) to picture pixels for a pinhole camera: K * [r1 r2 t]; the picture centre is (cx, cy)."""
    k = [focal, 0, cx, 0, focal, cy, 0, 0, 1]
    m = [rot[0], rot[1], t[0], rot[3], rot[4], t[1], rot[6], rot[7], t[2]]          # [r1 r2 t] row by row: r1, r2 = first and second column of rot
    return mat3_mul(k, m)


def tag_homography(h_plane, left, top, edge):
    """Unit square of one tag ((0,0) = its top-left corner as printed, (1,1) = bottom-right) to picture pixels."""
    return mat3_mul(h_plane, [edge, 0, left, 0, edge, top, 0, 0, 1])


def corners_of(h):
    """The four corners of the tag's black outer edge in the picture, in the tag's own order: top-left, top-right, bottom-right, bottom-left."""
    return [apply_h(h, u, v) for u, v in UNIT_CORNERS]


def paper_of(h):
    """The corners of the white paper around the tag (one cell wider on every side)."""
    return [apply_h(h, u, v) for u, v in ((-MARGIN, -MARGIN), (1 + MARGIN, -MARGIN), (1 + MARGIN, 1 + MARGIN), (-MARGIN, 1 + MARGIN))]


def shoelace(points):
    """Area of a simple polygon from its corners."""
    n = len(points)
    return abs(sum(points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1] for i in range(n))) / 2.0


def camera_pose(s):
    """The camera at scene time s (in frames): angles in radians and the translation in metres. Smooth, with different periods, so that every tag is seen
    from many sides. Chosen so that all tags stay inside the picture (make_plan checks it for every frame)."""
    two_pi = 2.0 * math.pi
    yaw = math.radians(20.0) * math.sin(two_pi * s / 150.0)
    pitch = math.radians(10.0) * math.sin(two_pi * s / 110.0 + 1.0)
    roll = math.radians(14.0) * math.sin(two_pi * s / 190.0 + 2.0)
    t = (0.04 * math.sin(two_pi * s / 170.0), 0.03 * math.sin(two_pi * s / 130.0 + 0.5), 1.45 + 0.10 * math.sin(two_pi * s / 210.0))
    return yaw, pitch, roll, t


def dictionary_bits():
    """The four patterns as lists of 16 numbers (0 or 1), first entry = top-left interior cell, row by row."""
    return [[(v >> (15 - i)) & 1 for i in range(16)] for v in DICTIONARY_INTS]


def rotate_bits(bits):
    """A 4 x 4 pattern (16 numbers, row-major) turned a quarter turn clockwise: new[r][c] = old[3 - c][r]."""
    return [bits[(3 - c) * 4 + r] for r in range(4) for c in range(4)]


def strip_geometry(width):
    """Where the frame-number strip sits for a picture of this width (pixels). The same numbers go to the page in the plan."""
    scale = width / 640.0
    cell = max(6, int(round(12 * scale)))
    return {"x": int(round(8 * scale)) + 3, "y": int(round(8 * scale)) + 3, "cell": cell, "n": STRIP_CELLS}


def make_plan(width, height, fps, frames, sharp_frames, *, speed_from=2.0, speed_to=14.0, shutter=0.5, sub_k=9, ss=3, seed=SEED):
    """Everything the page needs to draw a clip, and the truth. Frames 0 .. sharp_frames-1 are sharp (one exposure, 3 x 3 samples per pixel). The others are
    blurred: the camera path runs faster per frame, from `speed_from` to `speed_to` times its sharp speed over the blurred frames, and `sub_k` sub-exposures
    spread over `shutter` of a frame time are averaged. Returns a dict; "per_frame"[i] = {"seg": 0 or 1, "ss": samples per pixel side, "blur_px": mean length
    in pixels that a tag corner travels during the exposure, "subs": [[9 numbers per tag] per sub-exposure], "truth": [[8 numbers] per tag]}.
    Raises ValueError when a tag leaves the picture, comes near the number strip or touches another tag in any frame (a clip with such a frame is no use)."""
    focal = 0.9 * width
    cx, cy = width / 2.0, height / 2.0
    strip = strip_geometry(width)
    box = (strip["x"] - 3, strip["y"] - 3, strip["x"] + strip["cell"] * strip["n"] + 3, strip["y"] + strip["cell"] + 3)
    edge_margin = 6.0 * width / 640.0
    n_blur = max(0, frames - sharp_frames)
    speeds = [speed_from + (speed_to - speed_from) * (k / max(1, n_blur - 1)) for k in range(n_blur)]
    times, s_now = [], float(sharp_frames)
    for i in range(frames):
        if i < sharp_frames:
            times.append(float(i))
        else:
            times.append(s_now)
            s_now += speeds[i - sharp_frames]

    def homographies(s):
        yaw, pitch, roll, t = camera_pose(s)
        hp = plane_homography(focal, cx, cy, rotation(yaw, pitch, roll), t)
        return [tag_homography(hp, left, top, edge) for (_id, left, top, edge) in SCENE_TAGS]

    per_frame = []
    for i in range(frames):
        blurred = i >= sharp_frames
        s0 = times[i]
        if blurred:
            ds = speeds[i - sharp_frames] * shutter                  # scene time covered by the shutter
            offsets = [(-0.5 + (k + 0.5) / sub_k) * ds for k in range(sub_k)]
        else:
            offsets = [0.0]
        subs = [homographies(s0 + o) for o in offsets]
        centre = homographies(s0)                                     # the truth is the camera at the middle of the exposure
        for sub in subs:
            for hh in sub:
                for x, y in paper_of(hh):
                    if not (edge_margin <= x <= width - edge_margin and edge_margin <= y <= height - edge_margin):
                        raise ValueError(f"frame {i}: a tag leaves the picture")
        truth, boxes = [], []
        for hh in centre:
            corners = corners_of(hh)
            truth.append([round(v, 9) for xy in corners for v in xy])
            paper = paper_of(hh)
            xs, ys = [p[0] for p in paper], [p[1] for p in paper]
            bb = (min(xs), min(ys), max(xs), max(ys))
            if not (bb[2] < box[0] or bb[0] > box[2] or bb[3] < box[1] or bb[1] > box[3]):
                raise ValueError(f"frame {i}: a tag touches the number strip")
            for other in boxes:
                if not (bb[2] + 2 < other[0] or bb[0] - 2 > other[2] or bb[3] + 2 < other[1] or bb[1] - 2 > other[3]):
                    raise ValueError(f"frame {i}: two tags touch")
            boxes.append(bb)
        travel = []
        for t in range(len(SCENE_TAGS)):
            a, b = corners_of(subs[0][t]), corners_of(subs[-1][t])
            travel.extend(math.hypot(a[k][0] - b[k][0], a[k][1] - b[k][1]) for k in range(4))
        per_frame.append({"seg": 1 if blurred else 0, "ss": 1 if blurred else ss, "blur_px": round(sum(travel) / len(travel), 6),
                          "subs": [[[round(v, 12) for v in hh] for hh in sub] for sub in subs], "truth": truth})
    return {"w": width, "h": height, "fps": fps, "frames": frames, "sharp_frames": sharp_frames, "seed": seed, "strip": strip,
            "dict": dictionary_bits(), "tags": [{"id": t[0], "edge_m": t[3]} for t in SCENE_TAGS], "per_frame": per_frame,
            "blur": {"speed_from": speed_from, "speed_to": speed_to, "shutter": shutter, "sub_k": sub_k}}


def blur_extent_px(plan):
    """Mean length in pixels that a tag corner travels during the exposure, per segment ({"sharp": 0.0, "blur": ...}), from the generator's own matrices."""
    lengths = [fr["blur_px"] for fr in plan["per_frame"] if fr["seg"] == 1]
    return {"sharp": 0.0, "blur": (sum(lengths) / len(lengths)) if lengths else 0.0}


# ------------------------------------------------------------------------------------------------------------------------------------ reference drawing
def tag_color(pattern, u, v):
    """Grey value of a tag at the tag coordinates (u, v): None outside the paper, 255 on the paper, 0 or 255 inside by the cell."""
    if u < -MARGIN or u > 1 + MARGIN or v < -MARGIN or v > 1 + MARGIN:
        return None
    if u < 0 or u > 1 or v < 0 or v > 1:
        return 255
    c = min(5, int(math.floor(u * 6)))
    r = min(5, int(math.floor(v * 6)))
    if r in (0, 5) or c in (0, 5):
        return 0
    return 0 if pattern[(r - 1) * 4 + (c - 1)] else 255


def render_reference(width, height, background, tags, ss=3):
    """A small, slow, independent drawing of tags on a flat background, for the tests: `tags` = [(pattern, h)] with h the unit-square homography.
    One exposure, ss x ss samples per pixel at the sample centres, a tag drawn over the pixels already there. Returns bytes (grey, row by row)."""
    img = [float(background)] * (width * height)
    for pattern, h in tags:
        inv = mat3_inv(h)
        paper = paper_of(h)
        x0, x1 = max(0, int(math.floor(min(p[0] for p in paper)))), min(width, int(math.ceil(max(p[0] for p in paper))) + 1)
        y0, y1 = max(0, int(math.floor(min(p[1] for p in paper)))), min(height, int(math.ceil(max(p[1] for p in paper))) + 1)
        for y in range(y0, y1):
            for x in range(x0, x1):
                cur = img[y * width + x]
                total = 0.0
                for sy in range(ss):
                    for sx in range(ss):
                        u, v = apply_h(inv, x + (sx + 0.5) / ss, y + (sy + 0.5) / ss)
                        c = tag_color(pattern, u, v)
                        total += cur if c is None else c
                img[y * width + x] = total / (ss * ss)
    return bytes(max(0, min(255, int(round(v)))) for v in img)


# ------------------------------------------------------------------------------------------------------------------------------------ numbers
def describe(values):
    """n, mean, median, p95 (nearest rank), max and rms of a list of numbers; {"n": 0} for an empty list."""
    v = sorted(float(x) for x in values)
    n = len(v)
    if not n:
        return {"n": 0}
    rank = max(1, math.ceil(0.95 * n))
    return {"n": n, "mean": sum(v) / n, "median": statistics.median(v), "p95": v[rank - 1], "max": v[-1], "rms": math.sqrt(sum(x * x for x in v) / n)}


def evaluate_detections(plan, records):
    """The corner error of detections against the generator's truth.
    records: [{"f": the frame number read from the picture (-1 = unreadable), "tags": [{"id": n, "corners": [[x, y] x 4]}]}].
    A detection is matched to the truth by its id (not by nearness); corner k is compared with truth corner k. Returns a flat dict of numbers:
      frames, unreadable, unknown_frame, duplicate_frames; per segment (sharp, blur): expected, found, found_rate, wrong_id_per_frame (detections whose id is not
      a tag of the scene, or that repeat an id within a frame; the detector merges repeats itself, so this counts wrong ids only);
      per segment and tag: edge_px (mean edge length of the truth), found_rate, error_px.<stat> over all four corners of all found tags."""
    out: dict = {}
    per_frame = plan["per_frame"]
    sharp_n = plan["sharp_frames"]
    ids = [t["id"] for t in plan["tags"]]
    seen_frames = set()
    errors = {}                                                         # (segment, tag index) -> list of corner errors
    found = {}
    expected = {}
    edges = {}
    wrong = {"sharp": 0, "blur": 0}
    frames_seg = {"sharp": 0, "blur": 0}
    unreadable = unknown = duplicates = 0
    for rec in records:
        f = rec["f"]
        if f < 0:
            unreadable += 1
            continue
        if f >= len(per_frame):
            unknown += 1
            continue
        if f in seen_frames:
            duplicates += 1
            continue
        seen_frames.add(f)
        seg = "sharp" if f < sharp_n else "blur"
        frames_seg[seg] += 1
        truth = per_frame[f]["truth"]
        got = {}
        for d in rec["tags"]:
            if d["id"] in got or d["id"] not in ids:
                wrong[seg] += 1
                continue
            got[d["id"]] = d["corners"]
        for ti, tid in enumerate(ids):
            key = (seg, ti)
            expected[key] = expected.get(key, 0) + 1
            tc = truth[ti]
            pts = [(tc[2 * k], tc[2 * k + 1]) for k in range(4)]
            edges.setdefault(key, []).append(sum(math.hypot(pts[k][0] - pts[(k + 1) % 4][0], pts[k][1] - pts[(k + 1) % 4][1]) for k in range(4)) / 4.0)
            if tid in got:
                found[key] = found.get(key, 0) + 1
                for k in range(4):
                    errors.setdefault(key, []).append(math.hypot(got[tid][k][0] - pts[k][0], got[tid][k][1] - pts[k][1]))
    out["frames_with_number"] = len(seen_frames)
    out["unreadable"] = unreadable
    out["unknown_frame"] = unknown
    out["duplicate_frames"] = duplicates
    for seg in ("sharp", "blur"):
        n_exp = sum(v for (s, _), v in expected.items() if s == seg)
        n_found = sum(v for (s, _), v in found.items() if s == seg)
        out[f"{seg}.frames"] = frames_seg[seg]
        out[f"{seg}.expected"] = n_exp
        out[f"{seg}.found"] = n_found
        out[f"{seg}.found_rate"] = (n_found / n_exp) if n_exp else 0.0
        out[f"{seg}.wrong_id_per_frame"] = (wrong[seg] / frames_seg[seg]) if frames_seg[seg] else 0.0
        every = [e for (s, _), es in errors.items() if s == seg for e in es]
        for k, v in describe(every).items():
            out[f"{seg}.error_px.{k}"] = v
        for ti, tid in enumerate(ids):
            key = (seg, ti)
            if key not in expected:
                continue
            out[f"{seg}.tag{tid}.edge_px"] = sum(edges[key]) / len(edges[key])
            out[f"{seg}.tag{tid}.found_rate"] = found.get(key, 0) / expected[key]
            for k, v in describe(errors.get(key, [])).items():
                out[f"{seg}.tag{tid}.error_px.{k}"] = v
    return out


def sync_samples(mp4: bytes):
    """The 1-based numbers of the key frames listed in the first 'stss' box of an mp4 that has one video track (None when the file lists no stss box, which
    means that every frame is a key frame). A plain scan for the box name: good for the files this tool makes, not a general mp4 reader."""
    at = mp4.find(b"stss")
    if at < 0:
        return None
    count = int.from_bytes(mp4[at + 8:at + 12], "big")
    return [int.from_bytes(mp4[at + 12 + 4 * i:at + 16 + 4 * i], "big") for i in range(count)]


def keyframe_numbers(mp4: bytes, frames: int):
    """{"count": key frames, "max_gap_frames": longest run of frames from one key frame to the next (the last one runs to the end of the file)}."""
    marks = sync_samples(mp4)
    if marks is None:
        return {"count": frames, "max_gap_frames": 1}
    gaps = [b - a for a, b in zip(marks, marks[1:] + [frames + 1])]
    return {"count": len(marks), "max_gap_frames": max(gaps) if gaps else frames}


def flatten(prefix, obj, out):
    """Nested dicts of numbers to {"a.b.c": number}. Booleans become 0 or 1; anything that is not a finite number is an error (the output is numbers only)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            flatten(f"{prefix}.{k}" if prefix else str(k), v, out)
        return
    if isinstance(obj, bool):
        obj = int(obj)
    if not isinstance(obj, (int, float)) or not math.isfinite(obj):
        raise ValueError(f"{prefix}: not a finite number ({obj!r})")
    if not re.fullmatch(r"[A-Za-z0-9_.]+", prefix):
        raise ValueError(f"bad name {prefix!r}")
    out[prefix] = obj


def format_lines(numbers):
    """'name value' lines (value with 6 significant digits)."""
    return [f"{k} {v:.6g}" if isinstance(v, float) else f"{k} {v}" for k, v in numbers.items()]


# ------------------------------------------------------------------------------------------------------------------------------------ the JavaScript
# One plain script: a page loads it with <script src>, a Worker loads it as its script (classic or module), node can require() it (tests/test_spike_markers.py).
DETECT_JS = r"""/* Developer spike, not part of GazeWake: drawing of the test tags, the frame-number strip and a minimal corner detector. */
(function (root) {
'use strict';
const now = (typeof performance !== 'undefined') ? () => performance.now() : () => Date.now();
const M = 1 / 6;                                       // the white paper around a tag is one cell wide (a tag is 6 x 6 cells)
const PAPER = [[-M, -M], [1 + M, -M], [1 + M, 1 + M], [-M, 1 + M]];
// Every threshold of the detector and of the number strip, in one place; the run prints them (names "detector.*"). Nothing here was changed after the first numbers were read.
const DEFAULTS = {
  C: 12,                  // a pixel is dark when it is this many grey levels below the mean of the window around it
  winDivisor: 8,          // that window is min(width, height) / winDivisor pixels wide (made odd)
  minSide: 12,            // a candidate whose shortest side is shorter than this (pixels) is dropped
  minBlobArea: 40,        // a dark blob with fewer pixels than this is dropped (and at least minSide squared / 2)
  maxSideRatio: 4,        // longest side over shortest side of a candidate at most this
  minHullFill: 0.85,      // the four-corner shape has to fill at least this share of the blob's convex hull
  edgeRadiusFrac: 0.05,   // edge search along the normal: this share of the side length ...
  edgeRadiusMin: 3,       // ... but not less than this many pixels ...
  edgeRadiusMax: 12,      // ... and not more than this many
  edgeStep: 0.25,         // step along the normal (pixels)
  edgeSamplesMin: 10,     // edge points taken along one side: half the side length, between these two numbers
  edgeSamplesMax: 60,
  edgeContrast: 40,       // an edge point needs this much grey-level difference between the dark and the light end of its search
  minEdgePoints: 5,       // fewest edge points on a side for a line fit
  outlierMinPx: 0.5,      // line fit: points farther than max(this, outlierSigmas x rms) from the line are dropped (twice)
  outlierSigmas: 2.5,
  cornerShiftPx: 3,       // a refined corner may lie this far from its first guess plus cornerShiftFrac of the longest side
  cornerShiftFrac: 0.08,
  codeContrast: 40,       // grey-level difference between the white paper and the black ring needed to read the cells
  minRingCells: 18,       // of the 20 ring cells at least this many have to read black
  maxBitErrors: 1,        // bits of the 4 x 4 pattern that may differ from a dictionary pattern
  stripContrast: 80,      // the number strip is read only when its white reference cell is this much brighter than its black one
};

function mulberry32(a) { return function () { a |= 0; a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

// ---- 3 x 3 matrices as flat arrays, row by row
function inv3(m) {
  const a = m[0], b = m[1], c = m[2], d = m[3], e = m[4], f = m[5], g = m[6], h = m[7], i = m[8];
  const A = e * i - f * h, B = -(d * i - f * g), C = d * h - e * g;
  const det = a * A + b * B + c * C;
  if (Math.abs(det) < 1e-18) throw new Error('singular');
  return [A / det, -(b * i - c * h) / det, (b * f - c * e) / det, B / det, (a * i - c * g) / det, -(a * f - c * d) / det, C / det, -(a * h - b * g) / det, (a * e - b * d) / det];
}
function apply3(m, x, y) { const w = m[6] * x + m[7] * y + m[8]; return [(m[0] * x + m[1] * y + m[2]) / w, (m[3] * x + m[4] * y + m[5]) / w]; }
// unit square -> quadrilateral (Heckbert): (0,0)->q0, (1,0)->q1, (1,1)->q2, (0,1)->q3
function squareToQuad(q) {
  const x0 = q[0][0], y0 = q[0][1], x1 = q[1][0], y1 = q[1][1], x2 = q[2][0], y2 = q[2][1], x3 = q[3][0], y3 = q[3][1];
  const dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3, dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
  let g = 0, h = 0;
  if (Math.abs(dx3) > 1e-12 || Math.abs(dy3) > 1e-12) { const den = dx1 * dy2 - dx2 * dy1; g = (dx3 * dy2 - dx2 * dy3) / den; h = (dx1 * dy3 - dx3 * dy1) / den; }
  return [x1 - x0 + g * x1, x3 - x0 + h * x3, x0, y1 - y0 + g * y1, y3 - y0 + h * y3, y0, g, h, 1];
}

// ---- the tags: grey value at tag coordinates (u, v); `cur` is what is already in the picture (returned outside the paper)
function cellColor(pat, u, v, cur) {
  if (u < -M || u > 1 + M || v < -M || v > 1 + M) return cur;
  if (u < 0 || u > 1 || v < 0 || v > 1) return 255;
  const c = Math.min(5, Math.floor(u * 6)), r = Math.min(5, Math.floor(v * 6));
  if (r === 0 || r === 5 || c === 0 || c === 5) return 0;
  return pat[(r - 1) * 4 + (c - 1)] ? 0 : 255;
}

// ---- the frame-number strip: cell 0 black, cell 1 white, then the 16 bits of the number, black = 1
function fillRect(rgba, w, x0, y0, ww, hh, v) { for (let y = y0; y < y0 + hh; y++) for (let x = x0; x < x0 + ww; x++) { const q = (y * w + x) * 4; rgba[q] = rgba[q + 1] = rgba[q + 2] = v; } }
function drawIndex(rgba, w, st, idx) {
  fillRect(rgba, w, st.x - 3, st.y - 3, st.cell * st.n + 6, st.cell + 6, 255);
  for (let c = 0; c < st.n; c++) {
    const black = c === 0 ? true : c === 1 ? false : ((idx >> (st.n - 1 - c)) & 1) === 1;
    fillRect(rgba, w, st.x + c * st.cell, st.y, st.cell, st.cell, black ? 0 : 255);
  }
}
function readIndex(rgba, w, st) {
  const q0 = Math.floor(st.cell / 4), q1 = st.cell - q0;
  const val = (c) => { let s = 0, n = 0; for (let y = st.y + q0; y < st.y + q1; y++) for (let x = st.x + c * st.cell + q0; x < st.x + c * st.cell + q1; x++) { const q = (y * w + x) * 4; s += rgba[q] + rgba[q + 1] + rgba[q + 2]; n += 3; } return s / n; };
  const b = val(0), wv = val(1);
  if (wv - b < DEFAULTS.stripContrast) return -1;
  const thr = (b + wv) / 2; let idx = 0;
  for (let c = 2; c < st.n; c++) idx = (idx << 1) | (val(c) < thr ? 1 : 0);
  return idx;
}

// ---- a made-up wall: a gentle gradient, soft blobs, fixed noise and a few dark shapes that are not tags
function makeBackground(w, h, seed) {
  const rnd = mulberry32(seed), f = new Float32Array(w * h), s = w / 640;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) f[y * w + x] = 150 + 30 * (x / w) - 20 * (y / h);
  for (let k = 0; k < 14; k++) {
    const cx = rnd() * w, cy = rnd() * h, r = (30 + rnd() * 70) * s, amp = (rnd() * 2 - 1) * 28;
    const x0 = Math.max(0, Math.floor(cx - 2 * r)), x1 = Math.min(w, Math.ceil(cx + 2 * r)), y0 = Math.max(0, Math.floor(cy - 2 * r)), y1 = Math.min(h, Math.ceil(cy + 2 * r));
    for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) f[y * w + x] += amp * Math.exp(-(((x - cx) * (x - cx) + (y - cy) * (y - cy)) / (r * r)));
  }
  const rects = [[0.08, 0.60, 0.07, 0.07, 0], [0.84, 0.66, 0.09, 0.035, 20], [0.74, 0.14, 0.05, 0.05, 35], [0.50, 0.92, 0.12, 0.03, 0], [0.32, 0.74, 0.045, 0.045, 12]];
  for (const r of rects) {
    const cx = r[0] * w, cy = r[1] * h, hw = r[2] * w / 2, hh = r[3] * w / 2, a = r[4] * Math.PI / 180, ca = Math.cos(a), sa = Math.sin(a), ext = Math.hypot(hw, hh);
    for (let y = Math.max(0, Math.floor(cy - ext)); y < Math.min(h, Math.ceil(cy + ext)); y++) for (let x = Math.max(0, Math.floor(cx - ext)); x < Math.min(w, Math.ceil(cx + ext)); x++) {
      const dx = x + 0.5 - cx, dy = y + 0.5 - cy, u = dx * ca + dy * sa, v = -dx * sa + dy * ca;
      if (Math.abs(u) <= hw && Math.abs(v) <= hh) f[y * w + x] = 30;
    }
  }
  const bg = new Uint8Array(w * h);
  for (let i = 0; i < w * h; i++) bg[i] = Math.max(0, Math.min(255, Math.round(f[i] + (rnd() * 2 - 1) * 3)));
  return bg;
}

// ---- one frame of the clip from the plan: background, the tags (inverse mapping, sub-exposures x samples per pixel), the number strip. Returns RGBA bytes.
function renderFrame(w, h, bg, plan, i) {
  const fr = plan.per_frame[i], subs = fr.subs, K = subs.length, ss = fr.ss, n = K * ss * ss;
  const rgba = new Uint8ClampedArray(w * h * 4);
  for (let p = 0, q = 0; p < w * h; p++, q += 4) { rgba[q] = rgba[q + 1] = rgba[q + 2] = bg[p]; rgba[q + 3] = 255; }
  for (let t = 0; t < plan.tags.length; t++) {
    const pat = plan.dict[plan.tags[t].id], inv = [];
    let x0 = w, y0 = h, x1 = 0, y1 = 0;
    for (let k = 0; k < K; k++) {
      inv.push(inv3(subs[k][t]));
      for (const c of PAPER) { const p = apply3(subs[k][t], c[0], c[1]); x0 = Math.min(x0, p[0]); y0 = Math.min(y0, p[1]); x1 = Math.max(x1, p[0]); y1 = Math.max(y1, p[1]); }
    }
    x0 = Math.max(0, Math.floor(x0)); y0 = Math.max(0, Math.floor(y0)); x1 = Math.min(w, Math.ceil(x1) + 1); y1 = Math.min(h, Math.ceil(y1) + 1);
    for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
      const base = (y * w + x) * 4, cur = rgba[base];
      let sum = 0;
      for (let k = 0; k < K; k++) {
        const m = inv[k];
        for (let sy = 0; sy < ss; sy++) for (let sx = 0; sx < ss; sx++) {
          const px = x + (sx + 0.5) / ss, py = y + (sy + 0.5) / ss, d = m[6] * px + m[7] * py + m[8];
          sum += cellColor(pat, (m[0] * px + m[1] * py + m[2]) / d, (m[3] * px + m[4] * py + m[5]) / d, cur);
        }
      }
      rgba[base] = rgba[base + 1] = rgba[base + 2] = sum / n;
    }
  }
  drawIndex(rgba, w, plan.strip, i);
  return rgba;
}

// ---------------------------------------------------------------------------------------------------------------------------- the minimal detector
// Pixel (i, j) has its centre at the index coordinates (i, j) here; the corners that come out are in picture coordinates, where the pixel covers [i, i+1] and
// its centre is i + 0.5 (the same convention the drawing and the truth use). The conversion is the single "+ 0.5" in finish().
function toGray(rgba, n) { const g = new Uint8Array(n); for (let i = 0, j = 0; i < n; i++, j += 4) g[i] = (rgba[j] * 77 + rgba[j + 1] * 151 + rgba[j + 2] * 28) >> 8; return g; }
function sample(g, w, h, x, y) {
  if (x < 0) x = 0; else if (x > w - 1.001) x = w - 1.001;
  if (y < 0) y = 0; else if (y > h - 1.001) y = h - 1.001;
  const x0 = x | 0, y0 = y | 0, fx = x - x0, fy = y - y0, i = y0 * w + x0;
  return (g[i] * (1 - fx) + g[i + 1] * fx) * (1 - fy) + (g[i + w] * (1 - fx) + g[i + w + 1] * fx) * fy;
}
// dark = clearly below the mean of the window around it (integral image)
function darkMask(g, w, h, win, C) {
  const W1 = w + 1, I = new Uint32Array(W1 * (h + 1));
  for (let y = 0; y < h; y++) { let row = 0; for (let x = 0; x < w; x++) { row += g[y * w + x]; I[(y + 1) * W1 + x + 1] = I[y * W1 + x + 1] + row; } }
  const r = win >> 1, mask = new Uint8Array(w * h);
  for (let y = 0; y < h; y++) {
    const y0 = Math.max(0, y - r), y1 = Math.min(h, y + r + 1);
    for (let x = 0; x < w; x++) {
      const x0 = Math.max(0, x - r), x1 = Math.min(w, x + r + 1), n = (x1 - x0) * (y1 - y0);
      const s = I[y1 * W1 + x1] - I[y0 * W1 + x1] - I[y1 * W1 + x0] + I[y0 * W1 + x0];
      if (g[y * w + x] * n < s - C * n) mask[y * w + x] = 1;
    }
  }
  return mask;
}
function convexHull(pts) {
  pts.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo = [], up = [];
  for (const p of pts) { while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], p) <= 0) lo.pop(); lo.push(p); }
  for (let i = pts.length - 1; i >= 0; i--) { const p = pts[i]; while (up.length >= 2 && cross(up[up.length - 2], up[up.length - 1], p) <= 0) up.pop(); up.push(p); }
  lo.pop(); up.pop();
  return lo.concat(up);
}
function area2(q) { let s = 0; for (let i = 0; i < q.length; i++) { const a = q[i], b = q[(i + 1) % q.length]; s += a[0] * b[1] - b[0] * a[1]; } return s; }
// four corners from a convex hull: the point farthest from the middle, the one farthest from that, then the farthest on each side of the line between them.
// The result runs in the order of a tag's corners (positive area2 in picture coordinates, y down).
function quadFromHull(hull) {
  if (hull.length < 4) return null;
  let cx = 0, cy = 0; for (const p of hull) { cx += p[0]; cy += p[1]; } cx /= hull.length; cy /= hull.length;
  const far = (ref) => { let best = null, bd = -1; for (const p of hull) { const d = (p[0] - ref[0]) * (p[0] - ref[0]) + (p[1] - ref[1]) * (p[1] - ref[1]); if (d > bd) { bd = d; best = p; } } return best; };
  const A = far([cx, cy]), C = far(A), ux = C[0] - A[0], uy = C[1] - A[1];
  let B = null, D = null, sb = 0, sd = 0;
  for (const p of hull) { const s = ux * (p[1] - A[1]) - uy * (p[0] - A[0]); if (s > sb) { sb = s; B = p; } if (s < sd) { sd = s; D = p; } }
  if (!B || !D) return null;
  const q = [A, B, C, D];
  return area2(q) < 0 ? [A, D, C, B] : q;
}
// dark blobs (4-connected) that do not touch the picture border -> their hulls
function blobs(mask, w, h, minArea, maxArea, st) {
  const seen = new Uint8Array(w * h), stack = new Int32Array(w * h), list = new Int32Array(w * h), out = [];
  for (let s = 0; s < w * h; s++) {
    if (!mask[s] || seen[s]) continue;
    let sp = 0, n = 0, border = false, miny = h, maxy = -1;
    stack[sp++] = s; seen[s] = 1;
    while (sp) {
      const p = stack[--sp]; list[n++] = p;
      const y = (p / w) | 0, x = p - y * w;
      if (y < miny) miny = y; if (y > maxy) maxy = y;
      if (x === 0 || y === 0 || x === w - 1 || y === h - 1) border = true;
      if (x > 0 && mask[p - 1] && !seen[p - 1]) { seen[p - 1] = 1; stack[sp++] = p - 1; }
      if (x < w - 1 && mask[p + 1] && !seen[p + 1]) { seen[p + 1] = 1; stack[sp++] = p + 1; }
      if (y > 0 && mask[p - w] && !seen[p - w]) { seen[p - w] = 1; stack[sp++] = p - w; }
      if (y < h - 1 && mask[p + w] && !seen[p + w]) { seen[p + w] = 1; stack[sp++] = p + w; }
    }
    if (n < minArea || n > maxArea) { st.size++; continue; }
    if (border) { st.border++; continue; }
    const rows = maxy - miny + 1, left = new Int32Array(rows).fill(w), right = new Int32Array(rows).fill(-1);
    for (let i = 0; i < n; i++) { const p = list[i], y = (p / w) | 0, x = p - y * w, r = y - miny; if (x < left[r]) left[r] = x; if (x > right[r]) right[r] = x; }
    const pts = [];
    for (let r = 0; r < rows; r++) if (right[r] >= 0) { pts.push([left[r], miny + r]); if (right[r] !== left[r]) pts.push([right[r], miny + r]); }
    out.push({ n, hull: convexHull(pts) });
  }
  return out;
}
// points where the grey level along the outward normal crosses the middle between dark and light, for one side of the coarse quadrilateral
function edgePoints(g, w, h, P, Q, cen, o) {
  const dx = Q[0] - P[0], dy = Q[1] - P[1], len = Math.hypot(dx, dy), ex = dx / len, ey = dy / len;
  let nx = ey, ny = -ex;
  if ((P[0] - cen[0]) * nx + (P[1] - cen[1]) * ny < 0) { nx = -nx; ny = -ny; }
  const r = Math.min(o.edgeRadiusMax, Math.max(o.edgeRadiusMin, o.edgeRadiusFrac * len)), step = o.edgeStep, ns = Math.round(2 * r / step) + 1;
  const m = Math.min(o.edgeSamplesMax, Math.max(o.edgeSamplesMin, Math.round(len / 2)));
  const pts = [], prof = new Float64Array(ns), a = Math.floor(ns / 4);
  for (let k = 0; k < m; k++) {
    const f = 0.12 + 0.76 * (k + 0.5) / m, sx = P[0] + f * dx, sy = P[1] + f * dy;
    for (let j = 0; j < ns; j++) { const t = -r + j * step; prof[j] = sample(g, w, h, sx + t * nx, sy + t * ny); }
    let dark = 0, light = 0;
    for (let j = 0; j < a; j++) { dark += prof[j]; light += prof[ns - 1 - j]; }
    dark /= a; light /= a;
    if (light - dark < o.edgeContrast) continue;
    const mid = (dark + light) / 2;
    for (let j = 0; j + 1 < ns; j++) {
      if (prof[j] < mid && prof[j + 1] >= mid) { const t = -r + (j + (mid - prof[j]) / (prof[j + 1] - prof[j])) * step; pts.push([sx + t * nx, sy + t * ny]); break; }
    }
  }
  return pts;
}
// total least squares line through points, dropping points that sit far from it (twice)
function fitLine(pts, o) {
  let cur = pts;
  for (let it = 0; it < 3; it++) {
    const n = cur.length;
    if (n < o.minEdgePoints) return null;
    let mx = 0, my = 0; for (const p of cur) { mx += p[0]; my += p[1]; } mx /= n; my /= n;
    let sxx = 0, sxy = 0, syy = 0; for (const p of cur) { const a = p[0] - mx, b = p[1] - my; sxx += a * a; sxy += a * b; syy += b * b; }
    const th = 0.5 * Math.atan2(2 * sxy, sxx - syy), dx = Math.cos(th), dy = Math.sin(th);
    const res = cur.map((p) => Math.abs(dx * (p[1] - my) - dy * (p[0] - mx)));
    let ss = 0; for (const v of res) ss += v * v;
    const line = { x: mx, y: my, dx, dy, rms: Math.sqrt(ss / n), n };
    if (it === 2) return line;
    const lim = Math.max(o.outlierMinPx, o.outlierSigmas * line.rms), keep = cur.filter((p, i) => res[i] <= lim);
    if (keep.length === n) return line;
    cur = keep;
  }
  return null;
}
function meet(a, b) {
  const den = a.dx * b.dy - a.dy * b.dx;
  if (Math.abs(den) < 1e-6) return null;
  const t = ((b.x - a.x) * b.dy - (b.y - a.y) * b.dx) / den;
  return [a.x + t * a.dx, a.y + t * a.dy];
}
function rot90(bits) { const o = new Array(16); for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) o[r * 4 + c] = bits[(3 - c) * 4 + r]; return o; }
function hamming(a, b) { let d = 0; for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) d++; return d; }
// the 36 cell centres and the white paper around, read through the homography of the refined corners
function readCells(g, w, h, quad) {
  const Hs = squareToQuad(quad), at = (u, v) => { const p = apply3(Hs, u, v); return sample(g, w, h, p[0], p[1]); };
  const cells = new Array(36); let dark = 0, nb = 0;
  for (let r = 0; r < 6; r++) for (let c = 0; c < 6; c++) {
    const v = at((c + 0.5) / 6, (r + 0.5) / 6); cells[r * 6 + c] = v;
    if (r === 0 || r === 5 || c === 0 || c === 5) { dark += v; nb++; }
  }
  const out = [[-1 / 12, 0.25], [-1 / 12, 0.75], [13 / 12, 0.25], [13 / 12, 0.75], [0.25, -1 / 12], [0.75, -1 / 12], [0.25, 13 / 12], [0.75, 13 / 12]];
  let light = 0; for (const o of out) light += at(o[0], o[1]);
  return { cells, dark: dark / nb, light: light / out.length };
}

function detect(rgba, w, h, dict, options) {
  const o = Object.assign({}, DEFAULTS, options || {}), t0 = now();
  const g = toGray(rgba, w * h), win = (Math.round(Math.min(w, h) / o.winDivisor)) | 1;
  const mask = darkMask(g, w, h, win, o.C), t1 = now();
  const st = { size: 0, border: 0, shape: 0, edge: 0, code: 0 };
  const found = blobs(mask, w, h, Math.max(o.minBlobArea, o.minSide * o.minSide / 2), w * h / 2, st), t2 = now();
  const tags = [];
  for (const b of found) {
    const coarse = quadFromHull(b.hull);
    if (!coarse) { st.shape++; continue; }
    const side = [0, 1, 2, 3].map((k) => Math.hypot(coarse[(k + 1) % 4][0] - coarse[k][0], coarse[(k + 1) % 4][1] - coarse[k][1]));
    const sMin = Math.min.apply(null, side), sMax = Math.max.apply(null, side);
    if (sMin < o.minSide || sMax > o.maxSideRatio * sMin || area2(coarse) / 2 < o.minHullFill * area2(b.hull) / 2) { st.shape++; continue; }
    const cen = [(coarse[0][0] + coarse[1][0] + coarse[2][0] + coarse[3][0]) / 4, (coarse[0][1] + coarse[1][1] + coarse[2][1] + coarse[3][1]) / 4];
    const lines = [];
    for (let k = 0; k < 4; k++) { const L = fitLine(edgePoints(g, w, h, coarse[k], coarse[(k + 1) % 4], cen, o), o); if (!L) break; lines.push(L); }
    if (lines.length < 4) { st.edge++; continue; }
    const quad = [];
    for (let k = 0; k < 4; k++) { const p = meet(lines[(k + 3) % 4], lines[k]); if (!p) break; quad.push(p); }
    if (quad.length < 4 || area2(quad) <= 0) { st.edge++; continue; }
    let far = 0; for (let k = 0; k < 4; k++) far = Math.max(far, Math.hypot(quad[k][0] - coarse[k][0], quad[k][1] - coarse[k][1]));
    if (far > o.cornerShiftPx + o.cornerShiftFrac * sMax) { st.edge++; continue; }
    const rc = readCells(g, w, h, quad);
    if (rc.light - rc.dark < o.codeContrast) { st.code++; continue; }
    const thr = (rc.dark + rc.light) / 2, bits = rc.cells.map((v) => (v < thr ? 1 : 0));
    let ring = 0; for (let r = 0; r < 6; r++) for (let c = 0; c < 6; c++) if ((r === 0 || r === 5 || c === 0 || c === 5) && bits[r * 6 + c]) ring++;
    if (ring < o.minRingCells) { st.code++; continue; }
    let inner = []; for (let r = 1; r < 5; r++) for (let c = 1; c < 5; c++) inner.push(bits[r * 6 + c]);
    let best = null;
    for (let id = 0; id < dict.length; id++) { let R = inner; for (let j = 0; j < 4; j++) { const d = hamming(R, dict[id]); if (!best || d < best.dist) best = { id, j, dist: d }; R = rot90(R); } }
    if (!best || best.dist > o.maxBitErrors) { st.code++; continue; }
    const corners = [];                                  // the tag's own corner m is the refined corner (m - j) mod 4; "+ 0.5": index coordinates -> picture coordinates
    for (let m = 0; m < 4; m++) { const p = quad[(m - best.j + 4) % 4]; corners.push([p[0] + 0.5, p[1] + 0.5]); }
    const dup = tags.findIndex((t) => t.id === best.id);
    const rec = { id: best.id, rot: best.j, bit_errors: best.dist, corners, edge_px: (side[0] + side[1] + side[2] + side[3]) / 4 };
    if (dup < 0) tags.push(rec); else if (rec.bit_errors < tags[dup].bit_errors) tags[dup] = rec;
  }
  const t3 = now();
  return { tags, rejected: st, blobs: found.length, ms: { gray_mask: t1 - t0, blobs: t2 - t1, refine_decode: t3 - t2, total: t3 - t0 } };
}

const api = { DEFAULTS, mulberry32, inv3, apply3, squareToQuad, cellColor, makeBackground, renderFrame, drawIndex, readIndex, detect, toGray, darkMask, quadFromHull, convexHull };
root.SpikeDetect = api;
if (typeof module !== 'undefined' && module.exports) module.exports = api;
if (typeof WorkerGlobalScope !== 'undefined' && typeof self !== 'undefined' && self instanceof WorkerGlobalScope) {
  self.onmessage = (e) => {
    const m = e.data;
    if (m.type === 'detect') {
      const t0 = now(), rgba = new Uint8ClampedArray(m.buf), det = api.detect(rgba, m.w, m.h, m.dict, m.opt);
      self.postMessage({ type: 'detected', seq: m.seq, f: api.readIndex(rgba, m.w, m.strip), tags: det.tags, detect_ms: det.ms.total, ms: now() - t0 });
    } else if (m.type === 'ping') {
      self.postMessage({ type: 'pong', n: m.n, bytes: m.buf ? m.buf.byteLength : 0 });
    }
  };
}
})(typeof self !== 'undefined' ? self : globalThis);
"""


# A tiny worker script that is valid as a classic and as a module worker (no import, no export): it says which of the two it runs as.
PING_WORKER_JS = r"""onmessage = (e) => {
  const m = e.data;
  if (m.type === 'hello') postMessage({ type: 'hello', module_scope: (() => { try { importScripts(); return false; } catch (err) { return true; } })(), offscreen: typeof OffscreenCanvas, bitmap: typeof createImageBitmap });
  else if (m.type === 'ping') postMessage({ type: 'pong', n: m.n, bytes: m.buf ? m.buf.byteLength : 0 });
  else if (m.type === 'fetch') fetch(m.url, { mode: 'no-cors' }).then(() => postMessage({ type: 'fetched', ok: true }), (err) => postMessage({ type: 'fetched', ok: false, name: err.name }));
};
"""

PAGE_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>marker spike</title></head>
<body><p>Developer measurement page: it draws and reads made-up tag pictures only.</p>
<script src="detect.js"></script><script src="page.js"></script></body></html>
"""

PAGE_JS = r"""(function () {
'use strict';
const D = window.SpikeDetect, now = () => performance.now();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function getJson(url) { const r = await fetch(url); if (!r.ok) throw new Error('GET ' + url + ' ' + r.status); return r.json(); }
const slim = (tags) => tags.map((t) => ({ id: t.id, corners: t.corners }));

// ---- drawing and recording the clip
async function make(o) {
  const plan = await getJson(o.plan), w = plan.w, h = plan.h;
  const cv = document.createElement('canvas'); cv.width = w; cv.height = h; document.body.appendChild(cv);
  const ctx = cv.getContext('2d'), bg = D.makeBackground(w, h, plan.seed);
  const mime = ['video/mp4;codecs=avc1.42E01E', 'video/mp4;codecs=avc1', 'video/mp4'].find((m) => window.MediaRecorder && MediaRecorder.isTypeSupported(m));
  if (!mime) throw new Error('this Edge records no mp4');
  const stream = cv.captureStream(0), track = stream.getVideoTracks()[0];
  const rec = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: o.bps });
  const chunks = []; rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
  const stopped = new Promise((r) => { rec.onstop = r; });
  const first = D.renderFrame(w, h, bg, plan, 0);
  ctx.putImageData(new ImageData(first, w, h), 0, 0);
  rec.start(1000);
  const t0 = now(), renderMs = []; let late = 0;
  for (let i = 0; i < plan.frames; i++) {
    const wait = t0 + (i * 1000) / plan.fps - now();
    if (wait > 1) await sleep(wait); else if (wait < -5) late++;
    const a = now(), rgba = i === 0 ? first : D.renderFrame(w, h, bg, plan, i);
    ctx.putImageData(new ImageData(rgba, w, h), 0, 0); renderMs.push(now() - a); track.requestFrame();
  }
  await sleep(500); rec.stop(); await stopped;
  const blob = new Blob(chunks, { type: mime });
  const r = await fetch('out/' + o.name, { method: 'POST', body: blob });
  if (!r.ok) throw new Error('upload ' + r.status);
  cv.remove();
  return { mime, bytes: blob.size, frames_drawn: plan.frames, late_frames: late, render_ms: renderMs, seconds: (now() - t0) / 1000 };
}

// ---- video helpers
function seekTo(v, t) {
  return new Promise((res) => {
    if (Math.abs(v.currentTime - t) < 1e-6) { res(true); return; }
    let done = false;
    const fin = (ok) => { if (done) return; done = true; clearTimeout(tm); v.removeEventListener('seeked', on); res(ok); };
    const on = () => fin(true), tm = setTimeout(() => fin(false), 8000);
    v.addEventListener('seeked', on); v.currentTime = t;
  });
}
async function loadVideo(url, how) {
  const v = document.createElement('video'); v.muted = true; v.preload = 'auto'; v.playsInline = true;
  if (how === 'display_none') v.style.display = 'none';
  else if (how === 'hidden_attr') v.hidden = true;
  else if (how === 'visibility_hidden') v.style.visibility = 'hidden';
  else if (how === 'offscreen_1px') Object.assign(v.style, { position: 'fixed', left: '-10px', top: '0', width: '1px', height: '1px', opacity: '0' });
  if (how !== 'detached') document.body.appendChild(v);
  v.src = url;
  await new Promise((res, rej) => {
    v.addEventListener('loadeddata', res, { once: true });
    v.addEventListener('error', () => rej(new Error('video error ' + (v.error && v.error.code))), { once: true });
    setTimeout(() => rej(new Error('load timeout')), 20000);
  });
  return v;
}
function release(v) { try { v.pause(); v.remove(); v.removeAttribute('src'); v.load(); } catch (e) { /* nothing to do */ } }

// ---- A. which ways of hiding the video still deliver frames, and can they be read back
async function hiding(url, plan) {
  const out = {};
  for (const how of ['detached', 'display_none', 'hidden_attr', 'visibility_hidden', 'offscreen_1px']) {
    const r = { loaded: 0, callbacks_1p2s: 0, readback_ok: 0, index_readable: 0 };
    try {
      const v = await loadVideo(url, how); r.loaded = 1;
      let calls = 0;
      const cb = () => { calls++; if (!v.paused && !v.ended) v.requestVideoFrameCallback(cb); };
      v.requestVideoFrameCallback(cb);
      await v.play(); await sleep(1200); v.pause(); r.callbacks_1p2s = calls;
      const cv = document.createElement('canvas'); cv.width = v.videoWidth; cv.height = v.videoHeight;
      const ctx = cv.getContext('2d', { willReadFrequently: true });
      ctx.drawImage(v, 0, 0);
      const img = ctx.getImageData(0, 0, cv.width, cv.height); r.readback_ok = 1;
      r.index_readable = D.readIndex(img.data, cv.width, plan.strip) >= 0 ? 1 : 0;
      release(v);
    } catch (e) { /* the numbers stay 0 */ }
    out[how] = r;
  }
  return out;
}

// ---- B. decode speed by playing at several speeds (no readback): distinct presented frames per wall second
async function playRates(url, rates) {
  const v = await loadVideo(url, 'display_none'), out = {};
  const run = async (rate) => {
    await seekTo(v, 0); v.playbackRate = rate;
    const seen = new Set(); let calls = 0;
    const cb = (t, md) => { calls++; seen.add(md.mediaTime); if (!v.ended) v.requestVideoFrameCallback(cb); };
    v.requestVideoFrameCallback(cb);
    const ended = new Promise((res) => v.addEventListener('ended', res, { once: true }));
    const t0 = now(); await v.play(); await Promise.race([ended, sleep(60000)]);
    const ms = now() - t0; v.pause();
    const q = v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality() : { totalVideoFrames: 0, droppedVideoFrames: 0 };
    return { ms, callbacks: calls, distinct: seen.size, quality_total: q.totalVideoFrames, quality_dropped: q.droppedVideoFrames };
  };
  await run(1);                                           // warm-up, dropped
  for (const rate of rates) out['rate' + String(rate).replace('.', 'p')] = Object.assign({ rate }, await run(rate));
  release(v);
  return out;
}

// ---- C. what a canvas read costs, for one frame that stays the same (draw and read separately), at the natural size and at half of it
function readbackBench(v) {
  const out = {}, W = v.videoWidth, H = v.videoHeight;
  for (const [key, cw, ch] of [['full', W, H], ['half', W >> 1, H >> 1]]) {
    out[key] = { width: cw, height: ch };
    for (const wrf of [true, false]) {
      const cv = document.createElement('canvas'); cv.width = cw; cv.height = ch;
      const ctx = cv.getContext('2d', { willReadFrequently: wrf }), draw = [], get = [];
      for (let i = 0; i < 40; i++) {
        const a = now(); ctx.drawImage(v, 0, 0, cw, ch); const b = now(); const img = ctx.getImageData(0, 0, cw, ch); const c = now();
        if (i >= 8 && img.data.length === cw * ch * 4) { draw.push(b - a); get.push(c - b); }
      }
      out[key][wrf ? 'frequent_true' : 'frequent_false'] = { draw_ms: draw, get_ms: get };
    }
  }
  return out;
}

// ---- D. the whole chain, frame by frame: seek, draw, read back, detect (here or in a Worker). The frame is identified by the number in its pixels.
async function pipeline(v, ptsMs, plan, worker) {
  const w = v.videoWidth, h = v.videoHeight, n = ptsMs.length, gap = 1000 / plan.fps;
  const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
  const ctx = cv.getContext('2d', { willReadFrequently: true });
  const recs = [], seek = [], draw = [], read = [], det = [], job = [];
  let pending = null, seekFailed = 0, seq = 0;
  const send = (img, t0) => new Promise((res) => {
    worker.onmessage = (e) => res(Object.assign({ job_ms: now() - t0 }, e.data));
    worker.postMessage({ type: 'detect', seq: seq++, buf: img.data.buffer, w, h, dict: plan.dict, strip: plan.strip }, [img.data.buffer]);
  });
  const t00 = now();
  for (let i = 0; i < n; i++) {
    const t = ((ptsMs[i] + (i + 1 < n ? ptsMs[i + 1] : ptsMs[i] + gap)) / 2) / 1000;
    const a = now(); const ok = await seekTo(v, t); const b = now();
    if (!ok) seekFailed++;
    ctx.drawImage(v, 0, 0); const c = now();
    const img = ctx.getImageData(0, 0, w, h); const d = now();
    seek.push(b - a); draw.push(c - b); read.push(d - c);
    if (!worker) {
      const f = D.readIndex(img.data, w, plan.strip), r = D.detect(img.data, w, h, plan.dict);
      recs.push({ f, tags: slim(r.tags) }); det.push(r.ms.total); job.push(now() - a);
    } else {
      if (pending) { const m = await pending; recs.push({ f: m.f, tags: slim(m.tags) }); det.push(m.detect_ms); job.push(m.job_ms); }
      pending = send(img, now());
    }
  }
  if (pending) { const m = await pending; recs.push({ f: m.f, tags: slim(m.tags) }); det.push(m.detect_ms); job.push(m.job_ms); }
  return { records: recs, seek_ms: seek, draw_ms: draw, read_ms: read, detect_ms: det, job_ms: job, wall_ms: now() - t00, seek_failed: seekFailed };
}

// ---- D2. jumps to places far from each other (a seeded choice of frames); the answer is checked against what the sequential pass read for the same frame
async function randomSeeks(v, ptsMs, plan, count) {
  const n = ptsMs.length, gap = 1000 / plan.fps, w = v.videoWidth, h = v.videoHeight, rnd = D.mulberry32(plan.seed + 7), out = [];
  const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
  const ctx = cv.getContext('2d', { willReadFrequently: true });
  for (let k = 0; k < count; k++) {
    const i = Math.floor(rnd() * n), t = ((ptsMs[i] + (i + 1 < n ? ptsMs[i + 1] : ptsMs[i] + gap)) / 2) / 1000;
    const a = now(); const ok = await seekTo(v, t); const b = now();
    ctx.drawImage(v, 0, 0); const img = ctx.getImageData(0, 0, w, h);
    out.push({ i, ms: b - a, f: D.readIndex(img.data, w, plan.strip), ok: ok ? 1 : 0 });
  }
  return out;
}

// ---- E. a real-time scan: every presented frame is drawn, read and searched inside the frame callback; frames that arrive meanwhile are missed
async function realtime(url, plan, rates) {
  const v = await loadVideo(url, 'display_none'), w = v.videoWidth, h = v.videoHeight, out = {};
  const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
  const ctx = cv.getContext('2d', { willReadFrequently: true });
  for (const rate of rates) {
    await seekTo(v, 0); v.playbackRate = rate;
    const seen = new Set(); let calls = 0, busy = 0;
    const cb = () => {
      calls++; const a = now();
      ctx.drawImage(v, 0, 0); const img = ctx.getImageData(0, 0, w, h);
      const f = D.readIndex(img.data, w, plan.strip); D.detect(img.data, w, h, plan.dict); if (f >= 0) seen.add(f);
      busy += now() - a; if (!v.ended) v.requestVideoFrameCallback(cb);
    };
    v.requestVideoFrameCallback(cb);
    const ended = new Promise((res) => v.addEventListener('ended', res, { once: true }));
    const t0 = now(); await v.play(); await Promise.race([ended, sleep(120000)]); v.pause();
    out['rate' + String(rate).replace('.', 'p')] = { rate, wall_ms: now() - t0, callbacks: calls, distinct_frames: seen.size, busy_ms: busy };
  }
  release(v);
  return out;
}

// ---- F. the ideal drawing, straight into the detector (no video, no codec)
async function ideal(plan) {
  const w = plan.w, h = plan.h, bg = D.makeBackground(w, h, plan.seed), recs = [], render = [], det = [];
  for (let i = 0; i < plan.frames; i++) {
    const a = now(), rgba = D.renderFrame(w, h, bg, plan, i), b = now();
    const f = D.readIndex(rgba, w, plan.strip), r = D.detect(rgba, w, h, plan.dict);
    recs.push({ f, tags: slim(r.tags) }); render.push(b - a); det.push(r.ms.total);
    if (i % 8 === 7) await sleep(0);
  }
  return { records: recs, render_ms: render, detect_ms: det };
}

// ---- G. Workers under the page's policy, and whether a worker is held to the policy's connect-src
async function workerFacts(pingUrl, otherUrl, w, h) {
  const out = { start: {} };
  const kinds = {
    module: () => new Worker(pingUrl, { type: 'module' }),
    classic: () => new Worker(pingUrl),
    blob: () => new Worker(URL.createObjectURL(new Blob(['postMessage({type:"hello"})'], { type: 'text/javascript' }))),
  };
  for (const k of Object.keys(kinds)) {
    const viol = [], onViol = (e) => viol.push(e.violatedDirective);
    document.addEventListener('securitypolicyviolation', onViol);
    const r = { started: 0, module_scope: 0, offscreen_canvas: 0, image_bitmap: 0, exception: 0 };
    try {
      const wk = kinds[k]();
      const msg = await new Promise((res) => { wk.onmessage = (e) => res(e.data); wk.onerror = () => res(null); wk.postMessage({ type: 'hello' }); setTimeout(() => res(null), 4000); });
      if (msg && msg.type === 'hello') { r.started = 1; r.module_scope = msg.module_scope ? 1 : 0; r.offscreen_canvas = msg.offscreen === 'function' ? 1 : 0; r.image_bitmap = msg.bitmap === 'function' ? 1 : 0; }
      wk.terminate();
    } catch (e) { r.exception = 1; }
    await sleep(80); document.removeEventListener('securitypolicyviolation', onViol);
    r.violation_events = viol.length; r.worker_src_violations = viol.filter((d) => d.indexOf('worker-src') === 0 || d.indexOf('script-src') === 0 || d.indexOf('child-src') === 0).length;
    out.start[k] = r;
  }
  const wk = new Worker(pingUrl);
  const call = (msg, transfer) => new Promise((res) => { wk.onmessage = (e) => res(e.data); wk.postMessage(msg, transfer || []); });
  await call({ type: 'ping', n: -1 });
  const ping = [];
  for (let i = 0; i < 40; i++) { const a = now(); await call({ type: 'ping', n: i }); ping.push(now() - a); }
  out.ping_ms = ping;
  for (const [label, size] of [['small', w * h * 4], ['big', 1600 * 1200 * 4]]) {            // a frame of the clip's own size, and a frame of 1600 x 1200 pixels
    const copy = [], xfer = [];
    for (let i = 0; i < 12; i++) { const buf = new ArrayBuffer(size), a = now(); await call({ type: 'ping', n: i, buf }); copy.push(now() - a); }
    for (let i = 0; i < 12; i++) { const buf = new ArrayBuffer(size), a = now(); await call({ type: 'ping', n: i, buf }, [buf]); xfer.push(now() - a); }
    out['copy_ms_' + label] = copy; out['transfer_ms_' + label] = xfer; out['message_bytes_' + label] = size;
  }
  let pageResolved = 1;
  try { await fetch(otherUrl + 'ping_page', { mode: 'no-cors' }); } catch (e) { pageResolved = 0; }
  const wf = await call({ type: 'fetch', url: otherUrl + 'ping_worker' });
  out.page_fetch_resolved = pageResolved; out.worker_fetch_resolved = wf.ok ? 1 : 0;
  wk.terminate();
  const wk2 = new Worker(pingUrl.replace('.js', '_csp.js'));             // the same script, served with the policy as its own header
  const wf2 = await new Promise((res) => { wk2.onmessage = (e) => res(e.data); wk2.postMessage({ type: 'fetch', url: otherUrl + 'ping_worker_csp' }); setTimeout(() => res({ ok: false }), 5000); });
  out.worker_with_header_fetch_resolved = wf2.ok ? 1 : 0;
  wk2.terminate();
  return out;
}

function timerStep() {
  let best = Infinity;
  for (let i = 0; i < 20000; i++) { const a = performance.now(), d = performance.now() - a; if (d > 0 && d < best) best = d; }
  return best === Infinity ? 0 : best;
}

async function measure(o) {
  const plan = await getJson(o.plan), res = {};
  res.env = { timer_step_ms: timerStep(), hardware_threads: navigator.hardwareConcurrency || 0, cross_origin_isolated: window.crossOriginIsolated ? 1 : 0, has_frame_callback: ('requestVideoFrameCallback' in HTMLVideoElement.prototype) ? 1 : 0,
    has_offscreen_canvas: typeof OffscreenCanvas === 'function' ? 1 : 0, has_video_decoder: typeof VideoDecoder === 'function' ? 1 : 0, user_agent: navigator.userAgent };
  res.detector = D.DEFAULTS;
  res.ideal = await ideal(plan);
  const v = await loadVideo(o.video, 'display_none');
  res.video = { width: v.videoWidth, height: v.videoHeight, duration_s: v.duration };
  if (o.hiding) res.hiding = await hiding(o.video, plan);
  res.playback = await playRates(o.video, o.rates);
  res.readback = readbackBench(v);
  res.step = await pipeline(v, o.pts_ms, plan, null);
  const wk = new Worker('detect.js');
  res.step_worker = await pipeline(v, o.pts_ms, plan, wk);
  wk.terminate();
  res.random = await randomSeeks(v, o.pts_ms, plan, 30);
  release(v);
  res.realtime = await realtime(o.video, plan, o.realtime_rates);
  if (o.workers) res.workers = await workerFacts('ping_worker.js', o.other_origin, plan.w, plan.h);
  return res;
}

// the control page (served WITHOUT the policy): a video from another origin that sends no permission header must taint the canvas
async function taintControl(url) {
  const r = { video_loaded: 0, drew: 0, tainted: 0, other_error: 0 };
  try {
    const v = await loadVideo(url, 'display_none'); r.video_loaded = 1;
    const cv = document.createElement('canvas'); cv.width = v.videoWidth; cv.height = v.videoHeight;
    const ctx = cv.getContext('2d'); ctx.drawImage(v, 0, 0); r.drew = 1;
    try { ctx.getImageData(0, 0, 4, 4); } catch (e) { if (e.name === 'SecurityError') r.tainted = 1; else r.other_error = 1; }
    release(v);
  } catch (e) { /* the numbers stay 0 */ }
  return r;
}

window.__spike = { ready: true, make, measure, taintControl };
})();
"""


# ------------------------------------------------------------------------------------------------------------------------------------ runtime pieces
class SpikeError(Exception):
    """The run could not finish. The message is one plain sentence."""


def runtime():
    """The pieces that need GazeWake's own server code and the DevTools client. Imported late so that this file can be imported (by the tests) without them."""
    for p in (str(ROOT), str(TOOLS)):
        if p not in sys.path:
            sys.path.insert(0, p)
    from gazewake import server, zipmember  # noqa: E402
    import cdp  # noqa: E402
    import fmp4  # noqa: E402
    return server, zipmember, cdp, fmp4


def start_server(home: Path):
    """GazeWake's own server code with the routes of this spike: the page (with the real Content-Security-Policy string), its scripts, the plans, the videos (with the
    real Range answer), a route that takes the recording from the page, and one page WITHOUT the policy for the control. Nothing is written below `home`."""
    server, zipmember, _cdp, _fmp4 = runtime()
    max_upload = 200_000_000

    class Handler(server.Handler):
        def _handle(self, method):
            self._headers_sent = False
            try:
                rest = self._resolve()
                if rest is None:
                    return
                head = method == "HEAD"
                if method == "POST" and re.fullmatch(r"out/[A-Za-z0-9_]{1,40}", rest):
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0 or n > max_upload:
                        raise server.HttpError(413)
                    self.server.uploads[rest[4:]] = self.rfile.read(n)
                    return self._send(204)
                if method not in ("GET", "HEAD"):
                    raise server.HttpError(405)
                if rest in self.server.assets:
                    body, ctype = self.server.assets[rest]
                    return self._send(200, body, ctype, head_only=head, app_page=ctype.startswith("text/html"))
                if rest == "ping_worker_csp.js":                         # the worker script again, with the policy as a header of its own (the real server sends none with a script)
                    return self._send(200, PING_WORKER_JS.encode("utf-8"), "text/javascript; charset=utf-8", {"Content-Security-Policy": server.CSP}, head_only=head)
                if rest == "control.html":                               # no Content-Security-Policy: the control page must be free to load a video from another origin
                    body = PAGE_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    if not head:
                        self.wfile.write(body)
                    return
                m = re.fullmatch(r"video_([A-Za-z0-9_]{1,40})\.mp4", rest)
                if m and m.group(1) in self.server.videos:
                    path = self.server.videos[m.group(1)]
                    return self._video(zipmember.StoredMember(zip_path=str(path), name=path.name, offset=0, size=path.stat().st_size), head)
                raise server.HttpError(404)
            except server.HttpError as e:
                self._error(e.status, method == "HEAD", e.message, dict(e.headers), e.fields)

    srv = server.GazeWakeServer([], port=0, annotations_dir=Path(home) / "annotations")
    srv.RequestHandlerClass = Handler
    srv.assets = {"": (PAGE_HTML.encode("utf-8"), "text/html; charset=utf-8"), "detect.js": (DETECT_JS.encode("utf-8"), "text/javascript; charset=utf-8"),
                  "page.js": (PAGE_JS.encode("utf-8"), "text/javascript; charset=utf-8"), "ping_worker.js": (PING_WORKER_JS.encode("utf-8"), "text/javascript; charset=utf-8")}
    srv.videos = {}
    srv.uploads = {}
    srv.start_in_thread()
    return srv


def start_other_origin(video_path: Path):
    """A second local server (another port = another origin) that sends NO permission header and no cross-origin protection. It serves the clip, and counts
    the requests to /ping_page and /ping_worker, which is how the run learns whether the page or a worker was held back by connect-src."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    data = video_path.read_bytes()

    class Other(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path.startswith("/ping_"):
                name = self.path[1:]
                self.server.hits[name] = self.server.hits.get(name, 0) + 1
                body, status, extra = b"ok", 200, {}
            elif self.path == "/v.mp4":
                m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
                if m:
                    a = int(m.group(1))
                    b = min(int(m.group(2)), len(data) - 1) if m.group(2) else len(data) - 1
                    if a >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(data)}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body, status, extra = data[a:b + 1], 206, {"Content-Range": f"bytes {a}-{b}/{len(data)}"}
                else:
                    body, status, extra = data, 200, {}
                extra["Content-Type"] = "video/mp4"
                extra["Accept-Ranges"] = "bytes"
            else:
                body, status, extra = b"", 404, {}
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

    class Quiet(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):                  # the browser closes a video request now and then (a seek); that is not worth a line
            if not isinstance(sys.exc_info()[1], OSError):
                super().handle_error(request, client_address)

    srv = Quiet(("127.0.0.1", 0), Other)
    srv.hits = {}
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


CLIPS = (
    {"name": "c640", "w": 640, "h": 480, "fps": 30, "seconds": 8, "bps": 2_500_000},
    {"name": "c1600", "w": 1600, "h": 1200, "fps": 15, "seconds": 6, "bps": 8_000_000},
)
QUICK_CLIP = {"name": "c640", "w": 640, "h": 480, "fps": 30, "seconds": 3, "bps": 2_500_000}
WARMUP = 5                                       # frames at the start of each timing series that are left out of its statistics
PLAYBACK_RATES = [1, 2, 4, 8]
REALTIME_RATES = [1, 2]


def clip_plan(cfg):
    frames = int(cfg["seconds"] * cfg["fps"])
    return make_plan(cfg["w"], cfg["h"], cfg["fps"], frames, frames // 2)


def make_clip(edge, srv, cfg, out_dir: Path, fmp4):
    """Record the clip in Edge, turn it into a classic mp4, and write <name>.mp4 and <name>.frames.json (container time stamps) below out_dir.
    Returns (plan, pts_ms, facts)."""
    name = cfg["name"]
    plan = clip_plan(cfg)
    srv.assets[f"plan_{name}.json"] = (json.dumps(plan, separators=(",", ":")).encode("utf-8"), "application/json")
    page = edge.new_page()
    try:
        page.navigate(srv.url)
        page.wait_for("window.__spike && window.__spike.ready === true", 20)
        facts = page.evaluate("window.__spike.make(" + json.dumps({"plan": f"plan_{name}.json", "name": name, "bps": cfg["bps"]}) + ")", await_promise=True, timeout=cfg["seconds"] + 600)
    finally:
        page.close()
    data = srv.uploads.pop(name, None)
    if not data:
        raise SpikeError("the page did not hand over a recording")
    classic, pts_ms = fmp4.remux(data)
    (out_dir / f"{name}.mp4").write_bytes(classic)
    (out_dir / f"{name}.frames.json").write_text(json.dumps({"fps": cfg["fps"], "pts_ms": pts_ms, "frames_drawn": facts["frames_drawn"], "late_frames": facts["late_frames"],
                                                             "render_ms": facts["render_ms"], "recorded_bytes": facts["bytes"]}), encoding="utf-8")
    return plan, pts_ms, facts


def load_clip(cfg, out_dir: Path):
    """The plan (made again from the same numbers) and the container time stamps of a clip made by an earlier run with the same settings."""
    side = json.loads((out_dir / f"{cfg['name']}.frames.json").read_text(encoding="utf-8"))
    return clip_plan(cfg), side["pts_ms"], {"frames_drawn": side["frames_drawn"], "late_frames": side["late_frames"], "render_ms": side["render_ms"], "bytes": side["recorded_bytes"]}


def series(values, skip=WARMUP):
    """describe() of a timing series without its warm-up frames."""
    return describe(values[skip:] if len(values) > skip + 3 else values)


def judged(plan, records, min_edge_px):
    """The tags that the bars are applied to (mean edge of at least min_edge_px in the picture) and their numbers in the SHARP part: tags, n corners, median and
    p95 corner error, share found, wrong tags per frame."""
    ev = evaluate_detections(plan, records)
    ids = [t["id"] for t in plan["tags"]]
    big = [i for i, tid in enumerate(ids) if ev.get(f"sharp.tag{tid}.edge_px", 0.0) >= min_edge_px]
    errs, expected, found = [], 0, 0
    seen = set()
    for rec in records:
        f = rec["f"]
        if not (0 <= f < plan["sharp_frames"]) or f in seen:
            continue
        seen.add(f)
        by_id = {d["id"]: d["corners"] for d in rec["tags"]}
        for ti in big:
            expected += 1
            if ids[ti] in by_id:
                found += 1
                tc = plan["per_frame"][f]["truth"][ti]
                errs.extend(math.hypot(by_id[ids[ti]][k][0] - tc[2 * k], by_id[ids[ti]][k][1] - tc[2 * k + 1]) for k in range(4))
    d = describe(errs)
    return {"tags": len(big), "corners": d["n"], "median_px": d["median"] if d["n"] else 0.0, "p95_px": d["p95"] if d["n"] else 0.0,
            "found_rate": (found / expected) if expected else 0.0, "wrong_id_per_frame": ev["sharp.wrong_id_per_frame"]}


def errors_by_blur(plan, records):
    """Corner error and share found, by how far a corner travelled during the exposure (blur_px of the plan): sharp = 0, then up to 2, 2 to 4, 4 to 8, more than 8.
    Tags with a mean edge below BARS['min_edge_px'] are left out, so that the bins show the blur and not the size."""
    ev = evaluate_detections(plan, records)
    ids = [t["id"] for t in plan["tags"]]
    big = [i for i, tid in enumerate(ids) if ev.get(f"sharp.tag{tid}.edge_px", 0.0) >= BARS["min_edge_px"]]
    names = ("sharp", "le2", "2_4", "4_8", "gt8")

    def bin_of(blur):
        if blur <= 0.0:
            return "sharp"
        return "le2" if blur <= 2.0 else "2_4" if blur <= 4.0 else "4_8" if blur <= 8.0 else "gt8"

    stats = {nm: {"errs": [], "expected": 0, "found": 0, "frames": 0} for nm in names}
    seen = set()
    for rec in records:
        f = rec["f"]
        if not (0 <= f < len(plan["per_frame"])) or f in seen:
            continue
        seen.add(f)
        fr = plan["per_frame"][f]
        s = stats[bin_of(fr["blur_px"] if fr["seg"] == 1 else 0.0)]
        by_id = {d["id"]: d["corners"] for d in rec["tags"]}
        s["frames"] += 1
        for ti in big:
            s["expected"] += 1
            if ids[ti] in by_id:
                s["found"] += 1
                tc = fr["truth"][ti]
                s["errs"].extend(math.hypot(by_id[ids[ti]][k][0] - tc[2 * k], by_id[ids[ti]][k][1] - tc[2 * k + 1]) for k in range(4))
    out = {}
    for nm, s in stats.items():
        d = describe(s["errs"])
        out[nm] = {"frames": s["frames"], "found_rate": (s["found"] / s["expected"]) if s["expected"] else 0.0}
        out[nm].update({f"error_px_{k}": v for k, v in d.items() if k in ("n", "median", "p95", "max")})
    return out


def summarize(plan, pts_ms, facts, res, clip_bytes, keyframes):
    """Everything measured for one clip as a nested dict of numbers (see the module docstring for the names)."""
    out: dict = {}
    n_file = len(pts_ms)
    w, h = res["video"]["width"], res["video"]["height"]
    dur = res["video"]["duration_s"]
    out["video"] = {"width": w, "height": h, "duration_s": dur, "frames_in_file": n_file, "frames_drawn": facts["frames_drawn"], "late_frames_drawing": facts["late_frames"],
                    "file_bytes": clip_bytes, "keyframes": keyframes["count"], "keyframe_max_gap_frames": keyframes["max_gap_frames"], "mbit_per_s": clip_bytes * 8 / max(dur, 1e-9) / 1e6, "bits_per_pixel_frame": clip_bytes * 8 / (w * h * max(n_file, 1))}
    out["drawing_ms"] = series(facts["render_ms"])
    out["blur_px"] = blur_extent_px(plan)
    out["env"] = {k: v for k, v in res["env"].items() if k != "user_agent"}
    m = re.search(r"Edg/(\d+)", res["env"].get("user_agent", ""))
    out["env"]["edge_major"] = int(m.group(1)) if m else 0
    if "hiding" in res:
        out["hiding"] = res["hiding"]
    play = {}
    for key, r in res["playback"].items():
        play[key] = {"rate": r["rate"], "fps_wall": r["distinct"] / (r["ms"] / 1000.0) if r["ms"] > 0 else 0.0, "coverage": r["distinct"] / max(n_file, 1), "callbacks": r["callbacks"],
                     "quality_total": r["quality_total"], "quality_dropped": r["quality_dropped"]}
    out["playback"] = play
    rb = {}
    for size, d in res["readback"].items():
        rb[size] = {"width": d["width"], "height": d["height"]}
        for mode in ("frequent_true", "frequent_false"):
            rb[size][mode] = {"draw_ms": describe(d[mode]["draw_ms"]), "get_ms": describe(d[mode]["get_ms"])}
    out["readback"] = rb
    for key in ("step", "step_worker"):
        r = res[key]
        n = len(r["records"])
        block = {"frames": n, "seek_failed": r["seek_failed"], "wall_s": r["wall_ms"] / 1000.0, "fps_wall": n / (r["wall_ms"] / 1000.0) if r["wall_ms"] > 0 else 0.0,
                 "seek_ms": series(r["seek_ms"]), "draw_ms": series(r["draw_ms"]), "read_ms": series(r["read_ms"]), "detect_ms": series(r["detect_ms"]),
                 "job_ms" if key == "step_worker" else "frame_ms": series(r["job_ms"])}
        block["errors"] = evaluate_detections(plan, r["records"])
        block["errors"]["frames_read_rate"] = block["errors"]["frames_with_number"] / max(n_file, 1)
        out[key] = block
    # the worker and the main thread saw the same pixels: their answers have to agree
    diffs, same, compared = [], 0, 0
    for ra, rb_ in zip(res["step"]["records"], res["step_worker"]["records"]):
        compared += 1
        if ra["f"] == rb_["f"]:
            same += 1
            ta, tb = {t["id"]: t["corners"] for t in ra["tags"]}, {t["id"]: t["corners"] for t in rb_["tags"]}
            for tid in set(ta) & set(tb):
                diffs.extend(abs(ta[tid][k][c] - tb[tid][k][c]) for k in range(4) for c in range(2))
            diffs.extend(1e9 for _ in set(ta) ^ set(tb))
    out["worker_vs_main"] = {"frames_compared": compared, "same_frame_rate": same / max(compared, 1), "max_abs_diff_px": max(diffs) if diffs else 0.0}
    rnd = res["random"]
    out["random_seek"] = {"count": len(rnd), "ms": describe([r["ms"] for r in rnd]), "failed": sum(1 for r in rnd if not r["ok"]),
                          "match_rate": sum(1 for r in rnd if r["f"] == res["step"]["records"][r["i"]]["f"]) / max(len(rnd), 1)}
    rt = {}
    for key, r in res["realtime"].items():
        rt[key] = {"rate": r["rate"], "wall_s": r["wall_ms"] / 1000.0, "callbacks": r["callbacks"], "distinct_frames": r["distinct_frames"], "coverage": r["distinct_frames"] / max(n_file, 1),
                   "busy_ms_per_callback": r["busy_ms"] / max(r["callbacks"], 1)}
    out["realtime"] = rt
    ideal = res["ideal"]
    out["ideal"] = {"drawing_ms": series(ideal["render_ms"]), "detect_ms": series(ideal["detect_ms"]), "errors": evaluate_detections(plan, ideal["records"])}
    out["errors_by_blur"] = errors_by_blur(plan, res["step"]["records"])
    out["judged"] = judged(plan, res["step"]["records"], BARS["min_edge_px"])
    return out


def csp_block(res, hits):
    """The Worker and policy facts as numbers (from the page) plus what the second server counted."""
    w = res["workers"]
    return {"worker": w["start"], "ping_ms": describe(w["ping_ms"][2:]), "message_bytes_small": w["message_bytes_small"], "message_bytes_big": w["message_bytes_big"],
            "copy_ms_small": describe(w["copy_ms_small"][2:]), "transfer_ms_small": describe(w["transfer_ms_small"][2:]),
            "copy_ms_big": describe(w["copy_ms_big"][2:]), "transfer_ms_big": describe(w["transfer_ms_big"][2:]),
            "page_fetch_resolved": w["page_fetch_resolved"], "worker_fetch_resolved": w["worker_fetch_resolved"], "worker_with_header_fetch_resolved": w["worker_with_header_fetch_resolved"],
            "other_origin_requests_from_page": hits.get("ping_page", 0), "other_origin_requests_from_worker": hits.get("ping_worker", 0),
            "other_origin_requests_from_worker_with_header": hits.get("ping_worker_csp", 0)}


def bar_flags(block, is_big):
    """0 or 1 for each bar, for one clip."""
    j = block["judged"]
    flags = {"median_error": int(j["tags"] > 0 and j["median_px"] <= BARS["median_error_px"]), "p95_error": int(j["tags"] > 0 and j["p95_px"] <= BARS["p95_error_px"]),
             "detect_rate": int(j["tags"] > 0 and j["found_rate"] >= BARS["detect_rate"]), "wrong_ids": int(j["wrong_id_per_frame"] <= BARS["wrong_id_rate"]),
             "frames_read": int(block["step"]["errors"]["frames_read_rate"] >= BARS["frames_read_rate"])}
    if is_big:
        flags["pipeline_fps"] = int(block["step"]["fps_wall"] >= BARS["pipeline_fps_min"])
    return flags


def run(args) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    home = tempfile.mkdtemp(prefix="gw_spike_home_")
    os.environ["GAZEWAKE_HOME"] = home                                    # before GazeWake's code is imported: nothing may be written to the real folder
    server, _zip, cdp, fmp4 = runtime()
    edge_path = args.edge or next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None)
    if not edge_path or not os.path.exists(edge_path):
        raise SpikeError("Microsoft Edge was not found; give its path with --edge.")
    configs = [QUICK_CLIP] if args.quick else [c for c in CLIPS if not (args.no_big and c["name"] == "c1600")]
    srv, other = None, None
    numbers: dict = {"bar": dict(BARS)}
    try:
        srv = start_server(Path(home))
        clips = {}
        with cdp.Edge(edge_path, gpu=args.gpu) as edge:
            for cfg in configs:
                name = cfg["name"]
                have = (out_dir / f"{name}.mp4").is_file() and (out_dir / f"{name}.frames.json").is_file()
                plan, pts_ms, facts = load_clip(cfg, out_dir) if (args.reuse and have) else make_clip(edge, srv, cfg, out_dir, fmp4)
                clips[name] = (cfg, plan, pts_ms, facts)
                srv.videos[name] = out_dir / f"{name}.mp4"
            first = configs[0]["name"]
            other = start_other_origin(out_dir / f"{first}.mp4")
            other_url = f"http://127.0.0.1:{other.server_address[1]}/"
            for cfg in configs:
                name = cfg["name"]
                _cfg, plan, pts_ms, facts = clips[name]
                srv.assets[f"plan_{name}.json"] = (json.dumps(plan, separators=(",", ":")).encode("utf-8"), "application/json")
                opts = {"plan": f"plan_{name}.json", "video": f"video_{name}.mp4", "pts_ms": pts_ms, "rates": PLAYBACK_RATES, "realtime_rates": REALTIME_RATES,
                        "hiding": name == first, "workers": name == first, "other_origin": other_url}
                page = edge.new_page()
                try:
                    page.navigate(srv.url)
                    page.wait_for("window.__spike && window.__spike.ready === true", 20)
                    res = page.evaluate("window.__spike.measure(" + json.dumps(opts) + ")", await_promise=True, timeout=1800)
                finally:
                    page.close()
                mp4 = (out_dir / f"{name}.mp4").read_bytes()
                block = summarize(plan, pts_ms, facts, res, len(mp4), keyframe_numbers(mp4, len(pts_ms)))
                block["meets"] = bar_flags(block, name == configs[-1]["name"])
                numbers[name] = block
                if name == first:
                    numbers["csp"] = csp_block(res, other.hits)
                    numbers["detector"] = res["detector"]
            # the control that has to fail: the same video from another origin, on a page without the policy
            page = edge.new_page()
            try:
                page.navigate(srv.url + "control.html")
                page.wait_for("window.__spike && window.__spike.ready === true", 20)
                ctl = page.evaluate("window.__spike.taintControl(" + json.dumps(other_url + "v.mp4") + ")", await_promise=True, timeout=120)
            finally:
                page.close()
            same = numbers[first]["step"]["errors"]
            numbers["taint"] = {"same_origin": {"frames_read_rate": same["frames_read_rate"], "readback_ok": int(same["frames_read_rate"] > 0)}, "cross_origin_control": ctl}
        numbers["csp"]["policy_connect_src_is_self"] = int("connect-src 'self'" in server.CSP)
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        if other is not None:
            other.shutdown()
            other.server_close()
        entries = len(os.listdir(home)) if os.path.isdir(home) else 0
        shutil.rmtree(home, ignore_errors=True)
    numbers["side_effects"] = {"home_entries_left": entries}
    numbers["settings"] = {"without_disable_gpu_flag": int(args.gpu), "quick": int(args.quick), "warmup_frames": WARMUP}
    flat: dict = {}
    flatten("", numbers, flat)
    print("\n".join(format_lines(flat)))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Developer spike: tags in the scene video, measured in headless Edge on made-up pictures. Prints numbers only. Not part of GazeWake.")
    ap.add_argument("--out", required=True, help="a scratch folder for the clips and plans (nothing else is written)")
    ap.add_argument("--edge", default=None, help="path of msedge.exe (default: the usual places)")
    ap.add_argument("--quick", action="store_true", help="one short clip of 640 x 480 only")
    ap.add_argument("--no-big", action="store_true", help="leave out the 1600 x 1200 clip")
    ap.add_argument("--gpu", action="store_true", help="do not pass --disable-gpu to Edge (default: it is passed). Whether a graphics card was really used is not checked")
    ap.add_argument("--reuse", action="store_true", help="use the clips already in --out when they exist")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except SpikeError as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
