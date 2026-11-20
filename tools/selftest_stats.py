"""Developer check of the "Statistics" tab of the analysis drawer (browser self-test; everything is made up).

    python -I -B -X utf8 tools/selftest_stats.py --clip "<folder>/clip90.mp4" [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--only <part of a name>]
    python -I -B -X utf8 tools/selftest_stats.py --clip "<folder>/clip90.mp4" --pages-only | --real-only      # only the cases of the page | only the real program
    python -I -B -X utf8 tools/selftest_stats.py --clip "<folder>/clip90.mp4" --shots <folder>               # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when --clip is not given).
--size is the INNER size of the page (1093 x 614 is a 1366 x 768 screen at 125 %, where the analysis drawer is 393 px wide); --dpr the display scaling (default 1.25).
What happens:
  * the REAL GazeWake server is started (loopback only, self-test mode) over ten made-up recordings in the study folder layout (a date folder, then P01, P02 ..., then
    eyetracker; the person P01 has two walks), each with the synthetic clip as its video, and a made-up database for the first;
  * PART 1, the cases of the page. Headless Microsoft Edge opens gazewake/web/selftest/stats.html (light, dark and Windows high-contrast colours), which runs the cases of
    statistics_cases.js (the tab against a FAKE server inside the page, so that every answer, delay and failure is under the case's control) and posts the result to
    api/selftest. This script prints a PASS / FAIL table and checks the wording of every text the tab showed with tests/contract.py;
  * PART 2, the REAL program. Edge opens the real viewer page (/?rid=...) at the size above, and for each story the real server answers the real routes:
      - the table of this walk equals the table of the Metrics tab for the same stretch, and the two routes agree to the last digit;
      - every download button hands over the file (a real download into a throw-away folder, byte for byte what the server writes); each file is also fetched and parsed
        in the page, in both styles, and checked with tests/contract_stats.py; the buttons for all walks stay off until the progress pass has opened every recording, and
        the server sees no request for those files before it;
      - two groups of walks (with the person P01 twice): intervals and effect sizes are shown, no p-value is shown (they are off by default), the warning about the
        repeated participant code appears; the numbers are worked out again here from the walks' own values with looked-up t values;
      - pairs of walks; and, for this run only, the groups with the p-value limit raised to 0.01 (a p worked out here by listing every split of the ten walks);
      - real key presses (Space on a measure, Enter on Compare, Space on a download button);
      - without the feature "stats" in the session the tab is not in the drawer, its module and style sheet are never requested, and a drawer saved on that tab opens
        another; with the feature, nothing of the tab is requested while another tab is open;
      - the drawer at 1093 x 614 at 125 %: the tabs (their number and order are written out here), the layout targets of selftest/layout.js on every tab, and on the
        Statistics tab with a result shown; no content security policy violation, uncaught error or unhandled promise failure on any page.
Edge runs with a throw-away profile and is stopped by its own process id. Exit code 0 = everything passed. GAZEWAKE_SELFTEST_WEB=<folder> serves that copy of gazewake/web
instead (used to prove that these checks fail on a damaged copy; unset it for a check of the real folder).
"""
import argparse
import csv
import io
import itertools
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.request
import zipfile
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402
import contract  # noqa: E402
import contract_stats as cs  # noqa: E402
import selftest_shell as shell  # noqa: E402  (LAYOUT, CLIPPING, READY, DRAWER: the way the shell check judges the layout)
import synthetic  # noqa: E402
from gazewake import library, routes, server, stats  # noqa: E402  (stats: only to raise the p-value limit for one story and put it back; never to work out an expected value)

if os.environ.get("GAZEWAKE_SELFTEST_WEB"):
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

PAGE = "static/selftest/stats.html"
SIZE = (1093, 614)
DPR = 1.25
# the walks of the study: (date folder YYMMDD, participant folder, seed of the made-up numbers). P01 has two walks. The library gives them in this order (by participant,
# then date) and labels them "P01 - 20 Jul 2027" ...
WALKS = [("270720", "P01", 1), ("270721", "P01", 2), ("270720", "P02", 3), ("270721", "P03", 4), ("270720", "P04", 5), ("270721", "P05", 6), ("270720", "P06", 7),
         ("270721", "P07", 8), ("270720", "P08", 9), ("270721", "P09", 10)]
LABELS = ["P01 - 20 Jul 2027", "P01 - 21 Jul 2027", "P02 - 20 Jul 2027", "P03 - 21 Jul 2027", "P04 - 20 Jul 2027", "P05 - 21 Jul 2027", "P06 - 20 Jul 2027", "P07 - 21 Jul 2027",
          "P08 - 20 Jul 2027", "P09 - 21 Jul 2027"]
# the tabs of the drawer when the server has every feature, in order (written out; the program's own list is never used to judge itself)
TABS = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"]
TAB_LABELS = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey"]
# 97.5 % points of Student's t (a 95 % interval, two-sided) from a table of the distribution, by degrees of freedom
T975 = {1: 12.7062047, 2: 4.3026527, 3: 3.1824463, 4: 2.7764451, 8: 2.3060041}
FILES = [("tidy_long", "tidy_long.csv", "gazewake_tidy_long.csv"), ("walks_wide", "walks_wide.csv", "gazewake_walks_wide.csv"),
         ("codebook", "codebook.csv", "gazewake_codebook.csv"), ("bundle", "bundle.zip", "gazewake_statistics_bundle.zip")]
STATUS_SENTENCE = "Intervals are computed by GazeWake and not cross-checked against R."
EYE_FIELDS = {  # the 24 fixed measures of the stats route -> where the Metrics route holds the same number (written out here, from docs/FEATURES_SPEC.md section 1)
    "gaze_samples": ("eye", "gaze_samples"), "worn_fraction": ("eye", "worn_fraction"), "valid_fraction": ("eye", "valid_fraction"),
    "fixation_count": ("eye", "fixations", "count"), "fixations_per_min": ("eye", "fixations", "per_minute"), "fixation_mean_ms": ("eye", "fixations", "mean_duration_ms"),
    "fixation_median_ms": ("eye", "fixations", "median_duration_ms"), "saccade_count": ("eye", "saccades", "count"),
    "saccade_mean_amplitude_deg": ("eye", "saccades", "mean_amplitude_deg"), "saccade_mean_peak_velocity_px_s": ("eye", "saccades", "mean_peak_velocity_px_s"),
    "blink_count": ("eye", "blinks", "count"), "blinks_per_min": ("eye", "blinks", "per_minute"), "blink_mean_ms": ("eye", "blinks", "mean_duration_ms"),
    "pupil_left_mm": ("eye", "pupil_mm", "left"), "pupil_right_mm": ("eye", "pupil_mm", "right"), "gaze_mean_x_px": ("eye", "gaze_px", "mean_x"),
    "gaze_mean_y_px": ("eye", "gaze_px", "mean_y"), "gaze_sd_x_px": ("eye", "gaze_px", "sd_x"), "gaze_sd_y_px": ("eye", "gaze_px", "sd_y"),
    "route_fixes": ("route", "fixes"), "route_coverage_fraction": ("route", "coverage_fraction"), "route_distance_m": ("route", "distance_m"),
    "route_mean_speed_ms": ("route", "mean_speed_ms"), "route_max_speed_ms": ("route", "max_speed_ms"),
}

# the marks of four walks: library index -> [(t0_ms, t1_ms or None, label)]
MARKS = {
    0: [(12000.0, None, "=1+1 crossing"), (20000.0, 30000.0, "park"), (35000.0, 40000.0, "Park "), (45000.0, 50000.0, "shade")],
    1: [(30000.0, 40000.0, "park")],
    2: [(10000.0, 20000.0, "PARK")],
    3: [(50000.0, 60000.0, "park"), (5000.0, 9000.0, "shade")],
}
INCIDENTS = """window.__incidents = [];
document.addEventListener('securitypolicyviolation', (e) => window.__incidents.push('blocked: ' + e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('error', (e) => window.__incidents.push('error: ' + e.message));
window.addEventListener('unhandledrejection', (e) => window.__incidents.push('rejection: ' + (e.reason && e.reason.message || e.reason)));"""
CLEAR_PREFS = "try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}"


class Check(AssertionError):
    pass


def require(condition, message):
    if not condition:
        raise Check(message)


# ---------------------------------------------------------------------------------------------------------------------------------
# the world: the real server over made-up recordings in the study layout
# ---------------------------------------------------------------------------------------------------------------------------------
def with_request_log(srv):
    """Makes the server write down every request line it receives (srv.requests: [(method, path without the secret)]). What the server saw, not what the page says."""
    base = srv.RequestHandlerClass
    srv.requests = []
    token = srv.url.rstrip("/").rsplit("/", 1)[-1]

    class Logged(base):
        def parse_request(self):
            ok = super().parse_request()
            if ok:
                srv.requests.append((self.command, self.path.replace(f"/t/{token}/", "/")))
            return ok

    srv.RequestHandlerClass = Logged
    return srv


