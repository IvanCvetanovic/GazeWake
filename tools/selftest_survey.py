"""Developer check of the "Survey" tab of the analysis drawer (browser self-test; everything is made up).

    python -I -B -X utf8 tools/selftest_survey.py --clip "<folder>/clip90.mp4" [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--only <part of a name>]
    python -I -B -X utf8 tools/selftest_survey.py --clip "<folder>/clip90.mp4" --pages-only | --real-only      # only the cases of the page | only the real program
    python -I -B -X utf8 tools/selftest_survey.py --clip "<folder>/clip90.mp4" --shots <folder>               # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when --clip is not given).
--size is the INNER size of the page (1093 x 614 is a 1366 x 768 screen at 125 %, where the analysis drawer is 393 px wide); --dpr the display scaling (default 1.25).
What happens:
  * the REAL GazeWake server is started (loopback only, self-test mode) over four made-up recordings in the study folder layout (a date folder, then P01, P02 ..., then
    eyetracker), each with the synthetic clip as its video, and an empty throw-away notes folder;
  * PART 1, the cases of the page. Headless Microsoft Edge opens gazewake/web/selftest/survey.html (light, dark and Windows high-contrast colours), which runs the cases of
    survey_cases.js (the tab against a FAKE server inside the page, so that every answer, delay and failure is under the case's control) and posts the result to
    api/selftest. This script prints a PASS / FAIL table and checks the wording of every text the tab showed with tests/contract.py;
  * PART 2, the REAL program. Edge opens the real viewer page (/?rid=...) at the size above, and for each story the real server answers the real routes:
      - opening the tab creates nothing on disk; "Create the example" (a real click) writes exactly surveys/walk_comfort.toml and nothing else;
      - REAL KEY PRESSES in the tab. Outside the tab the arrow keys step the video, End and Home seek, a digit and the letter A make a mark, Delete removes the chosen mark, G and
        S switch the gaze and the sound (the control: they all do something). On a focused scale choice inside the tab the same keys do none of it: no mark is made or removed,
        the playhead stays, nothing is saved from a key, the answer chosen with the arrow keys is the one worked out by hand; typing digits and the letters a, g, s, m in the
        number box and the text box changes nothing outside them; M and Escape still close the drawer;
      - the whole flow with real clicks: an answer at a moment (the time of the playhead when the sheet opens), answers after the walk, Jump to this moment, Edit, Delete,
        both downloads in both styles saved by real clicks (byte for byte what the server writes, parsed in the page, cell by cell against rows worked out by hand), the answers
        after a reload;
      - a semicolon file with decimal commas through the import wizard: the file picked, the preview, the import, the same file again with a shift of one minute and "Replace
        the earlier import" (the count stays, the minute means move), a sentinel in a column that is not used never appears anywhere, the other participant's row is not imported;
      - a second window that saves first: the first window says "Saved elsewhere", nothing of its change was written, and the change can be made again;
      - nothing of the tab is requested while another tab is open; without the feature "survey" in the session there is no tab; the drawer with SEVEN tabs at 1093 x 614 at
        125 % meets every layout target on every tab and with a form, a sheet and an import preview open; dark and forced colours; no content security policy violation,
        uncaught error or unhandled promise failure on any page.
Edge runs with a throw-away profile and is stopped by its own process id. Exit code 0 = everything passed. GAZEWAKE_SELFTEST_WEB=<folder> serves that copy of gazewake/web
instead (used to prove that these checks fail on a damaged copy; unset it for a check of the real folder).
"""
import argparse
import csv
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402
import contract  # noqa: E402
import contract_survey as cv  # noqa: E402
import selftest_shell as shell  # noqa: E402  (LAYOUT, CLIPPING, READY, DRAWER: the way the shell check judges the layout)
import synthetic  # noqa: E402
from gazewake import library, routes, server  # noqa: E402

if os.environ.get("GAZEWAKE_SELFTEST_WEB"):
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

PAGE = "static/selftest/survey.html"
SIZE = (1093, 614)
DPR = 1.25
# the walks: (date folder YYMMDD, participant folder, seed of the made-up numbers). The library gives them in this order (by participant, then date)
WALKS = [("270720", "P01", 1), ("270721", "P02", 2), ("270720", "P03", 3), ("270721", "P04", 4)]
# the tabs of the drawer when the server has every feature, in order (written out here; the program's own list is never used to judge itself): SEVEN since the Survey tab
TABS = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"]
TAB_LABELS = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey"]
SID = "walk_comfort"
# the header of the long file, written out (the restore format of the import)
ANSWERS_HEADER = ["survey", "question_id", "question", "asked", "type", "start_video_s", "time_local", "answer", "answer_code", "skipped", "source", "status"]
Q_AIR = "Right now, how warm or cool is the air around you?"
Q_SHADE = "How much of the walk was in the shade?"
Q_REST = "Did you stop to rest during the walk?"
Q_WATER = "How much water did you drink during the walk?"
Q_TEXT = "Is there anything else you want to say about the walk?"
TYPED_TEXT = "shade made a good gas stop."                  # every shortcut letter of the player is in it: a (add a mark), g (gaze), s (sound), m (the drawer)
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
    """Four made-up recordings (video: the synthetic clip) scanned the way the program scans a study folder, and a throw-away notes folder that starts empty."""

    def __init__(self, clip: str, work: Path, walks=None, db: bool = False):
        walks = walks or WALKS
        work.mkdir(parents=True, exist_ok=True)
        os.environ["GAZEWAKE_TEST_CLIP"] = clip
        synthetic.SCENE_SIZE = (640, 480)                                  # the test clip is 640 x 480: the made-up gaze lives in the picture's own pixel space
        data, pts = synthetic.test_clip()
        seconds = round(pts[-1] / 1000 + 1)
        self.work = work
        self.exports = []
        for day, code, seed in walks:
            folder = work / "SampleWalks" / day / code / "eyetracker"
            folder.mkdir(parents=True)
            self.exports.append(synthetic.build_export_zip(folder / "export.zip", seconds=seconds, deflate=False, blink_cells="keep", seed=seed, video_bytes=data))
        if db:                                                                  # a made-up database (a route for the map) for the first recording
            synthetic.build_urban_heat_db(work / "urban_heat.sqlite", export=self.exports[0])
            self.entries = list(library.scan(str(work / "SampleWalks"), db_path=str(work / "urban_heat.sqlite")))
        else:
            self.entries = list(library.scan(str(work / "SampleWalks")))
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

    def put_json(self, rel: str, body: dict):
        status, answer = self.send_json("PUT", rel, body)
        require(status == 200, f"PUT {rel} answered {status}: {answer}")
        return answer

    def post_json(self, rel: str, body: dict):
        status, answer = self.send_json("POST", rel, body)
        require(status == 200, f"POST {rel} answered {status}: {answer}")
        return answer

    # ---- facts about a recording
    def session(self, rid: str) -> dict:
        return self.get_json(f"api/rec/{rid}/session")

    def t0_ns(self, rid: str) -> int:
        return int(self.session(rid)["t0_ns"])

    def duration_ms(self, rid: str) -> float:
        return float(self.session(rid)["duration_ms"])

    def doc(self, rid: str) -> dict:
        return self.get_json(f"api/rec/{rid}/survey")

    def answers(self, rid: str, sid: str = SID) -> list[dict]:
        return self.doc(rid)["surveys"].get(sid, {}).get("answers", [])

    def revision(self, rid: str) -> int:
        return self.doc(rid)["revision"]

    def marks(self, rid: str) -> list[dict]:
        """The annotations (marks) of a recording as the server holds them."""
        return self.get_json(f"api/rec/{rid}/annotations")["items"]

    # ---- the notes folder
    def notes_files(self) -> list[str]:
        """Every file and folder below the notes folder (folders with a closing slash), sorted."""
        out = []
        for p in sorted(self.notes.rglob("*")):
            rel = p.relative_to(self.notes).as_posix()
            out.append(rel + "/" if p.is_dir() else rel)
        return out

    def answer_files(self) -> list[str]:
        return [f for f in self.notes_files() if re.fullmatch(r"survey_answers_[0-9a-f]{16}\.json", f)]

    def ensure_example(self) -> str:
        """The example questionnaire is in the folder (made through the server when it is not); -> its text."""
        listing = self.get_json("api/survey/list")
        if not any(e["id"] == SID for e in listing["surveys"]):
            self.put_json(f"api/survey/{SID}", {"etag": None, "text": listing["example"]["text"]})
        return listing["example"]["text"]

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
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail[:2500] if not ok else detail[:700]}" if detail else ""), flush=True)

    def run(self, name: str, fn, *args):
        if self.only and not any(part in name.lower() for part in self.only):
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
MIN_CASES = 30                                           # (a run of every case has more than 30; a page that ran almost nothing is not a pass)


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
    problems += contract.check_hedged([t["text"] for t in texts], where="the texts of the Survey tab", only_interpreting=True)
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


def open_tab(page: "cdp.Page", tab: str):
    page.evaluate("document.activeElement && document.activeElement.blur(); document.body.focus()")
    if page.evaluate(shell.DRAWER) != "open":
        page.key("m", code="KeyM")
        page.wait_for(f"{shell.DRAWER} === 'open'", 5)
    tap(page, f"#an-tab-{tab}")
    page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 5)


def no_incidents(page: "cdp.Page"):
    incidents = page.evaluate("window.__incidents")
    require(incidents == [], f"incidents on the page: {incidents}")


P = "#an-panel-survey"
FORM_READY = f"!!document.querySelector('{P} .sv-form [data-q=air_now]') && document.querySelector('{P} .sv-status').dataset.state !== 'loading'"
PLAYHEAD = r"""(() => { const t = document.querySelector('.tp-video'); const m = t ? /^(?:(\d+):)?(\d+):(\d+)\.(\d{3})$/.exec(t.textContent.trim()) : null;
  return m ? (((+(m[1] || 0)) * 60 + (+m[2])) * 60 + (+m[3])) * 1000 + (+m[4]) : null; })()"""
