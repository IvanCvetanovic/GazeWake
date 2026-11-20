"""Developer check of the presenter page's scheduler (browser self-test; everything is made up; no real recording, no real participant, no real screen).

    python -I -B -X utf8 tools/selftest_stimulus_core.py [--suite virtual|mutants|real|glue-mutants|all|full] [--only <part of a name>] [--clip "<folder>/clip90.mp4"]

--suite all (the default) = virtual + mutants + real, about two minutes; full = all + glue-mutants. --clip (or GAZEWAKE_TEST_CLIP) is a synthetic clip of
tools/make_synthetic_video.py with its .frames.json beside it, for the video item of the real suite; without one that item is left out.

What happens: a GazeWake server is started in self-test mode on a free port (loopback only, an empty library), and a headless Microsoft Edge (a throw-away profile,
stopped by its own process id; tools/cdp.py) opens the pages below.

  virtual   gazewake/web/selftest/stimulus_core.html: the scheduler of gazewake/web/stimulus/stimulus_core.js against a SCRIPTED frame source (no real frames): 60, 120 and
            other refresh rates, scripted gaps, a hidden window, a step of the PC clock, missed video frames, a changed refresh rate, keys and stop, the size of the log,
            the log keeper, the study checks and the plan. THE EXPECTED ANSWERS ARE NOT TAKEN FROM THE SCHEDULER: they are worked out by hand in the page, or by oracles
            made from the scripted time stamps, and the seeded shuffle is compared with a reference written HERE, in Python (a different language, no shared code), whose
            answers are handed to the page before it runs. This file also reads the page's plain-language texts through tests/contract.py (banned words, hedges),
            checks the colours of the timing-check pattern against the general-flash rule of WCAG 2.3.1 with its own luminance formula, and reads the scheduler's source
            for the globals it must not touch.
  mutants   (suites all and full) the proof that these checks can fail: a copy of gazewake/web is damaged in one place (the frame rounding, the removal test, a flag, a cap, the shuffle, ...)
            and the same page is run against it; every damage must turn at least one check red. A damage that is not noticed is a failure of this driver.
  real      the real presenter page (stimulus/present.html) in the real browser against a stand-in of the server's run store written here from the CONTRACT: stories with
            real clicks and key presses (the order and colours of a run on screenshots, a busy loop, a hidden window, a restart of GazeWake, a lost answer, Escape, the timing check
            behind its warning, bad studies, the size of the log, the narrow window, dark and high-contrast colours) and the wording lint over every sentence the page showed.
  glue-mutants  (suite full) the same proof for the presenter page: one damage in present.js each (a part cut while a stimulus is on, no question before leaving, a
            restart of GazeWake taken for a passing trouble, ...) and the one story that should notice it must go red.
  There is NO threshold on real timing anywhere: headless Edge composes in software, so the numbers of a real run are printed, not judged.

Exit code 0 = everything passed. The Edge lock of the workflow (one browser test at a time) is taken by whoever starts this file, not by the file.
"""
import argparse
import json
import os
import random
import re
import base64
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402
import contract  # noqa: E402
from gazewake import routes, server  # noqa: E402
from gazewake.routes import HttpError, Response  # noqa: E402

routes.feature("stimulus")                                  # this driver serves the presenter's own files from a server with no feature module: the static route hands them out only while the feature counts as on
REAL_WEB = server.WEB_DIR
if os.environ.get("GAZEWAKE_SELFTEST_WEB"):                 # a copy of gazewake/web with one damage in it: used to prove that these checks fail on a damaged copy
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

CORE_REL = "stimulus/stimulus_core.js"


class Report:
    def __init__(self, only: str = "", quiet: bool = False):
        self.rows: list[tuple[str, bool, str]] = []
        self.only = only.lower()
        self.quiet = quiet

    def wants(self, name: str) -> bool:
        return not self.only or self.only in name.lower()

    def add(self, name: str, ok: bool, detail: str = "", width: int = 200, quiet: bool = False) -> bool:
        self.rows.append((name, bool(ok), detail))
        detail = detail.replace("\n", " ")
        if not (quiet or self.quiet) or not ok:
            print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail[:width] if ok else detail[:900]}" if detail else ""), flush=True)
        return bool(ok)

    def note(self, text: str) -> None:
        if not self.quiet:
            print(f"        {text}", flush=True)

    @property
    def failed(self) -> list[tuple[str, bool, str]]:
        return [r for r in self.rows if not r[1]]


# ---------------------------------------------------------------------------------------------------------------------------------
# the references (written here, in Python, from the description in the header of stimulus_core.js; nothing is imported from the program)
# ---------------------------------------------------------------------------------------------------------------------------------
MASK = 0xFFFFFFFF


def mulberry32(seed: int):
    """The 32-bit generator by Tommy Ettinger, written with explicit masks (the JavaScript has Math.imul and >>> instead)."""
    a = seed & MASK

    def next_value() -> float:
        nonlocal a
        a = (a + 0x6D2B79F5) & MASK
        t = a
        t = ((t ^ (t >> 15)) * (t | 1)) & MASK
        t = (t ^ ((t + (((t ^ (t >> 7)) * (t | 61)) & MASK)) & MASK)) & MASK
        return ((t ^ (t >> 14)) & MASK) / 4294967296.0
    return next_value


def fisher_yates(n: int, next_value) -> list[int]:
    a = list(range(n))
    for i in range(n - 1, 0, -1):
        j = int(next_value() * (i + 1))
        a[i], a[j] = a[j], a[i]
    return a


def reference_order(study: dict) -> list[str]:
    items = study["items"]
    if study["order"] == "shuffle":
        return [items[i]["id"] for i in fisher_yates(len(items), mulberry32(study["seed"]))]
    if study["order"] == "blocks":
        nxt = mulberry32(study["seed"])
        groups: dict[str, list[dict]] = {}
        for it in items:
            groups.setdefault(it.get("group", ""), []).append(it)
        out: list[str] = []
        for block in groups.values():                          # dict keeps the order in which the groups first appear
            out += [block[i]["id"] for i in fisher_yates(len(block), nxt)]
        return out
    return [it["id"] for it in items]


def expected_for_page() -> dict:
    rnd = random.Random(2024)
    rng = []
    for seed in (0, 1, 42, 2024, 12345, 4294967295, 3405691582):
        g = mulberry32(seed)
        rng.append({"seed": seed, "values": [g() for _ in range(6)]})
    shuffles = []
    for n in (1, 2, 3, 5, 10, 40, 100):
        for seed in [0, 4294967295] + [rnd.randrange(0, 2 ** 32) for _ in range(3)]:
            shuffles.append({"n": n, "seed": seed, "order": fisher_yates(n, mulberry32(seed))})
    studies = []

    def item(i: int, group: str | None = None) -> dict:
        d = {"id": f"S{i:02d}", "kind": "colour", "colour": "#808080", "duration_ms": 200 + i}
        if group is not None:
            d["group"] = group
        return d
    for name, order, seed, groups in [("fixed", "fixed", 5, None), ("shuffle 7", "shuffle", 7, None), ("shuffle 123456", "shuffle", 123456, None),
                                      ("blocks A/B/C", "blocks", 99, ["A", "B", "A", "C", "B", "A", "C", "C", "B", "A"]),
                                      ("blocks with ungrouped", "blocks", 3, ["X", None, "X", None, "Y", "Y", "X"]),
                                      ("blocks one group", "blocks", 11, ["G"] * 8)]:
        n = len(groups) if groups else 12
        items = [item(i + 1, (groups[i] if groups else None)) for i in range(n)]
        study = {"version": 1, "title": name, "order": order, "seed": seed, "blank_ms": 300, "fixation_ms": 0, "flash": False, "items": items}
        studies.append({"name": name, "study": study, "ids": reference_order(study)})
    return {"rng": rng, "shuffles": shuffles, "studies": studies}


def linear(c: int) -> float:
    x = c / 255.0
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_colour: str) -> float:
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)


# ---------------------------------------------------------------------------------------------------------------------------------
# the server and the page
# ---------------------------------------------------------------------------------------------------------------------------------
def start_server(notes: Path):
    srv = server.GazeWakeServer([], selftest=True, annotations_dir=str(notes))
    srv.start_in_thread()
    return srv


def open_page(edge, url: str):
    page = edge.new_page("about:blank")
    page.navigate(url)
    return page


def browser_errors(page) -> list[str]:
    out = []
    for e in page.events:
        if e.get("method") == "Runtime.exceptionThrown":
            d = e["params"]["exceptionDetails"]
            out.append((d.get("exception", {}).get("description") or d.get("text") or "")[:300])
        elif e.get("method") == "Log.entryAdded" and e["params"]["entry"].get("level") == "error":
            out.append(e["params"]["entry"].get("text", "")[:300])
    return out


def run_core_page(edge, srv, expected: dict | None, timeout: float = 120.0) -> dict:
    page = open_page(edge, srv.url + "static/selftest/stimulus_core.html" + ("?wait=1" if expected is not None else ""))
    try:
        if expected is not None:
            page.evaluate("window.__expected = " + json.dumps(expected))
        page.wait_for("window.__done === true", timeout=timeout, every=0.25)
        result = page.evaluate("JSON.stringify(window.__result)")
        out = json.loads(result)
        out["browser_errors"] = browser_errors(page)
        return out
    finally:
        page.close()


def print_checks(result: dict, report: Report, prefix: str = "", show_pass: bool = True) -> None:
    for c in result["checks"]:
        if show_pass or not c["pass"]:
            report.add(prefix + c["id"] + "  " + c["name"], c["pass"], c.get("detail", ""), width=120, quiet=not show_pass)


