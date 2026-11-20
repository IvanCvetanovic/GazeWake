"""Developer check of the "Voice" add-on on the REAL program (browser self-test; everything is made up: tones and a buzz built by a test helper, a made-up recording, no real participant, no real sound).

    python -I -B -X utf8 tools/selftest_voice.py --clip "<folder>/clip90.mp4" [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--only <part of a name>]
    python -I -B -X utf8 tools/selftest_voice.py --clip "<folder>/clip90.mp4" --pages-only | --real-only      # only the cases of the page | only the real program
    python -I -B -X utf8 tools/selftest_voice.py --clip "<folder>/clip90.mp4" --shots <folder>               # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when --clip is not given).
THE ADD-ON IS SWITCHED ON for the whole run (GAZEWAKE_FEATURES=voice and a throw-away GAZEWAKE_HOME are set before anything of GazeWake is imported: the switch is read once); the stories about
"switched off" and about "every optional tab on" start another program in a fresh interpreter. This file JOINS the halves: the page, the real routes, the real reader, the real baseline engine,
the real gate, the real importer. EXPERIMENTAL: what is judged here is the code path (a tone of 220 Hz is found at 220 Hz), never that real recordings are measured right.
What happens:
  * PART 1, the cases of the page. Headless Microsoft Edge opens gazewake/web/selftest/voice.html (light, dark and Windows high-contrast colours), which runs the cases of voice_cases.js (the tab
    against a FAKE server inside the page, time moved by hand) and posts the result to api/selftest. This script prints a PASS / FAIL table and runs the wording lint of tests/voice_oracle.py over
    every text the tab showed;
  * PART 2, the REAL program (self-test mode, loopback only, throw-away folders, the real viewer page with the Voice tab in the real analysis drawer), in the order the stories need each other:
      - the TAB: with the switch on the drawer has eight tabs; nothing of the add-on is asked for, loaded or listed while another tab is open (the server's request log and an audit hook on the
        folder called voice); the experimental note, the server's confirmation text word for word, Confirm and Analyse off; nothing is decoded and no engine is made (counters of the reader and of
        the engine); nothing is made on disk by looking; the answers hold no file name, path, id or token;
      - THE GATE, keys only: the reference typed, the box ticked and Confirm pressed with real key presses; exactly {version, mark} goes to the server, the reference goes nowhere; the video is not
        played or moved by those keys, the drawer stays open;
      - THE WHOLE FLOW with the real baseline engine on a 220 Hz tone: Analyse refused until the confirmation (server and page, engine count 0, decoder count 0); the numbers on the screen against
        the server's own answer and against an independent oracle (level, above the background, pitch, with the tolerances written in gazewake/voice_engine.py); the offset is required, a bad one
        keeps the download off, no request for the file goes out before the click; the numbers file saved by a real click, read by the real importer and by the real session; Forget; Withdraw;
      - PROGRESS, STOP, HIDDEN: an engine that waits for the driver: the bar, the time left, Stop and "Stopping ..." with the focus kept, the engine is not asked again after the stop, nothing is
        kept; no poll while another tab is chosen, the drawer is closed or the page is hidden (with a positive control);
      - A FILE THAT CHANGED: replaced after the confirmation (same size, same time stamp) it voids the confirmation, the engine is never called, the numbers of the old file go from the screen, the
        new confirmation gives the numbers of the NEW file;
      - THE STATES WITHOUT A USABLE FILE: no folder, two files, a renamed video file, two recordings in one folder: the server's sentence and one button, nothing decoded;
      - HOSTILE STRINGS: the server's strings (rewritten in the page) and an engine's strings (a label and an error text) create no element, no handler and no request, and appear only as text;
      - the COLOURS (dark, forced) and the LAYOUT: a second program with EVERY optional feature on (ten tabs) at 1093 x 614 at 125 %, the targets of selftest/layout.js on every tab and on the
        Voice tab in its fullest states;
      - SWITCHED OFF: a fresh program without the switch (with a voice folder and a sound file next to the recording) has no tab, no request, answers 404 for the routes and the files (also in other
        letter cases), imported nothing, started no thread, listed and opened nothing of the folder called voice (an audit hook), wrote nothing and said nothing on its console.
There is NO threshold on real timing anywhere: headless Edge composes in software, so what is judged is arithmetic on the numbers and exact relations between what the server produced and what
the page shows. A wait for something that must NOT happen is sized from the poll interval of the tab (one second) with a positive control.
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
HOME = tempfile.mkdtemp(prefix="gazewake voice home ")
atexit.register(shutil.rmtree, HOME, ignore_errors=True)      # also when the run stops before main() does its own clean-up (--help, no clip, no Edge)
FAILED: list[str] = []                                         # the names of the checks that failed, printed again at the very end
THE_WORD = "con" + "sent"                                      # what GazeWake cannot check: it appears in no text of the page (assembled here, so that this file does not hold it)
os.environ["GAZEWAKE_FEATURES"] = "voice"                      # BEFORE the first import of gazewake: the switch is read once, when the server module is imported
os.environ["GAZEWAKE_HOME"] = HOME                              # the switch file and the folders of the program are looked for here, never in the real %LOCALAPPDATA%\GazeWake
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import argparse  # noqa: E402
import csv  # noqa: E402
import io  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

import cdp  # noqa: E402
import contract_voice as cv  # noqa: E402
import selftest_shell as shell  # noqa: E402  (LAYOUT, CLIPPING, READY, DRAWER: the way the shell check judges the layout)
import synthetic  # noqa: E402
import voice_oracle as vo  # noqa: E402  (the wording lint and the oracles: tones and levels worked out in a second way, importing nothing of gazewake)
import voice_world as vw  # noqa: E402  (the made-up sound files and the counters of the reader and of the engine)
import wav_builder as wb  # noqa: E402
from gazewake import api_voice, library, routes, server, signals, voice, voice_engine, voice_wav  # noqa: E402
from gazewake.session import Session  # noqa: E402

if "voice" not in routes.FEATURES:
    sys.exit("The feature 'voice' is not loaded although GAZEWAKE_FEATURES names it: this check cannot run (is gazewake/api_voice.py importable?).")
if os.environ.get("GAZEWAKE_SELFTEST_WEB"):
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

PAGE = "static/selftest/voice.html"
SIZE = (1093, 614)
DPR = 1.25
NS = 1_000_000_000
START = 1_700_000_000 * NS                                # the made-up start of the recording (2023-11-14T22:13:20Z)
# the tabs of the drawer, written out here (the program's own list is never used to judge itself): the seven that are always there, then the optional ones that are on
ALWAYS = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"]
ALWAYS_LABELS = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey"]
TABS = ALWAYS + ["voice"]
TAB_LABELS = ALWAYS_LABELS + ["Voice"]
EVERY_TAB = ALWAYS + ["stimulus", "live", "voice"]
EVERY_LABEL = ALWAYS_LABELS + ["Stimulus", "Live", "Voice"]
P = "#an-panel-voice"
MIN_CASES = 48                                           # (a run of every case has 50; a page that ran almost nothing is not a pass)
SOUND_SECONDS = 10.0
SOUND_HZ = 220.0
SOUND_AMP = 0.3
LEAD_S, TAIL_S = 2.0, 2.0                                # the tone lies between 2.0 s and 8.0 s: steps 10 to 39 of the 50 steps of 0.2 s lie inside it, exactly on the step edges
STEPS = 50
TONE_STEPS = range(10, 40)
# the tolerances of the baseline engine, written as numbers in gazewake/voice_engine.py before its tests (copied here as literals: the driver does not judge the engine by its own constants)
LEVEL_TOL_DB = 0.1
PITCH_TOL_PERCENT = 0.5
ABOVE_TOL = 0.02
EDGE_STEPS = 1
CLEAR_PREFS = "try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}"
INCIDENTS = """window.__incidents = [];
document.addEventListener('securitypolicyviolation', (e) => window.__incidents.push('blocked: ' + e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('error', (e) => window.__incidents.push('error: ' + e.message));
window.addEventListener('unhandledrejection', (e) => window.__incidents.push('rejection: ' + (e.reason && e.reason.message || e.reason)));"""
# what the page sends (method, address, body of every write) and, when asked, the server's words rewritten into markup before the page reads them (the only way to make a hostile server of the real one)
SPY = r"""(() => {
  const real = window.fetch;
  window.__writes = [];
  window.__hostile = false;
  const HOSTILE = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=2<\/script><b id="pwned">x</b> ';
  const TEXTY = new Set(['text', 'hint', 'note', 'label', 'description', 'unit', 'engine', 'header', 'experimental']);
  const spoil = (v, key) => {
    if (typeof v === 'string') return TEXTY.has(key) ? HOSTILE + v : v;
    if (Array.isArray(v)) return v.map((x) => spoil(x, key === 'notes' ? 'text' : key));
    if (v && typeof v === 'object') { const o = {}; for (const [k, x] of Object.entries(v)) o[k] = spoil(x, k); return o; }
    return v;
  };
  window.fetch = async function (input, init) {
    const url = typeof input === 'string' ? input : input.url;
    const method = (init && init.method) || 'GET';
    if (method !== 'GET') window.__writes.push({ url, method, body: init && init.body !== undefined ? String(init.body) : null });
    const r = await real.call(this, input, init);
    if (!window.__hostile || !/\/voice(?:\/progress)?$/.test(url.split('?')[0]) || !r.ok) return r;
    const doc = await r.clone().json();
    return new Response(JSON.stringify(spoil(doc, '')), { status: r.status, headers: { 'Content-Type': 'application/json' } });
  };
})();"""


class Check(AssertionError):
    pass


def require(condition, message):
    if not condition:
        raise Check(message)


# ---------------------------------------------------------------------------------------------------------------------------------
# the instrument on the folder called voice: every listing and every opening of anything below it, as the interpreter itself reports it
# ---------------------------------------------------------------------------------------------------------------------------------
WATCHED: list[str] = []                                   # lower-case folder names (with \ as the separator) whose listing and opening is recorded
SEEN: list[tuple[str, str]] = []


def _audit(event, args):
    if WATCHED and args and event in ("os.listdir", "os.scandir", "open"):
        first = args[0]
        if isinstance(first, (str, bytes, os.PathLike)):
            low = os.fsdecode(first).lower().replace("/", "\\")
            if any(w in low for w in WATCHED):
                SEEN.append((event, low))


sys.addaudithook(_audit)


def seen_since(mark: int) -> list[tuple[str, str]]:
    return SEEN[mark:]


# ---------------------------------------------------------------------------------------------------------------------------------
# the world: the real server over made-up recordings in the study folder layout, each with a folder called voice next to its zip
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


def tone_file(seconds: float = SOUND_SECONDS, freq: float = SOUND_HZ, **kw) -> bytes:
    return vw.tone_wav(seconds, freq=freq, amp=SOUND_AMP, lead_s=LEAD_S, tail_s=TAIL_S, **kw)


def renamed_video_file() -> bytes:
    """Bytes that begin like an MPEG-4 file, in a file that is called .wav: the reader must say what it is, in a plain sentence."""
    return wb.container_bytes()


WAV_NAME = vw.CANARY_STEM + " & x=1 (copy).wav"          # characters that mean something to a page or an address; the stem is the canary that must reach no answer


class World:
    """Made-up recordings (video: the synthetic clip), a folder called voice next to each zip, a throw-away notes folder, and the real server over them.
    kinds: main (one sound file), none (no folder called voice), many (two sound files), twin (two recordings in ONE folder, one sound file), bad (a renamed video file)."""

    KINDS = ("main", "none", "many", "twin", "bad")

    def __init__(self, clip: str, work: Path):
        work.mkdir(parents=True, exist_ok=True)
        os.environ["GAZEWAKE_TEST_CLIP"] = clip
        synthetic.SCENE_SIZE = (640, 480)                                  # the test clip is 640 x 480: the made-up gaze lives in the picture's own pixel space
        data, pts = synthetic.test_clip()
        seconds = round(pts[-1] / 1000 + 1)
        self.work = work
        self.library = work / "SampleWalks"
        self.notes = work / "notes"
        self.notes.mkdir()
        self.zips: dict[str, list[Path]] = {}
        self.entries: dict[str, list] = {}
        self.voice: dict[str, Path] = {}
        self.infos: dict[str, dict] = {}
        for n, kind in enumerate(self.KINDS):
            folder = self.library / "261116" / f"P0{n + 1}" / "eyetracker"
            folder.mkdir(parents=True)
            names = ["export.zip"] + (["export_second.zip"] if kind == "twin" else [])
            self.zips[kind] = [folder / name for name in names]
            for i, z in enumerate(self.zips[kind]):
                info = synthetic.build_export_zip(z, seconds=seconds, deflate=False, blink_cells="keep", seed=n + 1, video_bytes=data, start_ns=START)
                if i == 0:
                    self.infos[kind] = info
            self.entries[kind] = [library.make_entry(z, label=f"Recording P0{n + 1}{'abc'[i] if kind == 'twin' else ''}") for i, z in enumerate(self.zips[kind])]
            if kind != "none":
                self.voice[kind] = folder / "voice"
                self.voice[kind].mkdir()
            if kind in ("main", "twin"):
                (self.voice[kind] / WAV_NAME).write_bytes(tone_file())
            elif kind == "many":
                (self.voice[kind] / "first.wav").write_bytes(tone_file())
                (self.voice[kind] / "second.wav").write_bytes(tone_file(freq=300.0))
            elif kind == "bad":
                (self.voice[kind] / "video.wav").write_bytes(renamed_video_file())
        self.rids = {k: self.entries[k][0].rid for k in self.KINDS}
        everything = [e for k in self.KINDS for e in self.entries[k]]
        self.srv = with_request_log(server.GazeWakeServer(everything, selftest=True, annotations_dir=str(self.notes)))
        self.srv.start_in_thread()
        self.url = self.srv.url
        self.origin = self.url.split("/t/")[0]
        self.token = self.url.rstrip("/").rsplit("/", 1)[-1]
        WATCHED.extend(str(p).lower().replace("/", "\\") for p in self.voice.values())
        self.main_tree = self.tree("main")
        self.trees0 = {k: self.tree(k) for k in self.KINDS}                # what every recording's folder held when the world was made

    @property
    def rid(self) -> str:
        return self.rids["main"]

    def wav(self, kind: str = "main") -> Path:
        return sorted(p for p in self.voice[kind].iterdir() if p.suffix.lower() == ".wav")[0]

    def tree(self, kind: str) -> list:
        base = self.zips[kind][0].parent
        return sorted((p.relative_to(base).as_posix(), p.stat().st_size) for p in base.rglob("*"))

    def secrets(self) -> list[str]:
        """What no answer, no text of the page and no file of numbers may hold: the stem of the file name, the ids of the recordings, the secret address, the names of the throw-away folders."""
        return [vw.CANARY_STEM, vw.CANARY_STEM.lower(), *self.rids.values(), self.token, self.work.name, self.work.parent.name, Path(HOME).name, "export.zip", *self.infos["main"]["secrets"]]

    def rel(self, tail: str = "", kind: str = "main") -> str:
        return f"api/rec/{self.rids[kind]}/voice{tail}"

    def get(self, rel: str) -> bytes:
        with urllib.request.urlopen(self.url + rel, timeout=300) as r:
            return r.read()

    def call(self, method: str, rel: str, body: dict | None = None):
        """-> (status, headers, bytes) of a request with the Origin of the page, whatever the answer is."""
        data = json.dumps(body if body is not None else {}).encode() if method == "POST" else None
        req = urllib.request.Request(self.url + rel, data=data, method=method, headers={"Content-Type": "application/json", "Origin": self.origin} if data is not None else {})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, dict((k.lower(), v) for k, v in r.getheaders()), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict((k.lower(), v) for k, v in e.headers.items()), e.read()

    def json(self, method: str, rel: str, body: dict | None = None):
        status, _, raw = self.call(method, rel, body)
        return status, json.loads(raw or b"null")

    def status(self, kind: str = "main") -> dict:
        status, doc = self.json("GET", self.rel("", kind))
        require(status == 200, f"the status answer is {status}")
        return doc

    def confirm(self, kind: str = "main"):
        doc = self.status(kind)
        return self.json("POST", self.rel("/confirm", kind), {"version": doc["confirmation"]["version"], "mark": doc["file"]["mark"]})

    def voice_requests(self, since: int = 0) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.srv.requests[since:] if "/voice" in p or "js/voice.js" in p or "css/voice.css" in p]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Report:
    def __init__(self, only: str = ""):
        self.rows: list[tuple[str, bool, str]] = []
        self.only = [part for part in only.lower().split("|") if part]            # (several parts are separated by |)

    def add(self, name: str, ok: bool, detail: str = ""):
        self.rows.append((name, bool(ok), detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail[:3000] if not ok else detail[:1200]}" if detail else ""), flush=True)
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
        print(f"  FAIL  only {len(tests)} cases ran (the list has {MIN_CASES} or more)")
        FAILED.append(f"page cases ({scheme}): only {len(tests)} cases ran")
    return bool(final.get("ok")) and not skipped and enough, tests, final.get("texts", [])


def lint_texts(texts: list[dict], where: str = "the texts of the Voice tab") -> list[str]:
    """The word-boundary lint of tests/voice_oracle.py (the banned words of tests/contract.py and the voice rules; the one sentence 'The results are estimates, not feelings.' is cut out first),
    its rule of hedging, and the word that GazeWake cannot check, over every text the tab showed."""
    flat = [t["text"] for t in texts]
    problems = vo.wording_problems(flat, where=where) + vo.hedge_problems(flat, where=where)
    problems += [f"the word that GazeWake cannot check is in {t[:90]!r}" for t in flat if re.search(THE_WORD, t, re.IGNORECASE)]
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: the real program: tools
# ---------------------------------------------------------------------------------------------------------------------------------
def viewer(edge: "cdp.Edge", url: str, rid: str, size=SIZE, scale=DPR, scheme="light", forced=False, prefs: dict | None = None) -> "cdp.Page":
    """The real viewer page of one recording. The browser's saved choices of GazeWake are cleared on every load and `prefs` ({name: value}) put in their place, so that no earlier page of
    this browser decides the drawer. It listens for incidents, writes down what the page sends, and the network log is on."""
    page = edge.new_page()
    page.bring_to_front()
    page.set_viewport(size[0], size[1], scale)
    features = {"prefers-color-scheme": scheme}
    if forced:
        features["forced-colors"] = "active"
    page.emulate(features)
    page.call("Network.enable")
    put = "".join(f"localStorage.setItem({json.dumps('gazewake.' + k)}, {json.dumps(json.dumps(v))});" for k, v in (prefs or {}).items())
    page.call("Page.addScriptToEvaluateOnNewDocument", {"source": CLEAR_PREFS % put + INCIDENTS + SPY})
    page.navigate(f"{url}?rid={rid}", wait=60)
    page.wait_for(shell.READY, 60)
    return page


def requests_seen(page: "cdp.Page") -> list[str]:
    page.pump(0.4)
    return [e["params"]["request"]["url"] for e in page.events if e["method"] == "Network.requestWillBeSent"]


def no_incidents(page: "cdp.Page"):
    incidents = page.evaluate("window.__incidents")
    require(incidents == [], f"incidents on the page: {incidents}")


TAB_READY = f"!!document.querySelector('{P} .vc-status') && document.querySelector('{P} .vc-status').dataset.state === 'ready'"
# every piece of text a person can read in the tab: text nodes and the aria-label / title / placeholder of every element
TAB_TEXTS = """(() => { const root = document.querySelector('#an-panel-voice'); const out = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); for (let n = w.nextNode(); n; n = w.nextNode()) { const t = n.nodeValue.replace(/\\s+/g, ' ').trim(); if (t) out.push(t); }
  for (const e of root.querySelectorAll('*')) for (const a of ['aria-label', 'title', 'placeholder']) { const v = e.getAttribute(a); if (v) out.push(v.replace(/\\s+/g, ' ').trim()); }
  return out; })()"""
# the tab has drawn what it was asked: two animation frames have passed, so the layout stands still (a condition, not a sleep)
SETTLED = "(async () => { await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); return true; })()"
TAP_POINT = """(() => { const want = %s; const e = [...document.querySelectorAll(%s)].find((n) => (want === null || n.textContent.trim() === want) && !n.hidden && !n.closest('[hidden]'));
  if (!e) return null; e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2; const at = document.elementFromPoint(x, y);
  const ok = !!at && (at === e || e.contains(at) || (!!at.closest('label') && at.closest('label') === e.closest('label')));
  return { x, y, ok, disabled: !!e.disabled, covered: ok ? '' : (at ? at.tagName.toLowerCase() + '.' + at.className : 'nothing') }; })()"""
FOCUS_OUT = "document.activeElement && document.activeElement.blur(); document.body.focus()"
# everything the tab shows about itself, as plain facts (the buttons that a person can see, with their state)
FACTS = """(() => { const root = document.querySelector('#an-panel-voice'); if (!root) return null;
  const vis = (e) => !!e && !e.hidden && !e.closest('[hidden]');
  const t = (s) => { const e = root.querySelector(s); return e ? e.textContent.replace(/\\s+/g, ' ').trim() : null; };
  const buttons = {}; for (const b of root.querySelectorAll('button')) if (vis(b)) buttons[b.textContent.trim()] = { disabled: b.disabled, aria: b.getAttribute('aria-disabled') };
  const dd = (sel) => [...root.querySelectorAll(sel)].filter(vis).map((e) => e.textContent.replace(/\\s+/g, ' ').trim());
  const tracks = {}; for (const c of root.querySelectorAll('.vc-track')) tracks[c.dataset.track] = [...c.querySelectorAll('dd')].map((e) => e.textContent.trim());
  const sec = (name) => root.querySelector('section[aria-labelledby$="-' + name + '"]');
  const show = (name) => vis(sec(name));
  const tick = root.querySelector('.vc-choice input'); const ref = root.querySelector('.vc-input:not(.vc-offset)'); const off = root.querySelector('.vc-offset');
  const prog = root.querySelector('progress');
  return { status: root.querySelector('.vc-status').dataset.state, statusText: t('.vc-status'), state: (root.querySelector('.vc-state') || {dataset: {}}).dataset.state || null, stateText: t('.vc-state'),
    banner: t('.vc-banner'), quote: t('.vc-quote'), buttons, fileFacts: vis(root.querySelector('.vc-facts')) ? dd('.vc-facts:not(.vc-track .vc-facts) dd').slice(0, 4) : [],
    sections: { file: show('file'), confirm: show('confirm'), run: show('run'), result: show('result'), download: show('download') },
    changedNote: vis(root.querySelector('.vc-problem')) ? t('.vc-problem') : null, confirmForm: vis(root.querySelector('.vc-form')), confirmed: vis(root.querySelector('.vc-confirmed')),
    tick: tick ? tick.checked : null, tickDisabled: tick ? tick.disabled : null, reference: ref ? ref.value : null, offset: off ? off.value : null, offsetState: t('.vc-offsetstate'),
    offsetOk: (root.querySelector('.vc-offsetstate') || {dataset: {}}).dataset.ok || null, progress: prog && vis(prog) ? prog.value : null, progressLine: vis(root.querySelector('.vc-progressline')) ? t('.vc-progressline') : null,
    eta: vis(root.querySelector('.vc-eta')) ? t('.vc-eta') : null, messages: { confirm: t('.vc-confirmmessage'), run: t('.vc-runmessage'), forget: t('.vc-forgetmessage'), download: t('.vc-downloadmessage') },
    resultFacts: dd('section[aria-labelledby$="-result"] > .vc-facts dd'), method: t('section[aria-labelledby$="-result"] > .vc-hint:nth-of-type(3)'), tracks, emptyBox: vis(root.querySelector('.vc-empty')),
    active: document.activeElement ? (document.activeElement.textContent || document.activeElement.className || document.activeElement.tagName).toString().trim().slice(0, 40) : null }; })()"""


def facts(page: "cdp.Page") -> dict:
    return page.evaluate(FACTS)


def tap(page: "cdp.Page", selector: str, text: str | None = None):
    """A real mouse click in the middle of the first VISIBLE element that matches `selector` (and, when given, has exactly this text), after it was scrolled to the middle of the view and the
    layout stood still (a person clicks what stands still). It refuses, naming what lies there, when another element covers that point."""
    page.evaluate(SETTLED, await_promise=True)
    at = page.evaluate(TAP_POINT % (json.dumps(text), json.dumps(selector)))
    if not at:
        shown = page.evaluate("(() => { const r = document.querySelector('#an-panel-voice'); return r ? [...r.querySelectorAll('button')].filter((b) => !b.hidden && !b.closest('[hidden]')).map((b) => b.textContent.trim()) : null; })()")
        raise Check(f"nothing to click: {selector} {text or ''} (the buttons that are shown: {shown})")
    if not at["ok"]:
        raise Check(f"{selector} {text or ''} is covered by {at['covered']} at the point of the click")
    page.click_at(at["x"], at["y"])
    return at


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
        tail = page.evaluate("(document.querySelector('#an-panel-voice') || {textContent: ''}).textContent.replace(/\\s+/g, ' ').slice(0, 700)")
        extra = f"; the tab says: {tail}"
    if detail:
        try:
            extra += f"; {detail()}"
        except Exception as e:                                                  # noqa: BLE001 - a failing description must not hide the timeout
            extra += f"; (no detail: {type(e).__name__})"
    raise Check(f"timed out waiting for {what} (last answer {last!r}){extra}")


def settle_page(page: "cdp.Page"):
    page.evaluate(SETTLED, await_promise=True)


def tab_texts(page: "cdp.Page") -> list[str]:
    return page.evaluate(TAB_TEXTS)


def tab_wording(page: "cdp.Page", secrets: list[str], where: str) -> str:
    """The wording lint over everything the open tab shows, and the plain facts about it: no file name, no path, no id, no token, no word that GazeWake cannot check."""
    found = tab_texts(page)
    texts = [{"text": t, "where": where} for t in found]
    require(len(texts) > 20, f"only {len(texts)} texts were read from the tab")
    problems = lint_texts(texts, where)
    require(not problems, "; ".join(problems[:4]))
    leaks = cv.check_no_leaks(found, secrets=secrets)
    require(not leaks, "; ".join(leaks[:3]))
    return f"{len(texts)} texts, no banned word, no file name, no path, no id"


def type_text(page: "cdp.Page", text: str):
    for ch in text:
        page.key(ch)


def tab_to(page: "cdp.Page", tab: str):
    tap(page, f"#an-tab-{tab}")
    page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 10)


def open_tab(world_url: str, edge: "cdp.Edge", rid: str, **kw) -> "cdp.Page":
    """The real viewer with the drawer open on the Voice tab (saved choice), waited for until the tab has read the status."""
    page = viewer(edge, world_url, rid, prefs={"analysis": {"open": True, "tab": "voice"}}, **kw)
    page.wait_for(TAB_READY, 30)
    return page


def confirm_by_clicks(page: "cdp.Page", reference: str = "F-2291"):
    """The reference typed with real key presses, the box ticked and Confirm pressed with real clicks."""
    tap(page, f"{P} .vc-input:not(.vc-offset)")
    type_text(page, reference)
    tap(page, f"{P} .vc-choice input")
    require(facts(page)["tick"] is True, "the box is not ticked after a click on it")
    tap(page, f"{P} button", "Confirm")
    wait_until(lambda: facts(page)["confirmed"], "the tab to say that the file is confirmed", 20, page=page)


# ---------------------------------------------------------------------------------------------------------------------------------
# the engines of the stories (the real baseline engine is the default; these are for what the baseline cannot be told to do)
# ---------------------------------------------------------------------------------------------------------------------------------
STEP_FRACTIONS = (0.25, 0.5, 0.75)                        # (exact in binary: the bar says 25, 50 and 75 per cent)
ETA_S = 90.0                                               # the time left that the stepped engine reports: "about 2 minutes" (90 / 60 = 1.5 rounds to 2)


class SteppedEngine:
    """Returns the scripted numbers of voice_oracle.scripted_values after three steps, each of which waits until the DRIVER opens its gate (an Event with a safety bound, never a sleep). It asks
    progress() before every step and stops when that answers no; it writes down every answer, so that "not asked again after the stop" is a fact about it, not about the server."""
    name = "stepped"
    label = "Stepped numbers (self-test)"

    def __init__(self, gates, reached):
        self.gates, self.reached = gates, reached
        self.eta_s = None
        self.answers: list[bool] = []
        self.steps_run = 0

    def analyse(self, audio, request, progress):
        self.eta_s = ETA_S
        for k, fraction in enumerate(STEP_FRACTIONS):
            ok = progress(fraction)
            self.answers.append(bool(ok))
            if not ok:
                raise voice.Cancelled()
            self.steps_run += 1
            self.reached[k].set()
            if not self.gates[k].wait(timeout=60):
                raise RuntimeError("the driver did not open the gate")
        level, above, pitch = vo.scripted_values(request.n_frames)
        return voice.EngineResult(request.hop_s, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch})


class HostileEngine:
    """An engine whose label, error and time left are all markup, the canary and a path. Whatever it says must not reach the page: the job answers with its own fixed sentence."""
    name = "hostile"
    label = '<img src=x onerror="window.__pwned=3"> ' + vo.CANARY_TEXT

    def __init__(self):
        self.eta_s = '<script>window.__pwned=4</script>'

    def analyse(self, audio, request, progress):
        raise RuntimeError(f'{vo.CANARY_TEXT} D:\\Study\\P07\\secret\\voice.wav <img src=x onerror="window.__pwned=5">')


class Rig:
    """The service of this process (the gate and the jobs of api_voice), made again for every story: no confirmation survives from another story, and the counters start at 0."""

    def __init__(self):
        self.counters: vw.Counters | None = None
        self.engines: list = []

    def fresh(self, make=None, gate_hook=None):
        self.engines = []

        def made():
            engine = make() if make is not None else voice_engine.BaselineEngine()
            self.engines.append(engine)
            return engine

        self.counters = vw.Counters(make=made)
        voice_wav.decode_hook = self.counters.on_decode
        api_voice.configure(engine_factory=self.counters.engine_factory, opener=self.counters.opener, gate_hook=gate_hook)
        return self.counters

    def snapshot(self) -> dict:
        return self.counters.snapshot()

    def close(self):
        voice_wav.decode_hook = None
        api_voice.close_all()
        api_voice.configure()


class Ctx:
    """What the stories share: the browser, the folders, the world and the rig."""

    def __init__(self, edge, clip: str, tmp: Path, shots: Path | None):
        self.edge, self.clip, self.tmp, self.shots = edge, clip, tmp, shots
        self.world: World | None = None
        self.rig = Rig()
        self.downloads = 0

    def recordings(self) -> World:
        if self.world is None:
            self.world = World(self.clip, self.tmp / "world of the viewer")
        return self.world

    def download_dir(self) -> Path:
        self.downloads += 1
        d = self.tmp / f"download {self.downloads}"
        d.mkdir()
        return d


STORIES: list = []


# =================================================================================================================================
# the stories of the real program
# =================================================================================================================================
EXPERIMENTAL_NOTE = "Experimental, not validated on real recordings. Every number here is an estimate."      # hand-copied: what the tab must say


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def rel_of(url: str) -> str:
    """The address as the program's routes spell it: without the host and without the secret in front."""
    return re.sub(r"^.*?/t/[^/]+/", "", url)


def story_tab(ctx: Ctx):
    """With the switch on: eight tabs in the real drawer; nothing of the add-on is asked for, loaded or listed while another tab is open; the Voice tab says that it is experimental, shows the
    server's text word for word, keeps Confirm and Analyse off; nothing is decoded, no engine is made, nothing is made on disk by looking; the answers hold no name, path, id or token."""
    world = ctx.recordings()
    counters = ctx.rig.fresh()
    require(os.listdir(HOME) == [], f"premise: the home folder holds {os.listdir(HOME)}")
    seen_requests, seen_events = len(world.srv.requests), len(SEEN)
    page = viewer(ctx.edge, world.url, world.rid, prefs={"analysis": {"open": True, "tab": "metrics"}})
    try:
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => [t.id.replace('an-tab-', ''), t.textContent.trim()])")
        require([t[0] for t in tabs] == TABS and [t[1] for t in tabs] == TAB_LABELS, f"the drawer shows the tabs {tabs}")
        session = json.loads(world.get(f"api/rec/{world.rid}/session"))
        require("voice" in session["features"], f"the session lists the features {session['features']}")
        page.pump(1.0)
        asked = world.voice_requests(seen_requests)
        require(asked == [], f"with another tab open, the page asked for {asked}")
        urls = requests_seen(page)
        require(not [u for u in urls if "voice" in u.split("/t/")[-1]], f"the page loaded something of the add-on while another tab was open: {[u for u in urls if 'voice' in u]}")
        require(seen_since(seen_events) == [], f"the folder called voice was listed or opened while another tab was open: {seen_since(seen_events)}")
        require(counters.snapshot() == counters.nothing_happened() and counters.opener.opened == 0, f"the reader or the engine ran: {counters.snapshot()} opened {counters.opener.opened}")
        tab_to(page, "voice")
        page.wait_for(TAB_READY, 30)
        f = facts(page)
        require(f["banner"] == EXPERIMENTAL_NOTE, f"the note says {f['banner']!r}")
        require(f["state"] == "needs_confirmation" and f["stateText"] == voice.STATE_TEXT["needs_confirmation"], f"the state is {f['state']!r} {f['stateText']!r}")
        status = json.loads(world.get(world.rel()))
        require(status["confirmation"]["text"] == voice.CONFIRMATION_TEXT, "the server's confirmation text is not voice.CONFIRMATION_TEXT")
        require(squash(f["quote"]) == squash(voice.CONFIRMATION_TEXT), f"the tab shows {f['quote']!r} instead of the server's text")
        require(f["confirmForm"] and not f["confirmed"], "the confirmation form is not what the tab shows")
        require(f["buttons"].get("Confirm", {}).get("disabled") is True, f"Confirm is {f['buttons'].get('Confirm')}")
        require(f["buttons"].get("Analyse", {}).get("disabled") is True, f"Analyse is {f['buttons'].get('Analyse')}")
        require(f["tick"] is False and f["reference"] == "", f"the tick box or the reference is not empty: {f['tick']} {f['reference']!r}")
        size = world.wav("main").stat().st_size
        require(size == 44 + 2 * 16000 * 10, f"premise: the file has {size} bytes")
        want = ["0:00:10", "16,000 per second", "1", "312.5 KB"]                                 # 10 s, 16 kHz, mono, 320,044 bytes = 312.54 KB: worked out by hand
        require(f["fileFacts"] == want, f"the facts of the file: {f['fileFacts']} (worked out {want})")
        require(f["sections"] == {"file": True, "confirm": True, "run": True, "result": False, "download": False}, f"the sections: {f['sections']}")
        # nothing was decoded, no engine made; the file was read for its fingerprint and header only
        snap = counters.snapshot()
        require(snap == counters.nothing_happened(), f"before any confirmation the reader or the engine ran: {snap}")
        require(0 < counters.opener.opened == counters.opener.closed, f"the file was opened {counters.opener.opened} times and closed {counters.opener.closed} times")
        require(counters.opener.bytes_read <= counters.opener.opened * 49152, f"{counters.opener.bytes_read} bytes were read in {counters.opener.opened} openings (at most 49,152 each: the fingerprint and the header)")
        # the folder called voice was listed by the status and by nothing else, and only the folder of THIS recording
        events = seen_since(seen_events)
        mine = str(world.voice["main"]).lower().replace("/", "\\")
        require(events and all(mine in path for _, path in events), f"the folder events: {events[:4]}")
        # nothing was made on disk, nothing leaves the program's address, nothing is blocked
        require(os.listdir(HOME) == [], f"looking made {os.listdir(HOME)} in the home folder")
        require(world.tree("main") == world.main_tree, "looking changed the folder of the recording")
        outside = [u for u in requests_seen(page) if not u.startswith(world.origin) and not u.startswith("data:") and not u.startswith("about:")]
        require(outside == [], f"the page asked for an address of another program: {outside}")
        asked = sorted({p.split("?")[0].replace(world.rid, "<rid>") for m, p in world.voice_requests(seen_requests)})
        require(set(asked) <= {"api/rec/<rid>/voice", "static/js/voice.js", "static/css/voice.css"}, f"the tab asked for {asked}")
        require(all(m == "GET" for m, _ in world.voice_requests(seen_requests)), "looking used another method than GET")
        problems = cv.check_status(status) + cv.check_no_leaks(status, secrets=world.secrets())
        require(not problems, f"the status answer: {problems[:3]}")
        wording = tab_wording(page, world.secrets(), "tab")
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "voice_tab.png"))
        return (f"{len(tabs)} tabs {[t[0] for t in tabs]}; nothing asked for before the tab was chosen; the note, the server's text word for word, Confirm and Analyse off; facts {want}; reader and engine "
                f"never ran ({counters.opener.opened} openings, {counters.opener.bytes_read} bytes read, of {size}); the home folder stays empty; {wording}")
    finally:
        page.close()


