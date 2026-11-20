"""Developer check of the "Face" add-on (experimental) on the REAL program (browser self-test; everything is made up: tables of numbers written at test time, made-up recordings, no real participant, no face).

    python -I -B -X utf8 tools/selftest_face.py --clip "<folder>/clip90.mp4" [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--only <part of a name>]
    python -I -B -X utf8 tools/selftest_face.py --clip "<folder>/clip90.mp4" --pages-only | --real-only      # only the cases of the page | only the real program
    python -I -B -X utf8 tools/selftest_face.py --clip "<folder>/clip90.mp4" --shots <folder>               # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when --clip is not given).
THE ADD-ON IS SWITCHED ON for the whole run (GAZEWAKE_FEATURES=face and a throw-away GAZEWAKE_HOME are set before anything of GazeWake is imported: the switch is read once); the stories about
"switched off" and about "every optional tab on" start another program in a fresh interpreter. This file JOINS the halves: the page, the real routes, the real gate, the real reader of tables, the real
session. EXPERIMENTAL: what is judged here is the code path (a made-up table of numbers comes out as the numbers worked out by hand), never that real recordings are measured right. No face recording, no
engine and no model is used or needed: the face file is a table of numbers that this script writes.
What happens:
  * PART 1, the cases of the page. Headless Microsoft Edge opens gazewake/web/selftest/face.html (light, dark and Windows high-contrast colours), which runs the cases of face_cases.js (the tab against a
    FAKE server inside the page, time moved by hand) and posts the result to api/selftest. This script prints a PASS / FAIL table and runs the wording lint of tests/face_oracle.py over every text the
    tab showed;
  * PART 2, the REAL program (self-test mode, loopback only, throw-away folders, the real viewer page with the Face tab in the real analysis drawer); see the stories below.
There is NO threshold on real timing anywhere: headless Edge composes in software, so what is judged is arithmetic on the numbers and exact relations between what the server produced and what the page
shows. A wait for something that must NOT happen is sized from the poll interval of the tab (one second) with a positive control.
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
HOME = tempfile.mkdtemp(prefix="gazewake face home ")
atexit.register(shutil.rmtree, HOME, ignore_errors=True)      # also when the run stops before main() does its own clean-up (--help, no clip, no Edge)
FAILED: list[str] = []                                         # the names of the checks that failed, printed again at the very end
os.environ["GAZEWAKE_FEATURES"] = "face"                       # BEFORE the first import of gazewake: the switch is read once, when the server module is imported
os.environ["GAZEWAKE_HOME"] = HOME                              # the switch file and the folders of the program are looked for here, never in the real %LOCALAPPDATA%\GazeWake
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import argparse  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

import cdp  # noqa: E402
import face_oracle as fo  # noqa: E402  (the wording lint and the oracles: written the long way round, importing nothing of gazewake)
import selftest_shell as shell  # noqa: E402  (LAYOUT, CLIPPING, READY, DRAWER: the way the shell check judges the layout)
import synthetic  # noqa: E402
from gazewake import api_face, face, library, routes, server  # noqa: E402

if "face" not in routes.FEATURES:
    sys.exit("The feature 'face' is not loaded although GAZEWAKE_FEATURES names it: this check cannot run (is gazewake/api_face.py importable?).")
if os.environ.get("GAZEWAKE_SELFTEST_WEB"):
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

PAGE = "static/selftest/face.html"
SIZE = (1093, 614)
DPR = 1.25
NS = 1_000_000_000
START = 1_700_000_000 * NS                                # the made-up start of the recording (2023-11-14T22:13:20Z)
# the tabs of the drawer, written out here (the program's own list is never used to judge itself): the seven that are always there, then the optional ones that are on
ALWAYS = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"]
ALWAYS_LABELS = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey"]
TABS = ALWAYS + ["face"]
EVERY_TAB = ALWAYS + ["stimulus", "live", "voice", "face"]
EVERY_LABEL = ALWAYS_LABELS + ["Stimulus", "Live", "Voice", "Face"]
EVERY_FEATURES = "stimulus,live,face,voice"                # listed by name: the program's own idea of "everything" is not used to judge itself
P = "#an-panel-face"
MIN_CASES = 55                                            # (a run of every case has 60 or more; a page that ran almost nothing is not a pass)
CLEAR_PREFS = "try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}"


class Check(AssertionError):
    pass


def require(condition, message):
    if not condition:
        raise Check(message)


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


def lint_texts(texts: list[dict], where: str = "the texts of the Face tab") -> list[str]:
    """The word-boundary lint of tests/face_oracle.py (the banned words of tests/contract.py and the face rules, the word that GazeWake cannot check; the one sentence 'The results are estimates of
    facial movement, not feelings.' is cut out first) and its rule of hedging, over every text the tab showed."""
    flat = [t["text"] for t in texts]
    return fo.wording_problems(flat, where=where) + fo.hedge_problems(flat, where=where)


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: the real program: tools
# ---------------------------------------------------------------------------------------------------------------------------------
import csv  # noqa: E402
import io  # noqa: E402
import math  # noqa: E402
import random  # noqa: E402

CANARY_STEM = "FaceCanaryName"                                  # the stem of the name of every face file: it must reach no answer, no text of the page, no file of numbers and no console line
FACE_NAME = CANARY_STEM + " & x=1 (copy).csv"                   # characters that mean something to a page or an address
STRENGTH = (12, 25)                                             # the columns AU12_r and AU25_r (a set that is not the one of the wiki prose of the usual tables)
PRESENCE = (12,)                                                # and AU12_c
IDS = ["face_au12_r_est", "face_au25_r_est", "face_au12_c_est"]  # (the ids of the lines that the server makes of them; the share of usable lines is face_usable_est)
SHARE_ID = "face_usable_est"
SCALES = [(0, 5), (0, 5), (0, 1)]                               # a strength is 0 to 5, a presence 0 to 1 (gazewake/face.py DEFAULT_SCALE and PRESENCE_SCALE, written again here)
ROWS = 1500                                                     # 25 lines a second for 60 s
HOLD_AFTER = 65536                                              # the reading waits for the driver after this many bytes of the face file (one block of the reader)
EXPERIMENTAL_NOTE = "Experimental, not validated on real recordings. Every number here is an estimate of facial movement."      # hand-copied: what the tab must say
TABLE_MADE_TEXT = "A table of numbers that another program wrote. GazeWake does not know which program."                   # hand-copied from the tab
IMPORT_STAMP = "Numbers read from a table that another program wrote. GazeWake does not know which program."             # hand-copied from the numbers file of the server
RELOAD_SENTENCE = "They come into the list of signals when this page is loaded again."                                       # hand-copied from the tab
GROUP = "Face camera (estimated)"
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
  const TEXTY = new Set(['text', 'hint', 'note', 'label', 'description', 'unit', 'says', 'stamp', 'why_not', 'name', 'version', 'licence', 'reference_hint', 'licence_statement', 'experimental', 'reload_note']);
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
    if (!window.__hostile || !/\/face(?:\/progress)?$/.test(url.split('?')[0]) || !r.ok) return r;
    const doc = await r.clone().json();
    const out = spoil(doc, '');
    if (out && typeof out === 'object' && 'state' in out && 'confirmation' in out) {                     // what a real server only says now and then: a note about a void, and the words of a program
      out.notice = { code: 'x', text: HOSTILE + 'note' };
      if (out.confirmation.given && out.state !== 'running') { out.state = 'failed'; out.outcome = { state: 'failed', code: 'engine_error', text: 'x', says: HOSTILE + 'says' }; out.result = null; }
    }
    return new Response(JSON.stringify(out), { status: r.status, headers: { 'Content-Type': 'application/json' } });
  };
})();"""


# ---------------------------------------------------------------------------------------------------------------------------------
# the instrument on the folder called face_camera: every listing and every opening of anything below it, as the interpreter itself reports it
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


# ---------------------------------------------------------------------------------------------------------------------------------
# the made-up face files and the numbers worked out from them in a second way (tests/face_oracle.py imports nothing of gazewake)
# ---------------------------------------------------------------------------------------------------------------------------------
def face_table(seed: int = 3, rows: int = ROWS) -> tuple[list, bytes]:
    """A table in the style of the usual action-unit tables (with the columns of positions and directions filled with a canary number) and the rows it was made of. The first line is before 0.2 s, so
    that the first step is step 0. Seeded; stretches of lines with found = 0 (the 'dropout' class) make steps with no number."""
    while True:
        lines = fo.signal_rows("dropout", seed, n=rows, n_r=len(STRENGTH), n_c=len(PRESENCE))
        if float(lines[0]["t"]) < 0.2:
            break
        seed += 1
    return lines, fo.openface_csv(lines, STRENGTH, PRESENCE).encode("utf-8")


def expected_numbers(lines: list) -> dict:
    """What the file must give, worked out with exact fractions: {"steps": n, "cols": {id: [value or nan per step]}, "share": [...], "rows": lines read, "usable": usable lines}."""
    oracle_lines = fo.lines_for_oracle(lines, None, len(STRENGTH))
    first, bins = fo.oracle_bins(oracle_lines, SCALES)
    require(first == 0, f"premise: the first step is {first}")
    steps, cols, share = fo.expected_series(first, bins, len(SCALES))
    usable = sum(1 for (_, found, conf, _) in oracle_lines if found is True and conf is not None and fo.Fraction(1, 2) <= conf <= 1)
    return {"steps": len(steps), "cols": dict(zip(IDS, cols)), "share": share, "rows": len(oracle_lines), "usable": usable}


def numbers_of(values: list) -> list[float]:
    return [v for v in values if v == v]


def format_value(x: float) -> str:
    """The way the tab writes a value (five significant digits at most, no trailing zeros), written again here, in Python, from the description in js/face.js."""
    if x == 0:
        return "0"
    if float(x).is_integer() and abs(x) < 1e6:
        return str(int(x))
    return repr(float(f"{x:.5g}"))


def rel_of(url: str) -> str:
    """The address as the program's routes spell it: without the host and without the secret in front."""
    return re.sub(r"^.*?/t/[^/]+/", "", url)


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------------------------------------------------------------
# the world: the real server over made-up recordings in the study folder layout, each with a folder called face_camera next to its zip
# ---------------------------------------------------------------------------------------------------------------------------------
class World:
    """Made-up recordings (video: the synthetic clip), a folder called face_camera next to each zip (made up in several ways), a throw-away notes folder, and the real server over them.
    kinds: main (one table), none (no folder), many (two tables), scene (a byte-identical copy of the scene video), zipcopy (a zip file), twin (two recordings in ONE folder, one table),
    video (a recording that a program has to read: a file that is no scene video and no table)."""

    KINDS = ("main", "none", "many", "scene", "zipcopy", "twin", "video")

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
        self.lines, self.table = face_table()
        self.want = expected_numbers(self.lines)
        self.scene_bytes = data
        self.zips: dict[str, list[Path]] = {}
        self.entries: dict[str, list] = {}
        self.face: dict[str, Path] = {}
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
                self.face[kind] = folder / "face_camera"
                self.face[kind].mkdir()
            if kind in ("main", "twin"):
                (self.face[kind] / FACE_NAME).write_bytes(self.table)
            elif kind == "many":
                (self.face[kind] / "first.csv").write_bytes(self.table)
                (self.face[kind] / "second.csv").write_bytes(face_table(seed=9)[1])
            elif kind == "scene":
                (self.face[kind] / "copy of the scene.mp4").write_bytes(data)
            elif kind == "zipcopy":
                (self.face[kind] / "copy of the recording.zip").write_bytes(self.zips[kind][0].read_bytes())
            elif kind == "video":
                (self.face[kind] / "face video.mp4").write_bytes(random.Random(7).randbytes(150_000))
        self.rids = {k: self.entries[k][0].rid for k in self.KINDS}
        everything = [e for k in self.KINDS for e in self.entries[k]]
        self.srv = with_request_log(server.GazeWakeServer(everything, selftest=True, annotations_dir=str(self.notes)))
        self.srv.start_in_thread()
        self.url = self.srv.url
        self.origin = self.url.split("/t/")[0]
        self.token = self.url.rstrip("/").rsplit("/", 1)[-1]
        WATCHED.extend(str(p).lower().replace("/", "\\") for p in self.face.values())
        self.trees0 = {k: self.tree(k) for k in self.KINDS}                # what every recording's folder held when the world was made

    @property
    def rid(self) -> str:
        return self.rids["main"]

    def table_path(self, kind: str = "main") -> Path:
        return sorted(p for p in self.face[kind].iterdir() if p.suffix.lower() == ".csv")[0]

    def tree(self, kind: str) -> list:
        base = self.zips[kind][0].parent
        return sorted((p.relative_to(base).as_posix(), p.stat().st_size) for p in base.rglob("*"))

    def saved(self) -> list[str]:
        """The files that the add-on keeps in the notes folder."""
        return sorted(p.name for p in self.notes.rglob("*") if p.is_file() and p.name.startswith("face_"))

    def secrets(self) -> list[str]:
        """What no answer, no text of the page and no file of numbers may hold: the stem of the file name, the ids of the recordings, the secret address, the names of the throw-away folders, the canary
        number of the columns of positions and directions."""
        return [CANARY_STEM, CANARY_STEM.lower(), *self.rids.values(), self.token, self.work.name, self.work.parent.name, Path(HOME).name, "export.zip", fo.CANARY_NUMBER, *self.infos["main"]["secrets"]]

    def rel(self, tail: str = "", kind: str = "main") -> str:
        return f"api/rec/{self.rids[kind]}/face{tail}"

    def get(self, rel: str) -> bytes:
        with urllib.request.urlopen(self.url + rel, timeout=300) as r:
            return r.read()

    def call(self, method: str, rel: str, body: dict | None = None):
        """-> (status, headers, bytes) of a request with the Origin of the page, whatever the answer is."""
        data = json.dumps(body if body is not None else {}).encode() if method in ("POST", "PUT") else None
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

    def confirm(self, kind: str = "main", reference: str = "Form 12"):
        doc = self.status(kind)
        return self.json("POST", self.rel("/confirm", kind), {"version": doc["confirmation"]["version"], "mark": doc["file"]["mark"], "engine": None, "reference": reference, "licence_checked": False})

    def session_tracks(self, kind: str = "main") -> list[dict]:
        status, doc = self.json("GET", f"api/rec/{self.rids[kind]}/session")
        require(status == 200, f"the session answer is {status}")
        return doc["tracks"]

    def face_requests(self, since: int = 0) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.srv.requests[since:] if "/face" in p or "js/face.js" in p or "css/face.css" in p or "face.csv" in p]

    def reset(self):
        """Every recording as it was made: nothing confirmed, nothing saved, no face line in any session, every face file as it was written."""
        for kind in self.KINDS:
            self.call("POST", self.rel("/forget", kind), {})
        for kind in ("main", "twin"):
            (self.face[kind] / FACE_NAME).write_bytes(self.table)
        self.srv.requests.clear()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


