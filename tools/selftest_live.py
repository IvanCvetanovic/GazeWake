"""Developer check of the "Live" feature on the REAL program (browser self-test; everything is made up: made-up sources, a made-up recording, no device and no real participant).

    python -I -B -X utf8 tools/selftest_live.py --clip "<folder>/clip90.mp4" [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--only <part of a name>] [--soak-minutes 20]
    python -I -B -X utf8 tools/selftest_live.py --clip "<folder>/clip90.mp4" --pages-only | --real-only      # only the cases of the page | only the real program
    python -I -B -X utf8 tools/selftest_live.py --clip "<folder>/clip90.mp4" --shots <folder>               # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when --clip is not given).
THE FEATURE IS SWITCHED ON for the whole run (GAZEWAKE_FEATURES=live, a throw-away GAZEWAKE_HOME and a live.json that lists made-up sources are set up before anything of GazeWake is
imported: the switch is read once); the one story about "switched off" starts a SECOND program in a fresh interpreter without the switch. Nothing here talks to a device: the sources are
the made-up kind, driven by hand with a MANUAL clock, and the one kind that needs a package (a serial line) is refused by the test's own factory, so that no package of this PC is ever
loaded and no port is opened. This file JOINS the halves: the page, the real routes, the real hub and rings, the real recorder, the real importer.
What happens:
  * PART 1, the cases of the page. Headless Microsoft Edge opens gazewake/web/selftest/live.html (light, dark and Windows high-contrast colours), which runs the cases of live_cases.js
    (the tab against a FAKE server inside the page, time moved by hand) and posts the result to api/selftest. This script prints a PASS / FAIL table and checks the wording of every text
    the tab showed with tests/contract.py;
  * PART 2, the REAL program (self-test mode, loopback only, throw-away folders, the real viewer page with the Live tab in the real analysis drawer), in the order the stories need each other:
      - the TAB: with the switch on the drawer has eight tabs, the banner is there and cannot be closed, one card per source of live.json, the badges (made-up data / unverified), no
        folder and no file is made by looking, nothing is asked for while another tab is open, nothing leaves the program's own address;
      - LIVE.JSON: missing, empty and unusable are said in calm words (no card, no banner, nothing made on disk by looking, no text of the file and no path in the tab), 'Read live.json again' with a
        real click brings the cards, and the server refuses to read the file again while a source runs;
      - two DROPS in the line: real clicks start two sources, a stretch of one source's values is never made twice (the clock jumps, the source makes only its newest second): a hole longer than the
        source's stall limit (the server calls it a stall, 60 values missing, worked out by hand) and a shorter one (a late stretch, 10 missing). The line of that source is cut at the pixels worked
        out here from the times, both gap bands are drawn, the card counts the gaps and the values missing (70), the server's own answer holds the kinds, counts and times worked out here, the other
        source's line is whole; the last values in the table against an independent formula; the answers against the hand-written validators of tests/contract_live.py (shapes, no path, no port name);
      - HIDDEN: polling stops when another tab is chosen, when the drawer is closed and when the page is hidden, and starts again when the tab is shown (judged by the server's request log, with a
        positive control that polls do arrive while shown);
      - RECORD: a real click on Start recording with a label typed by real key presses, a stretch of values, a real click on Stop; the session is in the list with its file names; the files for
        the viewer are read by the real importer (rows, times, values against an independent formula, the group says "simulated") and by the real session; the raw record has every row; nothing was
        made outside the live folder of the home folder;
      - INTERRUPTED: a copy of a recording that was still being written, its last line cut in the middle, is listed as interrupted; a real click on Rebuild makes the files for the viewer, which hold
        exactly the whole lines of the raw record (counted here, times and values compared), and the raw record is not touched;
      - REAL TIME, REAL THREADS: a source started with a real click runs on its own thread, values arrive without anyone stepping anything, Stop ends it, no thread of the feature is left;
      - the COLOURS (dark, forced) and the LAYOUT: the drawer at 1093 x 614 at 125 % with EIGHT tabs (the seven that are always there and Live), the targets of selftest/layout.js on every tab and
        on the Live tab with sources, a recording and sessions open;
      - the SOAK: the tab mounted on the real routes (selftest/live.html?real=1, so that the tab's own counters can be read), accelerated by a manual clock: minutes of values from a 200 Hz source
        while a recording runs; rows made = rows the tab received (and none was left out of the chart's accounting) = rows in the raw record = rows of the file for the viewer; what the tab
        holds stops growing at its own limit (a plateau, judged against the first reading, never against a number), the browser's own count of the page's nodes and listeners does not grow in the second
        half either (the values are in typed arrays outside the JavaScript heap, so the heap alone could not show a store that grows), and neither does the server's ring;
      - SWITCHED OFF: a second program started without the switch has no tab, no request for the tab's files or routes, files of the tab and its routes answer 404 (also in other letter cases and with a
        %-written letter), nothing of the feature was imported, no thread started and nothing written there (even though a live.json lies in its folder).
There is NO threshold on real timing anywhere: headless Edge composes in software, so what is judged is arithmetic on the rows and exact relations between what the server produced and what the
page shows. A wait for something that must NOT happen is sized from the poll interval that the server tells the page, with a positive control.
Edge runs with a throw-away profile and is stopped by its own process id. Exit code 0 = everything passed. GAZEWAKE_SELFTEST_WEB=<folder> serves that copy of gazewake/web instead (used to prove
that these checks fail on a damaged copy; unset it for a check of the real folder). The Edge lock of the workflow (one browser test at a time) is taken by whoever starts this file.
"""
import atexit
import contextlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = tempfile.mkdtemp(prefix="gazewake live home ")
atexit.register(shutil.rmtree, HOME, ignore_errors=True)      # also when the run stops before main() does its own clean-up (--help, no clip, no Edge)
FAILED: list[str] = []                                         # the names of the checks that failed, printed again at the very end
SERIAL_PORT = "COM" + "77"                                     # a made-up port name planted in live.json: no page, answer or file may show it (assembled here, so that it is not a literal)
CONFIG = {"version": 1, "note": "made-up sources for the self-test", "sources": [
    {"id": "sine", "kind": "simulated", "label": "Made-up sine", "rate_hz": 20, "channels": [
        {"label": "Slow wave", "unit": "a.u.", "wave": "sine", "frequency_hz": 0.5, "amplitude": 1.0},
        {"label": "Fast wave", "unit": "a.u.", "wave": "square", "frequency_hz": 2.0, "amplitude": 2.0, "offset": 10.0}]},
    {"id": "ramp", "kind": "simulated", "label": "Made-up ramp", "rate_hz": 10, "channels": [
        {"label": "Ramp", "unit": "a.u.", "wave": "ramp", "frequency_hz": 0.1, "amplitude": 5.0}]},
    {"id": "fast", "kind": "simulated", "label": "Made-up fast wave", "rate_hz": 200, "channels": [
        {"label": "Fast sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 3.0, "amplitude": 1.0},
        {"label": "Fast ramp", "unit": "a.u.", "wave": "ramp", "frequency_hz": 1.0, "amplitude": 2.0, "offset": 1.0}]},
    {"id": "belt", "kind": "serial", "label": "Chest belt (a label typed by the owner)", "port_name": SERIAL_PORT, "rate_hz": 20, "channels": ["Stretch"]},
]}
Path(HOME, "live.json").write_text(json.dumps(CONFIG, indent=1), encoding="utf-8")
os.environ["GAZEWAKE_FEATURES"] = "live"              # BEFORE the first import of gazewake: the switch is read once, when the server module is imported
os.environ["GAZEWAKE_HOME"] = HOME                     # live.json and the folder of the sessions are looked for here, never in the real %LOCALAPPDATA%\GazeWake
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import argparse  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from fractions import Fraction  # noqa: E402

import cdp  # noqa: E402
import contract  # noqa: E402
import contract_live as cl  # noqa: E402
import live_oracle as oracle  # noqa: E402  (waves worked out in a second way, importing nothing of gazewake)
import selftest_shell as shell  # noqa: E402  (LAYOUT, CLIPPING, READY, DRAWER: the way the shell check judges the layout)
import synthetic  # noqa: E402
from gazewake import api_live, library, live_sources, routes, server, signals  # noqa: E402
from gazewake.session import Session  # noqa: E402

if "live" not in routes.FEATURES:
    sys.exit("The feature 'live' is not loaded although GAZEWAKE_FEATURES names it: this check cannot run (is gazewake/api_live.py importable?).")
if os.environ.get("GAZEWAKE_SELFTEST_WEB"):
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

PAGE = "static/selftest/live.html"
SIZE = (1093, 614)
DPR = 1.25
NS = 1_000_000_000
START = 1_700_000_000 * NS                                # the made-up start of the manual clock (2023-11-14T22:13:20Z)
# the tabs of the drawer when the server has the live feature and no other optional one, in order (written out here; the program's own list is never used to judge itself)
TABS = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey", "live"]
TAB_LABELS = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey", "Live"]
P = "#an-panel-live"
STRIP_H, AXIS_H, PLOT_LEFT, PLOT_RIGHT = 56, 22, 54, 8      # the drawing of one chart: a strip per channel, the time axis below, the plot between the two margins (js/live.js GEOM)
GAP_BAND_H = 36                                           # a strip's plot is 56 - 15 - 5 pixels high: a band of a reported gap is this high
WINDOW_MS = 30_000                                        # the window the tab starts with ("30 seconds")
INCIDENTS = """window.__incidents = [];
document.addEventListener('securitypolicyviolation', (e) => window.__incidents.push('blocked: ' + e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('error', (e) => window.__incidents.push('error: ' + e.message));
window.addEventListener('unhandledrejection', (e) => window.__incidents.push('rejection: ' + (e.reason && e.reason.message || e.reason)));"""
# a recording of what the tab asks its charts to draw (which strokes and rectangles, at which pixels), for the charts of this tab only; nothing is read back from a picture
CHART_SPY = r"""(() => {
  const real = HTMLCanvasElement.prototype.getContext;
  const spies = new WeakMap();
  HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
    const ctx = real.call(this, kind, ...rest);
    if (kind !== '2d' || !ctx || !this.classList.contains('lv-canvas')) return ctx;
    if (spies.has(this)) return spies.get(this).proxy;
    const spy = { frames: [], state: { strokeStyle: '', fillStyle: '', lineWidth: 1, dash: [] }, drawn: 0 };
    let frame = null;
    const note = (m, a) => {
      if (m === 'setTransform') { frame = { strokes: [], rects: [], path: [] }; spy.frames.push(frame); spy.drawn++; if (spy.frames.length > 3) spy.frames.shift(); }
      if (!frame) return;
      if (m === 'beginPath') frame.path = [];
      else if (m === 'moveTo' || m === 'lineTo') frame.path.push([a[0], a[1]]);
      else if (m === 'stroke') frame.strokes.push({ pts: frame.path.slice(), style: spy.state.strokeStyle, width: spy.state.lineWidth, dash: spy.state.dash.slice() });
      else if (m === 'fillRect') frame.rects.push({ x: a[0], y: a[1], w: a[2], h: a[3], style: spy.state.fillStyle });
      else if (m === 'setLineDash') spy.state.dash = Array.from(a[0]);
    };
    spy.proxy = new Proxy(ctx, {
      get(t, p) { const v = t[p]; if (typeof v === 'function') return (...a) => { note(String(p), a); return v.apply(t, a); }; return v; },
      set(t, p, v) { if (p === 'strokeStyle' || p === 'fillStyle' || p === 'lineWidth') spy.state[p] = v; t[p] = v; return true; },
    });
    spies.set(this, spy);
    return spy.proxy;
  };
  window.__lvFrame = (id) => {
    const c = document.querySelector('.lv-card[data-source="' + id + '"] canvas');
    const spy = c && spies.get(c);
    if (!spy || !spy.frames.length) return null;
    const f = spy.frames[spy.frames.length - 1];
    return { drawn: spy.drawn, cssWidth: parseFloat(c.style.width) || c.getBoundingClientRect().width, cssHeight: parseFloat(c.style.height) || c.getBoundingClientRect().height,
             strokes: f.strokes, rects: f.rects };
  };
})();"""
CLEAR_PREFS = "try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}"


class Check(AssertionError):
    pass


def require(condition, message):
    if not condition:
        raise Check(message)


# ---------------------------------------------------------------------------------------------------------------------------------
# the world: the real server over one made-up recording in the study folder layout
# ---------------------------------------------------------------------------------------------------------------------------------
def with_request_log(srv):
    """Makes the server write down every request line it receives (srv.requests: [(method, path without the secret and without the leading slash)]). What the server saw, not what the page says."""
    base = srv.RequestHandlerClass
    srv.requests = []
    token = srv.url.rstrip("/").rsplit("/", 1)[-1]

    class Logged(base):
        def parse_request(self):
            ok = super().parse_request()
            if ok:
                srv.requests.append((self.command, self.path.replace(f"/t/{token}/", "")))
            return ok

    srv.RequestHandlerClass = Logged
    return srv


class World:
    """Made-up recordings (video: the synthetic clip) scanned the way the program scans a study folder, a throw-away notes folder that starts empty, and the real server over them.
    walks: [(date folder, participant folder, seed, start_ns)]. With no walk there is no recording (the cases of the page do not need one)."""

    def __init__(self, clip: str, work: Path, walks=(), db: bool = False):
        work.mkdir(parents=True, exist_ok=True)
        os.environ["GAZEWAKE_TEST_CLIP"] = clip
        synthetic.SCENE_SIZE = (640, 480)                                  # the test clip is 640 x 480: the made-up gaze lives in the picture's own pixel space
        data, pts = synthetic.test_clip()
        seconds = round(pts[-1] / 1000 + 1)
        self.work = work
        self.library = work / "SampleWalks"
        self.zips: list[Path] = []
        self.starts: list[int] = []
        exports = []
        for day, code, seed, start_ns in walks:
            folder = self.library / day / code / "eyetracker"
            folder.mkdir(parents=True)
            exports.append(synthetic.build_export_zip(folder / "export.zip", seconds=seconds, deflate=False, blink_cells="keep", seed=seed, video_bytes=data, start_ns=start_ns))
            self.zips.append(folder / "export.zip")
            self.starts.append(start_ns)
        if walks and db:                                                        # a made-up database (a route for the map) for the first recording: the layout targets judge the map too
            synthetic.build_urban_heat_db(work / "urban_heat.sqlite", export=exports[0])
            self.entries = list(library.scan(str(self.library), db_path=str(work / "urban_heat.sqlite")))
        else:
            self.entries = list(library.scan(str(self.library))) if walks else []
        require(len(self.entries) == len(walks), f"the library holds {len(self.entries)} recordings")
        self.rids = [e.rid for e in self.entries]
        self.notes = work / "notes"
        self.notes.mkdir()
        self.srv = with_request_log(server.GazeWakeServer(self.entries, selftest=True, annotations_dir=str(self.notes)))
        self.srv.start_in_thread()
        self.url = self.srv.url
        self.origin = self.url.split("/t/")[0]

    def get(self, rel: str) -> bytes:
        with urllib.request.urlopen(self.url + rel, timeout=300) as r:
            return r.read()

    def get_json(self, rel: str):
        return json.loads(self.get(rel))

    def send_json(self, method: str, rel: str, body: dict):
        req = urllib.request.Request(self.url + rel, data=json.dumps(body).encode(), method=method, headers={"Content-Type": "application/json", "Origin": self.origin})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def status(self) -> dict:
        return self.get_json("api/live/status")

    def source(self, sid: str) -> dict:
        return next(s for s in self.status()["sources"] if s["id"] == sid)

    def polls(self) -> int:
        return sum(1 for m, p in self.srv.requests if m == "POST" and p == "api/live/poll")

    def live_requests(self, since: int = 0) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.srv.requests[since:] if "api/live" in p or "js/live.js" in p or "css/live.css" in p]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Report:
    def __init__(self, only: str = ""):
        self.rows: list[tuple[str, bool, str]] = []
        self.only = [part for part in only.lower().split("|") if part]            # (several parts are separated by |)

    def add(self, name: str, ok: bool, detail: str = ""):
        self.rows.append((name, bool(ok), detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail[:3000] if not ok else detail[:900]}" if detail else ""), flush=True)
        if not ok:
            FAILED.append(f"{name} - {detail.replace(chr(10), ' ')[:300]}")

    def run(self, name: str, fn, *args):
        if self.only and not any(part in name.lower() for part in self.only):
            return
        try:
            self.add(name, True, str(fn(*args) or ""))
        except (Check, AssertionError, cdp.CdpError) as e:
            self.add(name, False, f"{type(e).__name__}: {e}")
        except Exception as e:                                                            # noqa: BLE001 - the table of results must always be printed
            self.add(name, False, f"CRASH {type(e).__name__}: {str(e)[:500]}")

    @property
    def ok(self) -> bool:
        return bool(self.rows) and all(ok for _, ok, _ in self.rows)


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 1: the cases of the page
# ---------------------------------------------------------------------------------------------------------------------------------
MIN_CASES = 40                                           # (a run of every case has more than 40; a page that ran almost nothing is not a pass)


def run_page(srv, edge_path: str, size: tuple[int, int], scheme: str, dpr: float | None, only: str, timeout: int) -> tuple[bool, list[dict], list[dict]]:
    """Opens the self-test page in a fresh Edge with an inner window of `size` and the display scaling `dpr`, waits for the page's result. scheme: light | dark | forced."""
    url = srv.url + PAGE + (f"?only={only}" if only else "")
    final, seen = None, 0
    with cdp.Edge(edge_path) as edge:
        page = edge.new_page()
        page.set_viewport(size[0], size[1], dpr or 1.0)
        features = {"prefers-color-scheme": "dark" if scheme == "dark" else "light"}
        if scheme == "forced":
            features["forced-colors"] = "active"
        page.emulate(features)
        srv.selftest_results.clear()
        page.navigate(url, wait=60)
        t0 = time.time()
        while final is None and time.time() - t0 < timeout:
            srv.selftest_event.wait(2)
            srv.selftest_event.clear()
            while seen < len(srv.selftest_results):
                r = srv.selftest_results[seen]
                seen += 1
                if r.get("final"):
                    final = r
    srv.selftest_results.clear()
    if final is None:
        print(f"FAILED: the page did not report a result within {timeout} s.")
        FAILED.append(f"page cases ({scheme}): the page did not report a result within {timeout} s")
        return False, [], []
    print(f"  browser {final.get('userAgent', '?').split(' ')[-1]}, window {final.get('window')}, scale {final.get('dpr')}, {final.get('scheme')} colours"
          f"{', forced colors' if scheme == 'forced' else ''}, {final.get('seconds')} s")
    tests = final.get("tests", [])
    width = max([len(t["name"]) for t in tests] + [10])
    for t in tests:
        detail = (t.get("detail") or "").replace("\n", " ")
        mark = "SKIP" if t.get("skipped") else "PASS" if t["ok"] else "FAIL"
        print(f"  {mark}  {t['name']:{width}}  {detail[:130] if t['ok'] else detail}")
    skipped = [t for t in tests if t.get("skipped")]
    failed = [t for t in tests if not t["ok"]]
    FAILED.extend(f"page case ({scheme}): {t['name']} - {(t.get('detail') or '').replace(chr(10), ' ')[:300]}" for t in failed)
    if final.get("fatal"):
        print(f"  FATAL (the run stopped early): {final['fatal']}")
        FAILED.append(f"page cases ({scheme}): fatal - {final['fatal']}")
    print(f"  {len(tests) - len(failed)} passed, {len(failed)} failed, {len(skipped)} skipped (a case that was skipped makes the run fail)")
    enough = bool(only) or len(tests) >= MIN_CASES
    if not enough:
        print(f"  FAIL  only {len(tests)} cases ran (the list has more than {MIN_CASES})")
        FAILED.append(f"page cases ({scheme}): only {len(tests)} cases ran")
    return bool(final.get("ok")) and not skipped and enough, tests, final.get("texts", [])


def lint_texts(texts: list[dict]) -> list[str]:
    """The banned words of tests/contract.py (feelings, stress, deception, health claims ...) and its hedging rule, over every text the tab showed."""
    problems = []
    for item in texts:
        text = item["text"]
        for name, word in contract.banned_hits(text):
            problems.append(f"'{word}' ({name}) in {text[:90]!r} (shown in: {item['where'][:60]})")
    problems += contract.check_hedged([t["text"] for t in texts], where="the texts of the Live tab", only_interpreting=True)
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: the real program: tools
# ---------------------------------------------------------------------------------------------------------------------------------
def viewer(edge: "cdp.Edge", world: World, rid: str, size=SIZE, scale=DPR, scheme="light", forced=False, prefs: dict | None = None) -> "cdp.Page":
    """The real viewer page of one recording. The browser's saved choices of GazeWake are cleared on every load and `prefs` ({name: value}) put in their place, so that no earlier page of
    this browser decides the drawer. It listens for incidents and records what the tab's charts are asked to draw, and the network log is on."""
    page = edge.new_page()
    page.bring_to_front()
    page.set_viewport(size[0], size[1], scale)
    features = {"prefers-color-scheme": scheme}
    if forced:
        features["forced-colors"] = "active"
    page.emulate(features)
    page.call("Network.enable")
    put = "".join(f"localStorage.setItem({json.dumps('gazewake.' + k)}, {json.dumps(json.dumps(v))});" for k, v in (prefs or {}).items())
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": CLEAR_PREFS % put + INCIDENTS + CHART_SPY})
    page.navigate(f"{world.url}?rid={rid}", wait=60)
    page.wait_for(shell.READY, 60)
    return page


def requests_seen(page: "cdp.Page") -> list[str]:
    page.pump(0.4)
    return [e["params"]["request"]["url"] for e in page.events if e["method"] == "Network.requestWillBeSent"]


def no_incidents(page: "cdp.Page"):
    incidents = page.evaluate("window.__incidents")
    require(incidents == [], f"incidents on the page: {incidents}")


TAB_READY = f"!!document.querySelector('{P} .lv-status') && document.querySelector('{P} .lv-status').dataset.state === 'ready'"
# every piece of text a person can read in the tab: text nodes and the aria-label / title / placeholder of every element
TAB_TEXTS = """(() => { const root = document.querySelector('#an-panel-live'); const out = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); for (let n = w.nextNode(); n; n = w.nextNode()) { const t = n.nodeValue.replace(/\\s+/g, ' ').trim(); if (t) out.push(t); }
  for (const e of root.querySelectorAll('*')) for (const a of ['aria-label', 'title', 'placeholder']) { const v = e.getAttribute(a); if (v) out.push(v.replace(/\\s+/g, ' ').trim()); }
  return out; })()"""
# the tab has drawn what it was asked: two animation frames have passed, so the layout stands still (a condition, not a sleep)
SETTLED = "(async () => { await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); return true; })()"
TAP_POINT = """(() => { const want = %s; const e = [...document.querySelectorAll(%s)].find((n) => want === null || n.textContent.trim() === want);
  if (!e) return null; e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2; const at = document.elementFromPoint(x, y);
  const ok = !!at && (at === e || e.contains(at) || (!!at.closest('label') && at.closest('label') === e.closest('label')));
  return { x, y, ok, covered: ok ? '' : (at ? at.tagName.toLowerCase() + '.' + at.className : 'nothing') }; })()"""
FOCUS_OUT = "document.activeElement && document.activeElement.blur(); document.body.focus()"


def tap(page: "cdp.Page", selector: str, text: str | None = None):
    """A real mouse click in the middle of the first element that matches `selector` (and, when given, has exactly this text), after it was scrolled to the middle of the view and the
    layout stood still (a person clicks what stands still). It refuses, naming what lies there, when another element covers that point."""
    page.evaluate(SETTLED, await_promise=True)
    at = page.evaluate(TAP_POINT % (json.dumps(text), json.dumps(selector)))
    if not at:
        raise Check(f"nothing to click: {selector} {text or ''}")
    if not at["ok"]:
        raise Check(f"{selector} {text or ''} is covered by {at['covered']} at the point of the click")
    page.click_at(at["x"], at["y"])


def wait_until(fn, what: str, timeout: float = 20.0, every: float = 0.1, page: "cdp.Page | None" = None, detail=None):
    """Asks `fn` (a Python function) until it answers with something that is not false or None; the answer. Else a Check that names `what` (and, with `page`, what the tab says;
    with `detail`, a function that says more about the state of the program when the wait ran out: it is asked only then)."""
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(every)
    extra = ""
    if page:
        tail = page.evaluate("(document.querySelector('#an-panel-live') || {textContent: ''}).textContent.replace(/\\s+/g, ' ').slice(0, 700)")
        extra = f"; the tab says: {tail}"
    if detail:
        try:
            extra += f"; {detail()}"
        except Exception as e:                                                  # noqa: BLE001 - a failing description must not hide the timeout
            extra += f"; (no detail: {type(e).__name__})"
    raise Check(f"timed out waiting for {what} (last answer {last!r}){extra}")


def tab_text(page: "cdp.Page", selector: str) -> str | None:
    return page.evaluate(f"(() => {{ const e = document.querySelector({json.dumps(P + ' ' + selector)}); return e ? e.textContent.replace(/\\s+/g, ' ').trim() : null; }})()")


def card(sid: str) -> str:
    return f'.lv-card[data-source="{sid}"]'


def card_facts(page: "cdp.Page", sid: str) -> dict:
    """The facts of a card as the page shows them: {state, rate, last, received, gaps, dropped, badge, title, note, latest: [[channel, value, unit]], label}."""
    return page.evaluate(f"""(() => {{ const c = document.querySelector({json.dumps(P + ' ' + card(sid))}); if (!c) return null; const t = (s) => {{ const e = c.querySelector(s); return e ? e.textContent.replace(/\\s+/g, ' ').trim() : null; }};
      const dd = [...c.querySelectorAll('.lv-facts dd')].map((e) => e.textContent.replace(/\\s+/g, ' ').trim());
      return {{ state: t('.lv-statetext'), rate: dd[0], last: dd[1], received: dd[2], gaps: dd[3], dropped: dd[4], badge: t('.lv-badge'), badgeKind: c.querySelector('.lv-badge').dataset.badge, title: t('.lv-cardtitle'),
        note: t('.lv-chartnote'), gapNote: t('.lv-gapnote'), problem: t('.lv-problem'), latest: [...c.querySelectorAll('.lv-latest tbody tr')].map((r) => [...r.cells].map((x) => x.textContent.trim())),
        label: c.querySelector('canvas').getAttribute('aria-label'), startDisabled: [...c.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Start').disabled,
        stopDisabled: [...c.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Stop').disabled }}; }})()""")


def tab_wording(page: "cdp.Page", where: str) -> str:
    """The wording lint of tests/contract.py over everything the open Live tab shows, and the plain facts about it: no path of the home folder, no port name, no 'verified' claim."""
    found = page.evaluate(TAB_TEXTS)
    texts = [{"text": t, "where": where} for t in found]
    require(len(texts) > 20, f"only {len(texts)} texts were read from the tab")
    problems = lint_texts(texts)
    require(not problems, "; ".join(problems[:4]))
    joined = " | ".join(found)
    require(HOME.lower() not in joined.lower().replace("\\", "/") and HOME.lower() not in joined.lower() and str(Path(HOME).name).lower() not in joined.lower(), "the home folder of the program is named in the tab")
    require(SERIAL_PORT not in joined, "the port name from live.json is shown in the tab")
    require(not re.search(r"(?<![Uu]n)verified", joined), f"a text says 'verified' without 'un': {[t for t in found if re.search(r'(?<![Uu]n)verified', t)][:2]}")
    require(not re.search(r"[A-Za-z]:[\\/]|\\\\", joined), "a path is shown in the tab")
    return f"{len(texts)} texts, no banned word, no path, no port name"


def poll_interval_s(world: World) -> float:
    """What the page was told about its poll interval (milliseconds in the status), in seconds: the unit of every wait for something that must NOT happen."""
    return world.status()["limits"]["poll_interval_ms"] / 1000.0


# ---------------------------------------------------------------------------------------------------------------------------------
# the made-up sources, driven by hand with a manual clock (the real hub, rings and recorder are in use; nothing waits and nothing sleeps)
# ---------------------------------------------------------------------------------------------------------------------------------
class ManualClock:
    """The clock of the hub and the recorder: only the driver moves it."""

    def __init__(self, start_ns: int = START):
        self.t = start_ns
        self.drift = 0

    def now_ns(self) -> int:
        return self.t

    def drift_ns(self) -> int:
        return self.drift

    def advance(self, seconds: float) -> None:
        self.t += round(seconds * NS)


def no_wait(stop, seconds):
    """The wait of a hub that is driven by hand: it never waits, and says whether the run is stopping."""
    return stop.is_set()


class Rig:
    """The live service of this process, made again (and the old one closed) for every story: a manual clock with sources stepped by hand, or real time with real threads."""

    def __init__(self, world: World):
        self.world = world
        self.clock = ManualClock()
        self.catch_up: dict[str, float] = {}
        self.recording = False
        self.threads = False

    def factory(self, cfg, ctx):
        """Made-up sources only. A kind that needs a package (a serial line, Bluetooth, a streaming input) is refused here, so that no package of this PC is loaded and no port or socket is opened."""
        if cfg.kind == "simulated":
            return live_sources.SimulatedSource(cfg, ctx, catch_up_s=self.catch_up.get(cfg.id, live_sources.CATCH_UP_S))
        raise live_sources.SourceProblem("not_set_up")

    def fresh(self, *, threads: bool = False, catch_up: dict | None = None):
        self.clock = ManualClock()
        self.catch_up = dict(catch_up or {})
        self.recording = False
        self.threads = threads
        hub = {"factory": self.factory} if threads else {"factory": self.factory, "clock": self.clock, "wait": no_wait}
        api_live.configure(hub=hub, threads=threads, ticker=threads)
        return api_live.current()

    def hub(self):
        return api_live.current().hub

    def runner(self, sid: str):
        return self.hub().runner(sid)

    def step(self, sid: str, times: int = 1):
        """One reading round of a source: it connects first when it has not."""
        for _ in range(times):
            r = self.runner(sid)
            if r is None or r.done:
                return
            if r.state in ("connecting", "reconnecting"):
                r.step()
            r.step()

    def tick(self):
        api_live.tick()

    def produce(self, sids, seconds: float, chunk: float = 0.25):
        """Moves the clock by `seconds` in steps of at most `chunk` and lets each source in `sids` read what is due at every step."""
        n = max(1, math.ceil(round(seconds / chunk, 9)))
        for _ in range(n):
            self.clock.advance(seconds / n)
            for sid in sids:
                self.step(sid)
            if self.recording:
                self.tick()

    def synced(self, page: "cdp.Page", rounds: int = 2, timeout: float = 30.0):
        """Waits until the page has read what was made: at least `rounds` polls have STARTED since now (a poll starts only after the one before it was answered and taken in), then two
        animation frames, in which the chart is drawn."""
        mark = self.world.polls()
        wait_until(lambda: self.world.polls() >= mark + rounds, f"{rounds} polls of the tab", timeout, page=page)
        page.evaluate(SETTLED, await_promise=True)


def batch_times(rate: int, quarters: int, t_open: int) -> list[tuple[int, list[tuple[int, int]]]]:
    """What a made-up source hands over when it is opened at `t_open` and read at the open (one value) and then every quarter of a second `quarters` times, worked out in whole numbers: for every read j
    (0 = the open) the list of (number of the value, its time in ns). The values that are due at a read are the numbers below floor(elapsed x rate) + 1; the stream stamps a batch with the time of the read
    and spreads it back one period per value (the last value of the batch has the time of the read)."""
    period = NS // rate
    out, made = [], 0
    for j in range(quarters + 1):
        elapsed = j * NS // 4                                        # ns after the open
        due = elapsed * rate // NS + 1
        rows = [(k, t_open + elapsed - (due - 1 - k) * period) for k in range(made, due)]
        made = due
        out.append((j, rows))
    return out


def settle_page(page: "cdp.Page"):
    page.evaluate(SETTLED, await_promise=True)


def start_sources_by_click(page: "cdp.Page", rig: Rig, ids):
    for sid in ids:
        tap(page, f"{P} {card(sid)} button", "Start")
        wait_until(lambda sid=sid: rig.runner(sid) is not None, f"the source {sid} to be started by the click", 20, page=page)


def open_live(world: World, edge: "cdp.Edge", rid: str, **kw) -> "cdp.Page":
    page = viewer(edge, world, rid, prefs={"analysis": {"open": True, "tab": "live"}}, **kw)
    page.wait_for(TAB_READY, 30)
    return page


# ---------------------------------------------------------------------------------------------------------------------------------
# what the charts were asked to draw
# ---------------------------------------------------------------------------------------------------------------------------------
def frame_of(page: "cdp.Page", sid: str) -> dict:
    f = page.evaluate(f"window.__lvFrame({json.dumps(sid)})")
    require(f is not None, f"the chart of {sid} was never drawn")
    return f


def series_runs(frame: dict, strip: int) -> list[tuple[float, float, int]]:
    """The lines of the series in strip number `strip` as (first x, last x, points), left to right: the strokes of line width 2 inside the strip, and the 3 x 3 dots of a lone value."""
    lo, hi = strip * STRIP_H, (strip + 1) * STRIP_H
    runs = []
    for s in frame["strokes"]:
        if s["width"] != 2 or len(s["pts"]) < 2:
            continue
        ys = [p[1] for p in s["pts"]]
        if lo <= min(ys) and max(ys) <= hi:
            xs = [p[0] for p in s["pts"]]
            runs.append((min(xs), max(xs), len(xs)))
    for r in frame["rects"]:
        if r["w"] == 3 and r["h"] == 3 and lo <= r["y"] <= hi:
            runs.append((r["x"] + 1.5, r["x"] + 1.5, 1))
    return sorted(runs)


def gap_bands(frame: dict, strip: int) -> list[tuple[float, float]]:
    lo, hi = strip * STRIP_H, (strip + 1) * STRIP_H
    return sorted((r["x"], r["x"] + r["w"]) for r in frame["rects"] if r["h"] == GAP_BAND_H and r["w"] >= 3 and lo <= r["y"] <= hi)


def plot_x(t_ms: float, now_ms: float, css_width: float, window_ms: float = WINDOW_MS) -> float:
    """Where the tab puts the time `t_ms` (the chart's right edge is `now_ms`): worked out here from the margins and the window, not read from the program."""
    x0, x1 = PLOT_LEFT, css_width - PLOT_RIGHT
    return x0 + (t_ms - (now_ms - window_ms)) / window_ms * (x1 - x0)


# =================================================================================================================================
# the stories
# =================================================================================================================================
class Ctx:
    """What the stories share: the browser, the folders, the world of the recording and the live rig."""

    def __init__(self, edge, clip: str, tmp: Path, shots: Path | None, soak_minutes: float):
        self.edge, self.clip, self.tmp, self.shots, self.soak_minutes = edge, clip, tmp, shots, soak_minutes
        self.world: World | None = None
        self.rig: Rig | None = None
        self.rid = ""

    def recordings(self) -> World:
        """One recording that starts two seconds before the start of the manual clock (so that the values of a session come out as small positive times next to it)."""
        if self.world is None:
            self.world = World(self.clip, self.tmp / "world of the viewer", walks=[("261116", "P01", 1, START - 2 * NS)], db=True)
            self.rid = self.world.rids[0]
            self.rig = Rig(self.world)
        return self.world


def live_files(home: Path) -> list[str]:
    out = []
    for p in sorted(home.rglob("*")):
        rel = p.relative_to(home).as_posix()
        out.append(rel + "/" if p.is_dir() else rel)
    return out


def story_tab(ctx: Ctx):
    """With the switch on: eight tabs in the real drawer, the banner that cannot be closed, one card per source of live.json with its badge, a first look makes no folder, nothing is asked for
    while another tab is open, and nothing leaves the program's own address."""
    world = ctx.recordings()
    rig = ctx.rig
    require(live_files(Path(HOME)) == ["live.json"], f"premise: the home folder holds {live_files(Path(HOME))}")
    rig.fresh()
    seen_before = len(world.srv.requests)
    page = viewer(ctx.edge, world, ctx.rid, prefs={"analysis": {"open": True, "tab": "metrics"}})
    try:
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => [t.id.replace('an-tab-', ''), t.textContent.trim()])")
        require([t[0] for t in tabs] == TABS and [t[1] for t in tabs] == TAB_LABELS, f"the drawer shows the tabs {tabs}")
        session = world.get_json(f"api/rec/{ctx.rid}/session")
        require("live" in session["features"], f"the session lists the features {session['features']}")
        page.pump(1.0)
        asked = world.live_requests(seen_before)
        require(asked == [], f"with another tab open, the page asked for {asked}")
        seen = requests_seen(page)
        require(not [u for u in seen if re.search(r"live", u.split("/t/")[-1])], f"the page loaded something of the feature while another tab was open: {[u for u in seen if 'live' in u]}")
        tap(page, "#an-tab-live")
        page.wait_for(TAB_READY, 30)
        wait_until(lambda: page.evaluate(f"document.querySelectorAll('{P} .lv-card').length") == len(CONFIG["sources"]), "one card per source of live.json", 20, page=page)
        banner = page.evaluate(f"(() => {{ const b = document.querySelector('{P} .lv-banner'); return {{ hidden: b.hidden, text: b.textContent.trim(), controls: b.querySelectorAll('button, a, input').length, display: getComputedStyle(b).display }}; }})()")
        require(not banner["hidden"] and banner["display"] != "none" and banner["controls"] == 0, f"the banner: {banner}")
        require("made-up or not yet tested" in banner["text"], f"the banner says {banner['text']!r}")
        facts = {sid: card_facts(page, sid) for sid in ("sine", "ramp", "fast", "belt")}
        for sid in ("sine", "ramp", "fast"):
            require(facts[sid]["badge"] == "Made-up data" and facts[sid]["badgeKind"] == "made-up", f"{sid}: {facts[sid]['badge']}")
        require(facts["belt"]["badge"] == "Unverified" and facts["belt"]["badgeKind"] == "unverified", f"the serial source shows {facts['belt']['badge']!r}")
        require(facts["sine"]["title"] == "Made-up sine" and facts["belt"]["title"] == CONFIG["sources"][3]["label"], f"the titles are {[f['title'] for f in facts.values()]}")
        wording = tab_wording(page, "tab")
        status_doc = world.status()                                          # the real answer, against the hand-written validators of tests/contract_live.py and the plain facts: no path, no port name, no planted string
        problems = cl.check_status(status_doc, config_state="ok", sources=[s["id"] for s in CONFIG["sources"]]) + cl.check_no_leaks(status_doc, secrets=[SERIAL_PORT, HOME, Path(HOME).name])
        require(not problems, f"the status answer: {problems[:3]}")
        require(all(s["kind_info"]["verification"]["verified"] is (s["kind"] == "simulated") for s in status_doc["sources"]) and status_doc["banner"], "the status answer calls a source verified that is not made up, or has no banner")
        # the tab shows the first look: nothing was made on disk (the live folder is made when a recording starts), and nothing but the program's own address was asked for
        require(live_files(Path(HOME)) == ["live.json"], f"looking made {live_files(Path(HOME))}")
        outside = [u for u in requests_seen(page) if not u.startswith(world.origin) and not u.startswith("data:") and not u.startswith("about:")]
        require(outside == [], f"the page asked for an address of another program: {outside}")
        asked = [p for m, p in world.live_requests(seen_before)]
        require(set(asked) <= {"api/live/status", "api/live/sessions", "api/live/poll", "static/js/live.js", "static/css/live.css"}, f"the tab asked for {sorted(set(asked))}")
        require(all(m == "GET" for m, p in world.live_requests(seen_before) if p != "api/live/poll"), "the tab used another method than GET to look")
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "live_tab.png"))
        return f"eight tabs {[t[0] for t in tabs]}; nothing asked for before the tab was chosen; {len(facts)} cards, badges Made-up data x3 and Unverified; the banner has no control; the home folder still holds only live.json; {wording}"
    finally:
        page.close()