STATE = """(() => ({ playhead: %s, gaze: (document.querySelector('.tool[data-tool=gaze]') || {getAttribute: () => null}).getAttribute('aria-pressed'),
  sound: (document.querySelector('.tp-sound-btn') || {getAttribute: () => null}).getAttribute('aria-pressed'), drawer: document.querySelector('#app').dataset.analysis,
  sheets: document.querySelectorAll('%s .sv-sheet').length }))()""" % (PLAYHEAD, P)
STATUS = f"(() => {{ const s = document.querySelector('{P} .sv-status'); return {{ state: s.dataset.state || '', text: s.textContent }}; }})()"
ACTIVE = "(() => { const a = document.activeElement; return a ? { tag: a.tagName.toLowerCase(), type: a.type || '', value: a.value === undefined ? '' : String(a.value), inSheet: !!a.closest('.sv-sheet') } : null; })()"
CHECKED_IN = "(() => { const c = document.querySelector('%s'); return c ? c.value : null; })()"
# every piece of text a person can read in the tab: text nodes and the aria-label / title / placeholder of every element
TAB_TEXTS = """(() => { const root = document.querySelector('#an-panel-survey'); const out = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); for (let n = w.nextNode(); n; n = w.nextNode()) { const t = n.nodeValue.replace(/\\s+/g, ' ').trim(); if (t) out.push(t); }
  for (const e of root.querySelectorAll('*')) for (const a of ['aria-label', 'title', 'placeholder']) { const v = e.getAttribute(a); if (v) out.push(v.replace(/\\s+/g, ' ').trim()); }
  return out; })()"""
WHY = f"""(() => ({{ status: {STATUS}, errors: [...document.querySelectorAll('{P} .sv-error')].filter((e) => !e.hidden).map((e) => e.textContent),
  sheets: document.querySelectorAll('{P} .sv-sheet').length, active: document.activeElement ? document.activeElement.tagName : null }}))()"""
# the box group "Earlier imports in this recording" of the wizard: the statements in %s run with `f` the fieldset (a value is returned by `return`); null when there is none
EARLIER_FIELDSET = """(() => { const f = [...document.querySelectorAll('%s fieldset')].find((x) => x.querySelector('legend') && x.querySelector('legend').textContent === 'Earlier imports in this recording');
  if (!f) return null; %s; })()"""
LIST_ROWS = """[...document.querySelectorAll('#an-panel-survey .sv-list .sv-answer')].map((li) => ({ id: li.dataset.id, q: li.querySelector('.sv-answer-q').textContent,
  v: li.querySelector('.sv-answer-v').textContent, meta: li.querySelector('.sv-answer-meta').textContent, flag: li.dataset.flag,
  buttons: [...li.querySelectorAll('button')].filter((b) => !b.hidden).map((b) => b.textContent.trim()) }))"""
# fetch a file from the server in the page and parse it there: the byte order mark, the rows of a CSV file (a small parser written for this check)
PARSE_IN_PAGE = """(async (path, delimiter) => {
  const r = await fetch(path);
  const buf = new Uint8Array(await r.arrayBuffer());
  const out = { status: r.status, type: r.headers.get('content-type'), bytes: buf.length };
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
    """The wording lint of tests/contract.py over everything the open Survey tab shows."""
    texts = [{"text": t, "where": where} for t in page.evaluate(TAB_TEXTS)]
    require(len(texts) > 20, f"only {len(texts)} texts were read from the tab")
    problems = lint_texts(texts)
    require(not problems, "; ".join(problems[:4]))
    return f"{len(texts)} texts, no banned word"


def state(page: "cdp.Page") -> dict:
    return page.evaluate(STATE)


def net_tail(page: "cdp.Page", n: int = 30) -> list[str]:
    """The last `n` answers of the server to this page (method of the request, address without the secret, status): what the page was told."""
    page.pump(0.2)
    sent = {e["params"]["requestId"]: e["params"]["request"] for e in page.events if e["method"] == "Network.requestWillBeSent"}
    out = []
    for e in page.events:
        if e["method"] == "Network.responseReceived":
            r = e["params"]["response"]
            req = sent.get(e["params"]["requestId"], {})
            out.append(f"{req.get('method', '?')} {re.sub(r'^.*?/t/[^/]+/', '/', r['url'])} {r['status']}")
    return out[-n:]


def wait_until(fn, what: str, timeout: float = 15.0, every: float = 0.1, page: "cdp.Page | None" = None):
    """Asks `fn` (a Python function) until it answers with something that is not false or None; the answer. Else a Check that names `what` (and, with `page`, what the tab says)."""
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            if page:
                page.evaluate(SETTLED, await_promise=True)                                  # (the server has it; the tab may still be drawing the answer)
            return last
        time.sleep(every)
    raise Check(f"timed out waiting for {what} (last answer {last!r})" + (f"; the tab: {page.evaluate(WHY)}; the last requests: {net_tail(page)}" if page else ""))


def block(q: str) -> str:
    return f"{P} .sv-form [data-q={q}]"


TAP_POINT = """(() => { const want = %s; const e = [...document.querySelectorAll(%s)].find((n) => want === null || n.textContent.trim() === want);
  if (!e) return null; e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2; const at = document.elementFromPoint(x, y);
  const ok = !!at && (at === e || e.contains(at) || (!!at.closest('label') && at.closest('label') === e.closest('label')));
  return { x, y, ok, covered: ok ? '' : (at ? at.tagName.toLowerCase() + '.' + at.className : 'nothing') }; })()"""


SETTLED = """(async () => { const s = document.querySelector('#an-panel-survey .sv-status'); const end = performance.now() + 20000;
  while (s && s.dataset.state === 'saving' && performance.now() < end) await new Promise((r) => setTimeout(r, 20));
  await new Promise((r) => setTimeout(r, 60)); return true; })()"""          # (a save has been answered and the tab has drawn the answer: the layout stands still)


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


def type_text(page: "cdp.Page", text: str):
    """Real key presses, one for each character (lower case letters, digits, space, point and comma)."""
    for ch in text:
        page.key(ch)


def not_obscured(page: "cdp.Page", selector: str) -> bool:
    """The element, scrolled into view the way the browser does it for a focus or a click ('nearest'), is what lies at its own centre (and not the bar that sticks to the top of the tab)."""
    return page.evaluate(f"""(() => {{ const e = document.querySelector({json.dumps(selector)}); e.scrollIntoView({{block: 'nearest'}}); const r = e.getBoundingClientRect();
      const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!at && (at === e || e.contains(at) || (!!at.closest('label') && at.closest('label').contains(e))); }})()""")


def checked_value(page: "cdp.Page", scope: str) -> str | None:
    return page.evaluate(CHECKED_IN % f"{scope} input[type=radio]:checked")


def set_file(page: "cdp.Page", selector: str, path: Path):
    """The file picker of the browser, answered over the protocol with a real file of the disk (the page then sees the file as if the person had chosen it)."""
    r = page.call("Runtime.evaluate", {"expression": f"document.querySelector({json.dumps(selector)})", "returnByValue": False})
    oid = r.get("result", {}).get("objectId")
    require(oid, f"there is no file box at {selector}")
    page.call("DOM.setFileInputFiles", {"files": [str(path)], "objectId": oid})


def hms_ms(ms: int) -> str:
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def vienna_offset_hours(utc: datetime) -> int:
    """The offset of Europe/Vienna on a date, from the rule itself (summer time from the last Sunday of March, 01:00 UTC, to the last Sunday of October, 01:00 UTC)."""
    def last_sunday(month: int) -> datetime:
        d = datetime(utc.year, month, 31, 1, tzinfo=timezone.utc)
        while d.weekday() != 6:
            d -= timedelta(days=1)
        return d
    return 2 if last_sunday(3) <= utc < last_sunday(10) else 1


def local_parts(t0_ns: int, t_ms: int, tz: str) -> tuple[str, str]:
    """(the clock time hh:mm:ss, the ISO text with offset) of the instant t0 + t_ms in the recording's zone; whole milliseconds, floored (worked out here from the rule)."""
    ns = t0_ns + t_ms * 1_000_000
    ms_total = ns // 1_000_000
    utc = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms_total)
    hours = 0 if tz == "UTC" else vienna_offset_hours(utc)
    local = utc + timedelta(hours=hours)
    off = "+00:00" if hours == 0 else f"+{hours:02d}:00"
    milli = ms_total % 1000
    iso = local.strftime("%Y-%m-%dT%H:%M:%S") + (f".{milli:03d}" if milli else "") + off
    return local.strftime("%H:%M:%S"), iso


def download(page: "cdp.Page", folder: Path, selector: str, text: str, name: str, timeout: float = 60) -> bytes:
    """A real click on a download button; the file the browser saves under `name` in `folder`."""
    page.allow_downloads(str(folder))
    tap(page, selector, text)
    target = folder / name
    end = time.time() + timeout
    while time.time() < end:
        if target.exists() and target.stat().st_size > 0 and not list(folder.glob("*.crdownload")):
            time.sleep(0.15)
            return target.read_bytes()
        time.sleep(0.1)
    raise Check(f"the browser saved no {name} (found: {sorted(p.name for p in folder.iterdir())}); status: {page.evaluate(STATUS)}")


def save_dir(tmp: Path) -> Path:
    """A new empty folder for one download (the browser would rename a second file of the same name)."""
    return Path(tempfile.mkdtemp(prefix="download", dir=tmp))