# ---------------------------------------------------------------------------------------------------------------------------------
# the rig: how the add-on's service is made for a story (the opener lets the driver hold a reading, the hook arms it when a job starts)
# ---------------------------------------------------------------------------------------------------------------------------------
class Held:
    """A face file that is opened for reading. While the holder is armed, a read that passes `after` bytes waits (an Event with a safety bound, never a sleep) until the driver releases it."""

    def __init__(self, real, holder):
        self.real, self.holder, self.total, self.shut, self.base = real, holder, 0, False, None

    def read(self, n=-1):
        """While armed, a read never goes past `after` bytes counted from the first read after the arming (the fingerprint was read BEFORE the arming), so that the reading stops at an exact byte; the read that
        would pass it waits for the driver."""
        h = self.holder
        if h.armed:
            if self.base is None:
                self.base = self.total
            left = h.after - (self.total - self.base)
            if left <= 0 and not h.release.is_set():
                h.reached.set()
                if not h.release.wait(timeout=90):
                    raise OSError("the driver did not release the reading")
            elif left > 0:
                n = left if n is None or n < 0 else min(n, left)
        data = self.real.read(n)
        self.total += len(data)
        h.most = max(h.most, self.total)
        return data

    def __getattr__(self, name):
        return getattr(self.real, name)

    def __enter__(self):
        return self

    def close(self):
        if not self.shut:
            self.shut = True
            self.holder.closed += 1
        self.real.close()

    def __exit__(self, *exc):
        self.close()


class Holder:
    """The opener and the hook of the service. opens: every face file that was opened and how much of it was read (a look at the folder reads at most the fingerprint's share)."""

    def __init__(self, after: int = HOLD_AFTER):
        self.after = after
        self.armed = False
        self.reached = threading.Event()
        self.release = threading.Event()
        self.most = 0
        self.opened = 0
        self.closed = 0
        self.steps: list[str] = []
        self.hold = False

    def open(self, path, mode="rb"):
        real = open(path, mode)
        if "face_camera" in os.fsdecode(path).lower() and "b" in mode and "r" in mode:
            self.opened += 1
            return Held(real, self)
        return real

    def hook(self, name: str):
        self.steps.append(name)
        if name == "started" and self.hold:
            self.armed = True


class Rig:
    """The service of this process (the gate and the jobs of api_face), made again for every story: no confirmation survives from another story."""

    def __init__(self):
        self.holder: Holder | None = None

    def fresh(self, hold: bool = False, **kw) -> Holder:
        self.holder = Holder()
        self.holder.hold = hold
        api_face.configure(opener=self.holder.open, job_hook=self.holder.hook, **kw)
        return self.holder

    def close(self):
        api_face.close_all()
        api_face.configure()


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

    def fresh(self, hold: bool = False, **kw) -> tuple[World, Holder]:
        """A story starts from nothing: the service is made again, every recording is forgotten, every face file is as it was written."""
        world = self.recordings()
        self.rig.fresh()
        world.reset()
        return world, self.rig.fresh(hold=hold, **kw)

    def download_dir(self) -> Path:
        self.downloads += 1
        d = self.tmp / f"download {self.downloads}"
        d.mkdir()
        return d


STORIES: list = []


# ---------------------------------------------------------------------------------------------------------------------------------
# the page: the viewer, what the tab shows, real clicks and key presses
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


