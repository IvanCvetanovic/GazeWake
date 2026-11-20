"""Make the pictures of the README: screenshots of the REAL GazeWake on MADE-UP data (standard library only, headless Microsoft Edge through tools/cdp.py).

    python -I -B -X utf8 tools/make_screenshots.py [--out FOLDER] [--publish] [--only NAME[,NAME...]] [--work FOLDER] [--clip FILE] [--seconds 240]
        [--lock-dir FOLDER] [--min-free-gb 3] [--edge PATH] [--force]
    python -I -B -X utf8 tools/make_screenshots.py --publish-only [--out FOLDER]       # checks the pictures in --out and publishes them, no browser

EVERYTHING IN THE PICTURES IS MADE UP. No real recording, person or place is involved and nothing is read from anywhere but this repository:
  * the scene video is a stylised street that tools/make_synthetic_video.py draws (--style street) and records in headless Edge (it takes as many seconds as the walk is
    long, 240 by default; with --clip or --work a clip that was made before is used again);
  * three walks ("Walk A", "Walk B", "Walk C", on made-up days in 2031, each a little under four minutes long) are built with the synthetic builders of tests/synthetic.py:
    the export zips (gaze, fixations, saccades, blinks, pupil, events), a small study database (only the made-up routes: three loops at a made-up place on the open sea
    near the equator, 1 Hz GPS fixes and one value per minute, the distance walked; the map background, which would load real map tiles, is never switched on), and for every walk a heart-rate file and an air-temperature
    file (CSV, one value every 10 seconds) in the folder "signals" next to the zip. The made-up gaze favours the road ahead, the shop window, the people and the buildings
    of the street picture (StreetGazeRandom) instead of lying evenly over the picture; the numbers of the pictures are therefore made-up numbers, not findings;
  * the REAL program is started (python -I -B -X utf8 run_gazewake.py --data-root ... --db ... --no-browser), with a throw-away GAZEWAKE_HOME and a throw-away notes folder,
    the optional features switched off, and driven in headless Edge: two notes on the annotation lane and an area ("Shop window") are made through the program's own
    routes, then the page is opened, the tab is chosen and the page area (no window frame) is saved as a picture. Nothing is written outside the --work folder (a
    temporary folder by default, removed afterwards) and --out.
The pictures (all in the dark colours, 1440 pixels wide and at most 900 high at display scale 1, opaque 8-bit RGB, lossless; the bottom edge lies where no line of text is cut
through, so a picture can be a little lower than 900 pixels):
    viewer.png         the viewer: scene video with the gaze circle and trail, the map with the walked route, heart rate and air temperature, the lanes, a note
    metrics.png        the analysis tools open on Metrics
    gaze-heatmap.png   the Gaze tab (heat map)
    areas.png          the Areas tab: "Shop window" outlined on the video and its numbers
    compare.png        the page that compares all walks (map, table, one small plot per walk)
    statistics.png     the Statistics tab: the numbers of one walk
They go to --out (default assets/build/screenshots, git-ignored). With --publish they are also copied to assets/screenshots/ and assets/screenshots/MANIFEST.txt is
written: a header, then one line per picture, "<sha256>  <file name>  <width>x<height>  <bytes>" (the commit hook, tools/check_staged.py, allows a PNG there only when
the manifest lists it). Every picture is checked before it is written: a real PNG with only the chunks IHDR, IDAT and IEND (no text, no EXIF), at most 3000 pixels
wide and high, at most 300 KB; a picture that shows a loading text, an error note or a script error is not written. LOOK AT THE PICTURES before you publish them.

--lock-dir FOLDER: created while Edge runs and removed afterwards; while it exists the run waits (30 seconds, tries again), so that two browser runs never overlap on a PC
with little memory (default: a folder in the system's temporary folder). --min-free-gb: stop before a browser starts when less memory than this is free (0 = no check).
Exit code 0 = made, 1 = not made (a sentence says why), 2 = bad command line."""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import math
import os
import random
import re
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import types
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(HERE))
import cdp  # noqa: E402  (tools/cdp.py)
import check_staged  # noqa: E402  (the commit hook: what a published picture must be, and the text of the manifest)
import make_logo_images as logo_tool  # noqa: E402  (the lock and the memory check, written once)
import synthetic  # noqa: E402  (tests/synthetic.py: made-up exports)

NS = 1_000_000_000
VIEW = (1440, 900)                                       # CSS pixels of the page area, display scale 1 (a picture is this wide and at most this high)
MIN_HEIGHT = 840                                         # a picture is cut above VIEW[1] only as far as this, so that no line of text is cut through
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
NAMES = ("viewer", "metrics", "gaze-heatmap", "areas", "compare", "statistics")
CLIP_SIZE = (640, 480)                                   # the scene picture (the clip of tools/make_synthetic_video.py)
PLACE = (0.5, -25.0)                                     # a made-up place (latitude, longitude): open sea, no map shows it (the map background stays off)
SHOP_WINDOW = [[144.0, 216.0], [279.0, 216.0], [279.0, 286.0], [144.0, 286.0]]      # the window of the shop of the street picture, in picture pixels (640 x 480)
BAD_TEXT = re.compile(r"Loading|Starting|Please wait|Opening the|could not|went wrong|out of date|not available|Try again", re.IGNORECASE)

class Walk(NamedTuple):
    name: str
    day: tuple[int, int, int]                            # a made-up day in 2031 (UTC)
    second: int                                          # seconds after midnight (UTC) at which the recording starts
    seed: int
    origin: tuple[float, float]                          # metres east and north of the made-up place
    corners: list                                        # the corners of the loop that is walked, in metres
    speed: float                                         # metres per second while walking
    window: tuple[float, float]                          # the walk (GPS fixes) starts this many seconds after the recording began and ends this many before its end
    heart: tuple[float, float]                           # heart rate at the start and how much it rises (bpm)
    air: tuple[float, float]                             # air temperature at the start and how much it rises (degC)