def rows_of(raw: bytes, style: str) -> list[list[str]]:
    require(raw[:3] == b"\xef\xbb\xbf", "the file has no byte order mark")
    return list(csv.reader(io.StringIO(raw[3:].decode("utf-8"), newline=""), delimiter=";" if style == "excel_de" else ","))


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: the stories
# ---------------------------------------------------------------------------------------------------------------------------------
def story_create(edge, world: World):
    """Opening the tab creates nothing; 'Create the example' (a real click) writes exactly one file, the example, and nothing else; the first answer makes the answers file."""
    rid = world.rids[0]
    require(world.notes_files() == [], f"premise: the notes folder is not empty: {world.notes_files()}")
    mark = len(world.srv.requests)
    page = viewer(edge, world, rid)
    try:
        open_tab(page, "survey")
        page.wait_for(f"!!document.querySelector('{P} .sv-empty') && !document.querySelector('{P} .sv-empty').hidden", 30)
        require(world.notes_files() == [], f"opening the tab made files: {world.notes_files()}")
        text = page.evaluate(f"document.querySelector('{P} .sv-empty').textContent")
        require("No questionnaire yet" in text and "Create the example" in text, f"the empty state says {text[:200]!r}")
        asked = [(m, p) for m, p in world.seen_since(mark) if "survey" in p and p.startswith("/api/")]
        require(set(asked) == {("GET", "/api/survey/list"), ("GET", f"/api/rec/{rid}/survey")}, f"the tab asked for {asked}")
        no_incidents(page)
        example = world.get_json("api/survey/list")["example"]["text"]
        tap(page, f"{P} .sv-empty button", "Create the example")
        page.wait_for(FORM_READY, 30)
        files = world.notes_files()
        require(files == ["surveys/", "surveys/walk_comfort.toml"], f"after 'Create the example' the notes folder holds {files}")
        require((world.notes / "surveys" / "walk_comfort.toml").read_bytes() == example.encode("utf-8"), "the file is not the text of the example byte for byte")
        require(not page.evaluate(f"!document.querySelector('{P} .sv-empty').hidden"), "the empty state is still shown")
        names = page.evaluate(f"[...document.querySelectorAll('{P} .sv-form [data-q]')].map((q) => q.dataset.q)")
        require(names == ["shade", "rest_stop", "water_dl", "comments", "air_now"], f"the form asks {names} (the questions asked once come first, then those at a moment)")
        require(world.doc(rid)["revision"] == 0 and world.answer_files() == [], "something was written by showing the form")
        no_incidents(page)
        return f"nothing on disk after a read; 'Create the example' wrote only surveys/walk_comfort.toml ({len(example)} characters, byte for byte the example); the form asks {len(names)} questions"
    finally:
        page.close()


def story_editor(edge, world: World):
    """The editor against the real routes: Check lists a problem at its line, 'Go to this line' puts the caret there, Save of a bad text writes nothing, Save of a good text writes the
    file exactly as typed, a file changed behind the page's back is a conflict that can be loaded, and Remove renames the file (it is never deleted)."""
    world.ensure_example()
    rid = world.rids[3]
    folder = world.notes / "surveys"
    bad = 'id = "tiny"\ntitle = \n'
    good = 'id = "tiny"\ntitle = "Tiny"\n\n[[question]]\nid = "ok"\ntext = "Is it fine?"\ntype = "yesno"\nwhen = "after"\n'
    ed = f"{P} .sv-edit"
    put_text = "(() => { const a = document.querySelector('%s textarea'); a.value = %s; a.dispatchEvent(new Event('input', { bubbles: true })); })()"
    page = viewer(edge, world, rid, prefs={"analysis": {"open": True, "tab": "survey"}})
    try:
        page.wait_for(FORM_READY, 30)
        before = world.notes_files()
        tap(page, f"{P} .sv-picker button", "New questionnaire")
        page.wait_for(f"document.querySelector('{ed}').open === true", 5)
        # a text with a problem on line 2: Check lists it, with its line, and writes nothing
        page.evaluate(put_text % (ed, json.dumps(bad)))
        tap(page, f"{ed} button", "Check")
        page.wait_for(f"document.querySelectorAll('{ed} .sv-errors li').length === 1", 10)
        listed = page.evaluate(f"document.querySelector('{ed} .sv-errors li').textContent")
        require(listed.startswith("Line 2"), f"the problem is listed as {listed!r} (the bad value is on line 2)")
        said = page.evaluate(f"document.querySelector('{ed} .sv-status').textContent")
        require(said == "1 problem found.", f"the editor says {said!r}")
        tap(page, f"{ed} .sv-errors button", "Go to this line")
        caret = page.evaluate(f"(() => {{ const a = document.querySelector('{ed} textarea'); return [a.selectionStart, document.activeElement === a]; }})()")
        require(caret == [len('id = "tiny"\n'), True], f"'Go to this line' left the caret at {caret} (line 2 starts 12 characters in)")
        require(world.notes_files() == before, "Check wrote something")
        # Save with the problem: the server refuses it, the page lists the problem again, no file is made
        tap(page, f"{ed} button", "Save questions")
        page.wait_for(f"(() => {{ const s = document.querySelector('{ed} .sv-status'); return s.dataset.state === 'error' && s.textContent !== '1 problem found.'; }})()", 10)
        require(page.evaluate(f"document.querySelectorAll('{ed} .sv-errors li').length") == 1, "the refused save lists no problem")
        require(world.notes_files() == before and [e["id"] for e in world.get_json("api/survey/list")["surveys"]] == ["walk_comfort"], "a text with a problem was saved")
        # a good text: Check says so, Save writes the file exactly as typed, the new questionnaire is chosen and its form is shown
        page.evaluate(put_text % (ed, json.dumps(good)))
        tap(page, f"{ed} button", "Check")
        page.wait_for(f"document.querySelector('{ed} .sv-status').textContent.startsWith('No problems found: 1 question')", 10)
        tap(page, f"{ed} button", "Save questions")
        wait_until(lambda: (folder / "tiny.toml").exists(), "tiny.toml to be written", 10)
        require((folder / "tiny.toml").read_bytes() == good.encode("utf-8"), "the file is not the text as typed, byte for byte")
        page.wait_for(f"!!document.querySelector('{P} .sv-form [data-q=ok]') && document.querySelector('{P} .sv-picker select').value === 'tiny'", 10)
        require(page.evaluate(f"document.querySelector('{ed} .sv-status').textContent") == "Saved. The questionnaire is in the list.", "the editor does not say that it saved")
        options = page.evaluate(f"[...document.querySelectorAll('{P} .sv-picker select option')].map((o) => [o.value, o.textContent])")
        require(options == [["tiny", "Tiny"], ["walk_comfort", "Comfort during and after the walk"]] or options == [["walk_comfort", "Comfort during and after the walk"], ["tiny", "Tiny"]], f"the picker lists {options}")
        # somebody changes the file in another program: the page's next save is a conflict, not an overwrite
        elsewhere = good + "# a note written in Notepad\n"
        (folder / "tiny.toml").write_text(elsewhere, encoding="utf-8", newline="")
        page.evaluate(put_text % (ed, json.dumps(good + "# a note written in the page\n")))
        tap(page, f"{ed} button", "Save questions")
        page.wait_for(f"document.querySelector('{ed} .sv-status').textContent.startsWith('The questionnaire file was changed outside GazeWake')", 10)
        require((folder / "tiny.toml").read_text(encoding="utf-8") == elsewhere, "the page overwrote a file that was changed elsewhere")
        tap(page, f"{ed} button", "Load the newer file")
        page.wait_for(f"document.querySelector('{ed} textarea').value === {json.dumps(elsewhere)}", 10)
        # Remove asks first, then renames the file
        tap(page, f"{ed} button", "Remove this questionnaire")
        tap(page, f"{ed} button", "Yes, remove it")
        wait_until(lambda: not (folder / "tiny.toml").exists() and (folder / "tiny.toml.removed").exists(), "tiny.toml to be renamed", 10)
        require((folder / "tiny.toml.removed").read_text(encoding="utf-8") == elsewhere, "the removed file is not kept as it was")
        page.wait_for(f"!!document.querySelector('{P} .sv-form [data-q=air_now]') && !document.querySelector('{P} .sv-form [data-q=ok]')", 10)
        require([e["id"] for e in world.get_json("api/survey/list")["surveys"]] == ["walk_comfort"], "the removed questionnaire is still listed")
        no_incidents(page)
        return ("Check listed the problem at line 2 and 'Go to this line' put the caret at character 12; the refused save wrote nothing; the good text was written byte for byte and chosen; "
                "a file changed in another program was not overwritten, and 'Load the newer file' showed it; Remove asked first and renamed the file to tiny.toml.removed")
    finally:
        page.close()