def story_keys(ctx: Ctx):
    """The confirmation with the keyboard only (after one click into the reference field): the typed letters a, g, m, s and the digits reach no shortcut of the viewer, Space ticks the box, Enter
    presses Confirm, and what goes to the server is exactly {version, mark}: the reference goes nowhere. The video is not played or moved, the drawer stays open, nothing is written."""
    world = ctx.recordings()
    counters = ctx.rig.fresh()
    page = open_tab(world.url, ctx.edge, world.rid)
    try:
        video = "(() => { const v = document.querySelector('video'); return v ? { paused: v.paused, t: v.currentTime } : null; })()"
        before = page.evaluate(video)
        require(before is not None and before["paused"] is True, f"premise: the video is {before}")
        reference = "Fa-g-m-s 12"
        tap(page, f"{P} .vc-input:not(.vc-offset)")
        type_text(page, reference)
        require(facts(page)["reference"] == reference, f"the field holds {facts(page)['reference']!r}")
        page.key("Tab")
        active = page.evaluate("(() => { const a = document.activeElement; return a.tagName + ':' + (a.type || ''); })()")
        require(active == "INPUT:checkbox", f"Tab from the reference leads to {active}")
        page.key(" ")
        require(facts(page)["tick"] is True, "Space did not tick the box")
        page.key("Tab")
        active = page.evaluate("document.activeElement.textContent.trim()")
        require(active == "Confirm", f"the next Tab leads to {active!r}")
        page.key("Enter")
        wait_until(lambda: facts(page)["confirmed"], "the tab to say that the file is confirmed", 20, page=page)
        require(page.evaluate("document.activeElement.tagName + ':' + document.activeElement.textContent.trim()") == "H3:Confirmation", "the focus is not on the heading of the confirmation after Confirm")
        page.key("Enter")                                                # a second press right away: the focus is on the heading, not on Withdraw, so nothing is undone (Space is left out: on a heading it is the viewer's play key)
        settle_page(page)
        require(facts(page)["confirmed"], "a second press of Enter after Confirm withdrew the confirmation")
        after = page.evaluate(video)
        require(after == before, f"the video moved or played from the keys of the tab: {before} -> {after}")
        require(page.evaluate(shell.DRAWER) == "open", "a key closed the drawer")
        sent = len(page.evaluate("window.__writes"))
        page.key(" ")                                                    # Space on the heading is the viewer's play key: it must start no request of the tab (the video is judged no more after this)
        settle_page(page)
        require(len(page.evaluate("window.__writes")) == sent and facts(page)["confirmed"], "a press of Space on the heading of the confirmation sent a request or withdrew the confirmation")
        page.key(" ")                                                    # (the video is stopped again)
        writes = page.evaluate("window.__writes")
        require([(w["method"], rel_of(w["url"]).replace(world.rid, "<rid>")) for w in writes] == [("POST", "api/rec/<rid>/voice/confirm")], f"the page wrote {writes}")
        body = json.loads(writes[0]["body"])
        doc = world.status()
        require(body == {"version": 1, "mark": doc["file"]["mark"]} and set(body) == {"version", "mark"}, f"the confirmation body is {body}")
        everything = json.dumps(writes) + " ".join(requests_seen(page)) + " ".join(p for _, p in world.srv.requests)
        require("Fa-g-m-s" not in everything and "Fa%2Dg" not in everything, "the reference was sent to the server")
        require(counters.snapshot() == counters.nothing_happened(), f"a confirmation decoded sound or made an engine: {counters.snapshot()}")
        f = facts(page)
        require(f["state"] == "ready" and f["reference"] == "" and f["tick"] is False, f"after the confirmation: {f['state']} reference {f['reference']!r} tick {f['tick']}")
        require(f["buttons"]["Analyse"]["disabled"] is False and f["buttons"].get("Withdraw the confirmation", {}).get("disabled") is False, f"the buttons: {f['buttons']}")
        # ---- Analyse with the keyboard, then a second press of Enter: the focus moves to the heading of the analysis, not to Stop, so the job that was just started is not stopped
        tab_until(page, "Analyse")
        page.key("Enter")
        wait_until(lambda: facts(page)["state"] in ("running", "done"), "the analysis to start", 60, page=page)
        page.key("Enter")
        wait_until(lambda: facts(page)["state"] == "done", "the analysis to be done", 120, page=page)
        writes = page.evaluate("window.__writes")
        shown = [(w["method"], rel_of(w["url"]).replace(world.rid, "<rid>")) for w in writes]
        require(shown == [("POST", "api/rec/<rid>/voice/confirm"), ("POST", "api/rec/<rid>/voice/analyse")], f"the page wrote {shown}: a second press of Enter must send nothing")
        no_incidents(page)
        return (f"Tab, Space, Tab, Enter: confirmed with exactly {body}, a second Enter on the heading undid nothing; the reference {reference!r} (letters a, g, m, s) reached no shortcut and no request; "
                f"Tab to Analyse and Enter, then Enter again: one analyse request, no stop, done; the video stays paused at {after['t']}, the drawer stays open, nothing was decoded before the confirmation")
    finally:
        page.close()