def story_config(ctx: Ctx):
    """live.json missing, empty, and unusable: the tab says so in calm words and offers to read the file again; nothing is made on disk by looking (first run: the folder holds no live.json at all);
    when the person has written the file, a real click on 'Read live.json again' makes the cards appear, and a source that runs makes the same button refuse (a busy server says so in its own words)."""
    world = ctx.recordings()
    rig = ctx.rig
    home = Path(HOME)
    path = home / "live.json"
    good = path.read_bytes()
    notes = []
    try:
        path.unlink()
        require(live_files(home) == [], f"premise: the home folder holds {live_files(home)}")
        rig.fresh()
        page = open_live(world, ctx.edge, ctx.rid)
        try:
            text = tab_text(page, ".lv-root") or ""
            require("No sources listed" in text and "has no live.json yet" in text and "GazeWake never changes that file" in text, f"the tab says {text[:300]!r}")
            require(page.evaluate(f"document.querySelectorAll('{P} .lv-card').length") == 0 and page.evaluate(f"document.querySelector('{P} .lv-banner').hidden") is True, "a card or a banner is shown with no source")
            require(live_files(home) == [], f"looking made {live_files(home)}")
            notes.append("missing: calm sentence, no card, no banner, nothing made")
            wording = tab_wording(page, "no live.json")
            def reloads() -> int:
                return sum(1 for m, p in world.srv.requests if m == "POST" and p == "api/live/reload")

            def read_again():
                mark = reloads()
                tap(page, f"{P} button", "Read live.json again")
                wait_until(lambda: reloads() > mark, "the page to ask for live.json to be read again", 20, page=page)
            for label, body, want in (("empty", b'{"version": 1, "sources": []}', "lists no sources yet"), ("unusable", b"{ not json at all", "could not be used")):
                path.write_bytes(body)
                read_again()
                wait_until(lambda want=want: want in (tab_text(page, ".lv-root") or ""), f"the tab to say '{want}' ({label})", 20, page=page)
                require(page.evaluate(f"document.querySelectorAll('{P} .lv-card').length") == 0, f"{label}: a card is shown")
                shown = tab_text(page, ".lv-root") or ""
                require("{ not json" not in shown and HOME not in shown and not re.search(r"[A-Za-z]:[\\/]", shown), f"{label}: the tab shows text of the file or a path")
                notes.append(f"{label}: '{want}'")
            path.write_bytes(good)
            read_again()
            wait_until(lambda: page.evaluate(f"document.querySelectorAll('{P} .lv-card').length") == len(CONFIG["sources"]), "the cards to appear after live.json was read again", 20, page=page)
            require(page.evaluate(f"document.querySelector('{P} .lv-banner').hidden") is False, "no banner after the sources appeared")
            require(live_files(home) == ["live.json"], f"reading again made {live_files(home)}")
            notes.append(f"read again: {len(CONFIG['sources'])} cards and the banner")
            # a source that runs: the server refuses to read the file again while something runs (409 'busy', in its own words), and the file is not touched
            status, body = world.send_json("POST", "api/live/sources/sine/start", {})
            require(status == 200, f"start: {status} {body}")
            status, body = world.send_json("POST", "api/live/reload", {})
            require(status == 409 and body["code"] == "busy" and "Stop it first" in body["error"], f"reload while a source runs: {status} {body}")
            world.send_json("POST", "api/live/sources/sine/stop", {})
            no_incidents(page)
            return f"{'; '.join(notes)}; reload while a source runs is refused with 409 'busy'; {wording}"
        finally:
            page.close()
    finally:
        path.write_bytes(good)
        api_live.close_all()


