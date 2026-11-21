"""Developer check of the "Stimulus" feature on the REAL program (browser self-test; everything is made up: no real recording, no real participant, no real screen).

    python -I -B -X utf8 tools/selftest_stimulus.py --clip "<folder>/clip90.mp4" [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--only <part of a name>]
    python -I -B -X utf8 tools/selftest_stimulus.py --clip "<folder>/clip90.mp4" --pages-only | --real-only      # only the cases of the page | only the real program
    python -I -B -X utf8 tools/selftest_stimulus.py --clip "<folder>/clip90.mp4" --shots <folder>               # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when --clip is not given).
THE FEATURE IS SWITCHED ON for the whole run (GAZEWAKE_FEATURES=stimulus and a throw-away GAZEWAKE_HOME are set before anything of GazeWake is imported: the switch is read once);
the one story about "switched off" starts a SECOND program in a fresh interpreter without the switch. tools/selftest_stimulus_core.py checks the presenter's scheduler on its own;
this file JOINS the halves: the presenter, the real routes, the run store, the viewer's tab and the annotation row.
What happens:
  * PART 1, the cases of the page. Headless Microsoft Edge opens gazewake/web/selftest/stimulus.html (light, dark and Windows high-contrast colours), which runs the cases of
    stimulus_cases.js (the tab against a FAKE server inside the page, next to the REAL annotation store) and posts the result to api/selftest. This script prints a PASS / FAIL
    table and checks the wording of every text the tab showed with tests/contract.py;
  * PART 2, the REAL program (self-test mode, loopback only, throw-away folders), in the order the stories need each other:
      - the PRESENTER in a window of its own (static/stimulus/present.html) runs a short study (a colour, a text, a colour, with the start and end flash) through the real routes;
        the run is read back (the list, the whole log, log.csv and signal.csv against the shapes of tests/contract_stimulus.py), compared record by record with the copy that the
        presenter's own "Save a copy" wrote, and that copy goes through the same route as "Open a saved run file" without making a second run;
      - the TAB in the real analysis drawer maps THAT run onto a recording that starts just before it, on the PC-clock basis: nothing is written before the tick and the button
        (no annotations file exists), the notes are checked on the server (their number, ids, labels, base text and times against an oracle written here from the run's own log:
        the median of PC-clock minus browser-clock readings, in exact fractions), the Annotations row shows them with their class and without grips, ONE real Ctrl+Z removes the
        group and leaves a note made by hand (a real key press), adding again keeps the count, "Remove from timeline" clears them and a second Ctrl+Z brings them back;
      - a run FILE written by hand (numbers worked out by hand: the PC clock is exactly one second ahead of the browser clock) opened with the tab's file picker, mapped onto a
        recording at its start (6000.0, 7500.0, 8500.5, 10500.0 ms), onto a recording that starts in the middle of the run (one before, one partly inside: counted, absent) and onto
        one that starts long before it (all after the recording: nothing to add);
      - the flash basis with real clicks: the playhead on a frame, "This frame shows the start flash" and the end flash, the marks against the frame stamps of the recording, the
        "flash anchors, spread" line and the notes against a second oracle;
      - the HANDSHAKE of two real windows: "Open the presenter with this study" (a real click) opens the presenter page in a window of its own; it tells its opener that it is ready, the
        tab sends the study (same address only) and the presenter shows it and says that it came from the viewer;
      - SWITCHED OFF: a second program started without the switch has no tab, no request for the tab's files or routes, a saved drawer opens another tab, and its presenter page
        says that GazeWake does not answer; nothing of the feature was imported in that program or written in its folders;
      - the drawer at 1093 x 614 at 125 % with EIGHT tabs: the layout targets of selftest/layout.js on every tab and on the Stimulus tab with a run, the confirmation sentence,
        the study editor and the timing check open; dark and forced colours; no content security policy violation, uncaught error or unhandled promise failure on any page.
There is NO threshold on real timing anywhere: headless Edge composes in software, so the numbers of a real run are printed, not judged; what is judged is arithmetic on the log
and exact relations between what the log says and what the timeline shows.
Edge runs with a throw-away profile and is stopped by its own process id. Exit code 0 = everything passed. GAZEWAKE_SELFTEST_WEB=<folder> serves that copy of gazewake/web
instead (used to prove that these checks fail on a damaged copy; unset it for a check of the real folder). The Edge lock of the workflow (one browser test at a time) is taken by
whoever starts this file, not by the file.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = tempfile.mkdtemp(prefix="gazewake stimulus home ")
atexit.register(shutil.rmtree, HOME, ignore_errors=True)      # also when the run stops before main() does its own clean-up (--help, no clip, no Edge)
FAILED: list[str] = []                                         # the names of the checks that failed, printed again at the very end
os.environ["GAZEWAKE_FEATURES"] = "stimulus"          # BEFORE the first import of gazewake: the switch is read once, when the server module is imported
os.environ["GAZEWAKE_HOME"] = HOME                     # the run files and any features.txt are looked for here, never in the real %LOCALAPPDATA%\GazeWake
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from decimal import Decimal  # noqa: E402
from fractions import Fraction  # noqa: E402

import cdp  # noqa: E402
import contract  # noqa: E402
import contract_stimulus as cs  # noqa: E402
import selftest_shell as shell  # noqa: E402  (LAYOUT, CLIPPING, READY, DRAWER: the way the shell check judges the layout)
import selftest_stimulus_core as core  # noqa: E402  (the presenter's helpers: paste a study, start, wait for the end, download the copy)
import synthetic  # noqa: E402
from gazewake import library, routes, server  # noqa: E402

if "stimulus" not in routes.FEATURES:
    sys.exit("The feature 'stimulus' is not loaded although GAZEWAKE_FEATURES names it: this check cannot run (is gazewake/api_stimulus.py importable?).")
if os.environ.get("GAZEWAKE_SELFTEST_WEB"):
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

PAGE = "static/selftest/stimulus.html"
SIZE = (1093, 614)
DPR = 1.25
NS = 1_000_000_000
# a made-up PC clock time (2023-11-14T22:13:20Z) at which the hand-written run file starts, and the recordings around it
START = 1_700_000_000 * NS
LATE_MS = 7750                                            # a recording that starts 7.75 s after START: it begins in the middle of the hand-written run
EARLY_S = 100                                             # a recording that starts 100 s before START: the whole run lies after its end
# the tabs of the drawer when the server has every feature, in order (written out here; the program's own list is never used to judge itself): EIGHT since the Stimulus tab
TABS = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey", "stimulus"]
TAB_LABELS = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey", "Stimulus"]
P = "#an-panel-stimulus"
INCIDENTS = """window.__incidents = [];
document.addEventListener('securitypolicyviolation', (e) => window.__incidents.push('blocked: ' + e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('error', (e) => window.__incidents.push('error: ' + e.message));
window.addEventListener('unhandledrejection', (e) => window.__incidents.push('rejection: ' + (e.reason && e.reason.message || e.reason)));"""
CLEAR_PREFS = "try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}"
# the sentences of the tab and the server that the checks look for, WRITTEN OUT here (not read from the program)
BASIS_WALL = "PC clock assumed equal to the eye-tracker clock, not measured"
NOTE_TIMING = "Logged from the page's frame callbacks; this is not the moment light left the screen."
CONFIRM_WALL = "I understand that GazeWake assumes the PC clock equals the eye-tracker clock. This was not measured, and the two clocks may differ (the difference can be large)."


class Check(AssertionError):
    pass


def require(condition, message):
    if not condition:
        raise Check(message)


# ---------------------------------------------------------------------------------------------------------------------------------
# the world: the real server over made-up recordings in the study folder layout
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
    """Made-up recordings (video: the synthetic clip) scanned the way the program scans a study folder, a throw-away notes folder that starts empty, and the real server over them.
    walks: [(date folder, participant folder, seed, start_ns)]. With no walk there is no recording (the presenter does not need one)."""

    def __init__(self, clip: str, work: Path, walks=(), db: bool = False):
        work.mkdir(parents=True, exist_ok=True)
        os.environ["GAZEWAKE_TEST_CLIP"] = clip
        synthetic.SCENE_SIZE = (640, 480)                                  # the test clip is 640 x 480: the made-up gaze lives in the picture's own pixel space
        data, pts = synthetic.test_clip()
        seconds = round(pts[-1] / 1000 + 1)
        self.work = work
        self.library = work / "SampleWalks"
        self.exports = []
        self.starts = []
        for day, code, seed, start_ns in walks:
            folder = self.library / day / code / "eyetracker"
            folder.mkdir(parents=True)
            self.exports.append(synthetic.build_export_zip(folder / "export.zip", seconds=seconds, deflate=False, blink_cells="keep", seed=seed, video_bytes=data, start_ns=start_ns))
            self.starts.append(start_ns)
        if walks and db:                                                        # a made-up database (a route for the map) for the first recording
            synthetic.build_urban_heat_db(work / "urban_heat.sqlite", export=self.exports[0])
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
        self.identifiers = [e.get("wearer_name") for e in self.exports] + [str(s) for e in self.exports for s in e.get("secrets", ())]
        self.shots: Path | None = None

    # ---- the server, asked directly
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

    # ---- facts about a recording
    def session(self, rid: str) -> dict:
        return self.get_json(f"api/rec/{rid}/session")

    def t0_ns(self, rid: str) -> int:
        return int(self.session(rid)["t0_ns"])

    def duration_ms(self, rid: str) -> float:
        return float(self.session(rid)["duration_ms"])

    def world_ms(self, rid: str) -> list[Fraction]:
        """The time stamps of the frames of the scene video, in ms after the first frame, as exact fractions (the integer nanoseconds of the server divided by a million)."""
        return [Fraction(n, 1_000_000) for n in self.get_json(f"api/rec/{rid}/world")["offsets_ns"]]

    def marks(self, rid: str) -> list[dict]:
        """The annotations (marks and generated notes) of a recording as the server holds them."""
        return self.get_json(f"api/rec/{rid}/annotations")["items"]

    def stim_notes(self, rid: str) -> list[dict]:
        return sorted((a for a in self.marks(rid) if str(a.get("id", "")).startswith("stim-")), key=lambda a: a["id"])

    def hand_notes(self, rid: str) -> list[dict]:
        return [a for a in self.marks(rid) if not str(a.get("id", "")).startswith("stim-")]

    def link(self, rid: str) -> dict:
        return self.get_json(f"api/rec/{rid}/stimulus")

    def runs(self) -> dict:
        return self.get_json("api/stimulus/runs")

    # ---- the notes folder
    def notes_files(self) -> list[str]:
        """Every file and folder below the notes folder (folders with a closing slash), sorted."""
        out = []
        for p in sorted(self.notes.rglob("*")):
            rel = p.relative_to(self.notes).as_posix()
            out.append(rel + "/" if p.is_dir() else rel)
        return out

    def annotation_files(self) -> list[str]:
        return [f for f in self.notes_files() if re.fullmatch(r"annotations_[0-9a-f]{16}\.json", f)]

    def link_files(self) -> list[str]:
        return [f for f in self.notes_files() if re.fullmatch(r"stimulus_[0-9a-f]{16}\.json", f)]

    def seen_since(self, mark: int) -> list[tuple[str, str]]:
        return list(self.srv.requests[mark:])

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
    print(f"  {len(tests) - len(failed)} passed, {len(failed)} failed, {len(skipped)} skipped (a case that was skipped makes the run fail)")
    enough = bool(only) or len(tests) >= MIN_CASES
    if not enough:
        print(f"  FAIL  only {len(tests)} cases ran (the list has more than {MIN_CASES})")
    return bool(final.get("ok")) and not skipped and enough, tests, final.get("texts", [])


def lint_texts(texts: list[dict]) -> list[str]:
    """The banned words of tests/contract.py (feelings, stress, deception, health claims ...) and its hedging rule, over every text the tab showed."""
    problems = []
    for item in texts:
        text = item["text"]
        for name, word in contract.banned_hits(text):
            problems.append(f"'{word}' ({name}) in {text[:90]!r} (shown in: {item['where'][:60]})")
    problems += contract.check_hedged([t["text"] for t in texts], where="the texts of the Stimulus tab", only_interpreting=True)
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: the real program: tools
# ---------------------------------------------------------------------------------------------------------------------------------
def viewer(edge: "cdp.Edge", world: World, rid: str, size=SIZE, scale=DPR, scheme="light", forced=False, prefs: dict | None = None, t: float | None = None) -> "cdp.Page":
    """The real viewer page of one recording (at `t` seconds when given). The browser's saved choices of GazeWake are cleared on every load and `prefs` ({name: value}) put in
    their place, so that no earlier page of this browser decides the drawer. It listens for incidents, and the network log is on."""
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
    page.navigate(f"{world.url}?rid={rid}" + (f"&t={t}" if t is not None else ""), wait=60)
    page.wait_for(shell.READY, 60)
    return page


def requests_seen(page: "cdp.Page") -> list[str]:
    page.pump(0.4)
    return [e["params"]["request"]["url"] for e in page.events if e["method"] == "Network.requestWillBeSent"]


def no_incidents(page: "cdp.Page"):
    incidents = page.evaluate("window.__incidents")
    require(incidents == [], f"incidents on the page: {incidents}")


TAB_READY = f"!!document.querySelector('{P} .st-status') && document.querySelector('{P} .st-status').dataset.state === 'ready'"
PLAYHEAD = r"""(() => { const t = document.querySelector('.tp-video'); const m = t ? /^(?:(\d+):)?(\d+):(\d+)\.(\d{3})$/.exec(t.textContent.trim()) : null;
  return m ? (((+(m[1] || 0)) * 60 + (+m[2])) * 60 + (+m[3])) * 1000 + (+m[4]) : null; })()"""
# every piece of text a person can read in the tab: text nodes and the aria-label / title / placeholder of every element
TAB_TEXTS = """(() => { const root = document.querySelector('#an-panel-stimulus'); const out = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); for (let n = w.nextNode(); n; n = w.nextNode()) { const t = n.nodeValue.replace(/\\s+/g, ' ').trim(); if (t) out.push(t); }
  for (const e of root.querySelectorAll('*')) for (const a of ['aria-label', 'title', 'placeholder']) { const v = e.getAttribute(a); if (v) out.push(v.replace(/\\s+/g, ' ').trim()); }
  return out; })()"""
SETTLED = """(async () => { const s = document.querySelector('#an-panel-stimulus .st-status'); const end = performance.now() + 20000;
  while (s && s.dataset.state === 'loading' && performance.now() < end) await new Promise((r) => setTimeout(r, 20));
  await new Promise((r) => setTimeout(r, 80)); return true; })()"""          # (the tab has drawn what it was asked: the layout stands still)
TAP_POINT = """(() => { const want = %s; const e = [...document.querySelectorAll(%s)].find((n) => want === null || n.textContent.trim() === want);
  if (!e) return null; e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2; const at = document.elementFromPoint(x, y);
  const ok = !!at && (at === e || e.contains(at) || (!!at.closest('label') && at.closest('label') === e.closest('label')));
  return { x, y, ok, covered: ok ? '' : (at ? at.tagName.toLowerCase() + '.' + at.className : 'nothing') }; })()"""
FOCUS_OUT = "document.activeElement && document.activeElement.blur(); document.body.focus()"


def tap(page: "cdp.Page", selector: str, text: str | None = None):
    """A real mouse click in the middle of the first element that matches `selector` (and, when given, has exactly this text), after it was scrolled to the middle of the view
    and the tab finished what it was doing (a person clicks what stands still). It refuses, naming what lies there, when another element covers that point."""
    page.evaluate(SETTLED, await_promise=True)
    at = page.evaluate(TAP_POINT % (json.dumps(text), json.dumps(selector)))
    if not at:
        raise Check(f"nothing to click: {selector} {text or ''}")
    if not at["ok"]:
        raise Check(f"{selector} {text or ''} is covered by {at['covered']} at the point of the click")
    page.click_at(at["x"], at["y"])


def wait_until(fn, what: str, timeout: float = 20.0, every: float = 0.15, page: "cdp.Page | None" = None):
    """Asks `fn` (a Python function) until it answers with something that is not false or None; the answer. Else a Check that names `what` (and, with `page`, what the tab says)."""
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(every)
    extra = ""
    if page:
        tail = page.evaluate("(document.querySelector('#an-panel-stimulus') || {textContent: ''}).textContent.replace(/\\s+/g, ' ').slice(0, 700)")
        extra = f"; the tab says: {tail}"
    raise Check(f"timed out waiting for {what} (last answer {last!r}){extra}")


def tab_text(page: "cdp.Page", selector: str) -> str:
    return page.evaluate(f"(() => {{ const e = document.querySelector({json.dumps(P + ' ' + selector)}); return e ? e.textContent.replace(/\\s+/g, ' ').trim() : null; }})()")


def tab_wording(page: "cdp.Page", where: str) -> str:
    """The wording lint of tests/contract.py over everything the open Stimulus tab shows."""
    texts = [{"text": t, "where": where} for t in page.evaluate(TAB_TEXTS)]
    require(len(texts) > 20, f"only {len(texts)} texts were read from the tab")
    problems = lint_texts(texts)
    require(not problems, "; ".join(problems[:4]))
    return f"{len(texts)} texts, no banned word"


def set_file(page: "cdp.Page", selector: str, path: Path):
    """The file picker of the browser, answered over the protocol with a real file of the disk (the page then sees the file as if the person had chosen it)."""
    r = page.call("Runtime.evaluate", {"expression": f"document.querySelector({json.dumps(selector)})", "returnByValue": False})
    oid = r.get("result", {}).get("objectId")
    require(oid, f"there is no file box at {selector}")
    page.call("DOM.setFileInputFiles", {"files": [str(path)], "objectId": oid})


def run_button(page: "cdp.Page", run_id: str):
    tap(page, f"{P} .st-runbtn[data-run=\"{run_id}\"]")
    page.wait_for(f"document.querySelector('{P} .st-runbtn[data-run=\"{run_id}\"]').getAttribute('aria-pressed') === 'true'", 10)


def preview_ready(page: "cdp.Page"):
    page.wait_for(f"!!document.querySelector('{P} .st-counts')", 15)


def tick_wall(page: "cdp.Page"):
    tap(page, f"{P} .st-confirm input[type=checkbox]")
    require(page.evaluate(f"document.querySelector('{P} .st-confirm input[type=checkbox]').checked"), "the tick box did not take the click")


def add_button_disabled(page: "cdp.Page") -> bool:
    return page.evaluate(f"[...document.querySelectorAll('{P} button')].find((b) => b.textContent.trim() === 'Add to timeline').disabled")


def make_hand_note(page: "cdp.Page", world: World, rid: str) -> dict:
    """A note made by hand with a real key press (the digit 1 makes a mark at the playhead) and saved by the program: the control that group removal must leave alone."""
    page.evaluate(FOCUS_OUT)
    before = len(world.hand_notes(rid))
    page.key("1", code="Digit1")
    wait_until(lambda: len(world.hand_notes(rid)) == before + 1, "the digit 1 to make a mark by hand", 15)
    return world.hand_notes(rid)[-1]


def undo(page: "cdp.Page"):
    page.evaluate(FOCUS_OUT)
    page.key("z", code="KeyZ", modifiers=2)                                       # Ctrl + Z, a real key press


# ---------------------------------------------------------------------------------------------------------------------------------
# the oracle: what the timeline must hold, worked out here from the run's own log (a different way of writing the rule of docs/FEATURES_SPEC.md, in exact fractions)
# ---------------------------------------------------------------------------------------------------------------------------------
def ns_of_ms(ms) -> Fraction:
    """A browser clock reading (milliseconds, written by the page with at most three decimals) as exact nanoseconds."""
    return Fraction(Decimal(repr(ms))) * 1_000_000


def clock_pairs(events: list[dict]) -> list[tuple[Fraction, int]]:
    """(browser clock in ns, PC clock in ns) readings: the clock records, and the reading that the page took right after each change of the screen."""
    pairs = []
    for e in events:
        if e["type"] == "clock" and e.get("read_wall_ns") not in (None, ""):
            pairs.append((ns_of_ms(e["read_perf_ms"]), int(e["read_wall_ns"])))
        elif e["type"] in ("on", "off") and e.get("dom_wall_ns") not in (None, "") and e.get("dom_perf_ms") is not None:
            pairs.append((ns_of_ms(e["dom_perf_ms"]), int(e["dom_wall_ns"])))
    return pairs


def median_offset_ns(events: list[dict]) -> Fraction:
    """The median of (PC clock - browser clock) in ns over the readings; with an even number, the floor of the mean of the two in the middle."""
    offs = sorted(Fraction(w) - p for p, w in clock_pairs(events))
    require(offs, "the log has no pair of clock readings")
    n = len(offs)
    mid = offs[n // 2] if n % 2 else Fraction((offs[n // 2 - 1] + offs[n // 2]) // 2)
    return mid


def shown_stimuli(events: list[dict]) -> list[dict]:
    """The stimuli (flashes are not stimuli) in the order they went on: {id, kind, on_perf, off_perf} (the end of a stimulus is the callback stamp of its 'off', or the reading after the change)."""
    offs = {e["step"]: e for e in events if e["type"] == "off"}
    out = []
    for e in events:
        if e["type"] == "on" and e["kind"] != "flash":
            off = offs.get(e["step"])
            end = None if off is None else (off["raf_perf_ms"] if off.get("raf_perf_ms") is not None else off.get("dom_perf_ms"))
            out.append({"id": e["id"], "kind": e["kind"], "on_perf": e["raf_perf_ms"], "off_perf": end, "flags": (off or {}).get("flags") or []})
    return out


def flash_on(events: list[dict], which: str) -> float:
    return next(e["raf_perf_ms"] for e in events if e["type"] == "on" and e["id"] == f"FLASH_{which}")


def expected_wall(events: list[dict], start_ns: int, duration_ms: float) -> list[dict]:
    """The notes of the PC-clock basis: for every stimulus with an end whose whole span lies inside the recording, {n, label, t0, t1}; n is the place among ALL shown stimuli (1-based)."""
    offset = median_offset_ns(events)
    out = []
    for n, s in enumerate(shown_stimuli(events), 1):
        if s["off_perf"] is None:
            continue
        t0 = (ns_of_ms(s["on_perf"]) + offset - start_ns) / 1_000_000
        t1 = (ns_of_ms(s["off_perf"]) + offset - start_ns) / 1_000_000
        if t0 >= 0 and t1 <= duration_ms:
            out.append({"n": n, "label": f"{s['id']} ({s['kind']})", "t0": t0, "t1": t1, "flags": s["flags"]})
    return out


def expected_flash(events: list[dict], anchors: list[dict], start_ns: int, duration_ms: float) -> tuple[list[dict], Fraction]:
    """The notes of the flash basis from the marks (each {flash, t_ms}): the offset of a mark is its time minus the callback stamp of the flash it names; with two marks the median is the mean
    and the spread the difference. -> (notes, spread in ms)."""
    offs = sorted(Fraction(Decimal(repr(a["t_ms"]))) - Fraction(Decimal(repr(flash_on(events, a["flash"].upper())))) for a in anchors)
    median = offs[len(offs) // 2] if len(offs) % 2 else (offs[len(offs) // 2 - 1] + offs[len(offs) // 2]) / 2
    spread = offs[-1] - offs[0]
    out = []
    for n, s in enumerate(shown_stimuli(events), 1):
        if s["off_perf"] is None:
            continue
        t0 = Fraction(Decimal(repr(s["on_perf"]))) + median
        t1 = Fraction(Decimal(repr(s["off_perf"]))) + median
        if t0 >= 0 and t1 <= duration_ms:
            out.append({"n": n, "label": f"{s['id']} ({s['kind']})", "t0": t0, "t1": t1, "flags": s["flags"]})
    return out, spread


def near(got, want, what: str, tol=Fraction(5, 10000)):
    """A time of the timeline equals the worked-out time up to the program's own rounding (a thousandth of a millisecond)."""
    require(got is not None and abs(Fraction(Decimal(repr(got))) - Fraction(want)) <= tol + Fraction(1, 10 ** 9), f"{what}: the timeline says {got}, the oracle {float(Fraction(want)):.4f}")


def check_notes(world: World, rid: str, run_id: str, want: list[dict], basis_text: str, exact_note: bool, what: str):
    """The notes on the server for the run: their number, ids, labels, base text, times (against the oracle), and that they are 'stim-<run8>-NNN'."""
    notes = wait_until(lambda: (lambda n: n if len(n) == len(want) else None)(world.stim_notes(rid)), f"{len(want)} generated notes on the server ({what})", 25)
    prefix = f"stim-{run_id[:8]}-"
    want_ids = [prefix + format(w["n"], "03d") for w in want]
    require([n["id"] for n in notes] == want_ids, f"{what}: the ids are {[n['id'] for n in notes]}, expected {want_ids}")
    for n, w in zip(notes, want):
        require(n["label"] == w["label"], f"{what}: the label of {n['id']} is {n['label']!r}, expected {w['label']!r}")
        near(n["t0_ms"], w["t0"], f"{what}: t0 of {n['id']}")
        near(n["t1_ms"], w["t1"], f"{what}: t1 of {n['id']}")
        base = f"Time basis: {basis_text}."
        require(n["note"].startswith(base), f"{what}: the note of {n['id']} starts {n['note'][:100]!r}, expected {base!r}")
        if exact_note and not w["flags"]:
            require(n["note"] == f"{base} {NOTE_TIMING}", f"{what}: the note of {n['id']} is {n['note']!r}")
    return notes


# ---------------------------------------------------------------------------------------------------------------------------------
# the hand-written run file (the numbers are worked out by hand; the PC clock is exactly one second ahead of the browser clock)
# ---------------------------------------------------------------------------------------------------------------------------------
def fixture_run() -> dict:
    """{header, events} in the presenter's wire format: four stimuli between a start flash and an end flash, two clock readings that both say PC clock = browser clock + START + 1.000 s.
    PC clock of a callback at browser time p ms = START + 1000 + p ms. On a recording that starts at START the stimuli are at 6000.0, 7500.0, 8500.5 and 10500.0 ms."""
    def on(step, id_, kind, frame, raf, **more):
        return {"type": "on", "step": step, "id": id_, "kind": kind, "frame_no": frame, "raf_perf_ms": raf, **more}

    def off(step, id_, frame, raf, **more):
        return {"type": "off", "step": step, "id": id_, "frame_no": frame, "raf_perf_ms": raf, "action": "timeout", "flags": [], **more}
    events = [
        {"type": "clock", "read_perf_ms": 1000.0, "read_wall_ns": str(START + 2 * NS), "step_ms": None},
        on(1, "FLASH_START", "flash", 10, 1500.0, planned_frames=4), off(1, "FLASH_START", 14, 1566.667, planned_frames=4, actual_frames=4),
        on(3, "S01", "text", 300, 5000.0, planned_frames=60), off(3, "S01", 360, 6000.0, planned_frames=60, actual_frames=60),
        on(5, "S02", "colour", 390, 6500.0, planned_frames=30), off(5, "S02", 420, 7000.0, planned_frames=30, actual_frames=30),
        on(7, "S03", "image", 450, 7500.5, until="key"), off(7, "S03", 540, 9000.25, actual_frames=90, action="advance"),
        on(9, "S04", "video", 570, 9500.0, until="end"), off(9, "S04", 660, 12500.0, actual_frames=180, action="ended"),
        on(12, "FLASH_END", "flash", 900, 13000.0, planned_frames=4), off(12, "FLASH_END", 904, 13066.667, planned_frames=4, actual_frames=4),
        {"type": "clock", "read_perf_ms": 31000.0, "read_wall_ns": str(START + 32 * NS), "step_ms": None},
        {"type": "end", "outcome": "complete", "ended_perf_ms": 31100.0},
    ]
    study = {"version": 1, "title": "Hand-written run", "order": "fixed", "seed": 1, "blank_ms": 500, "fixation_ms": 0, "flash": True,
             "items": [{"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 1000}, {"id": "S02", "kind": "colour", "colour": "#ff0000", "duration_ms": 500},
                       {"id": "S03", "kind": "image", "file": "a.png", "until": "key"}, {"id": "S04", "kind": "video", "file": "c.mp4", "until": "end"}]}
    display = {"refresh_interval_ms": 16.667, "refresh_estimate_callbacks": 60, "window_width_px": 1280, "window_height_px": 720, "screen_width_px": 1920, "screen_height_px": 1080,
               "device_pixel_ratio": 1, "fullscreen": True, "browser": "Edge 130", "os": "Windows"}
    header = {"format": 1, "wording": "callbacks logged, gaps flagged", "study": study, "plan": {"order_ids": ["S01", "S02", "S03", "S04"], "stimuli": 4, "steps": 13},
              "label": "P07", "display": display, "time_origin_wall_ns": str(START), "started_perf_ms": 0.5}
    return {"header": header, "events": events}


# ---------------------------------------------------------------------------------------------------------------------------------
# the stories
# ---------------------------------------------------------------------------------------------------------------------------------
class Ctx:
    """What the stories share: the browser, the folders, the presenter's run (made once, by the first story that needs it) and the world of recordings that is built around it."""

    def __init__(self, edge, clip: str, tmp: Path, shots: Path | None):
        self.edge, self.clip, self.tmp, self.shots = edge, clip, tmp, shots
        self.presenter_world: World | None = None
        self.run: dict | None = None                       # {run_id, log (the server's whole run), copy (what "Save a copy" wrote), path of the copy}
        self.world: World | None = None
        self.rids: dict[str, str] = {}
        self.fixture_path: Path | None = None
        self.fixture_id: str | None = None

    def presenter_server(self) -> World:
        if self.presenter_world is None:
            self.presenter_world = World(self.clip, self.tmp / "world of the presenter")
        return self.presenter_world

    def real_run(self) -> dict:
        if self.run is None:
            story_presenter(self)
        require(self.run is not None, "the presenter story did not make a run")
        return self.run

    def recordings(self) -> World:
        """The recordings: one that starts 5 s before the first PC clock reading of the presenter's run, one at START (the hand-written run), one that starts 7.75 s later, one 100 s earlier."""
        if self.world is None:
            run = self.real_run()
            first_wall = min(w for _, w in clock_pairs(run["log"]["events"]))
            start_now = (first_wall // 1_000_000) * 1_000_000 - 5 * NS
            walks = [("261115", "P01", 1, start_now), ("270720", "P02", 2, START), ("270721", "P03", 3, START + LATE_MS * 1_000_000), ("270722", "P04", 4, START - EARLY_S * NS)]
            self.world = World(self.clip, self.tmp / "world of the viewer", walks=walks, db=True)
            self.world.shots = self.shots
            self.rids = {"now": self.world.rids[0], "fixed": self.world.rids[1], "late": self.world.rids[2], "early": self.world.rids[3]}
            for i, rid in enumerate(self.world.rids):                                       # (the library lists the recordings in the order of the walks: each one starts where it was written to)
                require(self.world.t0_ns(rid) == self.world.starts[i], f"recording {i} starts at {self.world.t0_ns(rid)}, written {self.world.starts[i]}")
        return self.world

    def fixture(self) -> tuple[Path, dict]:
        if self.fixture_path is None:
            self.fixture_path = self.tmp / "hand written run.json"
            self.fixture_path.write_text(json.dumps(fixture_run()), encoding="utf-8")
        return self.fixture_path, fixture_run()


def study_for_presenter() -> dict:
    return {"version": 1, "title": "Short study (made-up)", "order": "fixed", "seed": 1, "blank_ms": 300, "fixation_ms": 0, "flash": True,
            "items": [core.colour_item("red", "#ff0000", 300), {"id": "hello", "kind": "text", "text": "Hello", "duration_ms": 400}, core.colour_item("blue", "#0000ff", 300)]}


def story_presenter(ctx: Ctx):
    """The presenter in a window of its own runs a short study through the REAL routes. The run is read back (list, whole log, both CSV files) against the shapes of
    tests/contract_stimulus.py, compared with the copy that the presenter's own 'Save a copy' wrote, and that copy goes through 'Open a saved run file' without making a second run."""
    world = ctx.presenter_server()
    srv = world.srv
    require(world.runs()["runs"] == [], "premise: the run store is not empty before the first run")
    require(not (Path(HOME) / "stimulus").exists(), "premise: the folder of the run store exists before the first run (reading must not make it)")
    page = ctx.edge.new_page("about:blank")
    try:
        page.set_viewport(900, 600, 1.0)
        page.bring_to_front()
        page.navigate(srv.url + "static/stimulus/present.html")
        page.wait_for("document.body.dataset.state === 'setup' && document.querySelectorAll('#pr-items tr').length > 0", 20)
        # the label is typed with real key presses; the study is pasted (the presenter's own editor takes it)
        page.click("#pr-label")
        for ch in "P99":
            page.key(ch)
        require(page.evaluate("document.getElementById('pr-label').value") == "P99", "the label was not typed")
        msg = core.paste_study(page, study_for_presenter())
        require("was loaded" in msg, f"the study was not loaded: {msg}")
        page.wait_for("document.getElementById('pr-problems').textContent === ''", 5)
        require(not (Path(HOME) / "stimulus").exists(), "the folder of the run store was made before the run started")
        core.start_and_wait(page)
        if page.evaluate("!document.getElementById('pr-confirm').hidden"):
            asked = page.evaluate("document.getElementById('pr-confirm-text').textContent")
            raise Check(f"the presenter asked a question before the start: {asked}")
        core.wait_finished(page)
        saved = page.evaluate("document.getElementById('pr-saved').textContent")
        require("saved in GazeWake" in saved, f"the presenter says {saved!r}")
        require(page.evaluate("!document.getElementById('pr-csv').hidden && !document.getElementById('pr-signal').hidden"), "the download links of the saved run are not shown")
        require(not core.console_problems(page), "errors in the console of the presenter: " + "; ".join(core.console_problems(page))[:400])
        copy = core.download_copy(page, ctx.tmp / "copy of the log")
        # ---- the run as the server holds it
        listing = world.runs()
        contract.assert_ok(cs.check_run_list(listing))
        require(len(listing["runs"]) == 1, f"the list holds {len(listing['runs'])} runs after one run")
        entry = listing["runs"][0]
        run_id = entry["run_id"]
        require(entry["ok"] and entry["status"] == "complete" and entry["label"] == "P99" and entry["n_shown"] == 3 and entry["n_items"] == 3 and entry["finished"] is True
                and entry["imported"] is False, f"the list entry is {entry}")
        raw = world.get(f"api/stimulus/runs/{run_id}")
        whole = json.loads(raw)
        contract.assert_ok(cs.check_run(whole, finished=True))
        contract.assert_ok(cs.check_no_identifiers(raw, paths=[HOME, str(ctx.tmp)]))
        require(whole["header"]["wording"] == "callbacks logged, gaps flagged" and whole["header"]["label"] == "P99", f"the header says {whole['header'].get('wording')!r}, {whole['header'].get('label')!r}")
        display = whole["header"]["display"]
        require(display["window_width_px"] > 0 and display["window_height_px"] > 0 and display["device_pixel_ratio"] > 0 and isinstance(display["fullscreen"], bool) and display["browser"]
                and "refresh_interval_ms" in display, f"the display facts are {display}")
        events = whole["events"]
        ids_on = [e["id"] for e in events if e["type"] == "on"]
        require(ids_on == ["FLASH_START", "red", "hello", "blue", "FLASH_END"], f"the log shows {ids_on}")
        # ---- the server's records against the copy of the presenter: every field the server keeps is the copy's, record for record; what it drops is named
        cp = copy["events"]
        require(len(cp) == len(events), f"the presenter's copy has {len(cp)} records, the server holds {len(events)}")
        dropped: dict[str, set] = {}
        for i, (a, b) in enumerate(zip(cp, events)):
            require(a["type"] == b["type"], f"record {i}: the copy says {a['type']}, the server {b['type']}")
            for k, v in b.items():
                require(k in a and a[k] == v, f"record {i} ({a['type']}): the field {k} is {v!r} on the server and {a.get(k)!r} in the copy")
            for k in a:
                if k not in b:
                    dropped.setdefault(a["type"], set()).add(k)
        allowed = {"end": {"summary"}}
        extra = {t: sorted(ks - allowed.get(t, set())) for t, ks in dropped.items() if ks - allowed.get(t, set())}
        require(not extra, f"the server drops fields that the presenter writes and that nothing explains: {extra}")
        require(copy["header"]["study"] == whole["header"]["study"] and copy["header"]["label"] == "P99", "the header of the copy and the header on the server differ")
        # ---- the two files, and the identifiers
        log_csv = world.get(f"api/stimulus/runs/{run_id}/log.csv")
        contract.assert_ok(cs.check_log_csv(log_csv, rows=5))
        contract.assert_ok(cs.check_signal_csv(world.get(f"api/stimulus/runs/{run_id}/signal.csv")))
        # ---- the copy through the same route as 'Open a saved run file': it is the same log, so it is the same run
        status, answer = world.send_json("POST", "api/stimulus/runs", {"header": copy["header"], "events": copy["events"]})
        require(status == 200, f"the presenter's own copy was refused: {status} {answer}")
        contract.assert_ok(cs.check_create_answer(answer, imported=True))
        require(answer["run_id"] == run_id and answer["created"] is False, f"the copy of the run made {'a second run' if answer['run_id'] != run_id else 'a new file'}: {answer}")
        require(len(world.runs()["runs"]) == 1, "the list holds more than one run after the copy was opened")
        copy_path = ctx.tmp / "copy of the log" / next(p.name for p in (ctx.tmp / "copy of the log").glob("*.json"))
        ctx.run = {"run_id": run_id, "log": whole, "copy": copy, "copy_path": copy_path, "entry": entry}
        flags = [(e["id"], e["flags"]) for e in events if e["type"] == "off" and e["flags"]]
        end = [e for e in events if e["type"] == "end"][0]
        pairs = clock_pairs(events)
        return (f"3 stimuli and two flashes ran through the real routes: {len(events)} records in {entry['parts']} part(s), status complete, label P99; the server's records equal the copy's "
                f"field by field (dropped on purpose: {sorted(dropped.get('end', []))}); log.csv has 5 rows; the copy opened again is the same run; {len(pairs)} clock readings; "
                f"refresh {entry['refresh_ms_est']} ms; flags (printed, not judged): {flags or 'none'}; outcome {end['outcome']}")
    finally:
        page.close()


def story_map_real_run(ctx: Ctx):
    """The tab maps the presenter's own run onto the recording that starts just before it, on the PC-clock basis, with real clicks and real keys."""
    run = ctx.real_run()
    world = ctx.recordings()
    rid, run_id = ctx.rids["now"], run["run_id"]
    events = run["log"]["events"]
    t0 = world.t0_ns(rid)
    require(t0 == world.starts[0], f"premise: the recording starts at {t0}, written {world.starts[0]}")
    duration = world.duration_ms(rid)
    want = expected_wall(events, t0, duration)
    require(len(want) == 3, f"premise: the oracle finds {len(want)} stimuli inside the recording (expected 3): the run may lie outside it ({[(w['label'], float(w['t0'])) for w in want]})")
    mark = len(world.srv.requests)
    page = viewer(ctx.edge, world, rid, t=2, prefs={"analysis": {"open": True, "tab": "stimulus"}})
    try:
        page.wait_for(TAB_READY, 30)
        require(world.annotation_files() == [] and world.link_files() == [], f"premise: the notes folder holds {world.notes_files()}")
        hand = make_hand_note(page, world, rid)
        # ---- the list, then the choice of the run: the saved choice is the only thing written
        names = page.evaluate(f"[...document.querySelectorAll('{P} .st-runbtn')].map((b) => b.dataset.run)")
        require(names == [run_id], f"the tab lists the runs {names}, the server has {run_id}")
        listed = tab_text(page, ".st-run")
        require("P99" in listed and "3 of 3 stimuli shown" in listed and "finished" in listed, f"the line of the run says {listed!r}")
        run_button(page, run_id)
        preview_ready(page)
        require(world.stim_notes(rid) == [], "choosing a run wrote notes")
        link = wait_until(lambda: (lambda d: d if d["run_id"] == run_id else None)(world.link(rid)), "the choice of the run to be saved with the recording", 15)
        require(link["basis"] == "wall_clock", f"the saved choice is {link}")
        summary = tab_text(page, ".st-summary")
        browser = run["log"]["header"]["display"]["browser"]
        require("P99" in summary and "finished" in summary and "Browser" in summary and browser in summary and "Display scaling" in summary, f"the summary says {summary!r} (the browser of the log: {browser!r})")
        counts = tab_text(page, ".st-counts")
        require(counts == "3 of 3 stimuli would be added to the timeline.", f"the count line says {counts!r}")
        basis_line = tab_text(page, ".st-basis")
        require(basis_line == f"Time basis: {BASIS_WALL}.", f"the basis line says {basis_line!r}")
        unmeasured = tab_text(page, ".st-unmeasured")
        require(not re.search(r"\d", unmeasured) and tab_text(page, ".st-known") and "does not turn these into one number" in tab_text(page, ".st-preview"), f"the lists of the preview: {unmeasured!r}")
        confirm = tab_text(page, ".st-confirm")
        require(confirm == CONFIRM_WALL, f"the sentence beside the tick box is {confirm!r}")
        # ---- nothing is written until the tick and the button
        require(add_button_disabled(page), "the Add button is on before the tick")
        time.sleep(1.8)                                                                       # (longer than the delay with which the row saves)
        require(world.stim_notes(rid) == [] and len(world.hand_notes(rid)) == 1, "something was written before the button")
        asked = [(m, p) for m, p in world.seen_since(mark) if "stimulus" in p and p.startswith("/api/") and m != "GET"]
        require(all(p.endswith(f"/stimulus") for m, p in asked) and {m for m, _ in asked} <= {"PUT"}, f"before the button the tab wrote {asked}")
        tick_wall(page)
        require(not add_button_disabled(page), "the Add button stays off after the tick")
        tap(page, f"{P} button", "Add to timeline")
        notes = check_notes(world, rid, run_id, want, BASIS_WALL, False, "PC clock")
        applied = tab_text(page, ".st-applied")
        require(applied.startswith("On the timeline: all 3 notes of this run."), f"the tab says {applied!r}")
        require(tab_text(page, ".st-result").startswith("Added 3 notes to the Annotations row."), f"the result line says {tab_text(page, '.st-result')!r}")
        # ---- the Annotations row: the class, no grips
        drawn = wait_until(lambda: page.evaluate("[...document.querySelectorAll('.gw-ann-generated')].map((e) => ({id: e.dataset.id, grips: e.querySelectorAll('.gw-ann-grip').length, text: e.textContent}))"),
                           "the generated notes to be drawn in the Annotations row", 10)
        require([d["id"] for d in drawn] == [n["id"] for n in notes] and all(d["grips"] == 0 for d in drawn) and [d["text"] for d in drawn] == [w["label"] for w in want],
                f"the row draws {drawn}")
        require(page.evaluate("document.querySelectorAll('.gw-ann:not(.gw-ann-generated)').length") >= 1, "the hand-made note is not drawn (the control)")
        # ---- adding again keeps the count and makes no change
        tap(page, f"{P} button", "Add to timeline")
        page.wait_for(f"/These notes were already on the timeline/.test(document.querySelector('{P} .st-result').textContent)", 10)
        require([n["id"] for n in world.stim_notes(rid)] == [n["id"] for n in notes], "adding again changed the notes")
        # ---- ONE real Ctrl+Z removes the whole group and leaves the note made by hand
        undo(page)
        wait_until(lambda: world.stim_notes(rid) == [], "one Ctrl+Z to remove the generated notes", 20)
        require([a["id"] for a in world.hand_notes(rid)] == [hand["id"]], f"after one undo the hand-made notes are {[a['id'] for a in world.hand_notes(rid)]}, expected only {hand['id']}")
        page.wait_for(f"/Nothing from this run is on the timeline/.test(document.querySelector('{P} .st-applied').textContent)", 10)
        # ---- redo brings the group back as it was; remove clears every group, one undo brings it back
        page.evaluate(FOCUS_OUT)
        page.key("z", code="KeyZ", modifiers=2 | 8)                                          # Ctrl + Shift + Z: redo
        notes = check_notes(world, rid, run_id, want, BASIS_WALL, False, "after redo")
        tap(page, f"{P} button", "Remove from timeline")
        wait_until(lambda: world.stim_notes(rid) == [], "Remove from timeline to clear the notes", 20)
        require([a["id"] for a in world.hand_notes(rid)] == [hand["id"]], "Remove from timeline touched a note made by hand")
        require(tab_text(page, ".st-result").startswith("Removed 3 notes that this tab had made."), f"the result line says {tab_text(page, '.st-result')!r}")
        undo(page)
        check_notes(world, rid, run_id, want, BASIS_WALL, False, "after undoing the removal")
        tap(page, f"{P} button", "Remove from timeline")
        wait_until(lambda: world.stim_notes(rid) == [], "the second Remove", 20)
        wording = tab_wording(page, "map the real run")
        no_incidents(page)
        return (f"the run (3 stimuli, label P99) went onto the recording that starts 5 s before it: nothing written by choosing it, by the preview or before the tick and the button; Add wrote "
                f"{[(n['id'], round(n['t0_ms'], 3), round(n['t1_ms'], 3)) for n in notes]}, equal to the oracle; they are drawn with the generated class and no grips; adding again changed nothing; "
                f"one real Ctrl+Z removed the group and left the hand-made note; redo, Remove from timeline and undo behave the same; {wording}")
    finally:
        page.close()


def story_saved_run_file(ctx: Ctx):
    """'Open a saved run file' with the presenter's own copy (the same run: no second run) and with a hand-written file (a second run), through the tab's file picker."""
    run = ctx.real_run()
    world = ctx.recordings()
    path, fixture = ctx.fixture()
    page = viewer(ctx.edge, world, ctx.rids["fixed"], prefs={"analysis": {"open": True, "tab": "stimulus"}})
    try:
        page.wait_for(TAB_READY, 30)
        before = [r["run_id"] for r in world.runs()["runs"]]
        require(before == [run["run_id"]], f"premise: the runs are {before}")
        set_file(page, f"{P} input[type=file]", run["copy_path"])
        page.wait_for(f"/The run file was opened and is in the list/.test(document.querySelector('{P} .st-hint[role=status]').textContent)", 20)
        names = page.evaluate(f"[...document.querySelectorAll('{P} .st-runbtn')].map((b) => b.dataset.run)")
        require(names == [run["run_id"]] and [r["run_id"] for r in world.runs()["runs"]] == [run["run_id"]], f"the presenter's copy opened again made another run: {names}")
        # a hand-written file: a second run, listed, with its own facts
        set_file(page, f"{P} input[type=file]", path)
        page.wait_for(f"document.querySelectorAll('{P} .st-runbtn').length === 2", 20)
        after = world.runs()["runs"]
        require(len(after) == 2, f"the server lists {len(after)} runs")
        new = next(r for r in after if r["run_id"] != run["run_id"])
        require(new["imported"] is True and new["label"] == "P07" and new["n_shown"] == 4 and new["status"] == "complete", f"the imported run is {new}")
        ctx.fixture_id = new["run_id"]
        listed = tab_text(page, f".st-runbtn[data-run=\"{new['run_id']}\"]")
        require("P07" in listed and "4 of 4 stimuli shown" in listed, f"the line of the hand-written run says {listed!r}")
        # the same file again, and files that are no run: refused before or by the server, nothing listed
        set_file(page, f"{P} input[type=file]", path)
        time.sleep(1.5)
        require(len(world.runs()["runs"]) == 2, "the hand-written file made a third run")
        bad = ctx.tmp / "not a run.json"
        bad.write_text("{\"header\": 1, \"events\": []}", encoding="utf-8")
        set_file(page, f"{P} input[type=file]", bad)
        page.wait_for(f"/is not a run log that the presenter saved/.test(document.querySelector('{P} .st-hint[role=status]').textContent)", 10)
        no_incidents(page)
        return (f"the presenter's own copy of its log opened through the file picker is the same run (still 1); the hand-written file is a second run (imported, P07, 4 of 4 shown), the same file "
                f"again changes nothing, a file that is no run log is refused in plain words")
    finally:
        page.close()


def story_map_hand_written_run(ctx: Ctx):
    """The hand-written run onto three recordings, with numbers worked out by hand: all four stimuli, one before and one partly inside, all after."""
    ctx.real_run()
    world = ctx.recordings()
    path, fixture = ctx.fixture()
    if ctx.fixture_id is None:                                                   # (this story alone: the file is opened here, through the route the tab uses)
        status, answer = world.send_json("POST", "api/stimulus/runs", fixture)
        require(status == 200, f"the hand-written run was refused: {status} {answer}")
        ctx.fixture_id = answer["run_id"]
    run_id = ctx.fixture_id
    results = []
    # 1) the recording at START: S01..S04 at 6000.0 .. 7000.0, 7500.0 .. 8000.0, 8500.5 .. 10000.25, 10500.0 .. 13500.0 (worked out by hand: browser ms + 1000)
    rid = ctx.rids["fixed"]
    page = viewer(ctx.edge, world, rid, prefs={"analysis": {"open": True, "tab": "stimulus"}})
    try:
        page.wait_for(TAB_READY, 30)
        run_button(page, run_id)
        preview_ready(page)
        require(tab_text(page, ".st-counts") == "4 of 4 stimuli would be added to the timeline.", f"the count line says {tab_text(page, '.st-counts')!r}")
        require(tab_text(page, ".st-basis") == f"Time basis: {BASIS_WALL}.", "the basis line is not the base text")
        require(add_button_disabled(page), "Add is on before the tick")
        tick_wall(page)
        tap(page, f"{P} button", "Add to timeline")
        by_hand = [{"n": 1, "label": "S01 (text)", "t0": 6000.0, "t1": 7000.0, "flags": []}, {"n": 2, "label": "S02 (colour)", "t0": 7500.0, "t1": 8000.0, "flags": []},
                   {"n": 3, "label": "S03 (image)", "t0": 8500.5, "t1": 10000.25, "flags": []}, {"n": 4, "label": "S04 (video)", "t0": 10500.0, "t1": 13500.0, "flags": []}]
        notes = check_notes(world, rid, run_id, [{**w, "t0": Fraction(Decimal(str(w["t0"]))), "t1": Fraction(Decimal(str(w["t1"])))} for w in by_hand], BASIS_WALL, True, "hand-written run at START")
        require([n["t0_ms"] for n in notes] == [6000.0, 7500.0, 8500.5, 10500.0], f"the first times are {[n['t0_ms'] for n in notes]}")
        # also with the oracle for the same file (the oracle and the hand numbers agree: the oracle itself is checked here)
        orc = expected_wall(fixture["events"], START, world.duration_ms(rid))
        require([(w["n"], float(w["t0"]), float(w["t1"])) for w in orc] == [(w["n"], w["t0"], w["t1"]) for w in by_hand], f"the oracle and the hand-worked numbers differ: {orc}")
        results.append("at START: 4 notes at 6000.0, 7500.0, 8500.5, 10500.0 ms")
        undo(page)
        wait_until(lambda: world.stim_notes(rid) == [], "undo of the hand-written run", 20)
        no_incidents(page)
    finally:
        page.close()
    # 2) the recording that starts 7.75 s later: S01 lies before it, S02 (7500..8000 -> -250..250) is partly inside, S03 and S04 are inside at 750.5 and 2750.0
    rid = ctx.rids["late"]
    page = viewer(ctx.edge, world, rid, prefs={"analysis": {"open": True, "tab": "stimulus"}})
    try:
        page.wait_for(TAB_READY, 30)
        run_button(page, run_id)
        preview_ready(page)
        require(tab_text(page, ".st-counts") == "2 of 4 stimuli would be added to the timeline.", f"late: the count line says {tab_text(page, '.st-counts')!r}")
        outside = tab_text(page, ".st-preview")
        require("2 lie outside the recording and are left out: 1 before it, 0 after it, 1 partly inside it." in outside, f"late: the preview says {outside[:400]!r}")
        tick_wall(page)
        tap(page, f"{P} button", "Add to timeline")
        notes = wait_until(lambda: (lambda n: n if len(n) == 2 else None)(world.stim_notes(rid)), "two notes on the late recording", 25)
        require([(n["id"][-3:], n["t0_ms"], n["t1_ms"]) for n in notes] == [("003", 750.5, 2250.25), ("004", 2750.0, 5750.0)], f"late: the notes are {[(n['id'], n['t0_ms'], n['t1_ms']) for n in notes]}")
        results.append("7.75 s later: 2 of 4 (1 before, 1 partly inside, counted and absent), notes at 750.5 and 2750.0 ms")
        no_incidents(page)
    finally:
        page.close()
    # 3) the recording that starts 100 s earlier: the whole run lies after the end of the recording
    rid = ctx.rids["early"]
    page = viewer(ctx.edge, world, rid, prefs={"analysis": {"open": True, "tab": "stimulus"}})
    try:
        page.wait_for(TAB_READY, 30)
        run_button(page, run_id)
        preview_ready(page)
        require(tab_text(page, ".st-counts") == "0 of 4 stimuli would be added to the timeline.", f"early: the count line says {tab_text(page, '.st-counts')!r}")
        outside = tab_text(page, ".st-preview")
        require("4 lie outside the recording and are left out: 0 before it, 4 after it, 0 partly inside it." in outside, f"early: the preview says {outside[:400]!r}")
        require(add_button_disabled(page), "early: there is nothing to add but the Add button is on")
        tick_wall(page)
        require(add_button_disabled(page), "early: there is nothing to add but the Add button is on after the tick")
        time.sleep(1.8)
        require(world.stim_notes(rid) == [], "early: something was written")
        results.append("100 s earlier: 0 of 4, all after the recording, Add stays off")
        no_incidents(page)
    finally:
        page.close()
    return "; ".join(results)


def story_flash_basis(ctx: Ctx):
    """The flash basis with real clicks: the playhead on a frame, the two marks, the marks against the frame stamps of the recording, the 'flash anchors, spread' line, the notes."""
    ctx.real_run()
    world = ctx.recordings()
    path, fixture = ctx.fixture()
    if ctx.fixture_id is None:
        status, answer = world.send_json("POST", "api/stimulus/runs", fixture)
        require(status == 200, f"the hand-written run was refused: {status} {answer}")
        ctx.fixture_id = answer["run_id"]
    run_id = ctx.fixture_id
    rid = ctx.rids["fixed"]
    stamps = world.world_ms(rid)
    start_s = 20                                                                         # the start flash is first bright in the frame showing at 20 s
    page = viewer(ctx.edge, world, rid, t=start_s, prefs={"analysis": {"open": True, "tab": "stimulus"}})
    try:
        page.wait_for(TAB_READY, 30)
        page.wait_for(f"({PLAYHEAD}) === {start_s * 1000}", 20)
        run_button(page, run_id)
        preview_ready(page)
        # first the PC-clock basis (the default): its four notes are on the timeline when the flash basis REPLACES them, so that the replacement and its one undo step are shown on the real program
        wall_want = expected_wall(fixture["events"], START, world.duration_ms(rid))
        tick_wall(page)
        tap(page, f"{P} button", "Add to timeline")
        check_notes(world, rid, run_id, wall_want, BASIS_WALL, True, "PC-clock notes before the flash basis")
        tap(page, f"{P} input[type=radio][value=flash_anchors]")
        page.wait_for(f"!document.querySelector('{P} .st-marks').hidden", 10)
        require("Mark the flash in the scene video first." in tab_text(page, ".st-preview"), "with no mark the preview does not ask for one")
        tap(page, f"{P} button", "This frame shows the start flash")
        a1 = wait_until(lambda: [a for a in world.link(rid)["anchors"] if a["flash"] == "start"], "the start mark to be saved", 15)[0]
        # the frame that shows at 20.000 s is the last frame whose stamp is not after it; the mark is half way between that frame's stamp and the one before (worked out here from the stamps)
        k = max(i for i, s in enumerate(stamps) if s <= start_s * 1000)
        require(a1["frame"] == k, f"the mark is on frame {a1['frame']}, the frame showing at 20.000 s is {k}")
        require(Fraction(Decimal(repr(a1["t_ms"]))) == (stamps[k - 1] + stamps[k]) / 2 or abs(Fraction(Decimal(repr(a1["t_ms"]))) - (stamps[k - 1] + stamps[k]) / 2) < Fraction(1, 1000),
                f"the start mark is at {a1['t_ms']} ms, half way between frames {k - 1} and {k} is {float((stamps[k - 1] + stamps[k]) / 2)} ms")
        require(abs(Fraction(Decimal(repr(a1["interval_ms"]))) - (stamps[k] - stamps[k - 1])) < Fraction(1, 1000), f"the frame interval is {a1['interval_ms']}, the stamps give {float(stamps[k] - stamps[k - 1])}")
        page.wait_for(f"!!document.querySelector('{P} .st-basis')", 15)                  # (the preview says "Working it out ..." for a moment after a mark is saved: the line is read when it is there)
        one = tab_text(page, ".st-basis")
        require(one == "Time basis: flash anchors, one anchor, spread not known.", f"with one mark the basis line says {one!r}")
        require("Start flash: frame" in tab_text(page, ".st-marklist"), f"the marks line says {tab_text(page, '.st-marklist')!r}")
        # step the video to the end flash of the run (11.5 s of the browser clock later): 11 whole seconds with Shift+Arrow, then frames with the arrow key
        page.evaluate(FOCUS_OUT)
        for _ in range(11):
            page.key("ArrowRight", modifiers=8)
        page.wait_for(f"({PLAYHEAD}) >= {(start_s + 11) * 1000}", 15)
        for _ in range(15):
            page.key("ArrowRight")
        t_now = page.evaluate(PLAYHEAD)
        require(t_now > (start_s + 11) * 1000 + 300, f"the playhead is at {t_now} ms")
        tap(page, f"{P} button", "This frame shows the end flash")
        anchors = wait_until(lambda: (lambda a: a if len(a) == 2 else None)(world.link(rid)["anchors"]), "the end mark to be saved", 15)
        a2 = next(a for a in anchors if a["flash"] == "end")
        k2 = max(i for i, s in enumerate(stamps) if s <= t_now + 1)                       # (the clock in the transport bar shows whole milliseconds, rounded down)
        require(a2["frame"] == k2 and abs(Fraction(Decimal(repr(a2["t_ms"]))) - (stamps[k2 - 1] + stamps[k2]) / 2) < Fraction(1, 1000), f"the end mark is {a2}, expected frame {k2} at {float((stamps[k2 - 1] + stamps[k2]) / 2)}")
        want, spread = expected_flash(fixture["events"], anchors, START, world.duration_ms(rid))
        page.wait_for(f"/flash anchors, spread/.test(document.querySelector('{P} .st-basis').textContent)", 15)
        basis_line = tab_text(page, ".st-basis")
        require(basis_line == f"Time basis: flash anchors, spread {float(spread):.1f} ms.", f"the basis line says {basis_line!r}, the oracle's spread is {float(spread):.3f} ms")
        known = tab_text(page, ".st-known")
        require("one number" in tab_text(page, ".st-preview") and not re.search(r"\b(?:total|combined|overall)\b", tab_text(page, ".st-preview"), re.I), "the preview sums or does not say that it does not")
        require(tab_text(page, ".st-counts") == f"{len(want)} of 4 stimuli would be added to the timeline.", f"the count line says {tab_text(page, '.st-counts')!r}, the oracle {len(want)}")
        require(not page.evaluate(f"!!document.querySelector('{P} .st-confirm') && !document.querySelector('{P} .st-confirm').hidden"), "the PC-clock tick is shown on the flash basis")
        require(not add_button_disabled(page), "Add is off on the flash basis with two marks")
        tap(page, f"{P} button", "Add to timeline")
        first_wall = float(wall_want[0]["t0"])
        wait_until(lambda: (lambda n: bool(n) and abs(n[0]["t0_ms"] - first_wall) > 1.0)(world.stim_notes(rid)), "the flash-basis notes to replace the PC-clock notes", 25)
        notes = check_notes(world, rid, run_id, want, f"flash anchors, spread {float(spread):.1f} ms", True, "flash basis")
        require(len(world.stim_notes(rid)) == len(want), "the replacement did not keep the count")
        # ONE Ctrl+Z puts the notes of the PC-clock basis back (the replacement was one undo step), and redo makes the flash-basis notes again
        undo(page)
        wait_until(lambda: (lambda n: bool(n) and abs(n[0]["t0_ms"] - first_wall) < 0.001)(world.stim_notes(rid)), "one Ctrl+Z to bring back the PC-clock notes", 25)
        check_notes(world, rid, run_id, wall_want, BASIS_WALL, True, "after one undo of the replacement")
        page.evaluate(FOCUS_OUT)
        page.key("z", code="KeyZ", modifiers=2 | 8)
        wait_until(lambda: (lambda n: bool(n) and abs(n[0]["t0_ms"] - first_wall) > 1.0)(world.stim_notes(rid)), "redo to make the flash-basis notes again", 25)
        notes = check_notes(world, rid, run_id, want, f"flash anchors, spread {float(spread):.1f} ms", True, "flash basis after redo")
        # a mark is taken away: the preview goes back to one anchor, the notes stay until the button is pressed again
        tap(page, f"{P} .st-mark button", "Remove this mark")
        page.wait_for(f"document.querySelectorAll('{P} .st-mark').length === 1", 10)
        time.sleep(1.5)
        require(len(world.stim_notes(rid)) == len(want), "removing a mark changed the timeline without the button")
        tap(page, f"{P} button", "Remove from timeline")
        wait_until(lambda: world.stim_notes(rid) == [], "Remove from timeline", 20)
        wording = tab_wording(page, "flash basis")
        no_incidents(page)
        return (f"marks on frames {a1['frame']} and {a2['frame']} are half way between the stamps of the frame and the one before; the spread {float(spread):.3f} ms is the difference of the two offsets "
                f"worked out from the log; {len(want)} notes at {[round(n['t0_ms'], 3) for n in notes]} ms equal the oracle; they REPLACED the {len(wall_want)} notes of the PC-clock basis (same count, "
                f"other times), one Ctrl+Z brought the PC-clock notes back and redo the flash-basis notes; {wording}")
    finally:
        page.close()


def story_lazy_and_switch(ctx: Ctx):
    """With the feature on, nothing of the tab is requested while another tab is open; opening the tab asks only for what it needs."""
    world = ctx.recordings()
    files_before = world.notes_files()
    page = viewer(ctx.edge, world, ctx.rids["early"], prefs={"analysis": {"open": True, "tab": "metrics"}})
    try:
        page.wait_for("document.querySelector('#an-tab-metrics') && document.querySelector('#an-tab-metrics').getAttribute('aria-selected') === 'true'", 20)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
        require(tabs == TABS, f"the tabs are {tabs}, expected {TABS}")
        wait_until(lambda: any("/metrics" in u for u in requests_seen(page)), "the Metrics tab to ask for its numbers", 30)
        seen = requests_seen(page)
        mine = [u for u in seen if re.search(r"stimulus", u)]
        require(not mine, f"while the Metrics tab is open the page asked for {mine}")
        require(world.notes_files() == files_before, f"something was written by looking at another tab: {sorted(set(world.notes_files()) ^ set(files_before))}")
        tap(page, "#an-tab-stimulus")
        page.wait_for(TAB_READY, 20)
        later = [u for u in requests_seen(page) if re.search(r"stimulus", u)]
        require(any(u.endswith("/js/stimulus.js") for u in later) and any(u.endswith("/css/stimulus.css") for u in later) and any("api/stimulus/runs" in u for u in later),
                f"opening the tab asked for {later}")
        no_incidents(page)
        return f"{len(seen)} requests while the Metrics tab was open, none for the Stimulus tab; opening the tab then asked for its script, its style sheet and the list of runs"
    finally:
        page.close()


def story_study_handed_to_presenter(ctx: Ctx):
    """The tab's study editor hands a study to a REAL second window: 'Open the presenter with this study' opens the presenter page in a window of its own (a real click opens it), the presenter tells
    its opener that it is ready, the tab sends the study (same address only), and the presenter shows that study and says where it came from."""
    world = ctx.recordings()
    page = viewer(ctx.edge, world, ctx.rids["early"], prefs={"analysis": {"open": True, "tab": "stimulus"}})
    popup = None
    try:
        page.wait_for(TAB_READY, 30)
        known = {t["id"] for t in ctx.edge._json("/json") if t.get("type") == "page"}
        tap(page, f"{P} details.st-edit summary")
        tap(page, f"{P} button", "Start from the example")
        tap(page, f"{P} button", "Open the presenter with this study")
        found = wait_until(lambda: next((x for x in ctx.edge._json("/json") if x.get("type") == "page" and x["id"] not in known and "present.html" in x.get("url", "")), None),
                           "the presenter window to open", 20)
        sock = cdp._WebSocket("127.0.0.1", ctx.edge.port, found["webSocketDebuggerUrl"].split(str(ctx.edge.port), 1)[1])
        popup = cdp.Page(ctx.edge, found["id"], sock)
        popup.wait_for("document.body.dataset.state === 'setup' && document.querySelectorAll('#pr-items tr').length > 0", 20)
        popup.wait_for("/sent from the viewer/.test(document.getElementById('pr-status').textContent)", 20)
        got = popup.evaluate("({ title: document.getElementById('pr-title').value, rows: document.querySelectorAll('#pr-items tr').length, opener: !!window.opener, "
                             "problems: document.getElementById('pr-problems').textContent, start: !document.getElementById('pr-start').disabled })")
        require(got["title"] == "Example study (made-up)" and got["rows"] == 3 and got["opener"] is True and got["problems"] == "", f"the presenter shows {got}")
        page.wait_for(f"/The study was sent to the presenter window/.test(document.querySelector('{P} .st-status').textContent)", 10)
        require(world.stim_notes(ctx.rids["early"]) == [], "something was written to the timeline")
        no_incidents(page)
        return f"a real click opened the presenter in a second window, which told its opener that it was ready; the tab sent the example study ({got['rows']} items, title {got['title']!r}) and the presenter shows it and says 'sent from the viewer'"
    finally:
        if popup is not None:
            popup.close()
        page.close()


CHILD = r"""
import json, os, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1]]
from gazewake import library, routes, server
if os.environ.get("GAZEWAKE_SELFTEST_WEB"):                    # a damaged copy of gazewake/web, when the driver is asked to judge one (to prove that its checks can fail)
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
entries = list(library.scan(sys.argv[2]))
srv = server.GazeWakeServer(entries, selftest=True, annotations_dir=sys.argv[3])
srv.start_in_thread()
print(json.dumps({"url": srv.url, "features": sorted(routes.FEATURES), "rids": [e.rid for e in entries],
                  "loaded": sorted(m for m in sys.modules if m.startswith("gazewake.") and "stimulus" in m)}), flush=True)
sys.stdin.read()
"""


def story_switched_off(ctx: Ctx):
    """A SECOND program in a fresh interpreter without the switch: no tab, no request for the tab's files or routes, a saved drawer opens another tab, the presenter page says that GazeWake does not
    answer, and nothing of the feature was imported or written there."""
    world = ctx.recordings()
    off_home = ctx.tmp / "home of the program without the switch"
    off_home.mkdir()
    off_notes = ctx.tmp / "notes of the program without the switch"
    off_notes.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "GAZEWAKE_FEATURES"}
    env["GAZEWAKE_HOME"] = str(off_home)
    child = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(ROOT), str(world.library), str(off_notes)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)
    try:
        line = child.stdout.readline()
        if not line:                                                                       # (the message is made only here: reading the console of a program that is still running would wait for ever)
            child.kill()
            raise Check(f"the second program did not start: {child.stderr.read()[:600]}")
        info = json.loads(line)
        require("stimulus" not in info["features"], f"the program without the switch lists the features {info['features']}")
        require(info["loaded"] == [], f"the program without the switch imported {info['loaded']}")
        url = info["url"]
        origin = url.split("/t/")[0]
        rid = info["rids"][1]

        def child_get(rel: str):
            try:
                with urllib.request.urlopen(url + rel, timeout=30) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        for rel in ("api/stimulus/runs", f"api/rec/{rid}/stimulus", f"api/rec/{rid}/stimulus/preview?run=0123456789abcdef&basis=wall_clock"):
            status, body = child_get(rel)
            require(status == 404, f"without the switch {rel} answers {status}")
        # a browser on that program, with the drawer saved on the Stimulus tab
        page = edge_page_for(ctx.edge, url, rid, {"analysis": {"open": True, "tab": "stimulus"}})
        try:
            page.wait_for("document.querySelectorAll('#analysis .an-tab').length > 0", 20)
            tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
            require(tabs == [t for t in TABS if t != "stimulus"], f"the tabs without the switch are {tabs}")
            selected = page.evaluate("(document.querySelector('#analysis .an-tab[aria-selected=true]') || {}).id")
            require(selected and selected != "an-tab-stimulus", f"the drawer saved on the Stimulus tab opened {selected!r}")
            require(page.evaluate("document.querySelector('#an-panel-stimulus')") is None, "a panel of the Stimulus tab is in the page")
            session = json.loads(child_get(f"api/rec/{rid}/session")[1])
            require("stimulus" not in session["features"], f"the session lists {session['features']}")
            for tab in tabs:
                tap_plain(page, f"#an-tab-{tab}")
                time.sleep(0.3)
            seen = requests_seen(page)
            mine = [u for u in seen if re.search(r"stimulus", u)]
            require(not mine, f"without the switch the page asked for {mine}")
            no_incidents(page)
        finally:
            page.close()
        # the files of the feature are not served by that program either: the presenter page, its two scripts, the tab's script and the two style sheets answer 404
        for name in ("stimulus/present.html", "stimulus/present.js", "stimulus/stimulus_core.js", "js/stimulus.js", "css/stimulus.css", "css/stimulus_present.css", "STIMULUS/Present.html"):
            status, _ = child_get("static/" + name)
            require(status == 404, f"without the switch static/{name} answers {status}")
        require(child_get("static/js/analysis.js")[0] == 200, "the program without the switch does not serve its own scripts")
        # nothing was made in the folders of that program
        require(list(off_home.iterdir()) == [] and list(off_notes.iterdir()) == [], f"the program without the switch made {list(off_home.iterdir())} and {list(off_notes.iterdir())}")
    finally:
        try:
            child.stdin.close()
        except OSError:
            pass
        try:
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
        err = child.stderr.read()
    require(err.strip() == "", f"the program without the switch wrote to its console: {err[:400]!r}")
    return (f"a fresh program without the switch imported none of the feature's modules, lists no 'stimulus' feature, answers 404 to its routes, shows {len(TABS) - 1} tabs, falls back from a saved Stimulus tab, "
            f"requests nothing with 'stimulus' in it, writes nothing to its folders and says nothing on its console; it does not serve the presenter page or any other file of the feature (404)")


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


def layout_rows(page: "cdp.Page") -> dict:
    page.evaluate(FOCUS_OUT)
    time.sleep(0.9)
    problems = page.evaluate(shell.CLIPPING)
    lay = page.evaluate(shell.LAYOUT, await_promise=True)
    rows = {r["id"]: r for r in lay["rows"]}
    failed = [f"{r['name']}: {r['got']} (need {r['need']})" for r in lay["rows"] if not r["ok"]]
    require(not problems["problems"] and not failed, "; ".join(problems["problems"] + failed))
    return rows


def story_layout(ctx: Ctx):
    """The drawer at 1093 x 614 at 125 % with EIGHT tabs: number, order and labels; the targets of selftest/layout.js on every tab, and on the Stimulus tab with a run chosen, the sentence beside
    the tick box, the study editor and the timing check open."""
    world = ctx.recordings()
    run_id = ctx.real_run()["run_id"]
    rid = ctx.rids["now"]                                                                 # (the first recording has the made-up database: the layout targets judge the map too)
    page = viewer(ctx.edge, world, rid, size=SIZE, scale=DPR)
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
            if tab == "stimulus":
                page.wait_for(TAB_READY, 30)
            rows = layout_rows(page)
            require(rows["drawer-tabs"]["got"].startswith(f"{len(TABS)} tabs"), f"{tab}: {rows['drawer-tabs']['got']}")
            lines[tab] = rows["drawer-tabs"]["got"]
        # the Stimulus tab with everything open: a run, the confirmation sentence, the editor, the timing check
        run_button(page, run_id)
        preview_ready(page)
        tap(page, f"{P} details.st-edit summary")
        tap(page, f"{P} button", "Start from the example")
        tap(page, f"{P} button", "Timing check ...")
        page.wait_for(f"!document.querySelector('{P} .st-box').hidden", 5)
        rows = layout_rows(page)
        body = page.evaluate("(() => { const b = document.querySelector('#analysis .an-body'); const p = document.querySelector('#analysis').getBoundingClientRect(); return {sw: b.scrollWidth, cw: b.clientWidth, sh: b.scrollHeight, ch: b.clientHeight, drawer: p.width}; })()")
        require(body["sw"] <= body["cw"] + 1, f"the Stimulus tab with a run, the editor and the timing check open is {body['sw']} px wide in a body of {body['cw']} px")
        require(body["sh"] > body["ch"], f"premise: the tab should need scrolling ({body})")
        wide = page.evaluate(f"[...document.querySelectorAll('{P} *')].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === 'visible' && e.getBoundingClientRect().right > document.querySelector('#analysis').getBoundingClientRect().right + 1).length")
        require(wide == 0, f"{wide} elements of the Stimulus tab stick out of the drawer")
        wording = tab_wording(page, "layout")
        no_incidents(page)
        return (f"window {metrics}, the drawer {body['drawer']:.0f} px: tabs {[t[0] for t in tabs]} ({lines['stimulus']}); all targets of layout.js met on every tab and on the Stimulus tab with a run, "
                f"the editor and the timing check open ({rows['drawer-body']['got']} for the open tool); {wording}")
    finally:
        page.close()


def story_colours(ctx: Ctx, scheme: str, forced: bool):
    """The Stimulus tab with a run chosen in dark and forced colours: text and background differ, forced colours use the system colours, nothing is blocked."""
    world = ctx.recordings()
    run_id = ctx.real_run()["run_id"]
    page = viewer(ctx.edge, world, ctx.rids["now"], scheme=scheme, forced=forced, prefs={"analysis": {"open": True, "tab": "stimulus"}})
    try:
        page.wait_for(TAB_READY, 30)
        run_button(page, run_id)
        preview_ready(page)
        r = page.evaluate(r"""(() => { const probe = (css, prop) => { const d = document.createElement('div'); d.style[prop] = css; document.body.appendChild(d); const v = getComputedStyle(d)[prop]; d.remove(); return v; };
          const q = getComputedStyle(document.querySelector('#an-panel-stimulus .st-lead')); const btn = getComputedStyle(document.querySelector('#an-panel-stimulus .st-primary'));
          return { forced: matchMedia('(forced-colors: active)').matches, dark: matchMedia('(prefers-color-scheme: dark)').matches, color: q.color, bg: getComputedStyle(document.querySelector('#analysis')).backgroundColor,
                   buttonColor: btn.color, buttonBg: btn.backgroundColor, canvas: probe('Canvas', 'backgroundColor'), canvasText: probe('CanvasText', 'color') }; })()""")
        require(r["forced"] is forced, f"media: {r}")
        if scheme == "dark":
            require(r["dark"] is True, f"the page is not in dark colours: {r}")
        require(r["color"] != r["bg"], f"text and background have the same colour: {r}")
        require(r["buttonColor"] != r["buttonBg"], f"the text of the main button and its background have the same colour: {r}")
        if forced:
            require(r["bg"] == r["canvas"] and r["color"] == r["canvasText"], f"forced colours: the drawer is not on Canvas or the text not in CanvasText: {r}")
        if ctx.shots:
            page.screenshot(str(ctx.shots / f"stimulus_{'forced' if forced else scheme}.png"))
        wording = tab_wording(page, f"colours {scheme}")
        no_incidents(page)
        return f"{'forced colours' if forced else scheme + ' colours'}: text {r['color']} on {r['bg']}; {wording}"
    finally:
        page.close()


def run_real(ctx: Ctx, edge_path: str, report: Report):
    print(f"\n== the real program, {SIZE[0]} x {SIZE[1]} at {int(DPR * 100)} % ==", flush=True)
    report.run("real: the presenter runs a short study through the real routes; the log, both files and the presenter's own copy are read back", story_presenter, ctx)
    report.run("real: the tab maps that run on the PC-clock basis: nothing before the button, the notes against the oracle, one real Ctrl+Z, adding again, Remove", story_map_real_run, ctx)
    report.run("real: 'Open a saved run file' with the presenter's copy (no second run) and a hand-written file", story_saved_run_file, ctx)
    report.run("real: the hand-written run onto three recordings (all inside; one before and one partly inside; all after), numbers worked out by hand", story_map_hand_written_run, ctx)
    report.run("real: the flash basis with real clicks on the playhead's frame: marks, spread, notes", story_flash_basis, ctx)
    report.run("real: with the feature on, nothing of the tab is requested while another tab is open", story_lazy_and_switch, ctx)
    report.run("real: the tab hands a study to the presenter in a real second window (the handshake between the two windows)", story_study_handed_to_presenter, ctx)
    report.run("real: SWITCHED OFF (a fresh program without the switch): no tab, no request, a saved drawer opens another tab, the presenter says GazeWake does not answer", story_switched_off, ctx)
    report.run("real: the drawer at 1093 x 614 at 125 % with eight tabs: the layout targets on every tab and with the editor and the timing check open", story_layout, ctx)
    report.run("real: dark colours", story_colours, ctx, "dark", False)
    report.run("real: forced colours (Windows high contrast)", story_colours, ctx, "light", True)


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
    tmp = Path(tempfile.mkdtemp(prefix="gazewake stimulus selftest "))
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
                ctx = Ctx(edge, args.clip, tmp, shots)
                try:
                    run_real(ctx, args.edge, report)
                finally:
                    for w in (ctx.presenter_world, ctx.world):
                        if w is not None:
                            w.close()
            passed = sum(1 for _, good, _ in report.rows if good)
            print(f"\n  {passed} of {len(report.rows)} stories of the real program passed")
            ok = ok and report.ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(HOME, ignore_errors=True)
    print("\nALL PASSED" if ok else "\nSOMETHING FAILED")
    for line in FAILED:                                          # the tables above are long: the checks that failed are named again, last
        print(f"FAILED CHECK: {line}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