def story_keys(edge, world: World):
    """Real key presses. OUTSIDE the tab the arrow keys, End, Home, a digit, A, Delete, G and S act (the control); on a focused scale choice INSIDE the tab they do not."""
    rid = world.rids[2]
    world.ensure_example()
    page = viewer(edge, world, rid, t=20)
    try:
        page.wait_for(f"({PLAYHEAD}) === 20000", 30)
        open_tab(page, "survey")
        page.wait_for(FORM_READY, 30)
        duration = world.duration_ms(rid)
        # ---- the control: the same keys with the focus outside the tab
        page.evaluate("document.activeElement.blur(); document.body.focus()")
        s0 = state(page)
        require(s0["playhead"] == 20000 and s0["gaze"] == "true" and s0["drawer"] == "open", f"premise: {s0}")
        page.key("ArrowRight")
        page.wait_for(f"({PLAYHEAD}) > 20000", 5)
        stepped = state(page)["playhead"]
        require(0 < stepped - 20000 < 200, f"ArrowRight outside the tab should step one frame, the playhead went from 20000 to {stepped}")
        page.key("End")
        page.wait_for(f"({PLAYHEAD}) > {duration - 1000}", 5)
        page.key("Home")
        page.wait_for(f"({PLAYHEAD}) === 0", 5)
        for _ in range(20):
            page.key("ArrowRight", modifiers=8)                                                       # Shift + Arrow: one second forward
        page.wait_for(f"({PLAYHEAD}) === 20000", 10)
        page.key("1", code="Digit1")
        wait_until(lambda: len(world.marks(rid)) == 1, "the digit 1 outside the tab to make a mark", 10)
        page.key("a")
        wait_until(lambda: len(world.marks(rid)) == 2, "the letter A outside the tab to make a mark", 10)
        page.key("Delete")
        wait_until(lambda: len(world.marks(rid)) == 1, "Delete outside the tab to remove the chosen mark", 10)
        page.key("g")
        page.wait_for("document.querySelector('.tool[data-tool=gaze]').getAttribute('aria-pressed') === 'false'", 5)
        page.key("g")
        page.wait_for("document.querySelector('.tool[data-tool=gaze]').getAttribute('aria-pressed') === 'true'", 5)
        page.key("s")
        try:                                                                                          # (the control must work, or "S does nothing inside the tab" proves nothing)
            page.wait_for("document.querySelector('.tp-sound-btn').getAttribute('aria-pressed') === 'true'", 5)
        except cdp.CdpError:
            raise Check("premise: the key S outside the tab did not switch the sound on, so the same key inside the tab could not be judged") from None
        page.key("s")
        page.wait_for("document.querySelector('.tp-sound-btn').getAttribute('aria-pressed') === 'false'", 5)
        page.key("a")                                                                                 # a mark that is chosen again, for the Delete key inside the tab
        wait_until(lambda: len(world.marks(rid)) == 2, "the second A outside the tab to make a mark", 10)
        files_before = world.notes_files()
        marks_before = world.marks(rid)
        mark = len(world.srv.requests)
        require(any(re.fullmatch(r"annotations_[0-9a-f]{16}\.json", f) for f in files_before), f"premise: files {files_before}")
        answer_files_before = set(world.answer_files())
        # ---- inside the tab: open the sheet of the scale question with a real click
        s1 = state(page)
        require(s1["playhead"] == 20000 and s1["gaze"] == "true" and s1["sound"] == "false", f"premise: {s1}")
        tap(page, f"{block('air_now')} button", "Answer at this moment")
        page.wait_for(f"!!document.querySelector('{block('air_now')} .sv-sheet')", 5)
        moment = page.evaluate(f"document.querySelector('{block('air_now')} .sv-sheet-time').textContent")
        require(moment.startswith("Moment: 00:20.000 in the video ("), f"the sheet took the moment {moment!r}")
        active = page.evaluate(ACTIVE)
        require(active == {"tag": "input", "type": "radio", "value": "-3", "inSheet": True}, f"the focus after opening the sheet is {active}")
        # arrows: -3 -> -2 (Right) -> -1 (Right) -> 0 (Right) -> 1 (Down) -> 0 (Left): the answer worked out by hand is 0
        for key in ("ArrowRight", "ArrowRight", "ArrowRight", "ArrowDown", "ArrowLeft"):
            page.key(key)
        chosen = checked_value(page, f"{block('air_now')} .sv-sheet")
        require(chosen == "0", f"five arrow presses from -3 should leave 0 chosen, the sheet has {chosen!r}")
        require(page.evaluate(ACTIVE)["value"] == "0", "the focus is not on the chosen choice")
        # the keys that must not leave the tab: Home, End, Page Up, Page Down, digits, Delete, A, G, S
        for key, code in (("Home", ""), ("End", ""), ("PageUp", ""), ("PageDown", ""), ("1", "Digit1"), ("3", "Digit3"), ("0", "Digit0"), ("7", "Digit7"), ("Delete", ""),
                          ("a", ""), ("g", ""), ("s", "")):
            page.key(key, code=code)
        time.sleep(1.6)                                                                               # (longer than the delay with which a mark is saved)
        s2 = state(page)
        require(s2["playhead"] == 20000, f"keys in the tab moved the playhead to {s2['playhead']}")
        require(s2["gaze"] == "true" and s2["sound"] == "false", f"keys in the tab switched the gaze or the sound: {s2}")
        require(s2["drawer"] == "open" and s2["sheets"] == 1, f"keys in the tab changed the drawer or the sheet: {s2}")
        require(world.marks(rid) == marks_before, f"keys in the tab changed the marks: {world.marks(rid)} (before: {marks_before})")
        require(checked_value(page, f"{block('air_now')} .sv-sheet") == "0", "keys in the tab moved the chosen answer")
        writes = [(m, p) for m, p in world.seen_since(mark) if m != "GET"]
        require(not writes, f"keys in the tab made the server write: {writes}")
        require(world.notes_files() == files_before and world.revision(rid) == 0, "a key press made or changed a file")
        # typing in the number box and in the text box: digits, the point and the shortcut letters stay in the box
        require(not_obscured(page, f"{block('water_dl')} input[type=number]"), "the number box, scrolled into view from above, lies under the bar that sticks to the top of the tab")
        tap(page, f"{block('water_dl')} input[type=number]")
        type_text(page, "2.5")
        typed = page.evaluate(f"document.querySelector('{block('water_dl')} input[type=number]').value")
        require(typed == "2.5", f"the number box holds {typed!r}, not what was typed; the focus is {page.evaluate(ACTIVE)}")
        tap(page, f"{block('comments')} textarea")
        type_text(page, TYPED_TEXT)
        typed = page.evaluate(f"document.querySelector('{block('comments')} textarea').value")
        require(typed == TYPED_TEXT, f"the text box holds {typed!r}, not what was typed; the focus is {page.evaluate(ACTIVE)}")
        time.sleep(1.2)
        s3 = state(page)
        require(s3["playhead"] == 20000 and s3["gaze"] == "true" and s3["sound"] == "false" and s3["drawer"] == "open", f"typing changed something outside the boxes: {s3}")
        require(world.marks(rid) == marks_before, "typing made or removed a mark")
        # M and Escape still belong to the drawer
        tap(page, f"{block('air_now')} .sv-sheet input[type=radio][value='0']")
        page.key("m")
        page.wait_for(f"{shell.DRAWER} === 'closed'", 5)
        page.key("m")
        page.wait_for(f"{shell.DRAWER} === 'open'", 5)
        tap(page, f"{block('air_now')} .sv-sheet input[type=radio][value='0']")
        page.key("Escape")
        page.wait_for(f"{shell.DRAWER} === 'closed'", 5)
        page.key("m")
        page.wait_for(f"{shell.DRAWER} === 'open'", 5)
        page.wait_for(f"document.querySelector('#an-tab-survey').getAttribute('aria-selected') === 'true'", 5)
        require(state(page)["sheets"] == 1, "closing and opening the drawer lost the sheet")
        # save the answer with a real click: the moment is the one taken when the sheet opened
        tap(page, f"{block('air_now')} .sv-sheet button", "Save answer")
        got = wait_until(lambda: world.answers(rid), "the answer to be saved", 10, page=page)
        require([(a["q"], a["t_ms"], a["v"], a["src"]) for a in got] == [("air_now", 20000.0, 0, "viewer")], f"the saved answers are {got}")
        require(len(set(world.answer_files()) - answer_files_before) == 1 and world.marks(rid) == marks_before, "the first save should make exactly one answers file and no mark")
        no_incidents(page)
        return (f"outside the tab: arrow = one frame ({stepped - 20000:.0f} ms), End, Home, Shift+arrow, digit 1 and A make marks, Delete removes one, G and S switch; "
                f"inside the tab on a focused choice: the same keys + PageUp/PageDown change nothing and write nothing; five arrows chose 0 as worked out; typed digits and a g s m stay in the boxes; "
                f"M and Escape close the drawer; the saved answer is air_now 0 at 20000 ms")
    finally:
        page.close()