STORIES.extend([("the tab with the switch on: eight tabs, nothing asked or listed while another tab is open, the note, the server's text word for word, Confirm and Analyse off, nothing decoded, nothing made on disk", story_tab),
                ("the confirmation by keys only: the typed letters reach no shortcut, exactly {version, mark} is sent and the reference nowhere, the video and the drawer are not touched", story_keys)])


# ---------------------------------------------------------------------------------------------------------------------------------
# the whole flow with the real baseline engine, judged against numbers worked out here
# ---------------------------------------------------------------------------------------------------------------------------------
def format_value(x: float) -> str:
    """The way the tab writes a value (five significant digits at most, no trailing zeros), written again here, in Python, from the description in js/voice.js."""
    if x == 0:
        return "0"
    if float(x).is_integer() and abs(x) < 1e6:
        return str(int(x))
    return repr(float(f"{x:.5g}"))


def csv_rows(raw: bytes) -> list[tuple[int, float, float, float | None]]:
    """(time in ns, level, above the background, pitch or None) of every row of a numbers file."""
    rows = list(csv.reader(io.StringIO(raw.decode("ascii"), newline="")))
    require(rows[0] == ["timestamp_ns", "sound_level_est [dBFS]", "sound_above_background_est [0-1]", "pitch_est [Hz]"], f"the header of the file is {rows[0]}")
    return [(int(r[0]), float(r[1]), float(r[2]), float(r[3]) if r[3] != "" else None) for r in rows[1:]]