def story_break(ctx: Ctx):
    """A real click starts two sources; one of them (rate 20 a second, so a value every 50 ms) is not read for four seconds and then makes only its newest second (the stretch in between is never made),
    and later is not read for a second and a half and makes only its newest second again. The first hole is longer than the source's stall limit (a stall: 60 values missing, by hand), the second is
    shorter (a late stretch: 10 values missing). Both lines are cut at the pixels worked out from the times, both gaps are drawn and counted, the other source's line is whole, and the table of the last
    values agrees with an independent formula."""
    world = ctx.recordings()
    rig = ctx.rig
    rig.fresh(catch_up={"sine": 1.0})
    page = open_live(world, ctx.edge, ctx.rid)
    try:
        start_sources_by_click(page, rig, ["sine", "ramp"])
        t_open = {}
        rig.step("sine")
        rig.step("ramp")
        t_open["sine"] = rig.clock.t                                 # (each source reads its first value at the moment it is opened)
        rig.produce(["sine", "ramp"], 10.0)
        rig.synced(page)
        before = {sid: frame_of(page, sid) for sid in ("sine", "ramp")}
        for sid in ("sine", "ramp"):
            for strip in range(len(CONFIG["sources"][0 if sid == "sine" else 1]["channels"])):
                runs = series_runs(before[sid], strip)
                require(len(runs) == 1, f"before the drop the line of {sid}, strip {strip}, is {len(runs)} stretches: {runs}")
        require(card_facts(page, "sine")["gaps"] == "none", f"before the drop the card says {card_facts(page, 'sine')['gaps']!r}")
        stall_s = world.source("sine")["stall_s"]
        require(stall_s == 2.0, f"premise: the stall limit of a 20 a second source is {stall_s} s (the larger of 2 s and ten periods)")
        period_ns = NS // 20
        holes = []                                                   # what each drop must have made, worked out here: {kind, missing, t_a_ms, t_b_ms}

        def drop(seconds: float):
            """The clock moves `seconds`, the ramp is read every quarter second, the sine source is not read; then it is read once and makes only its newest 20 values, 50 ms apart, the last with the time
            of the read (the rest are spread back from it). The hole is between the last value before and the first of the 20."""
            t_before = rig.clock.t                                   # the last value before the drop is stamped with this moment (the last of a batch has its arrival time)
            for _ in range(round(seconds / 0.25)):
                rig.clock.advance(0.25)
                rig.step("ramp")
            rig.step("sine")
            arrival = rig.clock.t
            require(arrival - t_before == round(seconds * NS), f"the clock moved {(arrival - t_before) / NS} s")
            first_after = arrival - 19 * period_ns
            dt = first_after - t_before
            holes.append({"kind": "stall" if dt >= stall_s * NS else "time_gap", "missing": round(Fraction(dt, period_ns)) - 1, "t_a_ms": (t_before - START) / 1e6, "t_b_ms": (first_after - START) / 1e6})
        drop(4.0)
        rig.produce(["sine", "ramp"], 5.0)
        drop(1.5)
        rig.produce(["sine", "ramp"], 4.0)
        rig.synced(page)
        now_ms = (rig.clock.t - START) / 1e6
        require([(h["kind"], h["missing"]) for h in holes] == [("stall", 60), ("time_gap", 10)], f"worked out by hand: a hole of 3.05 s is a stall with 60 values missing and one of 0.55 s a late stretch with 10: {holes}")
        require(now_ms - holes[0]["t_a_ms"] < WINDOW_MS and now_ms < WINDOW_MS, "premise: both holes are inside the 30 seconds that the chart shows")
        src = world.source("sine")
        require(src["counters"]["gaps"] == 2 and src["counters"]["missing"] == 70, f"the server counts {src['counters']}")
        facts = card_facts(page, "sine")
        require(facts["gaps"] == "2 gaps, about 70 values missing", f"the card says {facts['gaps']!r}")
        require(facts["gapNote"] and "values late or missing" in facts["gapNote"], f"the note under the chart (about the last gap, a late stretch) says {facts['gapNote']!r}")
        frame = frame_of(page, "sine")
        require(frame["cssHeight"] == 2 * STRIP_H + AXIS_H, f"the chart is {frame['cssHeight']} px high (two strips and the axis are {2 * STRIP_H + AXIS_H}): the numbers of the drawing changed, change them here too")
        spots = [(plot_x(h["t_a_ms"], now_ms, frame["cssWidth"]), plot_x(h["t_b_ms"], now_ms, frame["cssWidth"])) for h in holes]
        require(spots[0][1] - spots[0][0] > 15 and spots[1][1] - spots[1][0] > 3, f"premise: the holes are {[round(b - a, 1) for a, b in spots]} px wide")
        notes = []
        for strip in (0, 1):
            runs = series_runs(frame, strip)
            require(len(runs) == 3, f"after the drops the line of the sine source, strip {strip}, is {len(runs)} stretches: {runs}")
            bands = gap_bands(frame, strip)
            require(len(bands) == 2, f"strip {strip}: the bands of the reported gaps are {bands}")
            for i, (xa, xb) in enumerate(spots):
                require(abs(runs[i][1] - xa) <= 2.5 and abs(runs[i + 1][0] - xb) <= 2.5, f"strip {strip}, hole {i + 1}: the stretches end at {runs[i][1]:.1f} and start at {runs[i + 1][0]:.1f}, worked out: {xa:.1f} and {xb:.1f}")
                require(runs[i + 1][0] - runs[i][1] > 0.9 * (xb - xa) - 2.5, f"strip {strip}, hole {i + 1}: the hole between the stretches is {runs[i + 1][0] - runs[i][1]:.1f} px, worked out {xb - xa:.1f}")
                require(abs(bands[i][0] - xa) <= 2.5 and abs(bands[i][1] - xb) <= 2.5, f"strip {strip}, hole {i + 1}: the band of the reported gap is {bands[i]}, worked out {xa:.1f} to {xb:.1f}")
            notes.append(f"strip {strip}: " + ", ".join(f"hole {i + 1} {runs[i][1]:.0f}..{runs[i + 1][0]:.0f} px (worked out {xa:.0f}..{xb:.0f})" for i, (xa, xb) in enumerate(spots)))
        control = frame_of(page, "ramp")
        require(len(series_runs(control, 0)) == 1 and gap_bands(control, 0) == [], f"the other source's line is not whole: {series_runs(control, 0)} {gap_bands(control, 0)}")
        require(card_facts(page, "ramp")["gaps"] == "none", "the other source reports a gap")
        # the latest values against an independent formula (the value at the newest reading number, from the wave's own definition)
        due = (rig.clock.t - t_open["sine"]) * 20 // NS + 1
        k = due - 1
        want = [oracle.sine_at(k, 0.5, 20.0, 1.0), oracle.square_at(k, 2.0, 20.0, 2.0, 10.0)]
        got = [float(row[1]) for row in card_facts(page, "sine")["latest"]]
        require(len(got) == 2 and all(abs(g - w) <= 1e-3 * max(1.0, abs(w)) for g, w in zip(got, want)), f"the last values of the table are {got}, worked out {want} (reading number {k})")
        status, polled = world.send_json("POST", "api/live/poll", {"streams": {"sine": {"run": None, "cursor": 0, "gaps": 0}, "ramp": {"run": None, "cursor": 0, "gaps": 0}}, "max": 50})
        problems = cl.check_poll(polled, channels={"sine": 2, "ramp": 1}) + cl.check_no_leaks(polled, secrets=[SERIAL_PORT, HOME, Path(HOME).name])
        require(status == 200 and not problems, f"the poll answer: {status} {problems[:3]}")
        items = polled["streams"]["sine"]["gaps"]["items"]
        require([(g["kind"], g["missing"]) for g in items] == [(h["kind"], h["missing"]) for h in holes] and polled["streams"]["ramp"]["gaps"]["items"] == [], f"the server's gaps are {[(g['kind'], g['missing']) for g in items]}, worked out {[(h['kind'], h['missing']) for h in holes]}")
        require(all(abs(g["t0_ms"] - h["t_a_ms"]) < 1e-3 and abs(g["t1_ms"] - h["t_b_ms"]) < 1e-3 for g, h in zip(items, holes)), f"the times of the gaps are {[(g['t0_ms'], g['t1_ms']) for g in items]}, worked out {[(h['t_a_ms'], h['t_b_ms']) for h in holes]}")
        wording = tab_wording(page, "break")
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "live_break.png"))
        return (f"the sine line is cut at the pixels worked out ({'; '.join(notes)}), both bands are drawn in both strips, the server calls the holes {[h['kind'] for h in holes]} with {[h['missing'] for h in holes]} values missing, "
                f"the card says '{facts['gaps']}', the ramp line is whole, last values {got} (worked out {[round(w, 4) for w in want]}); {wording}")
    finally:
        page.close()


