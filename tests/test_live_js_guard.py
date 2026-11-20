"""Source guard for the front end of the Live feature (plain Python; it reads the JavaScript as text and runs nothing).

The feature shows what sources send to GazeWake while it runs, draws it by hand on a canvas, and lists recorded sessions. It brings the first outbound sockets of the program (on the server's
side, to devices that the owner wrote in live.json), and the most device-dependent code, so this file keeps the front end where a person can trust it:

  * NOTHING IS READ BACK FROM A PICTURE. No getImageData, createImageBitmap, drawImage, toDataURL, toBlob, captureStream, ImageCapture, grabFrame, readPixels or VideoFrame in
    gazewake/web/js/live*.js, in the files of the self-test (gazewake/web/selftest/live*.js) or in the Python driver (tools/selftest_live.py). The charts are drawn from the numbers; the
    self-test judges them from a recording of the drawing calls, never from the picture. The Python driver carries small pieces of JavaScript in strings and gets the same rule, line by line.
  * NOTHING IS KEPT IN THE BROWSER. No localStorage, sessionStorage, IndexedDB, Cache API (caches), cookie, no file-system picker, no FileReader, no `prefs` of the program: the values live in
    the server's rings and in the files of a recording, and in the page that is open, and nowhere else. The files of the self-test may not even look (the driver names the browser's storage in
    ONE pair of lines only, to clear the program's own keys in its throw-away browser, exactly like the other drivers).
  * NO OUTSIDE WORLD. No request of its own (fetch, XMLHttpRequest, sendBeacon, WebSocket, EventSource, importScripts) in the tab: the requests go through js/api.js, to the program's own routes, and
    every address that the tab spells starts with api/live/. No address on the internet anywhere, nothing imported that is not a sibling file the guard reads. The files of the self-test post
    their result to api/selftest and make no other request.
  * NO THIRD-PARTY CODE. No chart or experiment library is named in code (a string or an identifier): the charts are hand-drawn. A word in a comment is not a use.
  * NO MARKUP FROM TEXT. Labels, the owner's texts, the server's sentences and file names reach the page as text (textContent, a value), never as HTML: no innerHTML and friends, no eval, no code
    made from text, no inline style text.
  * NO CLAIM ABOUT A DEVICE OR A TIME. The strings of the tab never say that a source works with, supports or is compatible with a device, never name a device or a product, and never say that a
    time or a value is exact, precise, accurate, perfect, guaranteed or verified ("Unverified" is the one word that contains it).
  * POLLING STOPS WHEN THE TAB IS NOT ON THE SCREEN. The tab has no setInterval; onHide and destroy both stop the polling; destroy takes the visibility listener away; a page that is hidden stops
    the polling and a page that is shown again starts it only while the tab is the one that is shown.
  * THE PAGE AND THE SERVER AGREE ON THEIR NUMBERS, KINDS, STATES AND ADDRESSES: the limits, flag bits, kinds of gaps, states, session names and routes that the page repeats are those of
    gazewake/live.py, live_hub.py, live_recorder.py and api_live.py; a change on one side that the other does not follow is a failure here.

How the scan works: the tokenizer of tests/test_aoi_js_guard.py (comments out; a second copy with the inside of strings, templates and regular expressions blanked, so that a word in a message
is not a use). A file it cannot read to its end is itself a failure. The guard must also bite: a planted file for each rule must be found at its line (the real folder is never changed), and files
with the same words in comments, strings and allowed forms must pass.
Run:  python -I -B -X utf8 tests/test_live_js_guard.py"""
import fnmatch
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_aoi_js_guard import (ADDRESS, CREATE_ELEMENT, FETCH_CALL, HTML_ASSIGN, HTML_SINKS, IMPORT_SPECIFIER, CONSTANT_TEXT, NETWORK,  # noqa: E402
                               PIXELS, Finding, TokenizeError, line_of, tokenize)

WEB = ROOT / "gazewake" / "web"
TOOLS = ROOT / "tools"

TAB_GLOB = "live*.js"                               # gazewake/web/js: the tab (and any file it grows into)
SELFTEST_GLOBS = ("live*.js",)                      # gazewake/web/selftest: the page of the harness and the cases
SELFTEST_PAGES = ("live.html",)
CSS_GLOB = "live*.css"
DRIVERS = ("selftest_live.py",)
TAB_MAY_IMPORT = {"./api.js", "./keys.js"}          # the program modules the tab may import (each has its own tests); every other import is a finding
MUST_SCAN = {"tab": {"live.js"}, "selftest": {"live.js", "live_cases.js", "live.html"}}

# ---------------------------------------------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------------------------------------------
STORAGE = (r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase|caches|cookie|showSaveFilePicker|showOpenFilePicker|FileReader|webkitRequestFileSystem)\b"
           r"|\bnavigator\s*\.\s*storage\b")
METHOD_NAMED_IMPORT = re.compile(r"\bimport\s*\(\s*\)\s*\{")          # `async import() { ... }`: a method that is called "import", not a dynamic import
EVAL = r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]"
# the ONE request that a file of the self-test makes: the result of its run, posted to the server's own self-test route (the shared pattern of the other guards also lets through a fetch of any
# address that starts with api.base, which would let this feature's own routes in: not here)
SELFTEST_POST = re.compile(r"(?:(?:window|globalThis|self)\s*\.\s*)?fetch\s*\(\s*`\$\{api\.base\}api/selftest`\s*,")
PREFS = re.compile(r"\bprefs\b")
OBJECT_URL = re.compile(r"\bcreateObjectURL\b")
INLINE_STYLE = re.compile(r"\.\s*setAttribute\s*\(\s*[\"']style[\"']|\bcssText\b|<style\b", re.IGNORECASE)
HELPER_ELEMENT = re.compile(r"(?<![\w$.])el\s*\(\s*[\"'`](?:script|iframe|img|embed|object|video|audio)[\"'`]")      # live.js makes elements through el(tag, ...)
OUTSIDE_ELEMENT = re.compile(r"^[^)]*?[\"'`](?:script|iframe|img|embed|object|video|audio)[\"'`]")
SET_INTERVAL = re.compile(r"\bsetInterval\b")
# a chart or experiment library, a charting helper or a ready-made dashboard, named in code (a string or an identifier)
THIRD_PARTY = re.compile(r"chart\.js|chartjs|(?<![A-Za-z0-9_])d3(?:[.\-_/]|(?![A-Za-z0-9_]))|plotly|uplot|dygraph|echarts|highcharts|apexcharts|smoothie|lightweight-charts|vega-lite|bokeh|grafana|jspsych|psychopy|(?<![A-Za-z0-9_])lab\.js",
                         re.IGNORECASE)