def judge_tone(rows, what: str, freq: float = SOUND_HZ) -> str:
    """The numbers of a 10 s file (2 s of silence, 6 s of a tone of `freq` Hz at an amplitude of 0.3, 2 s of silence) against what is worked out here: 50 steps of 0.2 s; the steps 11 to 38 lie
    well inside the tone, 0 to 8 and 41 to 49 well inside the silence (the steps at the edges may differ by one step, as the tolerance of the engine says). A code-path proof, not a measurement."""
    require(len(rows) == STEPS, f"{what}: {len(rows)} rows, worked out {STEPS}")
    level = vo.sine_dbfs(SOUND_AMP)                                    # 20 log10(0.3 / sqrt 2) = -13.468 dBFS
    require(abs(level - (-13.4679)) < 1e-3, f"premise: the level of the tone is {level}")
    for i, (t_ns, lv, above, pitch) in enumerate(rows):
        if 11 <= i <= 38:
            require(abs(lv - level) <= LEVEL_TOL_DB, f"{what}: step {i}: level {lv}, worked out {level:.3f} (tolerance {LEVEL_TOL_DB} dB)")
            require(above >= 1.0 - ABOVE_TOL, f"{what}: step {i}: above the background {above}, worked out 1")
            require(pitch is not None and abs(pitch - freq) <= freq * PITCH_TOL_PERCENT / 100, f"{what}: step {i}: pitch {pitch}, worked out {freq} (tolerance {PITCH_TOL_PERCENT} %)")
        elif i <= 8 or i >= 41:
            require(lv <= -120.0 + 0.011, f"{what}: step {i}: level {lv} in a silence, worked out -120")
            require(above <= ABOVE_TOL, f"{what}: step {i}: above the background {above} in a silence, worked out 0")
            require(pitch is None, f"{what}: step {i}: a pitch of {pitch} in a silence")
        else:
            require(-120.0 <= lv <= 0.0 and 0.0 <= above <= 1.0 and (pitch is None or 50.0 <= pitch <= 1000.0), f"{what}: the edge step {i} is out of range: {rows[i]}")
    voiced = sum(1 for r in rows if r[3] is not None)
    require(len(TONE_STEPS) - 2 * EDGE_STEPS <= voiced <= len(TONE_STEPS) + 2 * EDGE_STEPS, f"{what}: {voiced} steps have a pitch, worked out {len(TONE_STEPS)} (edge tolerance {EDGE_STEPS} step at each end)")
    return f"{STEPS} steps, level {level:.2f} dBFS in the tone and -120 in the silence, above the background 1 and 0, pitch {freq:g} Hz in {voiced} steps and none in the silence"


def judge_summary(res: dict, rows, what: str):
    """The summary that the server worked out (and the tab shows) against the rows of the numbers file, which were worked out by the same engine but are read here as plain numbers."""
    require(res["rows"] == STEPS and res["hop_s"] == 0.2 and res["duration_s"] == 10.0 and res["engine"] == "baseline", f"{what}: the summary says {res['rows']} rows, {res['hop_s']} s, {res['duration_s']} s, {res['engine']}")
    series = {s["id"]: s for s in res["series"]}
    require(list(series) == ["sound_level_est", "sound_above_background_est", "pitch_est"], f"{what}: the series are {list(series)}")
    for k, (name, tol) in enumerate((("sound_level_est", 0.011), ("sound_above_background_est", 0.0011), ("pitch_est", 0.11))):
        values = [r[k + 1] for r in rows if r[k + 1] is not None]
        s = series[name]
        require(s["n"] == STEPS and s["n_numbers"] == len(values), f"{what}: {name}: n {s['n']}, n_numbers {s['n_numbers']}, counted {len(values)}")
        require(abs(s["min"] - min(values)) <= tol and abs(s["max"] - max(values)) <= tol, f"{what}: {name}: min/max {s['min']}/{s['max']}, counted {min(values)}/{max(values)}")
        require(abs(s["mean"] - sum(values) / len(values)) <= tol, f"{what}: {name}: mean {s['mean']}, counted {sum(values) / len(values)}")
    return series


def judge_screen(f: dict, res: dict, label: str, what: str):
    """What the tab shows for the result: the facts (the method is the engine's label, which must carry the label of the feature) and, for each estimate, the five numbers, written as the tab writes them,
    from the server's own summary."""
    require("experimental, not validated on real recordings" in label, f"{what}: the label of the engine is {label!r}")
    require(f["resultFacts"] == ["50", "0.2 seconds", "0:00:10", label], f"{what}: the facts of the result on the screen: {f['resultFacts']}")
    for s in res["series"]:
        want = [str(s["n_numbers"]), str(s["n"] - s["n_numbers"]), format_value(s["min"]), format_value(s["mean"]), format_value(s["max"])]
        require(f["tracks"].get(s["id"]) == want, f"{what}: {s['id']} on the screen {f['tracks'].get(s['id'])}, worked out from the summary {want}")
    require(list(f["tracks"]) == ["sound_level_est", "sound_above_background_est", "pitch_est"], f"{what}: the cards on the screen {list(f['tracks'])}")


def download(page: "cdp.Page", folder: Path, name: str, timeout: float = 60) -> bytes:
    """A real click on the download button; the file that the browser saves under `name` in `folder`."""
    page.allow_downloads(str(folder))
    tap(page, f"{P} button", "Download the numbers (CSV)")
    target = folder / name
    end = time.time() + timeout
    while time.time() < end:
        if target.exists() and target.stat().st_size > 0 and not list(folder.glob("*.crdownload")):
            time.sleep(0.15)
            return target.read_bytes()
        time.sleep(0.1)
    raise Check(f"the browser saved no {name} (found: {sorted(p.name for p in folder.iterdir())}); the tab says {facts(page)['messages']}")


def clear_field(page: "cdp.Page"):
    page.key("a", modifiers=2)
    page.key("Backspace")


def finish_job(timeout: float = 120.0):
    require(api_voice.current().jobs.join(timeout), "the analysis did not end")


def story_flow(ctx: Ctx):
    """The whole flow on the real routes with the real reader and the real baseline engine on a tone of 220 Hz: Analyse is refused before the confirmation (engine and reader untouched); Confirm and Analyse with real
    clicks; the numbers on the screen against the server's answer and against what is worked out here; the offset is required; the file saved by a real click is read by the real importer and by the real session;
    Forget; Withdraw."""
    world = ctx.recordings()
    counters = ctx.rig.fresh()
    page = open_tab(world.url, ctx.edge, world.rid)
    notes = []
    try:
        # ---- 1. before the confirmation: the server refuses, nothing is decoded, no engine is made
        status, doc = world.json("POST", world.rel("/analyse"))
        require(status == 412 and doc.get("code") == "not_confirmed" and cv.check_refusal(status, doc) == [], f"analyse before the confirmation: {status} {doc}")
        status, doc = world.json("POST", world.rel("/confirm"), {"version": 1, "mark": "0" * 12})
        require(status == 409 and doc.get("code") == "file_changed", f"a confirmation for another file: {status} {doc}")
        shown = world.status()
        status, doc = world.json("POST", world.rel("/confirm"), {"version": 2, "mark": shown["file"]["mark"]})
        require(status == 409 and doc.get("code") == "confirmation_version", f"a confirmation of another text: {status} {doc}")
        status, doc = world.json("POST", world.rel("/confirm"), {"version": 1, "mark": shown["file"]["mark"], "reference": "F-1"})
        require(status == 400 and doc.get("code") == "request_invalid", f"a confirmation with an extra field: {status} {doc}")
        require(counters.snapshot() == counters.nothing_happened() and world.status()["state"] == "needs_confirmation", f"a refusal decoded sound or made an engine: {counters.snapshot()}")
        require(facts(page)["buttons"]["Analyse"]["disabled"] is True, "the page offers Analyse before the confirmation")
        notes.append("Analyse, a wrong mark, another text and an extra field are all refused (412, 409, 409, 400) with the engine and the reader untouched")
        # ---- 2. the confirmation with real clicks: nothing is decoded yet
        confirm_by_clicks(page)
        f = facts(page)
        require(f["state"] == "ready" and f["buttons"]["Analyse"]["disabled"] is False, f"after the confirmation: {f['state']} {f['buttons']}")
        require(counters.snapshot() == counters.nothing_happened(), f"the confirmation decoded sound or made an engine: {counters.snapshot()}")
        require(world.status()["confirmation"]["given"] is True, "the server does not hold the confirmation")
        # ---- 3. Analyse with a real click, the real engine
        tap(page, f"{P} button", "Analyse")
        wait_until(lambda: facts(page)["state"] == "done", "the analysis to be done", 120, page=page)
        finish_job()
        snap = counters.snapshot()
        require(snap["made"] == 1 and snap["calls"] == 1, f"the engine was made {snap['made']} times and called {snap['calls']} times")
        require(snap["frames"] == int(SOUND_SECONDS * 16000), f"{snap['frames']} frames were decoded, the file has {int(SOUND_SECONDS * 16000)} (each once)")
        require(counters.opener.opened == counters.opener.closed, f"{counters.opener.opened} openings, {counters.opener.closed} closings: a file was left open")
        # ---- 4. the numbers: the server's answer, the file of numbers, the screen
        status, res = world.json("GET", world.rel("/result"))
        problems = cv.check_result(res, rows=STEPS) + cv.check_no_leaks(res, secrets=world.secrets())
        require(status == 200 and not problems, f"the result answer: {status} {problems[:3]}")
        status, headers, raw = world.call("GET", world.rel("/sound_estimates.csv?offset_s=12.5"))
        require(status == 200, f"the numbers file: {status}")
        problems = cv.check_csv_response(headers, raw, name="sound_estimates.csv") + cv.check_no_leaks(raw, secrets=world.secrets())
        require(not problems, f"the numbers file: {problems[:3]}")
        rows = csv_rows(raw)
        notes.append(judge_tone(rows, "the file of numbers"))
        judge_summary(res, rows, "the summary")
        f = facts(page)
        require(f["sections"]["result"] and f["sections"]["download"], f"the result is not on the screen: {f['sections']}")
        judge_screen(f, res, world.status()["engine"]["label"], "the screen")
        require(f["banner"] == EXPERIMENTAL_NOTE, "the experimental note went away with the result")
        media = page.evaluate(f"document.querySelectorAll('{P} canvas, {P} audio, {P} video, {P} svg, {P} img').length")
        require(media == 0, f"the tab holds {media} pictures or media elements: it shows numbers only")
        notes.append("the screen shows the server's own numbers (counts, lowest, average, highest of the three estimates) and nothing but numbers")
        # ---- 5. the offset is required: the download is off and nothing is asked for until a usable number is typed
        csv_before = [p for m, p in world.voice_requests() if "sound_estimates.csv" in p]
        f = facts(page)
        require(f["buttons"]["Download the numbers (CSV)"]["disabled"] is True and f["offset"] == "" and f["offsetOk"] == "no", f"the download before an offset: {f['buttons']} {f['offset']!r}")
        require(f["offsetState"] == "Enter the offset first. The download stays off until you do.", f"the offset says {f['offsetState']!r}")
        tap(page, f"{P} .vc-offset")
        for typed, ok in (("abc", False), ("86400.5", False), ("1e3", False), ("0x10", False), ("-86400", True), ("86400", True), ("12.5", True)):
            clear_field(page)
            type_text(page, typed)
            f = facts(page)
            require(f["offset"] == typed, f"the offset field holds {f['offset']!r} instead of {typed!r}")
            require((f["buttons"]["Download the numbers (CSV)"]["disabled"] is False) is ok, f"the offset {typed!r}: the download is {f['buttons']['Download the numbers (CSV)']}, usable: {ok}")
            if not ok:
                require(f["offsetState"] == "That is not a usable offset. Use a number of seconds such as 12.5 or -3, between -86,400 and 86,400.", f"the offset {typed!r}: the tab says {f['offsetState']!r}")
        require(f["offsetState"] == "The numbers will be placed 12.5 seconds after the start of the video.", f"the offset 12.5: the tab says {f['offsetState']!r}")
        require([p for m, p in world.voice_requests() if "sound_estimates.csv" in p] == csv_before, "a request for the numbers file went out before the click on Download")
        notes.append("the download stays off for abc, 86400.5, 1e3 and 0x10 and on for -86400, 86400 and 12.5; no request for the file before the click")
        # ---- 6. the download by a real click, then the real importer and the real session
        folder = ctx.download_dir()
        saved = download(page, folder, "sound_estimates.csv")
        mine = [p for m, p in world.voice_requests() if "sound_estimates.csv" in p][len(csv_before):]
        require(len(mine) == 1 and mine[0].endswith("sound_estimates.csv?offset_s=12.5"), f"the click asked for {mine}")
        require(saved == raw, f"the saved file is not the file of the server ({len(saved)} and {len(raw)} bytes)")
        require(sorted(p.name for p in folder.iterdir()) == ["sound_estimates.csv"], f"the download folder holds {sorted(p.name for p in folder.iterdir())}")
        require("The file was handed to your browser." in facts(page)["messages"]["download"], f"the tab says {facts(page)['messages']['download']!r}")
        parsed = signals.parse_signals(folder / "sound_estimates.csv", "UTC")
        require(parsed.rows == STEPS and len(parsed) == 3 and parsed.stem == "sound_estimates", f"the importer: {parsed.rows} rows, {len(parsed)} tracks, stem {parsed.stem!r}")
        require(all("could not" not in n for n in parsed.notes) and not [n for n in parsed.notes if "no numbers" in n and "pitch" not in n], f"the importer made notes {parsed.notes}")
        start_ns = world.infos["main"]["start_ns"]
        want_times = [start_ns + 12_500_000_000 + i * 200_000_000 for i in range(STEPS)]
        require(list(parsed.t_ns) == want_times, f"the times of the rows: first {list(parsed.t_ns)[:2]}, worked out {want_times[:2]}")
        kinds = [(t.kind, t.label, t.unit) for t in parsed]
        require(kinds == [("line", "sound_level_est", "dBFS"), ("line", "sound_above_background_est", "0-1"), ("line", "pitch_est", "Hz")], f"the tracks: {kinds}")
        sess = Session.open(world.zips["main"][0], signals=[folder / "sound_estimates.csv"], tz="Europe/Vienna")
        imported = [t for t in sess.tracks if t.source.startswith("imported")]
        require(len(imported) == 3 and {t.group for t in imported} == {"Imported: sound_estimates"}, f"the session groups {[t.group for t in imported]}")
        require(all(abs(t.t_ms[0] - 12500.0) < 1e-6 and abs(t.t_ms[1] - t.t_ms[0] - 200.0) < 1e-6 for t in imported), f"the first times in the session: {[t.t_ms[:2] for t in imported]}")
        sess.set_offsets({imported[0].source: 3.0})
        shifted = [t for t in sess.effective_tracks() if t.source == imported[0].source][0]
        require(abs(shifted.t_ms[0] - 15500.0) < 1e-6, f"the shift of the Alignment tab does not apply: {shifted.t_ms[0]}")
        notes.append(f"the file saved by the click equals the server's file; the importer reads {parsed.rows} rows and 3 'line' tracks at start + 12.5 s + i x 0.2 s; the session groups them as 'Imported: sound_estimates' and the Alignment shift applies")
        # a file without an offset is named for what it is
        status, headers, unaligned = world.call("GET", world.rel("/sound_estimates.csv"))
        require(status == 200 and headers.get("content-disposition") == 'attachment; filename="sound_estimates_unaligned.csv"', f"without an offset the file is named {headers.get('content-disposition')}")
        offered = [b for b in facts(page)["buttons"] if "naligned" in b]
        require(offered == [], f"the tab offers the unaligned file: {offered}")
        # ---- 7. what the tab said, the answers and the numbers file hold no name, path, id or token
        notes.append(tab_wording(page, world.secrets(), "flow"))
        leaks = cv.check_no_leaks([json.dumps(w) for w in page.evaluate("window.__writes")], secrets=world.secrets()[:1])
        require(not leaks, f"what the page sent: {leaks[:2]}")
        # ---- 8. Forget with a real click: the numbers go, the file stays confirmed
        tap(page, f"{P} button", "Forget the results")
        wait_until(lambda: not facts(page)["sections"]["result"], "the numbers to go from the screen", 20, page=page)
        f = facts(page)
        require(f["state"] == "ready" and f["offset"] == "" and f["buttons"]["Analyse"]["disabled"] is False, f"after Forget: {f['state']} offset {f['offset']!r} {f['buttons']}")
        status, doc = world.json("GET", world.rel("/result"))
        require(status == 409 and doc["code"] == "no_result", f"after Forget the result route says {status} {doc}")
        status, _, _ = world.call("GET", world.rel("/sound_estimates.csv?offset_s=1"))
        require(status == 409, f"after Forget the numbers file is served: {status}")
        # ---- 9. Withdraw with a real click: a new confirmation is needed, the engine is not called again
        made = counters.snapshot()
        tap(page, f"{P} button", "Withdraw the confirmation")
        wait_until(lambda: facts(page)["state"] == "needs_confirmation", "the tab to ask for a new confirmation", 20, page=page)
        status, doc = world.json("POST", world.rel("/analyse"))
        require(status == 412 and doc["code"] == "not_confirmed", f"analyse after Withdraw: {status} {doc}")
        require(counters.snapshot() == made, f"after Withdraw the engine or the reader ran: {made} -> {counters.snapshot()}")
        require(facts(page)["buttons"]["Analyse"]["disabled"] is True and facts(page)["buttons"]["Confirm"]["disabled"] is True, "after Withdraw the page offers Analyse or an empty Confirm")
        require(counters.opener.opened == counters.opener.closed, f"{counters.opener.opened} openings, {counters.opener.closed} closings at the end")
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "voice_flow.png"))
        return "; ".join(notes)
    finally:
        page.close()