class World:
    """Ten made-up recordings (video: the synthetic clip), the first with a made-up database, scanned the way the program scans a study folder."""

    def __init__(self, clip: str, work: Path):
        os.environ["GAZEWAKE_TEST_CLIP"] = clip
        synthetic.SCENE_SIZE = (640, 480)                                  # the test clip is 640 x 480: the made-up gaze lives in the picture's own pixel space
        data, pts = synthetic.test_clip()
        seconds = round(pts[-1] / 1000 + 1)
        self.exports = []
        for day, code, seed in WALKS:
            folder = work / "SampleWalks" / day / code / "eyetracker"
            folder.mkdir(parents=True)
            self.exports.append(synthetic.build_export_zip(folder / "export.zip", seconds=seconds, deflate=False, blink_cells="keep", seed=seed, video_bytes=data))
        synthetic.build_urban_heat_db(work / "urban_heat.sqlite", export=self.exports[0])
        self.entries = list(library.scan(str(work / "SampleWalks"), db_path=str(work / "urban_heat.sqlite")))
        require([e.label for e in self.entries] == LABELS, f"the library holds {[e.label for e in self.entries]}")
        self.rids = [e.rid for e in self.entries]
        notes = work / "annotations"
        notes.mkdir()
        self.srv = with_request_log(server.GazeWakeServer(self.entries, selftest=True, annotations_dir=str(notes)))
        self.srv.start_in_thread()
        self.url = self.srv.url
        self.origin = self.url.split("/t/")[0]
        self.identifiers = [e.get("wearer_name") for e in self.exports] + [str(s) for e in self.exports for s in e.get("secrets", ())]
        self.shots: Path | None = None
        self.seed_marks()

    def get(self, rel: str) -> bytes:
        with urllib.request.urlopen(self.url + rel, timeout=300) as r:
            return r.read()

    def get_json(self, rel: str):
        return json.loads(self.get(rel))

    def post_json(self, rel: str, body: dict):
        req = urllib.request.Request(self.url + rel, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json", "Origin": self.origin})
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())

    def put_json(self, rel: str, body: dict):
        req = urllib.request.Request(self.url + rel, data=json.dumps(body).encode(), method="PUT", headers={"Content-Type": "application/json", "Origin": self.origin})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    def seed_marks(self):
        """The marks (annotations) of four walks, as a person would have made them in the viewer. Times are milliseconds of the recording. Spelling differs on purpose
        ('park', 'Park ', 'PARK': one label for the Statistics tab); a mark that looks like a formula, a point mark and a label that is not used by the others."""
        def mark(i, t0, t1, label):
            return {"id": f"n{i}", "lane": "Annotation", "label": label, "t0_ms": t0, "t1_ms": t1, "note": ""}
        for index, items in MARKS.items():
            self.put_json(f"api/rec/{self.rids[index]}/annotations", {"revision": 0, "items": [mark(i, *spec) for i, spec in enumerate(items, 1)]})

    def seen_since(self, mark: int) -> list[str]:
        return [path for _, path in self.srv.requests[mark:]]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Report:
    def __init__(self, only: str = ""):
        self.rows: list[tuple[str, bool, str]] = []
        self.only = only.lower()

    def add(self, name: str, ok: bool, detail: str = ""):
        self.rows.append((name, bool(ok), detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail[:600]}" if detail else ""), flush=True)

    def run(self, name: str, fn, *args):
        if self.only and self.only not in name.lower():
            return
        try:
            self.add(name, True, str(fn(*args) or ""))
        except (Check, AssertionError, cdp.CdpError) as e:
            self.add(name, False, f"{type(e).__name__}: {e}")
        except Exception as e:                                                            # noqa: BLE001 - the table of results must always be printed
            self.add(name, False, f"CRASH {type(e).__name__}: {str(e)[:400]}")

    @property
    def ok(self) -> bool:
        return bool(self.rows) and all(ok for _, ok, _ in self.rows)


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 1: the cases of the page
# ---------------------------------------------------------------------------------------------------------------------------------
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
    if final.get("fatal"):
        print(f"  FATAL (the run stopped early): {final['fatal']}")
    print(f"  {len(tests) - len(failed)} passed, {len(failed)} failed, {len(skipped)} skipped (a case that was skipped makes the run fail)")
    enough = bool(only) or len(tests) >= 40                  # (a run of every case has dozens; a page that ran almost nothing is not a pass)
    if not enough:
        print(f"  FAIL  only {len(tests)} cases ran (the list has more than 40)")
    return bool(final.get("ok")) and not skipped and enough, tests, final.get("texts", [])


def lint_texts(texts: list[dict]) -> list[str]:
    """The banned words of tests/contract.py (feelings, stress, deception ...) and of this feature (significant, proves, a verbal size of an effect, normality) in every
    text the tab showed."""
    problems = []
    for item in texts:
        text = item["text"]
        for name, word in contract.banned_hits(text):
            problems.append(f"'{word}' ({name}) in {text[:90]!r} (shown in: {item['where'][:60]})")
        problems += cs.check_stats_wording([text], where=f"text from {item['where'][:40]}", hedge=False)
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: the real program: tools
# ---------------------------------------------------------------------------------------------------------------------------------
def viewer(edge: "cdp.Edge", world: World, rid: str, size=SIZE, scale=DPR, scheme="light", forced=False, prefs: dict | None = None) -> "cdp.Page":
    """The real viewer page of one recording. The browser's saved choices of GazeWake are cleared on every load and `prefs` ({name: value}) put in their place, so that no
    earlier page of this browser decides the drawer. It listens for incidents, and the network log is on."""
    page = edge.new_page()
    page.bring_to_front()
    page.set_viewport(size[0], size[1], scale)
    features = {"prefers-color-scheme": scheme}
    if forced:
        features["forced-colors"] = "active"
    page.emulate(features)
    page.call("Network.enable")
    put = "".join(f"localStorage.setItem({json.dumps('gazewake.' + k)}, {json.dumps(json.dumps(v))});" for k, v in (prefs or {}).items())
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": CLEAR_PREFS % put + INCIDENTS})
    page.navigate(f"{world.url}?rid={rid}", wait=60)
    page.wait_for(shell.READY, 60)
    return page


def requests_seen(page: "cdp.Page") -> list[str]:
    page.pump(0.4)
    return [e["params"]["request"]["url"] for e in page.events if e["method"] == "Network.requestWillBeSent"]


def open_tab(page: "cdp.Page", tab: str):
    page.evaluate("document.body.focus()")
    if page.evaluate(shell.DRAWER) != "open":
        page.key("m", code="KeyM")
        page.wait_for(f"{shell.DRAWER} === 'open'", 5)
    page.click(f"#an-tab-{tab}")
    page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 5)


def no_incidents(page: "cdp.Page"):
    incidents = page.evaluate("window.__incidents")
    require(incidents == [], f"incidents on the page: {incidents}")


STATS_TABLE = """(() => { const t = document.querySelector('#an-panel-stats .st-walk-result table.st-table'); if (!t) return null;
  return [...t.querySelectorAll('tbody tr')].filter((tr) => !tr.classList.contains('mt-groupname')).map((tr) => ({ name: tr.querySelector('th').firstChild.textContent.trim(),
    cells: [...tr.querySelectorAll('td')].map((td) => td.textContent.trim()) })); })()"""
METRICS_TABLE = """(() => { const t = document.querySelector('#an-panel-metrics table.mt-signals'); if (!t) return null;
  return [...t.querySelectorAll('tbody tr')].filter((tr) => !tr.classList.contains('mt-groupname')).map((tr) => ({ name: tr.querySelector('th').firstChild.textContent.trim(),
    cells: [...tr.querySelectorAll('td')].map((td) => td.textContent.trim()) })); })()"""
WINDOW_LINE = "(() => { const e = document.querySelector('%s .mt-window'); return e ? e.textContent.trim() : null; })()"
# every piece of text a person can read in the tab: text nodes and the aria-label / title of every element
TAB_TEXTS = """(() => { const root = document.querySelector('#an-panel-stats'); const out = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); for (let n = w.nextNode(); n; n = w.nextNode()) { const t = n.nodeValue.replace(/\\s+/g, ' ').trim(); if (t) out.push(t); }
  for (const e of root.querySelectorAll('*')) for (const a of ['aria-label', 'title']) { const v = e.getAttribute(a); if (v) out.push(v.replace(/\\s+/g, ' ').trim()); }
  return out; })()"""
CARDS = """[...document.querySelectorAll('#an-panel-stats .st-card')].map((c) => ({ id: c.dataset.id, tier: c.dataset.tier || '', state: c.dataset.state || '',
  rows: [...c.querySelectorAll('table.st-numbers tr')].map((tr) => [tr.querySelector('th').textContent.trim(), tr.querySelector('td').textContent.trim()]),
  groups: [...c.querySelectorAll('table.st-groups tbody tr')].map((tr) => [...tr.children].map((x) => x.textContent.trim())), text: c.innerText }))"""
# fetch a file from the server in the page and parse it there: the byte order mark, the rows of a CSV file (a small parser written for this check), the member names of a zip file
PARSE_IN_PAGE = """(async (path, delimiter) => {
  const r = await fetch(path);
  const buf = new Uint8Array(await r.arrayBuffer());
  const out = { status: r.status, type: r.headers.get('content-type'), bytes: buf.length };
  if (path.indexOf('.zip') >= 0) {
    const v = new DataView(buf.buffer);
    let e = buf.length - 22; while (e >= 0 && v.getUint32(e, true) !== 0x06054b50) e -= 1;
    const count = v.getUint16(e + 10, true); let at = v.getUint32(e + 16, true); const names = [];
    for (let i = 0; i < count; i++) { const n = v.getUint16(at + 28, true), x = v.getUint16(at + 30, true), c = v.getUint16(at + 32, true);
      names.push(new TextDecoder().decode(buf.slice(at + 46, at + 46 + n))); at += 46 + n + x + c; }
    out.names = names; out.magic = String.fromCharCode(buf[0], buf[1]); return out;
  }
  out.bom = buf[0] === 0xEF && buf[1] === 0xBB && buf[2] === 0xBF;
  const text = new TextDecoder('utf-8').decode(buf.slice(3));
  const rows = []; let row = [], cell = '', q = false;
  for (let i = 0; i < text.length; i++) { const c = text[i];
    if (q) { if (c === '"') { if (text[i + 1] === '"') { cell += '"'; i += 1; } else q = false; } else cell += c; }
    else if (c === '"') q = true; else if (c === delimiter) { row.push(cell); cell = ''; }
    else if (c === '\\r') { /* part of CRLF */ } else if (c === '\\n') { row.push(cell); rows.push(row); row = []; cell = ''; } else cell += c; }
  if (cell !== '' || row.length) { row.push(cell); rows.push(row); }
  out.header = rows[0]; out.rows = rows.length - 1; out.ragged = rows.filter((x) => x.length !== rows[0].length).length; return out;
})"""


def tab_wording(page: "cdp.Page", where: str) -> str:
    """The wording lint of tests/contract.py and of this feature over everything the open Statistics tab shows."""
    texts = [{"text": t, "where": where} for t in page.evaluate(TAB_TEXTS)]
    require(len(texts) > 20, f"only {len(texts)} texts were read from the tab")
    problems = lint_texts(texts)
    require(not problems, "; ".join(problems[:4]))
    return f"{len(texts)} texts, no banned word"


def places_for(x: float, decimals: int | None = None) -> int:
    """How many decimals the tab shows for x: the rule of formatNumber in js/segments.js, written here again (2 decimals under 10, 1 under 100, none from 100; or fixed)."""
    return decimals if decimals is not None else (0 if abs(x) >= 100 else 1 if abs(x) >= 10 else 2)


def shows(text: str, x: float, decimals: int | None = None) -> bool:
    """Is the text the number x as the tab writes it (rounded to the places it shows, within half a unit of the last place)?"""
    try:
        shown = float(text)
    except ValueError:
        return False
    return abs(shown - x) <= 0.5 * 10 ** -places_for(x, decimals) + 1e-9


def interval_shows(text: str, lo: float, hi: float, decimals: int | None = None) -> bool:
    m = re.fullmatch(r"(-?[\d.e+-]+) to (-?[\d.e+-]+)(?: .*)?", text.strip())
    return bool(m) and shows(m.group(1), lo, decimals) and shows(m.group(2), hi, decimals)


def first_number(text: str) -> str:
    return text.strip().split(" ")[0]


# ---------------------------------------------------------------------------------------------------------------------------------
# the statistics, worked out again here (from the walks' own values, with looked-up t values; the code under test is not used)
# ---------------------------------------------------------------------------------------------------------------------------------
def hedges_j(df: int) -> float:
    """Hedges' J = Gamma(df/2) / (sqrt(df/2) Gamma((df-1)/2)) (exact; J(4) = 0.797885)."""
    return math.exp(math.lgamma(df / 2) - math.lgamma((df - 1) / 2)) / math.sqrt(df / 2)


def mean(xs):
    return sum(xs) / len(xs)


def sd(xs):
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def median(xs):
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def two_groups(a, b):
    """The equal-variance (pooled) comparison: difference, 95 % interval, Hedges' g."""
    n1, n2 = len(a), len(b)
    df = n1 + n2 - 2
    sp = math.sqrt(((n1 - 1) * sd(a) ** 2 + (n2 - 1) * sd(b) ** 2) / df)
    se = sp * math.sqrt(1 / n1 + 1 / n2)
    d = mean(a) - mean(b)
    return {"diff": d, "lo": d - T975[df] * se, "hi": d + T975[df] * se, "g": d / sp * hedges_j(df), "df": df}


def paired(a, b):
    diffs = [x - y for x, y in zip(a, b)]
    n = len(diffs)
    se = sd(diffs) / math.sqrt(n)
    d = mean(diffs)
    return {"diff": d, "lo": d - T975[n - 1] * se, "hi": d + T975[n - 1] * se, "dz": d / sd(diffs), "df": n - 1}


def exact_p(a, b):
    """The two-sided exact permutation p of two groups by listing EVERY split (min(1, 2 x the smaller tail)), and the floor 2 / (number of splits); exact fractions of the
    shortest decimals of the numbers."""
    xs = [Fraction(repr(float(v))) for v in a + b]
    n = len(a)
    observed = sum(xs[:n])
    ge = le = total = 0
    for pick in itertools.combinations(range(len(xs)), n):
        s = sum(xs[i] for i in pick)
        total += 1
        ge += s >= observed
        le += s <= observed
    return min(Fraction(1), Fraction(2 * min(ge, le), total)), min(Fraction(1), Fraction(2, total))


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    out, running = [None] * len(ps), Fraction(0)
    for rank, i in enumerate(order):
        running = max(running, (len(ps) - rank) * ps[i])
        out[i] = min(Fraction(1), running)
    return out