def story_flow(edge, world: World, tmp: Path):
    """The whole flow with real clicks: answers at two moments and after the walk, Jump, Edit, Delete, both files in both styles, then a reload."""
    rid = world.rids[0]
    world.ensure_example()
    t0 = world.t0_ns(rid)
    tz = world.session(rid)["tz"]
    require(world.answers(rid) == [] and world.revision(rid) == 0, "premise: the first recording has answers")
    answer_files_before = set(world.answer_files())
    page = viewer(edge, world, rid, t=12.5)
    try:
        page.wait_for(f"({PLAYHEAD}) === 12500", 30)
        open_tab(page, "survey")
        page.wait_for(FORM_READY, 30)
        # ---- an answer at a moment: the playhead is at 12.5 s; five presses of the right arrow from -3 give 2
        tap(page, f"{block('air_now')} button", "Answer at this moment")
        page.wait_for(f"!!document.querySelector('{block('air_now')} .sv-sheet')", 5)
        for _ in range(5):
            page.key("ArrowRight")
        require(checked_value(page, f"{block('air_now')} .sv-sheet") == "2", "five arrows from -3 should give 2")
        tap(page, f"{block('air_now')} .sv-sheet button", "Save answer")
        wait_until(lambda: len(world.answers(rid)) == 1, "the first answer", 10, page=page)
        # ---- a second moment: Home, then Shift + right arrow three times is 3 s; the choice -3 is clicked
        page.evaluate("document.activeElement.blur(); document.body.focus()")
        page.key("Home")
        for _ in range(3):
            page.key("ArrowRight", modifiers=8)
        page.wait_for(f"({PLAYHEAD}) === 3000", 10)
        tap(page, f"{block('air_now')} button", "Answer at this moment")
        page.wait_for(f"!!document.querySelector('{block('air_now')} .sv-sheet')", 5)
        require("Moment: 00:03.000 in the video (" in page.evaluate(f"document.querySelector('{block('air_now')} .sv-sheet-time').textContent"), "the second sheet has another moment")
        tap(page, f"{block('air_now')} .sv-sheet label.sv-scale-opt", "-3")
        tap(page, f"{block('air_now')} .sv-sheet button", "Save answer")
        try:
            got = wait_until(lambda: len(world.answers(rid)) == 2 and world.answers(rid), "the second answer", 10, page=page)
        except Check as e:
            air_text = page.evaluate("document.querySelector('" + block("air_now") + "').innerText.slice(0, 500)")
            raise Check(f"{e}; the server holds {[(a['q'], a['t_ms'], a['v']) for a in world.answers(rid)]}; the block: {air_text!r}") from None
        require(sorted((a["t_ms"], a["v"]) for a in got) == [(3000.0, -3), (12500.0, 2)], f"the answers at a moment are {[(a['t_ms'], a['v']) for a in got]}")
        # ---- the questions asked once: a click on a choice, on Yes, typing a number, typing text; a Save answer for each
        tap(page, f"{block('shade')} label.sv-choice", "Most of it")
        tap(page, f"{block('shade')} .sv-actions button", "Save answer")
        wait_until(lambda: any(a["q"] == "shade" for a in world.answers(rid)), "the shade answer", 10, page=page)
        tap(page, f"{block('rest_stop')} label.sv-choice", "Yes")
        tap(page, f"{block('rest_stop')} .sv-actions button", "Save answer")
        wait_until(lambda: any(a["q"] == "rest_stop" for a in world.answers(rid)), "the rest answer", 10, page=page)
        tap(page, f"{block('water_dl')} input[type=number]")
        type_text(page, "2.5")
        tap(page, f"{block('water_dl')} .sv-actions button", "Save answer")
        wait_until(lambda: any(a["q"] == "water_dl" for a in world.answers(rid)), "the water answer", 10, page=page)
        tap(page, f"{block('comments')} textarea")
        type_text(page, TYPED_TEXT)
        tap(page, f"{block('comments')} .sv-actions button", "Save answer")
        wait_until(lambda: any(a["q"] == "comments" for a in world.answers(rid)), "the text answer", 10, page=page)
        by_q = {}
        for a in world.answers(rid):
            by_q.setdefault(a["q"], []).append(a)
        require(by_q["shade"][0]["v"] == "Most of it" and by_q["shade"][0]["t_ms"] is None, f"shade: {by_q['shade']}")
        require(by_q["rest_stop"][0]["v"] is True and by_q["water_dl"][0]["v"] == 2.5 and by_q["comments"][0]["v"] == TYPED_TEXT, f"answers: {by_q}")
        require(all(a["src"] == "viewer" and a["status"] == "ok" for a in world.answers(rid)), "an answer is not marked as typed in the viewer, or does not fit")
        require(world.revision(rid) == 6, f"six saves should give revision 6, not {world.revision(rid)}")
        no_incidents(page)
        # ---- Jump to this moment: the playhead only
        page.evaluate("document.activeElement.blur(); document.body.focus()")
        page.key("Home")
        page.wait_for(f"({PLAYHEAD}) === 0", 5)
        rows = page.evaluate(LIST_ROWS)
        air = [r for r in rows if r["q"] == Q_AIR]
        require([r["v"] for r in air] == ["-3", "2"] and "00:03.000 in the video (" in air[0]["meta"] and "00:12.500 in the video (" in air[1]["meta"], f"the list of moments is {air}")
        clock_text, _iso = local_parts(t0, 12500, tz)
        require(f"00:12.500 in the video ({clock_text} on the clock)" in air[1]["meta"], f"the clock time of 12.5 s should be {clock_text}: {air[1]['meta']}")
        mark = len(world.srv.requests)
        tap(page, f"{P} .sv-answer[data-id='{air[1]['id']}'] button", "Jump to this moment")
        page.wait_for(f"({PLAYHEAD}) === 12500", 5)
        require(not [x for x in world.seen_since(mark) if x[0] != "GET"], "Jump wrote something")
        require(len(world.marks(rid)) == 0, "Jump made a mark")
        # ---- Edit: the answer at 12.5 s (the sheet has THAT moment although the playhead is elsewhere), one arrow to the left makes 2 into 1
        page.evaluate("document.activeElement.blur(); document.body.focus()")
        page.key("Home")
        page.wait_for(f"({PLAYHEAD}) === 0", 5)
        tap(page, f"{P} .sv-answer[data-id='{air[1]['id']}'] button", "Edit")
        page.wait_for(f"!!document.querySelector('{block('air_now')} .sv-sheet')", 5)
        sheet_time = page.evaluate(f"document.querySelector('{block('air_now')} .sv-sheet-time').textContent")
        require(sheet_time.startswith("Moment: 00:12.500 in the video ("), f"the edit sheet has the moment {sheet_time!r}")
        require(checked_value(page, f"{block('air_now')} .sv-sheet") == "2", "the edit sheet does not hold the saved answer")
        page.key("ArrowLeft")
        tap(page, f"{block('air_now')} .sv-sheet button", "Save change")
        got = wait_until(lambda: [a for a in world.answers(rid) if a["id"] == air[1]["id"] and a["v"] == 1], "the edited answer", 10, page=page)
        require(got[0]["t_ms"] == 12500.0 and len([a for a in world.answers(rid) if a["q"] == "air_now"]) == 2, f"after the edit: {world.answers(rid)}")
        # Edit of a question asked once: another choice by the keyboard of the page (click), then Save answer
        tap(page, f"{P} .sv-answer[data-id='{by_q['shade'][0]['id']}'] button", "Edit")
        page.wait_for(f"document.querySelector('{block('shade')}').dataset.answered === 'true'", 5)
        tap(page, f"{block('shade')} label.sv-choice", "Almost all of it")
        tap(page, f"{block('shade')} .sv-actions button", "Save answer")
        wait_until(lambda: [a for a in world.answers(rid) if a["q"] == "shade" and a["v"] == "Almost all of it"], "the edited shade answer", 10, page=page)
        # ---- Delete: asks first; the answer at 3 s goes
        gone_id = air[0]["id"]
        tap(page, f"{P} .sv-answer[data-id='{gone_id}'] button", "Delete")
        tap(page, f"{P} .sv-answer[data-id='{gone_id}'] button", "Yes, delete")
        wait_until(lambda: not [a for a in world.answers(rid) if a["id"] == gone_id], "the deleted answer to be gone", 10, page=page)
        final = world.answers(rid)
        require(sorted((a["q"], a["t_ms"], a["v"]) for a in final) == sorted([("air_now", 12500.0, 1), ("shade", None, "Almost all of it"), ("rest_stop", None, True),
                                                                               ("water_dl", None, 2.5), ("comments", None, TYPED_TEXT)]), f"the answers now: {final}")
        require(world.marks(rid) == [] and len(set(world.answer_files()) - answer_files_before) == 1, "marks appeared, or the answers file is missing")
        no_incidents(page)
        # ---- the downloads, both styles, by real clicks
        files = {}
        folder_names = {"csv": ("gazewake_survey_walk_comfort_answers.csv", "gazewake_walk_comfort_table_with_survey.csv"),
                        "excel_de": ("gazewake_survey_walk_comfort_answers_excel_de.csv", "gazewake_walk_comfort_table_with_survey_excel_de.csv")}
        for style in ("csv", "excel_de"):
            if style == "excel_de":
                tap(page, f"{P} input[type=radio][value=excel_de]")
                require(page.evaluate("localStorage.getItem('gazewake.survey.style')") == '"excel_de"', "the style was not remembered")
            answers_name, table_name = folder_names[style]
            a_bytes = download(page, save_dir(tmp), f"{P} .sv-actions button", "Download the answers (CSV)", answers_name)
            t_bytes = download(page, save_dir(tmp), f"{P} .sv-actions button", "Download the table with the answers (CSV)", table_name)
            require(a_bytes == world.get(f"api/rec/{rid}/survey/answers.csv?survey={SID}&style={style}"), f"{answers_name}: not what the server writes")
            require(t_bytes == world.get(f"api/rec/{rid}/survey/table_with_survey.csv?survey={SID}&style={style}"), f"{table_name}: not what the server writes")
            files[style] = (a_bytes, t_bytes)
            for name, path in ((answers_name, f"api/rec/{rid}/survey/answers.csv?survey={SID}&style={style}"), (table_name, f"api/rec/{rid}/survey/table_with_survey.csv?survey={SID}&style={style}")):
                parsed = page.evaluate(f"({PARSE_IN_PAGE})({json.dumps(path)}, {json.dumps(';' if style == 'excel_de' else ',')})", await_promise=True)
                require(parsed["status"] == 200 and parsed["bom"] is True and parsed["ragged"] == 0 and parsed["rows"] > 0, f"{name} in the page: {parsed}")
        no_incidents(page)
        # ---- the answers file, cell by cell against rows worked out by hand
        _clock, iso = local_parts(t0, 12500, tz)
        expected = [
            [SID, "air_now", Q_AIR, "at", "scale", "12.500", iso, "1", "", "0", "viewer", "ok"],
            [SID, "shade", Q_SHADE, "after", "choice", "", "", "Almost all of it", "4", "0", "viewer", "ok"],
            [SID, "rest_stop", Q_REST, "after", "yesno", "", "", "yes", "1", "0", "viewer", "ok"],
            [SID, "water_dl", Q_WATER, "after", "number", "", "", "2.5", "", "0", "viewer", "ok"],
        ]
        for style in ("csv", "excel_de"):
            rows = rows_of(files[style][0], style)
            want = [ANSWERS_HEADER] + [[c.replace(".", ",") if style == "excel_de" and i in (5, 7) else c for i, c in enumerate(r)] for r in expected]
            require(rows == want, f"answers.csv ({style}) is {rows}, worked out by hand: {want}")
            problems = cv.check_answers_csv(files[style][0], style)
            require(not problems, "; ".join(problems[:3]))
            require(TYPED_TEXT.encode() not in files[style][0] and TYPED_TEXT.encode() not in files[style][1], "the free text is in a file that leaves free text out")
        # ---- the table: one row for each minute the recording touches; the numbers by hand
        table_raw = world.get(f"api/rec/{rid}/export/table.csv")
        appended = ["survey_walk_comfort_air_now", "survey_walk_comfort_shade", "survey_walk_comfort_shade_code", "survey_walk_comfort_rest_stop", "survey_walk_comfort_rest_stop_code",
                    "survey_walk_comfort_water_dl", "survey_walk_comfort_answers_in_minute", "survey_walk_comfort_after_repeated"]
        for style in ("csv", "excel_de"):
            problems = cv.check_table_with_survey_csv(files[style][1], table_raw, appended, style)
            require(not problems, "; ".join(problems[:3]))
        duration_ns = int(world.duration_ms(rid) * 1e6)
        first, last = t0 // 60_000_000_000, (t0 + duration_ns - 1) // 60_000_000_000
        n_rows = last - first + 1
        answer_row = (t0 + 12_500_000_000) // 60_000_000_000 - first
        table = rows_of(files["csv"][1], "csv")
        require(len(table) == n_rows + 1, f"the table should have {n_rows} minute rows, it has {len(table) - 1}")
        head = table[0]
        tail = {name: [r[head.index(name)] for r in table[1:]] for name in appended}
        require(tail["survey_walk_comfort_air_now"] == ["1" if i == answer_row else "" for i in range(n_rows)], f"air_now by minute: {tail['survey_walk_comfort_air_now']} (the answer lies in row {answer_row})")
        require(tail["survey_walk_comfort_answers_in_minute"] == ["1" if i == answer_row else "0" for i in range(n_rows)], f"answers_in_minute: {tail['survey_walk_comfort_answers_in_minute']}")
        require(tail["survey_walk_comfort_after_repeated"] == ["0"] + ["1"] * (n_rows - 1), f"after_repeated: {tail['survey_walk_comfort_after_repeated']}")
        for name, value in (("shade", "Almost all of it"), ("shade_code", "4"), ("rest_stop", "yes"), ("rest_stop_code", "1"), ("water_dl", "2.5")):
            require(tail[f"survey_walk_comfort_{name}"] == [value] * n_rows, f"{name}: {tail[f'survey_walk_comfort_{name}']}")
        german = rows_of(files["excel_de"][1], "excel_de")
        require(german[1][head.index("survey_walk_comfort_water_dl")] == "2,5", "the German style has no decimal comma in the water answer")
        for blob in files.values():
            found = cv.check_no_identifiers(b"".join(blob), rid=rid, secrets=world.identifiers)
            require(not found, "; ".join(found[:3]))
        # ---- the tab's own wording, with its answers listed
        wording = tab_wording(page, "flow")
        no_incidents(page)
    finally:
        page.close()
    # ---- a reload: the answers are still there, the same ones, with the same moment, as the tab lists them
    page = viewer(edge, world, rid, prefs={"analysis": {"open": True, "tab": "survey"}})
    try:
        page.wait_for(FORM_READY, 30)
        page.wait_for(f"document.querySelectorAll('{P} .sv-list .sv-answer').length === 5", 15)
        rows = page.evaluate(LIST_ROWS)
        shown = sorted((r["q"], r["v"]) for r in rows)
        require(shown == sorted([(Q_AIR, "1"), (Q_SHADE, "Almost all of it"), (Q_REST, "Yes"), (Q_WATER, "2.5 dl"), (Q_TEXT, TYPED_TEXT)]), f"after the reload the list shows {shown}")
        clock_text, _iso = local_parts(t0, 12500, tz)
        meta = [r["meta"] for r in rows if r["q"] == Q_AIR][0]
        require(f"00:12.500 in the video ({clock_text} on the clock)" in meta, f"after the reload the moment reads {meta!r}")
        saved = page.evaluate(f"document.querySelector('{block('shade')} .sv-q-state').textContent")
        require(saved == "Saved answer: Almost all of it", f"the form of the question asked once says {saved!r}")
        require(page.evaluate(f"document.querySelector('{block('shade')} input[type=radio]:checked').value") == "Almost all of it", "the choice is not chosen after the reload")
        require(page.evaluate(f"document.querySelector('{block('comments')} textarea').value") == TYPED_TEXT, "the text box is empty after the reload")
        no_incidents(page)
    finally:
        page.close()
    return (f"two moments (a click on -3; five arrow presses to 2), four answers after the walk (clicks, typed number and text), Jump to 12.5 s, Edit (2 to 1; shade changed), "
            f"Delete (asks first); both files in both styles saved by real clicks equal the server's bytes, parsed in the page and equal to the rows worked out by hand "
            f"({n_rows} minute rows; the answer in row {answer_row}); free text left out; {wording}; after a reload the list shows the same five answers")


