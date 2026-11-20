"""Browser self-test of the comparison page (gazewake/web/compare.html, js/compare.js) against the REAL server with made-up walks: no recording is touched.

    python -I -B -X utf8 tools/selftest_compare.py [--only <part of a check name>] [--shots <folder>] [--edge <msedge.exe>] [--timeout 300]

What happens: the real GazeWake server (loopback only, random free port) is started with eleven made-up recordings: complete walks, one that cannot be
opened, one without database values and one without a GPS route (tests/test_compare.py builds them; the numbers of gazewake.metrics are replaced by
literal values so that every expected text can be worked out by hand). Headless Microsoft Edge with a throw-away profile then
  1. runs static/selftest/compare.html, which mounts the page and checks it (progress, table values, sorting, colours, legend, selection, plots, CSV, the
     map background switch, errors, strange data) and posts its result to api/selftest, and
  2. is driven through the DevTools protocol (tools/cdp.py) on the REAL page (/t/<token>/compare) for what needs real hands: real key presses, Tab order,
     real mouse clicks and hovers on the map, dark mode, forced colours, window sizes and screenshots.
Map tiles are NEVER requested from the internet: the tests use a tile address on the test server, and the browser is told that openstreetmap.org does not exist.
With --shots <folder> the screenshots are kept (PNG files; keep the folder outside the repository). Exit code 0 = every check passed.
"""
import argparse
import math
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import types
import zipfile
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import test_compare as tc  # noqa: E402  (the made-up recordings and the stand-in for gazewake.metrics)
from cdp import CdpError, Edge  # noqa: E402
from gazewake import api_compare, compare, library, server  # noqa: E402,F401  (importing api_compare registers the routes)
from gazewake.routes import HttpError, Response, route  # noqa: E402
from gazewake.urbanheat import Route  # noqa: E402

NS = tc.NS
DAY, HOUR = 86_400 * NS, 3_600 * NS
DEGREE = "\u00b0C"
BLOCK_TILES = "--host-resolver-rules=MAP tile.openstreetmap.org ~NOTFOUND, MAP *.tile.openstreetmap.org ~NOTFOUND"
TOKEN = "selftest"
BROKEN = "P03 - synthetic walk C"
BROKEN_REASON = "This zip file is damaged."