def story_hidden(ctx: Ctx):
    """Polling stops when another tab is chosen, when the drawer is closed and when the page is hidden, and goes on when the tab is shown again: judged by the server's request log, with a positive
    control that polls arrive while the tab is shown. The wait for a poll that must not come is four poll intervals, as the server tells the page."""
    world = ctx.recordings()
    rig = ctx.rig
    rig.fresh()
    page = open_live(world, ctx.edge, ctx.rid)
    wait_s = 4 * poll_interval_s(world)
    notes = []
    try:
        start_sources_by_click(page, rig, ["sine"])
        rig.produce(["sine"], 2.0)
        rig.synced(page)
        require(card_facts(page, "sine")["state"].startswith("Receiving"), f"the source is {card_facts(page, 'sine')['state']!r}")

        def hidden_then_shown(how: str, hide, show):
            hide()
            settle_page(page)
            mark = world.polls()
            rig.produce(["sine"], 1.0)                                # a poll that came now would find new values
            time.sleep(wait_s)
            polls = world.polls() - mark
            require(polls == 0, f"{how}: {polls} polls went out while the tab was not shown")
            news = world.source("sine")["next_seq"]
            show()
            wait_until(lambda: world.polls() >= mark + 2, f"{how}: the polls to start again when the tab is shown", 30, page=page)
            rig.synced(page)
            held = page.evaluate(f"window.__lvFrame('sine') !== null")
            require(held, f"{how}: the chart was not drawn again")
            notes.append(f"{how}: 0 polls in {wait_s:.1f} s, then polling again (next_seq {news})")

        hidden_then_shown("another tab chosen", lambda: tap(page, "#an-tab-metrics"), lambda: tap(page, "#an-tab-live"))
        hidden_then_shown("drawer closed", lambda: tap(page, "#analysis .an-close"), lambda: (page.evaluate(FOCUS_OUT), page.key("m", code="KeyM")))
        require(page.evaluate(shell.DRAWER) == "open", "the drawer did not open again with the M key")
        hide_page = ("Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true }); Object.defineProperty(document, 'hidden', { value: true, configurable: true });"
                     "document.dispatchEvent(new Event('visibilitychange'));")
        show_page = ("Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true }); Object.defineProperty(document, 'hidden', { value: false, configurable: true });"
                     "document.dispatchEvent(new Event('visibilitychange'));")
        hidden_then_shown("page hidden (emulated)", lambda: page.evaluate(hide_page), lambda: page.evaluate(show_page))
        # the values made while the tab was not shown are in the tab afterwards: nothing was lost by not polling (the ring held them)
        src = world.source("sine")
        facts = card_facts(page, "sine")
        require(facts["dropped"] == "none", f"after three pauses the tab says {facts['dropped']!r}")
        require(facts["received"].replace(",", "") == str(src["counters"]["rows"]), f"the card counts {facts['received']} values, the server {src['counters']['rows']}")
        no_incidents(page)
        return "; ".join(notes)
    finally:
        page.close()