# a claim about a time or a value, in a string
CLAIM = re.compile(r"(?<![A-Za-z0-9_])(?:exact|exactly|precise|precisely|accurate|accurately|accuracy|perfect|perfectly|guarantee|guarantees|guaranteed|verified|validated|certified|calibrated)(?![A-Za-z0-9_])", re.IGNORECASE)
# a claim about a device or a product, in a string: no sentence of the tab says that something works with a named device (labels come from live.json and the server, never from the page's own words)
DEVICE_CLAIM = re.compile(r"\b(?:works?\s+with|supports?|supported\s+devices?|compatible|neon|pupil\s+labs|empatica|polar|garmin|shimmer|muse|tobii|fitbit|apple\s+watch|zephyr|movesense|lsl|labstreaminglayer|bluetooth)\b", re.IGNORECASE)
API_STRING = re.compile(r"[\"'`](api/[^\"'`]*)")
PIXEL_RULE = ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b"))
TAB_RULES = [
    PIXEL_RULE,
    ("storage", re.compile(STORAGE)),
    ("network", re.compile(rf"\b(?:{NETWORK})\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(rf"(?:\b|\.)(?:{HTML_SINKS})\b")),
    ("eval", re.compile(EVAL)),
]
SELFTEST_RULES = [
    PIXEL_RULE,
    ("network", re.compile(r"\b(?:XMLHttpRequest|sendBeacon|WebSocket|EventSource|importScripts)\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(r"\b(?:insertAdjacentHTML|createContextualFragment|srcdoc|setHTMLUnsafe)\b|\bdocument\s*\.\s*write(?:ln)?\b")),
    ("eval", re.compile(EVAL)),
]


def importable(spec: str, scope: str) -> bool:
    """May a file of this scope import `spec` (a relative specifier)? The guard reads only the files that its globs name, so a file that it does not read must not be reachable."""
    if scope == "tab":
        if spec in TAB_MAY_IMPORT:
            return True
        m = re.fullmatch(r"\./([^/]+)", spec)
        return bool(m) and fnmatch.fnmatchcase(m.group(1), TAB_GLOB)
    m = re.fullmatch(r"\./([^/]+)", spec)                                              # a self-test file
    if m:
        return any(fnmatch.fnmatchcase(m.group(1), g) for g in SELFTEST_GLOBS)
    return bool(re.fullmatch(r"\.\./js/[^/]+", spec))                                   # any module of the program (they have tests of their own)


def string_spans(code: str, bare: str) -> list[tuple[int, int]]:
    """The spans of `code` that lie inside a string, a template or a regular expression: where `bare` was blanked to spaces but `code` has something else."""
    spans, start = [], None
    for i, (a, b) in enumerate(zip(code, bare)):
        inside = a != b
        if inside and start is None:
            start = i
        elif not inside and start is not None:
            spans.append((start, i))
            start = None
    if start is not None:
        spans.append((start, len(code)))
    return spans


def function_span(bare: str, opener: str) -> tuple[int, int] | None:
    """(start, end) of the text between the braces of the first `opener {` in `bare` (a method head such as 'onHide() {'), braces counted in `bare` (where strings and regular expressions are
    blanked, so that a brace in a message does not count); None when there is none. `code` has the same offsets, with the strings in it."""
    ms = list(re.finditer(opener, bare))
    if not ms:
        return None
    m = ms[-1]                                                  # the LAST one: the handle that mount() returns (the first is the stub that a tab without the feature returns, which polls nothing)
    i = bare.find("{", m.end() - 1)
    depth, j = 0, i
    while j < len(bare):
        if bare[j] == "{":
            depth += 1
        elif bare[j] == "}":
            depth -= 1
            if depth == 0:
                return i + 1, j
        j += 1
    return None


def scan_polling(name: str, code: str, bare: str) -> list[Finding]:
    """The rules about polling, for the file that holds the tab's mount()."""
    found: list[Finding] = []
    for m in SET_INTERVAL.finditer(bare):
        found.append(Finding(name, line_of(bare, m.start()), "set-interval"))
    on_hide = function_span(bare, r"\bonHide\s*\(\s*\)\s*\{")
    destroy = function_span(bare, r"\bdestroy\s*\(\s*\)\s*\{")
    if on_hide is None or not re.search(r"\bstopPolling\s*\(\s*\)", bare[on_hide[0]:on_hide[1]]):
        m = re.search(r"\bonHide\b", bare)
        found.append(Finding(name, line_of(bare, m.start()) if m else 1, "poll-not-cleared"))
    if destroy is None or not re.search(r"\bstopPolling\s*\(\s*\)", bare[destroy[0]:destroy[1]]):
        m = re.search(r"\bdestroy\b", bare)
        found.append(Finding(name, line_of(bare, m.start()) if m else 1, "poll-not-cleared"))
    if destroy is not None and not re.search(r"removeEventListener\s*\(\s*\"visibilitychange\"", code[destroy[0]:destroy[1]]):
        found.append(Finding(name, line_of(bare, destroy[0]), "visibility-listener-kept"))
    adds = len(re.findall(r"addEventListener\s*\(\s*\"visibilitychange\"", code))
    removes = len(re.findall(r"removeEventListener\s*\(\s*\"visibilitychange\"", code))
    if adds != removes or adds == 0:
        found.append(Finding(name, 1, "visibility-listener-kept"))
    handler = function_span(bare, r"\bonVisibility\s*=\s*\(\s*\)\s*=>\s*\{")
    body = code[handler[0]:handler[1]] if handler else ""
    if not handler or "stopPolling" not in body or ("visibilityState" not in body and "hidden" not in body):
        found.append(Finding(name, 1, "hidden-page-keeps-polling"))
    return found


def scan_text(name: str, text: str, scope: str) -> list[Finding]:
    """The findings in one file. scope: "tab" (gazewake/web/js/live*.js) or "selftest" (gazewake/web/selftest/live*.js)."""
    code, bare = tokenize(text)
    found: list[Finding] = []

    def add(pos: int, rule: str):
        found.append(Finding(name, line_of(bare, pos), rule))

    for rule, rx in (TAB_RULES if scope == "tab" else SELFTEST_RULES):
        for m in rx.finditer(bare):
            add(m.start(), rule)
    spans = string_spans(code, bare)
    if scope == "tab":
        for m in CREATE_ELEMENT.finditer(bare):                      # (the tag name is a string, which `bare` has blanked: read it in `code`)
            if OUTSIDE_ELEMENT.match(code[m.end():m.end() + 120]):
                add(m.start(), "outside-element")
        for m in HELPER_ELEMENT.finditer(code):
            if bare[m.start():m.start() + 3] == code[m.start():m.start() + 3]:
                add(m.start(), "outside-element")
        for m in PREFS.finditer(bare):
            add(m.start(), "prefs")
        for m in OBJECT_URL.finditer(bare):
            add(m.start(), "object-url")                              # the tab hands no file to the browser
        for m in INLINE_STYLE.finditer(code):
            if bare[m.start():m.start() + 4] == code[m.start():m.start() + 4] or m.group(0).lower().startswith("<style"):
                add(m.start(), "inline-style")
        for rx, rule in ((CLAIM, "claim"), (DEVICE_CLAIM, "device-claim")):
            for m in rx.finditer(code):
                if any(a <= m.start() < b for a, b in spans):         # (a word that is code, not text, is no claim)
                    add(m.start(), rule)
        for m in API_STRING.finditer(code):                           # every address the tab spells is a route of the feature
            if not m.group(1).startswith("api/live/") and m.group(1) != "api/live":
                add(m.start(), "foreign-route")
        found += scan_polling(name, code, bare)
    else:
        for m in re.finditer(STORAGE, bare):
            add(m.start(), "storage")
        for m in PREFS.finditer(bare):
            add(m.start(), "prefs")
        for m in OBJECT_URL.finditer(bare):
            add(m.start(), "storage")
        for m in FETCH_CALL.finditer(bare):                         # a CALL of fetch; the tests that replace window.fetch to see what is asked make no request
            if SELFTEST_POST.match(code, m.start()):
                continue
            add(m.start(), "network")
        for m in re.finditer(r"\b(?:DOMParser|parseFromString)\b", bare):
            add(m.start(), "html-sink")
        for m in HTML_ASSIGN.finditer(bare):
            end = bare.find(";", m.end())
            rest_end = bare.find("\n", m.end())
            stop = min(x for x in (end, rest_end, len(bare)) if x >= 0)
            if not CONSTANT_TEXT.match(code[m.end():stop]):
                add(m.start(), "html-sink")
    for m in THIRD_PARTY.finditer(code):                             # code with the comments cut out: a name in a string or an identifier is a use
        add(m.start(), "third-party")
    for m in IMPORT_SPECIFIER.finditer(code):
        if not bare.startswith("import", m.start()):
            continue                                                # (only an import that is code: the keyword must survive in `bare` at the same place)
        spec = m.group(2) if m.group(2) is not None else m.group(4)
        if spec is None and METHOD_NAMED_IMPORT.match(code, m.start()):
            continue
        if spec is None or not (spec.startswith("./") or spec.startswith("../")):
            add(m.start(), "outside-import")
        elif not importable(spec, scope):
            add(m.start(), "unscanned-import")
    for m in ADDRESS.finditer(code):
        if bare[m.start():m.end()] == code[m.start():m.end()]:
            continue                                                # (it is in code, not inside a string)
        add(m.start(), "outside-address")
    return sorted(set(found), key=lambda f: (f.file, f.line, f.rule))


def scan_page(name: str, html: str) -> list[Finding]:
    found = []
    html = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m.group()), html, flags=re.S)
    for m in re.finditer(r"<script\b([^>]*)>", html, re.IGNORECASE):
        src = re.search(r"\bsrc\s*=\s*[\"']([^\"']*)[\"']", m.group(1))
        if not src or re.match(r"[a-z][a-z0-9+.-]*:|//", src.group(1), re.IGNORECASE):
            found.append(Finding(name, line_of(html, m.start()), "outside-import"))
    for m in re.finditer(r"(?:src|href)\s*=\s*[\"'](?:https?:)?//", html, re.IGNORECASE):
        found.append(Finding(name, line_of(html, m.start()), "outside-address"))
    for m in re.finditer(r"<(?:audio|video|iframe|embed|object|img)\b", html, re.IGNORECASE):
        found.append(Finding(name, line_of(html, m.start()), "outside-element"))
    for m in re.finditer(r"<style\b|\sstyle\s*=|\son[a-z]+\s*=", html, re.IGNORECASE):          # no inline style or handler: the page's policy forbids them
        found.append(Finding(name, line_of(html, m.start()), "inline-code"))
    for m in THIRD_PARTY.finditer(html):
        found.append(Finding(name, line_of(html, m.start()), "third-party"))
    return found


def scan_css(name: str, css: str) -> list[Finding]:
    found = []
    for m in re.finditer(r"@import\b|\burl\s*\(|https?://", css, re.IGNORECASE):
        found.append(Finding(name, line_of(css, m.start()), "outside-address"))
    return found


def scan_tree(web: Path) -> tuple[list[Finding], dict[str, set[str]]]:
    """-> (the findings, the file names scanned per scope)."""
    found: list[Finding] = []
    seen: dict[str, set[str]] = {"tab": set(), "selftest": set()}
    for path in sorted((web / "js").glob(TAB_GLOB)):
        seen["tab"].add(path.name)
        found += scan_text(path.name, path.read_text(encoding="utf-8"), "tab")
    selftest: set[Path] = set()
    for g in SELFTEST_GLOBS:
        selftest |= set((web / "selftest").glob(g))
    for path in sorted(selftest):
        seen["selftest"].add(path.name)
        found += scan_text(path.name, path.read_text(encoding="utf-8"), "selftest")
    for g in SELFTEST_PAGES:
        for path in sorted((web / "selftest").glob(g)):
            seen["selftest"].add(path.name)
            found += scan_page(path.name, path.read_text(encoding="utf-8"))
    for path in sorted((web / "css").glob(CSS_GLOB)):
        found += scan_css(path.name, path.read_text(encoding="utf-8"))
    return found, seen


# The driver (tools/selftest_live.py) has the page run small pieces of JavaScript from strings. It reads no pixel and names the browser's storage only to clear the keys of the program in its
# throw-away browser (the one constant CLEAR_PREFS and the two lines that put the keys of the program back, exactly as the drivers of the other tabs do).
DRIVER_PIXELS = re.compile(rf"\b(?:{PIXELS})\b")
DRIVER_STORAGE = re.compile(r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase)\b")
DRIVER_STORAGE_OK = re.compile(r"gazewake\.|Object\.keys\(localStorage\)|^\s*CLEAR_PREFS\s*=")


def scan_driver(name: str, text: str) -> list[Finding]:
    """Lines that are Python comments are not looked at."""
    found: list[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        if DRIVER_PIXELS.search(line):
            found.append(Finding(name, number, "pixel-readback"))
        if DRIVER_STORAGE.search(line) and not DRIVER_STORAGE_OK.search(line):
            found.append(Finding(name, number, "storage"))
    return sorted(set(found), key=lambda f: (f.file, f.line, f.rule))


# ---------------------------------------------------------------------------------------------------------------------------------
# the numbers and names that the page repeats from the server
# ---------------------------------------------------------------------------------------------------------------------------------
def js_number(text: str, name: str) -> int:
    m = re.search(rf"export const {name} = (\d[\d_]*);", text)
    assert m, f"{name} is not defined as a plain number"
    return int(m.group(1).replace("_", ""))


def js_float(text: str, name: str) -> float:
    m = re.search(rf"export const {name} = (\d+(?:\.\d+)?(?:e-?\d+)?);", text)
    assert m, f"{name} is not defined as a plain number"
    return float(m.group(1))


def js_list(text: str, name: str) -> list[str]:
    m = re.search(rf"(?:export )?const {name} = \[([^\]]*)\];", text)
    assert m, f"{name} is not defined as a list"
    return json.loads("[" + m.group(1) + "]")


def js_string(text: str, name: str) -> str:
    m = re.search(rf"(?:export )?const {name} = (\"(?:[^\"\\\n]|\\.)*\");", text)
    assert m, f"{name} is not defined as a plain string"
    return json.loads(m.group(1))


def js_object_strings(text: str, name: str) -> dict[str, str]:
    """{key: text} of `const NAME = { key: "text", ... };` written on one line or several, values plain strings."""
    m = re.search(rf"(?:export )?const {name} = \{{(.*?)\}};", text, re.S)
    assert m, f"{name} is not defined as an object"
    return {k: json.loads(v) for k, v in re.findall(r'([A-Za-z_]+):\s*("(?:[^"\\\n]|\\.)*")', m.group(1))}


# ---------------------------------------------------------------------------------------------------------------------------------
# the tests
# ---------------------------------------------------------------------------------------------------------------------------------
class RealTree(unittest.TestCase):
    def test_the_files_of_the_live_feature_keep_the_promises(self):
        found, seen = scan_tree(WEB)
        self.assertEqual(found, [])
        for scope, names in MUST_SCAN.items():
            self.assertTrue(names <= seen[scope], f"the guard did not find {sorted(names - seen[scope])} ({scope})")

    def test_the_guard_reads_real_files_with_real_content(self):
        """A guard that scans empty files passes everything: the files it must read are not tiny, and the style sheet exists."""
        for rel, least in (("js/live.js", 60_000), ("selftest/live_cases.js", 60_000), ("selftest/live.js", 2_000), ("selftest/live.html", 500), ("css/live.css", 2_000)):
            with self.subTest(rel):
                self.assertGreater(len((WEB / rel).read_text(encoding="utf-8")), least)

    def test_the_driver_holds_no_picture_word_and_names_the_browsers_storage_only_where_it_clears_the_keys_of_the_program(self):
        for name in DRIVERS:
            with self.subTest(name):
                self.assertTrue((TOOLS / name).is_file(), "the guard did not find a driver (a file was renamed?): change DRIVERS")
                self.assertEqual(scan_driver(name, (TOOLS / name).read_text(encoding="utf-8")), [])
        text = (TOOLS / "selftest_live.py").read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#") and DRIVER_STORAGE.search(ln)]
        self.assertEqual(len(lines), 3, f"the driver names the storage in {len(lines)} lines (the constant and the two lines that put the keys of the program back): {lines}")
        self.assertTrue(all(DRIVER_STORAGE_OK.search(ln) for ln in lines), lines)

    def test_the_tokenizer_reads_every_real_file_to_its_end(self):
        for folder, globs in ((WEB / "js", (TAB_GLOB,)), (WEB / "selftest", SELFTEST_GLOBS)):
            for glob in globs:
                self.assertTrue(list(folder.glob(glob)), f"no file for {glob}")
                for path in sorted(folder.glob(glob)):
                    with self.subTest(path.name):
                        code, bare = tokenize(path.read_text(encoding="utf-8"))
                        self.assertEqual(code.count("\n"), bare.count("\n"))
                        self.assertEqual(len(code), len(bare))

    def test_the_tab_imports_exactly_the_listed_modules_and_the_cases_import_the_listed_ones(self):
        def specs_of(path):
            code, bare = tokenize(path.read_text(encoding="utf-8"))
            return sorted(m.group(2) if m.group(2) is not None else m.group(4) for m in IMPORT_SPECIFIER.finditer(code) if bare.startswith("import", m.start()) and (m.group(2) or m.group(4)))
        self.assertEqual(specs_of(WEB / "js" / "live.js"), ["./api.js", "./keys.js"])
        self.assertEqual(specs_of(WEB / "selftest" / "live.js"), ["../js/api.js", "../js/live.js", "./live_cases.js"])
        self.assertEqual(sorted(set(specs_of(WEB / "selftest" / "live_cases.js"))), sorted(["../js/analysis.js", "../js/api.js", "../js/features.js", "../js/live.js"]))

    def test_the_tab_keeps_nothing_in_the_browser_and_makes_no_blob_address(self):
        tab = tokenize((WEB / "js" / "live.js").read_text(encoding="utf-8"))[1]
        self.assertEqual((len(PREFS.findall(tab)), len(OBJECT_URL.findall(tab))), (0, 0))
        self.assertEqual(re.findall(STORAGE, tab), [])

    def test_the_tab_has_one_timer_that_it_clears_and_no_interval(self):
        code, tab = tokenize((WEB / "js" / "live.js").read_text(encoding="utf-8"))
        self.assertEqual(len(SET_INTERVAL.findall(tab)), 0)
        self.assertEqual(scan_polling("live.js", code, tab), [])
        self.assertEqual(len(re.findall(r"\btimers\s*\.\s*set\s*\(", tab)), 1, "the polling has exactly one place that sets a timer (so that it cannot be set twice)")
        self.assertIn("const timers = options.timers", tab.replace("  ", " "))

    def test_the_charts_are_drawn_by_hand_from_the_numbers(self):
        tab = (WEB / "js" / "live.js").read_text(encoding="utf-8")
        bare = tokenize(tab)[1]
        self.assertIn("getContext(\"2d\")", tab)
        self.assertGreaterEqual(len(re.findall(r"\.(?:moveTo|lineTo|stroke|fillRect)\(", bare)), 8)
        for word in ("<svg", "createElementNS", "OffscreenCanvas", "WebGL", "getContext(\"webgl"):
            self.assertNotIn(word, tab, word)

    def test_the_stylesheet_asks_for_nothing_from_outside(self):
        for path in sorted((WEB / "css").glob(CSS_GLOB)):
            with self.subTest(path.name):
                self.assertEqual(scan_css(path.name, path.read_text(encoding="utf-8")), [])
        self.assertTrue(list((WEB / "css").glob(CSS_GLOB)))

    def test_no_other_page_file_of_the_feature_exists_that_the_switch_does_not_gate(self):
        """Any file of gazewake/web with 'live' in its name (not the self-test) is on the list that the server answers 404 for while the feature is off (features.OPTIONAL_FEATURE_STATIC)."""
        from gazewake import features
        listed = {p for p in features.OPTIONAL_FEATURE_STATIC["live"]}
        real = set()
        for path in WEB.rglob("*"):
            rel = path.relative_to(WEB).as_posix()
            if path.is_file() and "live" in path.name.lower() and not rel.startswith("selftest/"):
                real.add(rel)
        self.assertEqual(sorted(real - listed), [], "a page file of the feature is not on the list of files that stay hidden while the feature is off")
        self.assertTrue({"js/live.js", "css/live.css"} <= listed)


class PageAndServerAgree(unittest.TestCase):
    """The numbers, kinds, names, sentences and addresses that the page repeats are those of the server (a drift on one side is found here, not by a person)."""

    def program(self, name="live.js"):
        return (WEB / "js" / name).read_text(encoding="utf-8")

    def test_the_numbers_of_the_tab_are_the_servers_numbers(self):
        from gazewake import api_live, live
        tab = self.program()
        self.assertEqual(js_string(tab, "FEATURE"), "live")
        self.assertEqual(js_number(tab, "POLL_MS"), api_live.POLL_INTERVAL_MS)
        self.assertEqual(js_number(tab, "POLL_MAX"), live.POLL_MAX)
        self.assertEqual(js_number(tab, "MAX_SOURCES"), live.MAX_SOURCES)
        self.assertEqual(js_number(tab, "MAX_CHANNELS"), live.MAX_CHANNELS)
        self.assertEqual(js_float(tab, "GAP_FACTOR"), live.GAP_FACTOR)
        self.assertEqual(js_number(tab, "FLAG_DUPLICATE"), live.FLAG_DUPLICATE)
        self.assertEqual(js_number(tab, "FLAG_LATE"), live.FLAG_LATE)
        self.assertEqual(api_live.FLAG_BITS["duplicate"], js_number(tab, "FLAG_DUPLICATE"))
        self.assertEqual(api_live.FLAG_BITS["late"], js_number(tab, "FLAG_LATE"))
        self.assertIn(f"slice(0, {live.LABEL_MAX})", tab, "the label is cut at the length that the server accepts")
        self.assertIn(f"labelInput.maxLength = {live.LABEL_MAX};", tab)
        self.assertLessEqual(js_number(tab, "MAX_STRIPS"), 8, "the series colours of the viewer are eight")
        self.assertGreater(js_number(tab, "MAX_CELLS"), 0)

    def test_the_kinds_states_and_names_of_the_tab_are_the_servers(self):
        from gazewake import live, live_hub, live_recorder
        tab = self.program()
        self.assertEqual(js_list(tab, "STATES"), list(live_hub.STATES))
        self.assertEqual(js_list(tab, "GAP_KINDS"), list(live.GAP_KINDS))
        self.assertEqual(js_list(tab, "SESSION_STATES"), ["recording", "closed", "interrupted", "damaged"])
        self.assertEqual(js_list(tab, "CONFIG_STATES"), ["missing", "empty", "invalid", "ok"])
        words = js_object_strings(tab, "GAP_WORDS")
        self.assertEqual(sorted(words), sorted(live.GAP_KINDS))
        basis = js_object_strings(tab, "BASIS_TEXT")
        self.assertEqual(sorted(basis), sorted(live.TIME_BASES))
        fallback = js_object_strings(tab, "STATE_FALLBACK")
        self.assertEqual(fallback, dict(live_hub.STATE_TEXT), "the tab's own words for a state are the server's")
        # an id of a source and of a session: what the tab accepts is what the server makes
        source_id = re.search(r"const SOURCE_ID = /(.*)/;", tab).group(1)
        self.assertEqual(source_id, f"^[a-z][a-z0-9_]{{0,{live.ID_MAX - 1}}}$")
        for ok in ("sine", "a", "x" * live.ID_MAX, "a_b9"):
            self.assertTrue(re.fullmatch(source_id, ok), ok)
        for bad in ("", "9a", "A", "x" * (live.ID_MAX + 1), "a b", "a-b"):
            self.assertFalse(re.fullmatch(source_id, bad), bad)
        session_id = re.search(r"const SESSION_ID = /(.*)/;", tab).group(1)
        for sid in (live_recorder.session_id_for(1_700_000_000 * 10 ** 9), "20231114-221320-2", "20231114-221320-99"):
            self.assertTrue(re.fullmatch(session_id, sid), sid)
            self.assertEqual(live_recorder.check_session_id(sid), sid)
        for bad in ("2023-11-14", "20231114-221320-100", "../x", "20231114-221320-"):
            self.assertFalse(re.fullmatch(session_id, bad), bad)
            with self.assertRaises(ValueError):
                live_recorder.check_session_id(bad)

    def test_the_sentences_that_the_tab_and_the_server_both_say_are_the_same_words(self):
        from gazewake import api_live, live
        tab = self.program()
        fallback = tab
        self.assertIn(json.dumps(live.BANNER_TEXT), fallback, "the tab's banner is the server's banner")
        self.assertIn(json.dumps(live.VERIFICATION_TEXT["unverified"]), fallback)
        self.assertIn(json.dumps(live.VERIFICATION_TEXT["synthetic"]), fallback)
        self.assertIn("the Alignment tab", tab)
        self.assertIn(f"{api_live.SHIFT_LIMIT_S:,} seconds", tab, "the tab names the shift limit of the Alignment tab")
        self.assertIn("--signals", tab)
        # the tab never says 'verified' for a source: the two honest words are 'Made-up data' and 'Unverified'
        self.assertIn('badgeMadeUp: "Made-up data",', tab)
        self.assertIn('badgeUnverified: "Unverified",', tab)

    def test_the_addresses_of_the_tab_are_routes_of_the_server(self):
        from gazewake import api_live, routes  # noqa: F401  (importing api_live registers its routes)
        sid, xid = "sine", "20231114-221320"
        tab = self.program()
        routes_used = (("GET", "api/live/status"), ("POST", "api/live/poll"), ("POST", f"api/live/sources/{sid}/start"), ("POST", f"api/live/sources/{sid}/stop"),
                       ("POST", "api/live/record/start"), ("POST", "api/live/record/stop"), ("GET", "api/live/sessions"), ("GET", f"api/live/sessions/{xid}"),
                       ("POST", f"api/live/sessions/{xid}/rebuild"), ("POST", "api/live/reload"))
        for method, path in routes_used:
            with self.subTest(f"{method} {path}"):
                self.assertIn(method, routes.methods_for(path))
        for literal in ('status: "api/live/status"', 'poll: "api/live/poll"', "`api/live/sources/${id}/start`", "`api/live/sources/${id}/stop`", 'recordStart: "api/live/record/start"',
                        'recordStop: "api/live/record/stop"', 'sessions: "api/live/sessions"', "`api/live/sessions/${id}`", "`api/live/sessions/${id}/rebuild`", 'reload: "api/live/reload"'):
            self.assertIn(literal, tab, f"the tab no longer spells {literal}")
        # every route of the feature is used by the tab (the server has no route that the page forgot), and the page uses no route that the server does not have
        have = {(m, r.regex.pattern) for r in routes._ROUTES for m in r.methods if "api/live/" in r.regex.pattern and m not in ("HEAD",)}
        self.assertEqual(len(have), len(routes_used))
        for rel, nouns in (("status", ("live",)), ("poll", ("poll",))):
            self.assertTrue(rel)
        api_js = self.program("api.js")
        for noun in ("live", "poll", "sources", "record", "sessions", "rebuild"):
            self.assertRegex(api_js, rf"\b{noun}: \"", f"api.js has no plain-language noun for '{noun}' (a failed request would be named badly)")

    def test_the_poll_the_tab_sends_is_the_poll_the_server_reads(self):
        """The body of a poll {streams: {id: {run, cursor, gaps}}, max}: the server's reader accepts what the tab writes, and refuses a float for a cursor."""
        from gazewake import api_live
        tab = self.program()
        for word in ("streams", "run:", "cursor:", "gaps:", "max:"):
            self.assertIn(word, tab, word)
        parsed = api_live.parse_poll({"streams": {"sine": {"run": None, "cursor": 0, "gaps": 0}, "ramp": {"run": 3, "cursor": 12, "gaps": 1}}, "max": 2000})
        self.assertTrue(parsed)
        for bad in ({"streams": {"sine": {"run": None, "cursor": 0.5, "gaps": 0}}, "max": 10}, {"streams": {"sine": {"run": None, "cursor": 0, "gaps": 0}}, "max": 2001},
                    {"streams": {"sine": {"run": None, "cursor": 0, "gaps": 0, "x": 1}}, "max": 10}):
            with self.assertRaises(Exception):
                api_live.parse_poll(bad)

    def test_the_tab_the_shell_test_and_the_switch_agree(self):
        from gazewake import features
        tabs = (WEB / "js" / "features.js").read_text(encoding="utf-8")
        self.assertRegex(tabs, r'\{ id: "live", label: "Live", module: "\./live\.js", feature: "live" \}', "the Live tab is not listed as an entry of the optional feature")
        self.assertIn("live", features.OPTIONAL_FEATURE_MODULES)
        self.assertIn("live", features.OPTIONAL_FEATURES)
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES["live"], ("gazewake.api_live",) if isinstance(features.OPTIONAL_FEATURE_MODULES["live"], tuple) else "gazewake.api_live")
        for rel in ("js/live.js", "css/live.css"):
            self.assertIn(rel, features.OPTIONAL_FEATURE_STATIC["live"])
            self.assertTrue((WEB / rel).is_file(), rel)

    def test_the_selftest_pages_are_served_to_the_developer_and_listed(self):
        """The three files of the harness are in the list of pages that the server serves in self-test mode (tests/test_round3_sync.py PAGES)."""
        sync = (ROOT / "tests" / "test_round3_sync.py").read_text(encoding="utf-8")
        for rel in ("static/selftest/live.html", "static/selftest/live.js", "static/selftest/live_cases.js"):
            self.assertIn(f'"{rel}"', sync, f"{rel} is not in the PAGES list of test_round3_sync.py")
        for rel in ("selftest/live.html", "selftest/live.js", "selftest/live_cases.js"):
            self.assertTrue((WEB / rel).is_file(), rel)
        page = (WEB / "selftest" / "live.html").read_text(encoding="utf-8")
        for rel in re.findall(r"(?:src|href)=\"([^\"#]+)\"", page):
            self.assertTrue((WEB / "selftest" / rel).resolve().is_file(), f"live.html names {rel}, which is not a file")

    def test_the_layout_test_knows_how_many_tabs_the_drawer_may_hold(self):
        """With the switch on for this feature alone the drawer has eight tabs, which is what the layout targets are built for; with every optional feature on there would be more than the layout
        test was ever shown (see the report of this phase: a decision for the owner, not a thing to hide here)."""
        tabs = (WEB / "js" / "features.js").read_text(encoding="utf-8")
        ids = re.findall(r'\{ id: "([a-z]+)"', tabs)
        optional = re.findall(r'\{ id: "([a-z]+)"[^}]*feature: "(stimulus|live|face|voice)"', tabs)
        always = [i for i in ids if i not in {o[0] for o in optional}]
        self.assertEqual(len(always), 7)
        layout = (WEB / "selftest" / "layout.js").read_text(encoding="utf-8")
        built_for = int(re.search(r"drawerTabsMax:\s*(\d+)", layout).group(1))
        self.assertGreaterEqual(built_for, len(always) + 1, "the drawer must hold the seven always-on tabs and one optional tab")


# ---------------------------------------------------------------------------------------------------------------------------------
# the guard must bite: planted files, each found at its line
# ---------------------------------------------------------------------------------------------------------------------------------
GOOD_POLLING = """export function mount(host, ctx, options = {}) {
  const timers = options.timers;
  function stopPolling() { if (timer !== null) { timers.clear(timer); timer = null; } }
  const onVisibility = () => { if (document.visibilityState === "hidden") stopPolling(); else if (shown) startPolling(); };
  document.addEventListener("visibilitychange", onVisibility);
  return {
    onHide() { shown = false; stopPolling(); },
    destroy() { stopPolling(); document.removeEventListener("visibilitychange", onVisibility); },
  };
}
"""

PLANTED = [
    # (scope, text, [(line, rule), ...])
    # ---- the picture is never read
    ("tab", "g.drawImage(video, 0, 0);\nconst d = g.getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback"), (2, "pixel-readback")]),
    ("tab", "const s = canvas.toDataURL();\ncanvas.toBlob(f);\nvideo.captureStream();\n", [(1, "pixel-readback"), (2, "pixel-readback"), (3, "pixel-readback")]),
    ("selftest", "const d = c.getContext('2d').getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback")]),
    ("selftest", "const f = new VideoFrame(video);\n", [(1, "pixel-readback")]),
    ("selftest", "createImageBitmap(canvas);\n", [(1, "pixel-readback")]),
    # ---- nothing is kept in the browser
    ("tab", "localStorage.setItem('window', 30);\n", [(1, "storage")]),
    ("tab", "sessionStorage.setItem('label', x);\n", [(1, "storage")]),
    ("tab", "const db = indexedDB.open('live');\n", [(1, "storage")]),
    ("tab", "const c = await caches.open('values');\n", [(1, "storage")]),
    ("tab", "document.cookie = 'a=1';\n", [(1, "storage")]),
    ("tab", "const h = await window.showSaveFilePicker();\n", [(1, "storage")]),
    ("tab", "const r = new FileReader();\n", [(1, "storage")]),
    ("tab", "prefs.set('live', id);\n", [(1, "prefs")]),
    ("tab", "const u = URL.createObjectURL(blob);\n", [(1, "object-url")]),
    ("selftest", "localStorage.setItem('a', 'b');\n", [(1, "storage")]),
    ("selftest", "const k = Object.keys(localStorage);\n", [(1, "storage")]),             # (the files of the self-test may not even look)
    ("selftest", "prefs.set('x', 1);\n", [(1, "prefs")]),
    ("selftest", "const u = URL.createObjectURL(blob);\n", [(1, "storage")]),
    # ---- no outside world, no markup from text
    ("tab", "const r = await fetch(url);\n", [(1, "network")]),
    ("tab", "const r = await fetch('api/live/status');\n", [(1, "network")]),
    ("tab", "navigator.sendBeacon('x', data);\n", [(1, "network")]),
    ("tab", "const s = new WebSocket('ws://x/y');\n", [(1, "network"), (1, "outside-address")]),
    ("tab", "const s = new EventSource('api/live/events');\n", [(1, "network")]),
    ("tab", "new Image().src = '/leak?' + t;\n", [(1, "network")]),
    ("tab", "item.innerHTML = `<b>${label}</b>`;\n", [(1, "html-sink")]),
    ("tab", "card.outerHTML = text;\n", [(1, "html-sink")]),
    ("tab", "box.insertAdjacentHTML('beforeend', text);\n", [(1, "html-sink")]),
    ("tab", "eval(code);\n", [(1, "eval")]),
    ("tab", "const f = new Function('a', body);\n", [(1, "eval")]),
    ("tab", "setTimeout('poll()', 250);\n", [(1, "eval")]),
    ("tab", "import { x } from 'https://cdn.example.com/x.js';\n", [(1, "outside-import"), (1, "outside-address")]),
    ("tab", "const m = await import(name);\n", [(1, "outside-import")]),
    ("tab", "const s = document.createElement('script');\n", [(1, "outside-element")]),
    ("tab", "const f = document.createElement('iframe');\n", [(1, "outside-element")]),
    ("tab", "host.append(el('img'));\n", [(1, "outside-element")]),
    ("tab", "el.setAttribute(\"style\", \"color: red\");\n", [(1, "inline-style")]),
    ("tab", "box.style.cssText = 'color: red';\n", [(1, "inline-style")]),
    ("tab", "const t = '<style>a { }</style>';\n", [(1, "inline-style")]),
    ("tab", "const r = await api.getJson('api/stimulus/runs');\n", [(1, "foreign-route")]),
    ("tab", "const r = await api.postJson(`api/rec/${rid}/live`, {});\n", [(1, "foreign-route")]),
    # ---- third-party code
    ("tab", "import Chart from 'chart.js';\n", [(1, "outside-import"), (1, "third-party")]),
    ("tab", "const plot = new uPlot(opts, data, host);\n", [(1, "third-party")]),
    ("tab", "const x = d3.scaleLinear();\n", [(1, "third-party")]),
    ("tab", "const p = window.Plotly.newPlot(host, data);\n", [(1, "third-party")]),
    ("selftest", "import { t } from '../vendor/dygraph.js';\n", [(1, "third-party"), (1, "unscanned-import")]),
    # ---- a claim about a device or a time
    ("tab", "const T = { a: \"This source works with a named band.\" };\n", [(1, "device-claim")]),
    ("tab", "const T = { a: \"Supports the Polar H10.\" };\n", [(1, "device-claim")]),
    ("tab", "const T = { a: \"Compatible with Pupil Labs Neon.\" };\n", [(1, "device-claim")]),
    ("tab", "const T = { a: \"Bluetooth heart rate belts are supported.\" };\n", [(1, "device-claim")]),
    ("tab", "const T = { a: \"Times are exact.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"The values are accurate to a millisecond.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"A verified source.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"Guaranteed to line up.\" };\n", [(1, "claim")]),
    # ---- what the guard does not read cannot be imported
    ("tab", "import { x } from './helper.js';\n", [(1, "unscanned-import")]),
    ("tab", "import './helper.js';\n", [(1, "unscanned-import")]),
    ("tab", "const m = await import('./helper.js');\n", [(1, "unscanned-import")]),
    ("tab", "import { y } from './sub/live_y.js';\n", [(1, "unscanned-import")]),
    ("tab", "import { z } from '../js/helpers.js';\n", [(1, "unscanned-import")]),
    ("tab", "import { s } from './statistics.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from './helper.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from './sub/live_h.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from './statistics_cases.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from '../stimulus/helper.js';\n", [(1, "unscanned-import")]),
    # ---- the self-test files
    ("selftest", "await fetch('https://example.com/');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "await fetch(`${api.base}api/live/status`);\n", [(1, "network")]),                  # only the result is posted
    ("selftest", "await fetch(api.base + 'api/live/poll');\n", [(1, "network")]),
    ("selftest", "const x = new XMLHttpRequest();\n", [(1, "network")]),
    ("selftest", "box.innerHTML = text;\n", [(1, "html-sink")]),
    ("selftest", "const d = new DOMParser();\n", [(1, "html-sink")]),
    ("selftest", "document.write(x);\n", [(1, "html-sink")]),
    ("selftest", "eval(x);\n", [(1, "eval")]),
    # ---- polling
    ("tab", GOOD_POLLING.replace("onHide() { shown = false; stopPolling(); }", "onHide() { shown = false; }"), [(7, "poll-not-cleared")]),
    ("tab", GOOD_POLLING.replace("destroy() { stopPolling(); document", "destroy() { document"), [(8, "poll-not-cleared")]),
    ("tab", GOOD_POLLING.replace(" document.removeEventListener(\"visibilitychange\", onVisibility);", ""), [(1, "visibility-listener-kept"), (8, "visibility-listener-kept")]),
    ("tab", GOOD_POLLING.replace("if (document.visibilityState === \"hidden\") stopPolling(); else if (shown) startPolling();", "if (shown) startPolling();"), [(1, "hidden-page-keeps-polling")]),
    ("tab", GOOD_POLLING + "const every = setInterval(poll, 250);\n", [(11, "set-interval")]),
]