def p_shows(text: str, p: Fraction) -> bool:
    """The p as the server writes it: plain decimal, 3 significant digits."""
    try:
        shown = float(text)
    except ValueError:
        return False
    x = float(p)
    if x == 0:
        return shown == 0
    unit = 10 ** (math.floor(math.log10(x)) - 2)
    return abs(shown - x) <= 0.5 * unit + 1e-12


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: the stories
# ---------------------------------------------------------------------------------------------------------------------------------
def story_descriptive(edge, world: World):
    """The Statistics tab and the Metrics tab for the same stretch: the same numbers in the tables, and the two routes agree to the last digit."""
    rid = world.rids[0]
    page = viewer(edge, world, rid)
    try:
        open_tab(page, "stats")
        rows = page.wait_for(STATS_TABLE, 30)
        stats_window = page.evaluate(WINDOW_LINE % "#an-panel-stats")
        require(len(rows) >= 5, f"the table of the tab has {len(rows)} signal rows")
        require(all(len(r["cells"]) == 10 for r in rows), "a row of the table has not ten cells (Values, Missing, Covers, Mean, SD, Median, Q1, Q3, Lowest, Highest)")
        open_tab(page, "metrics")
        theirs = page.wait_for(METRICS_TABLE, 30)
        metrics_window = page.evaluate(WINDOW_LINE % "#an-panel-metrics")
        require(stats_window == metrics_window and stats_window, f"the two tabs describe different stretches: {stats_window!r} and {metrics_window!r}")
        by_name = {r["name"]: r["cells"] for r in rows}
        compared = 0
        for r in theirs:
            mine = by_name.get(r["name"])
            require(mine is not None, f"the signal '{r['name']}' of the Metrics tab is not in the table of the Statistics tab")
            # Metrics: Values, Covers, Mean, Min, Max, First, Last.   Statistics: Values, Missing, Covers, Mean, SD, Median, Q1, Q3, Lowest, Highest.
            pairs = [("Values", r["cells"][0], mine[0]), ("Covers", r["cells"][1], mine[2]), ("Mean", r["cells"][2], mine[3]), ("Min", r["cells"][3], mine[8]), ("Max", r["cells"][4], mine[9])]
            for what, a, b in pairs:
                require(a == b, f"'{r['name']}', {what}: the Metrics tab shows {a!r}, the Statistics tab {b!r}")
            compared += 1
        require(compared >= 5, f"only {compared} signals were compared")
        no_incidents(page)
        # a mark chosen in the Statistics tab is the stretch of the Metrics tab too (one picker); the two tables are equal for it as well
        open_tab(page, "stats")
        page.click('#an-panel-stats .sg-option[data-id="annotation:n2"]')                 # the mark "park" of the first walk, 20 s to 30 s
        marked = page.wait_for("(() => { const o = document.querySelector('#an-panel-stats .sg-option[aria-selected=true]'); return o && o.dataset.id === 'annotation:n2' ? o.querySelector('.sg-label').textContent : null; })()", 10)
        page.wait_for(f"document.querySelector('#an-panel-stats .mt-window').textContent.trim() !== {json.dumps(stats_window)}", 15)
        mark_rows = page.wait_for(STATS_TABLE, 15)
        mark_window = page.evaluate(WINDOW_LINE % "#an-panel-stats")
        require(mark_window != stats_window, f"the stretch did not change: {mark_window!r}")
        open_tab(page, "metrics")
        page.wait_for(f"document.querySelector('#an-panel-metrics .sg-option[aria-selected=true]') && document.querySelector('#an-panel-metrics .sg-option[aria-selected=true]').dataset.id === 'annotation:n2'", 10)
        page.wait_for(f"(() => {{ const w = document.querySelector('#an-panel-metrics .mt-window'); return w && w.textContent.trim() === {json.dumps(mark_window)}; }})()", 15)
        theirs_mark = page.wait_for(METRICS_TABLE, 15)
        by_name = {r["name"]: r["cells"] for r in mark_rows}
        for r in theirs_mark:
            mine = by_name[r["name"]]
            require([r["cells"][0], r["cells"][1], r["cells"][2], r["cells"][3], r["cells"][4]] == [mine[0], mine[2], mine[3], mine[8], mine[9]],
                    f"for the mark '{marked}', '{r['name']}': Metrics {r['cells']}, Statistics {mine}")
        no_incidents(page)
        # the routes, for the walk's own stretch and for another one: the same numbers to the last digit
        for query in ("", "?t0=20000&t1=55000"):
            m = world.get_json(f"api/rec/{rid}/metrics{query}")
            s = world.get_json(f"api/rec/{rid}/stats{query}")
            shape = cs.check_stats(s) + cs.check_no_identifiers(json.dumps(s), rids=world.rids, secrets=world.identifiers, where="the stats answer")
            require(not shape, "; ".join(shape[:3]))
            require(m["window"] == s["window"], f"the stretches differ: {m['window']} and {s['window']}")
            numbers = {n["name"]: n["value"] for n in s["numbers"]}
            require(list(numbers) == list(EYE_FIELDS), f"the numbers of the stats route are {list(numbers)}")
            for name, path in EYE_FIELDS.items():
                value = m
                for step in path:
                    value = value[step]
                require(numbers[name] == value, f"{query or 'default stretch'}: {name} is {numbers[name]!r} in the stats route and {value!r} in the metrics route")
            theirs_by_id = {x["id"]: x for x in m["signals"]}
            mine_by_id = {x["id"]: x for x in s["signals"]}
            require(theirs_by_id and set(theirs_by_id) <= set(mine_by_id), "a signal of the metrics route is missing from the stats route")
            for sid, x in theirs_by_id.items():
                y = mine_by_id[sid]
                for a, b in (("n", "n"), ("coverage_fraction", "coverage"), ("mean", "mean"), ("min", "min"), ("max", "max"), ("first", "first"), ("last", "last")):
                    require(x[a] == y[b], f"{query or 'default stretch'}: {sid}.{b} is {y[b]!r} in the stats route and {x[a]!r} in the metrics route")
        return (f"{compared} signals equal in the two tables for the walk and {len(theirs_mark)} for the mark '{marked}' ({mark_window}); {len(EYE_FIELDS)} eye and route numbers "
                f"and every signal equal in the two routes for two stretches")
    finally:
        page.close()


def save_dir(tmp: Path, _unused=None) -> Path:
    """A new empty folder for one download (the browser would rename a second file of the same name)."""
    return Path(tempfile.mkdtemp(prefix="download", dir=tmp))


def download(page: "cdp.Page", folder: Path, selector: str, name: str, timeout: float = 120) -> bytes:
    """A real click on a download button; the file the browser saves under `name` in `folder`."""
    page.allow_downloads(str(folder))
    page.click(selector)
    target = folder / name
    end = time.time() + timeout
    while time.time() < end:
        if target.exists() and target.stat().st_size > 0 and not list(folder.glob("*.crdownload")):
            time.sleep(0.15)
            return target.read_bytes()
        time.sleep(0.1)
    status_js = '[...document.querySelectorAll("#an-panel-stats .st-status")].map((e) => e.textContent)'      # (a backslash inside an f-string expression is a SyntaxError before Python 3.12)
    raise Check(f"the browser saved no {name} (found: {sorted(p.name for p in folder.iterdir())}); status line: {page.evaluate(status_js)}")


def member_texts(data: bytes) -> dict[str, bytes]:
    z = zipfile.ZipFile(io.BytesIO(data))
    return {i.filename: z.read(i) for i in z.infolist()}


def check_files(world: World, got: dict[str, bytes], style: str):
    """The three tables with the validators of tests/contract_stats.py, and that no file holds a recording id, the name of the wearer, a UUID or a path."""
    problems = cs.check_tables(got["tidy_long"], got["walks_wide"], got["codebook"], style) + cs.check_bundle(got["bundle"])
    require(not problems, "; ".join(problems[:4]))
    texts = [got[k].decode("utf-8", "replace") for k in ("tidy_long", "walks_wide", "codebook")] + [v.decode("utf-8", "replace") for k, v in member_texts(got["bundle"]).items()]
    found = cs.check_no_identifiers("\n".join(texts), rids=world.rids, secrets=world.identifiers, where="the files")
    require(not found, "; ".join(found[:3]))
    members = member_texts(got["bundle"])
    for key, member in (("tidy_long", "tidy_long.csv"), ("walks_wide", "walks_wide.csv"), ("codebook", "codebook.csv")):
        require(members[member] == got[key], f"the {member} inside the zip file is not the {key} file")


def story_downloads_walk(edge, world: World, tmp: Path):
    """The four download buttons of this walk: a real download each (byte for byte what the server writes), both styles, the option without names; and each file fetched and
    parsed in the page."""
    rid = world.rids[0]
    page = viewer(edge, world, rid)
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        buttons = page.evaluate("[...document.querySelectorAll('#an-panel-stats button[data-file]')].map((b) => [b.dataset.scope, b.dataset.file, b.disabled])")
        require([b for b in buttons if b[0] == "walk"] == [["walk", k, False] for k, _, _ in FILES], f"the buttons of this walk: {buttons}")
        done = []
        for style, suffix in (("csv", ""), ("excel_de", "_excel_de")):
            if style == "excel_de":
                page.click("#an-panel-stats input[type=radio][value=excel_de]")
                require(page.evaluate("localStorage.getItem('gazewake.stats.style')") == '"excel_de"', "the style was not remembered")
            got = {}
            for key, route_name, file_name in FILES:
                saved = file_name.replace("gazewake_", "gazewake_one_walk_")
                saved = saved.replace(".", suffix + ".") if suffix else saved
                data = download(page, save_dir(tmp), f"#an-panel-stats button[data-scope=walk][data-file={key}]", saved)
                served = world.get(f"api/rec/{rid}/export/{route_name}?style={style}")
                require(data == served, f"{saved}: the file the browser saved is not what the server writes ({len(data)} and {len(served)} bytes)")
                got[key] = data
                # the same file fetched and parsed in the page
                parsed = page.evaluate(f"({PARSE_IN_PAGE})({json.dumps('api/rec/' + rid + '/export/' + route_name + '?style=' + style)}, {json.dumps(';' if style == 'excel_de' else ',')})", await_promise=True)
                require(parsed["status"] == 200 and parsed["bytes"] == len(served), f"{route_name}: {parsed}")
                if route_name.endswith(".zip"):
                    require(parsed["magic"] == "PK" and parsed["names"] == cs.BUNDLE_NAMES, f"the zip file in the page: {parsed}")
                else:
                    require(parsed["bom"] is True and parsed["ragged"] == 0 and parsed["rows"] > 0, f"{route_name} in the page: {parsed}")
                    mine = list(csv.reader(io.StringIO(data[3:].decode("utf-8"), newline=""), delimiter=";" if style == "excel_de" else ","))
                    require(parsed["header"] == mine[0] and parsed["rows"] == len(mine) - 1, f"{route_name}: the page reads {parsed['rows']} rows, the csv module {len(mine) - 1}")
            check_files(world, got, style)
            done.append(style)
        # the option "without names and clock times": the long file with two columns empty
        page.click("#an-panel-stats input[type=radio][value=csv]")
        click_option(page, "Leave out the names of the walks")                                  # (a real click on the check box of the option)
        data = download(page, save_dir(tmp), "#an-panel-stats button[data-scope=walk][data-file=tidy_long]", "gazewake_one_walk_tidy_long.csv")
        require(data == world.get(f"api/rec/{rid}/export/tidy_long.csv?style=csv&without_names=1"), "the file without names is not what the server writes for without_names=1")
        rows = list(csv.DictReader(io.StringIO(data[3:].decode("utf-8"), newline="")))
        require(rows and all(r["walk_label"] == "" and r["start_local"] == "" for r in rows), "walk_label and start_local are not empty in the file without names and clock times")
        require(all(r["walk_key"] for r in rows), "the stable key is missing")
        require(all(r["segment_id"] in ("recording", "walk") or re.fullmatch(r"annotation:\d+", r["segment_id"]) for r in rows),
                "a mark in the file without names and clock times is not numbered (its id would hold the moment it was typed)")
        with_names = list(csv.DictReader(io.StringIO(world.get(f"api/rec/{rid}/export/tidy_long.csv?style=csv")[3:].decode("utf-8"), newline="")))
        segments = {r["segment"] for r in with_names}
        require("'=1+1 crossing" in segments and "=1+1 crossing" not in segments, f"the mark that looks like a formula is not kept as text: {sorted(s for s in segments if 'crossing' in s)}")
        require({"park", "Park ", "shade"} <= segments, f"the marks of the walk are not in the file: {sorted(segments)}")
        require(all(not r["value"].startswith("'") for r in with_names), "a number has an apostrophe")
        # nothing but the file style is kept in the browser
        keys = page.evaluate("Object.keys(localStorage).filter((k) => k.indexOf('gazewake.') === 0).sort()")
        mine = [k for k in keys if "stat" in k]
        require(mine == ["gazewake.stats.style"], f"the tab keeps {mine} in the browser")
        no_incidents(page)
        return f"{len(FILES)} files in {len(done)} styles saved by real clicks, equal to the server's bytes, parsed in the page and valid; the file without names has empty walk_label and start_local"
    finally:
        page.close()