def read_session_files(home: Path, sid: str) -> tuple[Path, Path]:
    folder = home / "live" / "sessions" / sid
    return folder, folder / "signals"


def story_record(ctx: Ctx):
    """Record with real input: a label typed by real key presses, Start recording, a stretch of values, Stop recording; the session is in the list with its file names; the files for the viewer are
    read by the real importer and by the real session; the raw record has every row; nothing was made outside the live folder of the home folder."""
    world = ctx.recordings()
    rig = ctx.rig
    rig.fresh()
    home = Path(HOME)
    sessions_before = world.get_json("api/live/sessions")
    require(sessions_before["sessions"] == [] and not (home / "live").exists(), "premise: there is no session yet and the live folder does not exist (looking must not make it)")
    page = open_live(world, ctx.edge, ctx.rid)
    try:
        start_sources_by_click(page, rig, ["sine", "ramp"])
        rig.step("sine")
        rig.step("ramp")
        require(rig.clock.t == START, "premise: the sources are opened at the start of the manual clock")
        rig.produce(["sine", "ramp"], 3.0)
        rig.synced(page)
        # the label, typed by real key presses into the field
        tap(page, f"{P} .lv-input")
        for ch, code in (("P", "KeyP"), ("0", "Digit0"), ("7", "Digit7")):
            page.key(ch, code=code)
        require(page.evaluate(f"document.querySelector('{P} .lv-input').value") == "P07", "the label field does not hold what was typed")
        boxes = page.evaluate(f"[...document.querySelectorAll('{P} .lv-recpicks input')].map((b) => [b.dataset.id, b.checked, b.disabled])")
        require(sorted(b[0] for b in boxes if b[1] and not b[2]) == ["ramp", "sine"], f"the sources that can be ticked: {boxes}")
        require(all(b[2] for b in boxes if b[0] in ("fast", "belt")), f"a source that does not run can be ticked: {boxes}")
        tap(page, f"{P} button", "Start recording")
        wait_until(lambda: api_live.current().rec is not None, "the recording to start", 20, page=page)
        rig.recording = True
        rec_id = api_live.current().rec.id
        rig.produce(["sine", "ramp"], 6.0)
        rig.synced(page)
        require(page.evaluate(f"/Recording for/.test(document.querySelector('{P} .lv-recstate').textContent)"), f"the tab says {tab_text(page, '.lv-recstate')!r}")
        require(card_facts(page, "sine") is not None and page.evaluate(f"!document.querySelector('{P} {card('sine')} .lv-inrecording').hidden"), "the card does not say that its values are being recorded")
        facts_text = tab_text(page, ".lv-recfacts")
        require("Saved so far" in facts_text and "Free space" in facts_text, f"the numbers of the recording: {facts_text!r}")
        rig.recording = False
        tap(page, f"{P} button", "Stop recording")
        wait_until(lambda: api_live.current().rec is None and "was stopped and saved" in (tab_text(page, ".lv-recmessage") or ""), "the recording to be stopped and saved", 30, page=page)
        wait_until(lambda: page.evaluate(f"document.querySelectorAll('{P} .lv-session').length") == 1, "the session to appear in the list", 20, page=page)
        item = tab_text(page, ".lv-session")
        require("P07" in item and "Saved" in item, f"the list says {item!r}")
        tap(page, f"{P} .lv-session summary")
        wait_until(lambda: "simulated_sine.csv" in (tab_text(page, ".lv-session details") or ""), "the file names of the session", 20, page=page)
        shown = tab_text(page, ".lv-session")
        for name in ("simulated_sine.csv", "simulated_ramp.csv"):
            require(name in shown, f"{name} is not named in {shown!r}")
        require("--signals" in shown and "3,600" in shown, "the way to look at the session next to a recording is not told")
        wording = tab_wording(page, "record")
        no_incidents(page)
        # --- the files, read by the real importer
        folder, signals_dir = read_session_files(home, rec_id)
        require(sorted(p.name for p in signals_dir.iterdir()) == ["simulated_ramp.csv", "simulated_sine.csv"], f"the signals folder holds {[p.name for p in signals_dir.iterdir()]}")
        answer = world.get_json(f"api/live/sessions/{rec_id}")
        listing = world.get_json("api/live/sessions")
        problems = cl.check_session_answer(answer, record_stop=True) + cl.check_sessions(listing) + cl.check_no_leaks(answer, secrets=[SERIAL_PORT, HOME, Path(HOME).name]) + cl.check_no_leaks(listing, secrets=[SERIAL_PORT, HOME, Path(HOME).name])
        require(not problems, f"the answers about the session: {problems[:3]}")
        summary = answer["session"]
        require(summary["state"] == "closed" and summary["label"] == "P07" and summary["all_simulated"] is True and summary["signals_state"] == "ready", f"the summary: {summary['state']} {summary['label']} {summary['signals_state']}")
        notes = []
        for sid, rate, channels in (("sine", 20, [("Slow wave", oracle.sine_at, (0.5, 1.0, 0.0)), ("Fast wave", oracle.square_at, (2.0, 2.0, 10.0))]), ("ramp", 10, [("Ramp", oracle.ramp_at, (0.1, 5.0, 0.0))])):
            raw_rows = (folder / "streams" / f"simulated_{sid}.raw.csv").read_bytes().splitlines()
            raw_rows = [r for r in raw_rows[1:] if r]
            parsed = signals.parse_signals(signals_dir / f"simulated_{sid}.csv", "UTC")
            require(all("could not" not in n and "same time" not in n for n in parsed.notes), f"{sid}: the importer made notes {parsed.notes}")
            # worked out here: the source was opened at START, read every quarter second; the 12 quarters before the recording made n0 values, the 24 quarters of the recording made the rest
            batches = batch_times(rate, 36, START)
            first_k = sum(len(rows) for j, rows in batches if j <= 12)
            recorded = [(k, t) for j, rows in batches if j >= 13 for k, t in rows]
            require(len(recorded) == 6 * rate, f"worked out: {len(recorded)} values were recorded")
            require(parsed.rows == len(raw_rows) == len(recorded), f"{sid}: the importer kept {parsed.rows} rows, the raw record has {len(raw_rows)}, worked out {len(recorded)}")
            require(len(parsed) == len(channels) and parsed.stem == f"simulated_{sid}", f"{sid}: {len(parsed)} tracks, stem {parsed.stem!r}")
            require(list(parsed.t_ns) == [t for _, t in recorded], f"{sid}: the times of the rows are not the worked-out times (first {list(parsed.t_ns)[:3]}, worked out {[t for _, t in recorded][:3]})")
            require(recorded[0][0] == first_k, f"{sid}: premise: the first recorded value is number {recorded[0][0]}")
            for ci, (label, wave, args) in enumerate(channels):
                track = parsed[ci]
                require(track.label == label, f"{sid}: track {ci} is {track.label!r}")
                bad = [(i, v) for i, v in enumerate(track.v) if abs(v - wave(recorded[i][0], args[0], float(rate), args[1], args[2])) > 1e-9]
                require(bad == [], f"{sid}: channel {label}: {len(bad)} values differ from the formula, first {bad[:2]}")
            notes.append(f"{sid}: {parsed.rows} rows at the worked-out times, {len(channels)} tracks, every value equals the formula (the first is number {first_k})")
        # the real session with the file next to a recording: the group names the data as made up, the shift of the Alignment tab applies
        sess = Session.open(world.zips[0], signals=[signals_dir / "simulated_sine.csv"], tz="Europe/Vienna")
        imported = [t for t in sess.tracks if t.source.startswith("imported")]
        require(len(imported) == 2 and all("simulated" in t.group for t in imported) and imported[0].group == "Imported: simulated_sine", f"the session groups {[t.group for t in imported]}")
        first_ms = imported[0].t_ms[0]
        want_ms = (batch_times(20, 36, START)[13][1][0][1] - (START - 2 * NS)) / 1e6        # the first recorded value of the sine source, in ms after the start of the recording that it is shown next to
        require(abs(first_ms - want_ms) < 1e-6, f"the first imported value is at {first_ms} ms, worked out {want_ms} ms")
        sess.set_offsets({imported[0].source: 12.5})
        shifted = [t for t in sess.effective_tracks() if t.source == imported[0].source][0]
        require(abs(shifted.t_ms[0] - first_ms - 12500.0) < 1e-6, "the shift of the Alignment tab does not apply to the imported rows")
        # nothing outside the live folder of the home folder was made, and the files that the recording made are all inside it
        require(sorted(p.name for p in home.iterdir()) == ["live", "live.json"], f"the home folder holds {sorted(p.name for p in home.iterdir())}")
        require(sorted(p.name for p in (home / "live").iterdir()) == ["sessions"], f"the live folder holds {sorted(p.name for p in (home / 'live').iterdir())}")
        return f"{'; '.join(notes)}; session {rec_id} listed as Saved with the label P07 and both file names; imported next to the recording as 'Imported: simulated_sine', first value at {first_ms:.1f} ms; {wording}"
    finally:
        page.close()