TAB_READY = f"!!document.querySelector('{P} .fc-status') && document.querySelector('{P} .fc-status').dataset.state === 'ready'"
# every piece of text a person can read in the tab: text nodes and the aria-label / title / placeholder of every element
TAB_TEXTS = """(() => { const root = document.querySelector('#an-panel-face'); const out = [];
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
FACTS = """(() => { const root = document.querySelector('#an-panel-face'); if (!root) return null;
  const vis = (e) => !!e && !e.hidden && !e.closest('[hidden]');
  const t = (s) => { const e = root.querySelector(s); return e ? e.textContent.replace(/\\s+/g, ' ').trim() : null; };
  const vt = (s) => { const e = root.querySelector(s); return vis(e) ? e.textContent.replace(/\\s+/g, ' ').trim() : null; };
  const buttons = {}; for (const b of root.querySelectorAll('button')) if (vis(b)) buttons[b.textContent.trim()] = { disabled: b.disabled, aria: b.getAttribute('aria-disabled') };
  const sec = (name) => root.querySelector('section[aria-labelledby$="-' + name + '"]');
  const tracks = {}; for (const c of root.querySelectorAll('.fc-track')) if (vis(c)) { const o = {}; const dts = [...c.querySelectorAll('dt')], dds = [...c.querySelectorAll('dd')]; dts.forEach((d, i) => { o[d.textContent.trim()] = dds[i].textContent.trim(); }); o.name = c.querySelector('.fc-trackname').textContent.trim(); tracks[c.dataset.track] = o; }
  const dd = (sel) => [...root.querySelectorAll(sel)].filter(vis).map((e) => e.textContent.replace(/\\s+/g, ' ').trim());
  const a = document.activeElement; const prog = root.querySelector('progress');
  return { status: root.querySelector('.fc-status').dataset.state, statusText: t('.fc-status'), state: (root.querySelector('.fc-state') || {dataset: {}}).dataset.state || null, stateText: t('.fc-state'),
    banner: t('.fc-banner'), quote: vt('.fc-quote'), buttons, problem: vt('.fc-problem'), notice: vt('.fc-notice'), says: vt('.fc-says'),
    sections: { file: vis(sec('file')), confirm: vis(sec('confirm')), run: vis(sec('run')), result: vis(sec('result')), download: vis(sec('download')), delete: vis(sec('delete')) },
    setup: vis(root.querySelector('.fc-introbox')), form: vis(root.querySelector('.fc-form')), formbox: vis(root.querySelector('.fc-formbox')), confirmed: vis(root.querySelector('.fc-confirmed')),
    tick: root.querySelector('.fc-tick-text').checked, reference: root.querySelector('.fc-reference').value, progress: prog && vis(prog) ? prog.value : null, progressLine: vt('.fc-progressline'),
    rowsLine: vt('.fc-rows'), messages: { confirm: t('.fc-confirmmessage'), run: t('.fc-runmessage'), attach: t('.fc-attachmessage'), download: t('.fc-downloadmessage'), forget: t('.fc-forgetmessage') },
    resultFacts: dd('section[aria-labelledby$="-result"] > .fc-facts dd'), tracks, files: dd('.fc-fileitem'), emptyBox: vis(root.querySelector('.fc-empty')), stale: vis(root.querySelector('.fc-stale')),
    linesState: vt('.fc-lines > .fc-p'), caveats: [...root.querySelectorAll('.fc-cavitem')].filter(vis).map((e) => e.textContent.replace(/\\s+/g, ' ').trim()),
    active: a ? a.tagName + ':' + (a.textContent || a.className || '').toString().trim().slice(0, 40) : null, activeTabindex: a ? a.getAttribute('tabindex') : null }; })()"""


def facts(page: "cdp.Page") -> dict:
    return page.evaluate(FACTS)


def tap(page: "cdp.Page", selector: str, text: str | None = None):
    """A real mouse click in the middle of the first VISIBLE element that matches `selector` (and, when given, has exactly this text), after it was scrolled to the middle of the view and the
    layout stood still (a person clicks what stands still). It refuses, naming what lies there, when another element covers that point."""
    page.evaluate(SETTLED, await_promise=True)
    at = page.evaluate(TAP_POINT % (json.dumps(text), json.dumps(selector)))
    if not at:
        shown = page.evaluate("(() => { const r = document.querySelector('#an-panel-face'); return r ? [...r.querySelectorAll('button')].filter((b) => !b.hidden && !b.closest('[hidden]')).map((b) => b.textContent.trim()) : null; })()")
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
        tail = page.evaluate("(document.querySelector('#an-panel-face') || {textContent: ''}).textContent.replace(/\\s+/g, ' ').slice(0, 700)")
        extra = f"; the tab says: {tail}"
    if detail:
        try:
            extra += f"; {detail()}"
        except Exception as e:                                                  # noqa: BLE001 - a failing description must not hide the timeout
            extra += f"; (no detail: {type(e).__name__})"
    raise Check(f"timed out waiting for {what} (last answer {last!r}){extra}")


def settle_page(page: "cdp.Page"):
    page.evaluate(SETTLED, await_promise=True)


def tab_texts(page: "cdp.Page", visible_only: bool = False) -> list[str]:
    """Every piece of text of the tab (also what is hidden), or only what a person can see now."""
    if visible_only:
        return page.evaluate(TAB_TEXTS.replace("const out = [];", "const out = []; const hid = (n) => { const e = n.nodeType === 1 ? n : n.parentElement; return !!e && !!e.closest('[hidden]'); };")
                             .replace("if (t) out.push(t); }", "if (t && !hid(n)) out.push(t); }").replace("const v = e.getAttribute(a); if (v)", "const v = e.getAttribute(a); if (v && !hid(e))"))
    return page.evaluate(TAB_TEXTS)


def leaks_in(texts: list[str], secrets: list[str]) -> list[str]:
    """What must reach no text: a secret (a stem, an id, a folder name, the canary number), a path of a drive, a file name with the suffix of a recording."""
    out = []
    for t in texts:
        for s in secrets:
            if s and s in t:
                out.append(f"{s!r} in {t[:80]!r}")
        if re.search(r"(?:[A-Za-z]:[\\/]|\\\\|/Users/|\.(?:mp4|mov|m4v|avi|mkv|webm|zip|csv)\b)", t, re.IGNORECASE):
            out.append(f"a path or a file name in {t[:80]!r}")
    return out


def tab_wording(page: "cdp.Page", secrets: list[str], where: str) -> str:
    """The wording lint over everything the open tab shows, and the plain facts about it: no file name, no path, no id, no token, no word that GazeWake cannot check."""
    found = tab_texts(page)
    texts = [{"text": t, "where": where} for t in found]
    require(len(texts) > 20, f"only {len(texts)} texts were read from the tab")
    problems = lint_texts(texts, where)
    require(not problems, "; ".join(problems[:4]))
    leaks = leaks_in(found, secrets)
    require(not leaks, "; ".join(leaks[:3]))
    return f"{len(texts)} texts, no banned word, no file name, no path, no id"


def type_text(page: "cdp.Page", text: str):
    for ch in text:
        page.key(ch)


def tab_to(page: "cdp.Page", tab: str):
    tap(page, f"#an-tab-{tab}")
    page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 10)


def open_tab(world_url: str, edge: "cdp.Edge", rid: str, **kw) -> "cdp.Page":
    """The real viewer with the drawer open on the Face tab (saved choice), waited for until the tab has read the status."""
    page = viewer(edge, world_url, rid, prefs={"analysis": {"open": True, "tab": "face"}}, **kw)
    page.wait_for(TAB_READY, 30)
    return page


def confirm_by_clicks(page: "cdp.Page", reference: str = "F-2291"):
    """'Set up' pressed (when it is there), the reference typed with real key presses, the box ticked and Confirm pressed with real clicks."""
    if facts(page)["setup"]:
        tap(page, f"{P} button", "Set up face analysis for this recording")
        wait_until(lambda: facts(page)["form"], "the form to open", 10, page=page)
    tap(page, f"{P} .fc-reference")
    type_text(page, reference)
    tap(page, f"{P} .fc-tick-text")
    require(facts(page)["tick"] is True, "the box is not ticked after a click on it")
    tap(page, f"{P} button", "Confirm")
    wait_until(lambda: facts(page)["confirmed"], "the tab to say that the file is confirmed", 20, page=page)


def tab_until(page: "cdp.Page", text: str, limit: int = 40):
    """Tab key presses until the button with this text has the focus."""
    for _ in range(limit):
        page.key("Tab")
        if page.evaluate("document.activeElement.textContent.trim()") == text:
            return
    raise Check(f"{limit} presses of Tab did not reach {text!r}")


def download(page: "cdp.Page", folder: Path, name: str, button: str = "Download face estimates (CSV)", timeout: float = 60) -> bytes:
    """A real click on the download button; the file that the browser saves under `name` in `folder`."""
    page.allow_downloads(str(folder))
    tap(page, f"{P} button", button)
    target = folder / name
    end = time.time() + timeout
    while time.time() < end:
        if target.exists() and target.stat().st_size > 0 and not list(folder.glob("*.crdownload")):
            time.sleep(0.15)
            return target.read_bytes()
        time.sleep(0.1)
    raise Check(f"the browser saved no {name} (found: {sorted(p.name for p in folder.iterdir())}); the tab says {facts(page)['messages']}")


def writes_of(page: "cdp.Page", world: World) -> list[tuple[str, str]]:
    return [(w["method"], rel_of(w["url"]).replace(world.rid, "<rid>")) for w in page.evaluate("window.__writes")]


def wait_job_end(timeout: float = 120.0):
    require(api_face.current().jobs.join(timeout), "the reading did not end")


def lint_texts_of(page: "cdp.Page", world: World, where: str) -> str:
    return tab_wording(page, world.secrets(), where)


# =================================================================================================================================
# the stories of the real program
# =================================================================================================================================
CAVEAT_PROBE = """(() => { const root = document.querySelector('#an-panel-face'); const vis = (e) => !!e && !e.hidden && !e.closest('[hidden]');
  const items = [...root.querySelectorAll('.fc-cavitem')].filter(vis);
  const folded = items.filter((i) => { for (let e = i; e && e !== root; e = e.parentElement) { const c = getComputedStyle(e); if (c.display === 'none' || c.visibility === 'hidden' || (c.overflow !== 'visible' && e.clientHeight === 0)) return true; } return false; }).length;
  return { n: items.length, texts: items.map((i) => i.textContent), heights: items.map((i) => Math.round(i.getBoundingClientRect().height)), clipped: items.filter((i) => i.scrollHeight > i.clientHeight + 1).length, folded,
    details: root.querySelectorAll('details, summary, [aria-expanded], [aria-hidden=true]').length, lists: [...root.querySelectorAll('.fc-cavlist')].filter(vis).length }; })()"""


def story_tab(ctx: Ctx):
    """With the switch on: eight tabs in the real drawer; nothing of the add-on is asked for, loaded or listed while another tab is open; the Face tab says that it is experimental, shows the server's
    text word for word and the eight points (open, whole, nothing that folds), keeps Confirm off until the box is ticked AND a reference is typed, and shows no Start; nothing is read, started or made
    on disk by looking; the answers hold no file name, path, id or token."""
    world, holder = ctx.fresh()
    require(os.listdir(HOME) == [], f"premise: the home folder holds {os.listdir(HOME)}")
    mark = len(SEEN)
    page = viewer(ctx.edge, world.url, world.rid, prefs={"analysis": {"open": True, "tab": "metrics"}})
    try:
        page.wait_for("document.querySelectorAll('#analysis .an-tab').length > 0", 20)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => [t.id.replace('an-tab-', ''), t.textContent.trim()])")
        require([t[0] for t in tabs] == TABS and tabs[-1][1] == "Face", f"the drawer shows the tabs {tabs}")
        page.wait_for("document.querySelector('#an-tab-metrics').getAttribute('aria-selected') === 'true'", 10)
        settle_page(page)
        page.pump(1.0)
        require(world.face_requests() == [], f"another tab is open and the page asked for {world.face_requests()}")
        require(SEEN[mark:] == [] and holder.opened == 0, f"another tab is open and the folder called face_camera was listed or opened: {SEEN[mark:][:3]}")
        # ---- the tab
        tap(page, "#an-tab-face")
        page.wait_for(TAB_READY, 30)
        asked = world.face_requests()
        require(("GET", f"api/rec/{world.rid}/face") in asked and all(m == "GET" for m, _ in asked), f"opening the tab asked for {asked}")
        require(not any(p.endswith("/progress") for _, p in asked), f"no job runs and the tab asked for the progress: {asked}")
        f = facts(page)
        require(f["banner"] == EXPERIMENTAL_NOTE, f"the note of the tab: {f['banner']!r}")
        require(f["state"] == "needs_confirmation" and f["stateText"] == face.STATE_TEXT["needs_confirmation"], f"the state: {f['state']} / {f['stateText']!r}")
        require(sorted(f["buttons"]) == ["Look at the folder again", "Set up face analysis for this recording"], f"the buttons before the set-up: {sorted(f['buttons'])}")
        require(f["sections"] == {"file": True, "confirm": True, "run": False, "result": False, "download": False, "delete": False}, f"the sections: {f['sections']}")
        require(f["form"] is False and f["quote"] is None, "the confirmation text is on the screen before the set-up was pressed")
        # ---- what the server says, and the words it must not hold
        doc = world.status()
        shown = json.dumps(doc)
        bad = leaks_in([shown], world.secrets())
        require(not bad, f"the answer of the server holds {bad[:2]}")
        require(doc["confirmation"]["text"] == face.CONFIRMATION_TEXT and doc["caveats"] == face.caveats() and doc["experimental"] == face.EXPERIMENTAL_TEXT, "the server's text, caveats or note are not those of gazewake/face.py")
        require([c["id"] for c in doc["caveats"]] == list(face.CAVEAT_IDS) and len(doc["caveats"]) == 8, "the server does not send exactly the eight points, in order")
        require(doc["file"]["kind"] == "table" and doc["can"]["confirm"] is True and doc["can"]["start"] is False and doc["can"]["download"] is False, f"what the server allows: {doc['can']}")
        # ---- the set-up: the text word for word, the eight points open and whole, the notes
        tap(page, f"{P} button", "Set up face analysis for this recording")
        wait_until(lambda: facts(page)["form"], "the form to open", 10, page=page)
        quote = page.evaluate(f"document.querySelector('{P} .fc-quote').textContent")
        require(quote == face.CONFIRMATION_TEXT, f"the text on the screen is not the server's word for word: {quote[:120]!r}")
        cav = page.evaluate(CAVEAT_PROBE)
        require(cav["n"] == 8 and cav["texts"] == [c.text for c in face.CAVEATS], f"the eight points on the screen: {cav['n']}, {[t[:30] for t in cav['texts']]}")
        require(all(h > 10 for h in cav["heights"]) and cav["clipped"] == 0 and cav["folded"] == 0 and cav["details"] == 0 and cav["lists"] == 1,
                f"the eight points can be folded, hidden or clipped: heights {cav['heights']}, clipped {cav['clipped']}, folded {cav['folded']}, widgets {cav['details']}")
        texts = tab_texts(page, visible_only=True)
        for note in (face.CANNOT_CHECK_TEXT, face.FINGERPRINT_NOTE, face.SCENE_LIMIT_TEXT, face.REFERENCE_HINT):
            require(any(note in t for t in texts), f"the tab does not say: {note[:70]}")
        require(not any(face.ENGINE_LIMIT_TEXT in t for t in texts), "the note about programs is shown for a table (no program is started for a table)")
        require("Confirm" in facts(page)["buttons"] and facts(page)["buttons"]["Confirm"]["disabled"] is True, "Confirm is on before anything is ticked or typed")
        # ---- Confirm needs the box AND a reference, every time
        tap(page, f"{P} .fc-reference")
        type_text(page, "F-2291")
        require(facts(page)["buttons"]["Confirm"]["disabled"] is True, "a reference alone turns Confirm on")
        tap(page, f"{P} .fc-tick-text")
        require(facts(page)["buttons"]["Confirm"]["disabled"] is False, "the box and a reference do not turn Confirm on")
        tap(page, f"{P} .fc-reference")
        page.key("a", modifiers=2)
        page.key("Backspace")
        require(facts(page)["reference"] == "" and facts(page)["buttons"]["Confirm"]["disabled"] is True, "the box alone turns Confirm on")
        type_text(page, "12")
        require(facts(page)["buttons"]["Confirm"]["disabled"] is True, "a reference of two characters turns Confirm on")
        type_text(page, "3")
        require(facts(page)["buttons"]["Confirm"]["disabled"] is False, "three characters and the box do not turn Confirm on")
        tap(page, f"{P} .fc-tick-text")
        require(facts(page)["tick"] is False and facts(page)["buttons"]["Confirm"]["disabled"] is True, "an unticked box leaves Confirm on")
        # ---- nothing was read, started or written by looking
        require(holder.most <= face.MAX_FINGERPRINT_BYTES, f"a look at the folder read {holder.most} bytes of the face file (at most {face.MAX_FINGERPRINT_BYTES})")
        require(api_face.current().jobs.current() is None and holder.steps == [], f"a job exists or a step of a job was taken: {holder.steps}")
        require(world.saved() == [], f"the add-on wrote {world.saved()} by being looked at")
        require(os.listdir(HOME) == [], f"the add-on made {os.listdir(HOME)} in the home folder")
        require(not [m for m, _ in world.srv.requests if m == "POST"], "a request that writes was made")
        wording = tab_wording(page, world.secrets(), "the tab waiting for a confirmation")
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "face_form.png"))
        return (f"{len(tabs)} tabs; while another tab was open nothing of the add-on was asked for, loaded or listed; the tab: the note, the server's text word for word ({len(quote)} characters), "
                f"the eight points open and whole (heights {cav['heights']}), Confirm off until the box AND three characters of reference; the look at the folder read {holder.most} bytes at most "
                f"(the fingerprint's share), no job, nothing written; {wording}")
    finally:
        page.close()


def story_keys(ctx: Ctx):
    """The confirmation and the start with the keyboard only (after one click into the reference field): the typed letters a, g, m, s and the digits reach no shortcut of the viewer, Space ticks the box,
    Enter presses Confirm, the focus lands on the HEADING of the confirmation (tabindex -1), never on Withdraw, and a second press of Enter right after it undoes nothing; Enter on Start, twice, sends ONE
    start and the focus lands on the heading of the reading, never on Stop; the video is not played or moved, the drawer stays open."""
    world, holder = ctx.fresh()
    page = open_tab(world.url, ctx.edge, world.rid)
    try:
        video = "(() => { const v = document.querySelector('video'); return v ? { paused: v.paused, t: v.currentTime } : null; })()"
        before = page.evaluate(video)
        require(before is not None and before["paused"] is True, f"premise: the video is {before}")
        tap(page, f"{P} button", "Set up face analysis for this recording")
        reference = "Fa-g-m-s 12"
        tap(page, f"{P} .fc-reference")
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
        page.key("Enter")                                               # a second press right away (the real double press): one request, nothing undone
        wait_until(lambda: facts(page)["confirmed"], "the tab to say that the file is confirmed", 20, page=page)
        f = facts(page)
        require(f["active"] == "H3:Reading the numbers" and f["activeTabindex"] == "-1", f"the focus after Confirm is {f['active']} (tabindex {f['activeTabindex']}), not on the heading of the next part (tabindex -1)")
        page.key("Enter")                                               # once more, after it: the focus is on the heading, not on Withdraw, so nothing is undone
        settle_page(page)
        require(facts(page)["confirmed"], "a press of Enter after Confirm withdrew the confirmation")
        require(writes_of(page, world) == [("POST", "api/rec/<rid>/face/confirm")], f"the page wrote {writes_of(page, world)}")
        body = json.loads(page.evaluate("window.__writes")[0]["body"])
        doc = world.status()
        require(body == {"version": 1, "mark": doc["file"]["mark"] if doc["file"] else body["mark"], "engine": None, "reference": reference, "licence_checked": False}, f"the body of the confirmation is {body}")
        require(re.fullmatch(r"[0-9a-f]{12}", body["mark"]) is not None and doc["confirmation"]["reference"] == reference and doc["confirmation"]["given"] is True, f"the server holds {doc['confirmation']}")
        everything = " ".join(requests_seen(page)) + " ".join(p for _, p in world.srv.requests)
        require("Fa-g-m-s" not in everything and "Fa%2Dg" not in everything, "the reference was sent in an address")
        require(holder.steps == [] and holder.most <= face.MAX_FINGERPRINT_BYTES, f"a confirmation read the face file: {holder.steps}, {holder.most} bytes")
        require(f["sections"]["run"] and "Read the numbers" in f["buttons"] and f["buttons"]["Read the numbers"]["disabled"] is False, f"the buttons after the confirmation: {f['buttons']}")
        # ---- Start with the keyboard, then a second press of Enter at once
        tab_until(page, "Read the numbers")
        page.key("Enter")
        page.key("Enter")
        wait_until(lambda: facts(page)["state"] == "done", "the reading to be done", 120, page=page)
        f = facts(page)
        require(f["active"] == "H3:Reading the numbers" and f["activeTabindex"] == "-1", f"the focus after Start is {f['active']} (tabindex {f['activeTabindex']}), not on a heading with tabindex -1")
        page.key("Enter")
        settle_page(page)
        shown = writes_of(page, world)
        require(shown == [("POST", "api/rec/<rid>/face/confirm"), ("POST", "api/rec/<rid>/face/start")], f"the page wrote {shown}: a second press of Enter must send nothing")
        require(facts(page)["state"] == "done" and holder.steps.count("started") == 1, f"a second reading was started: {holder.steps}")
        after = page.evaluate(video)
        require(after == before, f"the video moved or played from the keys of the tab: {before} -> {after}")
        require(page.evaluate(shell.DRAWER) == "open", "a key closed the drawer")
        no_incidents(page)
        return (f"Set up, Tab, Space, Tab, Enter Enter: ONE confirmation with exactly {sorted(body)}, the focus on the heading of the next part (tabindex -1, not Withdraw), a third Enter undid nothing; the reference {reference!r} "
                f"(letters a, g, m, s) reached no shortcut and no address; Tab to Read the numbers and Enter Enter: one start, the focus on the heading 'Reading the numbers', done; the video stays paused "
                f"at {after['t']}, the drawer stays open")
    finally:
        page.close()


STORIES.extend([("the tab with the switch on: eight tabs, nothing asked or listed while another tab is open, the note, the server's text word for word, the eight points open and whole, Confirm off until the box AND a reference, nothing read or written by looking", story_tab),
                ("the confirmation and the start by keys only: a double Enter sends one request each, the focus lands on a heading (tabindex -1) and never on Withdraw or Stop, the typed letters reach no shortcut", story_keys)])


# ---------------------------------------------------------------------------------------------------------------------------------
# the whole flow: confirm, read, numbers against an independent oracle, the lines in the signal list after a reload, the file of numbers, withdraw
# ---------------------------------------------------------------------------------------------------------------------------------
def clock_text(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def card_of(want: dict, id_: str) -> dict:
    """What the tab must show for one line, worked out from the oracle's steps: {'with', 'without', 'low', 'mean', 'high'} as text."""
    values = want["share"] if id_ == SHARE_ID else want["cols"][id_]
    numbers = numbers_of(values)
    n = len(values)
    return {"Steps with a number": f"{len(numbers):,}", "Steps without a number": f"{n - len(numbers):,}", "Lowest": format_value(round(min(numbers), 3) + 0.0) if numbers else "no number",
            "Average": format_value(round(sum(numbers) / len(numbers), 3) + 0.0) if numbers else "no number", "Highest": format_value(round(max(numbers), 3) + 0.0) if numbers else "no number"}


def judge_screen(f: dict, doc: dict, want: dict, what: str, ids: list | None = None, made: str = TABLE_MADE_TEXT):
    """The numbers on the screen against the server's answer and against the oracle. `ids`: the lines the result must have (the share of usable lines is added); `made`: the first fact of the
    result (for a table the sentence about a table that another program wrote; for a program its stamp)."""
    ids = IDS if ids is None else ids
    res = doc["result"]
    require(res is not None and res["rows"] == want["rows"] and res["rows_usable"] == want["usable"] and res["steps"] == want["steps"] and res["bin_ms"] == 200,
            f"{what}: the server's counts {None if res is None else (res['rows'], res['rows_usable'], res['steps'])} against the oracle's {(want['rows'], want['usable'], want['steps'])}")
    require(sorted(s["id"] for s in res["series"]) == sorted(ids + [SHARE_ID]), f"{what}: the lines are {[s['id'] for s in res['series']]}")
    require(f["resultFacts"] == [made, f"{want['steps']:,}", "0.2 seconds", clock_text(want["steps"] * 0.2),
                                 f"{want['rows']:,}", f"{want['usable']:,}"], f"{what}: the facts of the result on the screen are {f['resultFacts']}")
    for id_ in ids + [SHARE_ID]:
        shown = f["tracks"].get(id_)
        require(shown is not None, f"{what}: no card for {id_}")
        for key, value in card_of(want, id_).items():
            require(shown[key] == value, f"{what}: {id_} {key} is {shown[key]!r} on the screen, the oracle says {value!r}")
        require("estimated" in shown["name"].lower(), f"{what}: the name of {id_} does not carry the hedge: {shown['name']!r}")