def story_import(edge, world: World, tmp: Path):
    """A semicolon file with decimal commas through the wizard: preview, import, the same file again with a shift of one minute and 'Replace the earlier import'."""
    rid = world.rids[1]                                       # the participant P02
    world.ensure_example()
    t0 = world.t0_ns(rid)
    duration = world.duration_ms(rid)
    require(duration >= 85000, f"premise: the recording is {duration} ms long, the shifted answer at 80.5 s needs 85 s")
    require(world.answers(rid) == [], "premise: the second recording has answers")

    def cell(offset_ms: int) -> str:
        sec, frac = divmod(t0 + offset_ms * 1_000_000, 10 ** 9)
        return f"{sec},{frac:09d}"                              # seconds since 1970 with the exact nanoseconds, written with a decimal comma

    sentinel = "Zephyr Quill-77"
    lines = [["participant", "unix_s", "air_now", "shade", "water_dl", "remark"],
             ["P02", cell(5000), "-1", "Some of it", "2,5", sentinel],
             ["P02", cell(20500), "3", "", "", ""],
             ["P03", cell(10000), "2", "Most of it", "4,0", sentinel]]
    path = tmp / "answers from a spreadsheet.csv"
    path.write_bytes(("\ufeff" + "".join(";".join(r) + "\r\n" for r in lines)).encode("utf-8"))
    page = viewer(edge, world, rid, prefs={"analysis": {"open": True, "tab": "survey"}})
    try:
        page.wait_for(FORM_READY, 30)
        imp = f"{P} .sv-import-host"
        require(page.evaluate(f"!!document.querySelector('{imp} input[type=file]')"), "the tab has no file box")
        mark = len(world.srv.requests)
        files_before = world.notes_files()
        set_file(page, f"{imp} input[type=file]", path)
        page.wait_for(f"[...document.querySelectorAll('{imp} button')].some((b) => /^Import \\d+ answers?$/.test(b.textContent.trim()) && !b.disabled)", 30)
        asked = [(m, p) for m, p in world.seen_since(mark) if "import" in p]
        require(asked == [("POST", f"/api/rec/{rid}/survey/import/preview")] * 2, f"the wizard asked {asked} (a first look at the file, then the suggested choices)")
        mapping = page.evaluate(f"[...document.querySelectorAll('{imp} select')].map((s) => [s.getAttribute('aria-label') || '', s.value])")
        selects = {label: value for label, value in mapping}
        require(selects.get(f"Column for this question: {Q_AIR}") == "3" and selects.get(f"Column for this question: {Q_SHADE}") == "4"
                and selects.get(f"Column for this question: {Q_WATER}") == "5", f"the suggested columns are {mapping}")
        values = [v for _, v in mapping]
        require("1" in values and "2" in values and "unix_s" in values, f"the participant column (1), the time column (2) or the format are not chosen: {mapping}")
        rows_listed = page.evaluate(f"[...document.querySelectorAll('{imp} table.sv-table tbody tr')].map((tr) => [...tr.children].map((td) => td.textContent.trim()).slice(1))")
        require([r[0] for r in rows_listed] == ["2", "3"] and all(r[1] == "This recording" for r in rows_listed), f"the rows listed are {rows_listed} (the other participant's row is only counted)")
        require(world.notes_files() == files_before, f"the preview wrote something: {world.notes_files()} (before: {files_before})")
        tap(page, f"{imp} button", "Import 4 answers")
        wait_until(lambda: len(world.answers(rid)) == 4, "the import to be saved", 15, page=page)
        got = world.answers(rid)
        tuples = sorted((a["q"], a["t_ms"], a["v"]) for a in got)
        require(tuples == sorted([("air_now", 5000.0, -1), ("air_now", 20500.0, 3), ("shade", None, "Some of it"), ("water_dl", None, 2.5)]), f"the imported answers are {tuples}")
        batch = {a["batch"] for a in got}
        require(all(a["src"] == "import" for a in got) and len(batch) == 1 and re.fullmatch(r"i[0-9a-f]{7}", next(iter(batch))), f"batch: {got}")
        require(sorted((a["t_file_ms"]) for a in got if a["q"] == "air_now") == [5000.0, 20500.0], "the file time was not kept")
        doc = world.doc(rid)
        problems = cv.check_survey_answers(doc, duration)
        require(not problems, "; ".join(problems[:3]))
        done = page.evaluate(f"document.querySelector('{imp} .sv-status') ? document.querySelector('{imp} .sv-status').textContent : ''")
        require(done.startswith("Imported 4 answers"), f"the wizard says {done!r}")
        # ---- the minute means worked out by hand: the recording starts 40.123 s into a minute, so the minute rows end at 19.877 s and 79.877 s of the video
        table = rows_of(world.get(f"api/rec/{rid}/survey/table_with_survey.csv?survey={SID}&style=csv"), "csv")
        head = table[0]
        air = [r[head.index("survey_walk_comfort_air_now")] for r in table[1:]]
        count = [r[head.index("survey_walk_comfort_answers_in_minute")] for r in table[1:]]
        require(len(table) == 4, f"the table has {len(table) - 1} minute rows")
        require(air == ["-1", "3", ""] and count == ["1", "1", "0"], f"minute rows after the import: air_now {air}, answers {count} (-1 at 5 s is in row 0; 3 at 20.5 s is in row 1)")
        # ---- the same file again, shifted by one minute, replacing the earlier import
        set_file(page, f"{imp} input[type=file]", path)
        page.wait_for(EARLIER_FIELDSET % (imp, "return true") + " === true", 30)
        refusal = page.evaluate(f"(document.querySelector('{imp} .sv-refusal') || {{textContent: ''}}).textContent")
        require(refusal.startswith("This cannot be imported yet:"), f"the same file again is not refused: {refusal!r}")
        disabled = page.evaluate(f"[...document.querySelectorAll('{imp} button')].filter((b) => /^Import \\d+/.test(b.textContent.trim())).map((b) => b.disabled)")
        require(disabled == [True], f"the import button is not off while the earlier import stands: {disabled}")
        earlier = page.evaluate(EARLIER_FIELDSET % (imp, "return f.textContent"))
        require("Replace the earlier import of 4 answers (this same file)" in earlier, f"the offer is {earlier!r}")
        tap(page, f"{imp} input.sv-input[inputmode=numeric]")
        page.key("1")
        typed = page.evaluate(f"document.querySelector('{imp} input.sv-input[inputmode=numeric]').value")
        require(typed == "1", f"the shift box holds {typed!r} after one key press; the focus is {page.evaluate(ACTIVE)}")
        page.evaluate(EARLIER_FIELDSET % (imp, "f.querySelector('input[type=checkbox]').setAttribute('data-test', 'earlier')"))
        tap(page, f"{imp} input[data-test=earlier]")
        require(page.evaluate(EARLIER_FIELDSET % (imp, "return f.querySelector('input[type=checkbox]').checked")) is True, "the box 'replace the earlier import' is not ticked after the click")
        require(page.evaluate(f"document.querySelector('{imp} .sv-stale') !== null"), "a changed choice should say that the preview is out of date")
        tap(page, f"{imp} button", "Show what would be imported")
        page.wait_for(f"[...document.querySelectorAll('{imp} button')].some((b) => /^Import \\d+ answers?$/.test(b.textContent.trim()) && !b.disabled)", 30)
        tap(page, f"{imp} button", "Import 4 answers")
        try:
            wait_until(lambda: sorted((a["q"], a["t_ms"], a["v"]) for a in world.answers(rid)) == sorted(
                [("air_now", 65000.0, -1), ("air_now", 80500.0, 3), ("shade", None, "Some of it"), ("water_dl", None, 2.5)]), "the replaced import", 15, page=page)
        except Check as e:
            wizard = page.evaluate(f"(document.querySelector('{imp}') || {{innerText: ''}}).innerText.slice(0, 600)")
            raise Check(f"{e}; the server holds {sorted((a['q'], a['t_ms'], a['v']) for a in world.answers(rid))}; the wizard says {wizard!r}") from None
        after = world.answers(rid)
        require(len(after) == 4, f"the count after replacing is {len(after)} (an import that doubled would have 8)")
        require(sorted(a["t_file_ms"] for a in after if a["q"] == "air_now") == [5000.0, 20500.0], "the file's own time changed with the shift")
        table = rows_of(world.get(f"api/rec/{rid}/survey/table_with_survey.csv?survey={SID}&style=csv"), "csv")
        air = [r[head.index("survey_walk_comfort_air_now")] for r in table[1:]]
        count = [r[head.index("survey_walk_comfort_answers_in_minute")] for r in table[1:]]
        require(air == ["", "-1", "3"] and count == ["0", "1", "1"], f"minute rows after the shifted import: air_now {air}, answers {count} (65 s is in row 1, 80.5 s in row 2)")
        imports = world.doc(rid)["surveys"][SID]["imports"]
        require(len(imports) == 1 and imports[0]["offset_min"] == 1 and imports[0]["answers"] == 4, f"the imports listed are {imports}")
        # ---- the sentinel and the other participant: nothing of them is stored, answered or shown
        everything = b"".join(p.read_bytes() for p in sorted(world.notes.rglob("*")) if p.is_file())
        require(sentinel.encode() not in everything and b"P03" not in everything and b"P02" not in everything, "a cell of the file is in the notes folder")
        require(sentinel not in page.evaluate("document.body.innerText"), "a cell of an unused column is on the page")
        body = {"survey": SID, "file": path.read_text(encoding="utf-8-sig"), "mapping": None, "offset_min": 0}
        first = world.post_json(f"api/rec/{rid}/survey/import/preview", body)
        body["mapping"] = first["suggested"]
        second = world.post_json(f"api/rec/{rid}/survey/import/preview", body)
        for answer in (first, second):
            text = json.dumps(answer)
            require(sentinel not in text and "P03" not in text, "a cell of the file is in the answer of the server")
        problems = cv.check_import_preview(first, with_mapping=False) + cv.check_import_preview(second)
        require(not problems, "; ".join(problems[:3]))
        require(second["counts"]["skipped"].get("not_this_participant") == 1, f"the other participant's row should be counted once: {second['counts']}")
        no_incidents(page)
        return ("file picked; the suggested columns (question columns 3, 4, 5; participant 1; time 2 as unix seconds) shown; the other participant's row only counted; 4 answers imported "
                "(minute rows: -1 / 3 / empty); the same file again with +1 minute and 'Replace the earlier import': still 4 answers at 65 s and 80.5 s (minute rows: empty / -1 / 3); "
                "file times kept; no cell of an unused column or the other participant anywhere")
    finally:
        page.close()