WALKS = (
    Walk("Walk A", (2031, 6, 14), 10 * 3600 + 5 * 60 + 12, 11, (0, 0), [(0, 0), (92, 0), (101, 38), (64, 58), (10, 50)], 1.30, (12, 10), (78.0, 13.0), (26.4, 0.8)),
    Walk("Walk B", (2031, 6, 14), 15 * 3600 + 40 * 60 + 31, 12, (190, 14), [(0, 0), (70, 12), (118, 42), (112, 84), (58, 98), (12, 62)], 1.12, (22, 14), (84.0, 15.0), (29.1, 0.9)),
    Walk("Walk C", (2031, 6, 15), 9 * 3600 + 15 * 60 + 3, 13, (390, -6), [(0, 0), (148, 6), (156, 34), (82, 44), (6, 28)], 1.42, (9, 7), (74.0, 13.0), (24.6, 0.5)),
)


# The page is asked for the lowest edge that cuts through no text: the first %d is the height of the view, the second %d the least height a picture may have.
TIDY_JS = """(() => {
  const top = %d, low = %d, lines = [], blocks = new Set(), walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!n.nodeValue.trim()) continue;
    const el = n.parentElement;
    if (!el || ['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(el.tagName)) continue;
    const range = document.createRange(); range.selectNodeContents(n);
    for (const r of range.getClientRects()) {
      if (r.width < 1 || r.height < 1 || r.bottom <= 0 || r.top >= top) continue;
      const hit = document.elementFromPoint(Math.min(innerWidth - 1, Math.max(0, r.left + r.width / 2)), Math.min(top - 1, Math.max(0, r.top + r.height / 2)));
      if (!hit || !(el.contains(hit) || hit.contains(el))) continue;
      lines.push([r.top, r.bottom]);
      const block = el.closest('p, li, dd, dt, blockquote, figcaption');
      if (block) blocks.add(block);
    }
  }
  const paragraphs = [...blocks].map((b) => b.getBoundingClientRect()).filter((r) => r.height > 0).map((r) => [r.top, r.bottom]);
  const fit = (cuts) => { for (let h = top; h >= low; h--) { if (!cuts.some(([t, b]) => t < h - 0.5 && b > h + 0.5)) return h; } return 0; };
  return fit(lines.concat(paragraphs)) || fit(lines) || top;
})()"""


class ShotError(Exception):
    """A sentence for the person who ran the tool."""


# ---------------------------------------------------------------------------------------------------------------- PNG: look at, read, write
def png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """[(type, content)] of a PNG file, every checksum checked. ShotError for a file that is not a whole PNG: signature, IHDR first, IEND last, nothing after it."""
    if data[:8] != PNG_SIGNATURE:
        raise ShotError("a picture is not a PNG file (no signature)")
    out, pos = [], 8
    while pos < len(data):
        if pos + 12 > len(data):
            raise ShotError("a PNG is cut short")
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        crc = data[pos + 8 + length:pos + 12 + length]
        if len(body) != length or len(crc) != 4 or struct.unpack(">I", crc)[0] != zlib.crc32(kind + body):
            raise ShotError(f"a PNG has a damaged {kind.decode('latin-1')} chunk")
        out.append((kind, body))
        pos += 12 + length
        if kind == b"IEND":
            break
    if not out or out[0][0] != b"IHDR" or out[-1][0] != b"IEND":
        raise ShotError("a PNG does not start with IHDR and end with IEND")
    if pos != len(data):
        raise ShotError("a PNG has bytes after IEND")
    return out


def chunk_names(data: bytes) -> list[str]:
    return [k.decode("latin-1") for k, _ in png_chunks(data)]