def story_flow(ctx: Ctx):
    """The whole flow on the real routes with the real reader of tables: Confirm and Read with real clicks; the numbers on the screen against the server's answer and against an oracle written the long way
    round (exact fractions); the lines are in the session, restricted, in their own group, with the note 'Face analysis', and in no export of the others; they are in the signal list, UNTICKED, after a
    reload; the numbers file saved by a real click is judged cell by cell; Withdraw takes everything away."""
    world, holder = ctx.fresh()
    want = world.want
    page = open_tab(world.url, ctx.edge, world.rid)
    try:
        # the signal list before anything: no face line in it
        require(world.session_tracks() == [t for t in world.session_tracks() if not t["id"].startswith("face_")], "premise: a face line is in the session")
        confirm_by_clicks(page)
        tap(page, f"{P} button", "Read the numbers")
        wait_until(lambda: facts(page)["state"] == "done", "the numbers to be on the screen", 120, page=page)
        f = facts(page)
        doc = world.status()
        judge_screen(f, doc, want, "the numbers")
        # ---- the server's lines: restricted, grouped, the note, the numbers themselves
        tracks = [t for t in world.session_tracks() if t["id"].startswith("face_")]
        require(sorted(t["id"] for t in tracks) == sorted(IDS + [SHARE_ID]) and all(t.get("restricted") is True and t["group"] == GROUP and t["source"] == "face camera" for t in tracks),
                f"the lines in the session: {[(t['id'], t.get('restricted'), t['group'], t['source']) for t in tracks]}")
        require(all(re.search(r"estimated|\(share, estimated\)", t["label"] + " " + t["unit"], re.IGNORECASE) for t in tracks), f"a line without the hedge: {[(t['label'], t['unit']) for t in tracks]}")
        values = json.loads(world.get(f"api/rec/{world.rid}/tracks"))
        for id_ in IDS + [SHARE_ID]:
            got = values[id_]
            exp = want["share"] if id_ == SHARE_ID else want["cols"][id_]
            require(got["t_ms"] == [200.0 * k for k in range(want["steps"])] and fo.same_numbers([math.nan if v is None else v for v in got["v"]], exp), f"the numbers of {id_} in the session are not the oracle's")
        session = json.loads(world.get(f"api/rec/{world.rid}/session"))
        notes = json.dumps(session["notes"])
        require("Face analysis" in notes and face.ESTIMATE_SENTENCE in notes, f"the session holds no note 'Face analysis': {notes[:300]}")
        require(world.rid not in notes and CANARY_STEM not in notes and "Fa" not in notes.replace("Face", ""), f"the note holds an id, a name or the reference: {notes[:300]}")
        table = world.get(f"api/rec/{world.rid}/export/table.csv").decode("utf-8-sig")
        require("face" not in table.lower() and fo.CANARY_NUMBER not in table, "the table of the other numbers holds a face line")
        # ---- the tab says where the lines are (after a reload) and how to see them
        require(f["linesState"] == RELOAD_SENTENCE and "Show them now (reloads this page)" in f["buttons"] and "Show saved estimates" not in f["buttons"], f"where the lines go: {f['linesState']!r} {sorted(f['buttons'])}")
        before_reload = page.evaluate("[...document.querySelectorAll('.sb-group legend')].map((l) => l.textContent)")
        require(GROUP not in before_reload, f"the signal list holds the face lines before the reload: {before_reload}")
        page.evaluate("window.__marker = 1")                                 # (gone when the page was loaded again)
        tap(page, f"{P} button", "Show them now (reloads this page)")
        wait_until(lambda: page.evaluate("window.__marker === undefined") and page.evaluate(shell.READY), "the page to be loaded again", 60)
        page.wait_for(TAB_READY, 30)
        groups = page.evaluate("[...document.querySelectorAll('.sb-group')].map((g) => [g.querySelector('legend').textContent, [...g.querySelectorAll('input')].map((i) => [i.value, i.checked])])")
        face_group = [g for g in groups if g[0] == GROUP]
        require(len(face_group) == 1 and sorted(v for v, _ in face_group[0][1]) == sorted(IDS + [SHARE_ID]), f"the signal list after the reload: {groups}")
        require(all(c is False for _, c in face_group[0][1]), f"a face line is ticked by itself: {face_group[0][1]}")
        f = facts(page)
        require(f["state"] == "done" and f["linesState"] == "The lines are in the list of signals on this page already, under 'Face camera (estimated)'." and f["stale"] is False, f"after the reload the tab says {f['linesState']!r}")
        # ---- the numbers file, saved by a real click, cell by cell
        folder = ctx.download_dir()
        raw = download(page, folder, "face_estimates.csv")
        require(raw[:3] == b"\xef\xbb\xbf" and raw.count(b"\r\n") == want["steps"] + 1 and raw.count(b"\n") == raw.count(b"\r\n"), "the numbers file is not UTF-8 with a mark, with CRLF line ends")
        require(fo.CANARY_NUMBER.encode() not in raw and CANARY_STEM.encode() not in raw and world.rid.encode() not in raw, "the numbers file holds a canary number, a file name or an id")
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
        head, body = rows[0], rows[1:]
        require(head[0] == face.CSV_TIME_HEADER and head[1] == "time_local" and head[-2:] == ["program", "note"] and len(head) == 2 + len(IDS) + 1 + 2, f"the header of the numbers file: {head}")
        require(all(re.search(r"estimated|_est\b", h) for h in head[2:-2]), f"a column without the hedge: {head}")
        require(len(body) == want["steps"] and all(r[-1] == face.ESTIMATE_SENTENCE and r[-2] == IMPORT_STAMP for r in body), "a row without the note or the stamp")
        require([r[0] for r in body] == [f"{200 * k}.000" for k in range(want["steps"])], f"the times of the numbers file: {[r[0] for r in body[:3]]}")
        for j, id_ in enumerate(IDS + [SHARE_ID]):
            column = [r[2 + j] for r in body]
            exp = want["share"] if id_ == SHARE_ID else want["cols"][id_]
            read = [math.nan if c == "" else float(c) for c in column]
            require(fo.same_numbers(read, exp, tol=1e-9), f"the column {head[2 + j]!r} of the numbers file is not the oracle's")
        # ---- a face line that the person ticked shows numbers in the plot; Withdraw takes the lines out of the session and the page must stop showing them (it loads the tracks again: they come back empty)
        head_of = "document.querySelector('.gw-head[data-id=\"face_au12_r_est\"]')"
        head_range = f"(() => {{ const h = {head_of}; return h ? h.querySelector('.gw-head-range').textContent : null; }})()"
        head_num = f"(() => {{ const h = {head_of}; return h ? h.querySelector('.gw-num').textContent : null; }})()"
        page.evaluate("document.querySelector('.sb-group input[value=\"face_au12_r_est\"]').click()")
        wait_until(lambda: (page.evaluate(head_range) or "").startswith("min "), "the ticked face line to show its numbers", 30, page=page)
        # ---- withdraw: everything goes, and the tab says what the page still lists
        tap(page, f"{P} button", "Withdraw the confirmation and delete the saved numbers")
        wait_until(lambda: facts(page)["state"] == "needs_confirmation", "the tab to say that nothing is confirmed", 20, page=page)
        wait_until(lambda: page.evaluate(head_range) == "no data in view", "the ticked face line to be empty after Withdraw (the page still shows numbers that GazeWake no longer holds)", 30, page=page)
        require(page.evaluate(head_num) in ("no data", ""), f"the value of the face line at the playhead is still there after Withdraw: {page.evaluate(head_num)!r}")
        f = facts(page)
        require(not [t for t in world.session_tracks() if t["id"].startswith("face_")], "a face line is still in the session after Withdraw")
        require(world.saved() == [] and "Download face estimates (CSV)" not in f["buttons"] and f["sections"]["result"] is False, f"after Withdraw: saved {world.saved()}, buttons {sorted(f['buttons'])}")
        require(f["stale"] is True, "the tab does not say that the signal list still holds lines that the program no longer has")
        status, _, _ = world.call("GET", f"api/rec/{world.rid}/export/face.csv")
        require(status in (409, 412), f"the numbers file is still handed out after Withdraw: {status}")
        wording = tab_wording(page, world.secrets(), "the whole flow")
        no_incidents(page)
        return (f"{want['rows']} lines of a made-up table -> {want['steps']} steps of 0.2 s; every number on the screen (counts, lowest, average, highest of {len(IDS) + 1} lines) equals the oracle's; the lines are in the session "
                f"(restricted, group {GROUP!r}, the note 'Face analysis'), in no table of the others, in the signal list UNTICKED after a reload; the file saved by a real click: BOM, CRLF, hedge in every header, the note "
                f"and the stamp on every row, every cell the oracle's; Withdraw took lines, files and numbers away; {wording}")
    finally:
        page.close()


STORIES.append(("the whole flow: Confirm, Read, the numbers against an oracle, the lines in the session and (unticked) in the signal list after a reload, the numbers file cell by cell, Withdraw", story_flow))


def story_attach(ctx: Ctx):
    """Numbers that are saved but not in the session (a program that was started again): the tab says so and offers 'Show saved estimates'; one real click puts the lines into the session; a shift of the face
    camera that was saved in the Alignment tab BEFORE the lines were put back is applied to them after it (the numbers in the session and in the numbers file are 2.5 s later); the page says that the
    lines come into the signal list when it is loaded again, and the Alignment tab names the face camera as a source of its own."""
    world, holder = ctx.fresh()
    want = world.want
    status, doc = world.confirm()
    require(status == 200 and doc["state"] == "ready", f"confirm: {status} {doc.get('state')}")
    status, doc = world.json("POST", world.rel("/start"))
    require(status == 202, f"start: {status}")
    wait_job_end()
    require([t["id"] for t in world.session_tracks() if t["id"].startswith("face_")] != [], "premise: the reading put no line into the session")
    status, _, raw = world.call("GET", f"api/rec/{world.rid}/alignment")
    sources = json.loads(raw)
    require(status == 200 and [x["source"] for x in sources["sources"] if x["source"] == "face camera"] == ["face camera"], f"the Alignment tab does not know the face camera: {sources['sources']}")
    status, _, raw = world.call("PUT", f"api/rec/{world.rid}/alignment", {"revision": sources["revision"], "offsets_s": {"face camera": 2.5}})
    require(status == 200 and json.loads(raw)["offsets_s"].get("face camera") == 2.5, f"the shift was not saved: {status} {raw[:120]!r}")
    # the lines go (the program was started again: the saved numbers stay on the disk, the session is made again)
    svc = api_face.current()
    for sessions in list(svc.sessions.values()):
        for session in sessions:
            session.remove_tracks(face.SOURCE)
    require([t for t in world.session_tracks() if t["id"].startswith("face_")] == [], "premise: the lines are still in the session")
    page = open_tab(world.url, ctx.edge, world.rid)
    try:
        f = facts(page)
        require(f["state"] == "done" and "Show saved estimates" in f["buttons"] and f["buttons"]["Show saved estimates"]["disabled"] is False, f"saved but not shown: {f['state']} {sorted(f['buttons'])}")
        require(f["linesState"] == "The numbers are saved on this PC but are not in the session yet. Press 'Show saved estimates' to put the lines there.", f"the tab says {f['linesState']!r}")
        judge_screen(f, world.status(), want, "the saved numbers")
        tap(page, f"{P} button", "Show saved estimates")
        wait_until(lambda: facts(page)["linesState"] == RELOAD_SENTENCE, "the tab to say that the lines come after a reload", 20, page=page)
        f = facts(page)
        require(f["messages"]["attach"] == "The lines are in the session now. Press 'Show them now' to see them in the list of signals." and "Show saved estimates" not in f["buttons"], f"after the click: {f['messages']} {sorted(f['buttons'])}")
        require(writes_of(page, world) == [("POST", "api/rec/<rid>/face/attach")], f"the page wrote {writes_of(page, world)}")
        tracks = [t for t in world.session_tracks() if t["id"].startswith("face_")]
        require(sorted(t["id"] for t in tracks) == sorted(IDS + [SHARE_ID]) and all(t.get("restricted") is True for t in tracks), "the lines are not in the session after the click")
        values = json.loads(world.get(f"api/rec/{world.rid}/tracks"))
        require(all(values[i]["t_ms"] == [200.0 * k + 2500.0 for k in range(want["steps"])] for i in IDS + [SHARE_ID]), "the saved shift of 2.5 s was not applied to the lines that were put back")
        session = json.loads(world.get(f"api/rec/{world.rid}/session"))
        require(session["alignment"]["offsets_s"].get("face camera") == 2.5, f"the session's alignment: {session['alignment']}")
        raw = download(page, ctx.download_dir(), "face_estimates.csv")
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))[1:]
        require([r[0] for r in rows] == [f"{200 * k + 2500}.000" for k in range(want["steps"])], f"the times of the numbers file with the shift: {[r[0] for r in rows[:3]]}")
        no_incidents(page)
        return (f"{want['steps']} saved steps, the lines gone from the session: the tab offered 'Show saved estimates', one real click put {len(tracks)} lines back (restricted), the shift of 2.5 s saved before "
                f"was applied to them and to the numbers file, the Alignment tab names the face camera as its own source, the tab says that the lines come after a reload")
    finally:
        page.close()


STORIES.append(("saved numbers that are not in the session: 'Show saved estimates' puts the lines back, a shift saved before is applied after, the numbers file carries it", story_attach))


# ---------------------------------------------------------------------------------------------------------------------------------
# progress, stop, hidden: a reading that waits for the driver
# ---------------------------------------------------------------------------------------------------------------------------------
def progress_polls(world: World) -> int:
    return sum(1 for m, p in world.srv.requests if m == "GET" and p.endswith("/face/progress"))