STORIES.append(("the whole flow with the real engine on a tone: refused before the confirmation, Confirm and Analyse by clicks, the numbers on the screen against the server and against the worked-out values, "
                "the offset required, the file saved by a click read by the importer and the session, Forget, Withdraw", story_flow))


# ---------------------------------------------------------------------------------------------------------------------------------
# progress, Stop, a page that is not on the screen
# ---------------------------------------------------------------------------------------------------------------------------------
HIDE_PAGE = ("Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true }); Object.defineProperty(document, 'hidden', { value: true, configurable: true });"
             "document.dispatchEvent(new Event('visibilitychange'));")
SHOW_PAGE = ("Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true }); Object.defineProperty(document, 'hidden', { value: false, configurable: true });"
             "document.dispatchEvent(new Event('visibilitychange'));")


def tab_until(page: "cdp.Page", text: str, limit: int = 20):
    """Real Tab presses until the button with this text has the focus."""
    for _ in range(limit):
        page.key("Tab")
        if page.evaluate("document.activeElement.textContent.trim()") == text:
            return
    raise Check(f"{limit} presses of Tab did not reach {text!r}; the focus is on {page.evaluate('document.activeElement.outerHTML.slice(0, 100)')}")


def progress_polls(world: World) -> int:
    return sum(1 for m, p in world.srv.requests if m == "GET" and p.endswith("/voice/progress"))


def scripted_summary(n: int) -> dict:
    """The summary that the scripted numbers of voice_oracle.scripted_values(n) must give, by plain arithmetic (rounded to the places of the file of numbers: 2, 3 and 1)."""
    level, above, pitch = vo.scripted_values(n)
    out = {}
    for name, values, decimals in (("sound_level_est", level, 2), ("sound_above_background_est", above, 3), ("pitch_est", pitch, 1)):
        numbers = [x for x in values if x is not None]
        out[name] = {"n": n, "n_numbers": len(numbers), "min": float(vo.quantised(min(numbers), decimals)), "max": float(vo.quantised(max(numbers), decimals)),
                     "mean": float(vo.quantised(sum(numbers) / len(numbers), decimals)), "tol": 0.5 * 10 ** -decimals + 1e-9}
    return out


def story_progress(ctx: Ctx):
    """An engine that waits for the driver: the bar and the time left on the screen against the server's progress answer; no poll while the tab is not shown (another tab, the drawer closed, the page hidden), with a
    positive control; Stop with a real click: 'Stopping ...' with the focus kept, Analyse refused as busy meanwhile, the engine is not asked again after the stop and nothing is kept; then a second run to the end."""
    world = ctx.recordings()
    gates = [threading.Event() for _ in STEP_FRACTIONS]
    reached = [threading.Event() for _ in STEP_FRACTIONS]
    counters = ctx.rig.fresh(make=lambda: SteppedEngine(gates, reached))
    page = open_tab(world.url, ctx.edge, world.rid)
    notes = []
    try:
        confirm_by_clicks(page)
        tap(page, f"{P} button", "Analyse")
        wait_until(lambda: reached[0].is_set(), "the engine to reach its first step", 30, page=page)
        engine = ctx.rig.engines[0]
        wait_until(lambda: facts(page)["progress"] == 25, "the bar to say 25", 30, page=page)
        f = facts(page)
        require(f["state"] == "running" and f["progressLine"] == "25 % done.", f"the tab says {f['state']} {f['progressLine']!r}")
        require(f["eta"] == "Time left: about 2 minutes.", f"the time left on the screen is {f['eta']!r} (90 s is 1.5 minutes: about 2 minutes)")
        require("Stop the analysis" in f["buttons"] and "Analyse" not in f["buttons"], f"the buttons while it runs: {list(f['buttons'])}")
        status, doc = world.json("GET", world.rel("/progress"))
        require(status == 200 and cv.check_progress(doc) == [] and doc["state"] == "running" and doc["fraction"] == 0.25 and doc["eta_s"] == ETA_S and doc["stopping"] is False, f"the progress answer: {doc}")
        sdoc = world.status()
        require(sdoc["state"] == "running" and sdoc["can"]["cancel"] is True and sdoc["can"]["analyse"] is False and cv.check_status(sdoc) == [], f"the status while it runs: {sdoc['state']} {sdoc['can']}")
        notes.append("25 %, 'Time left: about 2 minutes.' (90 s) on the screen and in the server's progress answer")
        # ---- no poll while the tab is not shown (judged by the server's request log; the positive control: polls arrive while it is shown)
        wait_s = 4.0                                                     # four poll intervals of the tab (once a second)
        control = progress_polls(world)
        wait_until(lambda: progress_polls(world) >= control + 2, "polls while the tab is shown (the positive control)", 20, page=page)

        def hidden_then_shown(how: str, hide, show):
            hide()
            settle_page(page)
            mark = progress_polls(world)
            time.sleep(wait_s)
            polls = progress_polls(world) - mark
            require(polls == 0, f"{how}: {polls} polls went out while the tab was not shown")
            show()
            wait_until(lambda: progress_polls(world) >= mark + 1, f"{how}: the polls to start again when the tab is shown", 30, page=page)
            notes.append(f"{how}: 0 polls in {wait_s:.0f} s, then polling again")

        hidden_then_shown("another tab chosen", lambda: tap(page, "#an-tab-metrics"), lambda: tap(page, "#an-tab-voice"))
        hidden_then_shown("drawer closed", lambda: tap(page, "#analysis .an-close"), lambda: (page.evaluate(FOCUS_OUT), page.key("m", code="KeyM")))
        require(page.evaluate(shell.DRAWER) == "open", "the drawer did not open again with the M key")
        hidden_then_shown("page hidden (emulated)", lambda: page.evaluate(HIDE_PAGE), lambda: page.evaluate(SHOW_PAGE))
        # ---- step two, then Stop with a real click while the engine waits at its second gate
        gates[0].set()
        wait_until(lambda: reached[1].is_set(), "the engine to reach its second step", 30, page=page)
        wait_until(lambda: facts(page)["progress"] == 50, "the bar to say 50", 30, page=page)
        tab_until(page, "Stop the analysis")                              # (the viewer keeps a mouse click from leaving the focus on a button, so the focus is judged for the keyboard: Tab to the button, Enter)
        page.key("Enter")
        wait_until(lambda: "Stopping ..." in facts(page)["buttons"], "the button to say Stopping ...", 20, page=page)
        f = facts(page)
        require(f["buttons"]["Stopping ..."]["aria"] == "true" and f["active"] == "Stopping ...", f"the stop button while stopping: {f['buttons']['Stopping ...']}, the focus is on {f['active']!r}")
        require(f["eta"] == "Stopping ...", f"the time left line says {f['eta']!r} while stopping")
        status, doc = world.json("GET", world.rel("/progress"))
        require(doc["stopping"] is True and doc["state"] == "running", f"the progress answer after Stop: {doc}")
        status, doc = world.json("POST", world.rel("/analyse"))
        require(status == 409 and doc["code"] == "busy" and cv.check_refusal(status, doc) == [], f"analyse while the engine still runs: {status} {doc}")
        made = counters.snapshot()
        require(made["made"] == 1 and made["calls"] == 1, f"a second engine was made while one ran: {made}")
        gates[1].set()
        wait_until(lambda: facts(page)["state"] == "cancelled", "the tab to say that the analysis was stopped", 30, page=page)
        finish_job()
        require(engine.answers == [True, True, False] and engine.steps_run == 2 and not reached[2].is_set(), f"the engine was asked {engine.answers} and ran {engine.steps_run} steps: it must stop at the first 'no'")
        f = facts(page)
        require(f["stateText"] == "The analysis was stopped. Nothing was kept.", f"the tab says {f['stateText']!r}")
        require(not f["sections"]["result"] and not f["sections"]["download"], f"numbers are on the screen after a stop: {f['sections']}")
        require(f["active"] == "Analysis", f"the focus went to {f['active']!r} when the stop button went away (it must be the heading, not Analyse again)")
        posts = [x for x in world.srv.requests if x[0] == "POST"]
        page.key("Enter")                                                # a second press of Enter on what has the focus now starts nothing
        settle_page(page)
        require([x for x in world.srv.requests if x[0] == "POST"] == posts, "a press of Enter after the stop button went away sent a request")
        sdoc = world.status()
        require(sdoc["state"] == "cancelled" and sdoc["result"] is None and sdoc["outcome"]["code"] == "cancelled" and cv.check_status(sdoc) == [], f"the status after the stop: {sdoc['state']} {sdoc['outcome']}")
        status, doc = world.json("GET", world.rel("/result"))
        require(status == 409 and doc["code"] == "no_result", f"after a stop the result route says {status} {doc}")
        notes.append("Stop (Tab to the button, Enter): 'Stopping ...' with the focus kept, analyse refused as busy, the engine asked [True, True, False] and run twice, nothing kept, the focus on the heading 'Analysis' (and a press of Enter there sends nothing)")
        # ---- a second run to the end: the numbers are the scripted ones
        for g in gates:
            g.set()
        tap(page, f"{P} button", "Analyse again")
        wait_until(lambda: facts(page)["state"] == "done", "the second analysis to be done", 60, page=page)
        finish_job()
        status, res = world.json("GET", world.rel("/result"))
        require(status == 200 and cv.check_result(res, rows=STEPS) == [] and res["engine"] == "stepped", f"the second result: {status} {res.get('engine')}")
        want = scripted_summary(STEPS)
        for s in res["series"]:
            w = want[s["id"]]
            require(s["n"] == w["n"] and s["n_numbers"] == w["n_numbers"] and abs(s["min"] - w["min"]) <= w["tol"] and abs(s["max"] - w["max"]) <= w["tol"] and abs(s["mean"] - w["mean"]) <= w["tol"],
                    f"{s['id']}: the server says {s}, worked out {w}")
        f = facts(page)
        for s in res["series"]:
            require(f["tracks"][s["id"]] == [str(s["n_numbers"]), str(s["n"] - s["n_numbers"]), format_value(s["min"]), format_value(s["mean"]), format_value(s["max"])], f"{s['id']} on the screen: {f['tracks'][s['id']]}")
        require(counters.snapshot()["made"] == 2, f"the engine was made {counters.snapshot()['made']} times for two analyses")
        require(counters.opener.opened == counters.opener.closed, f"{counters.opener.opened} openings, {counters.opener.closed} closings")
        notes.append("the second run gives the scripted numbers (40 pitches of 50 steps, level -90 to -41), on the screen as on the server")
        no_incidents(page)
        return "; ".join(notes)
    finally:
        for g in gates:
            g.set()                                                      # (an engine that is still waiting must not outlive the story)
        page.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# a file that changed
# ---------------------------------------------------------------------------------------------------------------------------------
class Replaced:
    """The sound file of a recording, replaced by another with the same size and the same time stamp; put back by close()."""

    def __init__(self, path: Path):
        self.path = path
        self.original = path.read_bytes()
        stat = path.stat()
        self.times = (stat.st_atime_ns, stat.st_mtime_ns)

    def swap(self, data: bytes):
        require(len(data) == len(self.original), "premise: the other file has another size")
        self.path.write_bytes(data)
        os.utime(self.path, ns=self.times)

    def close(self):
        self.path.write_bytes(self.original)
        os.utime(self.path, ns=self.times)