# ---------------------------------------------------------------------------------------------------------------------------------
# the virtual suite
# ---------------------------------------------------------------------------------------------------------------------------------
FORBIDDEN_IN_CORE = ["window", "document", "performance", "Date", "requestAnimationFrame", "setTimeout", "setInterval", "fetch", "localStorage", "sessionStorage", "indexedDB",
                     "navigator", "XMLHttpRequest", "WebSocket", "eval", "innerHTML"]


def strip_js_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return "\n".join(re.sub(r"(?<![:\"'])//.*$", "", ln) for ln in src.splitlines())


def check_core_source(report: Report) -> None:
    src = (REAL_WEB / CORE_REL).read_text(encoding="utf-8")
    code = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', strip_js_comments(src))
    hits = [w for w in FORBIDDEN_IN_CORE if re.search(r"(?<![A-Za-z0-9_$.])" + w + r"(?![A-Za-z0-9_$])", code)]
    report.add("core source: reads no global of the page, needs no import (read here from the file, comments cut out)", not hits and not re.search(r"^\s*import\s", src, re.M), ", ".join(hits))
    report.add("core source: no localStorage, no network, no third-party name (jsPsych, PsychoJS, lab.js)", not re.search(r"jspsych|psychojs|lab\.js|labjs", src, re.I), "")
    for rel in ("stimulus/present.js", "stimulus/present.html", "css/stimulus_present.css"):
        if (REAL_WEB / rel).exists():
            text = (REAL_WEB / rel).read_text(encoding="utf-8")
            report.add(f"{rel}: no third-party name", not re.search(r"jspsych|psychojs|lab\.js|labjs", text, re.I), "")


def check_texts(result: dict, report: Report) -> None:
    texts = [t for t in result.get("texts", []) if isinstance(t, str)]
    problems = contract.check_banned_words(texts, where="presenter text") + contract.check_hedged(texts, where="presenter text")
    report.add(f"the wording of {len(texts)} plain-language sentences of the scheduler and the study checks passes the banned-word and hedge lint of tests/contract.py", not problems and len(texts) > 15,
               "; ".join(problems[:3]) or f"{len(texts)} texts")


def check_pattern(result: dict, report: Report) -> None:
    tc = result["timing_check"]
    lum = [relative_luminance(c) for c in tc["colours"]]
    d = abs(lum[0] - lum[1])
    changes_per_second = 1000.0 / tc["hold_ms"]
    flashes_per_second = changes_per_second / 2                   # a flash is a pair of opposing changes
    report.add("timing-check pattern: the two greys differ by less than 10 % of the maximum relative luminance (the general-flash rule of WCAG 2.3.1: 10 % or more with the darker "
               "image below 0.80), and the pair of changes comes at most 3 times a second", d < 0.10 and flashes_per_second <= 3.0 and max(lum) < 0.80,
               f"luminance {lum[0]:.4f} and {lum[1]:.4f}, difference {d:.4f}; {changes_per_second:.1f} changes per second = {flashes_per_second:.1f} flashes per second")
    # the control: this check must be able to fail (black and white are far apart)
    report.add("timing-check pattern: the same rule refuses black and white", abs(relative_luminance("#000000") - relative_luminance("#ffffff")) >= 0.10, "")


def run_virtual(edge, srv, report: Report) -> dict:
    print("virtual suite: the scheduler against a scripted frame source", flush=True)
    check_core_source(report)
    expected = expected_for_page()
    result = run_core_page(edge, srv, expected)
    for e in result.get("browser_errors", []):
        report.add("browser error: " + e, False)
    for e in result.get("errors", []):
        report.add("page error: " + e, False)
    report.add("the expected answers of the seeded shuffle reached the page (computed in Python)", result.get("expected_given") is True, "")
    print_checks(result, report)
    for k, v in result.get("measurements", {}).items():
        report.note(f"measured {k}: {v}")
    check_texts(result, report)
    check_pattern(result, report)
    report.add("the page finished and every one of its checks ran", result.get("done") and len(result["checks"]) >= 80, f"{len(result['checks'])} checks")
    return result


# ---------------------------------------------------------------------------------------------------------------------------------
# the mutants: one damage each; every damage must turn at least one check red
# ---------------------------------------------------------------------------------------------------------------------------------
MUTANTS = [
    ("frame rounding: round -> floor", "const raw = Math.round(ms / refresh);", "const raw = Math.floor(ms / refresh);"),
    ("removal threshold: without the half refresh interval", "cur.deadline = ts + cur.planned * refresh - refresh / 2;", "cur.deadline = ts + cur.planned * refresh;"),
    ("removal test: >= becomes >", "else due = ts >= cur.deadline;", "else due = ts > cur.deadline;"),
    ("gap factor 1.5 -> 3", "gapFactor: 1.5,", "gapFactor: 3,"),
    ("no frame_count_differs flag", 'c.flags.add("frame_count_differs");', "void 0;"),
    ("clock step limit 5 ms -> 50 ms", "clockStepMs: 5,", "clockStepMs: 50,"),
    ("video: a jump of up to 5 frames is not missed", "meta.presented_frames - v.lastPresented > 1", "meta.presented_frames - v.lastPresented > 5"),
    ("refresh estimate: the mean of ALL gaps, late callbacks included", "const near = gaps.filter((g) => Math.abs(g - m) <= REFRESH_INLIER * m);", "const near = gaps.slice();"),
    ("refresh estimate: the median alone (the steps of the browser clock bias it)", "  return near.reduce((a, b) => a + b, 0) / near.length;\n", "  return m;\n"),
    ("pause: a second hide while paused forgets the first", '} else if (phase !== "paused") { hiddenAt = null; visibleAt = null; }', "} else { hiddenAt = null; visibleAt = null; }"),
    ("a video that cannot be played does not end a step that waits for its end", '    if (cur.step.mode === "end") cur.endSignal = true;\n  }\n\n  function newVideoState', "  }\n\n  function newVideoState"),
    ("the size at the start leaves out the header of the log", "  bytes += headerBytes(study, plan);", "  bytes += 0;"),
    ("a gap of exactly 1.5 refresh intervals is flagged", "if (refresh !== null && gap > T.gapFactor * refresh) {", "if (refresh !== null && gap >= T.gapFactor * refresh) {"),
    ("clock step: exactly 5 ms is a step", "if (Math.abs(d) > T.clockStepMs) step = d;", "if (Math.abs(d) >= T.clockStepMs) step = d;"),
    ("the 95th percentile of the run summary is the maximum", "p95: r3(quantile(v, 0.95))", "p95: r3(quantile(v, 1.9))"),
    ("a window whose three-quarter point is far from its median counts as settled", " && Math.abs(quantile(recent, 0.75) - med) / med <= T.refreshChange;", ";"),
    ("a window whose quarter point is far from its median counts as settled", "const settled = Math.abs(quantile(recent, 0.25) - med) / med <= T.refreshChange && ", "const settled = "),
    ("a blank of exactly 150 ms offers no chance to save", "step.ms >= T.checkpointMinBlankMs && hooks.onBlank", "step.ms > T.checkpointMinBlankMs && hooks.onBlank"),
    ("shuffle: j from i instead of i + 1", "const j = Math.floor(next() * (i + 1));", "const j = Math.floor(next() * i);"),
    ("pause: the stimulus does not get its time back", "if (cur) { cur.deadline += pausedMs;", "if (cur) { cur.deadline += 0;"),
    ("a chance to save is also offered while a stimulus is on", 'if (step.kind === "blank" && step.ms >= T.checkpointMinBlankMs && hooks.onBlank)', "if (step.ms >= T.checkpointMinBlankMs && hooks.onBlank)"),
    ("wouldLoseWork: 60000 exactly does not warn", "u >= keepalive", "u > keepalive"),
    ("paused callbacks are counted as frames", "if (phase === \"paused\" && cur) cur.pausedFrames++;", "void 0;"),
    ("no cap on gap records", "if (counts.gapEvents < T.maxGapEvents) {", "if (true) {"),
    ("after a pause the first gap is not skipped", "      skipGap = true;\n      phase = \"run\";", "      skipGap = false;\n      phase = \"run\";"),
    ("the PC clock reading is written in microseconds, not nanoseconds", "(BigInt(Math.round(wallMs)) * 1000000n).toString()", "(BigInt(Math.round(wallMs)) * 1000n).toString()"),
    ("a flagged blank is not written as an exception", "    } else if (flags.length) {\n      if (counts.blankEvents < T.maxBlankEvents) {", "    } else if (false) {\n      if (counts.blankEvents < T.maxBlankEvents) {"),
    ("short_one_frame is never set", "return { frames: Math.max(1, raw), short: raw < 1 };", "return { frames: Math.max(1, raw), short: false };"),
    ("no cap on video records per video", "if (v.logged < T.maxVideoEventsPerItem && counts.videoEvents < T.maxVideoEventsPerRun) {", "if (true) {"),
    ("a hidden window during the warm-up is not forgotten", 'if (phase === "warmup") { warmGaps = []; lastTs = null; }', 'if (phase === "warmup") { }'),
    ("changed refresh needs 60 % instead of 10 %", "refreshChange: 0.10,", "refreshChange: 0.60,"),
    ("the worst-case size leaves out the stimulus records", "bytes += utf8Length(worstOn(s.id, s.item.kind)) + utf8Length(worstOff(s.id, s.item.kind)) + 2; }", "bytes += 0; }"),
    ("the byte length of a text counts characters", "export function utf8Length(text) {", "export function utf8Length(text) {\n  if (text) return text.length;"),
    ("a key press is accepted when nothing waits for it", 'if (phase !== "run" || !cur || cur.step.mode !== "key") return false;', 'if (phase !== "run" || !cur) return false;'),
    ("the record of the next stimulus is written before the record of the one that ended", "if (pendingOff) held.push(on); else emit(on);", "emit(on);"),
    ("the part is cut without a limit", "if (batch.length && size + x.b > maxPart) {", "if (false) {"),
]