def story_progress(ctx: Ctx):
    """A reading that the driver holds after the first block of the file (an opener that waits on an Event): the bar and the lines read are those that the file gives (worked out here from its bytes); the
    progress is asked for once a second while the tab is on the screen and NOT while another tab is chosen (with a positive control); Stop (by keys, twice) sends ONE request and says 'Stopping ...', the focus ends on the heading, the reading
    ends as 'stopped' with the server's sentence, nothing is kept, and the way forward ('Start again') is there."""
    world, holder = ctx.fresh(hold=True)
    page = open_tab(world.url, ctx.edge, world.rid)
    try:
        confirm_by_clicks(page)
        tap(page, f"{P} button", "Read the numbers")
        require(holder.reached.wait(30), "the reading did not reach the first block")
        wait_until(lambda: facts(page)["state"] == "running", "the tab to say that a reading runs", 20, page=page)
        size = len(world.table)
        rows = world.table[:HOLD_AFTER].count(b"\n")
        fraction = round(HOLD_AFTER / size, 4)
        pct = min(99, math.floor(fraction * 100))
        status, answer = world.json("GET", world.rel("/progress"))
        require(status == 200 and answer["state"] == "running" and answer["fraction"] == fraction and answer["rows"] == rows, f"the server's progress {answer}, the file's bytes give fraction {fraction} and {rows} lines")
        wait_until(lambda: facts(page)["progressLine"] == f"{pct} % done." and facts(page)["rowsLine"] == f"{rows:,} lines read so far.", "the numbers of the bar", 20, page=page)
        f = facts(page)
        require(f["progress"] == pct and "Stop reading" in f["buttons"] and "Read the numbers" not in f["buttons"], f"the tab while the reading runs: {f['progress']} {sorted(f['buttons'])}")
        # ---- polling: once a second while the tab is on the screen, none while another tab is chosen
        n0 = progress_polls(world)
        wait_until(lambda: progress_polls(world) >= n0 + 2, "two looks at the progress while the tab is on the screen", 15)
        tap(page, "#an-tab-metrics")
        page.wait_for("document.querySelector('#an-tab-metrics').getAttribute('aria-selected') === 'true'", 10)
        page.pump(1.6)                                                   # (a look that was already on its way lands now)
        n1 = progress_polls(world)
        page.pump(3.5)                                                   # three and a half intervals of the tab (one second each)
        require(progress_polls(world) == n1, f"the progress was asked for {progress_polls(world) - n1} times while another tab was chosen")
        tap(page, "#an-tab-face")
        wait_until(lambda: progress_polls(world) > n1, "the progress to be asked for again when the tab is back (the positive control)", 15)
        # ---- Stop, with the keyboard and a double press: one request, and the focus never lands on a control that starts again
        tab_until(page, "Stop reading")
        page.key("Enter")
        page.key("Enter")
        wait_until(lambda: facts(page)["progressLine"] == "Stopping ...", "the tab to say 'Stopping ...'", 20, page=page)
        f = facts(page)
        require(f["active"].startswith(("BUTTON:Stopping", "H3:")) and not f["active"].startswith(("BUTTON:Start", "BUTTON:Read")), f"the focus after Stop is on {f['active']}")
        require(f["buttons"]["Stopping ..."]["aria"] == "true", "the button that says 'Stopping ...' is still pressable")
        require(world.json("GET", world.rel("/progress"))[1]["stopping"] is True, "the server does not say that the job is stopping")
        holder.release.set()
        wait_until(lambda: facts(page)["state"] == "cancelled", "the reading to end as stopped", 60, page=page)
        f = facts(page)
        require(f["active"] == "H3:Reading the numbers" and f["activeTabindex"] == "-1", f"the focus after the stop is {f['active']}, not on the heading of the reading")
        require(f["stateText"] == face.STATE_TEXT["cancelled"] and f["sections"]["result"] is False and not f["tracks"], f"after the stop: {f['stateText']!r}, result shown {f['sections']['result']}")
        require("Start again" in f["buttons"] and f["buttons"]["Start again"]["disabled"] is False, f"no way forward after the stop: {sorted(f['buttons'])}")
        require([n for n in world.saved() if re.fullmatch(r"face_.*_[0-9a-f]{8}\.json", n)] == [] and not [t for t in world.session_tracks() if t["id"].startswith("face_")], f"a stopped reading kept something: {world.saved()}")
        n2 = progress_polls(world)
        page.pump(2.5)
        require(progress_polls(world) == n2, "the tab goes on asking for the progress after the reading ended")
        require(writes_of(page, world) == [("POST", "api/rec/<rid>/face/confirm"), ("POST", "api/rec/<rid>/face/start"), ("POST", "api/rec/<rid>/face/cancel")], f"the page wrote {writes_of(page, world)}")
        no_incidents(page)
        return (f"held after {HOLD_AFTER} bytes of {size}: the bar says {pct} % and {rows:,} lines (worked out from the bytes of the file); asked for once a second while shown, {progress_polls(world) - n1} looks "
                f"after coming back and none in 3.5 s on another tab; Stop -> 'Stopping ...' with the focus on the heading; ended as stopped, nothing kept, 'Start again' offered")
    finally:
        holder.release.set()
        page.close()
        api_face.current().jobs.join(30)


# ---------------------------------------------------------------------------------------------------------------------------------
# a confirmation that stops counting (the file was replaced): said plainly, nothing is served any more, a new confirmation gives the numbers of the new file
# ---------------------------------------------------------------------------------------------------------------------------------
def story_void(ctx: Ctx):
    """Confirmed and read; then the file is replaced by another one under the same name. 'Look at the folder again': the tab says in the server's own words that the confirmation no longer applies, the
    numbers, the lines in the session, the saved files and the download are gone, the form is open and empty; the numbers file and the lines are refused with a 409 or 412; a new confirmation reads the NEW
    file and the tab shows the numbers of the NEW file."""
    world, holder = ctx.fresh()
    page = open_tab(world.url, ctx.edge, world.rid)
    try:
        confirm_by_clicks(page)
        tap(page, f"{P} button", "Read the numbers")
        wait_until(lambda: facts(page)["state"] == "done", "the numbers to be on the screen", 120, page=page)
        require([t for t in world.session_tracks() if t["id"].startswith("face_")] != [] and world.saved() != [], "premise: the lines and the saved files are there")
        lines2, table2 = face_table(seed=11)
        want2 = expected_numbers(lines2)
        require(card_of(want2, IDS[0]) != card_of(world.want, IDS[0]) and len(table2) != len(world.table), "premise: the second table gives other numbers and has another size")
        world.table_path().write_bytes(table2)
        tap(page, f"{P} button", "Look at the folder again")
        wait_until(lambda: facts(page)["state"] == "needs_confirmation", "the tab to say that the confirmation is gone", 20, page=page)
        f = facts(page)
        doc = world.status()
        require(doc["notice"] is not None and doc["notice"]["text"] in (face.SENTENCES["file_changed"], face.SENTENCES["confirmation_voided"]), f"the server's note: {doc['notice']}")
        require(f["notice"] == doc["notice"]["text"], f"the tab says {f['notice']!r}, the server says {doc['notice']['text']!r}")
        require(f["sections"]["result"] is False and f["sections"]["download"] is False and not f["tracks"] and f["confirmed"] is False, f"numbers are still shown: {f['sections']}")
        require(f["form"] is True and f["tick"] is False and f["reference"] == "" and f["buttons"]["Confirm"]["disabled"] is True, f"the form after a void: open {f['form']}, tick {f['tick']}, reference {f['reference']!r}")
        require(not [t for t in world.session_tracks() if t["id"].startswith("face_")], "a face line is still in the session after the void")
        require(world.saved() == [], f"the saved files were not deleted: {world.saved()}")
        for method, tail in (("GET", f"api/rec/{world.rid}/export/face.csv"), ("POST", world.rel("/start")), ("POST", world.rel("/attach"))):
            status, _, raw = world.call(method, tail)
            body = json.loads(raw)
            require(status in (409, 412) and isinstance(body.get("error"), str) and isinstance(body.get("code"), str), f"{method} {tail.split('/')[-1]} answers {status} {raw[:100]!r}")
            require(not leaks_in([body["error"]], world.secrets()), f"the refusal holds a secret: {body['error']!r}")
        # ---- the new file, a new confirmation
        confirm_by_clicks(page)
        require(facts(page)["notice"] is None, "the note of the void is still on the screen after the new confirmation")
        tap(page, f"{P} button", "Read the numbers")
        wait_until(lambda: facts(page)["state"] == "done", "the numbers of the new file", 120, page=page)
        judge_screen(facts(page), world.status(), want2, "the numbers of the new file")
        no_incidents(page)
        return (f"the file was replaced: the tab said in the server's words {f['notice'][:70]!r}...; numbers, lines, saved files and download were gone, the form was open and empty, 3 routes refused with 409 or 412; "
                f"a new confirmation gave the numbers of the NEW file ({want2['steps']} steps, every figure the oracle's)")
    finally:
        page.close()


# ---------------------------------------------------------------------------------------------------------------------------------
# the states without a usable file
# ---------------------------------------------------------------------------------------------------------------------------------
def story_states(ctx: Ctx):
    """No folder, two tables, a byte-identical copy of the scene video, a zip file, two recordings in one folder: the server's sentence, what lies in the folder as 'Face file 1' (never a name), ONE button;
    nothing to confirm, nothing read beyond the fingerprint; and the routes refuse a confirmation or a start with 400, 409 or 412 and a sentence that holds no name."""
    world, holder = ctx.fresh()
    notes = []
    cases = (("none", "no_file", None), ("many", "several_files", None), ("scene", "refused", "scene_video"), ("zipcopy", "refused", "zip_file"), ("twin", "several_files", "several_recordings"))
    for kind, state, code in cases:
        page = open_tab(world.url, ctx.edge, world.rids[kind])
        try:
            f = facts(page)
            doc = world.status(kind)
            require(doc["state"] == state and (doc["problem"] or {}).get("code") == code, f"{kind}: the server says {doc['state']} / {doc['problem']}")
            require(f["state"] == state and f["stateText"] == doc["text"], f"{kind}: the tab says {f['state']} / {f['stateText']!r}")
            require(sorted(f["buttons"]) == ["Look at the folder again"], f"{kind}: the buttons are {sorted(f['buttons'])}")
            require(f["sections"]["confirm"] is False and f["sections"]["run"] is False and f["setup"] is False and f["form"] is False, f"{kind}: something to confirm is on the screen: {f['sections']}")
            if kind in ("many", "scene", "zipcopy"):
                require(f["files"] and all(re.match(r"Face file \d: ", x) for x in f["files"]), f"{kind}: what lies in the folder is shown as {f['files']}")
            texts = tab_texts(page)
            bad = leaks_in(texts, world.secrets())
            require(not bad, f"{kind}: {bad[:2]}")
            if kind in ("scene", "zipcopy", "many"):
                for method, tail, body in (("POST", "/confirm", {"version": 1, "mark": "0" * 12, "engine": None, "reference": "Form 12", "licence_checked": False}), ("POST", "/start", {})):
                    status, answer = world.json(method, world.rel(tail, kind), body)
                    require(status in (400, 409, 412) and isinstance(answer.get("code"), str) and not leaks_in([answer["error"]], world.secrets()), f"{kind} {tail}: {status} {answer}")
            notes.append(f"{kind}: {state}")
        finally:
            page.close()
    require(holder.most <= face.MAX_FINGERPRINT_BYTES and holder.steps == [] and api_face.current().jobs.current() is None, f"a state without a file read {holder.most} bytes or started {holder.steps}")
    require(world.saved() == [], f"a state without a file wrote {world.saved()}")
    return "; ".join(notes) + f"; one button each, no form, the server's own sentence, nothing read beyond {holder.most} bytes, nothing written; confirm and start are refused with 400, 409 or 412 and a sentence without a name"


# ---------------------------------------------------------------------------------------------------------------------------------
# hostile words
# ---------------------------------------------------------------------------------------------------------------------------------
def census(page: "cdp.Page") -> dict:
    return page.evaluate(f"""(() => {{ const root = document.querySelector('{P}');
      return {{ made: root.querySelectorAll('img, script, b, iframe, svg, style, object, embed, video, audio, canvas, a, link').length,
        handlers: [...root.querySelectorAll('*')].filter((e) => [...e.attributes].some((a) => /^on/i.test(a.name) || a.name === 'src' || a.name === 'href' || a.name === 'style')).length,
        pwned: window.__pwned === undefined ? null : window.__pwned, wide: root.scrollWidth, box: root.clientWidth }}; }})()""")


def story_hostile(ctx: Ctx):
    """The server's words rewritten into markup on their way to the page (every sentence, a note of a void, the words of a program, the lines' names, units and descriptions), and a REAL program whose name,
    version, licence and error line are markup, run through the real runner: no element, no handler and no request is made of them, nothing runs, nothing is wider than the box; they appear as text; the
    program's own words are cut and shown only behind 'The program says'."""
    world, holder = ctx.fresh()
    # ---- the server's words as markup
    page = open_tab(world.url, ctx.edge, world.rid)
    try:
        confirm_by_clicks(page)
        page.evaluate("window.__hostile = true; delete window.__pwned;")
        tap(page, f"{P} button", "Look at the folder again")
        wait_until(lambda: facts(page)["says"] is not None, "the hostile words to be on the screen", 20, page=page)
        c = census(page)
        require(c["made"] == 0 and c["handlers"] == 0 and c["pwned"] is None and c["wide"] <= c["box"] + 1, f"hostile words made something: {c}")
        f = facts(page)
        require(f["says"].startswith("<img src=x onerror=") and f["notice"].startswith("<img src=x onerror=") and f["banner"] == EXPERIMENTAL_NOTE, f"the words are not on the screen as words: {f['says'][:60]!r}")
        require(not [u for u in requests_seen(page) if re.search(r"/x(?:$|\?)", u)], "an address made of the markup was asked for")
        page.evaluate("window.__hostile = false")
        no_incidents(page)
    finally:
        page.close()
    # ---- a program whose words are markup, through the real runner
    root = Path(HOME) / "face_engines" / "hostile folder"
    root.mkdir(parents=True)
    markup = '<img src=x onerror="window.__pwned=7">'
    try:
        (root / "engine.json").write_text(json.dumps({"protocol": 1, "name": markup + " name", "version": markup[:30], "licence": "MIT <b>x</b>", "licence_class": "permissive",
                                                      "command": ["{python}", "engine.py", "{video}"], "idle_s": 30, "timeout_s": 120}), encoding="utf-8")
        (root / "engine.py").write_text("import json, sys\n"
                                        "def p(o):\n    sys.stdout.write(json.dumps(o) + '\\n'); sys.stdout.flush()\n"
                                        f"p({{'type': 'hello', 'protocol': 1, 'engine': {markup!r}, 'version': '1'}})\n"
                                        "p({'type': 'header', 'columns': ['AU12_r']})\n"
                                        "p({'type': 'error', 'message': '<img src=x onerror=window.__pwned=8> <script>window.__pwned=9</script> ' + 'long ' * 20})\n", encoding="utf-8")
        world.reset()
        page = open_tab(world.url, ctx.edge, world.rids["video"])
        try:
            f = facts(page)
            require(f["state"] == "needs_confirmation" and f["stateText"], f"the recording that a program reads: {f['state']}")
            c = census(page)
            names = page.evaluate(f"[...document.querySelectorAll('{P} .fc-engine')].map((e) => e.textContent)")
            require(len(names) == 1 and names[0].startswith("<img src=x onerror=") and c["made"] == 0 and c["handlers"] == 0 and c["pwned"] is None,
                    f"the program's name: {names}, {c}")
            require("declared by whoever set it up" in names[0], f"the licence is not said to be the declaration of whoever set it up: {names[0]!r}")
            tap(page, f"{P} button", "Set up face analysis for this recording")
            tap(page, f"{P} .fc-engine input")
            tap(page, f"{P} .fc-reference")
            type_text(page, "Form 12")
            tap(page, f"{P} .fc-tick-text")
            tap(page, f"{P} button", "Confirm")
            wait_until(lambda: facts(page)["confirmed"], "the tab to say that the program is confirmed", 20, page=page)
            require(any(face.ENGINE_LIMIT_TEXT in t for t in tab_texts(page)), "the note that a program cannot be stopped from reading other files is not on the screen")
            tap(page, f"{P} button", "Start the program")
            wait_until(lambda: facts(page)["state"] == "failed", "the program's failure to be on the screen", 90, page=page)
            f = facts(page)
            c = census(page)
            require(f["stateText"] == face.SENTENCES["engine_error"] and f["says"] is not None and f["says"].startswith("The program says: <img src=x onerror=window.__pwned=8>"),
                    f"the failure: {f['stateText']!r} / {str(f['says'])[:90]!r}")
            require(len(f["says"]) <= len(face.ENGINE_SAYS) + face.MAX_MESSAGE_CHARS and c["made"] == 0 and c["handlers"] == 0 and c["pwned"] is None and c["wide"] <= c["box"] + 1,
                    f"the program's words are too long or made something: {len(f['says'])} {c}")
            require("Start again" in f["buttons"] and f["sections"]["result"] is False and world.saved() != [] and not [n for n in world.saved() if re.fullmatch(r"face_.*_[0-9a-f]{8}\.json", n)],
                    f"after the failure: {sorted(f['buttons'])}, saved {world.saved()}")
            no_incidents(page)
        finally:
            page.close()
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)
    return ("the server's words as markup (sentences, a note, a program's words) and a real program with markup for a name, version, licence and error line: no element, no handler, no request, nothing ran, "
            "nothing wider than the box; shown as words; the program's words cut at 200 characters behind 'The program says'")