def png_size(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", png_chunks(data)[0][1][:8])


def decode_png(data: bytes) -> tuple[int, int, int, list[bytes]]:
    """(width, height, channels, rows): the unfiltered rows of an 8-bit PNG without interlacing, RGB (3) or RGBA (4): what Edge writes."""
    chunks = png_chunks(data)
    width, height, depth, colour, _compression, _filter, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    if depth != 8 or colour not in (2, 6) or interlace:
        raise ShotError(f"a PNG has bit depth {depth}, colour type {colour} and interlace {interlace}; this tool reads 8-bit RGB and RGBA without interlacing")
    channels = 3 if colour == 2 else 4
    raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    stride = width * channels
    if len(raw) != height * (stride + 1):
        raise ShotError("a PNG has the wrong amount of picture data")
    rows, prev, pos = [], bytearray(stride), 0
    for _y in range(height):
        kind, line = raw[pos], bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if kind == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif kind == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif kind == 3:
            for i in range(stride):
                line[i] = (line[i] + (((line[i - channels] if i >= channels else 0) + prev[i]) >> 1)) & 255
        elif kind == 4:
            for i in range(stride):
                a, b, c = (line[i - channels] if i >= channels else 0), prev[i], (prev[i - channels] if i >= channels else 0)
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
        elif kind != 0:
            raise ShotError("a PNG has a row filter that is not known")
        rows.append(bytes(line))
        prev = line
    return width, height, channels, rows


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def encode_rgb(width: int, height: int, rows: list[bytes]) -> bytes:
    """A PNG file of 8-bit RGB rows with only the chunks IHDR, IDAT and IEND. Each row takes the filter (none, sub or up) that leaves the smallest numbers; zlib level 9."""
    raw, prev = bytearray(), bytes(width * 3)
    for row in rows:
        sub = bytes((a - b) & 255 for a, b in zip(row, bytes(3) + row[:-3]))
        up = bytes((a - b) & 255 for a, b in zip(row, prev))
        best = min(((sum(min(v, 256 - v) for v in cand), kind, cand) for kind, cand in ((0, row), (1, sub), (2, up))), key=lambda t: (t[0], t[1]))
        raw += bytes([best[1]]) + best[2]
        prev = row
    return PNG_SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + _chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _chunk(b"IEND", b"")


def clean_picture(data: bytes) -> bytes:
    """What Edge drew, written again as opaque RGB with only IHDR, IDAT and IEND (no metadata). The pixels are compared with the original; ShotError when they differ."""
    width, height, channels, rows = decode_png(data)
    if channels == 4:
        if any(set(r[3::4]) != {255} for r in rows):
            raise ShotError("a picture has transparent pixels; the page should fill the whole picture")
        rgb = []
        for r in rows:
            line = bytearray(width * 3)
            line[0::3], line[1::3], line[2::3] = r[0::4], r[1::4], r[2::4]
            rgb.append(bytes(line))
        rows = rgb
    out = encode_rgb(width, height, rows)
    again = decode_png(out)
    if again[:3] != (width, height, 3) or again[3] != rows:
        raise ShotError("the picture written again differs from the picture Edge drew")
    return out


def check_picture(name: str, data: bytes) -> None:
    """The rules of the commit hook (tools/check_staged.py, rule 4 and rule 3) for a picture that is published. ShotError with the hook's own words for the first that is broken."""
    if not check_staged.SCREENSHOT_NAME.fullmatch(name):
        raise ShotError(f"{name} is not a plain file name of the form <name>.png")
    size, problems = check_staged.png_facts(data)
    if problems or size is None:
        raise ShotError(f"{name}: " + "; ".join(problems or ["it is not a PNG file"]))
    if len(data) > check_staged.MAX_BYTES:
        raise ShotError(f"{name} is {len(data)} bytes; at most {check_staged.MAX_BYTES}. Make the content simpler (never lossy)")


# ---------------------------------------------------------------------------------------------------------------- the made-up world
def _iso(ns: int) -> str:
    return dt.datetime.fromtimestamp(ns // NS, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def smooth_loop(corners: list[tuple[float, float]], rounds: int = 3) -> list[tuple[float, float]]:
    """The closed polygon with its corners cut (Chaikin), so that the walk turns instead of snapping."""
    pts = list(corners)
    for _ in range(rounds):
        nxt = []
        for i, (x0, y0) in enumerate(pts):
            x1, y1 = pts[(i + 1) % len(pts)]
            nxt += [(0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1), (0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1)]
        pts = nxt
    return pts


def walking_speed(t: float, rnd: random.Random, phase: float, base: float) -> float:
    """Metres per second at `t` seconds after the recording began: a calm walk, a wait at a crossing (105-120 s), a slow stroll at the shop window (150-168 s)."""
    v = base + 0.09 * math.sin(t / 11.0 + phase) + rnd.gauss(0, 0.03)
    if 105 <= t < 120:
        v *= 1 - 0.96 * min(1.0, min(t - 105, 120 - t) / 3.0)         # slows down over 3 s, waits, starts again
    elif 150 <= t < 168:
        v *= 0.4
    return max(0.0, v)


def make_route(walk: Walk, start_ns: int, duration_s: float, rnd: random.Random) -> list[dict]:
    """1 Hz GPS fixes (a whole second each) of the made-up loop, from walk.window[0] seconds after the recording began to walk.window[1] seconds before its end:
    t_ns, lat, lon, speed_ms, course_deg, hacc_m."""
    ox, oy = walk.origin
    loop = smooth_loop([(ox + x, oy + y) for x, y in walk.corners])
    seg = [math.hypot(loop[(i + 1) % len(loop)][0] - x, loop[(i + 1) % len(loop)][1] - y) for i, (x, y) in enumerate(loop)]
    total = sum(seg)
    first = -(-(start_ns + int(walk.window[0] * NS)) // NS) * NS
    last = ((start_ns + int((duration_s - walk.window[1]) * NS)) // NS) * NS
    phase, s, out, lat0, lon0 = rnd.uniform(0, 6), 0.0, [], PLACE[0], PLACE[1]
    for k in range((last - first) // NS + 1):
        t_ns = first + k * NS
        speed = walking_speed((t_ns - start_ns) / NS, rnd, phase, walk.speed)
        s += speed
        d = s % total
        i = 0
        while d > seg[i]:
            d -= seg[i]
            i += 1
        (x0, y0), (x1, y1) = loop[i], loop[(i + 1) % len(loop)]
        f = d / seg[i] if seg[i] else 0.0
        x, y = x0 + (x1 - x0) * f + rnd.gauss(0, 0.12), y0 + (y1 - y0) * f + rnd.gauss(0, 0.12)
        course = (math.degrees(math.atan2(x1 - x0, y1 - y0)) + 360) % 360
        out.append({"t_ns": t_ns, "lat": round(lat0 + y / 111_320.0, 7), "lon": round(lon0 + x / (111_320.0 * math.cos(math.radians(lat0))), 7),
                    "speed_ms": round(speed, 3), "course_deg": round(course, 2), "hacc_m": round(rnd.uniform(3.0, 6.0), 2)})
    return out


def signal_csvs(walk: Walk, start_ns: int, duration_s: float, rnd: random.Random) -> dict[str, str]:
    """{file name: text}: a heart-rate file and an air-temperature file, one value every 10 seconds (the program shows such regular values as steps, and the comparison page needs steps), with ISO times in UTC (a made-up wristband and a made-up air sensor)."""
    (hr0, rise), (air0, drift) = walk.heart, walk.air
    phase, beats, air = rnd.uniform(0, 6), ["time_utc,Heart rate [bpm]"], ["time_utc,Air temperature [degC]"]
    first = -(-start_ns // NS) * NS
    for k in range(int(duration_s // 10) + 1):                      # the last step reaches a little past the end of the recording, so that every GPS fix has a value
        t_ns = first + k * 10 * NS
        t = (t_ns - start_ns) / NS
        bpm = hr0 + rise * (1 - math.exp(-t / 70.0)) + 3.0 * math.sin(t / 23.0 + phase) - (3.0 if 105 <= t < 125 else 0.0) + rnd.gauss(0, 0.8)
        temp = air0 + drift * t / duration_s + 0.3 * math.sin(t / 40.0 + phase) + rnd.gauss(0, 0.04)
        beats.append(f"{_iso(t_ns)},{round(bpm)}")
        air.append(f"{_iso(t_ns)},{temp:.2f}")
    return {"wristband.csv": "\n".join(beats) + "\n", "air_sensor.csv": "\n".join(air) + "\n"}


def minute_distances(route: list[dict]) -> dict[int, float]:
    """{start of the UTC minute in ns: metres walked in it}: the sum of the straight steps between consecutive fixes that start in the minute (a step faster than 4 m/s is left out)."""
    out: dict[int, float] = {}
    for a, b in zip(route, route[1:]):
        step = math.hypot((b["lon"] - a["lon"]) * 111_320.0 * math.cos(math.radians(PLACE[0])), (b["lat"] - a["lat"]) * 111_320.0)
        if step <= 4.0 * (b["t_ns"] - a["t_ns"]) / NS:
            minute = a["t_ns"] - a["t_ns"] % (60 * NS)
            out[minute] = out.get(minute, 0.0) + step
    return out


def write_database(path: Path, people: list[dict]) -> None:
    """A small study database (only the tables the viewer reads) with the made-up routes: one participant per walk, their recording, their 1 Hz fixes, and a per-minute table with
    one value, the distance walked in the minute (worked out from the made-up fixes; without any minute value the sidebar would say that the database has no per-minute table)."""
    path.unlink(missing_ok=True)
    con = sqlite3.connect(str(path))
    try:
        con.executescript(synthetic.SCHEMA_SQL)
        con.execute("CREATE TABLE analysis_minute (participant TEXT NOT NULL, time_utc TEXT NOT NULL, gps_dist_m REAL)")
        con.execute("INSERT INTO data_dictionary VALUES ('analysis_minute', 'gps_dist_m', 'm', 'distance walked in the minute (made up)', NULL)")
        for p in people:
            con.executemany("INSERT INTO analysis_minute VALUES (?, ?, ?)", [(p["participant"], _iso(m), round(metres, 1)) for m, metres in sorted(minute_distances(p["route"]).items())])
            route = p["route"]
            con.execute("INSERT INTO participant VALUES (?, ?, NULL, ?, NULL, NULL)", (p["participant"], _iso(p["start_ns"])[:10], p["recording_id"]))
            con.execute("INSERT INTO walk VALUES (?, ?, ?, ?)", (p["participant"], _iso(route[0]["t_ns"]), _iso(route[-1]["t_ns"]), len(route)))
            con.executemany("INSERT INTO gps_fix VALUES (?,?,?,?,?,?,?,?,?,?)",
                            [(p["participant"], _iso(r["t_ns"]), r["lat"], r["lon"], None, r["speed_ms"], r["course_deg"], r["hacc_m"], None, 1) for r in route])
            end_ns = p["start_ns"] + p["duration_ns"]
            con.execute("INSERT INTO neon_recording VALUES (?, ?, NULL, ?, ?, ?, ?, NULL, NULL, NULL, ?, 'demo', '2.0')",
                        (p["recording_id"], p["participant"], p["start_ns"], _iso(p["start_ns"]), end_ns, _iso(end_ns), p["duration_ns"] / 1e9))
        con.commit()
    finally:
        con.close()


class StreetGazeRandom(random.Random):
    """The random generator of tests/synthetic.py with one change: the centres of the made-up fixations favour what a person looks at in the street picture (the road
    ahead, the shop window, the people, the buildings) instead of lying evenly over the whole picture. Only the two calls that draw a fixation centre are changed (they
    are recognised by their ranges); everything else the generator draws is as it is. If synthetic.py changes, the calls are no longer recognised and the centres
    are even again: the pictures are then less natural, not wrong."""

    X_RANGE = (0.09375 * CLIP_SIZE[0], 0.90625 * CLIP_SIZE[0])
    Y_RANGE = (0.125 * CLIP_SIZE[1], 0.875 * CLIP_SIZE[1])
    # share of the centres, centre (x, y) and spread (x, y) in pixels of the 640 x 480 picture; the last share is spread evenly
    CLUSTERS = ((0.40, (330.0, 290.0), (80.0, 35.0)), (0.22, (212.0, 252.0), (36.0, 22.0)), (0.12, (250.0, 310.0), (60.0, 25.0)),
                (0.18, (330.0, 150.0), (110.0, 50.0)), (0.08, None, None))
    _spot = None

    def _draw_spot(self):
        pick, acc = self.random(), 0.0
        for share, centre, spread in self.CLUSTERS:
            acc += share
            if pick <= acc:
                return None if centre is None else (self.gauss(centre[0], spread[0]), self.gauss(centre[1], spread[1]))
        return None

    def uniform(self, a, b):
        if (a, b) == self.X_RANGE:                                 # the x of a new fixation centre: choose where it lies
            self._spot = self._draw_spot()
            if self._spot is not None:
                return min(b, max(a, self._spot[0]))
        elif (a, b) == self.Y_RANGE and self._spot is not None:    # its y, from the same spot
            spot, self._spot = self._spot, None
            return min(b, max(a, spot[1]))
        return super().uniform(a, b)


def build_world(work: Path, clip: Path) -> list[dict]:
    """The data folder work/world with three walks (zip + signals folder each) and work/db/urban_heat.sqlite; returns what was written, per walk."""
    world, dbdir = work / "world", work / "db"
    for folder in (world, dbdir):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    side = json.loads(clip.with_suffix(".frames.json").read_text(encoding="utf-8"))
    clip_bytes = clip.read_bytes()
    synthetic.SCENE_SIZE = CLIP_SIZE                                  # the made-up gaze lives in the pixels of the picture (as tools/e2e.py does)
    people = []
    for i, walk in enumerate(WALKS):
        name, (y, m, d), sec, seed = walk.name, walk.day, walk.second, walk.seed
        start_ns = int(dt.datetime(y, m, d, tzinfo=dt.timezone.utc).timestamp()) * NS + sec * NS + 345_000_000
        folder = world / name
        (folder / "signals").mkdir(parents=True)
        synthetic.random = types.SimpleNamespace(Random=StreetGazeRandom)          # (only while the export is built; synthetic.py uses nothing else of random)
        try:
            info = synthetic.build_export_zip(folder / "recording.zip", frame_times_ms=side["pts_ms"], video_bytes=clip_bytes, start_ns=start_ns, seed=seed,
                                              wearer_name=f"P{i + 1:02d}")
        finally:
            synthetic.random = random
        info.pop("video_bytes", None)
        duration_s = info["duration_ns"] / NS
        rnd = random.Random(1000 + seed)
        for fname, text in signal_csvs(walk, start_ns, duration_s, rnd).items():
            (folder / "signals" / fname).write_text(text, encoding="utf-8", newline="\n")
        people.append({"name": name, "participant": f"P{i + 1:02d}", "recording_id": info["recording_id"], "start_ns": start_ns, "duration_ns": info["duration_ns"],
                       "route": make_route(walk, start_ns, duration_s, rnd), "info": info})
    write_database(dbdir / "urban_heat.sqlite", people)
    return people


# ---------------------------------------------------------------------------------------------------------------- the real program
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Program:
    """The real GazeWake (run_gazewake.py) as a child process on this PC, with a throw-away home and notes folder; stopped by its own process id."""

    def __init__(self, work: Path):
        self.work, self.proc, self.url, self.log = work, None, "", None

    def __enter__(self) -> "Program":
        for folder in ("home", "notes"):
            shutil.rmtree(self.work / folder, ignore_errors=True)
        (self.work / "home").mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME")}
        env["GAZEWAKE_HOME"] = str(self.work / "home")
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "run_gazewake.py"), "--data-root", str(self.work / "world"), "--db", str(self.work / "db" / "urban_heat.sqlite"),
               "--annotations-dir", str(self.work / "notes"), "--tz", "UTC", "--no-browser", "--port", str(free_port())]
        self.log = open(self.work / "program.log", "w+b")
        self.proc = subprocess.Popen(cmd, stdout=self.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, cwd=str(self.work))
        try:                                                           # (a failure in here never reaches __exit__: the child and the log would stay open)
            end = time.time() + 60
            while time.time() < end:
                if self.proc.poll() is not None:
                    raise ShotError("GazeWake stopped at once: " + self.text()[-400:])
                found = re.search(r"GazeWake is running at (http://127\.0\.0\.1:\d+/t/[\w-]+/)", self.text())
                if found:
                    self.url = found.group(1)
                    return self
                time.sleep(0.2)
            raise ShotError("GazeWake did not say that it is running within a minute: " + self.text()[-400:])
        except BaseException:
            self.__exit__()
            raise

    def text(self) -> str:
        self.log.flush()
        return Path(self.log.name).read_bytes().decode("utf-8", "replace")

    def get_json(self, rel: str):
        with urllib.request.urlopen(self.url + rel, timeout=120) as r:
            return json.loads(r.read())

    def __exit__(self, *exc) -> None:
        if self.proc and self.proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                pass
        if self.log:
            self.log.close()


# ---------------------------------------------------------------------------------------------------------------- the browser
class Shooter:
    """One headless Edge page, 1440 x 900 CSS pixels, display scale 1, dark colours; pictures are PNG bytes of the page area (1440 wide, cut above the bottom where a line of text would be cut)."""

    def __init__(self, page: "cdp.Page", program: Program):
        self.page, self.program = page, program

    def go(self, rel: str, wait_ready: bool = True) -> None:
        self.page.navigate(self.program.url + rel, wait=60)
        if wait_ready:
            self.page.wait_for("document.getElementById('app') && document.getElementById('app').dataset.state === 'ready'", timeout=90)

    def js(self, expression: str, await_promise: bool = False):
        return self.page.evaluate(expression, await_promise=await_promise)

    def fetch_json(self, rel: str, method: str = "GET", body=None):
        """A call of the program's own route from inside the page (so that the browser sends the page's own origin, as it does for the page's own calls)."""
        text = json.dumps(body)
        return self.js("(async () => { const r = await fetch(%s, {method: %s, headers: {'Content-Type': 'application/json'}, body: %s}); const j = await r.json(); "
                       "return {status: r.status, body: j}; })()" % (json.dumps(rel), json.dumps(method), "undefined" if body is None else json.dumps(text)), await_promise=True)

    def settle(self, seconds: float = 0.4) -> None:
        """Wait until the video shows its frame, the status line is empty (the 'Loaded' message goes away by itself) and nothing is moving; then take focus rings and tooltips away."""
        self.page.wait_for("(() => { const v = document.querySelector('#panel-video video'); return !v || (v.readyState >= 2 && !v.seeking); })()", timeout=60)
        self.page.wait_for("(() => { const s = document.getElementById('statusline'); return !s || !s.textContent.trim(); })()", timeout=30)
        self.js("document.activeElement && document.activeElement.blur && document.activeElement.blur()")
        self.page.mouse_move(5, 5)
        time.sleep(seconds)

    def problems(self) -> list[str]:
        """Everything on the page that says the picture is not tidy: a loading or error text, an error panel, a script error, an open dialog."""
        found = self.js("""(() => { const out = [];
            const o = document.getElementById('overlay'); if (o && !o.hidden) out.push('overlay is shown: ' + o.textContent.trim().slice(0, 80));
            for (const e of document.querySelectorAll('.panel-error')) out.push('panel error: ' + e.textContent.trim().slice(0, 80));
            const s = document.getElementById('statusline'); if (s && s.textContent.trim()) out.push('status line: ' + s.textContent.trim().slice(0, 80));
            const text = document.body.innerText || ''; const bad = %s;
            for (const line of text.split('\\n')) if (bad.test(line)) out.push('text: ' + line.trim().slice(0, 100));
            return out; })()""" % ("new RegExp(" + json.dumps(BAD_TEXT.pattern) + ", 'i')")) or []
        for e in self.page.events:
            if e.get("method") == "Runtime.exceptionThrown":
                found.append("script error: " + json.dumps(e["params"])[:160])
            elif e.get("method") == "Runtime.consoleAPICalled" and e["params"].get("type") == "error":
                found.append("console error: " + json.dumps(e["params"].get("args"))[:160])
            elif e.get("method") == "Log.entryAdded" and e["params"].get("entry", {}).get("level") == "error":
                found.append("browser error: " + json.dumps(e["params"]["entry"].get("text"))[:160])
        return found

    def tidy_height(self) -> int:
        """The height of the picture: the largest value from MIN_HEIGHT to VIEW[1] at which the bottom edge cuts through no line of text and, if that is possible, through no
        paragraph or list item of several lines either (measured on the page with the boxes of the text lines, not judged by eye). A line that is covered by another element or lies
        outside the view does not count. VIEW[1] if there is none."""
        found = self.js(TIDY_JS % (VIEW[1], MIN_HEIGHT))
        return int(found) if isinstance(found, (int, float)) and MIN_HEIGHT <= found <= VIEW[1] else VIEW[1]

    def capture(self) -> bytes:
        """The page area as PNG bytes: VIEW[0] pixels wide and tidy_height() high (the clip is in page coordinates, so a page that is scrolled needs its offset)."""
        top = self.js("window.scrollY") or 0
        shot = self.page.call("Page.captureScreenshot", {"format": "png", "fromSurface": True, "captureBeyondViewport": False,
                                                         "clip": {"x": 0, "y": top, "width": VIEW[0], "height": self.tidy_height(), "scale": 1}})
        return base64.b64decode(shot["data"])

    def scroll_drawer(self, panel: str, heading: str, offset: float = 0.0) -> None:
        """Scroll the analysis drawer so that the heading of `panel` whose text matches `heading` (a regular expression) is at its top edge (`offset` pixels below it)."""
        self.js("(() => { const h = [...document.querySelectorAll('#an-panel-%s h2, #an-panel-%s h3, #an-panel-%s h4')].find((e) => new RegExp(%s).test(e.textContent)); "
                "const b = document.querySelector('.an-body'); if (h) b.scrollTop = h.getBoundingClientRect().top - b.getBoundingClientRect().top + b.scrollTop - %s; })()"
                % (panel, panel, panel, json.dumps(heading), offset))
        time.sleep(0.5)


# ---------------------------------------------------------------------------------------------------------------- what the pictures show
def put_json(prog: Program, rel: str, body) -> dict:
    """A call of the program's own write route (PUT, JSON), as the page makes it; ShotError with the program's own sentence when it says no."""
    req = urllib.request.Request(prog.url + rel, data=json.dumps(body).encode("utf-8"), method="PUT", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ShotError(f"the program refused {rel}: {e.read().decode('utf-8', 'replace')[:300]}") from None


def prepare_walk(prog: Program, rid: str) -> None:
    """Two notes on the annotation lane and the area "Shop window", made through the program's own routes (the same ones the page uses)."""
    notes = prog.get_json(f"api/rec/{rid}/annotations")
    put_json(prog, f"api/rec/{rid}/annotations", {"revision": notes["revision"], "items": [
        {"id": "note1", "lane": "Annotation", "label": "Crossing", "t0_ms": 100000, "t1_ms": 126000, "note": "Waited for the green light."},
        {"id": "note2", "lane": "Annotation", "label": "Slow walk", "t0_ms": 138000, "t1_ms": 178000, "note": "Slowed down in front of a shop."}]})
    session = prog.get_json(f"api/rec/{rid}/session")
    areas = prog.get_json(f"api/rec/{rid}/aoi")
    end_ms = float(session["duration_ms"])
    put_json(prog, f"api/rec/{rid}/aoi", {"revision": areas["revision"], "scene_px": areas["scene_px"], "areas": [
        {"id": "shopwin", "label": "Shop window", "keyframes": [{"t_ms": 0.0, "gap_after": False, "points": SHOP_WINDOW}, {"t_ms": end_ms, "gap_after": False, "points": SHOP_WINDOW}]}]})


def pick_moment(person: dict) -> float:
    """Seconds into the first walk at which the picture shows a made-up fixation inside the shop window, just after a long eye movement (so that the circle and its trail show)."""
    info, start = person["info"], person["start_ns"]
    ends = {round(sac["end_ns"]): sac["amplitude_px"] for sac in info["saccades"]}              # the eye movement that ended where a fixation began, and how long it was
    left, top = SHOP_WINDOW[0][0] + 12, SHOP_WINDOW[0][1] + 40                  # (below the name that the Areas tab writes at the top of the outline)
    right, bottom = SHOP_WINDOW[2][0] - 12, SHOP_WINDOW[2][1] - 12
    for fix in info["fixations"]:
        t = (fix["start_ns"] - start) / NS
        if 163.0 <= t <= 177.0 and fix["duration_ms"] >= 260 and left <= fix["x_px"] <= right and top <= fix["y_px"] <= bottom and ends.get(round(fix["start_ns"]), 0) >= 110:
            return round(t + 0.12, 3)
    raise ShotError("the made-up gaze has no fixation in the shop window at the moment of the walk that the pictures need; use another seed")


def tab_ready(sh: Shooter, tab: str, expression: str) -> None:
    sh.page.click(f"#an-tab-{tab}")
    sh.page.wait_for(f"!!(document.getElementById('an-tab-{tab}').getAttribute('aria-selected') === 'true' && ({expression}))", timeout=60)
    time.sleep(1.5)
    sh.settle()


def take_pictures(work: Path, people: list[dict], names: tuple[str, ...], edge_path: str | None, force: bool) -> dict[str, bytes]:
    """{name: PNG bytes} of the pictures in `names`: the real program is started, one walk is prepared, one Edge page is driven through the tabs."""
    pictures: dict[str, bytes] = {}
    first = people[0]
    moment = pick_moment(first)
    with Program(work) as prog:
        lib = {x["label"]: x["rid"] for x in prog.get_json("api/library")}
        rid = lib[first["name"]]
        prepare_walk(prog, rid)
        with cdp.Edge(edge_path, extra=["--hide-scrollbars"]) as edge:
            page = edge.new_page()
            page.set_viewport(VIEW[0], VIEW[1], 1)
            page.emulate({"prefers-color-scheme": "dark"})
            sh = Shooter(page, prog)

            def shoot(name: str) -> None:
                bad = sh.problems()
                if bad and not force:
                    raise ShotError(f"{name}: the page is not tidy ({'; '.join(bad[:4])})")
                if bad:
                    print(f"  note: {name} is not tidy: {'; '.join(bad[:4])}")
                pictures[name] = sh.capture()

            sh.go(f"?rid={rid}&t={moment}")
            sh.settle()
            if "viewer" in names:
                shoot("viewer")
            page.key("m")
            page.wait_for("document.getElementById('app').dataset.analysis === 'open'", timeout=30)
            if "metrics" in names:
                tab_ready(sh, "metrics", "document.querySelector('#an-panel-metrics table')")
                shoot("metrics")
            if "gaze-heatmap" in names:
                tab_ready(sh, "gaze", "document.querySelector('#an-panel-gaze canvas')")
                shoot("gaze-heatmap")
            if "areas" in names:
                tab_ready(sh, "aoi", "document.querySelector('#an-panel-aoi table')")
                sh.scroll_drawer("aoi", "Draw and change areas", 6)
                shoot("areas")
            if "statistics" in names:
                tab_ready(sh, "stats", "document.querySelector('#an-panel-stats table')")
                sh.scroll_drawer("stats", "Eye and route numbers", 0)
                shoot("statistics")
            if "compare" in names:
                sh.go("compare", wait_ready=False)
                n = len(people)
                page.wait_for(f"document.querySelectorAll('table tbody tr').length >= {n} && document.querySelectorAll('.cmp-card canvas').length >= {n}", timeout=120)
                time.sleep(1.5)
                sh.js("document.activeElement && document.activeElement.blur && document.activeElement.blur()")
                page.mouse_move(5, 5)
                sh.js("(() => { const h = [...document.querySelectorAll('h2')].find((e) => /Map of all routes/.test(e.textContent)); "
                      "window.scrollTo(0, h ? Math.max(0, h.getBoundingClientRect().top + window.scrollY - 16) : 0); })()")
                time.sleep(1.0)
                shoot("compare")
    return pictures


# ---------------------------------------------------------------------------------------------------------------- the scene video
def ensure_clip(work: Path, given: Path | None, seconds: int) -> Path:
    """The street clip (.mp4 with its .frames.json): the one that was given, else the one in the work folder, else a new one that tools/make_synthetic_video.py records
    (headless Edge, in real time: `seconds` seconds)."""
    clip = given or work / "clip" / "street.mp4"
    if clip.is_file() and clip.with_suffix(".frames.json").is_file():
        return clip
    if given:
        raise ShotError(f"the clip {given} or its .frames.json was not found")
    clip.parent.mkdir(parents=True, exist_ok=True)
    print(f"Recording the street video ({seconds} s, in real time) ...")
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "make_synthetic_video.py"), "--out", str(clip), "--seconds", str(seconds), "--style", "street"]
    child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    try:
        output = child.communicate(timeout=seconds + 240)[0]
    except BaseException:                                             # a timeout (or Ctrl+C): the recorder and the Edge it started must not stay behind
        subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True)
        child.communicate()
        raise
    if child.returncode != 0 or not (clip.is_file() and clip.with_suffix(".frames.json").is_file()):
        raise ShotError("the street video could not be recorded: " + output[-400:])
    return clip


# ---------------------------------------------------------------------------------------------------------------- writing and publishing
def publish(out: Path, names: list[str] | None = None) -> list[Path]:
    """Checks the pictures in `out` and copies them to assets/screenshots/ with assets/screenshots/MANIFEST.txt. Other .png files in that folder are removed (a picture
    the manifest does not list is refused by the commit hook). Returns the files written."""
    names = names or [n for n in NAMES if (out / f"{n}.png").is_file()]
    if not names:
        raise ShotError(f"there are no pictures in {out} to publish")
    target = ROOT / "assets" / "screenshots"
    target.mkdir(parents=True, exist_ok=True)
    pictures, written = {}, []
    for name in names:
        pictures[f"{name}.png"] = (out / f"{name}.png").read_bytes()
        check_picture(f"{name}.png", pictures[f"{name}.png"])
    text = check_staged.manifest_text(pictures)
    for old in target.glob("*.png"):
        if old.stem not in names:
            old.unlink()
    for name in names:
        dest = target / f"{name}.png"
        dest.write_bytes((out / f"{name}.png").read_bytes())
        written.append(dest)
    manifest = target / "MANIFEST.txt"
    manifest.write_text(text, encoding="utf-8", newline="\n")
    return written + [manifest]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Make the README screenshots of the real GazeWake on made-up data (headless Edge). See the top of this file.")
    ap.add_argument("--out", type=Path, default=ROOT / "assets" / "build" / "screenshots", help="the folder for the pictures (default: assets/build/screenshots, which git ignores)")
    ap.add_argument("--publish", action="store_true", help="also copy the pictures to assets/screenshots/ and write its MANIFEST.txt")
    ap.add_argument("--publish-only", action="store_true", help="no browser: check the pictures in --out and publish them")
    ap.add_argument("--only", default=None, metavar="NAMES", help="only these pictures, comma separated (" + ", ".join(NAMES) + ")")
    ap.add_argument("--work", type=Path, default=None, metavar="FOLDER", help="the folder for the made-up world, the clip and the program's throw-away folders (kept; default: a temporary folder)")
    ap.add_argument("--clip", type=Path, default=None, metavar="FILE", help="a street clip made before (.mp4 with its .frames.json); default: the one in --work, else a new one")
    ap.add_argument("--seconds", type=int, default=240, help="the length of a new clip, which is the length of every walk (200 to 900, default 240; it takes that many seconds)")
    ap.add_argument("--edge", default=None, help="the path of msedge.exe (default: the usual places)")
    ap.add_argument("--lock-dir", default=None, metavar="FOLDER", help="a folder that is the lock while Edge runs (default: gazewake_edge.lock in the temporary folder)")
    ap.add_argument("--min-free-gb", type=float, default=3.0, help="stop before a browser starts when less memory than this is free (default 3; 0 = no check)")
    ap.add_argument("--force", action="store_true", help="write a picture even when the page was not tidy (to look at it); never publish such a picture")
    args = ap.parse_args(argv)
    names = tuple(n.strip() for n in args.only.split(",")) if args.only else NAMES
    if any(n not in NAMES for n in names):
        ap.error("--only takes some of: " + ", ".join(NAMES))
    if not 200 <= args.seconds <= 900:
        ap.error("--seconds must be between 200 and 900 (the notes, the wait at the crossing and the moment of the pictures lie between 100 and 180 seconds into the walk)")
    try:
        if args.publish_only:
            for path in publish(args.out):
                print("published", path.relative_to(ROOT).as_posix())
            return 0
        if args.min_free_gb > 0:
            free = logo_tool.free_memory_gb()
            if free is not None and free < args.min_free_gb:
                raise ShotError(f"only {free:.1f} GB of memory are free (at least {args.min_free_gb:g} GB are wanted before a browser starts). Close programs and run again.")
        lock = args.lock_dir or str(Path(tempfile.gettempdir()) / "gazewake_edge.lock")
        work = args.work or Path(tempfile.mkdtemp(prefix="gazewake_shots_"))
        work.mkdir(parents=True, exist_ok=True)
        try:
            with logo_tool.edge_lock(lock):
                clip = ensure_clip(work, args.clip, args.seconds)
                people = build_world(work, clip)
                pictures = take_pictures(work, people, names, args.edge, args.force)
        finally:
            if not args.work:
                shutil.rmtree(work, ignore_errors=True)
        args.out.mkdir(parents=True, exist_ok=True)
        done = []
        for name in names:
            data = clean_picture(pictures[name])
            check_picture(f"{name}.png", data)
            (args.out / f"{name}.png").write_bytes(data)
            done.append(name)
            print(f"  {name + '.png':<18} {png_size(data)[0]} x {png_size(data)[1]}  {len(data):>7} bytes  chunks {' '.join(chunk_names(data))}")
        if args.publish:
            for path in publish(args.out, [n for n in NAMES if (args.out / f"{n}.png").is_file()]):
                print("published", path.relative_to(ROOT).as_posix())
    except (ShotError, logo_tool.LogoError) as e:
        print(f"The pictures were NOT made. {e}", file=sys.stderr)
        return 1
    except (OSError, cdp.CdpError) as e:
        print(f"The pictures were NOT made ({e.__class__.__name__}: {e}).", file=sys.stderr)
        return 1
    print(f"Made {len(done)} pictures in {args.out}. LOOK AT THEM before you publish them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