def run_mutants(edge, report: Report, only: str = "") -> None:
    print("mutants: the same page against copies of the program with one damage each (each must be noticed)", flush=True)
    base = Path(tempfile.mkdtemp(prefix="gazewake_mut_"))
    notes = Path(tempfile.mkdtemp(prefix="gazewake_notes_"))
    expected = expected_for_page()
    try:
        # the clean copy first: the same copy mechanism must give all green, else a red mutant proves nothing
        for name, old, new in [("(no damage: the copy itself)", None, None)] + MUTANTS:
            if only and only.lower() not in name.lower():
                continue
            work = base / "web"
            shutil.rmtree(work, ignore_errors=True)
            shutil.copytree(REAL_WEB, work)
            if old is not None:
                p = work / CORE_REL
                src = p.read_text(encoding="utf-8")
                n = src.count(old)
                if n != 1:
                    report.add(f"mutant '{name}': the text to damage was found {n} times (must be once)", False)
                    continue
                p.write_text(src.replace(old, new), encoding="utf-8")
            server.WEB_DIR = work
            srv = start_server(notes)
            try:
                try:
                    result = run_core_page(edge, srv, expected, timeout=90)
                except Exception as e:                           # noqa: BLE001 - a damaged page that does not run at all is noticed too
                    result = {"checks": [], "errors": [f"{type(e).__name__}: {str(e)[:120]}"], "browser_errors": []}
            finally:
                srv.shutdown()
                srv.server_close()
                server.WEB_DIR = REAL_WEB
            red = [c["id"] for c in result["checks"] if not c["pass"]] + ["error"] * len(result.get("errors", []) + result.get("browser_errors", []))
            if old is None:
                report.add("the unchanged copy passes every check (the control of the mutants)", not red and len(result["checks"]) >= 80, f"{len(result['checks'])} checks, red: {red[:6]}")
            else:
                report.add(f"mutant '{name}' is noticed", bool(red), "red: " + ", ".join(red[:8]) if red else "NOT NOTICED: every check still passes")
    finally:
        server.WEB_DIR = REAL_WEB
        shutil.rmtree(base, ignore_errors=True)
        shutil.rmtree(notes, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------------------------
# the real presenter page in the real browser, against a stand-in of the server's run store (written here from the CONTRACT, not from the real store)
# ---------------------------------------------------------------------------------------------------------------------------------
RID16 = "[0-9a-f]{16}"
PNG_MAGIC = bytes([137, 80, 78, 71, 13, 10, 26, 10])


class FakeStore:
    """The run store as the CONTRACT describes it: POST api/stimulus/runs, PUT .../parts/<n> (a repeat with the same content is accepted, different content is a 409),
    POST .../finish, GET the list, the run, log.csv, signal.csv. `mode` makes it misbehave: "stale" answers 404 to everything (as after GazeWake was restarted)."""

    def __init__(self, clip: bytes | None):
        self.lock = threading.Lock()
        self.runs: dict[str, dict] = {}
        self.order: list[str] = []
        self.mode = "ok"
        self.part_limit = 60
        self.fail_parts = 0                        # the next N part requests are stored, then answered with a plain 500 (the page must send the same part again)
        self.duplicates = 0
        self.conflicts = 0
        self.requests: list[dict] = []
        self.clip = clip

    def note(self, method: str, what: str) -> None:
        self.requests.append({"method": method, "what": what, "t_ns": time.time_ns()})

    def last(self) -> dict | None:
        return self.runs[self.order[-1]] if self.order else None

    @staticmethod
    def events_of(run: dict) -> list[dict]:
        return [e for n in sorted(run["parts"]) for e in run["parts"][n]["events"]]


def install_routes(store: FakeStore):
    restore = routes.checkpoint()

    def refuse_if_stale():
        if store.mode == "stale":
            raise HttpError(404)

    @routes.route("POST", r"api/stimulus/runs")
    def create(req):
        body = req.json()
        store.note("POST", "runs")
        refuse_if_stale()
        if not isinstance(body, dict) or not isinstance(body.get("study"), dict) or not isinstance(body.get("display"), dict):
            raise HttpError(400, "The run was not understood.", fields={"code": "bad_run"})
        rid = os.urandom(8).hex()
        with store.lock:
            store.runs[rid] = {"header": body, "parts": {}, "texts": {}, "finish": None, "created_ns": time.time_ns(), "arrivals": []}
            store.order.append(rid)
        return Response.json({"run_id": rid, "part_limit": store.part_limit, "budget": {"max_bytes": 1000000}})

    @routes.route("PUT", r"api/stimulus/runs/(?P<run>" + RID16 + r")/parts/(?P<n>[0-9]{1,5})")
    def part(req):
        body = req.json()
        store.note("PUT", "part")
        refuse_if_stale()
        run = store.runs.get(req.params["run"])
        n = int(req.params["n"])
        if run is None:
            raise HttpError(400, "That run is not known.", fields={"code": "unknown_run"})
        if not isinstance(body, dict) or body.get("n") != n or not isinstance(body.get("events"), list):
            raise HttpError(400, "The part was not understood.", fields={"code": "bad_part"})
        canon = json.dumps(body, sort_keys=True, separators=(",", ":"))
        with store.lock:
            if n in run["texts"]:
                if run["texts"][n] != canon:
                    store.conflicts += 1
                    raise HttpError(409, "A different version of this part is already stored.", fields={"code": "part_differs"})
                store.duplicates += 1
            else:
                run["texts"][n] = canon
                run["parts"][n] = body
                run["arrivals"].append((n, time.time_ns()))
            fail = store.fail_parts > 0
            if fail:
                store.fail_parts -= 1
        if fail:
            raise HttpError(500, "GazeWake could not save this part just now.")
        return Response.json({"n": n, "bytes": len(canon)})

    @routes.route("POST", r"api/stimulus/runs/(?P<run>" + RID16 + r")/finish")
    def finish(req):
        body = req.json()
        store.note("POST", "finish")
        refuse_if_stale()
        run = store.runs.get(req.params["run"])
        if run is None or not isinstance(body, dict) or not isinstance(body.get("summary"), dict):
            raise HttpError(400, "The end of the run was not understood.", fields={"code": "bad_finish"})
        if body.get("parts") != len(run["parts"]) or sorted(run["parts"]) != list(range(len(run["parts"]))):
            raise HttpError(409, "Some parts of the log are missing.", fields={"code": "parts_missing"})
        run["finish"] = body
        return Response.json({"ok": True})

    @routes.route("GET", r"api/stimulus/runs")
    def listing(req):
        store.note("GET", "list")
        refuse_if_stale()
        return Response.json([{"run_id": rid, "parts": len(store.runs[rid]["parts"])} for rid in store.order])

    @routes.route("GET", r"api/stimulus/runs/(?P<run>" + RID16 + r")/(?P<what>log|signal)\.csv")
    def csv(req):
        refuse_if_stale()
        return Response.csv("id,value\r\n", req.params["what"] + ".csv")

    @routes.route("GET", r"api/stimulus/_clip")
    def clip(req):
        if store.clip is None:
            raise HttpError(400, "No clip.")
        return Response.bytes(store.clip, "video/mp4")

    return restore


def read_png(path: str):
    """(width, height, bytes per pixel, rows) of an 8-bit PNG of colour type 0, 2, 4 or 6, not interlaced, with the five filters undone (zlib is the only help)."""
    data = Path(path).read_bytes()
    if data[:8] != PNG_MAGIC:
        raise ValueError("not a PNG file")
    pos, idat = 8, b""
    w = h = ctype = depth = None
    while pos < len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            w, h, depth, ctype = int.from_bytes(body[0:4], "big"), int.from_bytes(body[4:8], "big"), body[8], body[9]
            if body[12] != 0 or depth != 8 or ctype not in (0, 2, 4, 6):
                raise ValueError(f"unsupported PNG (depth {depth}, type {ctype}, interlace {body[12]})")
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
    raw = zlib.decompress(idat)
    stride = w * bpp
    rows, prev, p = [], bytearray(stride), 0
    for _ in range(h):
        f = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                line[i] = (line[i] + (((line[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif f != 0:
            raise ValueError("bad PNG filter")
        rows.append(line)
        prev = line
    return w, h, bpp, rows


def pixel(png, x: int, y: int) -> tuple[int, int, int]:
    w, h, bpp, rows = png
    off = x * bpp
    r = rows[y]
    return (r[off], r[off + 1], r[off + 2]) if bpp >= 3 else (r[off],) * 3


def close_to(rgb, want, tol=6) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(rgb, want))


# ---- driving the page
class Ctx:
    def __init__(self, edge, srv, store, report, tmp: Path, clip_fps: float | None):
        self.edge, self.srv, self.store, self.report, self.tmp, self.clip_fps = edge, srv, store, report, tmp, clip_fps
        self.texts: list[str] = []
        self.n_shot = 0

    def presenter(self, size=(320, 240), scheme=None):
        page = self.edge.new_page("about:blank")
        page.set_viewport(*size)
        if scheme:
            page.emulate(scheme)
        page.navigate(self.srv.url + "static/stimulus/present.html")
        page.wait_for("document.body.dataset.state === 'setup' && document.querySelectorAll('#pr-items tr').length > 0", 20)
        return page

    def harvest(self, page) -> None:
        """Every sentence the page shows at this moment (the lint at the end reads them all)."""
        texts = page.evaluate("""JSON.stringify([...['pr-status', 'pr-problems', 'pr-ready', 'pr-result-text', 'pr-saved', 'pr-confirm-text', 'pr-tc-result'].map((i) => document.getElementById(i).textContent),
            ...[...document.querySelectorAll('main p, main summary, main h1, main h2, main h3, main button, main li')].map((e) => e.textContent),
            ...[...document.querySelectorAll('main label')].map((l) => [...l.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(''))])""")
        for t in json.loads(texts):
            t = " ".join(t.split())
            if t and t not in self.texts:
                self.texts.append(t)

    def shot(self, page) -> tuple:
        self.n_shot += 1
        path = str(self.tmp / f"shot{self.n_shot}.png")
        page.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))", await_promise=True)
        time.sleep(0.15)
        page.screenshot(path)
        return read_png(path)


def frames(page, n: int) -> None:
    """Waits for n frame callbacks of the page (not for a time: a loaded PC has fewer of them in the same time)."""
    page.evaluate("new Promise((r) => { let n = %d; const f = () => (--n > 0 ? requestAnimationFrame(f) : r()); requestAnimationFrame(f); })" % n, await_promise=True)


def paste_study(page, study: dict) -> str:
    page.evaluate("document.querySelector('.pr-details').open = true; document.getElementById('pr-paste').value = " + json.dumps(json.dumps(study)))
    page.click("#pr-usepaste")
    page.wait_for("document.getElementById('pr-status').textContent.includes('was loaded') || document.getElementById('pr-status').dataset.kind === 'error'", 8)
    return page.evaluate("document.getElementById('pr-status').textContent")


ADD_FILES_JS = """(async (withClip) => {
  const make = (name, colour) => new Promise((res) => { const c = document.createElement('canvas'); c.width = 64; c.height = 64; const g = c.getContext('2d'); g.fillStyle = colour; g.fillRect(0, 0, 64, 64);
    c.toBlob((b) => res(new File([b], name, { type: 'image/png' })), 'image/png'); });
  const files = [await make('blue.png', '#0000ff')];
  if (withClip) { const r = await fetch('../../api/stimulus/_clip'); files.push(new File([await r.blob()], 'clip.mp4', { type: 'video/mp4' })); }
  const dt = new DataTransfer();
  for (const f of files) dt.items.add(f);
  const input = document.getElementById('pr-files');
  input.files = dt.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
  return files.length;
})(%s)"""


ADD_BROKEN_JS = """(() => {
  const dt = new DataTransfer();
  dt.items.add(new File([new Uint8Array(4096).fill(7)], 'broken.mp4', { type: 'video/mp4' }));       // called .mp4, but no video: the browser cannot play it
  const input = document.getElementById('pr-files');
  input.files = dt.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
  return 1;
})()"""


def add_files(page, with_clip: bool) -> None:
    page.evaluate(ADD_FILES_JS % ("true" if with_clip else "false"), await_promise=True)
    page.wait_for("document.querySelectorAll('#pr-filelist li').length >= " + ("2" if with_clip else "1"), 8)


def colour_item(i: str, colour: str, ms: int | None = None, until: str | None = None) -> dict:
    d = {"id": i, "kind": "colour", "colour": colour}
    if ms is not None:
        d["duration_ms"] = ms
    if until:
        d["until"] = until
    return d


def study_of(items: list[dict], **extra) -> dict:
    return {"version": 1, "title": "check", "order": "fixed", "seed": 1, "blank_ms": 300, "fixation_ms": 0, "flash": True, "items": items, **extra}


def start_and_wait(page, timeout: float = 25) -> None:
    page.click("#pr-start")
    page.wait_for("document.body.dataset.state === 'running' || !document.getElementById('pr-confirm').hidden", timeout)


def wait_step(page, step_id: str, timeout: float = 60) -> None:
    page.wait_for(f"document.getElementById('stage').dataset.step === {json.dumps(step_id)}", timeout, every=0.05)


def wait_finished(page, timeout: float = 150) -> None:
    page.wait_for("document.body.dataset.state === 'setup' && !document.getElementById('pr-result').hidden", timeout)
    page.wait_for("!/being saved|Trying/.test(document.getElementById('pr-saved').textContent)", 40)


def console_problems(page, allow_404: bool = False) -> list[str]:
    out = browser_errors(page)
    return [e for e in out if not (allow_404 and ("404" in e or "Failed to load resource" in e))]


def logged(run: dict) -> list[dict]:
    return FakeStore.events_of(run)


def download_copy(page, folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob("*"):
        f.unlink()
    page.allow_downloads(str(folder))
    page.click("#pr-copy")
    end = time.time() + 15
    while time.time() < end:
        files = [f for f in folder.glob("*.json")]
        if files and not list(folder.glob("*.crdownload")):
            time.sleep(0.2)
            return json.loads(files[0].read_text(encoding="utf-8"))
        time.sleep(0.2)
    raise RuntimeError("no copy of the log was downloaded")


def ids_of(events: list[dict], kind: str) -> list[str]:
    return [e["id"] for e in events if e["type"] == kind]


# ---- the stories
def story_content(c: Ctx, clip_present: bool) -> None:
    r = c.report
    print("story: the order and the content of a run (colours checked on screenshots)", flush=True)
    page = c.presenter()
    items = [colour_item("K1", "#ff0000", until="key"), colour_item("K2", "#00ff00", until="key"), {"id": "K3", "kind": "text", "text": "Hello", "until": "key"},
             {"id": "K4", "kind": "image", "file": "blue.png", "until": "key"}, colour_item("T1", "#0000ff", 300), colour_item("T2", "#ffff00", 300), colour_item("T3", "#00ffff", 300)]
    if clip_present:
        items.append({"id": "V1", "kind": "video", "file": "clip.mp4", "duration_ms": 1200})
    items.append(colour_item("K5", "#808080", until="key"))
    study = study_of(items, title="content")
    msg = paste_study(page, study)
    r.add("a pasted study is loaded", "was loaded" in msg, msg)
    add_files(page, clip_present)
    page.wait_for("document.getElementById('pr-problems').textContent === ''", 5)
    r.add("the start button is enabled for a good study with its files", page.evaluate("!document.getElementById('pr-start').disabled"), "")
    c.harvest(page)
    start_and_wait(page)
    r.add("starting leaves the settings page and shows the stage", page.evaluate("document.body.dataset.state") == "running", "")
    want = {"K1": (255, 0, 0), "K2": (0, 255, 0), "K4": (0, 0, 255), "K5": (128, 128, 128)}
    seen_ok = {}
    for step in ("K1", "K2", "K3", "K4", "K5"):
        wait_step(page, step)
        for attempt in range(8):
            png = c.shot(page)
            w, h = png[0], png[1]
            centre = pixel(png, w // 2, h // 2)
            corner = pixel(png, 3, 3)
            if step in ("K1", "K2", "K5"):
                seen_ok[step] = close_to(centre, want[step]) and close_to(corner, want[step])
            elif step == "K3":
                bright = sum(1 for y in range(0, h, 2) for x in range(0, w, 2) if pixel(png, x, y)[0] > 180)
                seen_ok[step] = close_to(corner, (16, 16, 16)) and bright >= 30
            elif step == "K4":
                seen_ok[step] = close_to(centre, want[step]) and close_to(corner, (16, 16, 16))
            if seen_ok[step]:
                break
        r.add(f"screenshot at {step}: the colours are those of the item", seen_ok[step], f"centre {centre}, corner {corner} (after {attempt + 1} screenshots)")
        page.key(" ")
    wait_finished(page)
    c.harvest(page)
    rec = c.store.last()
    ev = logged(rec)
    expected_ids = ["FLASH_START"] + [i["id"] for i in items] + ["FLASH_END"]
    r.add("the log: the items were shown in the order of the plan (the flash first and last)", ids_of(ev, "on") == expected_ids and ids_of(ev, "off") == expected_ids, f"{ids_of(ev, 'on')}")
    seq = [e["type"] for e in ev if e["type"] in ("on", "off")]
    r.add("the log: on and off records alternate in the order of events", seq == ["on", "off"] * len(expected_ids), "")
    offs = [e for e in ev if e["type"] == "off"]
    ons = [e for e in ev if e["type"] == "on"]
    raf = [x for pair in zip(ons, offs) for x in (pair[0]["raf_perf_ms"], pair[1]["raf_perf_ms"])]
    frames = [x for pair in zip(ons, offs) for x in (pair[0]["frame_no"], pair[1]["frame_no"])]
    r.add("the log: the callback time stamps (_perf_ms) and the frame numbers rise from record to record", all(b > a for a, b in zip(raf, raf[1:])) and all(b >= a for a, b in zip(frames, frames[1:])) and raf[0] > 0, "")
    dev = [o for o in offs if o["action"] != "stopped" and o["planned_frames"] is not None and o["planned_frames"] != o["actual_frames"]]
    r.add("deviation implies flag: every item whose counted frames differ from the plan carries a flag", all(o["flags"] for o in dev), f"{len(dev)} deviating of {len(offs)}: {[(o['id'], o['planned_frames'], o['actual_frames'], o['flags']) for o in dev][:4]}")
    refresh = next(e for e in ev if e["type"] == "refresh")["interval_ms"]
    timed = {o["id"]: o for o in offs if o["id"] in ("T1", "T2", "T3")}
    r.add("a 300 ms item is planned as max(1, round(300 / the measured interval)) frames", all(o["planned_frames"] == max(1, round(300 / refresh)) for o in timed.values()) and len(timed) == 3,
          f"interval {refresh} ms, planned {[o['planned_frames'] for o in timed.values()]}, counted {[o['actual_frames'] for o in timed.values()]}")
    names = set()

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                names.add(k)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(ev)
    values = [v for e in ev for v in e.values() if isinstance(v, str)]
    r.add("the key items were ended by the key (action advance, its time written); the log names the action, never the key (no field called key or code, no value Space or Enter)",
          all(o["action"] == "advance" and "action_perf_ms" in o for o in offs if o["id"].startswith("K")) and not ({"key", "code", "keyCode", "which"} & names)
          and not ({"Space", "Enter", " ", "Escape"} & set(values)), "")
    hdr = rec["header"]
    d = hdr["display"]
    r.add("the display facts are in the log: refresh interval, window size, devicePixelRatio, fullscreen, browser", d["refresh_interval_ms"] > 0 and d["window_width_px"] > 0 and d["window_height_px"] > 0 and d["device_pixel_ratio"] > 0
          and isinstance(d["fullscreen"], bool) and isinstance(d["browser"], str) and d["browser"] != "" and d["refresh_estimate_callbacks"] == 60, json.dumps(d))
    r.add("the header carries the study (names only), the wording and the realised order", hdr["wording"] == "callbacks logged, gaps flagged" and [i["id"] for i in hdr["study"]["items"]] == [i["id"] for i in items] and hdr["plan"]["order_ids"] == [i["id"] for i in items], "")
    r.add("field names: no t_ms / t0_ms / t1_ms; every _wall_ns is a 19-digit decimal string; every time stamp is named _perf_ms", not ({"t_ms", "t0_ms", "t1_ms"} & names)
          and all(re.fullmatch(r"\d{19}", e[k]) for e in ev for k in e if k.endswith("_wall_ns")) and all(isinstance(e[k], (int, float)) for e in ev for k in e if k.endswith("_perf_ms") and e[k] is not None), "")
    end = [e for e in ev if e["type"] == "end"]
    r.add("the log ends with one end record, outcome complete", len(end) == 1 and end[0]["outcome"] == "complete" and end[0]["summary"]["callbacks"] > 100, "")
    r.add("parts: numbered from 0 without a hole, and the end of the run was reported with the number of parts and records", sorted(rec["parts"]) == list(range(len(rec["parts"]))) and rec["finish"] is not None
          and rec["finish"]["parts"] == len(rec["parts"]) and rec["finish"]["events"] == len(ev) and rec["finish"]["summary"]["display"]["browser"], f"{len(rec['parts'])} parts, {len(ev)} records")
    if clip_present:
        v1 = next(o for o in offs if o["id"] == "V1")
        v = v1.get("video")
        side = json.loads((c.clip_path.with_suffix(".frames.json")).read_text(encoding="utf-8"))
        period = 1.0 / float(side.get("fps", 30))
        if v and v["callbacks"] > 0:
            r.add("video: the media time of the first frame call-back is not negative and the presented-frames count only rises (ORDER only: how soon the first callback comes depends on how fast this browser starts the video, so no threshold on it)",
                  v["first_media_time_s"] is not None and v["first_media_time_s"] >= 0 and v["last_presented_frames"] >= v["first_presented_frames"] and v["missed_total"] >= 0, json.dumps(v))
            r.note(f"video: {v['callbacks']} frame callbacks, media time {v['first_media_time_s']} to {v['last_media_time_s']} s (the first one {v['first_media_time_s'] / period:.2f} frame periods into the clip), "
                   f"presented frames {v['first_presented_frames']} to {v['last_presented_frames']}, missed {v['missed_total']}, flags {v1['flags']} (printed, not judged)")
        else:
            r.add("video: the item was logged (this browser gave no video frame callbacks, which the page says)", v is not None and "no video frame callbacks" in page.evaluate("document.getElementById('pr-result-text').textContent"), json.dumps(v))
    r.note(f"measured: refresh interval {refresh} ms; callbacks {end[0]['summary']['callbacks']}; interval median {end[0]['summary']['interval_ms']['median']} ms, 95th percentile {end[0]['summary']['interval_ms']['p95']} ms, "
           f"maximum {end[0]['summary']['interval_ms']['max']} ms; items with a flag {end[0]['summary']['stimuli_flagged']} of {end[0]['summary']['stimuli_shown']} (printed, not judged)")
    r.add("the end-of-run page says what the log is and is not (callbacks, gaps, not when light left the screen)", "callbacks logged" in page.evaluate("document.getElementById('pr-result-text').textContent").lower()
          or "does not say when light left the screen" in page.evaluate("document.getElementById('pr-result-text').textContent"), "")
    r.add("the log is reported as saved, with the download links", "saved in GazeWake" in page.evaluate("document.getElementById('pr-saved').textContent") and page.evaluate("!document.getElementById('pr-csv').hidden"), "")
    r.add("no error in the browser console", not console_problems(page), "; ".join(console_problems(page))[:300])
    page.close()


SHORT_CLIP: Path | None = None
SHORT_CLIP_PROBLEM = "it was not made"


def make_short_clip(folder: Path) -> None:
    """A clip of 3 seconds for the check of 'play to the end'. The tool records it in a browser of its own, so it is made BEFORE the browser of this driver starts: two browsers at
    once cost memory that a loaded PC does not always have."""
    global SHORT_CLIP, SHORT_CLIP_PROBLEM
    out = folder / "short.mp4"
    made = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "make_synthetic_video.py"), "--out", str(out), "--seconds", "3", "--size", "320x240"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    SHORT_CLIP = out if made.returncode == 0 and out.is_file() else None
    SHORT_CLIP_PROBLEM = (made.stdout + made.stderr)[-300:]


def story_video_end(c: Ctx, clip_present: bool) -> None:
    """'Play to the end' (the default of every video) in the real page: a video that cannot be played must not hold the run for ever, and one that can is ended by its end."""
    r = c.report
    print("story: a video that plays to its end (one that cannot be played, and one that can)", flush=True)
    page = c.presenter()
    items = [colour_item("A1", "#808080", 300), {"id": "B1", "kind": "video", "file": "broken.mp4"}, colour_item("A2", "#808080", 300)]        # B1 has no time: it plays to its end
    paste_study(page, study_of(items, flash=False, title="a video that cannot be played"))
    page.evaluate(ADD_BROKEN_JS)
    page.wait_for("document.querySelectorAll('#pr-filelist li').length >= 1 && document.getElementById('pr-problems').textContent === ''", 8)
    start_and_wait(page)
    wait_finished(page, timeout=25)                           # a run that waits for the end of a video that cannot be played never finishes: this wait is the check
    c.harvest(page)
    ev = logged(c.store.last())
    b1 = next(e for e in ev if e["type"] == "off" and e["id"] == "B1")
    end = next(e for e in ev if e["type"] == "end")
    shown = page.evaluate("document.getElementById('pr-result-text').textContent")
    r.add("a video that cannot be played does not hold the run: the run completes and A2 comes after it", end["outcome"] == "complete" and ids_of(ev, "off") == ["A1", "B1", "A2"], json.dumps(ids_of(ev, "off")))
    r.add("that video is flagged decode_late, its action is 'ended' (nothing else could end it), and the page says that a file could not be played",
          "decode_late" in b1["flags"] and b1["action"] == "ended" and "could not be shown or played" in shown, json.dumps(b1) + " | " + shown[:200])
    page.close()
    if not clip_present:
        return
    # a video that CAN be played, to its end: the test clip is a minute and a half long, so a short one (3 seconds) is used; it was made before this driver's own browser started
    short = SHORT_CLIP
    if short is None or not short.is_file():
        r.add("a short synthetic clip was made for the play-to-the-end check (before the browser of this driver started)", False, SHORT_CLIP_PROBLEM)
        return
    page = c.presenter()
    paste_study(page, study_of([{"id": "V1", "kind": "video", "file": "short.mp4"}, colour_item("A2", "#808080", 300)], flash=False, title="a video to its end"))
    page.evaluate("""(async (b64) => {
      const bytes = Uint8Array.from(atob(b64), (ch) => ch.charCodeAt(0));
      const dt = new DataTransfer();
      dt.items.add(new File([bytes], 'short.mp4', { type: 'video/mp4' }));
      const input = document.getElementById('pr-files');
      input.files = dt.files;
      input.dispatchEvent(new Event('change', { bubbles: true }));
    })(%s)""" % json.dumps(base64.b64encode(short.read_bytes()).decode("ascii")), await_promise=True)
    page.wait_for("document.getElementById('pr-problems').textContent === ''", 8)
    start_and_wait(page)
    try:
        wait_finished(page, timeout=60)
    except cdp.CdpError as e:                                  # say what the video was doing (not only that the run did not finish)
        now = page.evaluate("JSON.stringify((() => { const v = document.querySelector('#stage video'); return v ? { paused: v.paused, ended: v.ended, time: v.currentTime, duration: v.duration, ready: v.readyState, error: v.error && v.error.code } : { step: document.getElementById('stage').dataset.step }; })())")
        raise AssertionError(f"the run with a playable video did not finish: {now}") from e
    c.harvest(page)
    ev = logged(c.store.last())
    v1 = next(e for e in ev if e["type"] == "off" and e["id"] == "V1")
    end = next(e for e in ev if e["type"] == "end")
    r.add("a video that can be played is ended by its own end: action 'ended', no decode_late flag, the run completes", v1["action"] == "ended" and "decode_late" not in v1["flags"] and end["outcome"] == "complete", json.dumps(v1))
    v = v1.get("video")
    r.add("and its frame callbacks were logged (or the page says that this browser has none)", (v is not None and v["callbacks"] > 0) or "no video frame callbacks" in page.evaluate("document.getElementById('pr-result-text').textContent"), json.dumps(v))
    page.close()


def story_fault(c: Ctx) -> None:
    r = c.report
    print("story: fault injection (a busy loop of 150 ms inside a stimulus)", flush=True)
    page = c.presenter()
    paste_study(page, study_of([colour_item("F1", "#808080", until="key")], flash=False))
    start_and_wait(page)
    wait_step(page, "F1")
    frames(page, 20)                                           # the item has been on for a while: the busy loop falls INSIDE it
    page.evaluate("(() => { const t = performance.now(); while (performance.now() - t < 150) { } return 1; })()")
    frames(page, 5)                                            # the first callbacks after the loop have run (and logged the gap) before the key ends the item
    page.key(" ")
    wait_finished(page)
    rec = c.store.last()
    ev = logged(rec)
    o = next(e for e in ev if e["type"] == "off" and e["id"] == "F1")
    g = [e for e in ev if e["type"] == "gap" and e["during"] == "F1"]
    end = next(e for e in ev if e["type"] == "end")
    r.add("the busy loop is flagged: F1 carries frame_gap_gt_1p5x and its longest gap is at least 100 ms", "frame_gap_gt_1p5x" in o["flags"] and o["max_gap_ms"] >= 100, json.dumps(o))
    r.add("the gap is also written as a gap record inside F1", any(x["gap_ms"] >= 100 for x in g), json.dumps(g))
    r.add("the run summary's longest gap is at least 100 ms", end["summary"]["interval_ms"]["max"] >= 100 and end["summary"]["frame_gaps"]["count"] >= 1, json.dumps(end["summary"]["interval_ms"]))
    c.harvest(page)
    r.add("the end-of-run list names the item and the flag", page.evaluate("document.getElementById('pr-result-flags').textContent").find("F1: ") >= 0, page.evaluate("document.getElementById('pr-result-flags').textContent")[:200])
    page.close()


def story_hidden(c: Ctx) -> None:
    r = c.report
    print("story: a hidden window (a second tab is brought to the front)", flush=True)
    other = c.edge.new_page("about:blank")
    page = c.presenter()
    paste_study(page, study_of([colour_item("H1", "#808080", until="key")], flash=False))
    start_and_wait(page)
    wait_step(page, "H1")
    time.sleep(0.4)
    other.bring_to_front()
    time.sleep(0.8)
    hidden = page.evaluate("document.visibilityState") == "hidden"
    if not hidden:
        r.note("NOTE: headless Edge did not report the presenter as hidden when another tab came to the front; the hidden window is covered by the scripted cases (C1 to C6) and the pagehide story")
        page.bring_to_front()
        page.key(" ")
        wait_finished(page)
        r.note("SKIPPED (not counted as a pass): the hidden-window checks of this story were not made on this browser")
    else:
        waited = None
        try:
            page.wait_for("document.visibilityState === 'hidden'", 3)
        except cdp.CdpError:
            pass
        t_end = time.time() + 6
        while time.time() < t_end and not (c.store.last() and c.store.last()["parts"]):
            time.sleep(0.2)
        part0 = c.store.last()["parts"].get(0) if c.store.last() else None
        r.add("going to the background saves what is waiting (a part with the records so far) without waiting for the end", part0 is not None and any(e["type"] == "on" for e in part0["events"]), "")
        page.bring_to_front()
        page.wait_for("document.getElementById('stage').textContent.includes('Paused')", 8)
        r.add("when the window is back, the run is paused with a plain sentence", "Space" in page.evaluate("document.getElementById('stage').textContent"), "")
        page.key(" ")
        time.sleep(0.3)
        page.key(" ")
        wait_finished(page)
        ev = logged(c.store.last())
        o = next(e for e in ev if e["type"] == "off" and e["id"] == "H1")
        pause = [e for e in ev if e["type"] == "pause"]
        r.add("the item shown while the window was hidden carries page_hidden and the paused time; one pause record", "page_hidden" in o["flags"] and o.get("hidden_ms", 0) > 400 and len(pause) == 1 and pause[0]["paused_ms"] > 400, json.dumps([o, pause]))
        parts_ev = [e for e in ev if e["type"] == "part"]
        r.add("the part sent in the background is marked as sent in the background", any(e["during"] == "hidden" for e in parts_ev) or not parts_ev, json.dumps(parts_ev))
    other.close()
    page.close()


def story_pagehide(c: Ctx) -> None:
    r = c.report
    print("story: the window is closed in the middle of a run (pagehide)", flush=True)
    page = c.presenter()
    paste_study(page, study_of([colour_item("P1", "#808080", until="key")], flash=False))
    start_and_wait(page)
    wait_step(page, "P1")
    time.sleep(0.5)
    before = len(c.store.last()["parts"]) if c.store.last() else 0
    page.evaluate("window.dispatchEvent(new Event('pagehide'))")
    t_end = time.time() + 6
    while time.time() < t_end and len(c.store.last()["parts"]) <= before:
        time.sleep(0.2)
    rec = c.store.last()
    r.add("pagehide cuts what is waiting into a part and sends it (best effort: no claim that it arrives after the page is gone)", len(rec["parts"]) > before and any(e["type"] == "on" and e["id"] == "P1" for e in logged(rec)), "")
    page.key(" ")
    wait_finished(page)
    ev = logged(c.store.last())
    r.add("the part sent for pagehide is marked 'leaving' in the log", any(e["type"] == "part" and e["during"] == "leaving" for e in ev), json.dumps([e for e in ev if e["type"] == "part"]))
    page.close()


def story_leave(c: Ctx) -> None:
    r = c.report
    print("story: the window is closed or reloaded (the 'Leave site?' question)", flush=True)
    page = c.presenter()
    paste_study(page, study_of([colour_item("Q1", "#808080", until="key")], flash=False))
    start_and_wait(page)
    wait_step(page, "Q1")
    time.sleep(0.4)
    page.call("Page.reload", wait=False)
    page.pump(1.2)
    dlg = page.dialog
    r.add("leaving in the middle of a run asks first (the browser's own 'Leave site?' question)", dlg is not None and dlg.get("type") == "beforeunload", str(dlg.get("type") if dlg else None))
    if dlg is not None:
        page.accept_dialog(False)
    page.pump(0.5)
    r.add("answering 'stay' keeps the run going", page.evaluate("document.body.dataset.state") == "running" and page.evaluate("document.getElementById('stage').dataset.step") == "Q1", "")
    page.key(" ")
    wait_finished(page)
    r.add("the run was saved, so the log is complete on the server", c.store.last()["finish"] is not None, "")
    page.call("Page.reload", wait=False)
    page.pump(1.5)
    r.add("after a finished and saved run the window can be left without a question", page.dialog is None, str(page.dialog.get("type") if page.dialog else None))
    page.close()


def story_stale(c: Ctx) -> None:
    r = c.report
    print("story: GazeWake is restarted in the middle of a run (every request is answered 404)", flush=True)
    page = c.presenter()
    paste_study(page, study_of([colour_item(f"M{i}", "#808080", 300) for i in range(1, 6)], flash=True))
    c.store.mode = "ok"
    n0 = len(c.store.order)
    start_and_wait(page)
    t_end = time.time() + 10
    while time.time() < t_end and len(c.store.order) <= n0:
        time.sleep(0.1)
    r.add("the run was created on the server before the restart", len(c.store.order) > n0, "")
    time.sleep(0.5)
    c.store.mode = "stale"
    n_requests = len(c.store.requests)
    wait_finished(page)
    c.store.mode = "ok"
    puts = [x for x in c.store.requests[n_requests:] if x["method"] == "PUT"]
    r.add("once GazeWake is known to have forgotten this window the page stops asking (no endless retries): at most two part requests", len(puts) <= 2, f"{len(puts)} requests")
    c.harvest(page)
    saved = page.evaluate("document.getElementById('pr-saved').textContent")
    r.add("the page says in plain words that the log is not saved there, why, and what to do", "not saved in GazeWake" in saved and "closed or restarted" in saved and "Save a copy" in saved, saved)
    r.add("the buttons: save a copy is there; the links to the CSV files are not", page.evaluate("document.getElementById('pr-csv').hidden") is True and page.evaluate("!document.getElementById('pr-copy').hidden"), "")
    copy = download_copy(page, c.tmp / "dl_stale")
    ev = copy["events"]
    r.add("the copy holds the whole log: the display facts, every item and an end record", ids_of(ev, "on") == ["FLASH_START"] + [f"M{i}" for i in range(1, 6)] + ["FLASH_END"] and ev[-1]["type"] == "end"
          and copy["header"]["display"]["refresh_interval_ms"] > 0, f"{len(ev)} records")
    run = c.store.last()
    r.add("nothing was saved on the server after the restart (no finish, no stray part)", run["finish"] is None, f"parts {sorted(run['parts'])}")
    r.add("no error in the browser console other than the refused requests", not console_problems(page, allow_404=True), "; ".join(console_problems(page, allow_404=True))[:300])
    page.close()


def story_no_server(c: Ctx) -> None:
    r = c.report
    print("story: GazeWake does not answer when the run is started", flush=True)
    page = c.presenter()
    paste_study(page, study_of([colour_item("N1", "#808080", 300), colour_item("N2", "#404040", 300)], flash=False))
    c.store.mode = "stale"
    page.click("#pr-start")
    page.wait_for("!document.getElementById('pr-confirm').hidden", 15)
    text = page.evaluate("document.getElementById('pr-confirm-text').textContent")
    r.add("the person is told before the run starts, and may cancel", "does not answer" in text and "save a copy" in text and page.evaluate("document.body.dataset.state") == "setup", text)
    c.harvest(page)
    page.click("#pr-confirm-no")
    r.add("cancel leaves everything as it was", page.evaluate("document.body.dataset.state") == "setup" and page.evaluate("document.getElementById('pr-confirm').hidden"), "")
    n_runs = len(c.store.order)
    n_requests = len(c.store.requests)
    page.click("#pr-start")
    page.wait_for("!document.getElementById('pr-confirm').hidden", 15)
    page.click("#pr-confirm-yes")
    page.wait_for("document.body.dataset.state === 'running'", 10)
    wait_finished(page)
    saved = page.evaluate("document.getElementById('pr-saved').textContent")
    r.add("after 'start anyway' the run is shown, nothing was stored, and the page says so", len(c.store.order) == n_runs and "not saved in GazeWake" in saved, saved)
    posts = [x for x in c.store.requests[n_requests:] if x["method"] == "POST"]
    r.add("the page asked once to create the run, was told no, and did not ask again", len(posts) == 1, f"{len(posts)} requests")
    copy = download_copy(page, c.tmp / "dl_noserver")
    r.add("the copy holds the whole log", ids_of(copy["events"], "on") == ["N1", "N2"] and copy["events"][-1]["type"] == "end", "")
    c.store.mode = "ok"
    page.close()


def story_parts(c: Ctx) -> None:
    r = c.report
    print("story: a long run saved in numbered parts, in blank intervals only, with one part answered by an error after it was stored", flush=True)
    page = c.presenter()
    items = [colour_item(f"L{i:02d}", "#808080" if i % 2 else "#404040", 300) for i in range(1, 25)]
    paste_study(page, study_of(items, blank_ms=250, flash=True))
    c.store.fail_parts = 1
    c.store.duplicates = 0
    c.store.conflicts = 0
    start_and_wait(page)
    wait_finished(page, 200)
    rec = c.store.last()
    ev = logged(rec)
    parts = sorted(rec["parts"])
    r.add("the log came in several numbered parts without a hole", len(parts) >= 3 and parts == list(range(len(parts))), f"{len(parts)} parts")
    r.add("a part was stored but answered with an error: the page sent the same part again, byte for byte, it was accepted once, and nothing conflicted",
          c.store.duplicates >= 1 and c.store.conflicts == 0, f"duplicates {c.store.duplicates}, conflicts {c.store.conflicts}")
    stim = [(a["dom_perf_ms"], b["dom_perf_ms"]) for a, b in zip([e for e in ev if e["type"] == "on"], [e for e in ev if e["type"] == "off"])]
    pe = [e for e in ev if e["type"] == "part"]
    in_blank = [e for e in pe if e["during"] == "blank"]
    inside = [e for e in in_blank if any(a <= e["sent_perf_ms"] <= b for a, b in stim)]
    r.add("checkpoints only in blank intervals: every part cut during the run was cut at a blank, never inside the on-screen time of an item", len(in_blank) >= 2 and not inside and all(e["during"] in ("blank", "hidden", "leaving") for e in pe),
          f"{len(in_blank)} parts cut in blanks, {len(inside)} inside an item; during: {sorted(set(e['during'] for e in pe))}")
    copy = download_copy(page, c.tmp / "dl_parts")
    r.add("what the server holds equals the copy of the page, record for record", ev == copy["events"], f"{len(ev)} and {len(copy['events'])} records")
    r.add("the total size is within the estimate shown before the start", sum(len(json.dumps(p, separators=(",", ":"))) for p in rec["parts"].values()) <= rec["header"]["budget_estimate_bytes"], f"{sum(len(json.dumps(p)) for p in rec['parts'].values())} <= {rec['header']['budget_estimate_bytes']}")
    page.close()


def story_escape(c: Ctx) -> None:
    r = c.report
    print("story: Escape stops the run", flush=True)
    page = c.presenter()
    paste_study(page, study_of([colour_item("E1", "#808080", until="key"), colour_item("E2", "#404040", 300)], flash=False))
    start_and_wait(page)
    wait_step(page, "E1")
    time.sleep(0.3)
    page.key("Escape")
    wait_finished(page)
    ev = logged(c.store.last())
    o = next(e for e in ev if e["type"] == "off" and e["id"] == "E1")
    end = next(e for e in ev if e["type"] == "end")
    text = page.evaluate("document.getElementById('pr-result-text').textContent")
    r.add("Escape: E1 is closed with action stopped, the end record says stopped, E2 was never shown", o["action"] == "stopped" and end["outcome"] == "stopped" and "E2" not in ids_of(ev, "on"), json.dumps(o))
    r.add("the page says the run was stopped before the end", "stopped" in page.evaluate("document.getElementById('pr-status').textContent") and "before the stop" in text, text[:200])
    page.close()


def story_timing_check(c: Ctx) -> None:
    r = c.report
    print("story: the timing check (behind a warning and a confirm)", flush=True)
    page = c.presenter()
    page.click("#pr-check")
    page.wait_for("!document.getElementById('pr-tc').hidden", 5)
    warn = page.evaluate("document.getElementById('pr-tc').textContent")
    r.add("the warning about flashing light is shown before anything flashes", "photosensitive epilepsy" in warn and "Do not run it while a person is looking" in warn, "")
    r.add("the start button is off until the confirm box is ticked, and a click does nothing", page.evaluate("document.getElementById('pr-tc-go').disabled") is True, "")
    page.evaluate("document.getElementById('pr-tc-go').click()")
    time.sleep(0.5)
    r.add("a forced click without the confirm does not start the check", page.evaluate("document.body.dataset.state") == "setup", "")
    page.click("#pr-tc-ok")
    r.add("after the confirm the button works", page.evaluate("!document.getElementById('pr-tc-go').disabled"), "")
    page.click("#pr-tc-go")
    page.wait_for("document.body.dataset.state === 'check'", 8)
    time.sleep(1.0)
    colours = set()
    for _ in range(4):
        png = c.shot(page)
        colours.add(pixel(png, png[0] // 2, png[1] // 2))
        time.sleep(0.4)
    allowed = [(0x70, 0x70, 0x70), (0x85, 0x85, 0x85)]
    r.add("the check shows only the two close greys (no black, no white)", colours and all(any(close_to(px, a, 4) for a in allowed) for px in colours), str(sorted(colours)))
    page.wait_for("document.body.dataset.state === 'setup'", 90)
    out = page.evaluate("document.getElementById('pr-tc-result').textContent")
    m = re.search(r"(\d+) frame callbacks, refresh interval about ([\d.]+) ms \(median\), 95th percentile ([\d.]+) ms, largest ([\d.]+) ms, (\d+) gaps? above", out)
    r.add("the numbers are sane (finite, positive, in order); they are printed, not judged", bool(m) and int(m.group(1)) == 600 and 0 < float(m.group(2)) <= float(m.group(3)) <= float(m.group(4)), out)
    r.add("the result says it applies only to this PC, window and moment", "only to this PC, this window and this moment" in out, "")
    r.note(out)
    c.harvest(page)
    page.close()


def story_study_checks(c: Ctx) -> None:
    r = c.report
    print("story: bad studies, missing files, the size of the log", flush=True)
    page = c.presenter()
    msg = paste_study(page, {"items": [{"id": "A", "kind": "colour", "colour": "#000000", "duration_ms": 5}]})
    r.add("a study with a 5 ms item is refused with a plain sentence", "16" in msg and "could not be used" in msg, msg)
    msg = paste_study(page, study_of([{"id": "A", "kind": "image", "file": "x/y.png", "duration_ms": 100}]))
    r.add("a file name with a folder in it is refused", "plain file name" in msg, msg)
    paste_study(page, study_of([{"id": "A", "kind": "image", "file": "missing.png", "duration_ms": 100}]))
    problems = page.evaluate("document.getElementById('pr-problems').textContent")
    r.add("a file that was not chosen is named, the start button stays off", "missing.png" in problems and page.evaluate("document.getElementById('pr-start').disabled") is True, problems)
    c.harvest(page)
    try:
        page.evaluate("document.getElementById('pr-paste').value = '{not json'")
        page.click("#pr-usepaste")
        time.sleep(0.3)
    except cdp.CdpError:
        pass
    r.add("text that is not a study gives a plain sentence", "not a study" in page.evaluate("document.getElementById('pr-status').textContent"), "")
    big = study_of([{"id": f"T{i}", "kind": "text", "text": "hello", "duration_ms": 500} for i in range(1000)], flash=True)
    paste_study(page, big)
    ready = page.evaluate("document.getElementById('pr-ready').textContent")
    r.add("1000 items: the size of the log is shown and the person is warned that they will be asked", "can take at most about" in ready and "you will be asked" in ready and page.evaluate("!document.getElementById('pr-start').disabled"), ready)
    page.click("#pr-start")
    page.wait_for("!document.getElementById('pr-confirm').hidden", 10)
    text = page.evaluate("document.getElementById('pr-confirm-text').textContent")
    r.add("pressing start asks first, with the size in the question", "KB" in text and "Start anyway" in page.evaluate("document.getElementById('pr-confirm-yes').textContent"), text)
    c.harvest(page)
    page.click("#pr-confirm-no")
    r.add("cancel keeps the settings page", page.evaluate("document.body.dataset.state") == "setup", "")
    huge = study_of([{"id": "V" + "x" * 30 + f"{i:05d}", "kind": "video", "file": "a.mp4"} for i in range(1000)], flash=True)
    paste_study(page, huge)
    problems = page.evaluate("document.getElementById('pr-problems').textContent")
    r.add("1000 videos: the run is refused before it starts because the log could grow beyond the limit", "beyond the limit" in problems and page.evaluate("document.getElementById('pr-start').disabled") is True, problems)
    c.harvest(page)
    page.close()


def story_layout(c: Ctx) -> None:
    r = c.report
    print("story: the settings page at a narrow and a normal window, light, dark and high contrast", flush=True)
    for size, scheme, label in [((393, 800), None, "393 px"), ((1093, 614), None, "1093 px"), ((393, 800), {"prefers-color-scheme": "dark"}, "393 px dark"), ((1093, 614), {"forced-colors": "active"}, "1093 px forced colours")]:
        page = c.presenter(size, scheme)
        over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        colours = page.evaluate("(() => { const s = getComputedStyle(document.body); return [s.color, s.backgroundColor]; })()")
        r.add(f"{label}: the page does not scroll sideways, and text and background differ", over <= 0 and colours[0] != colours[1], f"overflow {over}, {colours}")
        r.add(f"{label}: every button and field has a name for a screen reader", page.evaluate("""[...document.querySelectorAll('main button, main input, main select, main textarea')].filter((e) => e.type !== 'hidden' && !(e.labels && e.labels.length)
            && !e.getAttribute('aria-label') && !(e.textContent || '').trim()).length""") == 0, "")
        page.close()


def story_lint(c: Ctx) -> None:
    r = c.report
    texts = c.texts
    problems = contract.check_banned_words(texts, where="presenter page") + contract.check_hedged(texts, where="presenter page")
    r.add(f"the wording of the {len(texts)} sentences the page showed (static text and answers) passes the banned-word and hedge lint of tests/contract.py", not problems and len(texts) > 40, "; ".join(problems[:4]) or f"{len(texts)} texts")


def run_real(edge, report: Report, clip_path: Path | None, only: str = "", web_dir: Path | None = None) -> None:
    print("real suite: the presenter page against a stand-in of the run store", flush=True)
    if web_dir is not None:
        server.WEB_DIR = web_dir
    tmp = Path(tempfile.mkdtemp(prefix="gazewake_real_"))
    store = FakeStore(clip_path.read_bytes() if clip_path and clip_path.exists() else None)
    restore = install_routes(store)
    notes = Path(tempfile.mkdtemp(prefix="gazewake_notes_"))
    srv = start_server(notes)
    c = Ctx(edge, srv, store, report, tmp, None)
    c.clip_path = clip_path
    clip_present = bool(clip_path and clip_path.exists())
    try:
        stories = [("content", lambda: story_content(c, clip_present)), ("fault", lambda: story_fault(c)), ("hidden", lambda: story_hidden(c)), ("pagehide", lambda: story_pagehide(c)), ("leave", lambda: story_leave(c)),
                   ("stale", lambda: story_stale(c)), ("no_server", lambda: story_no_server(c)), ("parts", lambda: story_parts(c)), ("escape", lambda: story_escape(c)),
                   ("timing_check", lambda: story_timing_check(c)), ("study_checks", lambda: story_study_checks(c)), ("layout", lambda: story_layout(c)),
                   ("video_end", lambda: story_video_end(c, clip_present))]
        for name, fn in stories:
            if only and only.lower() not in name:
                continue
            try:
                fn()
            except Exception as e:                                           # noqa: BLE001 - a story that breaks is a failed check, the others still run
                report.add(f"story {name} ran to the end", False, f"{type(e).__name__}: {str(e)[:400]}")
        if not only:
            story_lint(c)
    finally:
        srv.shutdown()
        srv.server_close()
        restore()
        server.WEB_DIR = REAL_WEB
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(notes, ignore_errors=True)


# the same proof for the page's own code: one damage in present.js (or present.html), the one story that should notice it, and it must go red
GLUE_MUTANTS = [
    ("a part is also cut while a stimulus is on", "stimulus/present.js",
     [('      onStep: ({ step, index }) => { prefetchAfter(run, index); },\n      onBlank: () => checkpoint("blank"),', '      onStep: ({ step, index }) => { prefetchAfter(run, index); checkpoint("blank"); },\n      onBlank: () => {},')], "parts"),
    ("the timing check button is not switched off before the confirm", "stimulus/present.js",
     [('function openCheck() { $("pr-tc").hidden = false; $("pr-tc-ok").checked = false; $("pr-tc-go").disabled = true;', 'function openCheck() { $("pr-tc").hidden = false; $("pr-tc-ok").checked = false; $("pr-tc-go").disabled = false;')], "timing_check"),
    ("the timing check does not look at the confirm box", "stimulus/present.js",
     [('if (!$("pr-tc-ok").checked || editor.phase !== "setup") return;', 'if (editor.phase !== "setup") return;'),
      ('$("pr-tc-ok").addEventListener("change", (e) => { $("pr-tc-go").disabled = !e.target.checked; });', '$("pr-tc-go").disabled = false;')], "timing_check"),
    ("a restarted GazeWake is taken for a passing trouble", "stimulus/present.js", [("if (isStale(e)) { r.halted = true;", "if (false) { r.halted = true;")], "stale"),
    ("a colour item shows the blank colour", "stimulus/present.js",
     [('if (item.kind === "colour") { stage.style.backgroundColor = item.colour; return {}; }', 'if (item.kind === "colour") { stage.style.backgroundColor = BLANK_BG; return {}; }')], "content"),
    ("Escape does not stop the run", "stimulus/present.js",
     [('if (e.key === "Escape") { e.preventDefault(); onStop(); return; }', 'if (e.key === "Escape") { e.preventDefault(); return; }')], "escape"),
    ("pagehide saves nothing", "stimulus/present.js",
     [('window.addEventListener("pagehide", () => { if (run && !run.finished) sendNow("leaving"); });', 'window.addEventListener("pagehide", () => { });')], "pagehide"),
    ("a part that is sent again is not the same bytes", "stimulus/present.js",
     [("JSON.parse(part.text));", "Object.assign(JSON.parse(part.text), { sent_again: performance.now() }));")], "parts"),
    ("a log that could pass the limit is not refused", "stimulus/present.js", [("if (est.refuse) c.problems.push(", "if (false) c.problems.push(")], "study_checks"),
    ("a large log is started without asking", "stimulus/present.js", [("  if (est.warn) {\n    const go = await confirmBox(", "  if (false) {\n    const go = await confirmBox(")], "study_checks"),
    ("leaving in the middle of a run is not questioned", "stimulus/present.js", [("if (!unsaved) return undefined;", "return undefined;")], "leave"),
    ("a run is started although GazeWake does not answer", "stimulus/present.js", [("  if (!saving) {\n    const go = await confirmBox(", "  if (false) {\n    const go = await confirmBox(")], "no_server"),
    ("a video that cannot be played is waited for to its end", "stimulus/present.js", [("    return { failed: true };", '    return { flags: ["decode_late"] };')], "video_end"),
]


def run_glue_mutants(edge, report: Report, clip: Path | None, only: str = "") -> None:
    print("glue mutants: the presenter page with one damage each; the story that should notice it must go red", flush=True)
    base = Path(tempfile.mkdtemp(prefix="gazewake_gmut_"))
    try:
        for name, rel, edits, story in GLUE_MUTANTS:
            if only and only.lower() not in name.lower():
                continue
            work = base / "web"
            shutil.rmtree(work, ignore_errors=True)
            shutil.copytree(REAL_WEB, work)
            p = work / rel
            src = p.read_text(encoding="utf-8")
            ok = True
            for old, new in edits:
                if src.count(old) != 1:
                    report.add(f"glue mutant '{name}': the text to damage was found {src.count(old)} times (must be once)", False)
                    ok = False
                    break
                src = src.replace(old, new)
            if not ok:
                continue
            p.write_text(src, encoding="utf-8")
            sub = Report(quiet=True)
            try:
                run_real(edge, sub, clip, story, web_dir=work)
            except Exception as e:                                           # noqa: BLE001 - a damaged page that breaks its story is noticed too
                sub.add("story broke", False, f"{type(e).__name__}: {str(e)[:200]}")
            red = [r[0][:70] for r in sub.rows if not r[1]]
            report.add(f"glue mutant '{name}' is noticed by the story {story}", bool(red), ("red: " + " | ".join(red[:3])) if red else "NOT NOTICED: every check of the story still passes")
    finally:
        server.WEB_DIR = REAL_WEB
        shutil.rmtree(base, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", default="all", choices=["virtual", "mutants", "real", "glue-mutants", "all", "full"],
                    help="all = virtual + mutants + real (about 2 minutes); full = all + glue-mutants (the damaged presenter pages, about 8 minutes more)")
    ap.add_argument("--only", default="", help="part of the name of a mutant (suite mutants) or of a story (suite real)")
    ap.add_argument("--edge", default=None)
    ap.add_argument("--clip", default=None, help="a synthetic clip (tools/make_synthetic_video.py, its .frames.json next to it) for the video item; default: GAZEWAKE_TEST_CLIP; without one the video item is left out")
    args = ap.parse_args()
    report = Report(args.only)
    notes = Path(tempfile.mkdtemp(prefix="gazewake_notes_"))
    t0 = time.time()
    try:
        if args.suite in ("real", "all", "full", "glue-mutants") and (args.clip or os.environ.get("GAZEWAKE_TEST_CLIP")):
            make_short_clip(notes)
        with cdp.Edge(args.edge) as edge:
            if args.suite in ("virtual", "all", "full"):
                srv = start_server(notes)
                try:
                    run_virtual(edge, srv, report)
                finally:
                    srv.shutdown()
                    srv.server_close()
            if args.suite in ("mutants", "all", "full"):
                run_mutants(edge, report, args.only)
            clip = args.clip or os.environ.get("GAZEWAKE_TEST_CLIP")
            if args.suite in ("real", "all", "full"):
                run_real(edge, report, Path(clip) if clip else None, args.only)
            if args.suite in ("glue-mutants", "full"):
                run_glue_mutants(edge, report, Path(clip) if clip else None, args.only)
    finally:
        shutil.rmtree(notes, ignore_errors=True)
    bad = report.failed
    print(f"\n{len(report.rows) - len(bad)} of {len(report.rows)} checks passed in {time.time() - t0:.0f} s" + (f", {len(bad)} FAILED" if bad else ""))
    for name, _, detail in bad:                                  # the table above is long: the checks that failed are named again, last
        print(f"FAILED CHECK: {name} - {detail.replace(chr(10), ' ')[:300]}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