class Bites(unittest.TestCase):
    """Every rule finds its planted file at the right line; the same words in comments, strings and allowed forms pass."""

    def test_every_planted_file_is_found_at_its_line(self):
        for scope, text, want in PLANTED:
            with self.subTest(scope=scope, text=text.strip().splitlines()[0][:60]):
                name = "live_planted.js"
                if scope == "tab" and "poll" not in {r for _, r in want} and not any(r in ("poll-not-cleared", "visibility-listener-kept", "hidden-page-keeps-polling", "set-interval") for _, r in want):
                    body = GOOD_POLLING + text                                     # (a planted line sits next to a tab that polls correctly: only the planted rule is found)
                    shift = GOOD_POLLING.count("\n")
                    want_here = [(line + shift, rule) for line, rule in want]
                else:
                    body, want_here = text, want
                got = [(f.line, f.rule) for f in scan_text(name, body, scope)]
                if scope == "tab" and body is text:
                    got = [g for g in got]                                          # (a planted polling file is judged as it stands)
                self.assertEqual(sorted(set(got)), sorted(set(want_here)))

    def test_a_good_polling_tab_is_clean_and_each_part_of_it_matters(self):
        self.assertEqual(scan_text("live.js", GOOD_POLLING, "tab"), [])

    def test_the_same_words_in_comments_strings_and_allowed_forms_pass(self):
        clean = [
            ("tab", GOOD_POLLING + "// no localStorage, no fetch, no getImageData, no setInterval here; Chart.js is not used\n"),
            ("tab", GOOD_POLLING + "/* innerHTML and drawImage and prefs are only words in a comment */\n"),
            ("tab", GOOD_POLLING + "const T = { a: \"Unverified\", b: \"Made-up data\", c: \"Not yet tested with a real device.\" };\n"),
            ("tab", GOOD_POLLING + "const note = \"fetch and localStorage are only words in this message\";\n"),
            ("tab", GOOD_POLLING + "const lane = `api/live/sources/${id}/start`;\nconst x = \"api/live/status\";\n"),
            ("tab", GOOD_POLLING + "const w = host.style.width;\nbox.style.width = `${w}px`;\nbox.textContent = label;\n"),
            ("tab", GOOD_POLLING + "import { isStale } from './api.js';\nimport { shortcutKey } from './keys.js';\n"),
            ("tab", GOOD_POLLING + "const re = /fetch|localStorage|getImageData/;\n"),
            ("tab", GOOD_POLLING + "const g = canvas.getContext(\"2d\");\ng.moveTo(0, 0);\ng.lineTo(1, 1);\ng.stroke();\ng.fillRect(0, 0, 3, 3);\n"),
            ("selftest", "const post = (payload) => fetch(`${api.base}api/selftest`, { method: 'POST', body: JSON.stringify(payload) });\n"),
            ("selftest", "import * as api from '../js/api.js';\nimport { mount } from '../js/live.js';\nimport { cases } from './live_cases.js';\n"),
            ("selftest", "// localStorage and getImageData are words in a comment\nconst s = 'fetch(url) in a message';\n"),
            ("selftest", "box.innerHTML = '';\n"),
        ]
        for scope, text in clean:
            with self.subTest(scope=scope, text=text.strip().splitlines()[-1][:70]):
                self.assertEqual(scan_text("live_ok.js", text, scope), [])

    def test_a_page_with_inline_code_or_an_outside_address_is_found(self):
        self.assertEqual([(f.line, f.rule) for f in scan_page("live.html", "<html>\n<script src=\"https://x.example/a.js\"></script>\n</html>")], [(2, "outside-import"), (2, "outside-address")])
        self.assertEqual([(f.line, f.rule) for f in scan_page("live.html", "<script>alert(1)</script>")], [(1, "outside-import")])
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("live.html", "<body onload=\"x()\">\n<img src=\"a.png\">\n</body>")), [(1, "inline-code"), (2, "outside-element")])
        self.assertEqual([(f.line, f.rule) for f in scan_page("live.html", "<style>a { }</style>")], [(1, "inline-code")])
        self.assertEqual([(f.line, f.rule) for f in scan_page("live.html", "<!-- <script>x</script> -->\n<script type=\"module\" src=\"live.js\"></script>")], [])
        self.assertEqual([(f.line, f.rule) for f in scan_css("live.css", "a { background: url(x.png); }\n@import 'b.css';")], [(1, "outside-address"), (2, "outside-address")])
        self.assertEqual(scan_css("live.css", "a { color: red; }"), [])

    def test_the_driver_scan_finds_a_picture_word_and_a_storage_word_but_not_the_listed_lines(self):
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "x = 1\npage.evaluate(\"c.getContext('2d').getImageData(0, 0, 1, 1)\")\n")], [(2, "pixel-readback")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "a = 1\nb = \"localStorage.getItem('run')\"\n")], [(2, "storage")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "# a comment about localStorage and getImageData\nok = 1\n")], [])
        self.assertEqual(scan_driver("d.py", "CLEAR_PREFS = \"try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}\"\n"), [])
        self.assertEqual(scan_driver("d.py", "put = ''.join(f\"localStorage.setItem({json.dumps('gazewake.' + k)}, 1);\" for k in prefs)\n"), [])

    def test_a_copy_of_the_real_files_with_one_planted_line_is_found_and_the_real_folder_is_unchanged(self):
        """The whole chain on a temporary copy: scan_tree finds each planted line in the right file, and the files of the program are not touched."""
        import shutil
        import tempfile
        before = {rel: (WEB / rel).read_bytes() for rel in ("js/live.js", "selftest/live_cases.js", "selftest/live.js", "selftest/live.html", "css/live.css")}
        with tempfile.TemporaryDirectory(prefix="gw live guard ") as d:
            web = Path(d) / "web"
            for sub in ("js", "selftest", "css"):
                (web / sub).mkdir(parents=True)
                for p in (WEB / sub).glob("live*"):
                    shutil.copy(p, web / sub / p.name)
            self.assertEqual(scan_tree(web)[0], [], "the copy of the real files is clean")
            target = web / "js" / "live.js"
            original = target.read_text(encoding="utf-8")
            lines = original.count("\n")
            for planted, rule in (("const d = ctx.getImageData(0, 0, 1, 1);", "pixel-readback"), ("localStorage.setItem('a', 1);", "storage"), ("fetch('api/live/status');", "network"),
                                  ("box.innerHTML = label;", "html-sink"), ("const s = setInterval(poll, 250);", "set-interval"), ("const T = 'works with a band';", "device-claim")):
                with self.subTest(rule):
                    target.write_text(original + planted + "\n", encoding="utf-8", newline="\n")
                    got = [(f.file, f.line, f.rule) for f in scan_tree(web)[0]]
                    self.assertIn(("live.js", lines + 1, rule), got)
            target.write_text(original.replace("onHide() { shown = false; stopPolling(); }", "onHide() { shown = false; }"), encoding="utf-8", newline="\n")
            self.assertIn("poll-not-cleared", [f.rule for f in scan_tree(web)[0]], "a tab whose onHide no longer stops the polling is found in the real file's own text")
            target.write_text(original, encoding="utf-8", newline="\n")
            cases = web / "selftest" / "live_cases.js"
            text = cases.read_text(encoding="utf-8")
            cases.write_text(text + "const k = Object.keys(localStorage);\n", encoding="utf-8", newline="\n")
            self.assertIn(("live_cases.js", text.count("\n") + 1, "storage"), [(f.file, f.line, f.rule) for f in scan_tree(web)[0]])
            helper = web / "js" / "live_extra.js"
            helper.write_text("export const x = 1;\n", encoding="utf-8", newline="\n")
            self.assertIn("live_extra.js", scan_tree(web)[1]["tab"], "a new file of the tab (live*.js) is read by the guard as soon as it exists")
        after = {rel: (WEB / rel).read_bytes() for rel in before}
        self.assertEqual(before, after)

    def test_a_tokenizer_failure_is_a_failure_not_a_pass(self):
        with self.assertRaises(TokenizeError):
            scan_text("live_bad.js", "const s = `never closed;\n", "tab")


if __name__ == "__main__":
    unittest.main()