def story_elsewhere(edge, world: World):
    """A second window saves first: the first window says 'Saved elsewhere', nothing of its change is written, and it can make the change again."""
    rid = world.rids[3]
    world.ensure_example()
    world.put_json(f"api/rec/{rid}/survey", {"revision": 0, "survey": SID, "set": [{"q": "shade", "t_ms": None, "v": "Some of it"}]})
    require(world.revision(rid) == 1, "premise: the seed answer")
    prefs = {"analysis": {"open": True, "tab": "survey"}}
    a = viewer(edge, world, rid, prefs=prefs)
    b = None
    try:
        a.wait_for(FORM_READY, 30)
        a.wait_for(f"document.querySelector('{block('shade')}').dataset.answered === 'true'", 15)
        b = viewer(edge, world, rid, prefs=prefs)
        b.wait_for(FORM_READY, 30)
        b.wait_for(f"document.querySelector('{block('shade')}').dataset.answered === 'true'", 15)
        # window B saves first
        b.bring_to_front()
        tap(b, f"{block('shade')} label.sv-choice", "Most of it")
        tap(b, f"{block('shade')} .sv-actions button", "Save answer")
        wait_until(lambda: world.revision(rid) == 2, "window B to save", 10, page=b)
        # window A, which does not know yet, changes the same question
        a.bring_to_front()
        tap(a, f"{block('shade')} label.sv-choice", "Almost none")
        tap(a, f"{block('shade')} .sv-actions button", "Save answer")
        status = a.wait_for(f"(() => {{ const s = {STATUS}; return s.state === 'conflict' ? s : null; }})()", 15)
        require(status["text"].startswith("Saved elsewhere."), f"the first window says {status['text']!r}")
        now = world.answers(rid)
        require(world.revision(rid) == 2 and [(x["q"], x["v"]) for x in now] == [("shade", "Most of it")], f"the server holds {now} at revision {world.revision(rid)}: window A's change must not be there")
        shown = a.evaluate(f"document.querySelector('{block('shade')} .sv-q-state').textContent")
        require(shown.startswith("Saved answer: Most of it"), f"window A did not load the newer answer: {shown!r}")
        require(a.evaluate(f"document.querySelector('{block('shade')} input[type=radio]:checked').value") == "Almost none", "window A lost the choice that was typed (it should be kept for another try)")
        # the change is made again and now it is saved
        tap(a, f"{block('shade')} .sv-actions button", "Save answer")
        wait_until(lambda: world.revision(rid) == 3 and world.answers(rid)[0]["v"] == "Almost none", "the second try of window A", 10, page=a)
        no_incidents(a)
        no_incidents(b)
        return "window B saved first (revision 2); window A's save was refused with 'Saved elsewhere.', the server kept B's answer, A loaded it and kept its own choice; the second try wrote revision 3"
    finally:
        if b:
            b.close()
        a.close()


def story_lazy(edge, world: World):
    """With the feature, nothing of the tab is requested while another tab is open."""
    world.ensure_example()
    page = viewer(edge, world, world.rids[0], prefs={"analysis": {"open": True, "tab": "metrics"}})
    try:
        page.wait_for("document.querySelector('#an-tab-metrics') && document.querySelector('#an-tab-metrics').getAttribute('aria-selected') === 'true'", 20)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
        require("survey" in tabs, f"the tabs are {tabs}")
        wait_until(lambda: any("/metrics" in u for u in requests_seen(page)), "the Metrics tab to ask for its numbers", 30)
        seen = requests_seen(page)
        mine = [u for u in seen if re.search(r"survey(?:_import)?\.(js|css)|/api/survey|/rec/[0-9a-f]{16}/survey", u)]
        require(not mine, f"while the Metrics tab is open the page asked for {mine}")
        require(any("/metrics" in u for u in seen), "the Metrics tab asked for nothing (the control)")
        no_incidents(page)
        return f"{len(seen)} requests while the Metrics tab was open, none for the Survey tab"
    finally:
        page.close()