# ---------------------------------------------------------------------------------------------------------------------------------
# a made-up program (tests/fake_face_engine.py in a throw-away program folder), started by the REAL runner as a real child process of the real server
# ---------------------------------------------------------------------------------------------------------------------------------
FAKE_ENGINE = ROOT / "tests" / "fake_face_engine.py"
PROGRAM_NAME = "Made-up program"
PROGRAM_IDS = ["face_au01_r_est", "face_au06_r_est", "face_au12_r_est", "face_au12_c_est"]       # (the columns of the made-up program: tests/fake_face_engine.py; the share is face_usable_est)
PROGRAM_SCALES = [(0, 5), (0, 5), (0, 5), (0, 1)]
PROGRAM_FRAMES = 20
PROGRAM_STAMP = "Made by the program Made-up program 1, licence: made up (permissive, declared by whoever set it up)."          # hand-copied: what the server writes with every number
RESEARCH_STAMP = "Made by the program Research-only program 1, licence: made up (research-only, declared by whoever set it up)."
VIDEO_NAME = "face video.mp4"


def video_bytes() -> bytes:
    """The made-up face recording of the world (the same random bytes as World makes: not a picture, a program that reads it is a made-up one)."""
    return random.Random(7).randbytes(150_000)


def program_expected(frames: int = PROGRAM_FRAMES) -> dict:
    """The numbers that the made-up program's frames must give in steps of 0.2 s, worked out with exact fractions from the way tests/fake_face_engine.py makes them (frame k at k * 100 ms; found = 0 for
    the frames 7 and 9; confidence 0.2 for the frame 8, else 0.9; AU01_r = k mod 5, AU06_r = 2.5, AU12_r = k / 10, AU12_c = k mod 2): {"steps", "cols": {id: [value or nan]}, "share", "rows", "usable"}."""
    F = fo.Fraction
    lines = []
    for k in range(frames):
        found = k not in (7, 9)
        conf = F(1, 5) if k == 8 else F(9, 10)
        lines.append((k * 100_000, found, conf, [F(k % 5), F(5, 2), F(k, 10), F(k % 2)]))
    first, bins = fo.oracle_bins(lines, PROGRAM_SCALES)
    require(first == 0, f"premise: the first step is {first}")
    steps, cols, share = fo.expected_series(first, bins, len(PROGRAM_SCALES))
    usable = sum(1 for (_, found, conf, _) in lines if found and conf >= F(1, 2))
    return {"steps": len(steps), "cols": dict(zip(PROGRAM_IDS, cols)), "share": share, "rows": len(lines), "usable": usable}


def install_program(name: str = PROGRAM_NAME, folder_name: str = "made-up program", licence_class: str = "permissive", extra: tuple = ("--steps", "2")) -> Path:
    """A program folder below the home folder of the run: the made-up program and its description (the mode 'slow' waits for a file called step_1 in its own folder before it prints the second half)."""
    folder = Path(HOME) / "face_engines" / folder_name
    folder.mkdir(parents=True)
    shutil.copyfile(FAKE_ENGINE, folder / "fake_face_engine.py")
    command = ["{python}", "-I", "-B", "-X", "utf8", "fake_face_engine.py", "slow", "--report", "report.json", "--frames", str(PROGRAM_FRAMES), *extra, "{video}"]
    (folder / "engine.json").write_text(json.dumps({"protocol": 1, "name": name, "version": "1", "licence": "made up", "licence_class": licence_class, "command": command, "idle_s": face.IDLE_S_MAX, "timeout_s": face.TIMEOUT_S_MAX}),    # (the longest limits that a description may name: the driver holds the program until a file appears, and no timer of the runner may decide the outcome)
                                        encoding="utf-8")
    return folder


def remove_programs() -> None:
    shutil.rmtree(Path(HOME) / "face_engines", ignore_errors=True)


def pid_gone(pid: int) -> bool:
    """True when no process with this id is running any more (a handle with the right to wait, asked at once: signalled = ended)."""
    import ctypes
    k = ctypes.windll.kernel32
    k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k.OpenProcess.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k.OpenProcess(0x00100000, False, pid)                 # SYNCHRONIZE
    if not handle:
        return True
    try:
        return k.WaitForSingleObject(handle, 0) == 0
    finally:
        k.CloseHandle(handle)


def read_report(folder: Path, timeout: float = 60.0) -> dict:
    """What the made-up program wrote about itself (process ids, the names of its environment variables, its arguments, its working folder): waits for the file on a condition."""
    path = folder / "report.json"

    def read():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return wait_until(read, "the program to write its report", timeout)


def tap_nth(page: "cdp.Page", selector: str, n: int):
    """A real click in the middle of the n-th visible element that matches `selector`."""
    page.evaluate(SETTLED, await_promise=True)
    at = page.evaluate("(() => { const e = [...document.querySelectorAll(%s)].filter((x) => !x.hidden && !x.closest('[hidden]'))[%d]; if (!e) return null; e.scrollIntoView({block: 'center'});"
                       " const r = e.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()" % (json.dumps(selector), n))
    require(at, f"nothing to click: the {n}-th {selector}")
    page.click_at(at["x"], at["y"])


def program_names(page: "cdp.Page") -> list[str]:
    return page.evaluate(f"[...document.querySelectorAll('{P} .fc-engine')].filter((e) => !e.hidden && !e.closest('[hidden]')).map((e) => e.textContent.replace(/\\s+/g, ' ').trim())")


def confirm_program(page: "cdp.Page", which: str = PROGRAM_NAME, reference: str = "F-2291", licence: bool = False):
    """The setting up of a recording that a program reads, with real clicks: 'Set up' (when it is there), the program chosen from the list, the reference typed, the boxes ticked, Confirm."""
    if facts(page)["setup"]:
        tap(page, f"{P} button", "Set up face analysis for this recording")
        wait_until(lambda: facts(page)["form"], "the form to open", 10, page=page)
    names = program_names(page)
    index = [i for i, n in enumerate(names) if which in n]
    require(len(index) == 1, f"the program {which!r} is not listed once: {names}")
    tap_nth(page, f"{P} .fc-engine input", index[0])
    tap(page, f"{P} .fc-reference")
    type_text(page, reference)
    tap(page, f"{P} .fc-tick-text")
    if licence:
        tap(page, f"{P} .fc-tick-licence")
    tap(page, f"{P} button", "Confirm")
    wait_until(lambda: facts(page)["confirmed"], "the tab to say that the program is confirmed", 20, page=page)


def face_lines(world: World, kind: str) -> list[dict]:
    return [t for t in world.session_tracks(kind) if t["id"].startswith("face_")]


def served_ids(world: World, kind: str) -> list[str]:
    """The ids that the numbers route serves for a recording (the lines of the face camera among them, when they are served)."""
    return [k for k in json.loads(world.get(f"api/rec/{world.rids[kind]}/tracks")) if k.startswith("face_")]


def story_program(ctx: Ctx):
    """The whole flow with a PROGRAM on the real app: the made-up program in a throw-away program folder is listed (its licence said to be declared by whoever set it up); Set up, choose, reference, boxes, Confirm
    and Start with real clicks; the REAL runner starts it as a child process; it is held after its first half (a file the driver makes lets the second half through): the server's progress is the 0.5 and the 10
    lines that the program printed, and the bar says so; no line in the session while it runs; its environment holds no GAZEWAKE_ variable and no PYTHON variable, its working folder is its own and it got the face file only;
    after the end: the stamp (program, version, licence class 'declared by whoever set it up'), every number on the screen equals the oracle's, the lines (restricted, own group, note) are in the session and, UNTICKED, in the
    signal list after a reload, the numbers file parses (the stamp and the note on every row); then a CHANGED PROGRAM FILE voids the confirmation: the server's sentence reaches the page, the lines, the saved
    numbers and the download are gone and no number is served; a new confirmation, and then a CHANGED FACE FILE does the same."""
    world, holder = ctx.fresh()
    rid = world.rids["video"]
    want = program_expected()
    video = world.face["video"] / VIDEO_NAME
    folder = install_program()
    try:
        page = open_tab(world.url, ctx.edge, rid)
        try:
            f = facts(page)
            require(f["state"] == "needs_confirmation", f"the recording that a program reads: {f['state']}")
            names = program_names(page)
            require(len(names) == 1 and PROGRAM_NAME in names[0] and "declared by whoever set it up" in names[0], f"the program in the list: {names}")
            doc = world.status("video")
            require(doc["file"]["mark"] is None and len(doc["engines"]) == 1 and doc["engines"][0]["usable"] is True and doc["engines"][0]["declared"] == "declared by whoever set it up",
                    f"the server's list of programs: {doc['engines']}")
            # ---- confirm and start, with real clicks; the program holds after its first half
            confirm_program(page)
            f = facts(page)
            require(any(face.ENGINE_LIMIT_TEXT in t for t in tab_texts(page)), "the note that a program cannot be stopped from reading other files is not on the screen")
            tap(page, f"{P} button", "Start the program")
            report = read_report(folder)
            wait_until(lambda: world.json("GET", world.rel("/progress", "video"))[1].get("rows") == 10, "the 10 lines of the first half", 60, page=page, detail=lambda: f"progress {world.json('GET', world.rel('/progress', 'video'))}; report {report}")
            status, answer = world.json("GET", world.rel("/progress", "video"))
            require(status == 200 and answer["state"] == "running" and answer["fraction"] == 0.5, f"the server's progress while the program holds: {answer}")
            wait_until(lambda: facts(page)["progressLine"] == "50 % done." and facts(page)["rowsLine"] == "10 lines read so far.", "the bar to say 50 % and 10 lines", 30, page=page)
            f = facts(page)
            require(f["state"] == "running" and "Stop reading" in f["buttons"] and f["progress"] == 50, f"the tab while the program runs: {f['state']} {f['progress']} {sorted(f['buttons'])}")
            require(face_lines(world, "video") == [] and served_ids(world, "video") == [], "a face line is in the session or served while the program still runs")
            # ---- what the child got (it wrote down its own environment, arguments and working folder)
            env = report["env"]
            odd = [n for n in env if n.upper().startswith(("GAZEWAKE_", "PYTHON")) and n.upper() not in ("PYTHONUTF8", "PYTHONDONTWRITEBYTECODE")]          # (the two fixed ones: text as UTF-8, no .pyc files)
            require(odd == [], f"the program's environment holds {odd}")
            require("GAZEWAKE_FEATURES" in os.environ and "GAZEWAKE_HOME" in os.environ, "premise: the driver's own environment names the switch and the home folder")
            require(os.path.normcase(os.path.realpath(report["cwd"])) == os.path.normcase(os.path.realpath(folder)), f"the program's working folder is {report['cwd']!r}")
            require(report["stdin_empty"] is True and os.path.normcase(os.path.realpath(report["argv"][-1])) == os.path.normcase(os.path.realpath(video)), f"stdin / argument: {report['stdin_empty']} {report['argv'][-1]!r}")
            require(not [a for a in report["argv"] if "scene" in a.lower() or a.lower().endswith(".zip")], f"the program was given something besides the face file: {report['argv']}")
            # ---- the second half
            (folder / "step_1").write_bytes(b"")
            wait_until(lambda: facts(page)["state"] == "done", "the numbers of the program to be on the screen", 120, page=page)
            f = facts(page)
            doc = world.status("video")
            judge_screen(f, doc, want, "the numbers of the program", ids=PROGRAM_IDS, made=PROGRAM_STAMP)
            require(doc["result"]["source"] == "program" and doc["result"]["stamp"] == PROGRAM_STAMP and doc["result"]["attached"] is True, f"the result: {doc['result']['source']} {doc['result']['stamp']!r}")
            tracks = face_lines(world, "video")
            require(sorted(t["id"] for t in tracks) == sorted(PROGRAM_IDS + [SHARE_ID]) and all(t.get("restricted") is True and t["group"] == GROUP and t["source"] == "face camera" for t in tracks),
                    f"the lines in the session: {[(t['id'], t.get('restricted'), t['group']) for t in tracks]}")
            values = json.loads(world.get(f"api/rec/{rid}/tracks"))
            for id_ in PROGRAM_IDS + [SHARE_ID]:
                exp = want["share"] if id_ == SHARE_ID else want["cols"][id_]
                require(values[id_]["t_ms"] == [200.0 * k for k in range(want["steps"])] and fo.same_numbers([math.nan if v is None else v for v in values[id_]["v"]], exp),
                        f"the numbers of {id_} in the session are not the oracle's")
            note = json.dumps(json.loads(world.get(f"api/rec/{rid}/session"))["notes"])
            require("Face analysis" in note and face.ESTIMATE_SENTENCE in note and rid not in note and VIDEO_NAME not in note, f"the note of the session: {note[:240]}")
            table = world.get(f"api/rec/{rid}/export/table.csv").decode("utf-8-sig")
            require("face" not in table.lower(), "the table of the other numbers holds a face line")
            require("Stop reading" not in f["buttons"] and "Download face estimates (CSV)" in f["buttons"], f"the buttons after the end: {sorted(f['buttons'])}")
            # ---- the signal list after a reload: the lines are there, unticked
            page.evaluate("window.__marker = 1")
            tap(page, f"{P} button", "Show them now (reloads this page)")
            wait_until(lambda: page.evaluate("window.__marker === undefined") and page.evaluate(shell.READY), "the page to be loaded again", 60)
            page.wait_for(TAB_READY, 30)
            groups = page.evaluate("[...document.querySelectorAll('.sb-group')].map((g) => [g.querySelector('legend').textContent, [...g.querySelectorAll('input')].map((i) => [i.value, i.checked])])")
            mine = [g for g in groups if g[0] == GROUP]
            require(len(mine) == 1 and sorted(v for v, _ in mine[0][1]) == sorted(PROGRAM_IDS + [SHARE_ID]) and all(c is False for _, c in mine[0][1]), f"the signal list after the reload: {groups}")
            # ---- the numbers file
            raw = download(page, ctx.download_dir(), "face_estimates.csv")
            rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
            head, body = rows[0], rows[1:]
            require(raw[:3] == b"\xef\xbb\xbf" and raw.count(b"\r\n") == want["steps"] + 1 and head[0] == face.CSV_TIME_HEADER and head[-2:] == ["program", "note"] and len(head) == 2 + len(PROGRAM_IDS) + 1 + 2,
                    f"the numbers file: {head}")
            require(len(body) == want["steps"] and all(r[-2] == PROGRAM_STAMP and r[-1] == face.ESTIMATE_SENTENCE for r in body), "a row without the stamp of the program or without the note")
            require(all(re.search(r"estimated|_est\b", h) for h in head[2:-2]) and VIDEO_NAME.encode() not in raw and rid.encode() not in raw, f"the header or the content of the numbers file: {head}")
            for j, id_ in enumerate(PROGRAM_IDS + [SHARE_ID]):
                exp = want["share"] if id_ == SHARE_ID else want["cols"][id_]
                require(fo.same_numbers([math.nan if r[2 + j] == "" else float(r[2 + j]) for r in body], exp, tol=1e-9), f"the column {head[2 + j]!r} of the numbers file is not the oracle's")
            wording = tab_wording(page, world.secrets() + [PROGRAM_NAME.lower() + " folder"], "a program has run")
            # ---- a CHANGED PROGRAM FILE voids the confirmation
            with open(folder / "fake_face_engine.py", "ab") as handle:
                handle.write(b"\n# touched by the driver\n")
            tap(page, f"{P} button", "Look at the folder again")
            wait_until(lambda: facts(page)["notice"] is not None, "the tab to tell that the confirmation no longer applies", 30, page=page)
            f = facts(page)
            sentence = face.SENTENCES["engine_changed"]
            require(f["notice"] == sentence and f["state"] == "needs_confirmation" and f["form"] is True and f["reference"] == "" and f["tick"] is False,
                    f"after the program changed: notice {f['notice']!r}, state {f['state']}, form open {f['form']}, reference {f['reference']!r}")
            require(face_lines(world, "video") == [] and served_ids(world, "video") == [] and world.saved() == [] and f["sections"]["result"] is False and "Download face estimates (CSV)" not in f["buttons"],
                    f"after the void: lines {len(face_lines(world, 'video'))}, served {served_ids(world, 'video')}, saved {world.saved()}")
            status, _, body_ = world.call("GET", f"api/rec/{rid}/export/face.csv")
            require(status in (409, 412) and b"export" not in body_ and VIDEO_NAME.encode() not in body_, f"the numbers file after the void: {status}")
            no_incidents(page)
            first = f"the program ran as a child of the real server (environment: {len(env)} names, none of GazeWake or Python); held at {answer['fraction']} and {answer['rows']} lines; {wording}"
        finally:
            page.close()
        # ---- a CHANGED FACE FILE voids a second confirmation of the same recording
        remove_programs()
        folder = install_program()
        (folder / "step_1").write_bytes(b"")                                      # (no wait for the second half this time)
        page = open_tab(world.url, ctx.edge, rid)
        try:
            confirm_program(page)
            tap(page, f"{P} button", "Start the program")
            wait_until(lambda: facts(page)["state"] == "done", "the second run of the program to end", 120, page=page)
            require(sorted(t["id"] for t in face_lines(world, "video")) == sorted(PROGRAM_IDS + [SHARE_ID]) and served_ids(world, "video") != [], "the second run put no lines into the session")
            with open(video, "ab") as handle:
                handle.write(b"\x00")
            tap(page, f"{P} button", "Look at the folder again")
            wait_until(lambda: facts(page)["notice"] is not None, "the tab to tell that the file changed", 30, page=page)
            f = facts(page)
            require(f["notice"] == face.SENTENCES["file_changed"] and f["state"] == "needs_confirmation", f"after the face file changed: {f['notice']!r} {f['state']}")
            require(face_lines(world, "video") == [] and served_ids(world, "video") == [] and world.saved() == [], f"after the void: {len(face_lines(world, 'video'))} lines, served {served_ids(world, 'video')}, saved {world.saved()}")
            status, _, _ = world.call("GET", f"api/rec/{rid}/export/face.csv")
            require(status in (409, 412), f"the numbers file after the face file changed: {status}")
            no_incidents(page)
        finally:
            page.close()
        return (f"{first}; stamp, {want['steps']} steps and every number equal the oracle's, lines restricted and UNTICKED in the signal list after a reload, the numbers file parses with the stamp and the note on every "
                f"row; a changed program file and then a changed face file each void the confirmation with the server's sentence on the page, and no line, no saved number, no download and no served number is left")
    finally:
        video.write_bytes(video_bytes())
        remove_programs()
        api_face.current().jobs.join(30)