def raw_complete_lines(path: Path) -> list[list[bytes]]:
    """The rows of a raw record that are whole: lines that end in a newline (the last line may be cut), split into cells (read here, not by the program)."""
    data = path.read_bytes()
    out = []
    for line in data.split(b"\n")[1:-1]:                                       # (the header is first; whatever follows the last newline is a cut line)
        out.append(line.split(b","))
    return out


def story_interrupted(ctx: Ctx):
    """A session that a closed window or a power cut left behind: the folder of a recording as it stood while it was still being written, with its last line cut in the middle and no files for the viewer.
    The list says 'Interrupted', a real click on 'Rebuild the files' makes the files for the viewer, and they hold exactly the whole lines (counted here from the raw record, not from the program's summary)."""
    world = ctx.recordings()
    rig = ctx.rig
    home = Path(HOME)
    rig.fresh()
    status, body = world.send_json("POST", "api/live/sources/sine/start", {})
    require(status == 200, f"start: {status} {body}")
    rig.step("sine")
    status, body = world.send_json("POST", "api/live/record/start", {"label": "P09", "sources": ["sine"]})
    require(status == 200, f"record start: {status} {body}")
    rig.recording = True
    rec_id = api_live.current().rec.id
    rig.produce(["sine"], 8.0)
    sessions = home / "live" / "sessions"
    snapshot = ctx.tmp / "folder of a recording that is still being written"
    shutil.copytree(sessions / rec_id, snapshot)                              # what a crash leaves: the folder as it stood while the recording was still running
    rig.recording = False
    api_live.close_all()                                                      # (the program ends this recording properly; the snapshot is put back in its place below)
    shutil.rmtree(sessions / rec_id)
    shutil.copytree(snapshot, sessions / rec_id)
    folder = sessions / rec_id
    raw = folder / "streams" / "simulated_sine.raw.csv"
    whole_before = len(raw_complete_lines(raw))
    raw.write_bytes(raw.read_bytes()[:-2])                                    # the last line cut in the middle: its newline and its last digit are missing (what is left would still read as a number)
    whole = raw_complete_lines(raw)
    require(len(whole) == whole_before - 1 and whole_before >= 100, f"premise: {whole_before} whole lines before the cut, {len(whole)} after")
    shutil.rmtree(folder / "signals", ignore_errors=True)                     # (a crash before the files for the viewer were made)
    rig.fresh()                                                               # a program that starts after the crash
    rig.clock.advance(120.0)                                                  # (a long time since the last heartbeat of that session: nothing else is writing to it)
    page = open_live(world, ctx.edge, ctx.rid)
    try:
        wait_until(lambda: page.evaluate(f"document.querySelectorAll('{P} .lv-session[data-session=\"{rec_id}\"]').length") == 1, "the session in the list", 20, page=page)
        item = page.evaluate(f"(() => {{ const li = document.querySelector('{P} .lv-session[data-session=\"{rec_id}\"]'); return li ? li.textContent.replace(/\\s+/g, ' ').trim() : null; }})()")
        require(item and "Interrupted" in item and "Rebuild the files" in item and "P09" in item, f"the list says {item!r} about the session that was cut off")
        others = page.evaluate(f"[...document.querySelectorAll('{P} .lv-session')].filter((li) => li.dataset.session !== '{rec_id}').map((li) => li.textContent.replace(/\\s+/g, ' ').trim())")
        require(all("Saved" in o and "Rebuild the files" not in o and "Interrupted" not in o for o in others), f"a session that was stopped properly is listed as {others}")
        summary_before = world.get_json(f"api/live/sessions/{rec_id}")["session"]
        require(summary_before["state"] == "interrupted" and summary_before["maybe_running"] is False, f"the server says {summary_before['state']} / maybe running {summary_before['maybe_running']}")
        raw_before = raw.read_bytes()
        tap(page, f"{P} .lv-session[data-session=\"{rec_id}\"] button", "Rebuild the files")
        wait_until(lambda: "were made again from the values that were written" in (tab_text(page, ".lv-sessionmessage") or "") + (tab_text(page, ".lv-session") or ""), "the tab to say that the files were made again", 60, page=page)
        parsed = signals.parse_signals(folder / "signals" / "simulated_sine.csv", "UTC")
        require(parsed.rows == len(whole), f"the files for the viewer have {parsed.rows} rows, the raw record has {len(whole)} whole lines")
        require(list(parsed.t_ns) == [int(cells[4]) for cells in whole], "the times of the rebuilt file are not the times of the whole lines of the raw record")
        raw_first = [float(cells[6]) for cells in whole]
        require(all(abs(a - b) < 1e-12 for a, b in zip(parsed[0].v, raw_first)), "the first channel of the rebuilt file differs from the raw record")
        require(sorted(p.name for p in (folder / "signals").iterdir()) == ["simulated_sine.csv"], f"the signals folder holds {[p.name for p in (folder / 'signals').iterdir()]}")
        require(raw.read_bytes() == raw_before, "the raw record changed (it is only read)")      # (the cut line is still cut)
        again = world.get_json(f"api/live/sessions/{rec_id}")
        require(again["session"]["signals_state"] == "ready" and again["replay"]["ready"] is True and [f["name"] for f in again["replay"]["sources"][0]["files"]] == ["simulated_sine.csv"], f"the server says {again['session']['signals_state']} {again['replay']}")
        wording = tab_wording(page, "interrupted")
        no_incidents(page)
        return f"a recording that was cut off is listed as 'Interrupted' with a Rebuild button; a real click rebuilt {parsed.rows} rows = the {len(whole)} whole lines of the raw record (the cut line left out, times and values identical, the raw record untouched); {wording}"
    finally:
        page.close()
        api_live.close_all()


def story_real_time(ctx: Ctx):
    """Real time and real threads: a source started with a real click runs on a thread of its own, values arrive without anyone stepping anything, a recording is made, Stop ends the source and no
    thread of the feature is left once the recording is stopped and the source stopped."""
    world = ctx.recordings()
    rig = ctx.rig
    rig.fresh(threads=True)
    page = open_live(world, ctx.edge, ctx.rid)

    def feature_threads() -> list[str]:
        return sorted(t.name for t in threading.enumerate() if t.name.startswith("gazewake-live"))
    try:
        require(feature_threads() == [], f"premise: threads of the feature exist before anything was started: {feature_threads()}")
        tap(page, f"{P} {card('sine')} button", "Start")
        wait_until(lambda: int(card_facts(page, "sine")["received"].replace(",", "") or 0) >= 40, "forty values to arrive by themselves", 40, page=page)
        require(any(n.startswith("gazewake-live-") for n in feature_threads()), f"the source runs on no thread of its own: {feature_threads()}")
        facts = card_facts(page, "sine")
        wait_until(lambda: card_facts(page, "sine")["state"].startswith("Receiving"), "the state to say receiving", 20, page=page)
        wait_until(lambda: len(series_runs(frame_of(page, "sine"), 0)) >= 1, "the chart to draw a line", 20, page=page)
        tap(page, f"{P} button", "Start recording")
        wait_until(lambda: "gazewake-live-tick" in feature_threads(), "the ticker thread to exist while a recording runs", 20, page=page)
        wait_until(lambda: int(world.get_json("api/live/status")["recording"]["streams"]["sine"]["rows"]) >= 20, "twenty rows in the recording", 40, page=page)
        tap(page, f"{P} button", "Stop recording")
        wait_until(lambda: api_live.current().rec is None and "was stopped and saved" in (tab_text(page, ".lv-recmessage") or ""), "the recording to be stopped", 30, page=page)
        wait_until(lambda: "gazewake-live-tick" not in feature_threads(), "the ticker thread to end with the recording", 20, page=page)
        tap(page, f"{P} {card('sine')} button", "Stop")
        wait_until(lambda: card_facts(page, "sine")["state"].startswith("Stopped"), "the source to stop", 30, page=page,
                   detail=lambda: f"the card says {card_facts(page, 'sine')['state']!r}, the hub says {api_live.current().hub.status('sine')['state']!r}, threads {feature_threads()}, "
                                  f"the card's message {tab_text(page, card('sine') + ' .lv-cardmessage')!r}")
        wait_until(lambda: feature_threads() == [], "every thread of the feature to end", 30, page=page)
        # the belt (a serial line) cannot be started here: the test's factory refuses it with the fixed sentence, and nothing of the port name shows
        tap(page, f"{P} {card('belt')} button", "Start")
        wait_until(lambda: "not set up on this PC" in (card_facts(page, "belt")["problem"] or "") + (card_facts(page, "belt")["state"] or ""), "the sentence for a source that is not set up", 20, page=page)
        tab_wording(page, "real time")
        sess = world.get_json("api/live/sessions")["sessions"]
        newest = sess[0]
        require(newest["state"] == "closed" and newest["streams"][0]["rows"] > 0 and newest["streams"][0]["rows"] == newest["streams"][0]["exported_rows"], f"the real-time session: {newest['state']} {newest['streams'][0]['rows']}/{newest['streams'][0]['exported_rows']}")
        no_incidents(page)
        return f"values by themselves ({facts['received']} when first seen), a ticker thread only while recording, every thread gone after Stop, the session has {newest['streams'][0]['rows']} rows, a serial source says it is not set up"
    finally:
        page.close()
        api_live.close_all()


def layout_rows(page: "cdp.Page") -> dict:
    page.evaluate(FOCUS_OUT)
    settle_page(page)
    problems = page.evaluate(shell.CLIPPING)
    lay = page.evaluate(shell.LAYOUT, await_promise=True)
    rows = {r["id"]: r for r in lay["rows"]}
    failed = [f"{r['name']}: {r['got']} (need {r['need']})" for r in lay["rows"] if not r["ok"]]
    require(not problems["problems"] and not failed, "; ".join(problems["problems"] + failed))
    return rows


def busy_state(ctx: Ctx, page: "cdp.Page"):
    """Two sources running with values in the tab, a recording that runs, and (from the story before) sessions in the list: the fullest the tab gets without a long session."""
    rig = ctx.rig
    start_sources_by_click(page, rig, ["sine", "ramp"])
    rig.produce(["sine", "ramp"], 4.0)
    rig.synced(page)
    tap(page, f"{P} button", "Start recording")
    wait_until(lambda: api_live.current().rec is not None, "the recording to start", 20, page=page)
    rig.recording = True
    rig.produce(["sine", "ramp"], 3.0)
    rig.synced(page)


def story_layout(ctx: Ctx):
    """The drawer at 1093 x 614 at 125 % with EIGHT tabs (the seven that are always there and Live): number, order and labels; the targets of selftest/layout.js on every tab, and on the Live tab with
    two sources running, a recording and sessions, the picker of channels and the details of a session open."""
    world = ctx.recordings()
    rig = ctx.rig
    rig.fresh()
    page = viewer(ctx.edge, world, ctx.rid, size=SIZE, scale=DPR)
    try:
        page.evaluate("document.body.focus()")
        page.key("m", code="KeyM")
        page.wait_for(f"{shell.DRAWER} === 'open'", 5)
        metrics = page.evaluate("window.innerWidth + 'x' + window.innerHeight + '@' + window.devicePixelRatio")
        require(metrics == "1093x614@1.25", f"the window is {metrics}")
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => [t.id.replace('an-tab-', ''), t.textContent.trim()])")
        require([t[0] for t in tabs] == TABS and [t[1] for t in tabs] == TAB_LABELS, f"the drawer shows the tabs {tabs}")
        lines = {}
        for tab in TABS:
            tap(page, f"#an-tab-{tab}")
            page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 5)
            if tab == "live":
                page.wait_for(TAB_READY, 30)
            rows = layout_rows(page)
            require(rows["drawer-tabs"]["got"].startswith(f"{len(TABS)} tabs"), f"{tab}: {rows['drawer-tabs']['got']}")
            lines[tab] = rows["drawer-tabs"]["got"]
        busy_state(ctx, page)
        tap(page, f"{P} {card('sine')} details.lv-picker summary")
        tap(page, f"{P} {card('sine')} details.lv-more summary")
        rows = layout_rows(page)
        body = page.evaluate("(() => { const b = document.querySelector('#analysis .an-body'); const p = document.querySelector('#analysis').getBoundingClientRect(); return {sw: b.scrollWidth, cw: b.clientWidth, sh: b.scrollHeight, ch: b.clientHeight, drawer: p.width}; })()")
        require(body["sw"] <= body["cw"] + 1, f"the Live tab with sources, a recording and sessions is {body['sw']} px wide in a body of {body['cw']} px")
        require(body["sh"] > body["ch"], f"premise: the tab should need scrolling ({body})")
        wide = page.evaluate(f"[...document.querySelectorAll('{P} *')].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === 'visible' && e.getBoundingClientRect().right > document.querySelector('#analysis').getBoundingClientRect().right + 1).length")
        require(wide == 0, f"{wide} elements of the Live tab stick out of the drawer")
        canvas_fits = page.evaluate(f"[...document.querySelectorAll('{P} canvas')].every((c) => c.getBoundingClientRect().right <= document.querySelector('#analysis').getBoundingClientRect().right + 1)")
        require(canvas_fits, "a chart is wider than the drawer")
        wording = tab_wording(page, "layout")
        rig.recording = False
        tap(page, f"{P} button", "Stop recording")
        wait_until(lambda: api_live.current().rec is None, "the recording to stop", 30, page=page)
        wait_until(lambda: page.evaluate(f"document.querySelectorAll('{P} .lv-session').length") >= 1, "a session in the list", 20, page=page)
        tap(page, f"{P} .lv-session summary")
        rows = layout_rows(page)
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "live_layout.png"))
        return (f"window {metrics}, the drawer {body['drawer']:.0f} px: tabs {[t[0] for t in tabs]} ({lines['live']}); all targets of layout.js met on every tab and on the Live tab with two sources "
                f"running, a recording, the channel picker, 'how this source connects' and a session open ({rows['drawer-body']['got']} for the open tool); {wording}")
    finally:
        page.close()