def story_feature_missing(edge, world: World):
    """The session of a server without the feature 'survey': no tab, no request, and a drawer saved on that tab opens another tab."""
    world.ensure_example()
    control = viewer(edge, world, world.rids[0], prefs={"analysis": {"open": True, "tab": "survey"}})
    try:
        control.wait_for("document.querySelector('#an-tab-survey') && document.querySelector('#an-tab-survey').getAttribute('aria-selected') === 'true'", 20)
        control.wait_for(FORM_READY, 30)
    finally:
        control.close()
    routes.FEATURES.discard("survey")
    page = None
    try:
        session = world.get_json(f"api/rec/{world.rids[0]}/session")
        require("survey" not in session["features"], f"the session still lists {session['features']}")
        require("GET" in routes.methods_for("api/survey/list"), "premise: the routes are still registered (only the session is changed)")
        page = viewer(edge, world, world.rids[0], prefs={"analysis": {"open": True, "tab": "survey"}})
        page.wait_for("document.querySelectorAll('#analysis .an-tab').length > 0", 20)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
        require(tabs == [t for t in TABS if t != "survey"], f"the tabs without the feature are {tabs}")
        selected = page.evaluate("(document.querySelector('#analysis .an-tab[aria-selected=true]') || {}).id")
        require(selected and selected != "an-tab-survey", f"the drawer saved on the Survey tab opened {selected!r}")
        require(page.evaluate("document.querySelector('#an-panel-survey')") is None or page.evaluate("document.querySelector('#an-panel-survey').hidden") is True, "a panel of the Survey tab is shown")
        for tab in tabs:
            tap(page, f"#an-tab-{tab}")
            time.sleep(0.25)
        seen = requests_seen(page)
        mine = [u for u in seen if re.search(r"survey(?:_import)?\.(js|css)|/api/survey|/rec/[0-9a-f]{16}/survey", u)]
        require(not mine, f"without the feature the page asked for {mine}")
        no_incidents(page)
        return f"tabs {tabs}; the saved Survey tab fell back to {selected.replace('an-tab-', '')}; {len(seen)} requests, none for the tab"
    finally:
        routes.FEATURES.add("survey")
        if page:
            page.close()


def layout_rows(page: "cdp.Page") -> dict:
    page.evaluate("document.activeElement && document.activeElement.blur(); document.body.focus()")
    time.sleep(0.9)
    problems = page.evaluate(shell.CLIPPING)
    lay = page.evaluate(shell.LAYOUT, await_promise=True)
    rows = {r["id"]: r for r in lay["rows"]}
    failed = [f"{r['name']}: {r['got']} (need {r['need']})" for r in lay["rows"] if not r["ok"]]
    require(not problems["problems"] and not failed, "; ".join(problems["problems"] + failed))
    return rows


def story_layout(edge, world: World, tmp: Path):
    """The drawer at 1093 x 614 at 125 % with SEVEN tabs: number, order and labels; the targets of selftest/layout.js on every tab, and on the Survey tab with the form, a sheet and an import preview."""
    mine = World(os.environ["GAZEWAKE_TEST_CLIP"], tmp / "world with a database", walks=WALKS[:1], db=True)         # (the layout targets judge the map too, and a map needs a route)
    try:
        return _layout(edge, mine, tmp)
    finally:
        mine.close()


def _layout(edge, world: World, tmp: Path):
    world.ensure_example()
    rid = world.rids[0]
    path = tmp / "layout import.csv"
    path.write_bytes(("participant;unix_s;air_now;shade\r\n" + "".join(f"P01;{world.t0_ns(rid) // 10 ** 9 + 10 + i};{i - 2};Some of it\r\n" for i in range(5))).encode("utf-8"))
    page = viewer(edge, world, rid, size=SIZE, scale=DPR)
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
            if tab == "survey":
                page.wait_for(FORM_READY, 30)
            rows = layout_rows(page)
            require(rows["drawer-tabs"]["got"].startswith(f"{len(TABS)} tabs"), f"{tab}: {rows['drawer-tabs']['got']}")
            lines[tab] = rows["drawer-tabs"]["got"]
        # the Survey tab with everything open: a sheet, an import preview
        tap(page, f"{block('air_now')} button", "Answer at this moment")
        page.wait_for(f"!!document.querySelector('{block('air_now')} .sv-sheet')", 5)
        set_file(page, f"{P} .sv-import-host input[type=file]", path)
        page.wait_for(f"[...document.querySelectorAll('{P} .sv-import-host button')].some((b) => /^Import \\d+ answers?$/.test(b.textContent.trim()))", 30)
        rows = layout_rows(page)
        body = page.evaluate("(() => { const b = document.querySelector('#analysis .an-body'); const p = document.querySelector('#analysis').getBoundingClientRect(); return {sw: b.scrollWidth, cw: b.clientWidth, sh: b.scrollHeight, ch: b.clientHeight, drawer: p.width}; })()")
        require(body["sw"] <= body["cw"] + 1, f"the Survey tab with a sheet and an import preview is {body['sw']} px wide in a body of {body['cw']} px")
        require(body["sh"] > body["ch"], f"premise: the tab should need scrolling ({body})")
        wide = page.evaluate(f"[...document.querySelectorAll('{P} *')].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === 'visible' && e.getBoundingClientRect().right > document.querySelector('#analysis').getBoundingClientRect().right + 1).length")
        require(wide == 0, f"{wide} elements of the Survey tab stick out of the drawer")
        wording = tab_wording(page, "layout")
        no_incidents(page)
        return (f"window {metrics}, the drawer {body['drawer']:.0f} px: tabs {[t[0] for t in tabs]} ({lines['survey']}); all targets of layout.js met on every tab and on the Survey tab with "
                f"a sheet and an import preview open ({rows['drawer-body']['got']} for the open tool); {wording}")
    finally:
        page.close()


def story_colours(edge, world: World, scheme: str, forced: bool, tmp: Path):
    """The Survey tab with a form and a sheet in dark and forced colours: text and background differ, forced colours use the system colours, nothing is blocked."""
    world.ensure_example()
    page = viewer(edge, world, world.rids[0], scheme=scheme, forced=forced, prefs={"analysis": {"open": True, "tab": "survey"}})
    try:
        page.wait_for(FORM_READY, 30)
        tap(page, f"{block('air_now')} button", "Answer at this moment")
        page.wait_for(f"!!document.querySelector('{block('air_now')} .sv-sheet')", 5)
        r = page.evaluate(r"""(() => { const probe = (css, prop) => { const d = document.createElement('div'); d.style[prop] = css; document.body.appendChild(d); const v = getComputedStyle(d)[prop]; d.remove(); return v; };
          const q = getComputedStyle(document.querySelector('#an-panel-survey .sv-q-text')); const btn = getComputedStyle(document.querySelector('#an-panel-survey .sv-primary'));
          const sheet = getComputedStyle(document.querySelector('#an-panel-survey .sv-sheet'));
          return { forced: matchMedia('(forced-colors: active)').matches, dark: matchMedia('(prefers-color-scheme: dark)').matches, color: q.color, bg: getComputedStyle(document.querySelector('#analysis')).backgroundColor,
                   buttonColor: btn.color, buttonBg: btn.backgroundColor, sheetBorder: sheet.borderTopColor, sheetBorderWidth: sheet.borderTopWidth, canvas: probe('Canvas', 'backgroundColor'), canvasText: probe('CanvasText', 'color') }; })()""")
        require(r["forced"] is forced, f"media: {r}")
        if scheme == "dark":
            require(r["dark"] is True, f"the page is not in dark colours: {r}")
        require(r["color"] != r["bg"], f"text and background have the same colour: {r}")
        require(r["buttonColor"] != r["buttonBg"], f"the text of the main button and its background have the same colour: {r}")
        if forced:
            require(r["bg"] == r["canvas"] and r["color"] == r["canvasText"], f"forced colours: the drawer is not on Canvas or the question not in CanvasText: {r}")
            require(r["sheetBorderWidth"] != "0px", f"forced colours: the sheet has no border: {r}")
        if world.shots:
            page.screenshot(str(world.shots / f"survey_{'forced' if forced else scheme}.png"))
        wording = tab_wording(page, f"colours {scheme}")
        no_incidents(page)
        return f"{'forced colours' if forced else scheme + ' colours'}: text {r['color']} on {r['bg']}; {wording}"
    finally:
        page.close()


def run_real(world: World, edge_path: str, report: Report, tmp: Path):
    print(f"\n== the real program, {SIZE[0]} x {SIZE[1]} at {int(DPR * 100)} % ==", flush=True)
    with cdp.Edge(edge_path) as edge:
        report.run("real: opening the tab writes nothing; 'Create the example' writes only the example", story_create, edge, world)
        report.run("real: the editor: Check, the line of a problem, Save, a file changed elsewhere, Remove", story_editor, edge, world)
        report.run("real: real key presses: the player's keys act outside the tab and do nothing on a choice inside it; typing stays in the boxes; M and Escape close the drawer",
                   story_keys, edge, world)
        report.run("real: answers at two moments and after the walk, Jump, Edit, Delete, both files in both styles by real clicks, the answers after a reload", story_flow, edge, world, tmp)
        report.run("real: a semicolon file with decimal commas through the import wizard, then again with a shift and 'Replace the earlier import'", story_import, edge, world, tmp)
        report.run("real: a second window saves first: 'Saved elsewhere'", story_elsewhere, edge, world)
        report.run("real: with the feature, nothing of the tab is requested while another tab is open", story_lazy, edge, world)
        report.run("real: without the feature 'survey' in the session there is no tab, no request, and a saved drawer opens another tab", story_feature_missing, edge, world)
        report.run("real: the drawer at 1093 x 614 at 125 % with seven tabs: the layout targets on every tab and with a sheet and an import preview", story_layout, edge, world, tmp)
        report.run("real: dark colours", story_colours, edge, world, "dark", False, tmp)
        report.run("real: forced colours (Windows high contrast)", story_colours, edge, world, "light", True, tmp)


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
    tmp = Path(tempfile.mkdtemp(prefix="gazewake survey selftest "))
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
                        print(f"  wording lint (tests/contract.py): {len(texts)} texts, {len(problems)} problems")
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