def story_downloads_all(edge, world: World, tmp: Path):
    """The buttons for all walks stay off, and the server sees no request for those files, until the progress pass has opened every recording."""
    rid = world.rids[0]
    page = viewer(edge, world, rid)
    wanted = re.compile(r"^/api/stats/(tidy_long\.csv|walks_wide\.csv|codebook\.csv|bundle\.zip)")
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats button[data-scope=all]').length === 4", 10)
        states = page.evaluate("[...document.querySelectorAll('#an-panel-stats button[data-scope=all]')].map((b) => b.disabled)")
        require(states == [True] * 4, f"before the progress pass the buttons for all walks are {states}")
        page.click("#an-panel-stats button[data-scope=all][data-file=tidy_long]")                     # a click on a disabled button does nothing
        time.sleep(0.4)
        before = [p for p in world.seen_since(0) if wanted.match(p)]
        require(not before, f"the server was asked for a file of all walks before the progress pass: {before}")
        mark = len(world.srv.requests)
        page.click("#an-panel-stats .st-actions button", "Open all recordings first")
        page.wait_for("[...document.querySelectorAll('#an-panel-stats button[data-scope=all]')].every((b) => !b.disabled)", 90)
        opened = world.seen_since(mark)
        for other in world.rids[1:]:
            require(any(re.match(rf"^/api/rec/{other}/session", p) for p in opened), "the progress pass did not open every recording")
        status = page.evaluate("[...document.querySelectorAll('#an-panel-stats .st-status')].map((e) => e.textContent).join(' ')")
        require("All 10 recordings are open" in status, f"status after the pass: {status!r}")
        early = [p for p in opened if wanted.match(p)]
        require(not early, f"files of all walks were requested during the progress pass: {early}")
        got = {}
        for key, route_name, file_name in FILES:
            data = download(page, save_dir(tmp), f"#an-panel-stats button[data-scope=all][data-file={key}]", file_name)
            served = world.get(f"api/stats/{route_name}?style=csv")
            require(data == served, f"{file_name}: the file the browser saved is not what the server writes ({len(data)} and {len(served)} bytes)")
            got[key] = data
        check_files(world, got, "csv")
        rows = list(csv.DictReader(io.StringIO(got["tidy_long"][3:].decode("utf-8"), newline="")))
        keys = {r["walk_key"] for r in rows}
        require(len(keys) == 10, f"the long file of all walks holds {len(keys)} walks")
        require({r["group"] for r in rows} == {""}, "the column group is not empty although no walks were chosen")
        wide = list(csv.DictReader(io.StringIO(got["walks_wide"][3:].decode("utf-8"), newline="")))
        require({r["walk_key"] for r in wide} == keys, "the wide file and the long file hold different walks")
        no_incidents(page)
        return f"buttons off and no request for the files until the pass; then {len(opened)} requests opened {len(world.rids) - 1} other recordings; 4 files saved, equal to the server's, {len(keys)} walks in the long file"
    finally:
        page.close()


def click_option(page: "cdp.Page", text: str):
    """A real click on the check box of the option whose label starts with `text`, and a check that it is ticked."""
    page.evaluate(f"(() => {{ const l = [...document.querySelectorAll('#an-panel-stats label.st-choice')].find((x) => x.textContent.indexOf({json.dumps(text)}) === 0 && x.querySelector('input[type=checkbox]')); "
                  f"if (!l) throw new Error('no option called ' + {json.dumps(text)}); l.querySelector('input').id = 'st-test-option'; }})()")
    page.click("#st-test-option")
    require(page.evaluate("document.querySelector('#st-test-option').checked") is True, f"the option '{text}' is not ticked after the click")
    page.evaluate("document.querySelector('#st-test-option').removeAttribute('id')")


def pick_groups(page: "cdp.Page", assign: dict[str, str]):
    """Each walk goes to 'a', 'b' or '' (not used). The select is set and told about it (the list of ten is long: a script is the way to set ten of them)."""
    for rid, side in assign.items():
        page.evaluate(f"(() => {{ const s = document.querySelector('#an-panel-stats select[data-rid=\"{rid}\"]'); s.value = {json.dumps(side)}; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})()")


def pick_measures(page: "cdp.Page", names: list[str]):
    """Real mouse clicks on the check boxes of the measures; the others are off."""
    page.wait_for("document.querySelectorAll('#an-panel-stats .st-var input').length > 20", 20)
    for name in names:
        box = f'#an-panel-stats .st-var input[value="{name}"]'
        if not page.evaluate(f"document.querySelector({json.dumps(box)}).checked"):
            page.click(box)


def run_compare(page: "cdp.Page", n_cards: int):
    page.click("#an-panel-stats .st-primary")
    page.wait_for(f"document.querySelectorAll('#an-panel-stats .st-card').length === {n_cards} && !document.querySelector('#an-panel-stats .st-results').hidden", 120)


def groups_body(world: World, a: list[int], b: list[int], variables: list[str]) -> dict:
    """The body the tab sends: the walks of each group in the order of the library."""
    return {"design": "groups", "groups": [[r for i, r in enumerate(world.rids) if i in a], [r for i, r in enumerate(world.rids) if i in b]], "variables": variables, "stretch": None, "style": "csv"}


def walk_values(world: World, answer: dict, name: str) -> list:
    return next(v for v in answer["variables"] if v["variable"] == name)["values"]


def story_groups(edge, world: World, tmp: Path):
    """Two groups of walks, the person P01 twice in group A: intervals and effect sizes, no p-value, the warning; the numbers worked out again here."""
    page = viewer(edge, world, world.rids[0])
    variables = ["fixations_per_min", "blinks_per_min"]
    A, B = [0, 1], [2, 3]
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-walklist select').length === 10", 10)
        shape = cs.check_variables(world.get_json("api/stats/variables"))
        require(not shape, "; ".join(shape[:3]))
        todo = page.evaluate("document.querySelector('#an-panel-stats .st-todo').textContent")
        require("Choose at least one measure" in todo and "group A" in todo, f"before any choice the tab says: {todo!r}")
        pick_groups(page, {world.rids[i]: "a" for i in A} | {world.rids[i]: "b" for i in B})
        pick_measures(page, variables)
        require(page.evaluate("document.querySelector('#an-panel-stats .st-todo').hidden") is True, "the tab still says something is missing")
        counts = page.evaluate("document.querySelector('#an-panel-stats .st-counts').textContent")
        require(counts == "Group A: 2 walks. Group B: 2 walks.", f"counts: {counts!r}")
        mark = len(world.srv.requests)
        run_compare(page, 2)
        posts = [(m, p) for m, p in world.srv.requests[mark:] if p.startswith("/api/stats/compare")]
        require(posts == [("POST", "/api/stats/compare")], f"the tab sent {posts}")
        cards = page.evaluate(CARDS)
        answer = world.post_json("api/stats/compare", groups_body(world, A, B, variables))
        problems = cs.check_compare(answer, "groups", n_walks=4, n_variables=2) + cs.check_no_identifiers(json.dumps(answer), rids=world.rids, secrets=world.identifiers, where="the comparison")
        require(not problems, "; ".join(problems[:3]))
        require(answer["p_values"]["on"] is False, f"p-values are on: {answer['p_values']}")
        for card, var in zip(cards, answer["variables"]):
            require(card["id"] == var["variable"], f"the cards are in the order {[c['id'] for c in cards]}")
            c = var["comparison"]
            # no p-value anywhere: not in the answer, not on the card
            require(c["tier"] == "size_only" and c["p"] is None and c["p_text"] is None and c["p_adjusted"] is None, f"{var['variable']}: the answer holds {c['tier']}, p {c['p']}")
            require(card["tier"] == "size_only", f"{card['id']}: the card is of the tier {card['tier']!r}")
            labels = [r[0] for r in card["rows"]]
            require(labels == ["Difference, A minus B", "95 % interval of the difference", "Effect size (Hedges' g)", "Interval of the effect size"], f"{card['id']}: rows {labels}")
            require("p (exploratory)" not in card["text"] and "Holm" not in card["text"] and "Smallest p-value possible" not in card["text"], f"{card['id']}: a p-value is on the card")
            # the numbers worked out again from the walks' own values
            values = walk_values(world, answer, var["variable"])
            require(all(isinstance(v, float) for v in values) and len(values) == 4, f"values {values}")
            a, b = values[:2], values[2:]
            want = two_groups(a, b)
            rows = dict(card["rows"])
            require(shows(first_number(rows["Difference, A minus B"]), want["diff"]), f"{card['id']}: difference {rows['Difference, A minus B']!r}, expected {want['diff']:.4f}")
            require(interval_shows(rows["95 % interval of the difference"], want["lo"], want["hi"]), f"{card['id']}: interval {rows['95 % interval of the difference']!r}, expected {want['lo']:.3f} to {want['hi']:.3f}")
            g_label = "Effect size (Hedges' g)"
            require(shows(rows[g_label], want["g"], 2), f"{card['id']}: g {rows[g_label]!r}, expected {want['g']:.4f}")
            lo, hi = (float(x) for x in re.fullmatch(r"(-?[\d.]+) to (-?[\d.]+)", rows["Interval of the effect size"]).groups())
            require(lo < want["g"] < hi, f"{card['id']}: the interval of the effect size {lo} to {hi} does not hold g = {want['g']:.3f}")
            g_rows = card["groups"]
            for row, xs in zip(g_rows, (a, b)):
                n, m, s, med, lo_, hi_ = row[1:]
                require(n == "2" and shows(m, mean(xs)) and shows(s, sd(xs)) and shows(med, median(xs)) and shows(lo_, min(xs)) and shows(hi_, max(xs)), f"{card['id']}: {row}, expected mean {mean(xs):.3f} sd {sd(xs):.3f}")
            # the walk's value in the comparison is the walk's own number of the stats route
            for rid, v in zip([r for i, r in enumerate(world.rids) if i in A + B], values):
                own = {n["name"]: n["value"] for n in world.get_json(f"api/rec/{rid}/stats")["numbers"]}[var["variable"]]
                require(abs(own - v) <= 1e-9 * max(1.0, abs(own)), f"{var['variable']}: the walk's value is {v} in the comparison and {own} in its own table")
        # the warnings of the answer are the warnings on the page, word for word, and one of them is the repeated participant code
        shown = page.evaluate("[...document.querySelectorAll('#an-panel-stats .st-warnings li')].map((l) => l.textContent)")
        require([w["text"] for w in answer["warnings"]] == shown, f"the warnings on the page {shown} are not those of the answer {[w['text'] for w in answer['warnings']]}")
        require([w["code"] for w in answer["warnings"]] == ["repeated_participant"] and "P01" in shown[0] and "group A" in shown[0], f"warnings: {answer['warnings']}")
        # the standing sentences
        statements = page.evaluate("[...document.querySelectorAll('#an-panel-stats .st-method li')].map((l) => l.textContent)")
        sentence = [s for s in statements if s == STATUS_SENTENCE]
        require(answer["intervals"]["cross_checked"] is False and sentence, f"the tab does not say that the intervals are not cross-checked against R: {statements}")
        require(any("vary equally" in s for s in statements) and any("Every walk counts once" in s for s in statements), f"statements: {statements}")
        wording = tab_wording(page, "groups")
        # the result is shown in the drawer of 393 px: it does not run over the side (the layout story judges the rest)
        wide = page.evaluate("(() => { const b = document.querySelector('#analysis .an-body'); return [b.scrollWidth, b.clientWidth]; })()")
        require(wide[0] <= wide[1] + 1, f"the tab is wider than the drawer: {wide}")
        if world.shots:
            page.screenshot(str(world.shots / "stats_groups_light.png"))
        # change the groups: a result that no longer fits the choices is marked, and P01 in both groups is warned about
        pick_groups(page, {world.rids[1]: "b", world.rids[3]: "a"})
        stale = page.evaluate("[document.querySelector('#an-panel-stats .st-results').dataset.stale, document.querySelector('#an-panel-stats .st-status').textContent]")
        require(stale[0] == "true" and "changed your choices" in stale[1], f"after a change of the groups: {stale}")
        run_compare(page, 2)
        answer2 = world.post_json("api/stats/compare", groups_body(world, [0, 3], [1, 2], variables))
        shown2 = page.evaluate("[...document.querySelectorAll('#an-panel-stats .st-warnings li')].map((l) => l.textContent)")
        require([w["code"] for w in answer2["warnings"]] == ["participant_in_both_groups"], f"the answer warns {answer2['warnings']}")
        require([w["text"] for w in answer2["warnings"]] == shown2, f"the warnings on the page {shown2}")
        require(page.evaluate("document.querySelector('#an-panel-stats .st-results').dataset.stale") is None, "the result is still marked as old")
        no_incidents(page)
        return f"2 v 2 walks, 2 measures: size_only, no p anywhere, interval, g and group tables equal to the numbers worked out here; {wording}; warnings: repeated_participant then participant_in_both_groups"
    finally:
        page.close()