def median_pitch(rows) -> float:
    values = sorted(r[3] for r in rows if r[3] is not None)
    return values[len(values) // 2]


def story_changed(ctx: Ctx):
    """A file that was replaced (same size, same time stamp, other content) after the confirmation: the confirmation is void, the engine is never called, the tab says so and asks again, the numbers belong to
    the NEW file; a swap between the request and the start of the job (inside the gate) is refused the same way; numbers on the screen go when the file changes underneath them."""
    world = ctx.recordings()
    swap = {"on": False, "done": False}
    changed = Replaced(world.wav("main"))
    other = tone_file(freq=300.0)
    third = tone_file(freq=260.0)                                        # (a file that was never analysed: numbers that were worked out for a file stay with that file's content)

    def hook(name):                                                      # called by the gate after each step, outside its lock: the file is swapped between 'authorize' and the job's start
        if name == "authorize" and swap["on"] and not swap["done"]:
            swap["done"] = True
            changed.swap(third)

    counters = ctx.rig.fresh(gate_hook=hook)
    page = open_tab(world.url, ctx.edge, world.rid)
    notes = []
    try:
        # ---- replaced after the confirmation, before Analyse
        confirm_by_clicks(page)
        require(facts(page)["buttons"]["Analyse"]["disabled"] is False, "premise: Analyse is on after the confirmation")
        changed.swap(other)
        tap(page, f"{P} button", "Analyse")
        wait_until(lambda: facts(page)["state"] == "needs_confirmation", "the tab to ask for a new confirmation", 30, page=page)
        f = facts(page)
        require(f["messages"]["run"] == "The analysis was not started. " + voice.SENTENCES["file_changed"], f"the tab says {f['messages']['run']!r} about the refusal")
        require(f["changedNote"] is not None and "not the one that was confirmed" in f["changedNote"], f"the note about a changed file: {f['changedNote']!r}")
        require(f["tick"] is False and f["reference"] == "" and f["buttons"]["Analyse"]["disabled"] is True and f["buttons"]["Confirm"]["disabled"] is True, f"after the refusal: {f['buttons']} tick {f['tick']}")
        require(counters.snapshot() == counters.nothing_happened(), f"a changed file reached the reader or the engine: {counters.snapshot()}")
        status, doc = world.json("POST", world.rel("/analyse"))
        require(status == 409 and doc["code"] == "file_changed" and cv.check_refusal(status, doc) == [], f"analyse for a changed file: {status} {doc}")
        require(world.status()["confirmation"] == {**world.status()["confirmation"], "given": False, "changed": True}, "the server does not say that the confirmation is for another file")
        notes.append("a file replaced after the confirmation (same size, same time stamp): Analyse is refused (409 file_changed), the tab asks again with the note, engine and reader untouched")
        # ---- the new confirmation gives the numbers of the NEW file
        confirm_by_clicks(page)
        tap(page, f"{P} button", "Analyse")
        wait_until(lambda: facts(page)["state"] == "done", "the analysis of the new file to be done", 120, page=page)
        finish_job()
        status, headers, raw = world.call("GET", world.rel("/sound_estimates.csv?offset_s=0"))
        rows = csv_rows(raw)
        pitch = median_pitch(rows)
        require(abs(pitch - 300.0) <= 300.0 * PITCH_TOL_PERCENT / 100, f"the numbers are of the file that is there: the pitch is {pitch}, worked out 300 (the old file: 220)")
        require(counters.snapshot()["made"] == 1 and counters.snapshot()["calls"] == 1, f"the engine was made {counters.snapshot()['made']} times")
        notes.append(f"after a new confirmation the numbers are those of the new file (pitch {pitch:g} Hz, not 220)")
        # ---- the numbers on the screen go when the file changes under them (the next look at the folder)
        offset_text = "5"
        tap(page, f"{P} .vc-offset")
        type_text(page, offset_text)
        require(facts(page)["buttons"]["Download the numbers (CSV)"]["disabled"] is False, "premise: the download is on")
        changed.swap(tone_file(freq=SOUND_HZ))
        tab_to(page, "metrics")                                          # (a look at the folder is made when the tab comes to the front)
        tab_to(page, "voice")
        wait_until(lambda: facts(page)["state"] == "needs_confirmation", "the numbers to go and the tab to ask again", 30, page=page)
        f = facts(page)
        require(not f["sections"]["result"] and not f["sections"]["download"] and f["offset"] in (None, ""), f"after the file changed under them the numbers are still on the screen: {f['sections']} offset {f['offset']!r}")
        status, doc = world.json("GET", world.rel("/result"))
        require(status == 409 and doc["code"] == "no_result", f"the result of the old file is served for the new one: {status} {doc}")
        status, _, _ = world.call("GET", world.rel("/sound_estimates.csv?offset_s=5"))
        require(status == 409, f"the numbers file of the old file is served: {status}")
        notes.append("numbers on the screen, a typed offset and the download go when the file changes underneath them (the next look: choosing the tab again); the server serves nothing of the old file")
        # ---- a swap between the request and the start of the job (the file is replaced inside the gate, after authorize, by a file that was never analysed)
        confirm_by_clicks(page)                                          # (the file that is there now, the 220 Hz one, is what gets confirmed; the gate then swaps in a 260 Hz one)
        made = counters.snapshot()
        swap["on"], swap["done"] = True, False
        tap(page, f"{P} button", "Analyse")
        wait_until(lambda: swap["done"] and facts(page)["state"] == "needs_confirmation", "the tab to ask again after a swap inside the gate", 30, page=page)
        require(counters.snapshot() == made, f"a file swapped between the request and the start reached the reader or the engine: {made} -> {counters.snapshot()}")
        status, doc = world.json("GET", world.rel(""))
        require(doc["state"] == "needs_confirmation" and doc["confirmation"]["given"] is False, f"after the swap the status says {doc['state']} {doc['confirmation']}")
        swap["on"] = False
        notes.append("a file swapped between the request and the start of the job is refused the same way (the fingerprint is worked out again on the opened file), engine and reader untouched")
        no_incidents(page)
        return "; ".join(notes)
    finally:
        changed.close()
        page.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# the states without a usable file
# ---------------------------------------------------------------------------------------------------------------------------------
def story_states(ctx: Ctx):
    """No folder, two files, a renamed video file, two recordings in one folder: the server's sentence and one button, nothing decoded, nothing of a name; 'Look at the folder again' with a real click finds
    the file when the owner has put it there (a folder made, a second file taken away); with two recordings in one folder nothing of the folder is listed or opened at all."""
    world = ctx.recordings()
    counters = ctx.rig.fresh()
    notes = []
    undo = []
    try:
        cases = (("none", "no_file", None), ("many", "several_files", None), ("bad", "unreadable", ("compressed_container", "not_wav")), ("twin", "several_recordings", None))
        for kind, state, problem_codes in cases:
            seen_events, opened_before = len(SEEN), counters.opener.opened
            page = open_tab(world.url, ctx.edge, world.rids[kind])
            try:
                f = facts(page)
                doc = world.status(kind)
                want = doc["problem"]["text"] if problem_codes else voice.STATE_TEXT[state]
                require(f["state"] == state and doc["state"] == state and f["stateText"] == want, f"{kind}: the tab says {f['state']} {f['stateText']!r}, the server {doc['state']}, worked out {want!r}")
                if problem_codes:
                    require(doc["problem"]["code"] in problem_codes and doc["can"] == {k: False for k in doc["can"]}, f"{kind}: the problem {doc['problem']} {doc['can']}")
                require(list(f["buttons"]) == ["Look at the folder again"], f"{kind}: the buttons are {list(f['buttons'])}")
                require(f["sections"] == {"file": True, "confirm": False, "run": False, "result": False, "download": False} and f["emptyBox"], f"{kind}: the sections {f['sections']}")
                require(f["banner"] == EXPERIMENTAL_NOTE, f"{kind}: the note says {f['banner']!r}")
                problems = cv.check_status(doc) + cv.check_no_leaks(doc, secrets=world.secrets()) + cv.check_no_leaks(tab_texts(page), secrets=world.secrets())
                require(not problems, f"{kind}: {problems[:3]}")
                status, refused = world.json("POST", world.rel("/analyse", kind))
                require(status in (409, 400) and cv.check_refusal(status, refused) == [] and refused["code"] in (state, "not_wav", "compressed_container", "unreadable"), f"{kind}: analyse answers {status} {refused}")
                status, refused = world.json("POST", world.rel("/confirm", kind), {"version": 1, "mark": "0" * 12})
                require(status in (409, 400) and cv.check_refusal(status, refused) == [], f"{kind}: confirm answers {status} {refused}")
                require(counters.snapshot() == counters.nothing_happened(), f"{kind}: sound was decoded or an engine made: {counters.snapshot()}")
                events = seen_since(seen_events)
                if kind in ("none", "many", "twin"):
                    require(counters.opener.opened == opened_before, f"{kind}: a file was opened ({counters.opener.opened - opened_before} times) although there is none to read")
                else:
                    require(counters.opener.opened > opened_before, f"{kind}: the file was not even looked at")
                if kind == "twin":
                    folder_events = [e for e in events if str(world.voice["twin"]).lower().replace("/", "\\") in e[1]]
                    require(folder_events == [], f"two recordings share a folder, and the folder called voice was touched: {folder_events[:3]}")
                notes.append(f"{kind}: {state}")
                # ---- a real click on 'Look at the folder again' finds what the owner put there
                if kind == "none":
                    folder = world.zips["none"][0].parent / "voice"
                    folder.mkdir()
                    undo.append(lambda folder=folder: shutil.rmtree(folder, ignore_errors=True))
                    (folder / "walk.wav").write_bytes(tone_file())
                    WATCHED.append(str(folder).lower().replace("/", "\\"))
                    tap(page, f"{P} button", "Look at the folder again")
                    wait_until(lambda: facts(page)["state"] == "needs_confirmation", "the tab to find the file that was put there", 20, page=page)
                    f = facts(page)
                    require(f["fileFacts"] == ["0:00:10", "16,000 per second", "1", "312.5 KB"] and f["confirmForm"] and f["buttons"]["Confirm"]["disabled"] is True, f"{kind}: after the click {f['fileFacts']} {f['buttons']}")
                    notes.append("none: a real click found the file that was put into a new folder called voice")
                if kind == "many":
                    second = world.voice["many"] / "second.wav"
                    hidden = world.voice["many"] / "second.txt"
                    second.rename(hidden)
                    undo.append(lambda a=hidden, b=second: a.rename(b) if a.exists() else None)
                    tap(page, f"{P} button", "Look at the folder again")
                    wait_until(lambda: facts(page)["state"] == "needs_confirmation", "the tab to find the one file that is left", 20, page=page)
                    notes.append("many: a real click found the one file that was left (a file that is not a .wav does not count)")
                no_incidents(page)
            finally:
                page.close()
        return "; ".join(notes)
    finally:
        for fn in reversed(undo):
            with contextlib.suppress(Exception):
                fn()


STORIES.extend([("progress, Stop and a tab that is not shown: the bar and the time left (a stepped engine), no poll while another tab is chosen, the drawer is closed or the page is hidden, Stop by keyboard, "
                 "the engine is not asked again, nothing kept, a second run to the end", story_progress),
                ("a file that changed: replaced after the confirmation (same size, same time stamp), swapped inside the gate, replaced under numbers on the screen: the confirmation is void, no engine, the new file's numbers", story_changed),
                ("the states without a usable file: no folder, two files, a renamed video file and two recordings in one folder: the server's sentence and one button, nothing decoded, the folder not touched when two recordings share it", story_states)])


# ---------------------------------------------------------------------------------------------------------------------------------
# hostile strings: from the server (rewritten in the page) and from an engine
# ---------------------------------------------------------------------------------------------------------------------------------
# what is in the tab, as a census: how many elements of each kind, how many handlers, whether anything that could run or load has been made, and whether the page's own variable was touched
CENSUS = """(() => { const r = document.querySelector('#an-panel-voice'); const tags = {}; let handlers = 0;
  for (const e of r.querySelectorAll('*')) { tags[e.tagName] = (tags[e.tagName] || 0) + 1; for (const a of e.attributes) if (/^on/i.test(a.name)) handlers++; }
  return { tags, handlers, bad: r.querySelectorAll('img, script, iframe, object, embed, style, svg, link, canvas, audio, video, #pwned').length, pwned: typeof window.__pwned, text: r.textContent }; })()"""
HOSTILE_ENGINE_WORDS = ("onerror", "<img", "<script", vo.CANARY_TEXT, "P07", "secret", "voice.wav", "D:\\Study")


def census(page: "cdp.Page") -> dict:
    return page.evaluate(CENSUS)


def relook(page: "cdp.Page"):
    """The next look at the folder: the tab is chosen again (a status is asked for when it comes to the front)."""
    tab_to(page, "metrics")
    tab_to(page, "voice")
    page.wait_for(TAB_READY, 30)


def no_request_for_x(page: "cdp.Page"):
    urls = [rel_of(u) for u in requests_seen(page)]
    require("x" not in urls and not [u for u in urls if u.endswith("/x")], f"a picture with src=x was asked for: {[u for u in urls if u == 'x' or u.endswith('/x')]}")


def story_hostile(ctx: Ctx):
    """Hostile words create no element: (a) every sentence of the server's answers rewritten in the page into markup that would load a picture and run a script (in the state that waits for a confirmation and in
    the state with numbers), and (b) an engine whose label, error text and time left are markup with the canary and a path: the tab shows only text, makes no element, runs nothing, asks for nothing, and the
    answers of the server hold nothing of the engine's words."""
    world = ctx.recordings()
    counters = ctx.rig.fresh()
    page = open_tab(world.url, ctx.edge, world.rid)
    notes = []
    try:
        # ---- (a) the state that waits for a confirmation
        clean = census(page)
        require(clean["bad"] == 0 and clean["handlers"] == 0 and clean["pwned"] == "undefined", f"premise: the clean tab has {clean['bad']} elements that could run, {clean['handlers']} handlers")
        page.evaluate("window.__hostile = true")
        relook(page)
        wait_until(lambda: "onerror" in census(page)["text"], "the hostile sentences to arrive", 20, page=page)
        hostile = census(page)
        require(hostile["tags"] == clean["tags"], f"hostile sentences changed the elements of the tab: {hostile['tags']} against {clean['tags']}")
        require(hostile["handlers"] == 0 and hostile["bad"] == 0 and hostile["pwned"] == "undefined", f"hostile sentences made {hostile['bad']} elements that can run, {hostile['handlers']} handlers, window.__pwned is {hostile['pwned']}")
        require('<img src=x onerror="window.__pwned=1">' in hostile["text"] and '<script>window.__pwned=2</script>' in hostile["text"], "the hostile sentences are not shown as plain text")
        no_request_for_x(page)
        f = facts(page)
        require(f["state"] == "needs_confirmation" and "<img" in f["stateText"] and "<img" in f["quote"], f"the state line and the confirmation text carry the hostile text as text: {f['stateText'][:60]!r}")
        notes.append(f"the server's words as markup (state line, confirmation text ...): same {sum(hostile['tags'].values())} elements, no handler, no request for the picture, shown as text")
        # ---- (a) the state with numbers (made through the routes, then looked at again)
        page.evaluate("window.__hostile = false")
        status, doc = world.confirm()
        require(status == 200, f"confirm: {status} {doc}")
        status, doc = world.json("POST", world.rel("/analyse"))
        require(status == 202, f"analyse: {status} {doc}")
        finish_job()
        relook(page)
        wait_until(lambda: facts(page)["state"] == "done", "the numbers to be on the screen", 30, page=page)
        clean = census(page)
        page.evaluate("window.__hostile = true")
        relook(page)
        wait_until(lambda: "onerror" in census(page)["text"], "the hostile sentences to arrive (numbers)", 20, page=page)
        hostile = census(page)
        require(hostile["tags"] == clean["tags"] and hostile["handlers"] == 0 and hostile["bad"] == 0 and hostile["pwned"] == "undefined", f"the state with numbers: {hostile['tags']} against {clean['tags']}, {hostile['bad']} elements, window.__pwned {hostile['pwned']}")
        f = facts(page)
        require(any("<img" in c for c in f["resultFacts"]) or "<img" in hostile["text"], "the hostile engine label is not shown as text")
        no_request_for_x(page)
        notes.append("the same with numbers on the screen (engine label, track descriptions, units): same elements, no handler, nothing run")
        page.evaluate("window.__hostile = false")
        # ---- (b) an engine that says markup, the canary and a path
        page.close()                                                     # (a new page: the words of part (a) must not be left in hidden parts of the old one)
        counters = ctx.rig.fresh(make=HostileEngine)
        page = open_tab(world.url, ctx.edge, world.rid)
        require(facts(page)["state"] == "needs_confirmation", f"a new service: {facts(page)['state']}")
        status, doc = world.confirm()
        require(status == 200, f"confirm: {status} {doc}")
        status, doc = world.json("POST", world.rel("/analyse"))
        require(status in (202, 409) and cv.check_no_leaks(doc, secrets=HOSTILE_ENGINE_WORDS) == [], f"analyse with the hostile engine: {status} {doc}")
        finish_job()
        relook(page)
        answers = []
        for rel in ("", "/progress", "/result", "/sound_estimates.csv?offset_s=0"):
            status, headers, raw = world.call("GET", world.rel(rel))
            answers.append((rel, status, raw))
        leaks = cv.check_no_leaks([raw for _, _, raw in answers], secrets=HOSTILE_ENGINE_WORDS)
        require(not leaks, f"an answer of the server holds the engine's words: {leaks[:3]}")
        sdoc = json.loads(answers[0][2])
        require(sdoc["state"] in ("failed", "ready", "needs_confirmation") and cv.check_status(sdoc) == [], f"the status after the hostile engine: {sdoc['state']}")
        # relook() only waits until the tab is ready, which the old status already satisfies: wait for the tab to show what the server says before its texts are judged (found by the integration run: the
        # tab still said needs_confirmation when the server already said failed)
        wait_until(lambda: facts(page)["state"] == sdoc["state"], f"the tab to show the state that the server reports ({sdoc['state']})", 30, page=page)
        f = facts(page)
        pieces = tab_texts(page)
        for word in HOSTILE_ENGINE_WORDS:
            where = [t[:160] for t in pieces if word in t]
            require(not where, f"the tab shows {word!r} from the engine: {where[:2]} (state {f['state']}, hostile flag {page.evaluate('window.__hostile')})")
        after = census(page)
        require(after["bad"] == 0 and after["handlers"] == 0 and after["pwned"] == "undefined", f"the hostile engine made {after['bad']} elements that can run, {after['handlers']} handlers, window.__pwned {after['pwned']}")
        if sdoc["state"] == "failed":
            require(f["state"] == "failed" and f["stateText"] == voice.SENTENCES["engine_failed"], f"the tab says {f['state']} {f['stateText']!r} instead of the fixed sentence {voice.SENTENCES['engine_failed']!r}")
        no_request_for_x(page)
        no_incidents(page)
        notes.append(f"a hostile engine ({sdoc['state']}): its label, its error text and its time left reach no answer and no text of the tab; the sentence is the fixed one; nothing made, nothing run")
        return "; ".join(notes)
    finally:
        page.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# colours
# ---------------------------------------------------------------------------------------------------------------------------------
COLOUR_PROBE = r"""(() => { const probe = (css, prop) => { const d = document.createElement('div'); d.style[prop] = css; document.body.appendChild(d); const v = getComputedStyle(d)[prop]; d.remove(); return v; };
  const root = document.querySelector('#an-panel-voice'); const cs = (e) => getComputedStyle(e);
  const buttons = [...root.querySelectorAll('button')].filter((b) => !b.hidden && !b.closest('[hidden]'));
  const off = buttons.find((b) => b.textContent.trim() === 'Download the numbers (CSV)'); const on = buttons.find((b) => b.textContent.trim() === 'Forget the results');
  const banner = cs(root.querySelector('.vc-banner')); const quote = root.querySelector('.vc-quote'); const body = cs(document.querySelector('#analysis'));
  return { forced: matchMedia('(forced-colors: active)').matches, dark: matchMedia('(prefers-color-scheme: dark)').matches, bannerColor: banner.color, bannerBorder: banner.borderLeftColor,
    bg: body.backgroundColor, color: body.color, offColor: cs(off).color, offBg: cs(off).backgroundColor, offBorderStyle: cs(off).borderTopStyle, onColor: cs(on).color, onBg: cs(on).backgroundColor,
    canvas: probe('Canvas', 'backgroundColor'), canvasText: probe('CanvasText', 'color'), grayText: probe('GrayText', 'color'), disabledInputBorder: cs(root.querySelector('.vc-offset')).borderTopStyle }; })()"""


def rgb(text: str) -> tuple[float, float, float]:
    nums = [float(x) for x in re.findall(r"[\d.]+", text)[:3]]
    return nums[0], nums[1], nums[2]


def luminance(text: str) -> float:
    r, g, b = (c / 255.0 for c in rgb(text))
    lin = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4          # noqa: E731 - the sRGB formula of WCAG
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def story_colours(ctx: Ctx, scheme: str, forced: bool):
    """The tab with numbers on the screen in dark and in forced (Windows high-contrast) colours: text and background differ and the text can be read (the contrast of WCAG worked out here), the disabled download
    is dashed, forced colours use the system colours."""
    world = ctx.recordings()
    counters = ctx.rig.fresh()
    status, doc = world.confirm()
    require(status == 200, f"confirm: {status}")
    status, doc = world.json("POST", world.rel("/analyse"))
    require(status == 202, f"analyse: {status}")
    finish_job()
    page = open_tab(world.url, ctx.edge, world.rid, scheme=scheme, forced=forced)
    try:
        wait_until(lambda: facts(page)["state"] == "done", "the numbers to be on the screen", 30, page=page)
        r = page.evaluate(COLOUR_PROBE)
        require(r["forced"] is forced, f"media: {r}")
        if scheme == "dark":
            require(r["dark"] is True and luminance(r["bg"]) < 0.25 and luminance(r["color"]) > 0.5, f"the page is not in dark colours: {r['bg']} {r['color']}")
        elif not forced:
            require(luminance(r["bg"]) > 0.5 and luminance(r["color"]) < 0.25, f"the page is not in light colours: {r['bg']} {r['color']}")
        require(r["color"] != r["bg"] and r["bannerColor"] != r["bg"], f"text and background have the same colour: {r}")
        if not forced:
            require(contrast(r["color"], r["bg"]) >= 4.5 and contrast(r["bannerColor"], r["bg"]) >= 4.5, f"the text cannot be read: {contrast(r['color'], r['bg']):.1f} and {contrast(r['bannerColor'], r['bg']):.1f} (4.5 needed)")
            require(contrast(r["onColor"], r["onBg"]) >= 4.5, f"the text of an active button cannot be read: {contrast(r['onColor'], r['onBg']):.1f}")
        require(r["offBorderStyle"] == "dashed" and r["disabledInputBorder"] in ("solid", "dashed"), f"the download that is off is {r['offBorderStyle']} (it should be dashed)")
        if forced:
            require(r["bg"] == r["canvas"] and r["color"] == r["canvasText"], f"forced colours: the drawer is not on Canvas or the text not in CanvasText: {r}")
            require(r["offColor"] == r["grayText"], f"forced colours: a button that is off is not in GrayText: {r['offColor']} against {r['grayText']}")
        if ctx.shots:
            page.screenshot(str(ctx.shots / f"voice_{'forced' if forced else scheme}.png"))
        wording = tab_wording(page, world.secrets(), f"colours {scheme}")
        no_incidents(page)
        return (f"{'forced colours' if forced else scheme + ' colours'}: text {r['color']} on {r['bg']} (contrast {contrast(r['color'], r['bg']):.1f}); the download that is off is dashed; {wording}")
    finally:
        page.close()


STORIES.extend([("hostile words: the server's sentences as markup and an engine's label, error and time left create no element, no handler and no request, and show only as text; the answers hold nothing of the engine", story_hostile),
                ("dark colours with numbers on the screen: readable (WCAG contrast worked out here), the disabled download dashed", lambda ctx: story_colours(ctx, "dark", False)),
                ("forced colours (Windows high contrast) with numbers on the screen: the system colours, the disabled download dashed and in GrayText", lambda ctx: story_colours(ctx, "light", True))])


# ---------------------------------------------------------------------------------------------------------------------------------
# other programs, started in a fresh interpreter: one without the switch, one with every optional feature on
# ---------------------------------------------------------------------------------------------------------------------------------
CHILD = r"""
import json, os, sys, threading
root, notes, selftest, watched, zips = sys.argv[1], sys.argv[2], sys.argv[3] == "1", json.loads(sys.argv[4]), json.loads(sys.argv[5])
sys.path.insert(0, root)
EVENTS = []
def audit(event, args):
    if event in ("os.listdir", "os.scandir", "open") and args and isinstance(args[0], (str, bytes, os.PathLike)):
        low = os.fsdecode(args[0]).lower().replace("/", "\\")
        if any(w in low for w in watched):
            EVENTS.append([event, low])
sys.addaudithook(audit)
from gazewake import library, routes, server
entries = [library.make_entry(z, label="Recording %d" % i, db_path=db) for i, (z, db) in enumerate(zips)]
srv = server.GazeWakeServer(entries, selftest=selftest, annotations_dir=notes)
srv.start_in_thread()
def mods():
    return sorted(m for m in sys.modules if m.startswith("gazewake.") and "voice" in m)
print(json.dumps({"url": srv.url, "features": sorted(routes.FEATURES), "rids": [e.rid for e in entries], "loaded": mods()}), flush=True)
sys.stdin.read()
print(json.dumps({"loaded": mods(), "threads": sorted(t.name for t in threading.enumerate() if "voice" in t.name.lower()), "events": EVENTS}), flush=True)
"""


class Program:
    """Another GazeWake in a fresh interpreter, over some zips of the world, with its own throw-away home folder and notes folder. `features`: the value of GAZEWAKE_FEATURES, or None for no switch."""

    def __init__(self, ctx: Ctx, name: str, features: str | None, zips: list, watched: list[Path], selftest: bool, home_exists: bool = True):
        """`zips`: the zip files, each a path or a pair (path, made-up database for the map). `home_exists`: False = the home folder of the program does not exist yet (a first run)."""
        self.home = ctx.tmp / f"home of {name}"
        if home_exists:
            self.home.mkdir()
        self.notes = ctx.tmp / f"notes of {name}"
        self.notes.mkdir()
        env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_SELFTEST_WEB")}
        if features is not None:
            env["GAZEWAKE_FEATURES"] = features
        env["GAZEWAKE_HOME"] = str(self.home)
        watch = [str(p).lower().replace("/", "\\") for p in watched]
        self.child = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(ROOT), str(self.notes), "1" if selftest else "0", json.dumps(watch), json.dumps([[str(z[0]), str(z[1])] if isinstance(z, tuple) else [str(z), None] for z in zips])],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)
        line = self.child.stdout.readline()
        if not line:                                                                       # (the message is made only here: reading the console of a program that is still running would wait for ever)
            self.child.kill()
            raise Check(f"the program '{name}' did not start: {self.child.stderr.read()[:600]}")
        self.info = json.loads(line)
        self.url = self.info["url"]
        self.origin = self.url.split("/t/")[0]
        self.last: dict = {}
        self.err = ""

    def call(self, method: str, rel: str, body: bytes | None = None):
        headers = {"Content-Type": "application/json", "Origin": self.origin} if body is not None else {}
        req = urllib.request.Request(self.url + rel, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def stop(self):
        with contextlib.suppress(OSError):
            self.child.stdin.close()
        try:
            tail = self.child.stdout.readline()
            self.last = json.loads(tail) if tail else {}
        except (ValueError, OSError):
            self.last = {}
        try:
            self.child.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.child.kill()
        self.err = self.child.stderr.read()
        for stream in (self.child.stdout, self.child.stderr):
            with contextlib.suppress(OSError):
                stream.close()


def story_off(ctx: Ctx):
    """A fresh program WITHOUT the switch, over a recording that has a folder called voice with a sound file next to its zip: no tab, no request for the tab's files or routes, a saved drawer on the Voice tab opens
    another tab, every route and every file of the add-on answers 404 exactly like an address that never existed (also in other letter cases and with %-written letters), nothing of the add-on was imported,
    no thread started, the folder called voice neither listed nor opened (an audit hook), nothing written in the home folder or next to the recording, and the console is quiet."""
    world = ctx.recordings()
    before = world.tree("main")
    stat_before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in world.voice["main"].iterdir()}
    prog = Program(ctx, "the program without the switch", None, world.zips["main"], [world.voice["main"]], selftest=False, home_exists=False)       # (a first run: the home folder does not exist yet)
    page = None
    try:
        info = prog.info
        require("voice" not in info["features"], f"the program without the switch lists the features {info['features']}")
        require(info["loaded"] == [], f"the program without the switch imported {info['loaded']}")
        rid = info["rids"][0]
        status, never = prog.call("GET", f"api/rec/{rid}/never_existed")
        require(status == 404, f"premise: an address that never existed answers {status}")
        routes_off = (("GET", "", None), ("GET", "/progress", None), ("GET", "/result", None), ("GET", "/sound_estimates.csv", None), ("GET", "/sound_estimates.csv?offset_s=0", None),
                      ("POST", "/confirm", b'{"version": 1, "mark": "000000000000"}'), ("POST", "/analyse", b"{}"), ("POST", "/cancel", b"{}"), ("POST", "/revoke", b"{}"), ("POST", "/forget", b"{}"))
        for method, tail, body in routes_off:
            status, raw = prog.call(method, f"api/rec/{rid}/voice{tail}", body)
            require(status == 404 and raw == never, f"without the switch {method} voice{tail} answers {status} {raw[:80]!r} (an unknown address answers 404 {never[:80]!r})")
        # a browser on that program, with the drawer saved on the Voice tab
        page = viewer(ctx.edge, prog.url, rid, prefs={"analysis": {"open": True, "tab": "voice"}})
        page.wait_for("document.querySelectorAll('#analysis .an-tab').length > 0", 20)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
        require(tabs == ALWAYS, f"the tabs without the switch are {tabs}")
        selected = page.evaluate("(document.querySelector('#analysis .an-tab[aria-selected=true]') || {}).id")
        require(selected and selected != "an-tab-voice", f"the drawer saved on the Voice tab opened {selected!r}")
        require(page.evaluate("document.querySelector('#an-panel-voice')") is None, "a panel of the Voice tab is in the page")
        session = json.loads(prog.call("GET", f"api/rec/{rid}/session")[1])
        require("voice" not in session["features"], f"the session lists {session['features']}")
        for tab in tabs:
            tap(page, f"#an-tab-{tab}")
            page.pump(0.3)
        urls = [rel_of(u) for u in requests_seen(page)]
        mine = [u for u in urls if re.search(r"voice|sound_estimates", u)]
        require(not mine, f"without the switch the page asked for {mine}")
        no_incidents(page)
        # the files of the add-on are not served either (also in other letter cases and with a %-written letter), and the program's own files are
        spellings = ("js/voice.js", "css/voice.css", "JS/VOICE.JS", "js/Voice.js", "css/VOICE.css", "js/%76oice.js", "js/vo%69ce.js", "css/%56oice.css", "js/voice.js/", "js/./voice.js", "js//voice.js", "js/voice.js%00", "js/voice.js.")
        for name in spellings:
            status, raw = prog.call("GET", "static/" + name)
            require(status == 404, f"without the switch static/{name} answers {status}")
        require(prog.call("GET", "static/js/analysis.js")[0] == 200, "the program without the switch does not serve its own scripts")
        # nothing was made, changed or read
        require(not prog.home.exists(), f"the program without the switch made its home folder, which did not exist (it holds {os.listdir(prog.home) if prog.home.exists() else ''})")
        require(os.listdir(prog.notes) == [], f"the program without the switch made {os.listdir(prog.notes)} in its notes folder")
        require(world.tree("main") == before, "the program without the switch changed the folder of the recording")
        require({p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in world.voice["main"].iterdir()} == stat_before, "the sound file was touched")
    finally:
        if page is not None:
            page.close()
        prog.stop()
    require(prog.last.get("loaded") == [] and prog.last.get("threads") == [], f"after the requests the program without the switch had loaded {prog.last.get('loaded')} and runs the threads {prog.last.get('threads')}")
    require(prog.last.get("events") == [], f"the program without the switch listed or opened the folder called voice: {prog.last.get('events')[:3]}")
    require(prog.err.strip() == "", f"the program without the switch wrote to its console: {prog.err[:400]!r}")
    return (f"a fresh program without the switch (and a folder called voice with a sound file next to the recording) imported none of the add-on's modules, lists no 'voice' feature, answers {len(routes_off)} routes "
            f"exactly like an address that never existed (404), shows {len(ALWAYS)} tabs, falls back from a saved Voice tab, requests nothing of the add-on, starts no thread, lists and opens nothing of the folder called "
            f"voice (audit hook), writes nothing and says nothing on its console; {len(spellings)} spellings of the tab's two files answer 404")