def story_program_licence(ctx: Ctx):
    """A program whose description declares a research-only licence: it is listed with that class said to be declared by whoever set it up; Confirm stays off until the licence box AND the reference AND the first
    box are done; the licence statement is the server's; the stamp of the numbers says 'research-only, declared by whoever set it up'; the confirmation record holds the program's id and no path."""
    world, holder = ctx.fresh()
    rid = world.rids["video"]
    folder = install_program(name="Research-only program", folder_name="research program", licence_class="research-only")
    (folder / "step_1").write_bytes(b"")
    try:
        page = open_tab(world.url, ctx.edge, rid)
        try:
            names = program_names(page)
            require(len(names) == 1 and "research-only" in names[0] and "declared by whoever set it up" in names[0], f"the program in the list: {names}")
            tap(page, f"{P} button", "Set up face analysis for this recording")
            wait_until(lambda: facts(page)["form"], "the form to open", 10, page=page)
            tap_nth(page, f"{P} .fc-engine input", 0)
            tap(page, f"{P} .fc-reference")
            type_text(page, "F-77")
            tap(page, f"{P} .fc-tick-text")
            f = facts(page)
            require(f["buttons"]["Confirm"]["disabled"] is True, "Confirm is on although the licence box is not ticked")
            doc = world.status("video")
            statement = doc["confirmation"]["licence_statement"]
            texts = tab_texts(page, visible_only=True)
            require(statement and any(statement in t for t in texts), f"the licence statement of the server is not on the screen: {statement!r}")
            tap(page, f"{P} .fc-tick-licence")
            require(facts(page)["buttons"]["Confirm"]["disabled"] is False, "Confirm is still off after the licence box")
            tap(page, f"{P} button", "Confirm")
            wait_until(lambda: facts(page)["confirmed"], "the tab to say that the program is confirmed", 20, page=page)
            doc = world.status("video")
            record = json.dumps(doc["confirmation"])
            require(doc["confirmation"]["engine"] == doc["engines"][0]["id"] and doc["confirmation"]["given"] is True and doc["confirmation"]["reference"] == "F-77", f"the confirmation: {record[:300]}")
            require(not [w for w in (HOME, Path(HOME).name, "face_engines", "research program", "fake_face_engine", VIDEO_NAME, rid) if w in json.dumps(doc)] and not re.search(r"[A-Za-z]:[\\/]", json.dumps(doc)),
                    "the status holds a path, a folder name or an id")
            tap(page, f"{P} button", "Start the program")
            wait_until(lambda: facts(page)["state"] == "done", "the numbers of the program to be on the screen", 120, page=page)
            f = facts(page)
            require(f["resultFacts"][0] == RESEARCH_STAMP, f"the stamp on the screen: {f['resultFacts'][0]!r}")
            no_incidents(page)
            return "a research-only program: Confirm off until the licence box is ticked, the server's licence statement on the screen, the stamp says 'research-only, declared by whoever set it up', no path in the record"
        finally:
            page.close()
    finally:
        remove_programs()
        api_face.current().jobs.join(30)


def story_program_stop(ctx: Ctx):
    """'Stop reading' pressed with a real click while a program runs (it holds in its first half and has a grandchild process): the tab ends as stopped with the server's sentence, nothing is kept, no line is in the
    session, 'Start again' is offered; the program AND its grandchild are gone (the process ids polled on a condition, not slept on), and nothing is left in the scratch folder of the notes."""
    world, holder = ctx.fresh()
    rid = world.rids["video"]
    folder = install_program(extra=("--steps", "2", "--grandchild"))
    try:
        page = open_tab(world.url, ctx.edge, rid)
        try:
            confirm_program(page)
            tap(page, f"{P} button", "Start the program")
            report = read_report(folder)
            pids = [report["pid"], report["grandchild"]]
            require(all(isinstance(p, int) and p > 0 for p in pids) and not any(pid_gone(p) for p in pids), f"premise: the program and its grandchild run: {pids}")
            wait_until(lambda: facts(page)["state"] == "running" and "Stop reading" in facts(page)["buttons"], "the tab to say that the program runs", 30, page=page)
            tap(page, f"{P} button", "Stop reading")
            wait_until(lambda: facts(page)["state"] == "cancelled", "the program to end as stopped", 60, page=page)
            wait_until(lambda: all(pid_gone(p) for p in pids), "the program and its grandchild to be gone", 60)
            f = facts(page)
            require(f["stateText"] == face.STATE_TEXT["cancelled"] and f["sections"]["result"] is False and "Start again" in f["buttons"] and f["buttons"]["Start again"]["disabled"] is False,
                    f"after the stop: {f['stateText']!r} {sorted(f['buttons'])}")
            require(not f["active"].startswith(("BUTTON:Start", "BUTTON:Read", "BUTTON:Stop")), f"after Stop (pressed with the mouse) the focus is on {f['active']}, a control that repeats or undoes the action")
            require(face_lines(world, "video") == [] and served_ids(world, "video") == [] and not [n for n in world.saved() if re.fullmatch(r"face_.*_[0-9a-f]{8}\.json", n)],
                    f"a stopped program kept something: {world.saved()}")
            require(api_face.current().jobs.join(30), "the job did not end")
            require([p.name for p in (world.notes / "face_tmp").glob("*")] == [] if (world.notes / "face_tmp").exists() else True, "a scratch folder is left in the notes folder")
            no_incidents(page)
            return f"Stop with a real click: the program (pid {pids[0]}) and its grandchild (pid {pids[1]}) were gone (polled), ended as stopped with the server's sentence, nothing kept, 'Start again' offered"
        finally:
            page.close()
    finally:
        remove_programs()
        api_face.current().jobs.join(30)


STORIES.extend([("a PROGRAM on the real app: listed, Set up and Start with real clicks, the real runner as a child process (environment, folder, arguments), held at 50 %, the stamp, the numbers against an oracle, "
                 "the lines unticked after a reload, the numbers file, a changed program file voids the confirmation, then a changed face file", story_program),
                ("a research-only program: Confirm off until the licence box is ticked, the server's statement, the stamp says 'declared by whoever set it up'", story_program_licence),
                ("Stop with a real click while a program runs: the program and its grandchild are gone, nothing kept, a way forward", story_program_stop)])


# ---------------------------------------------------------------------------------------------------------------------------------
# colours
# ---------------------------------------------------------------------------------------------------------------------------------
COLOUR_PROBE = r"""(() => { const probe = (css, prop) => { const d = document.createElement('div'); d.style[prop] = css; document.body.appendChild(d); const v = getComputedStyle(d)[prop]; d.remove(); return v; };
  const root = document.querySelector('#an-panel-face'); const cs = (e) => getComputedStyle(e);
  const buttons = [...root.querySelectorAll('button')].filter((b) => !b.hidden && !b.closest('[hidden]'));
  const off = buttons.find((b) => b.textContent.trim() === 'Confirm'); const on = buttons.find((b) => b.textContent.trim() === 'Look at the folder again');
  const banner = cs(root.querySelector('.fc-banner')); const body = cs(document.querySelector('#analysis'));
  return { forced: matchMedia('(forced-colors: active)').matches, dark: matchMedia('(prefers-color-scheme: dark)').matches, bannerColor: banner.color, bannerBorder: banner.borderTopColor,
    bg: body.backgroundColor, color: body.color, offColor: cs(off).color, offBg: cs(off).backgroundColor, offBorderStyle: cs(off).borderTopStyle, onColor: cs(on).color, onBg: cs(on).backgroundColor,
    canvas: probe('Canvas', 'backgroundColor'), canvasText: probe('CanvasText', 'color'), grayText: probe('GrayText', 'color'), disabledInputBorder: cs(root.querySelector('.fc-reference')).borderTopStyle,
    cavBorder: cs(root.querySelector('.fc-cav')).borderTopColor }; })()"""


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
    """The tab with the form open (Confirm off) and with numbers on the screen in dark and in forced (Windows high-contrast) colours: text and background differ and the text can be read (the contrast of
    WCAG worked out here), a button that is off is dashed, forced colours use the system colours, and the eight points keep a visible border."""
    world, holder = ctx.fresh()
    page = open_tab(world.url, ctx.edge, world.rid, scheme=scheme, forced=forced)
    try:
        tap(page, f"{P} button", "Set up face analysis for this recording")
        wait_until(lambda: facts(page)["form"], "the form to open", 10, page=page)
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
            require(contrast(r["cavBorder"], r["bg"]) >= 1.5, f"the border of the eight points is nearly invisible: {r['cavBorder']} on {r['bg']}")
        require(r["offBorderStyle"] == "dashed", f"the Confirm that is off is {r['offBorderStyle']} (it should be dashed)")
        if forced:
            require(r["bg"] == r["canvas"] and r["color"] == r["canvasText"], f"forced colours: the drawer is not on Canvas or the text not in CanvasText: {r}")
            require(r["offColor"] == r["grayText"], f"forced colours: a button that is off is not in GrayText: {r['offColor']} against {r['grayText']}")
        if ctx.shots:
            page.screenshot(str(ctx.shots / f"face_form_{'forced' if forced else scheme}.png"))
        confirm_by_clicks(page)
        tap(page, f"{P} button", "Read the numbers")
        wait_until(lambda: facts(page)["state"] == "done", "the numbers to be on the screen", 120, page=page)
        after = page.evaluate(COLOUR_PROBE.replace("b.textContent.trim() === 'Confirm'", "b.textContent.trim() === 'Show them now (reloads this page)'").replace("'Look at the folder again'", "'Withdraw the confirmation and delete the saved numbers'"))
        require(after["color"] != after["bg"] and (forced or contrast(after["color"], after["bg"]) >= 4.5), f"the numbers cannot be read: {after['color']} on {after['bg']}")
        if ctx.shots:
            page.screenshot(str(ctx.shots / f"face_done_{'forced' if forced else scheme}.png"))
        wording = tab_wording(page, world.secrets(), f"colours {scheme}")
        no_incidents(page)
        return (f"{'forced colours' if forced else scheme + ' colours'}: text {r['color']} on {r['bg']} (contrast {contrast(r['color'], r['bg']):.1f}); the Confirm that is off is dashed; with numbers on the screen "
                f"{after['color']} on {after['bg']}; {wording}")
    finally:
        page.close()