def story_only_chosen(edge, world: World, tmp: Path):
    """The files for all walks can hold only the walks of the comparison, each with its group."""
    page = viewer(edge, world, world.rids[0])
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-walklist select').length === 10", 10)
        pick_groups(page, {world.rids[0]: "a", world.rids[1]: "a", world.rids[2]: "b", world.rids[3]: "b"})
        click_option(page, "Only the walks chosen in the comparison")
        page.click("#an-panel-stats .st-actions button", "Open all recordings first")
        page.wait_for("[...document.querySelectorAll('#an-panel-stats button[data-scope=all]')].every((b) => !b.disabled)", 90)
        data = download(page, save_dir(tmp), "#an-panel-stats button[data-scope=all][data-file=tidy_long]", "gazewake_tidy_long.csv")
        a, b = ",".join(world.rids[0:2]), ",".join(world.rids[2:4])
        require(data == world.get(f"api/stats/tidy_long.csv?style=csv&a={a}&b={b}"), "the file is not what the server writes for these groups")
        rows = list(csv.DictReader(io.StringIO(data[3:].decode("utf-8"), newline="")))
        by_label: dict[str, set] = {}
        for r in rows:
            by_label.setdefault(r["walk_label"], set()).add(r["group"])
        want = {LABELS[0]: {"A"}, LABELS[1]: {"A"}, LABELS[2]: {"B"}, LABELS[3]: {"B"}}
        require(by_label == want, f"walks and groups in the file: {by_label}, expected {want}")
        no_incidents(page)
        return "the long file holds exactly the 4 walks of the comparison, two in group A and two in group B"
    finally:
        page.close()


def story_pairs(edge, world: World):
    """Pairs of walks: the interval of the differences with t for one degree of freedom, the effect size for pairs."""
    page = viewer(edge, world, world.rids[0])
    pairs = [(2, 3), (4, 5)]
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.click("#an-panel-stats input[type=radio][value=paired]")
        page.click("#an-panel-stats button", "Add a pair")
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-pair').length === 2", 5)
        for i, (x, y) in enumerate(pairs):
            for side, k in (("a", x), ("b", y)):
                page.evaluate(f"(() => {{ const s = document.querySelector('#an-panel-stats select[data-pair=\"{i}\"][data-side=\"{side}\"]'); s.value = {json.dumps(world.rids[k])}; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})()")
        pick_measures(page, ["blinks_per_min"])
        run_compare(page, 1)
        body = {"design": "paired", "pairs": [[world.rids[x], world.rids[y]] for x, y in pairs], "variables": ["blinks_per_min"], "stretch": None, "style": "csv"}
        answer = world.post_json("api/stats/compare", body)
        problems = cs.check_compare(answer, "paired", n_walks=4, n_variables=1)
        require(not problems, "; ".join(problems[:3]))
        var = answer["variables"][0]
        values = var["values"]
        require(len(values) == 4, f"values {values}")
        a, b = values[0::2], values[1::2]                                 # the order of the answer: pair 1 A, pair 1 B, pair 2 A, pair 2 B
        want = paired(a, b)
        card = page.evaluate(CARDS)[0]
        require(card["tier"] == "size_only" and var["comparison"]["p"] is None, f"tier {card['tier']}")
        rows = dict(card["rows"])
        require(shows(first_number(rows["Difference, A minus B"]), want["diff"]), f"difference {rows['Difference, A minus B']!r}, expected {want['diff']:.4f}")
        require(interval_shows(rows["95 % interval of the difference"], want["lo"], want["hi"]), f"interval {rows['95 % interval of the difference']!r}, expected {want['lo']:.3f} to {want['hi']:.3f} (t = 12.706 for one degree of freedom)")
        label = next(k for k in rows if k.startswith("Effect size for pairs"))
        require(shows(rows[label], want["dz"], 2) or label.endswith("(d)"), f"{label}: {rows[label]!r}, expected {want['dz']:.3f}")
        require(card["groups"][0][0].startswith("A ") and card["groups"][0][1] == "2", f"group rows {card['groups']}")
        no_incidents(page)
        return f"2 pairs: interval {want['lo']:.2f} to {want['hi']:.2f} of the differences (t for 1 df), {label.lower()} {rows[label]}"
    finally:
        page.close()


def story_p_on(edge, world: World):
    """For this run only the limit of the p-values is raised to 0.01 (the recommended value): five walks against five give a floor of 2/252 = 0.00794. The p and the Holm p
    shown are the ones worked out here by listing every split of the ten walks."""
    original = stats.P_FLOOR_MAX
    stats.P_FLOOR_MAX = 0.01
    page = None
    try:
        page = viewer(edge, world, world.rids[0])
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-walklist select').length === 10", 10)
        A, B = [0, 1, 2, 3, 4], [5, 6, 7, 8, 9]
        variables = ["fixations_per_min", "blinks_per_min"]
        pick_groups(page, {world.rids[i]: "a" for i in A} | {world.rids[i]: "b" for i in B})
        pick_measures(page, variables)
        run_compare(page, 2)
        answer = world.post_json("api/stats/compare", groups_body(world, A, B, variables))
        require(answer["p_values"]["on"] is True and answer["p_values"]["floor_max"] == 0.01, f"p_values {answer['p_values']}")
        cards = page.evaluate(CARDS)
        ps, shown_p = [], []
        for card, var in zip(cards, answer["variables"]):
            values = var["values"]
            p, floor = exact_p(values[:5], values[5:])
            ps.append(p)
            require(card["tier"] == "exploratory_p", f"{card['id']}: tier {card['tier']!r}")
            rows = dict(card["rows"])
            require("p (exploratory)" in rows, f"{card['id']}: no p on the card: {list(rows)}")
            require(p_shows(rows["p (exploratory)"], p), f"{card['id']}: the card shows p {rows['p (exploratory)']!r}, listing the 252 splits gives {float(p):.5f} ({p})")
            require(p_shows(rows["Smallest p-value possible with these walks"], floor) and floor == Fraction(2, 252), f"floor {rows['Smallest p-value possible with these walks']!r}")
            require(float(rows["p (exploratory)"]) >= float(rows["Smallest p-value possible with these walks"]), f"{card['id']}: the p shown is below the floor shown")
            require(var["comparison"]["p_exact"] == [p.numerator, p.denominator] or Fraction(*var["comparison"]["p_exact"]) == p, f"p_exact {var['comparison']['p_exact']}")
            shown_p.append(rows["p (exploratory)"])
        adjusted = holm(ps)
        for card, adj in zip(cards, adjusted):
            rows = dict(card["rows"])
            label = "p adjusted for the measures compared together (Holm)"
            require(label in rows and p_shows(rows[label], adj), f"{card['id']}: adjusted p {rows.get(label)!r}, expected {float(adj):.5f}")
            require(float(rows[label]) >= float(rows["p (exploratory)"]), "the adjusted p is below the p")
        require(answer["holm"]["adjusted"] is True and answer["holm"]["family_size"] == 2, f"holm {answer['holm']}")
        wording = tab_wording(page, "p on")
        no_incidents(page)
        return f"p (exploratory) {shown_p} equal to the listing of 252 splits, Holm {[round(float(x), 4) for x in adjusted]}, floor 0.00794; {wording}"
    finally:
        stats.P_FLOOR_MAX = original
        if page:
            page.close()