# ---------------------------------------------------------------------------------------------------------------------------------
# the layout with every optional tab on
# ---------------------------------------------------------------------------------------------------------------------------------
def layout_rows(page: "cdp.Page") -> dict:
    page.evaluate(FOCUS_OUT)
    settle_page(page)
    problems = page.evaluate(shell.CLIPPING)
    lay = page.evaluate(shell.LAYOUT, await_promise=True)
    rows = {r["id"]: r for r in lay["rows"]}
    failed = [f"{r['name']}: {r['got']} (need {r['need']})" for r in lay["rows"] if not r["ok"]]
    require(not problems["problems"] and not failed, "; ".join(problems["problems"] + failed))
    return rows


def body_fits(page: "cdp.Page", what: str) -> str:
    body = page.evaluate("(() => { const b = document.querySelector('#analysis .an-body'); const p = document.querySelector('#analysis').getBoundingClientRect(); return {sw: b.scrollWidth, cw: b.clientWidth, drawer: p.width, right: p.right}; })()")
    require(body["sw"] <= body["cw"] + 1, f"{what}: the Voice tab is {body['sw']} px wide in a body of {body['cw']} px")
    wide = page.evaluate(f"[...document.querySelectorAll('{P} *')].filter((e) => e.getBoundingClientRect().right > document.querySelector('#analysis').getBoundingClientRect().right + 1 && getComputedStyle(e).display !== 'none').length")
    require(wide == 0, f"{what}: {wide} elements of the Voice tab stick out of the drawer")
    return f"{body['drawer']:.0f} px drawer, no sideways overflow"