def story_colours(ctx: Ctx, scheme: str, forced: bool):
    """The Live tab with a source running in dark and forced colours: text and background differ, forced colours use the system colours, the chart is drawn, nothing is blocked."""
    world = ctx.recordings()
    rig = ctx.rig
    rig.fresh()
    page = viewer(ctx.edge, world, ctx.rid, scheme=scheme, forced=forced, prefs={"analysis": {"open": True, "tab": "live"}})
    try:
        page.wait_for(TAB_READY, 30)
        start_sources_by_click(page, rig, ["sine"])
        rig.produce(["sine"], 6.0)
        rig.synced(page)
        r = page.evaluate(r"""(() => { const probe = (css, prop) => { const d = document.createElement('div'); d.style[prop] = css; document.body.appendChild(d); const v = getComputedStyle(d)[prop]; d.remove(); return v; };
          const q = getComputedStyle(document.querySelector('#an-panel-live .lv-banner')); const btn = getComputedStyle(document.querySelector('#an-panel-live .lv-primary'));
          return { forced: matchMedia('(forced-colors: active)').matches, dark: matchMedia('(prefers-color-scheme: dark)').matches, color: q.color, bg: getComputedStyle(document.querySelector('#analysis')).backgroundColor,
                   buttonColor: btn.color, buttonBg: btn.backgroundColor, canvas: probe('Canvas', 'backgroundColor'), canvasText: probe('CanvasText', 'color') }; })()""")
        require(r["forced"] is forced, f"media: {r}")
        if scheme == "dark":
            require(r["dark"] is True, f"the page is not in dark colours: {r}")
        require(r["color"] != r["bg"], f"text and background have the same colour: {r}")
        require(r["buttonColor"] != r["buttonBg"], f"the text of the main button and its background have the same colour: {r}")
        if forced:
            require(r["bg"] == r["canvas"] and r["color"] == r["canvasText"], f"forced colours: the drawer is not on Canvas or the text not in CanvasText: {r}")
        frame = frame_of(page, "sine")
        runs = series_runs(frame, 0)
        require(len(runs) == 1, f"the chart is not drawn as one line: {runs}")
        series = [s for s in frame["strokes"] if s["width"] == 2]
        require(len({s["style"] for s in series}) >= 1 and all(s["style"] for s in series), f"the series strokes have no colour: {series[:1]}")
        if forced:
            require(any(s["dash"] for s in [x for x in frame["strokes"] if x["width"] == 2 and len(x["pts"]) > 1 and STRIP_H <= min(p[1] for p in x["pts"])]), "in forced colours the second strip is told apart by a dash pattern")
        if ctx.shots:
            page.screenshot(str(ctx.shots / f"live_{'forced' if forced else scheme}.png"))
        wording = tab_wording(page, f"colours {scheme}")
        no_incidents(page)
        return f"{'forced colours' if forced else scheme + ' colours'}: text {r['color']} on {r['bg']}; the chart is drawn; {wording}"
    finally:
        page.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# the soak: minutes of values in a moment, on the real routes, with the tab's own counters
# ---------------------------------------------------------------------------------------------------------------------------------

def heap_used(page: "cdp.Page") -> int:
    """The used heap of the page after a garbage collection (what is still reachable)."""
    page.call("HeapProfiler.collectGarbage", timeout=120)
    return int(page.call("Runtime.getHeapUsage")["usedSize"])


def page_counts(page: "cdp.Page") -> dict:
    """What the browser itself counts in the page (not what the tab says about itself): DOM nodes and event listeners, and the used heap, all after a garbage collection (a node that was taken
    out of the page but not yet collected is still counted by the browser: without the collection first, the count of two moments differs by what happened to be waiting for it)."""
    page.call("Performance.enable")
    heap = heap_used(page)
    metrics = {m["name"]: m["value"] for m in page.call("Performance.getMetrics")["metrics"]}
    return {"nodes": int(metrics["Nodes"]), "listeners": int(metrics["JSEventListeners"]), "heap": heap}


def tab_state(page: "cdp.Page") -> dict:
    return page.evaluate("window.__tab.state()")