def story_labels(edge, world: World):
    """The marks of one label as the stretch of each walk: the labels are looked up on request (api/stats/labels), a measure that cannot be built from several marks is off,
    and each walk's number is the one worked out here from the numbers of its marks' own windows (total count over total minutes)."""
    page = viewer(edge, world, world.rids[0])
    variables = ["fixations_per_min", "blink_count"]
    A, B = [0, 1], [2, 3]
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-walklist select').length === 10", 10)
        mark = len(world.srv.requests)
        page.click("#an-panel-stats input[type=radio][value=label]")
        require(not [p for p in world.seen_since(mark) if "/api/stats/labels" in p], "the labels were looked up before the button was pressed")
        page.click("#an-panel-stats .st-labelrow button", "Look up the labels of your marks")
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-labelrow select option').length > 1", 60)
        options = page.evaluate("[...document.querySelectorAll('#an-panel-stats .st-labelrow select option')].map((o) => [o.value, o.textContent])")
        shape = cs.check_labels(world.get_json("api/stats/labels"))
        require(not shape, "; ".join(shape[:3]))
        want = {"park": "park (4 walks, 5 marks)", "shade": "shade (2 walks, 2 marks)", "=1+1 crossing": "=1+1 crossing (1 walk, 1 mark)"}
        require({v: x for v, x in options if v} == want, f"the labels in the list: {options}")
        page.evaluate("(() => { const s = document.querySelector('#an-panel-stats .st-labelrow select'); s.value = 'park'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
        pick_groups(page, {world.rids[i]: "a" for i in A} | {world.rids[i]: "b" for i in B})
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-var input').length > 20", 20)
        off = page.evaluate("(() => { const i = document.querySelector('#an-panel-stats .st-var input[value=\"fixation_median_ms\"]'); return [i.disabled, i.parentElement.textContent]; })()")
        require(off[0] is True and "not compared here" in off[1], f"a measure that cannot be pooled is off: {off}")
        pick_measures(page, variables)
        run_compare(page, 2)
        body = groups_body(world, A, B, variables)
        body["stretch"] = {"label": "park"}
        answer = world.post_json("api/stats/compare", body)
        problems = cs.check_compare(answer, "groups", n_walks=4, n_variables=2)
        require(not problems, "; ".join(problems[:3]))
        require(answer["stretch"] == {"kind": "label", "label": "park"}, f"stretch {answer['stretch']}")
        # each walk's number from its own marks, worked out here from the windows of the marks (walk 0: 20-30 s and 35-40 s; walk 1: 30-40 s; walk 2: 10-20 s; walk 3: 50-60 s)
        windows = {0: [(20000, 30000), (35000, 40000)], 1: [(30000, 40000)], 2: [(10000, 20000)], 3: [(50000, 60000)]}
        for var in answer["variables"]:
            mine = []
            for index in A + B:
                counts, minutes = 0.0, 0.0
                for t0, t1 in windows[index]:
                    s = world.get_json(f"api/rec/{world.rids[index]}/stats?t0={t0}&t1={t1}")
                    numbers = {n["name"]: n["value"] for n in s["numbers"]}
                    counts += numbers["fixation_count"] if var["variable"] == "fixations_per_min" else numbers["blink_count"]
                    minutes += s["window"]["duration_s"] / 60
                mine.append(counts / minutes if var["variable"] == "fixations_per_min" else counts)
            for got, expected in zip(var["values"], mine):
                require(abs(got - expected) <= 1e-9 * max(1.0, abs(expected)), f"{var['variable']}: the walk's number is {got} in the comparison and {expected} worked out from its marks")
        # the page shows the same: the group means of the first measure (total count over total minutes per walk, then the mean of the walks)
        cards = page.evaluate(CARDS)
        statements = page.evaluate("[...document.querySelectorAll('#an-panel-stats .st-method li')].map((l) => l.textContent)")
        require('Each walk gives its number from its marks with the label "park".' in statements, f"statements: {statements}")
        for card, var in zip(cards, answer["variables"]):
            a, b = var["values"][:2], var["values"][2:]
            require(card["id"] == var["variable"] and card["tier"] == "size_only", f"{card['id']}: tier {card['tier']}")
            for row, xs in zip(card["groups"], (a, b)):
                require(shows(row[2], mean(xs)) and shows(row[5], min(xs)) and shows(row[6], max(xs)), f"{card['id']}: {row}, expected mean {mean(xs):.3f}, {min(xs):.3f} to {max(xs):.3f}")
        # the marks do not change what the walk's own number is: the same measure for the whole walk is not the same number
        whole = world.post_json("api/stats/compare", groups_body(world, A, B, ["fixations_per_min"]))
        require(whole["variables"][0]["values"] != answer["variables"][0]["values"], "the numbers from the marks equal those of the whole walk (they should not)")
        wording = tab_wording(page, "labels")
        no_incidents(page)
        return f"labels listed on request: {sorted(want)}; the numbers of 4 walks from their 'park' marks equal those worked out from the marks' windows (walk 0 has two marks, written 'park' and 'Park '); {wording}"
    finally:
        page.close()


def story_keys(edge, world: World, tmp: Path):
    """Real key presses: Space on a measure, Enter on Compare (the focus moves to the result), Space on a download button (a real download)."""
    page = viewer(edge, world, world.rids[0])
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-walklist select').length === 10", 10)
        pick_groups(page, {world.rids[0]: "a", world.rids[1]: "a", world.rids[2]: "b", world.rids[3]: "b"})
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-var input').length > 20", 20)
        box = '#an-panel-stats .st-var input[value="blinks_per_min"]'
        page.evaluate(f"document.querySelector({json.dumps(box)}).scrollIntoView({{block: 'center'}}); document.querySelector({json.dumps(box)}).focus()")
        page.key(" ", code="Space")
        require(page.evaluate(f"document.querySelector({json.dumps(box)}).checked") is True, "Space did not tick the measure")
        page.key(" ", code="Space")
        require(page.evaluate(f"document.querySelector({json.dumps(box)}).checked") is False, "a second Space did not untick the measure")
        page.key(" ", code="Space")
        page.evaluate("document.querySelector('#an-panel-stats .st-primary').scrollIntoView({block: 'center'}); document.querySelector('#an-panel-stats .st-primary').focus()")
        page.key("Enter")
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-card').length === 1", 120)
        focused = page.evaluate("(() => { const e = document.activeElement; return e.tagName + '.' + e.className; })()")
        require(focused.startswith("H4"), f"after Enter on Compare the focus is on {focused!r}, not on the heading of the result")
        # Space on a download button
        folder = save_dir(tmp)
        page.allow_downloads(str(folder))
        page.evaluate("(() => { const b = document.querySelector('#an-panel-stats button[data-scope=walk][data-file=codebook]'); b.scrollIntoView({block: 'center'}); b.focus(); })()")
        page.key(" ", code="Space")
        target = folder / "gazewake_one_walk_codebook.csv"
        for _ in range(100):
            if target.exists() and target.stat().st_size > 0:
                break
            time.sleep(0.1)
        require(target.exists(), "Space on the codebook button saved no file")
        no_incidents(page)
        return "Space ticks and unticks a measure, Enter on Compare shows the result and moves the focus to its heading, Space on a download button saves the file"
    finally:
        page.close()


def story_lazy(edge, world: World):
    """With the feature, nothing of the tab is requested while another tab is open."""
    page = viewer(edge, world, world.rids[0], prefs={"analysis": {"open": True, "tab": "metrics"}})
    try:
        page.wait_for("document.querySelector('#an-tab-metrics') && document.querySelector('#an-tab-metrics').getAttribute('aria-selected') === 'true'", 20)
        page.wait_for(METRICS_TABLE, 30)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
        require("stats" in tabs, f"the tabs are {tabs}")
        seen = requests_seen(page)
        mine = [u for u in seen if re.search(r"statistics\.(js|css)|/api/stats|/rec/[0-9a-f]{16}/stats", u)]
        require(not mine, f"while the Metrics tab is open the page asked for {mine}")
        require(any("/metrics" in u for u in seen), "the Metrics tab asked for nothing (the control)")
        no_incidents(page)
        return f"{len(seen)} requests while the Metrics tab was open, none for the Statistics tab"
    finally:
        page.close()


def story_feature_missing(edge, world: World):
    """The session of the server without the feature 'stats': no tab, no request, and a drawer saved on that tab opens another tab."""
    control = viewer(edge, world, world.rids[0], prefs={"analysis": {"open": True, "tab": "stats"}})
    try:
        control.wait_for("document.querySelector('#an-tab-stats') && document.querySelector('#an-tab-stats').getAttribute('aria-selected') === 'true'", 20)
        control.wait_for(STATS_TABLE, 30)
    finally:
        control.close()
    routes.FEATURES.discard("stats")
    page = None
    try:
        session = world.get_json(f"api/rec/{world.rids[0]}/session")
        require("stats" not in session["features"], f"the session still lists {session['features']}")
        require("GET" in routes.methods_for("api/stats/variables"), "premise: the routes are still registered (only the session is changed)")
        page = viewer(edge, world, world.rids[0], prefs={"analysis": {"open": True, "tab": "stats"}})
        page.wait_for("document.querySelectorAll('#analysis .an-tab').length > 0", 20)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
        require(tabs == [t for t in TABS if t != "stats"], f"the tabs without the feature are {tabs}")
        selected = page.evaluate("(document.querySelector('#analysis .an-tab[aria-selected=true]') || {}).id")
        require(selected and selected != "an-tab-stats", f"the drawer saved on the Statistics tab opened {selected!r}")
        require(page.evaluate("document.querySelector('#an-panel-stats')") is None or page.evaluate("document.querySelector('#an-panel-stats').hidden") is True, "a panel of the Statistics tab is shown")
        for tab in tabs:
            page.click(f"#an-tab-{tab}")
            time.sleep(0.25)
        seen = requests_seen(page)
        mine = [u for u in seen if re.search(r"statistics\.(js|css)|/api/stats|/rec/[0-9a-f]{16}/stats", u)]
        require(not mine, f"without the feature the page asked for {mine}")
        no_incidents(page)
        return f"tabs {tabs}; the saved Statistics tab fell back to {selected.replace('an-tab-', '')}; {len(seen)} requests, none for the tab"
    finally:
        routes.FEATURES.add("stats")
        if page:
            page.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# skin conductance and beat intervals (statistics_physio.js): dormant until a walk has a suitable signals file. BUILT ON MADE-UP FILES: no real skin conductance file or file of
# beat intervals has been seen.
# ---------------------------------------------------------------------------------------------------------------------------------
PHYSIO_ONSETS = [(12.0, 0.3), (36.0, 0.15), (60.0, 0.5)]            # the truth of "Skin conductance [uS]" in eda.csv: (onset in seconds, amplitude in uS)
PHYSIO_RAW_ONSETS = [(20.0, 0.2), (48.0, 0.4)]                       # the truth of "EDA raw" (no unit written)
PH_READY = "(() => { const r = document.querySelector('#an-panel-stats .st-root'); const w = document.querySelector('#an-panel-stats .mt-window'); return !!r && !r.classList.contains('is-busy') && !!w && w.textContent.trim().length > 0; })()"
PH_SECTION = "(() => { const s = document.querySelector('#an-panel-stats .st-physio'); return !!s && !s.hidden; })()"
PH_ABSENT = "(() => { const s = document.querySelector('#an-panel-stats .st-physio'); return !s || s.hidden; })()"
PH_OPTIONS = "[...document.querySelectorAll('#an-panel-stats .st-physio-signal option')].map((o) => ({ value: o.value, text: o.textContent }))"
PH_PICK = "(() => { const s = document.querySelector('#an-panel-stats .st-physio-signal'); s.value = %s; s.dispatchEvent(new Event('change', { bubbles: true })); return s.value; })()"
PH_ROWS = """(() => { const t = document.querySelector('#an-panel-stats .st-physio-result table[aria-label=%s]'); return t ? [...t.querySelectorAll('tbody tr')].map((tr) => [tr.querySelector('th').textContent.trim(), tr.querySelector('td').textContent.trim()]) : null; })()"""
PH_NOTES = "[...document.querySelectorAll('#an-panel-stats .st-physio-result .mt-notes li')].map((li) => li.textContent)"
PH_EVENTS = "[...document.querySelectorAll('#an-panel-stats .st-physio-result table[aria-label=\"Single responses\"] tbody tr')].map((tr) => [...tr.children].map((td) => td.textContent.trim()))"
PH_ERROR = "(() => { const e = document.querySelector('#an-panel-stats .st-physio .mt-error'); return e && !e.hidden ? e.textContent.trim() : null; })()"
PH_LEFT = "[...document.querySelectorAll('#an-panel-stats .st-physio-left li')].map((li) => li.textContent)"
PH_STATE = "(() => ({ confirm: !document.querySelector('#an-panel-stats .st-physio-confirm').closest('label').hidden, settings: !document.querySelector('#an-panel-stats .st-physio-settings').hidden }))()"


def bateman(t: float, amp: float, tau1: float = 1.0, tau2: float = 4.0) -> float:
    if t < 0:
        return 0.0
    top = math.log(tau2 / tau1) * tau1 * tau2 / (tau2 - tau1)
    scale = math.exp(-top / tau2) - math.exp(-top / tau1)
    return amp * (math.exp(-t / tau2) - math.exp(-t / tau1)) / scale


class PhysioWorld:
    """A small world of its own: two made-up recordings in the study layout. P01 has a folder `signals` with four made-up files (skin conductance at 4 per second, with a second column
    that has no unit; skin conductance at 1 per second; beat intervals of 800 and 850 ms; a heart rate); P02 has none. The server is the real one."""

    def __init__(self, work: Path):
        import random
        data, pts = synthetic.test_clip()
        self.seconds = round(pts[-1] / 1000 + 1)
        base = work / "physio" / "SampleWalks"
        folders = [base / "270720" / "P01" / "eyetracker", base / "270721" / "P02" / "eyetracker"]
        for f in folders:
            f.mkdir(parents=True)
        self.exports = [synthetic.build_export_zip(f / "export.zip", seconds=self.seconds, deflate=False, blink_cells="keep", seed=20 + i, video_bytes=data) for i, f in enumerate(folders)]
        start = self.exports[0]["start_ns"]
        sig = folders[0] / "signals"
        sig.mkdir()
        rnd = random.Random(7)
        ns = lambda t: start + round(t * 1e9)                                                  # noqa: E731
        t4 = [k / 4 for k in range(int(self.seconds * 4))]
        rows = [f"{ns(t)},{2.0 + 0.002 * t + sum(bateman(t - o, a) for o, a in PHYSIO_ONSETS) + rnd.gauss(0, 0.01):.6f},"
                f"{3.0 + sum(bateman(t - o, a) for o, a in PHYSIO_RAW_ONSETS) + rnd.gauss(0, 0.005):.6f}" for t in t4]
        (sig / "eda.csv").write_text("\n".join(["timestamp_ns,Skin conductance [uS],EDA raw"] + rows) + "\n", encoding="utf-8")
        t1 = [float(k) for k in range(self.seconds)]
        self.slow = [round(2.5 + 0.01 * (k % 9), 6) for k in range(len(t1))]
        (sig / "slow.csv").write_text("\n".join(["timestamp_ns,Skin conductance [uS]"] + [f"{ns(t)},{v}" for t, v in zip(t1, self.slow)]) + "\n", encoding="utf-8")
        beat, t, lines = 0, 0.0, ["timestamp_ns,IBI [ms]"]
        while True:
            iv = (800, 850)[beat % 2]
            t += iv / 1000.0
            if t >= self.seconds:
                break
            lines.append(f"{ns(t)},{iv}")
            beat += 1
        self.beats = beat
        (sig / "beats.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (sig / "heart.csv").write_text("\n".join(["timestamp_ns,Heart rate [bpm]"] + [f"{ns(t)},{70 + int(t) % 7}" for t in t1]) + "\n", encoding="utf-8")
        self.entries = list(library.scan(str(base)))
        require(len(self.entries) == 2 and len(self.entries[0].signals) == 4 and not self.entries[1].signals, "the signals folder was not found next to the zip of P01")
        self.rids = [e.rid for e in self.entries]
        notes = work / "physio" / "annotations"
        notes.mkdir()
        self.srv = with_request_log(server.GazeWakeServer(self.entries, selftest=True, annotations_dir=str(notes)))
        self.srv.start_in_thread()
        self.url = self.srv.url
        self.identifiers = [str(s) for e in self.exports for s in e.get("secrets", ())]

    def get_json(self, rel: str):
        with urllib.request.urlopen(self.url + rel, timeout=300) as r:
            return json.loads(r.read())

    def seen(self, pattern: str) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.srv.requests if re.search(pattern, p)]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def physio_open(edge, pw: "PhysioWorld", index: int):
    page = viewer(edge, pw, pw.rids[index], prefs={"analysis": {"open": True, "tab": "stats"}})
    page.wait_for("document.querySelector('#an-tab-stats') && document.querySelector('#an-tab-stats').getAttribute('aria-selected') === 'true'", 20)
    page.wait_for(PH_READY, 30)                                                     # (a walk without signals has no table to wait for: its numbers are only the window line)
    return page


def physio_work(page: "cdp.Page", pw: "PhysioWorld", pattern: str, wait: float = 20):
    """A real click on 'Work out'; waits until the server has seen a new question that matches `pattern` and the page has finished with it (the button is on again)."""
    before = len(pw.seen(pattern))
    page.click("#an-panel-stats .st-physio-work")
    deadline = time.time() + wait
    while len(pw.seen(pattern)) <= before:
        require(time.time() < deadline, f"the server saw no new question matching {pattern}")
        time.sleep(0.05)
    page.wait_for("document.querySelector('#an-panel-stats .st-physio-work').getAttribute('aria-disabled') !== 'true'", wait)
    time.sleep(0.15)


def story_physio(edge, tmp: Path):
    """The physiology section on the real program: dormant without a suitable signals file; with one, the questions, the numbers, the unit flow, and nothing written."""
    pw = PhysioWorld(tmp)
    try:
        # 1. dormant: the walk without a signals folder
        page = physio_open(edge, pw, 1)
        try:
            seen = requests_seen(page)
            require(not [u for u in seen if re.search(r"/physio/|statistics_physio", u)], f"the dormant walk asked for {[u for u in seen if 'physio' in u]}")
            require(page.evaluate(PH_ABSENT), "the dormant walk shows the section")
            require(not pw.seen(r"/physio/"), f"the server saw {pw.seen(r'/physio/')}")
            no_incidents(page)
        finally:
            page.close()
        # 2. the walk with the files
        page = physio_open(edge, pw, 0)
        try:
            page.wait_for(PH_SECTION, 20)
            mine = [p for _, p in pw.seen(r"/physio/")]
            require(len(mine) == 1 and mine[0].endswith("/physio/candidates"), f"the first questions were {mine}")
            options = page.evaluate(PH_OPTIONS)
            ids = [o["value"] for o in options]
            want = ["sig_eda_skin_conductance", "sig_eda_eda_raw", "sig_slow_skin_conductance", "sig_beats_ibi"]
            require(ids == want, f"the signals offered are {ids}")
            require(any("looks like a heart rate" in t for t in page.evaluate(PH_LEFT)), "the reason for the heart rate is not the server's sentence")
            require(not page.evaluate(PH_STATE)["confirm"] and page.evaluate(PH_STATE)["settings"], f"state of the controls {page.evaluate(PH_STATE)}")

            # 3. skin conductance at 4 per second, a known unit: the responses at the known onsets
            physio_work(page, pw, r"/physio/eda\?track=sig_eda_skin_conductance")
            asked = [p for _, p in pw.seen(r"/physio/eda\?")][-1]                      # (before this check asks the server by itself)
            require(re.search(r"track=sig_eda_skin_conductance(&t0=[0-9.]+&t1=[0-9.]+)?&thr=0.05&maxrise=5$", asked), f"the question was {asked}")
            level = page.evaluate(PH_ROWS % json.dumps("Level of the signal in the stretch"))
            responses = dict(page.evaluate(PH_ROWS % json.dumps("Responses")) or [])
            require(level and responses, f"no tables: {level} {responses}")
            server_answer = pw.get_json(f"api/rec/{pw.rids[0]}/physio/eda?track=sig_eda_skin_conductance")
            events = server_answer["responses"]["events"]
            used = set()
            for onset, amp in PHYSIO_ONSETS:                                           # the truth of the generator, not the code's own numbers
                hit = next((i for i, e in enumerate(events) if i not in used and abs(e["onset_s"] - onset) <= 1.5 and abs(e["amplitude"] - amp) <= 0.25 * amp), None)
                require(hit is not None, f"the response at {onset} s ({amp} uS) was not found: {[(round(e['onset_s'], 1), round(e['amplitude'], 3)) for e in events]}")
                used.add(hit)
            require(len(events) == len(PHYSIO_ONSETS), f"{len(events)} responses were found for {len(PHYSIO_ONSETS)} made")
            require(responses["Responses found (at least)"] == str(len(PHYSIO_ONSETS)), f"the page says {responses['Responses found (at least)']}")
            shown_max = float(responses["Amplitude, largest"].split()[0])
            require(abs(shown_max - round(max(e["amplitude"] for e in events), 2)) < 1e-9, f"the largest amplitude shows as {shown_max}")
            rows = page.evaluate(PH_EVENTS)
            require(len(rows) == 3 and all(re.fullmatch(r"\d\d:\d\d:\d\d", r[0]) for r in rows), f"the single responses are {rows}")
            notes = " ".join(page.evaluate(PH_NOTES))
            for piece in ("lower bound", "cool down", "Alignment shift of Imported file \"eda\"", "has not yet seen a real"):
                require(piece in notes, f"the notes do not hold '{piece}': {notes[:300]}")
            tab_wording(page, "the physiology section with skin conductance")

            # 4. a unit that is not written: refused until the box is ticked (the page asks, the server refuses with 412)
            page.evaluate(PH_PICK % json.dumps("sig_eda_eda_raw"))
            require(page.evaluate(PH_STATE)["confirm"], "no box for a signal without a unit")
            physio_work(page, pw, r"/physio/eda\?track=sig_eda_eda_raw")
            error = page.evaluate(PH_ERROR)
            require(error and "microsiemens" in error and "Tick the box" in error, f"the refusal is shown as {error!r}")
            require("assume" not in [p for _, p in pw.seen(r"/physio/eda\?")][-1], "a confirmation was sent without the box")
            page.click("#an-panel-stats .st-physio-confirm")
            physio_work(page, pw, r"/physio/eda\?track=sig_eda_eda_raw(&t0=[0-9.]+&t1=[0-9.]+)?&thr=0.05&maxrise=5&assume=uS")
            require(page.evaluate(PH_ERROR) is None, f"an error after the box was ticked: {page.evaluate(PH_ERROR)}")
            raw_count = dict(page.evaluate(PH_ROWS % json.dumps("Responses")) or [])["Responses found (at least)"]
            require(raw_count == str(len(PHYSIO_RAW_ONSETS)), f"the page says {raw_count} responses for the file without a unit")
            require(any("You said that this signal is in microsiemens" in t for t in page.evaluate(PH_NOTES)), "the note about the confirmation is missing")

            # 5. one value per second: the level only, with the server's reason
            page.evaluate(PH_PICK % json.dumps("sig_slow_skin_conductance"))
            physio_work(page, pw, r"/physio/eda\?track=sig_slow_skin_conductance")
            require(page.evaluate(PH_ROWS % json.dumps("Responses")) is None, "a table of responses for a signal with one value per second")
            level = dict(page.evaluate(PH_ROWS % json.dumps("Level of the signal in the stretch")))
            inside = [v for k, v in enumerate(pw.slow) if k <= pw.exports[0]["duration_ns"] / 1e9]           # one value per second from 0 s: those inside the recording
            require(level["Values"] == str(len(inside)), f"the level is based on {level['Values']} values, {len(inside)} lie inside the recording")
            mean = sum(inside) / len(inside)
            require(abs(float(level["Mean"].split()[0]) - round(mean, 2)) < 1e-9, f"the mean shows as {level['Mean']}, worked out here: {mean}")
            require(any("fewer than 2 values per second" in t for t in page.evaluate(PH_NOTES)), "the reason for no responses is missing")

            # 6. beat intervals of 800 and 850 ms: RMSSD 50 and pNN50 0 (50 is not above 50)
            page.evaluate(PH_PICK % json.dumps("sig_beats_ibi"))
            require(not page.evaluate(PH_STATE)["settings"], "settings for skin conductance are shown for beats")
            physio_work(page, pw, r"/physio/ibi\?track=sig_beats_ibi")
            ibi = dict(page.evaluate(PH_ROWS % json.dumps("Beat intervals in the stretch")))
            require(ibi["RMSSD"] == "50 ms" and ibi["pNN50"] == "0 %", f"the measures are {ibi}")
            mean_nn = (math.ceil(pw.beats / 2) * 800 + (pw.beats // 2) * 850) / pw.beats
            require(abs(float(ibi["Mean interval"].split()[0]) - mean_nn) < 0.51, f"mean interval {ibi['Mean interval']} for {mean_nn}")
            tab_wording(page, "the physiology section with beat intervals")
            clipped = page.evaluate("[...document.querySelectorAll('#an-panel-stats .st-physio td, #an-panel-stats .st-physio th, #an-panel-stats .st-physio li')].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.textContent.trim().slice(0, 40))")
            require(not clipped, f"text is cut off in the section: {clipped}")                # (this world has no route, so the map targets of selftest/layout.js do not apply here)
            body = page.evaluate("(() => { const b = document.querySelector('#analysis .an-body'); const s = document.querySelector('#an-panel-stats .st-physio'); return {sw: b.scrollWidth, cw: b.clientWidth, ss: s.scrollWidth, sc: s.clientWidth}; })()")
            require(body["sw"] <= body["cw"] + 1 and body["ss"] <= body["sc"] + 1, f"the section is wider than the drawer: {body}")
            if os.environ.get("GAZEWAKE_PHYSIO_SHOT"):                                  # (a look for the developer: GAZEWAKE_PHYSIO_SHOT=<file.png>)
                page.evaluate("document.querySelector('#an-panel-stats .st-physio').scrollIntoView({block: 'start'})")
                time.sleep(0.3)
                page.screenshot(os.environ["GAZEWAKE_PHYSIO_SHOT"])

            # 7. only questions: nothing was written, no shift was changed, the page stayed quiet
            writes = [(m, p) for m, p in pw.srv.requests if m in ("PUT", "POST")]
            require(not writes, f"the page wrote: {writes}")
            require(pw.get_json(f"api/rec/{pw.rids[0]}/alignment")["offsets_s"] == {}, "a shift was saved")
            text = json.dumps(pw.get_json(f"api/rec/{pw.rids[0]}/physio/candidates")) + json.dumps(server_answer)
            leaked = [s for s in pw.identifiers if s and s in text] + [r for r in pw.rids if r in text]
            require(not leaked, f"identifiers in the answers: {leaked}")
            no_incidents(page)
        finally:
            page.close()
        # 8. the server without the feature: the page does not even load the file of the section
        routes.FEATURES.discard("physio")
        page = None
        try:
            mark = len(pw.srv.requests)
            page = physio_open(edge, pw, 0)
            seen = requests_seen(page)
            require(not [u for u in seen if re.search(r"/physio/|statistics_physio", u)], f"without the feature the page asked for {[u for u in seen if 'physio' in u]}")
            require(not [p for _, p in pw.srv.requests[mark:] if "physio" in p], "the server saw a question about the feature that it does not list")
            require(page.evaluate(PH_ABSENT), "the section is shown without the feature")
            no_incidents(page)
        finally:
            routes.FEATURES.add("physio")
            if page:
                page.close()
        return f"dormant on a walk without files and on a server without the feature; with the files: {len(PHYSIO_ONSETS)} responses, the unit flow, 1 per second (level only), beats (RMSSD 50, pNN50 0)"
    finally:
        pw.close()


def layout_rows(page: "cdp.Page") -> dict:
    page.evaluate("document.body.focus()")
    time.sleep(0.9)
    problems = page.evaluate(shell.CLIPPING)
    lay = page.evaluate(shell.LAYOUT, await_promise=True)
    rows = {r["id"]: r for r in lay["rows"]}
    failed = [f"{r['name']}: {r['got']} (need {r['need']})" for r in lay["rows"] if not r["ok"]]
    require(not problems["problems"] and not failed, "; ".join(problems["problems"] + failed))
    return rows


def story_layout(edge, world: World):
    """The drawer at 1093 x 614 at 125 %: the tabs (number, order, labels), the targets of selftest/layout.js on every tab, and on the Statistics tab with a result shown."""
    page = viewer(edge, world, world.rids[0], size=SIZE, scale=DPR)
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
            page.click(f"#an-tab-{tab}")
            page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 5)
            rows = layout_rows(page)
            require(rows["drawer-tabs"]["got"].startswith(f"{len(TABS)} tabs"), f"{tab}: {rows['drawer-tabs']['got']}")
            lines[tab] = rows["drawer-tabs"]["got"]
        # the Statistics tab with a result (and the two kinds of long content: the table of this walk and the result)
        page.click("#an-tab-stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-walklist select').length === 10", 10)
        pick_groups(page, {world.rids[0]: "a", world.rids[1]: "a", world.rids[2]: "b", world.rids[3]: "b"})
        pick_measures(page, ["fixations_per_min", "blinks_per_min", "route_distance_m"])
        run_compare(page, 3)
        rows = layout_rows(page)
        body = page.evaluate("(() => { const b = document.querySelector('#analysis .an-body'); const p = document.querySelector('#analysis').getBoundingClientRect(); return {sw: b.scrollWidth, cw: b.clientWidth, sh: b.scrollHeight, ch: b.clientHeight, drawer: p.width}; })()")
        require(body["sw"] <= body["cw"] + 1, f"the Statistics tab with a result is {body['sw']} px wide in a body of {body['cw']} px")
        require(body["sh"] > body["ch"], f"premise: the result should need scrolling ({body})")
        wording = tab_wording(page, "layout")
        no_incidents(page)
        return f"window {metrics}, the drawer {body['drawer']:.0f} px: tabs {[t[0] for t in tabs]} ({lines['stats']}); all targets of layout.js met on every tab and with a result in the Statistics tab ({rows['drawer-body']['got']} for the open tool); {wording}"
    finally:
        page.close()


def story_colours(edge, world: World, scheme: str, forced: bool):
    """The Statistics tab with a result in dark and forced colours: nothing blocked, the text is readable (text and background differ), and a screenshot with --shots."""
    page = viewer(edge, world, world.rids[0], scheme=scheme, forced=forced)
    try:
        open_tab(page, "stats")
        page.wait_for(STATS_TABLE, 30)
        page.wait_for("document.querySelectorAll('#an-panel-stats .st-walklist select').length === 10", 10)
        pick_groups(page, {world.rids[0]: "a", world.rids[1]: "a", world.rids[2]: "b", world.rids[3]: "b"})
        pick_measures(page, ["fixations_per_min"])
        run_compare(page, 1)
        r = page.evaluate("""(() => { const probe = (css, prop) => { const d = document.createElement('div'); d.style[prop] = css; document.body.appendChild(d); const v = getComputedStyle(d)[prop]; d.remove(); return v; };
          const card = document.querySelector('#an-panel-stats .st-card'); const cs = getComputedStyle(card.querySelector('.st-tier'));
          const cell = getComputedStyle(card.querySelector('table.st-numbers td'));
          return { forced: matchMedia('(forced-colors: active)').matches, dark: matchMedia('(prefers-color-scheme: dark)').matches, color: cs.color, bg: getComputedStyle(document.querySelector('#analysis')).backgroundColor,
                   cellColor: cell.color, canvas: probe('Canvas', 'backgroundColor'), canvasText: probe('CanvasText', 'color') }; })()""")
        require(r["forced"] is forced, f"media: {r}")
        if scheme == "dark":
            require(r["dark"] is True, f"the page is not in dark colours: {r}")
        require(r["color"] != r["bg"] and r["cellColor"] != r["bg"], f"text and background have the same colour: {r}")
        if forced:
            require(r["bg"] == r["canvas"] and r["cellColor"] == r["canvasText"], f"forced colours: the drawer is not on Canvas or the numbers not in CanvasText: {r}")
        if world.shots:
            page.screenshot(str(world.shots / f"stats_{'forced' if forced else scheme}.png"))
        no_incidents(page)
        return f"{'forced colours' if forced else scheme + ' colours'}: text {r['cellColor']} on {r['bg']}"
    finally:
        page.close()


def run_real(world: World, edge_path: str, report: Report, tmp: Path):
    print(f"\n== the real program, {SIZE[0]} x {SIZE[1]} at {int(DPR * 100)} % ==", flush=True)
    with cdp.Edge(edge_path) as edge:
        report.run("real: the table of this walk equals the Metrics tab's table for the same stretch, and the routes agree to the last digit", story_descriptive, edge, world)
        report.run("real: the download buttons of this walk save the files the server writes, in both styles, and each file parses in the page", story_downloads_walk, edge, world, tmp)
        report.run("real: the files for all walks wait for the progress pass, then save what the server writes", story_downloads_all, edge, world, tmp)
        report.run("real: the files for all walks can hold only the walks of the comparison, with their groups", story_only_chosen, edge, world, tmp)
        report.run("real: two groups of walks (P01 twice): intervals and effect sizes, no p-value, the warning, numbers equal to those worked out here", story_groups, edge, world, tmp)
        report.run("real: the marks of one label as the stretch of each walk", story_labels, edge, world)
        report.run("real: pairs of walks", story_pairs, edge, world)
        report.run("real: with the p-value limit raised to 0.01 the exploratory p equals the listing of every split, and Holm", story_p_on, edge, world)
        report.run("real: real key presses (Space, Enter, Space on a download button)", story_keys, edge, world, tmp)
        report.run("real: with the feature, nothing of the tab is requested while another tab is open", story_lazy, edge, world)
        report.run("real: without the feature 'stats' in the session there is no tab, no request, and a saved drawer opens another tab", story_feature_missing, edge, world)
        report.run("real: skin conductance and beat intervals: dormant without a suitable signals file; with one, the questions, the numbers, the unit flow, nothing written", story_physio, edge, tmp)
        report.run("real: the drawer at 1093 x 614 at 125 %: the tabs and the layout targets on every tab and with a result", story_layout, edge, world)
        report.run("real: dark colours", story_colours, edge, world, "dark", False)
        report.run("real: forced colours (Windows high contrast)", story_colours, edge, world, "light", True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it)")
    ap.add_argument("--edge", default=next((p for p in cdp.EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--scheme", default="all", choices=["light", "dark", "forced", "both", "all"], help="for the cases of the page; both = light and dark; all = light, dark and forced colors")
    ap.add_argument("--size", default="1093x614", help="INNER size of the page for the cases of the page; 1093 x 614 gives a drawer of 393 px")
    ap.add_argument("--dpr", type=float, default=DPR, help="display scaling of the page checks (default 1.25)")
    ap.add_argument("--only", default="", help="run only the checks whose name contains this text (the real program), or the cases of the page whose name contains it with --pages-only")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--shots", default=None, help="folder for screenshots of the real program")
    ap.add_argument("--pages-only", action="store_true", help="only the cases of the page")
    ap.add_argument("--real-only", action="store_true", help="only the real program")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    if not args.clip or not Path(args.clip).is_file() or not Path(args.clip).with_suffix(".frames.json").is_file():
        sys.exit("The test clip (and its .frames.json) was not found. Make one with tools/make_synthetic_video.py and pass it with --clip or set GAZEWAKE_TEST_CLIP.")
    size = tuple(int(x) for x in args.size.lower().split("x"))
    schemes = {"both": ["light", "dark"], "all": ["light", "dark", "forced"]}.get(args.scheme, [args.scheme])
    tmp = Path(tempfile.mkdtemp(prefix="gazewake stats selftest "))
    ok = True
    try:
        world = World(args.clip, tmp)
        if args.shots:
            world.shots = Path(args.shots)
            world.shots.mkdir(parents=True, exist_ok=True)
        try:
            if not args.real_only:
                for scheme in schemes:
                    print(f"\n== the cases of the page, {scheme} colours, {size[0]} x {size[1]}, scale {args.dpr} ==", flush=True)
                    good, _, texts = run_page(world.srv, args.edge, size, scheme, args.dpr, args.only if args.pages_only else "", args.timeout)
                    ok = ok and good
                    if texts:
                        problems = lint_texts(texts)
                        print(f"  wording lint (tests/contract.py, tests/contract_stats.py): {len(texts)} texts, {len(problems)} problems")
                        for p in problems:
                            print("  FAIL ", p)
                        ok = ok and not problems
            if not args.pages_only:
                report = Report(args.only)
                run_real(world, args.edge, report, tmp)
                passed = sum(1 for _, good, _ in report.rows if good)
                print(f"\n  {passed} of {len(report.rows)} stories of the real program passed")
                ok = ok and report.ok
        finally:
            world.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nALL PASSED" if ok else "\nSOMETHING FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