STORIES.extend([("hostile words: the server's words as markup and a real program with markup for its name, version, licence and error line create no element, no handler and no request, and show only as text", story_hostile),
                ("progress, Stop and hidden: a held reading shows the bar and the lines worked out from the file, the progress is asked for only while the tab is shown, Stop says 'Stopping ...', the focus goes to the heading, nothing is kept", story_progress),
                ("a void: a replaced file is told plainly in the server's words, numbers, lines, saved files and download are gone, the form is open and empty, a new confirmation gives the numbers of the new file", story_void),
                ("the states without a usable file: no folder, two tables, a byte-identical copy of the scene video, a zip file, two recordings in one folder: the server's sentence, one button, nothing read or written", story_states),
                ("dark colours with the form and with numbers on the screen: readable (WCAG contrast worked out here), the Confirm that is off dashed", lambda ctx: story_colours(ctx, "dark", False)),
                ("forced colours (Windows high contrast) with the form and with numbers on the screen: the system colours, the Confirm that is off dashed and in GrayText", lambda ctx: story_colours(ctx, "light", True))])


# ---------------------------------------------------------------------------------------------------------------------------------
# other programs, started in a fresh interpreter: one without the switch, one with every optional feature on
# ---------------------------------------------------------------------------------------------------------------------------------
CHILD = r"""
import json, os, re, sys, threading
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
    return sorted(m for m in sys.modules if re.match(r"gazewake\.(api_)?face", m))
print(json.dumps({"url": srv.url, "features": sorted(routes.FEATURES), "rids": [e.rid for e in entries], "loaded": mods()}), flush=True)
sys.stdin.read()
print(json.dumps({"loaded": mods(), "threads": sorted(t.name for t in threading.enumerate() if "face" in t.name.lower()), "events": EVENTS}), flush=True)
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
        self.child = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(ROOT), str(self.notes), "1" if selftest else "0", json.dumps(watch),
                                       json.dumps([[str(z[0]), str(z[1])] if isinstance(z, tuple) else [str(z), None] for z in zips])],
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
    """A fresh program WITHOUT the switch, over a recording that has a folder called face_camera with a table next to its zip: no tab, no request for the tab's files or routes, a saved drawer on the Face tab
    opens another tab, every route and every file of the add-on answers 404 exactly like an address that never existed (also in other letter cases and with %-written letters), nothing of the add-on was
    imported, no thread started, the folder called face_camera neither listed nor opened (an audit hook), nothing written in the home folder (which does not exist yet) or next to the recording, and the
    console is quiet."""
    world = ctx.recordings()
    before = world.tree("main")
    stat_before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in world.face["main"].iterdir()}
    prog = Program(ctx, "the program without the switch", None, world.zips["main"], [world.face["main"]], selftest=False, home_exists=False)       # (a first run: the home folder does not exist yet)
    page = None
    try:
        info = prog.info
        require("face" not in info["features"], f"the program without the switch lists the features {info['features']}")
        require(info["loaded"] == [], f"the program without the switch imported {info['loaded']}")
        rid = info["rids"][0]
        status, never = prog.call("GET", f"api/rec/{rid}/never_existed")
        require(status == 404, f"premise: an address that never existed answers {status}")
        routes_off = (("GET", "", None), ("GET", "/progress", None), ("GET", "/../export/face.csv", None),
                      ("POST", "/confirm", b'{"version": 1, "mark": "000000000000", "engine": null, "reference": "Form 12", "licence_checked": false}'), ("POST", "/start", b"{}"),
                      ("POST", "/cancel", b"{}"), ("POST", "/attach", b"{}"), ("POST", "/revoke", b"{}"), ("POST", "/forget", b"{}"))
        for method, tail, body in routes_off:
            status, raw = prog.call(method, f"api/rec/{rid}/face{tail}", body)
            require(status == 404 and raw == never, f"without the switch {method} face{tail} answers {status} {raw[:80]!r} (an unknown address answers 404 {never[:80]!r})")
        status, raw = prog.call("GET", f"api/rec/{rid}/export/face.csv")
        require(status == 404 and raw == never, f"without the switch the numbers file answers {status}")
        # a browser on that program, with the drawer saved on the Face tab
        page = viewer(ctx.edge, prog.url, rid, prefs={"analysis": {"open": True, "tab": "face"}})
        page.wait_for("document.querySelectorAll('#analysis .an-tab').length > 0", 20)
        tabs = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
        require(tabs == ALWAYS, f"the tabs without the switch are {tabs}")
        selected = page.evaluate("(document.querySelector('#analysis .an-tab[aria-selected=true]') || {}).id")
        require(selected and selected != "an-tab-face", f"the drawer saved on the Face tab opened {selected!r}")
        require(page.evaluate("document.querySelector('#an-panel-face')") is None, "a panel of the Face tab is in the page")
        session = json.loads(prog.call("GET", f"api/rec/{rid}/session")[1])
        require("face" not in session["features"], f"the session lists {session['features']}")
        for tab in tabs:
            tap(page, f"#an-tab-{tab}")
            page.pump(0.3)
        urls = [rel_of(u) for u in requests_seen(page)]
        mine = [u for u in urls if re.search(r"face", u)]
        require(not mine, f"without the switch the page asked for {mine}")
        no_incidents(page)
        # the files of the add-on are not served either (also in other letter cases and with a %-written letter), and the program's own files are
        spellings = ("js/face.js", "css/face.css", "JS/FACE.JS", "js/Face.js", "css/FACE.css", "js/%66ace.js", "js/fa%63e.js", "css/%46ace.css", "js/face.js/", "js/./face.js", "js//face.js", "js/face.js%00", "js/face.js.")
        for name in spellings:
            status, raw = prog.call("GET", "static/" + name)
            require(status == 404, f"without the switch static/{name} answers {status}")
        require(prog.call("GET", "static/js/analysis.js")[0] == 200, "the program without the switch does not serve its own scripts")
        # nothing was made, changed or read
        require(not prog.home.exists(), f"the program without the switch made its home folder, which did not exist (it holds {os.listdir(prog.home) if prog.home.exists() else ''})")
        require(os.listdir(prog.notes) == [], f"the program without the switch made {os.listdir(prog.notes)} in its notes folder")
        require(world.tree("main") == before, "the program without the switch changed the folder of the recording")
        require({p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in world.face["main"].iterdir()} == stat_before, "the face file was touched")
    finally:
        if page is not None:
            page.close()
        prog.stop()
    require(prog.last.get("loaded") == [] and prog.last.get("threads") == [], f"after the requests the program without the switch had loaded {prog.last.get('loaded')} and runs the threads {prog.last.get('threads')}")
    require(prog.last.get("events") == [], f"the program without the switch listed or opened the folder called face_camera: {prog.last.get('events')[:3]}")
    require(prog.err.strip() == "", f"the program without the switch wrote to its console: {prog.err[:400]!r}")
    return (f"a fresh program without the switch (and a folder called face_camera with a table next to the recording) imported none of the add-on's modules, lists no 'face' feature, answers {len(routes_off) + 1} routes "
            f"exactly like an address that never existed (404), shows {len(ALWAYS)} tabs, falls back from a saved Face tab, requests nothing of the add-on, starts no thread, lists and opens nothing of the folder called "
            f"face_camera (audit hook), writes nothing (not even the home folder) and says nothing on its console; {len(spellings)} spellings of the tab's two files answer 404")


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
    require(body["sw"] <= body["cw"] + 1, f"{what}: the Face tab is {body['sw']} px wide in a body of {body['cw']} px")
    wide = page.evaluate(f"[...document.querySelectorAll('{P} *')].filter((e) => e.getBoundingClientRect().right > document.querySelector('#analysis').getBoundingClientRect().right + 1 && getComputedStyle(e).display !== 'none').length")
    require(wide == 0, f"{what}: {wide} elements of the Face tab stick out of the drawer")
    return f"{body['drawer']:.0f} px drawer, no sideways overflow"


def story_layout(ctx: Ctx):
    """A second program with EVERY optional feature on (stimulus, live, face, voice: eleven tabs) at 1093 x 614 at 125 %: number, order and labels of the tabs, the targets of selftest/layout.js on every tab,
    and on the Face tab in its fullest states (waiting for a confirmation with the form open, numbers on the screen with the eight points twice, the recording without a folder)."""
    world = ctx.recordings()
    db = ctx.tmp / "urban_heat.sqlite"                                   # a made-up database: the map has a route, so that the layout targets judge the map too
    synthetic.build_urban_heat_db(db, export=world.infos["main"])
    db_none = ctx.tmp / "urban_heat_none.sqlite"
    synthetic.build_urban_heat_db(db_none, export=world.infos["none"])
    prog = Program(ctx, "the program with every optional feature", EVERY_FEATURES, [(world.zips["main"][0], db), (world.zips["none"][0], db_none)], [], selftest=True)
    page = None
    try:
        require({"stimulus", "live", "face", "voice"} <= set(prog.info["features"]), f"the features of the program: {prog.info['features']}")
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
            if tab == "face":
                page.wait_for(TAB_READY, 30)
            rows = layout_rows(page)
            require(rows["drawer-tabs"]["got"].startswith(f"{len(EVERY_TAB)} tabs"), f"{tab}: {rows['drawer-tabs']['got']}")
            lines[tab] = rows["drawer-tabs"]["got"]
        notes = [f"{len(EVERY_TAB)} tabs {[t[0] for t in tabs]} ({lines['face']}), the layout targets met on every tab"]
        # ---- the Face tab waiting for a confirmation (the form open: the text, the eight points, the notes, the form)
        tap(page, "#an-tab-face")
        f = facts(page)
        require(f["state"] == "needs_confirmation", f"the Face tab is in the state {f['state']}")
        rows = layout_rows(page)
        notes.append(f"the set-up button ({rows['drawer-body']['got']} for the open tool)")
        tap(page, f"{P} button", "Set up face analysis for this recording")
        wait_until(lambda: facts(page)["form"], "the form to open", 10, page=page)
        rows = layout_rows(page)
        notes.append(f"the confirmation form ({body_fits(page, 'the form')}; {rows['drawer-body']['got']} for the open tool)")
        # ---- numbers on the screen (the eight points once more, the lines, the lines' note, the download message)
        confirm_by_clicks(page)
        rows = layout_rows(page)
        notes.append(f"confirmed ({body_fits(page, 'confirmed')})")
        tap(page, f"{P} button", "Read the numbers")
        wait_until(lambda: facts(page)["state"] == "done", "the numbers to be on the screen", 120, page=page)
        rows = layout_rows(page)
        notes.append(f"numbers on the screen ({body_fits(page, 'the numbers')}; {rows['drawer-body']['got']} for the open tool)")
        download(page, ctx.download_dir(), "face_estimates.csv")
        require("handed to your browser" in facts(page)["messages"]["download"], "premise: the download message is on the screen")
        layout_rows(page)
        notes.append(f"with the message of the download ({body_fits(page, 'the download message')})")
        tap(page, f"{P} button", "Delete face results and my confirmation")
        wait_until(lambda: facts(page)["buttons"].get("Yes, delete them") is not None, "the question before a deletion", 10, page=page)
        layout_rows(page)
        notes.append(f"with the question before a deletion ({body_fits(page, 'the question')})")
        notes.append(tab_wording(page, [*world.secrets(), *prog.info["rids"]], "layout"))
        # ---- the recording without a folder called face_camera (the shortest tab)
        page.close()
        page = viewer(ctx.edge, prog.url, rid_none, size=SIZE, scale=DPR, prefs={"analysis": {"open": True, "tab": "face"}})
        page.wait_for(TAB_READY, 30)
        require(facts(page)["state"] == "no_file", f"the recording without a folder: {facts(page)['state']}")
        layout_rows(page)
        notes.append("the recording without a folder called face_camera: the layout targets met")
        no_incidents(page)
        if ctx.shots:
            page.screenshot(str(ctx.shots / "face_layout.png"))
        return f"window {metrics}: " + "; ".join(notes)
    finally:
        if page is not None:
            page.close()
        prog.stop()


STORIES.extend([("SWITCHED OFF (a fresh program without the switch, with a folder called face_camera next to the recording): no tab, no request, 404 like an unknown address, nothing imported, started, listed, opened or written", story_off),
                ("the drawer with EVERY optional feature on (eleven tabs) at 1093 x 614 at 125 %: the layout targets on every tab and on the Face tab in its fullest states", story_layout)])


# ---------------------------------------------------------------------------------------------------------------------------------
# the end of the run: what the add-on left behind
# ---------------------------------------------------------------------------------------------------------------------------------
def story_nothing_left(ctx: Ctx):
    """After every story: the add-on wrote nothing outside the notes folder (the home folder is still empty, no recording's folder holds anything it did not hold at the start), no handle of a face file is
    open, no thread of the add-on is alive once its service is closed, and nothing was opened below a folder called face_camera but a face file."""
    world = ctx.recordings()
    require(os.listdir(HOME) == [], f"the add-on made {os.listdir(HOME)} in the home folder of the program")
    for kind in World.KINDS:
        require(world.tree(kind) == world.trees0[kind], f"the folder of the recording '{kind}' holds {world.tree(kind)}, it held {world.trees0[kind]}")
    api_face.close_all()
    holder = ctx.rig.holder
    require(holder is not None and holder.opened == holder.closed, f"a face file is still open: opened {holder and holder.opened}, closed {holder and holder.closed}")
    alive = [t.name for t in threading.enumerate() if "face" in t.name.lower()]
    require(alive == [], f"threads of the add-on are alive after its service was closed: {alive}")
    other_opens = [e for e in SEEN if e[0] == "open" and not re.search(r"\.(?:csv|mp4)$", e[1])]
    require(other_opens == [], f"the add-on opened a file that is no face file: {other_opens[:3]}")
    leftovers = [p.name for p in world.notes.rglob("*") if p.is_file() and ("face_tmp" in str(p).lower() or p.suffix == ".tmp")]
    require(leftovers == [], f"a scratch file is left in the notes folder: {leftovers}")
    return (f"the home folder is empty, {len(World.KINDS)} recording folders are as they were, no handle and no thread of the add-on is left, nothing but face files was opened below a folder called face_camera "
            f"({len(SEEN)} listings or openings in the whole run, every one by a look at a status or a job), no scratch file in the notes folder")


STORIES.append(("nothing is left behind: the home folder is empty, the folders of the recordings are as they were, no handle and no thread of the add-on is left", story_nothing_left))


def run_real(ctx: Ctx, report: Report):
    print(f"\n== the real program, {SIZE[0]} x {SIZE[1]} at {int(DPR * 100)} % ==", flush=True)
    for name, fn in STORIES:
        report.run("real: " + name, fn, ctx)


# ---------------------------------------------------------------------------------------------------------------------------------
# the end
# ---------------------------------------------------------------------------------------------------------------------------------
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
    tmp = Path(tempfile.mkdtemp(prefix="gazewake face selftest "))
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
                        print(f"  wording lint (tests/face_oracle.py): {len(texts)} texts, {len(problems)} problems")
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
        api_face.close_all()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(HOME, ignore_errors=True)
    print("\nALL PASSED" if ok else "\nSOMETHING FAILED")
    for line in FAILED:                                          # the tables above are long: the checks that failed are named again, last
        print(f"FAILED CHECK: {line}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