def story_soak(ctx: Ctx):
    """The tab on the real routes (selftest/live.html?real=1: the tab's own counters are readable), the real hub, rings and recorder, a manual clock that runs minutes of a 200 Hz source in a moment
    while a recording runs. Rows made = rows the tab received, none counted as not shown; rows in the raw record and in the file for the viewer are the same rows; what the tab holds stops growing at its
    own limit (the second half of the run adds nothing: a plateau against the reading of the first half, never an absolute size) and so does the server's ring."""
    world = ctx.recordings()
    rig = ctx.rig
    rig.fresh()
    home = Path(HOME)
    page = ctx.edge.new_page()
    page.set_viewport(SIZE[0], SIZE[1], DPR)
    page.call("Network.enable")
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": INCIDENTS})
    try:
        page.navigate(world.url + PAGE + "?real=1", wait=60)
        page.wait_for("window.__sceneReady === true", 60)
        page.wait_for("window.__tab.state().config === 'ok'", 30)
        status, body = world.send_json("POST", "api/live/sources/fast/start", {})
        require(status == 200 and body["source"]["id"] == "fast", f"start: {status} {body}")
        rig.step("fast")
        # the tab reads a source it has not seen before from 30 seconds back, not from the start: so it must have seen this one (and its first value) before the run goes on, or the count below would differ by design
        wait_until(lambda: tab_state(page)["sources"].get("fast", {}).get("received", 0) >= 1, "the tab to read the first value of the source", 60)
        status, body = world.send_json("POST", "api/live/record/start", {"label": "soak", "sources": ["fast"]})
        require(status == 200, f"record start: {status} {body}")
        rig.recording = True
        rec_id = api_live.current().rec.id
        steps = max(4, round(ctx.soak_minutes * 60 / 5))                    # five virtual seconds per step: 1,000 values of the fast source
        cap_steps = None
        first_half = None
        checkpoints = []
        for n in range(1, steps + 1):
            rig.produce(["fast"], 5.0, chunk=5.0)
            if n % 8 == 0 or n == steps:
                rig_next = world.source("fast")["next_seq"]
                wait_until(lambda: tab_state(page)["sources"]["fast"]["cursor"] == rig_next, f"the tab to read up to {rig_next}", 120)
            if cap_steps is None and tab_state(page)["sources"]["fast"]["held"] >= tab_state(page)["sources"]["fast"]["cap"]:
                cap_steps = n
            if n == steps // 2:
                wait_until(lambda: tab_state(page)["sources"]["fast"]["cursor"] == world.source("fast")["next_seq"], "the tab to be level at the half", 120)
                first_half = {"state": tab_state(page)["sources"]["fast"], "browser": page_counts(page)}
        require(first_half is not None and cap_steps is not None and cap_steps <= steps // 2, f"premise: the tab holds its limit before the half of the run (cap reached at step {cap_steps} of {steps}); give the run more minutes")
        wait_until(lambda: tab_state(page)["sources"]["fast"]["cursor"] == world.source("fast")["next_seq"], "the tab to be level at the end", 120)
        end_state = tab_state(page)["sources"]["fast"]
        end_browser = page_counts(page)
        server = world.source("fast")
        made = 1000 * steps + 1                                              # worked out: reading 0 at the opening, then 1,000 more for every five seconds at 200 values a second
        require(server["counters"]["rows"] == made, f"the source made {server['counters']['rows']} rows, worked out {made}")
        require(end_state["received"] + end_state["dropped"] == made, f"the tab received {end_state['received']} and counted {end_state['dropped']} as not shown; the source made {made}; the tab's counters: {end_state}")
        require(end_state["dropped"] == 0 and end_state["received"] == made, f"the tab kept up: dropped {end_state['dropped']}, received {end_state['received']}")
        require(end_state["flagged"] == 0 and end_state["unreadable"] == 0, f"flagged {end_state['flagged']}, unreadable {end_state['unreadable']}")
        # the tab's memory: at its limit, the same afterwards
        require(end_state["held"] == end_state["cap"] and first_half["state"]["held"] == first_half["state"]["cap"], f"held {first_half['state']['held']} then {end_state['held']} of {end_state['cap']}")
        require(end_state["cells"] <= 600_000 and end_state["held"] <= 60_000, f"the tab holds {end_state['held']} points and {end_state['cells']} values")
        require(end_state["bytes"] == first_half["state"]["bytes"] and end_state["cells"] == first_half["state"]["cells"], f"what the tab holds grew: {first_half['state']['bytes']} -> {end_state['bytes']} bytes")
        require(end_state["total"] > first_half["state"]["total"], "premise: values went on arriving in the second half")
        # what the BROWSER counts agrees: the second half (as long again as the time the tab needed to fill up, with every poll answer drawn) added no node and no listener to the page, and the heap after a
        # collection did not grow (the values themselves are in typed arrays, outside that heap, so the heap alone could not show a store that grows: the counters of the tab above do)
        first = first_half["browser"]
        require(abs(end_browser["nodes"] - first["nodes"]) <= 5 and abs(end_browser["listeners"] - first["listeners"]) <= 5, f"the page's DOM grew in the second half: {first} -> {end_browser}")
        require(end_browser["heap"] <= first["heap"] * 1.25 + 8 * 1024 * 1024, f"the page's heap after a collection grew from {first['heap']} to {end_browser['heap']} bytes in the second half")
        # the server's ring: bounded, and exact about what it dropped
        status, polled = world.send_json("POST", "api/live/poll", {"streams": {"fast": {"run": None, "cursor": 0, "gaps": 0}}, "max": 2000})
        require(status == 200, f"poll: {status} {polled}")
        problems = cl.check_poll(polled, channels={"fast": 2})
        require(not problems, f"the poll answer: {problems[:3]}")
        answer = polled["streams"]["fast"]
        capacity = server["capacity"]
        require(answer["n"] == 2000 and answer["dropped_before"] == answer["seq0"] - 0 and answer["seq0"] == server["next_seq"] - capacity, f"the ring: seq0 {answer['seq0']}, dropped {answer['dropped_before']}, next {server['next_seq']}, capacity {capacity}")
        require(capacity < made, f"premise: the ring ({capacity}) is smaller than the run ({made})")
        # the recording: every row is in the raw record and in the file for the viewer
        rig.recording = False
        status, stopped = world.send_json("POST", "api/live/record/stop", {})
        require(status == 200, f"record stop: {status} {stopped}")
        summary = stopped["session"]
        st = summary["streams"][0]
        folder, signals_dir = read_session_files(home, rec_id)
        raw_lines = sum(1 for _ in open(folder / "streams" / "simulated_fast.raw.csv", "rb")) - 1
        recorded = made - 1                                                   # (the first value was made before the recording began)
        require(raw_lines == recorded and st["rows"] == recorded and st["exported_rows"] == recorded and st["rows_not_saved"] == 0, f"recorded {recorded}, raw record {raw_lines}, summary {st['rows']}/{st['exported_rows']} not saved {st['rows_not_saved']}")
        parsed = signals.parse_signals(signals_dir / "simulated_fast.csv", "UTC")
        require(parsed.rows == recorded and len(parsed) == 2, f"the importer kept {parsed.rows} of {recorded} rows in {len(parsed)} tracks")
        require(all("could not" not in n and "same time" not in n for n in parsed.notes), f"the importer made notes: {parsed.notes}")
        bad = [i for i in (0, 1, 999, 100_000, recorded - 1) if abs(parsed[0].v[i] - oracle.sine_at(i + 1, 3.0, 200.0, 1.0)) > 1e-9]       # (the first recorded value is number 1)
        require(bad == [], f"values differ from the formula at {bad}")
        no_incidents(page)
        return (f"{ctx.soak_minutes:g} virtual minutes ({steps} steps): the source made {made} rows = the tab received {end_state['received']} (none not shown); the raw record and the file for the viewer hold the {recorded} made after the recording began; the tab holds "
                f"{end_state['held']} points ({end_state['cells']} values, {end_state['bytes']} bytes) from step {cap_steps} to the end, the browser counts {first_half['browser']['nodes']} nodes and {first_half['browser']['listeners']} listeners at the half and {end_browser['nodes']} and {end_browser['listeners']} at the end, heap {first_half['browser']['heap'] // 1024} KB then {end_browser['heap'] // 1024} KB; "
                f"the ring holds {capacity} rows and says exactly how many it dropped")
    finally:
        page.close()
        rig.recording = False
        api_live.close_all()


# ---------------------------------------------------------------------------------------------------------------------------------
# switched off
# ---------------------------------------------------------------------------------------------------------------------------------
CHILD = r"""
import json, os, sys, threading
from pathlib import Path
sys.path[:0] = [sys.argv[1]]
from gazewake import library, routes, server
if os.environ.get("GAZEWAKE_SELFTEST_WEB"):                    # a damaged copy of gazewake/web, when the driver is asked to judge one (to prove that its checks can fail)
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
entries = list(library.scan(sys.argv[2]))
srv = server.GazeWakeServer(entries, selftest=True, annotations_dir=sys.argv[3])
srv.start_in_thread()
def mods():
    return sorted(m for m in sys.modules if m.startswith("gazewake.") and ("live" in m))
print(json.dumps({"url": srv.url, "features": sorted(routes.FEATURES), "rids": [e.rid for e in entries], "loaded": mods()}), flush=True)
sys.stdin.read()
print(json.dumps({"loaded": mods(), "threads": sorted(t.name for t in threading.enumerate() if "live" in t.name.lower())}), flush=True)
"""


def edge_page_for(edge, url: str, rid: str, prefs: dict) -> "cdp.Page":
    """The real viewer page of a program that is not the main one (a plain copy of viewer() for another server address)."""
    page = edge.new_page()
    page.bring_to_front()
    page.set_viewport(SIZE[0], SIZE[1], DPR)
    page.emulate({"prefers-color-scheme": "light"})
    page.call("Network.enable")
    put = "".join(f"localStorage.setItem({json.dumps('gazewake.' + k)}, {json.dumps(json.dumps(v))});" for k, v in prefs.items())
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": CLEAR_PREFS % put + INCIDENTS})
    page.navigate(f"{url}?rid={rid}", wait=60)
    page.wait_for(shell.READY, 60)
    return page


def tap_plain(page: "cdp.Page", selector: str):
    at = page.evaluate(TAP_POINT % ("null", json.dumps(selector)))
    if not at or not at["ok"]:
        raise Check(f"nothing to click at {selector}: {at}")
    page.click_at(at["x"], at["y"])


def story_switched_off(ctx: Ctx):
    """A SECOND program in a fresh interpreter without the switch, with a live.json lying in its folder: no tab, no request for the tab's files or routes, a saved drawer opens another tab, the files and
    routes of the feature answer 404 (in other letter cases and with a %-written letter too), nothing of the feature was imported or started, nothing was written or read there, and the console is quiet."""
    world = ctx.recordings()
    off_home = ctx.tmp / "home of the program without the switch"
    off_home.mkdir()
    planted = json.dumps(CONFIG).encode("utf-8")
    (off_home / "live.json").write_bytes(planted)
    off_notes = ctx.tmp / "notes of the program without the switch"
    off_notes.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "GAZEWAKE_FEATURES"}
    env["GAZEWAKE_HOME"] = str(off_home)
    child = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(ROOT), str(world.library), str(off_notes)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)
    last = {}
    try:
        line = child.stdout.readline()
        if not line:                                                                       # (the message is made only here: reading the console of a program that is still running would wait for ever)
            child.kill()
            raise Check(f"the second program did not start: {child.stderr.read()[:600]}")
        info = json.loads(line)
        require("live" not in info["features"], f"the program without the switch lists the features {info['features']}")
        require(info["loaded"] == [], f"the program without the switch imported {info['loaded']}")
        url = info["url"]
        origin = url.split("/t/")[0]
        rid = info["rids"][0]

        def child_call(method: str, rel: str, body: bytes | None = None):
            headers = {"Content-Type": "application/json", "Origin": origin} if body is not None else {}
            req = urllib.request.Request(url + rel, data=body, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        for method, rel, body in (("GET", "api/live/status", None), ("GET", "api/live/sessions", None), ("POST", "api/live/poll", b'{"streams": {}}'), ("POST", "api/live/reload", b"{}"),
                                  ("POST", "api/live/sources/sine/start", b"{}"), ("POST", "api/live/record/start", b"{}"), ("GET", "api/live/sessions/20231114-221320", None)):
            status, _ = child_call(method, rel, body)
            require(status == 404, f"without the switch {method} {rel} answers {status}")
        # a browser on that program, with the drawer saved on the Live tab
        page = edge_page_for(ctx.edge, url, rid, {"analysis": {"open": True, "tab": "live"}})
        try:
            page.wait_for("document.querySelectorAll('#analysis .an-tab').length > 0", 20)
            tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
            require(tabs == [t for t in TABS if t != "live"], f"the tabs without the switch are {tabs}")
            selected = page.evaluate("(document.querySelector('#analysis .an-tab[aria-selected=true]') || {}).id")
            require(selected and selected != "an-tab-live", f"the drawer saved on the Live tab opened {selected!r}")
            require(page.evaluate("document.querySelector('#an-panel-live')") is None, "a panel of the Live tab is in the page")
            session = json.loads(child_call("GET", f"api/rec/{rid}/session")[1])
            require("live" not in session["features"], f"the session lists {session['features']}")
            for tab in tabs:
                tap_plain(page, f"#an-tab-{tab}")
                page.pump(0.3)
            seen = requests_seen(page)
            mine = [u for u in seen if re.search(r"api/live|js/live\.js|css/live\.css|live\.js", u.split("/t/")[-1])]
            require(not mine, f"without the switch the page asked for {mine}")
            no_incidents(page)
        finally:
            page.close()
        # the files of the feature are not served by that program either (also in other letter cases and with a %-written letter), and the program's own files are
        for name in ("js/live.js", "css/live.css", "js/livechart.js", "JS/LIVE.JS", "js/Live.js", "css/LIVE.css", "js/%6Cive.js", "js/li%76e.js", "css/%4Cive.css", "js/live.js/", "js/./live.js", "js//live.js"):
            status, _ = child_call("GET", "static/" + name)
            require(status == 404, f"without the switch static/{name} answers {status}")
        require(child_call("GET", "static/js/analysis.js")[0] == 200, "the program without the switch does not serve its own scripts")
        # nothing was made, changed or listed in the folders of that program (the planted live.json is exactly as it was)
        require(sorted(p.name for p in off_home.iterdir()) == ["live.json"] and (off_home / "live.json").read_bytes() == planted, f"the program without the switch changed its folder: {sorted(p.name for p in off_home.iterdir())}")
        require(list(off_notes.iterdir()) == [], f"the program without the switch made {list(off_notes.iterdir())}")
    finally:
        try:
            child.stdin.close()
        except OSError:
            pass
        try:
            tail = child.stdout.readline()
            last = json.loads(tail) if tail else {}
        except (ValueError, OSError):
            last = {}
        try:
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
        err = child.stderr.read()
    require(last.get("loaded") == [] and last.get("threads") == [], f"after the requests the program without the switch had loaded {last.get('loaded')} and runs the threads {last.get('threads')}")
    require(err.strip() == "", f"the program without the switch wrote to its console: {err[:400]!r}")
    return (f"a fresh program without the switch (and a live.json in its folder) imported none of the feature's modules, lists no 'live' feature, answers 404 to seven routes, shows {len(TABS) - 1} tabs, falls back from a saved "
            f"Live tab, requests nothing of the feature, starts no thread, leaves its folder as it was and says nothing on its console; twelve spellings of the tab's two files answer 404")


def run_real(ctx: Ctx, report: Report):
    print(f"\n== the real program, {SIZE[0]} x {SIZE[1]} at {int(DPR * 100)} % ==", flush=True)
    report.run("real: the tab with the switch on: eight tabs, the banner, a card and a badge per source, a first look makes nothing, nothing is asked for while another tab is open", story_tab, ctx)
    report.run("real: live.json missing, empty and unusable are said calmly, nothing is made by looking, 'Read live.json again' brings the cards, a running source makes the server refuse", story_config, ctx)
    report.run("real: a drop in the line: the line is cut at the worked-out pixels, the gap is drawn and counted, the other line is whole, the last values agree with the formula", story_break, ctx)
    report.run("real: hidden: no poll while another tab is chosen, the drawer is closed or the page is hidden; polling again when shown", story_hidden, ctx)
    report.run("real: record with real clicks and key presses: the session in the list, the files read by the real importer and the real session, nothing outside the live folder", story_record, ctx)
    report.run("real: a session that was cut off is listed as interrupted and a real click on Rebuild makes the files from exactly the whole lines of the raw record", story_interrupted, ctx)
    report.run("real: real time and real threads: values by themselves, a ticker only while recording, every thread ends, a source that is not set up says so", story_real_time, ctx)
    report.run("real: dark colours", story_colours, ctx, "dark", False)
    report.run("real: forced colours (Windows high contrast)", story_colours, ctx, "light", True)
    report.run("real: the drawer at 1093 x 614 at 125 % with eight tabs: the layout targets on every tab and on the Live tab with sources, a recording and sessions", story_layout, ctx)
    report.run("real: the soak: minutes of a 200 Hz source in a moment on the real routes: no row lost, a plateau in the tab's memory and in the server's ring, every row in the files", story_soak, ctx)
    report.run("real: SWITCHED OFF (a fresh program without the switch): no tab, no request, 404 for the routes and the files, nothing imported, started or written", story_switched_off, ctx)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):                                     # a line is written when it is printed: a run that is killed still shows how far it got (output to a file is block-buffered otherwise)
        with contextlib.suppress(Exception):
            stream.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it)")
    ap.add_argument("--edge", default=next((p for p in cdp.EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--scheme", default="all", choices=["light", "dark", "forced", "both", "all"], help="for the cases of the page; both = light and dark; all = light, dark and forced colors")
    ap.add_argument("--size", default="1093x614", help="INNER size of the page for the cases of the page; 1093 x 614 gives a drawer of 393 px")
    ap.add_argument("--dpr", type=float, default=DPR, help="display scaling of the page checks (default 1.25)")
    ap.add_argument("--only", default="", help="run only the checks whose name contains this text (the real program), or the cases of the page whose name contains it with --pages-only")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--shots", default=None, help="folder for screenshots of the real program")
    ap.add_argument("--soak-minutes", type=float, default=20.0, help="virtual minutes of the soak (default 20; the tab's limit is reached after 5 minutes of a 200 Hz source)")
    ap.add_argument("--pages-only", action="store_true", help="only the cases of the page")
    ap.add_argument("--real-only", action="store_true", help="only the real program")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    if not args.clip or not Path(args.clip).is_file() or not Path(args.clip).with_suffix(".frames.json").is_file():
        sys.exit("The test clip (and its .frames.json) was not found. Make one with tools/make_synthetic_video.py and pass it with --clip or set GAZEWAKE_TEST_CLIP.")
    size = tuple(int(x) for x in args.size.lower().split("x"))
    schemes = {"both": ["light", "dark"], "all": ["light", "dark", "forced"]}.get(args.scheme, [args.scheme])
    tmp = Path(tempfile.mkdtemp(prefix="gazewake live selftest "))
    ok = True
    try:
        pages_world = World(args.clip, tmp / "world of the cases") if not args.real_only else None
        try:
            if pages_world is not None:
                for scheme in schemes:
                    print(f"\n== the cases of the page, {scheme} colours, {size[0]} x {size[1]}, scale {args.dpr} ==", flush=True)
                    good, _, texts = run_page(pages_world.srv, args.edge, size, scheme, args.dpr, args.only if args.pages_only else "", args.timeout)
                    ok = ok and good
                    if texts:
                        problems = lint_texts(texts)
                        print(f"  wording lint (tests/contract.py): {len(texts)} texts, {len(problems)} problems")
                        for p in problems:
                            print("  FAIL ", p)
                            FAILED.append(f"wording ({scheme}): {p}")
                        ok = ok and not problems
        finally:
            if pages_world is not None:
                pages_world.close()
        if not args.pages_only:
            report = Report(args.only)
            shots = Path(args.shots) if args.shots else None
            if shots:
                shots.mkdir(parents=True, exist_ok=True)
            with cdp.Edge(args.edge) as edge:
                ctx = Ctx(edge, args.clip, tmp, shots, args.soak_minutes)
                try:
                    run_real(ctx, report)
                finally:
                    api_live.close_all()
                    if ctx.world is not None:
                        ctx.world.close()
            passed = sum(1 for _, good, _ in report.rows if good)
            print(f"\n  {passed} of {len(report.rows)} stories of the real program passed")
            ok = ok and report.ok
    finally:
        api_live.close_all()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(HOME, ignore_errors=True)
    print("\nALL PASSED" if ok else "\nSOMETHING FAILED")
    for line in FAILED:                                          # the tables above are long: the checks that failed are named again, last
        print(f"FAILED CHECK: {line}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