def story_layout(ctx: Ctx):
    """A second program with EVERY optional feature on (stimulus, live, voice: ten tabs) at 1093 x 614 at 125 %: number, order and labels of the tabs, the targets of selftest/layout.js on every tab, and on the Voice
    tab in its fullest states (waiting for a confirmation, no file, numbers on the screen with an offset typed and the download message)."""
    world = ctx.recordings()
    db = ctx.tmp / "urban_heat.sqlite"                                   # a made-up database: the map has a route, so that the layout targets judge the map too
    synthetic.build_urban_heat_db(db, export=world.infos["main"])
    db_none = ctx.tmp / "urban_heat_none.sqlite"
    synthetic.build_urban_heat_db(db_none, export=world.infos["none"])
    prog = Program(ctx, "the program with every optional feature", "stimulus,live,voice", [(world.zips["main"][0], db), (world.zips["none"][0], db_none)], [], selftest=True)
    page = None
    try:
        require(sorted(prog.info["features"]) == sorted(["stimulus", "live", "voice"]) or {"stimulus", "live", "voice"} <= set(prog.info["features"]), f"the features of the program: {prog.info['features']}")
        rid_main, rid_none = prog.info["rids"]
        page = viewer(ctx.edge, prog.url, rid_main, size=SIZE, scale=DPR)
        page.evaluate("document.body.focus()")
        page.key("m", code="KeyM")
        page.wait_for(f"{shell.DRAWER} === 'open'", 5)
        metrics = page.evaluate("window.innerWidth + 'x' + window.innerHeight + '@' + window.devicePixelRatio")
        require(metrics == "1093x614@1.25", f"the window is {metrics}")
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => [t.id.replace('an-tab-', ''), t.textContent.trim()])")
        require([t[0] for t in tabs] == EVERY_TAB and [t[1] for t in tabs] == EVERY_LABEL, f"the drawer shows the tabs {tabs}")
        lines = {}
        for tab in EVERY_TAB:
            tap(page, f"#an-tab-{tab}")
            page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 5)
            if tab == "voice":
                page.wait_for(TAB_READY, 30)
            rows = layout_rows(page)
            require(rows["drawer-tabs"]["got"].startswith(f"{len(EVERY_TAB)} tabs"), f"{tab}: {rows['drawer-tabs']['got']}")
            lines[tab] = rows["drawer-tabs"]["got"]
        notes = [f"{len(EVERY_TAB)} tabs {[t[0] for t in tabs]} ({lines['voice']}), the layout targets met on every tab"]
        # ---- the Voice tab waiting for a confirmation (the quote, the form)
        tap(page, "#an-tab-voice")
        f = facts(page)
        require(f["state"] == "needs_confirmation", f"the Voice tab is in the state {f['state']}")
        rows = layout_rows(page)
        notes.append(f"the confirmation form ({body_fits(page, 'the form')}; {rows['drawer-body']['got']} for the open tool)")
        # ---- numbers on the screen, an offset typed, the message of the download
        confirm_by_clicks(page)
        tap(page, f"{P} button", "Analyse")
        wait_until(lambda: facts(page)["state"] == "done", "the numbers to be on the screen", 120, page=page)
        tap(page, f"{P} .vc-offset")
        type_text(page, "12.5")
        rows = layout_rows(page)
        notes.append(f"numbers on the screen with an offset typed ({body_fits(page, 'the numbers')}; {rows['drawer-body']['got']} for the open tool)")
        folder = ctx.download_dir()
        download(page, folder, "sound_estimates.csv")
        require("handed to your browser" in facts(page)["messages"]["download"], "premise: the download message is on the screen")
        rows = layout_rows(page)
        notes.append(f"with the message of the download ({body_fits(page, 'the download message')})")
        notes.append(tab_wording(page, [*world.secrets(), *prog.info["rids"]], "layout"))
        # ---- the recording without a folder called voice (the shortest tab)
        page.close()
        page = viewer(ctx.edge, prog.url, rid_none, size=SIZE, scale=DPR, prefs={"analysis": {"open": True, "tab": "voice"}})
        page.wait_for(TAB_READY, 30)
        require(facts(page)["state"] == "no_file", f"the recording without a folder: {facts(page)['state']}")
        layout_rows(page)
        notes.append("the recording without a folder called voice: the layout targets met")
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "voice_layout.png"))
        return f"window {metrics}: " + "; ".join(notes)
    finally:
        if page is not None:
            page.close()
        prog.stop()
    # (the console of this program is not judged here: the Live and Stimulus tabs have their own drivers for what they say)


STORIES.extend([("SWITCHED OFF (a fresh program without the switch, with a folder called voice next to the recording): no tab, no request, 404 like an unknown address, nothing imported, started, listed, opened or written", story_off),
                ("the drawer with EVERY optional feature on (ten tabs) at 1093 x 614 at 125 %: the layout targets on every tab and on the Voice tab in its fullest states", story_layout)])


# ---------------------------------------------------------------------------------------------------------------------------------
# the end of the run: what the add-on left behind
# ---------------------------------------------------------------------------------------------------------------------------------
def story_nothing_left(ctx: Ctx):
    """After every story: the add-on wrote nothing anywhere (the home folder of this program is still empty, no recording's folder holds anything it did not hold at the start), no handle of the sound file is
    open, no thread of the add-on is alive once its service is closed, and the one listing of the folders called voice that the program made were those of the status requests."""
    world = ctx.recordings()
    require(os.listdir(HOME) == [], f"the add-on made {os.listdir(HOME)} in the home folder of the program")
    for kind in World.KINDS:
        require(world.tree(kind) == world.trees0[kind], f"the folder of the recording '{kind}' holds {world.tree(kind)}, it held {world.trees0[kind]}")
    counters = ctx.rig.counters
    require(counters is not None and counters.opener.opened == counters.opener.closed, "a sound file is still open")
    api_voice.close_all()
    alive = [t.name for t in threading.enumerate() if "voice" in t.name.lower()]
    require(alive == [], f"threads of the add-on are alive after its service was closed: {alive}")
    other_opens = [e for e in SEEN if e[0] == "open" and not e[1].endswith(".wav") and not e[1].endswith("walk.wav")]
    require(other_opens == [], f"the add-on opened a file that is not a sound file: {other_opens[:3]}")
    return (f"the home folder is empty, {len(World.KINDS)} recording folders are as they were, no file handle and no thread of the add-on is left; the folders called voice were listed or opened {len(SEEN)} times "
            f"in the whole run (every one by a look at a status or a job)")


STORIES.append(("nothing is left behind: the home folder is empty, the folders of the recordings are as they were, no handle and no thread of the add-on is left", story_nothing_left))


def run_real(ctx: Ctx, report: Report):
    print(f"\n== the real program, {SIZE[0]} x {SIZE[1]} at {int(DPR * 100)} % ==", flush=True)
    for name, fn in STORIES:
        report.run("real: " + name, fn, ctx)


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
    ap.add_argument("--pages-only", action="store_true", help="only the cases of the page")
    ap.add_argument("--real-only", action="store_true", help="only the real program")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    if not args.clip or not Path(args.clip).is_file() or not Path(args.clip).with_suffix(".frames.json").is_file():
        sys.exit("The test clip (and its .frames.json) was not found. Make one with tools/make_synthetic_video.py and pass it with --clip or set GAZEWAKE_TEST_CLIP.")
    size = tuple(int(x) for x in args.size.lower().split("x"))
    schemes = {"both": ["light", "dark"], "all": ["light", "dark", "forced"]}.get(args.scheme, [args.scheme])
    tmp = Path(tempfile.mkdtemp(prefix="gazewake voice selftest "))
    ok = True
    try:
        if not args.real_only:
            pages_dir = tmp / "world of the cases"
            zip_path = pages_dir / "SampleWalks" / "261116" / "P01" / "eyetracker" / "export.zip"
            zip_path.parent.mkdir(parents=True)
            (pages_dir / "notes").mkdir()
            synthetic.build_export_zip(zip_path, seconds=4, deflate=False)
            pages_srv = with_request_log(server.GazeWakeServer([library.make_entry(zip_path)], selftest=True, annotations_dir=str(pages_dir / "notes")))
            pages_srv.start_in_thread()
            try:
                for scheme in schemes:
                    print(f"\n== the cases of the page, {scheme} colours, {size[0]} x {size[1]}, scale {args.dpr} ==", flush=True)
                    good, _, texts = run_page(pages_srv, args.edge, size, scheme, args.dpr, args.only if args.pages_only else "", args.timeout)
                    ok = ok and good
                    if texts:
                        problems = lint_texts(texts)
                        print(f"  wording lint (tests/voice_oracle.py): {len(texts)} texts, {len(problems)} problems")
                        for p in problems:
                            print("  FAIL ", p)
                            FAILED.append(f"wording ({scheme}): {p}")
                        ok = ok and not problems
            finally:
                pages_srv.shutdown()
                pages_srv.server_close()
        if not args.pages_only:
            report = Report(args.only)
            shots = Path(args.shots) if args.shots else None
            if shots:
                shots.mkdir(parents=True, exist_ok=True)
            with cdp.Edge(args.edge) as edge:
                ctx = Ctx(edge, args.clip, tmp, shots)
                try:
                    run_real(ctx, report)
                finally:
                    ctx.rig.close()
                    if ctx.world is not None:
                        ctx.world.close()
            passed = sum(1 for _, good, _ in report.rows if good)
            print(f"\n  {passed} of {len(report.rows)} stories of the real program passed")
            ok = ok and report.ok
    finally:
        api_voice.close_all()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(HOME, ignore_errors=True)
    print("\nALL PASSED" if ok else "\nSOMETHING FAILED")
    for line in FAILED:                                          # the tables above are long: the checks that failed are named again, last
        print(f"FAILED CHECK: {line}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