# ---------------------------------------------------------------------------------------------------- the made-up walks
def loop_route(start_ns, w0, w1, lat0, lon0, size=1.0, hole=None):
    """A loop walked from recording time w0 to w1 (ms), one fix per second; `hole` = (first, last + 1) fix numbers that are missing."""
    n = int((w1 - w0) // 1000) + 1
    r = Route(tc.array.array("q"), tc.array.array("d"), tc.array.array("d"), tc.array.array("d"), tc.array.array("d"))
    for k in range(n):
        if hole and hole[0] <= k < hole[1]:
            continue
        a = 2 * math.pi * k / (n - 1)
        r.t_ns.append(start_ns + round((w0 + 1000.0 * k) * 1e6))
        r.lat.append(lat0 + 0.0009 * size * math.sin(a))
        r.lon.append(lon0 + 0.0013 * size * (math.cos(a) - 1) / 2)
        r.speed_ms.append(1.2)
        r.hacc_m.append(5.0)
    return r


ALIGN_NOTE = "Wristband, air sensor and weather values line up with the video only to about a minute (inferred), so they cannot say what happened second by second."
GPS_NOTE = "The phone GPS route covers only about 97 % of this stretch (gaps of 5 seconds or more are not counted), so the distance may be too short."


def metrics_literal(distance, speed, fixations, temp=None, hr=None, extra_notes=()):
    signals = []
    if temp:
        signals.append({"id": "atmo_temp_c", "label": "Air temperature", "unit": "degC", "group": "Air sensor (Atmotube)", "n": 5, "mean": temp[0], "min": temp[0], "max": temp[1]})
    if hr:
        signals.append({"id": "emp_hr_bpm", "label": "Heart rate", "unit": "bpm", "group": "Wristband (Empatica)", "n": 5, "mean": hr[0], "min": hr[0], "max": hr[1]})
    return {"window": {"duration_s": 300.0}, "eye": {"fixations": {"count": 10, "per_minute": fixations}, "blinks": {"count": 4, "per_minute": 6.5}},
            "route": {"fixes": 301, "distance_m": distance, "mean_speed_ms": speed}, "signals": signals, "notes": [ALIGN_NOTE, *extra_notes]}


A_TEMPS = [30.0, 31.0, 32.0, 38.0, 33.0, 34.0, 35.0, 34.5, 33.0, 32.0, 31.0, 30.0, 29.0, 28.0]      # steps -120 s, -60 s, 0 s ... of the recording
B_TEMPS = [24.0, 25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 29.0, 28.0, 27.0, 26.0, 25.0, 24.0, 23.0]


def walk_specs():
    """(label, spec) in library order. start: seconds after tc.START_NS; walk: recording ms; temps: the 14 one-minute steps from -120 s (None = no signal)."""
    specs = [
        ("P01 - synthetic walk A", dict(start=0, walk=(60_000.0, 360_000.0), temps=A_TEMPS, warm=[1.0] * 4 + [0.0] * 10, hr=[70.0 + 2 * k for k in range(14)], hole=(150, 160), at=(0, 0), size=1.0,
                                       metrics=metrics_literal(1240.0, 1.5, 31.5, temp=(34.9, 38.0), hr=(82.5, 95.0), extra_notes=(GPS_NOTE,)))),
        ("P02 - synthetic walk B", dict(start=2 * DAY + 3 * HOUR, walk=(30_000.0, 270_000.0), temps=B_TEMPS, warm=None, hr=[60.0 + 3 * k for k in range(14)], hole=None, at=(0, 1), size=0.8,
                                       metrics=metrics_literal(351.2, 1.45, 28.4, temp=(28.0, 30.0), hr=(75.0, 88.0)))),
        (BROKEN, None),
        ("P04 - synthetic walk D", dict(start=DAY, walk=(60_000.0, 360_000.0), temps=None, warm=None, hr=None, hole=None, at=(0, 2), size=1.1, metrics=metrics_literal(800.0, 1.1, None))),
        ("P05 - synthetic walk E", dict(start=3 * DAY, walk=(60_000.0, 360_000.0), temps=[31.0] * 14, warm=None, hr=None, hole=None, at=None, size=1.0,
                                       metrics=metrics_literal(None, None, 10.5, temp=(31.0, 31.0)))),
    ]
    for i, (letter, base, distance) in enumerate([("F", 22.0, 500.0), ("G", 23.0, 600.0), ("H", 24.0, 700.0), ("I", 26.0, 900.0), ("J", 27.0, 1000.0), ("K", 28.0, 1100.0)]):
        specs.append((f"P{6 + i:02d} - synthetic walk {letter}", dict(start=(4 + i) * DAY, walk=(60_000.0, 360_000.0), temps=[base] * 14, warm=None, hr=None, hole=None, at=(1 + i // 3, i % 3),
                                                                      size=0.7 + 0.1 * i, metrics=metrics_literal(distance, 1.2, 20.0 + i, temp=(base, base)))))
    return specs


SPECS = dict(walk_specs())
LABELS = [label for label, _ in walk_specs()]
OK_LABELS = [label for label in LABELS if label != BROKEN]
METRICS = {label: spec["metrics"] for label, spec in SPECS.items() if spec}


def build_session(entry):
    label = entry.label
    spec = SPECS[label]
    if spec is None:
        raise zipfile.BadZipFile("C:/secret/place/walk.zip is not a zip file")                 # the text must never reach the page
    start = tc.START_NS + spec["start"]
    tracks = []
    if spec["temps"]:
        tracks.append(tc.make_step_track("atmo_temp_c", "Air temperature", spec["temps"]))
    if spec["warm"]:
        tracks.append(tc.make_step_track("atmo_warmup", "Warmup", spec["warm"] + [0.0] * (14 - len(spec["warm"])), unit=""))
    if spec["hr"]:
        tracks.append(tc.make_step_track("emp_hr_bpm", "Heart rate", spec["hr"], unit="bpm", group="Wristband (Empatica)"))
    route_ = None
    if spec["at"] is not None:
        route_ = loop_route(start, spec["walk"][0], spec["walk"][1], tc.LAT0 + 0.0035 * spec["at"][0], tc.LON0 + 0.0050 * spec["at"][1], spec["size"], spec["hole"])
    return tc.WalkSession(entry.rid, label, start_ns=start, duration_ms=600_000.0, tracks=tracks, route=route_, walk=spec["walk"])


# What the page must show, worked out by hand from the literals above (the air temperature is the shown signal; steps are 60 s wide).
def cells(started, duration, distance, speed, mean, maximum, hot, fixations):
    return {"started": started, "duration": duration, "distance": distance, "speed": speed, "mean": mean, "max": maximum, "hot": hot, "fixations": fixations}


EXPECT = {
    "labels": LABELS,
    "broken": {"label": BROKEN, "reason": BROKEN_REASON},
    "cells": {
        # A: walk 60 s .. 360 s, 300 s = 5 min 00 s; 1240 m = 1.24 km; steps inside the walk 38 (warm-up), 33, 34, 35, 34.5 -> hottest without warm-up 35 at 180 s = 3 min
        "P01 - synthetic walk A": cells("6 Aug 2026, 09:07", "5 min 00 s", "1.24 km", "1.5 m/s", f"34.9 {DEGREE}", f"38 {DEGREE}", f"35 {DEGREE} at 3 min", "31.5 per min"),
        # B: starts 2 days and 3 hours later (8 Aug 12:06:40), walk from +30 s (12:07:10), 240 s = 4 min 00 s; steps 26, 27, 28, 29, 30 -> hottest 30, 210 s into the walk = 3.5 min
        "P02 - synthetic walk B": cells("8 Aug 2026, 12:07", "4 min 00 s", "351 m", "1.45 m/s", f"28 {DEGREE}", f"30 {DEGREE}", f"30 {DEGREE} at 3.5 min", "28.4 per min"),
        "P04 - synthetic walk D": cells("7 Aug 2026, 09:07", "5 min 00 s", "800 m", "1.1 m/s", "no data", "no data", "no data", "no data"),
        # E: 31 degrees in every step; the first step that overlaps the walk starts at its beginning -> 0 min
        "P05 - synthetic walk E": cells("9 Aug 2026, 09:07", "5 min 00 s", "no data", "no data", f"31 {DEGREE}", f"31 {DEGREE}", f"31 {DEGREE} at 0 min", "10.5 per min"),
        "P06 - synthetic walk F": cells("10 Aug 2026, 09:07", "5 min 00 s", "500 m", "1.2 m/s", f"22 {DEGREE}", f"22 {DEGREE}", f"22 {DEGREE} at 0 min", "20 per min"),
        "P07 - synthetic walk G": cells("11 Aug 2026, 09:07", "5 min 00 s", "600 m", "1.2 m/s", f"23 {DEGREE}", f"23 {DEGREE}", f"23 {DEGREE} at 0 min", "21 per min"),
        "P08 - synthetic walk H": cells("12 Aug 2026, 09:07", "5 min 00 s", "700 m", "1.2 m/s", f"24 {DEGREE}", f"24 {DEGREE}", f"24 {DEGREE} at 0 min", "22 per min"),
        "P09 - synthetic walk I": cells("13 Aug 2026, 09:07", "5 min 00 s", "900 m", "1.2 m/s", f"26 {DEGREE}", f"26 {DEGREE}", f"26 {DEGREE} at 0 min", "23 per min"),
        "P10 - synthetic walk J": cells("14 Aug 2026, 09:07", "5 min 00 s", "1 km", "1.2 m/s", f"27 {DEGREE}", f"27 {DEGREE}", f"27 {DEGREE} at 0 min", "24 per min"),
        "P11 - synthetic walk K": cells("15 Aug 2026, 09:07", "5 min 00 s", "1.1 km", "1.2 m/s", f"28 {DEGREE}", f"28 {DEGREE}", f"28 {DEGREE} at 0 min", "25 per min"),
    },
    "hr": {label: {"mean": "no data", "max": "no data"} for label in OK_LABELS},
    # distance ascending: 351.2 (B), 500 (F), 600 (G), 700 (H), 800 (D), 900 (I), 1000 (J), 1100 (K), 1240 (A); E has no distance
    "order_distance": ["P02 - synthetic walk B", "P06 - synthetic walk F", "P07 - synthetic walk G", "P08 - synthetic walk H", "P04 - synthetic walk D", "P09 - synthetic walk I",
                       "P10 - synthetic walk J", "P11 - synthetic walk K", "P01 - synthetic walk A"],
    "no_distance": ["P05 - synthetic walk E"],
    # highest air temperature, largest first: A 38, E 31, B 30, K 28, J 27, I 26, H 24, G 23, F 22; D has none
    "order_max_desc": ["P01 - synthetic walk A", "P05 - synthetic walk E", "P02 - synthetic walk B", "P11 - synthetic walk K", "P10 - synthetic walk J", "P09 - synthetic walk I",
                       "P08 - synthetic walk H", "P07 - synthetic walk G", "P06 - synthetic walk F", "P04 - synthetic walk D"],
    "summary": {
        "P01 - synthetic walk A": f"Air temperature: mean 34.9 {DEGREE}, highest 38 {DEGREE}, hottest minute without warm-up 35 {DEGREE} at 3 min. 5 of 5 minutes have a value.",
        "P02 - synthetic walk B": f"Air temperature: mean 28 {DEGREE}, highest 30 {DEGREE}, hottest minute without warm-up 30 {DEGREE} at 3.5 min. 5 of 5 minutes have a value.",
        "P04 - synthetic walk D": "No air temperature values during this walk.",
    },
    "csv_fixed": ["label", "recording_start_local", "recording_duration_s", "walk_start_local", "walk_duration_s", "distance_m", "mean_speed_ms", "fixations_per_min", "blinks_per_min"],
    "csv_signals": ["atmo_temp_c_mean", "atmo_temp_c_max", "emp_hr_bpm_mean", "emp_hr_bpm_max"],
    "csv_a": ["1240", "1.5", "31.5"],
}
HOT_MISSING = "There are no values for the air temperature that the other walks use, so the hottest minute is shown as 'no data'."          # the page's own sentence (js/compare.js)
EXPECT["notes"] = [   # each sentence once, in the order of first appearance; the clock sentence belongs to every walk, the others to one walk each
    {"who": "All walks", "text": ALIGN_NOTE},
    {"who": "P01 - synthetic walk A", "text": GPS_NOTE},
    {"who": "P04 - synthetic walk D", "text": compare.NOTE_NO_VALUES},
    {"who": "P04 - synthetic walk D", "text": HOT_MISSING},                       # walk D has no air temperature, so its hottest minute is "no data" and the page says why
    {"who": "P05 - synthetic walk E", "text": compare.NOTE_NO_ROUTE},
]
EXPECT["hr"]["P01 - synthetic walk A"] = {"mean": "82.5 bpm", "max": "95 bpm"}
EXPECT["hr"]["P02 - synthetic walk B"] = {"mean": "75 bpm", "max": "88 bpm"}


# ---------------------------------------------------------------------------------------------------- the test server
def grey_tile() -> bytes:
    """A 256 x 256 grey PNG, made here (no picture file anywhere)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xcc" * 256 for _ in range(256))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


STATE = types.SimpleNamespace(tiles={"ok": 0, "missing": 0}, lock=threading.Lock(), stub=None, tile=grey_tile())


@route("GET", r"mocktile/(?P<kind>ok|missing)/(?P<z>\d+)/(?P<x>\d+)/(?P<y>\d+)\.png")
def mock_tile(req):
    with STATE.lock:
        STATE.tiles[req.params["kind"]] += 1
    if req.params["kind"] == "missing":
        raise HttpError(404, "There is no such tile.")
    return Response.bytes(STATE.tile, "image/png")


@route("GET", r"mocktile-count")
def mock_tile_count(req):
    with STATE.lock:
        return Response.json(dict(STATE.tiles))


@route("GET", r"selftest-expect")
def expected(req):
    return Response.json(EXPECT)


@route("GET", r"selftest-counts")
def counts(req):
    return Response.json({"metrics_calls": len(STATE.stub.calls), "max_at_once": STATE.stub.most})


def start_server(tmp: Path):
    """The real server with the made-up walks and a stand-in for gazewake.metrics that returns the literal numbers (slowly, so that overlapping requests show)."""
    (tmp / "walk.zip").write_bytes(b"not a real export")                                       # the made-up sessions never read it
    entries = [library.LibraryEntry(tc.secrets.token_hex(8), label, str(tmp / "walk.zip"), None) for label in LABELS]
    STATE.stub = tc.stub_metrics(tc.metrics_for(METRICS), delay=0.04)
    mock.patch.object(compare, "_load_metrics", lambda: STATE.stub).start()
    srv = server.GazeWakeServer(entries, selftest=True, session_factory=build_session, annotations_dir=tmp / "annotations", token=TOKEN)
    srv.start_in_thread()
    return srv


# ---------------------------------------------------------------------------------------------------- results
ROWS = []


def add(name, ok, detail="", ms=0):
    ROWS.append({"name": name, "ok": bool(ok), "detail": detail, "ms": ms})
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail}" if detail and not ok else ""), flush=True)


def checked(name):
    """Decorator: runs a check on the real page, records PASS or the reason for FAIL (an exception is a FAIL, never a crash of the run)."""
    def wrap(fn):
        def run(*args, **kw):
            t0 = time.time()
            try:
                detail = fn(*args, **kw) or ""
                add(name, True, detail, round((time.time() - t0) * 1000))
            except (AssertionError, CdpError) as e:
                add(name, False, str(e), round((time.time() - t0) * 1000))
        return run
    return wrap


def require(condition, message):
    if not condition:
        raise AssertionError(message)


# ---------------------------------------------------------------------------------------------------- the real page, driven through the DevTools protocol
INCIDENTS = """window.__incidents = [];
document.addEventListener('securitypolicyviolation', (e) => window.__incidents.push('blocked: ' + e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('error', (e) => window.__incidents.push('error: ' + e.message));
window.addEventListener('unhandledrejection', (e) => window.__incidents.push('rejection: ' + (e.reason && e.reason.message || e.reason)));"""
ACTIVE = """(() => { const e = document.activeElement; if (!e) return null;
  return {tag: e.tagName, cls: String(e.className), key: e.dataset ? e.dataset.key || '' : '', id: e.id || '', text: (e.textContent || '').trim().slice(0, 40), href: e.getAttribute('href') || '',
          outline: getComputedStyle(e).outlineStyle, outlineWidth: getComputedStyle(e).outlineWidth}; })()"""
READY = "document.querySelector('.cmp') !== null && document.querySelector('.cmp').dataset.state === 'ready'"      # the page says itself when everything is read and the map is built
FRAMES = "new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))"                    # two painted frames: what was changed is on the screen


def frames(page):
    page.evaluate(FRAMES, await_promise=True)


def phase(name):
    """Decorator for a whole group of steps: an exception that is not a failed check (a crash of the page, a lost connection) becomes a FAIL row instead of ending the run."""
    def wrap(fn):
        def run(*args, **kw):
            try:
                return fn(*args, **kw)
            except Exception as e:                                                              # noqa: BLE001 - the table of results must always be printed
                add(f"phase: {name}", False, f"{type(e).__name__}: {str(e)[:400]}")
                return None
        return run
    return wrap


def open_real_page(edge, srv, width=1280, height=720, dark=False, scale=1.0, forced=False, query=""):
    page = edge.new_page()
    page.bring_to_front()                                                                           # a hidden tab gets no animation frames
    page.set_viewport(width, height, scale)
    feats = {"prefers-color-scheme": "dark" if dark else "light"}
    if forced:
        feats["forced-colors"] = "active"
    page.emulate(feats)
    page.call("Network.enable")
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": INCIDENTS})
    page.navigate(srv.url + "compare" + query)
    page.wait_for(READY, timeout=60)
    frames(page)
    return page


def requests_seen(page):
    return [e["params"]["request"]["url"] for e in page.events if e["method"] == "Network.requestWillBeSent"]


def statuses_seen(page):
    return [(e["params"]["response"]["url"], e["params"]["response"]["status"]) for e in page.events if e["method"] == "Network.responseReceived"]


@checked("real page: it loads at /compare, reads every walk, and nothing is blocked, fails or leaves this PC")
def check_real_page(page, srv):
    incidents = page.evaluate("window.__incidents")
    require(incidents == [], f"incidents: {incidents}")
    status = page.evaluate("document.querySelector('.cmp-status').textContent")
    require(status == "10 of 11 walks are shown. 1 could not be read (see the list above).", f"status: {status}")
    rows = page.evaluate("document.querySelectorAll('.cmp-table tbody tr').length")
    require(rows == 10, f"{rows} rows")
    outside = [u for u in requests_seen(page) if not u.startswith(f"http://127.0.0.1:{srv.server_address[1]}/t/{TOKEN}/") and not u.endswith("/favicon.ico")]
    require(not outside, f"requests to other addresses: {outside}")
    bad = [(u.split(TOKEN + "/")[-1], s) for u, s in statuses_seen(page) if s >= 400 and not u.endswith("/favicon.ico")]
    require(len(bad) == 1 and bad[0][1] == 500 and bad[0][0].endswith("/compare"), f"unexpected answers: {bad}")
    ctype = page.evaluate("document.querySelector('meta[name=referrer]').content")
    require(ctype == "origin", "referrer policy of the page")
    wide = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    require(wide <= 1, f"the page is {wide}px wider than the window")
    link = page.evaluate("document.querySelector('.cmp-back').getAttribute('href')")
    require(link == "./", f"the way back: {link}")
    csv = page.evaluate("document.querySelector('a.cmp-button[download]').getAttribute('href')")
    require(csv == f"/t/{TOKEN}/api/compare.csv", f"csv link {csv}")
    notes = page.evaluate("[...document.querySelectorAll('.cmp-notes li')].map((li) => li.textContent)")
    require(len(notes) == 5 and notes[0].startswith("All walks: "), f"notes: {notes}")
    return "10 rows, only this PC, one expected 500"


@checked("real page: 'Back to the viewer' leads to the walk the page was opened from (?rid=), and to the viewer's start otherwise")
def check_back_link(edge, srv):
    page = open_real_page(edge, srv)
    try:
        rid = page.evaluate("fetch(location.pathname.replace(/compare$/, '') + 'api/library').then((r) => r.json()).then((l) => l[0].rid)", await_promise=True)
        require(page.evaluate("document.querySelector('.cmp-back').getAttribute('href')") == "./", "without ?rid= the link is the viewer's start")
    finally:
        page.close()
    for query, want in ((f"?rid={rid}", f"./?rid={rid}"), ("?rid=" + "ab" * 8, "./"), ("?rid=%3Cscript%3E", "./"), ("?rid=", "./")):
        page = open_real_page(edge, srv, query=query)
        try:
            got = page.evaluate("document.querySelector('.cmp-back').getAttribute('href')")
            require(got == want, f"{query}: the link is {got}, wanted {want}")
            if want != "./":
                require(page.evaluate("document.querySelector('.cmp-back').href") == f"http://127.0.0.1:{srv.server_address[1]}/t/{TOKEN}/?rid={rid}", "the link resolves to the viewer under the secret address")
        finally:
            page.close()


def press_enter(page):
    """The Enter key as a keyboard sends it: a key-down WITH its character (tools/cdp.py's key() leaves the character out, and a button needs it)."""
    base = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13}
    page.call("Input.dispatchKeyEvent", dict(base, type="keyDown", text="\r"))
    page.call("Input.dispatchKeyEvent", dict(base, type="keyUp"))


def descriptor(page):
    return page.evaluate(ACTIVE)


@checked("keyboard: Tab goes through the page in reading order, with a visible focus")
def check_tab_order(page):
    page.evaluate("document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0)")
    seen = []
    for _ in range(40):
        page.key("Tab", "Tab")
        d = descriptor(page)
        seen.append(d)
        if d and d["key"] == "fixations":
            break
    names = [(d["cls"].split()[0] if d["cls"] else d["tag"], d["key"] or d["id"]) for d in seen]
    first = names[0]
    require(first[0] == "skip-link", f"the first stop is {first}")
    flat = [n[0] + ":" + n[1] for n in names]
    wanted = ["skip-link:", "cmp-back:", "SELECT:cmp-colour", "cmp-button:"]
    at = [flat.index(w) for w in wanted if w in flat]
    require(len(at) == len(wanted) and at == sorted(at), f"order of the first stops: {flat[:8]}")
    keys = [n[1] for n in names if n[0] == "cmp-sort"]
    require(keys == ["label", "duration", "distance", "speed", "mean", "max", "hot", "fixations"], f"sort buttons in order: {keys}")
    require(flat.index("cmp-sort:label") > flat.index("cmp-button:"), "the table comes after the choices")
    require(all(d["outline"] != "none" and d["outlineWidth"] != "0px" for d in seen if d["cls"] and "cmp-sort" in d["cls"]), "a focused sort button shows an outline")
    zoom = [n for n in flat if n.startswith("leaflet-control-zoom") or n.startswith("cmp-fit")]
    require(len(zoom) >= 2, f"the map's zoom buttons can be reached with Tab ({flat})")
    return " > ".join(flat[:14]) + " ..."


@checked("keyboard: the skip link moves to the table of walks")
def check_skip_link(page):
    page.navigate(page.evaluate("location.href.split('#')[0]"))
    page.wait_for(READY, timeout=60)
    page.evaluate("window.scrollTo(0, 0)")
    page.key("Tab", "Tab")
    d = descriptor(page)
    require("skip-link" in d["cls"], f"first stop {d}")
    press_enter(page)
    page.wait_for("location.hash === '#cmp-h-table'", timeout=5)
    frames(page)
    top = page.evaluate("document.getElementById('cmp-h-table').getBoundingClientRect().top")
    require(-2 <= top < 200, f"the table heading is {top}px from the top after the skip link")


@checked("keyboard: Enter and Space on a column name sort the table, Enter on a walk's name selects it, Escape clears")
def check_keys(page):
    first = lambda: page.evaluate("document.querySelector('.cmp-table tbody tr th .cmp-pick-name').textContent")
    sort_of = lambda key: page.evaluate(f"document.querySelector('.cmp-sort[data-key=\"{key}\"]').parentElement.getAttribute('aria-sort')")
    page.evaluate("document.querySelector('.cmp-sort[data-key=\"distance\"]').focus()")
    press_enter(page)
    page.wait_for("document.querySelector('.cmp-sort[data-key=\"distance\"]').parentElement.getAttribute('aria-sort') === 'ascending'", timeout=5)
    require(first() == "P02 - synthetic walk B", f"Enter: first row {first()}")
    require(descriptor(page)["key"] == "distance", "the focus stays on the column name that was pressed")
    page.key(" ", "Space")
    page.wait_for("document.querySelector('.cmp-sort[data-key=\"distance\"]').parentElement.getAttribute('aria-sort') === 'descending'", timeout=5)
    require(first() == "P01 - synthetic walk A", f"Space: first row {first()}")
    page.key("Tab", "Tab")
    require(descriptor(page)["key"] == "speed", "Tab goes on to the next column name")
    page.evaluate("document.querySelector('.cmp-sort[data-key=\"label\"]').focus()")
    press_enter(page)
    page.wait_for("document.querySelector('.cmp-sort[data-key=\"label\"]').parentElement.getAttribute('aria-sort') === 'ascending'", timeout=5)
    require(first() == "P01 - synthetic walk A" and sort_of("distance") == "none", "back to the order of the library")
    page.evaluate("document.querySelector('tr[data-rid] .cmp-pick').focus()")
    row = page.evaluate("document.querySelector('tr[data-rid] .cmp-pick .cmp-pick-name').textContent")
    press_enter(page)
    page.wait_for("!document.querySelector('.cmp-selected').hidden", timeout=5)
    shown = page.evaluate("document.querySelector('.cmp-selected').textContent")
    require(row in shown and "Open this walk in the viewer" in shown, f"selection panel: {shown}")
    require(descriptor(page)["tag"] == "BUTTON" and descriptor(page)["cls"].startswith("cmp-pick"), "the focus stays on the walk's name")
    page.key("Escape", "Escape")
    page.wait_for("document.querySelector('.cmp-selected').hidden", timeout=5)
    page.evaluate("document.querySelector('tr[data-rid] .cmp-pick').focus()")
    page.key(" ", "Space")
    page.wait_for("!document.querySelector('.cmp-selected').hidden", timeout=5)
    page.evaluate("document.querySelector('.cmp-selected button').click()")
    page.wait_for("document.querySelector('.cmp-selected').hidden", timeout=5)


def shoot(page, shots, name, scroll=None):
    if not shots:
        return None
    if scroll:
        page.evaluate(f"document.querySelector('{scroll}').scrollIntoView({{block: 'start'}})")
    frames(page)
    path = str(Path(shots) / f"{name}.png")
    page.screenshot(path)
    return path


@phase("screenshots")
def screenshots(edge, srv, shots):
    """The page at the window sizes people have, in light, dark and forced colours; the pictures are for LOOKING at (they show made-up walks)."""
    if not shots:
        return
    Path(shots).mkdir(parents=True, exist_ok=True)
    for label, w, h, scale, dark, forced in [("1280x720_light", 1280, 720, 1.0, False, False), ("1280x720_dark", 1280, 720, 1.0, True, False),
                                             ("1920x1080_light", 1920, 1080, 1.0, False, False), ("1920x1080_dark", 1920, 1080, 1.0, True, False),
                                             ("1280x720_forced_colours", 1280, 720, 1.0, False, True), ("1366x768_at_125_percent", 1093, 614, 1.25, False, False)]:
        page = open_real_page(edge, srv, w, h, dark, scale, forced)
        try:
            shoot(page, shots, f"{label}_1_top")
            shoot(page, shots, f"{label}_2_table", "#cmp-h-table")
            shoot(page, shots, f"{label}_3_notes", "#cmp-h-notes")
            shoot(page, shots, f"{label}_4_plots", "#cmp-h-plots")
            if label in ("1280x720_light", "1920x1080_dark"):
                page.evaluate("document.querySelector('tr[data-rid] .cmp-pick').click(); window.scrollTo(0, 0)")
                page.wait_for("!document.querySelector('.cmp-selected').hidden", timeout=5)
                shoot(page, shots, f"{label}_5_selected")
                page.evaluate("document.querySelector('#cmp-colour').value = ''; document.querySelector('#cmp-colour').dispatchEvent(new Event('change')); window.scrollTo(0, 0)")
                page.wait_for("/One colour per walk/.test(document.querySelector('.cmp-legend').textContent)", timeout=5)
                shoot(page, shots, f"{label}_6_one_colour_per_walk")
        finally:
            page.close()
        print(f"saved the screenshots of {label}", flush=True)


# ---------------------------------------------------------------------------------------------------- map checks that need a real mouse (the self-test page in manual mode)
MANUAL = "static/selftest/compare.html?manual=1"
POINT = """(async () => {
  const label = %s, index = %d;
  const lib = await (await fetch(window.__api.base + 'api/library')).json();
  const rid = lib.find((e) => e.label === label).rid;
  const data = await (await fetch(window.__api.base + 'api/rec/' + rid + '/compare')).json();
  const map = window.__page.map, box = map.getContainer().getBoundingClientRect();
  const p = map.latLngToContainerPoint([data.route.lat[index], data.route.lon[index]]);
  return {x: box.left + p.x, y: box.top + p.y, rid, t: data.route.t_ms[index], inside: p.x > 0 && p.y > 0 && p.x < box.width && p.y < box.height};
})()"""


def point_of(page, label, index):
    return page.evaluate(POINT % (repr(label).replace("'", '"'), index), await_promise=True)


def mouse_move(page, x, y):
    page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": "none"})


@phase("map and dark mode with a real mouse")
def mouse_checks(edge, srv):
    page = edge.new_page()
    page.bring_to_front()
    page.set_viewport(1280, 720)
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": INCIDENTS})
    page.navigate(srv.url + MANUAL)
    page.wait_for("window.__page !== undefined", timeout=20)
    page.evaluate("window.__page.ready", await_promise=True, timeout=60)
    page.wait_for(READY, timeout=60)
    page.evaluate("document.querySelector('.cmp-map-view').scrollIntoView({block: 'center'}); 0")
    frames(page)
    label = "P01 - synthetic walk A"

    @checked("map: a real click on a route selects that walk, a click on empty map clears it")
    def click_select():
        p = point_of(page, label, 100)
        require(p["inside"], f"the point is outside the map: {p}")
        page.click_at(p["x"], p["y"])
        page.wait_for(f"window.__page.state().selected === '{p['rid']}'", timeout=5)
        s = page.evaluate("window.__page.state()")
        require(s["selectedName"] == label, f"selected {s['selectedName']}")
        require(s["selectedLink"] == f"/t/{TOKEN}/?rid={p['rid']}", f"link {s['selectedLink']}")
        require(any(r["opacity"] < 0.5 for r in s["map"]["runs"]), "the others fade")
        far = page.evaluate("(() => { const b = window.__page.map.getContainer().getBoundingClientRect(); return [b.right - 50, b.top + 50]; })()")
        page.click_at(far[0], far[1])
        page.wait_for("window.__page.state().selected === null", timeout=5)

    @checked("map: pointing at a route says which walk, how far into it and the value")
    def hover():
        p = point_of(page, label, 100)
        page.evaluate("window.__mm = 0; window.__page.map.on('mousemove', () => { window.__mm++; }); 0")
        for n, dx in enumerate((-30, -3, 0), 1):                                                  # small steps, each one handled before the next (the browser merges moves that come at once)
            mouse_move(page, p["x"] + dx, p["y"] + dx)
            frames(page)                                                                           # a headless browser hands a mouse move on only with the next painted frame
            page.wait_for(f"window.__mm >= {n}", timeout=5)
        want = (f"(() => {{ const t = document.querySelector('.cmp-tip-hover'); return !!t && t.textContent.includes({label!r}) "
                f"&& /1[.][67] min since the start/.test(t.textContent) && t.textContent.includes('Air temperature 33 {DEGREE}'); }})()")
        # fix 100 is 100 s into the walk (1.7 minutes; the fix next to the pointer may be one or two seconds off); the step that covers it is 33 degrees (60 s .. 120 s)
        page.wait_for(want, timeout=5)
        mouse_move(page, p["x"] + 400, p["y"] + 100)
        page.wait_for("document.querySelector('.cmp-tip-hover') === null", timeout=5)

    @checked("map: the zoom button works and the 'Fit' button returns to the view of all routes")
    def fit_button():
        everything = """(async () => {
          const lib = await (await fetch(window.__api.base + 'api/library')).json();
          const b = window.__page.map.getBounds();
          for (const e of lib) {
            const d = await (await fetch(window.__api.base + 'api/rec/' + e.rid + '/compare')).json();
            if (d.route && !d.route.lat.every((la, i) => b.contains([la, d.route.lon[i]]))) return false;
          }
          return true;
        })()"""
        require(page.evaluate(everything, await_promise=True), "at first every route is in the view")
        for _ in range(3):
            before = page.evaluate("window.__page.state().map.zoom")
            page.evaluate("document.querySelector('.leaflet-control-zoom-in').click()")
            page.wait_for(f"window.__page.state().map.zoom > {before} && !document.querySelector('.leaflet-map-pane').classList.contains('leaflet-zoom-anim')", timeout=5)
        require(not page.evaluate(everything, await_promise=True), "after zooming in, some routes are out of the view")
        zoomed = page.evaluate("window.__page.state().map.zoom")
        page.evaluate("document.querySelector('.cmp-fit').click()")
        page.wait_for(f"window.__page.state().map.zoom < {zoomed} && !document.querySelector('.leaflet-map-pane').classList.contains('leaflet-zoom-anim')", timeout=5)
        require(page.evaluate(everything, await_promise=True), "'Fit' brings every route back into the view")

    click_select()
    hover()
    fit_button()

    @checked("dark mode: the colours of the page, the map and the plots follow the system")
    def dark_mode():
        page.emulate({"prefers-color-scheme": "dark"})
        page.wait_for("window.__page.state().mode === 'dark'", timeout=10)
        s = page.evaluate("window.__page.state()")
        require(page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(18, 18, 18)", "the page is dark")
        want = page.evaluate("window.__helpers.binColour('dark', 0)")
        require(any(r["color"] == want for r in s["map"]["runs"]), f"the coldest colour is the dark palette's ({want})")
        require(not any(r["color"] == page.evaluate("window.__helpers.binColour('light', 0)") for r in s["map"]["runs"]), "no light colour is left on the map")
        line = page.evaluate("getComputedStyle(document.querySelector('.cmp-grid')).getPropertyValue('--plot-line').trim()")
        require(line == "#3987e5", f"plot line colour {line}")
        require(s["cards"] and all(c["spec"]["colour"] == "#3987e5" for c in s["cards"]), "the plots are drawn in the dark line colour")
        page.emulate({"prefers-color-scheme": "light"})
        page.wait_for("window.__page.state().mode === 'light'", timeout=10)

    dark_mode()
    page.close()


@phase("the real page")
def real_page_checks(edge, srv):
    page = open_real_page(edge, srv)
    try:
        check_real_page(page, srv)
        check_tab_order(page)
        check_skip_link(page)
        check_keys(page)
    finally:
        page.close()
    check_back_link(edge, srv)


# ---------------------------------------------------------------------------------------------------- main
@phase("the self-test page")
def in_page_run(edge, srv, args):
    """Runs static/selftest/compare.html and returns its rows."""
    srv.selftest_results.clear()
    srv.selftest_event.clear()
    page = edge.new_page()
    page.bring_to_front()
    page.set_viewport(1280, 720)
    t0 = time.time()
    page.navigate(srv.url + "static/selftest/compare.html" + (f"?only={args.only}" if args.only else ""))
    seen, final = 0, None
    while final is None and time.time() - t0 < args.timeout:
        srv.selftest_event.wait(3)
        srv.selftest_event.clear()
        while seen < len(srv.selftest_results):
            r = srv.selftest_results[seen]
            seen += 1
            if r.get("kind") == "progress":
                print(f"  [{time.time() - t0:5.0f} s] {r.get('text', '')}", flush=True)
            elif r.get("final"):
                final = r
    page.close()
    if final is None:
        add("self-test page", False, f"the page did not report within {args.timeout} s")
        return
    if final.get("fatal"):
        add("self-test page", False, "stopped early: " + final["fatal"][:600])
    print(f"\nbrowser: {final.get('userAgent', '?').split(' ')[-1]}  window {final.get('window')}  took {final.get('seconds')} s\n")
    for t in final.get("tests", []):
        ROWS.append({"name": t["name"], "ok": t["ok"], "detail": t.get("detail") or "", "ms": t["ms"]})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--edge", default=None)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--only", default="", help="run only the in-page checks whose name contains this text (the real-page checks are then skipped)")
    ap.add_argument("--shots", default=None, help="folder for screenshots of the page (PNG)")
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="gazewake_compare_"))
    srv = start_server(tmp)
    try:
        with Edge(args.edge, extra=[BLOCK_TILES]) as edge:
            in_page_run(edge, srv, args)
            if not args.only:
                real_page_checks(edge, srv)
                mouse_checks(edge, srv)
                screenshots(edge, srv, args.shots)
    finally:
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(tmp, ignore_errors=True)
    width = max([len(r["name"]) for r in ROWS] + [10])
    print(f"\n{'#':>3}  {'result':6}  {'check':{width}}  {'ms':>6}  detail")
    for i, r in enumerate(ROWS, 1):
        detail = (r["detail"] or "").replace("\n", " ")
        print(f"{i:>3}  {'PASS' if r['ok'] else 'FAIL':6}  {r['name']:{width}}  {r['ms']:>6}  {detail if not r['ok'] else detail[:120]}")
    failed = [r for r in ROWS if not r["ok"]]
    print(f"\n{len(ROWS) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed or not ROWS else 0


if __name__ == "__main__":
    sys.exit(main())
