"""Source guard for the front end of the Stimulus feature (plain Python; it reads the JavaScript as text and runs nothing).

The feature shows study content (texts, colours, pictures, videos) in a window of its own, keeps a log of what that window's screen callbacks did, and puts the stimuli of a run
on the timeline. Promises follow, and this file keeps them where a person cannot see them:

  * THE STUDY'S PICTURE IS NEVER READ BACK. No getImageData, createImageBitmap, drawImage, toDataURL, toBlob, captureStream, ImageCapture, grabFrame, readPixels or VideoFrame in
    gazewake/web/js/stimulus*.js, in the presenter (gazewake/web/stimulus/) or in the files of the self-test. The presenter puts a picture or a video on the screen from a file the
    person chose; it never draws it into a canvas and never reads a pixel of it. The Python drivers carry small pieces of JavaScript in strings and get the same rule, line by
    line, with ONE counted exception: tools/selftest_stimulus_core.py makes a small test PNG from a canvas that it drew itself (a flat colour, never read from the screen).
  * NOTHING IS KEPT IN THE BROWSER. No localStorage, sessionStorage, IndexedDB, Cache API (caches), cookie, no file-system picker, no FileReader, no `prefs` of the program: the
    study, the log and the choices live in the run file on this PC (the server's) and in the page that is open, and nowhere else. The files of the self-test may not even look.
  * NO OUTSIDE WORLD. No request of its own (fetch, XMLHttpRequest, sendBeacon, WebSocket, EventSource, importScripts) in the tab or in the presenter: the requests go through
    js/api.js, to the program's own routes. No address on the internet anywhere, nothing imported that is not a sibling file, and the guard reads only the files its globs name, so a
    file may import nothing it does not read (a helper under another name is a finding "unscanned-import"). A picture or a video is shown from a Blob address of a file the person
    chose (createObjectURL, and every one has its revokeObjectURL).
  * NO THIRD-PARTY CODE. The presenter is own code: gazewake/web/stimulus/ holds exactly present.html, present.js and stimulus_core.js, and no file of the feature names a
    ready-made experiment library (jsPsych, PsychoJS, PsychoPy, lab.js and the like) in its code. A word in a comment is not a use; a word in a string or an identifier is.
  * NO MARKUP FROM TEXT. Study texts, run labels, file names and the server's sentences reach the page as text (textContent, a value), never as HTML: no innerHTML and friends, no
    eval, no code made from text, no inline style text. (The presenter sets colours through the style PROPERTIES of an element, which the page's policy allows.)
  * NO CLAIM ABOUT THE SCREEN OR THE PERSON. The strings of the tab and the presenter (comments cut out first) never say that a time is exact, precise, accurate, perfect or
    guaranteed. The log is "callbacks logged, gaps flagged".
  * THE PAGE AND THE SERVER AGREE ON THEIR NUMBERS AND WORDS. The limits, kinds, flags, addresses, sentences and file names that the page repeats are those of
    gazewake/stimulus.py, stimulus_store.py, api_stimulus.py, server.py and the annotation row; a change on one side that the other does not follow is a failure here.

The files of the SELF-TEST (gazewake/web/selftest/stimulus*.js, stimulus.html, stimulus_core.html) run in the same page as the program and are only served to the developer, so the
same rules hold there, with exactly the exceptions they need: they build the viewer's own page or post their result (the two fetches of the other self-tests), read the tab's own
style sheet from the same address (fetch(new URL("../css/stimulus.css", import.meta.url)), once, in stimulus_cases.js only), and wrap window.open to see what the tab opens.

How the scan works: the tokenizer of tests/test_aoi_js_guard.py (comments out; a second copy with the inside of strings, templates and regular expressions blanked, so that a word in a
message is not a use). A file it cannot read to its end is itself a failure. The guard must also bite: a planted file for each rule must be found at its line in a temporary copy
(the real folder is never changed), and files with the same words in comments, strings and allowed forms must pass.
Run:  python -I -B -X utf8 tests/test_stimulus_js_guard.py"""
import fnmatch
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_aoi_js_guard import (ADDRESS, CREATE_ELEMENT, FETCH_CALL, HTML_ASSIGN, HTML_SINKS, IMPORT_SPECIFIER, CONSTANT_TEXT, NETWORK,  # noqa: E402
                               PIXELS, SELFTEST_FETCH, Finding, TokenizeError, line_of, tokenize)

WEB = ROOT / "gazewake" / "web"
TOOLS = ROOT / "tools"

TAB_GLOB = "stimulus*.js"                           # gazewake/web/js: the tab (and any file it grows into)
PRESENTER_DIR = "stimulus"                          # gazewake/web/stimulus: the presenter page, own code
PRESENTER_FILES = {"present.html", "present.js", "stimulus_core.js"}          # and nothing else: a library dropped in there would not be read by the guard
SELFTEST_GLOBS = ("stimulus*.js",)                  # gazewake/web/selftest: the pages of the harnesses and the cases
SELFTEST_PAGES = ("stimulus.html", "stimulus_core.html")
CSS_GLOB = "stimulus*.css"
DRIVERS = ("selftest_stimulus.py", "selftest_stimulus_core.py")
TAB_MAY_IMPORT = {"./api.js", "./keys.js", "../stimulus/stimulus_core.js"}      # the program modules the tab may import (each has its own tests); every other import is a finding
PRESENTER_MAY_IMPORT = {"../js/api.js"}             # (the sibling files of the presenter folder are read by the guard too)
MUST_SCAN = {"tab": {"stimulus.js"}, "presenter": {"present.js", "stimulus_core.js"}, "selftest": {"stimulus.js", "stimulus_cases.js", "stimulus_core.js", "stimulus.html", "stimulus_core.html"}}
SOURCE_READER = "stimulus_cases.js"                 # the one self-test file that reads the program's own source (one read: the style sheet)
SOURCE_READS_ALLOWED = 1
# the one line of a driver that names a picture word: it makes a test PNG from a canvas that the driver drew (a flat colour), it reads nothing from the screen
DRIVER_PIXEL_EXCEPTION = {"selftest_stimulus_core.py": re.compile(r"c\.toBlob\(\(b\) => res\(new File\(\[b\], name, \{ type: 'image/png' \}\)\), 'image/png'\)")}
DRIVER_PIXEL_EXCEPTIONS_ALLOWED = {"selftest_stimulus_core.py": 1}
# the two lines of that driver that NAME the browser's storage as words to look for in the scheduler's source (a list of globals the pure scheduler must not touch, and the label of the
# check): they are Python data, not JavaScript that the page runs
DRIVER_STORAGE_EXCEPTION = {"selftest_stimulus_core.py": (re.compile(r"^FORBIDDEN_IN_CORE = \[\"window\", "), re.compile(r"report\.add\(\"core source: no localStorage, no network, no third-party name"))}
DRIVER_STORAGE_EXCEPTIONS_ALLOWED = {"selftest_stimulus_core.py": 2}

# ---------------------------------------------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------------------------------------------
STORAGE = (r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase|caches|cookie|showSaveFilePicker|showOpenFilePicker|FileReader|webkitRequestFileSystem)\b"
           r"|\bnavigator\s*\.\s*storage\b")
METHOD_NAMED_IMPORT = re.compile(r"\bimport\s*\(\s*\)\s*\{")          # `async import() { ... }`: a scene that is called "import", not a dynamic import
EVAL = r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]"
SOURCE_FETCH = re.compile(r"fetch\s*\(\s*new\s+URL\s*\(\s*(?:\"\.\./css/stimulus\.css\"|'\.\./css/stimulus\.css')")
PREFS = re.compile(r"\bprefs\b")
OBJECT_URL = re.compile(r"\bcreateObjectURL\b")
REVOKE_URL = re.compile(r"\brevokeObjectURL\b")
INLINE_STYLE = re.compile(r"\.\s*setAttribute\s*\(\s*[\"']style[\"']|\bcssText\b|<style\b", re.IGNORECASE)
HELPER_ELEMENT = re.compile(r"(?<![\w$.])el\s*\(\s*[\"'`](?:script|iframe|img|embed|object|video|audio)[\"'`]")      # stimulus.js makes elements through el(tag, ...)
PRESENTER_HELPER_ELEMENT = re.compile(r"(?<![\w$.])el\s*\(\s*[\"'`](?:script|iframe|embed|object|audio)[\"'`]")
PRESENTER_OUTSIDE_ELEMENT = re.compile(r"^[^)]*?[\"'`](?:script|iframe|embed|object|audio)[\"'`]")         # the presenter shows pictures (img) and videos (video): from a Blob address
NEW_IMAGE = re.compile(r"\bnew\s+Image\s*\(")
# a ready-made experiment or survey library, named in code (a string or an identifier)
THIRD_PARTY = re.compile(r"jspsych|psychojs|psychopy|(?<![A-Za-z0-9_])lab\.js|(?<![A-Za-z0-9_])labjs|pavlovia|opensesame|inquisit|gorilla\.sc|qualtrics|expyriment|presentation\.js", re.IGNORECASE)
# a claim about the screen or the clock, in a string: the log says what callbacks did, not that a time is exact
CLAIM = re.compile(r"(?<![A-Za-z0-9_])(?:exact|exactly|precise|precisely|accurate|accurately|accuracy|perfect|perfectly|guarantee|guarantees|guaranteed)(?![A-Za-z0-9_])", re.IGNORECASE)

PIXEL_RULE = ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b"))
TAB_RULES = [
    PIXEL_RULE,
    ("storage", re.compile(STORAGE)),
    ("network", re.compile(rf"\b(?:{NETWORK})\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(rf"(?:\b|\.)(?:{HTML_SINKS})\b")),
    ("eval", re.compile(EVAL)),
]
PRESENTER_RULES = [
    PIXEL_RULE,
    ("storage", re.compile(STORAGE)),
    ("network", re.compile(rf"\b(?:{NETWORK})\b")),                                  # (new Image is allowed here: a picture of a file the person chose; see NEW_IMAGE)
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
    if scope == "presenter":
        if spec in PRESENTER_MAY_IMPORT:
            return True
        m = re.fullmatch(r"\./([^/]+)", spec)
        return bool(m) and m.group(1) in PRESENTER_FILES
    m = re.fullmatch(r"\./([^/]+)", spec)                                              # a self-test file
    if m:
        return any(fnmatch.fnmatchcase(m.group(1), g) for g in SELFTEST_GLOBS)
    if re.fullmatch(r"\.\./js/[^/]+", spec):                                           # any module of the program (they have tests of their own)
        return True
    m = re.fullmatch(r"\.\./stimulus/([^/]+)", spec)                                   # the presenter's own files, which the guard reads
    return bool(m) and m.group(1) in PRESENTER_FILES


def scan_text(name: str, text: str, scope: str) -> list[Finding]:
    """The findings in one file. scope: "tab" (gazewake/web/js/stimulus*.js), "presenter" (gazewake/web/stimulus/*.js) or "selftest"."""
    code, bare = tokenize(text)
    found: list[Finding] = []

    def add(pos: int, rule: str):
        found.append(Finding(name, line_of(bare, pos), rule))

    for rule, rx in {"tab": TAB_RULES, "presenter": PRESENTER_RULES}.get(scope, SELFTEST_RULES):
        for m in rx.finditer(bare):
            add(m.start(), rule)
    if scope in ("tab", "presenter"):
        for m in CREATE_ELEMENT.finditer(bare):                      # (the tag name is a string, which `bare` has blanked: read it in `code`)
            if (OUTSIDE_ELEMENT_FOR[scope]).match(code[m.end():m.end() + 120]):
                add(m.start(), "outside-element")
        for m in (HELPER_ELEMENT if scope == "tab" else PRESENTER_HELPER_ELEMENT).finditer(code):
            if bare[m.start():m.start() + 3] == code[m.start():m.start() + 3]:
                add(m.start(), "outside-element")
        if scope == "tab":
            for m in PREFS.finditer(bare):
                add(m.start(), "prefs")
        creates, revokes = list(OBJECT_URL.finditer(bare)), list(REVOKE_URL.finditer(bare))
        if len(creates) != len(revokes):                              # a Blob address is revoked again
            add((creates or revokes)[0].start(), "object-url-not-revoked")
        if scope == "tab":
            for m in creates:                                         # the tab hands no file to the browser: its two downloads are plain links
                add(m.start(), "object-url")
        for m in INLINE_STYLE.finditer(code):                        # (inline style text is forbidden by the page's policy; set styles with the style sheet)
            if bare[m.start():m.start() + 4] == code[m.start():m.start() + 4] or m.group(0).lower().startswith("<style"):       # (the start of the match is code, not text inside a string)
                add(m.start(), "inline-style")
        for m in CLAIM.finditer(code):
            if not any(a <= m.start() < b for a, b in _string_spans(code, bare)):
                continue                                              # (a word that is code, not text, is no claim)
            add(m.start(), "timing-claim")
    else:
        for m in re.finditer(STORAGE, bare):
            add(m.start(), "storage")
        for m in PREFS.finditer(bare):
            add(m.start(), "prefs")
        for m in OBJECT_URL.finditer(bare):
            add(m.start(), "storage")
        reads = 0
        for m in FETCH_CALL.finditer(bare):                         # a CALL of fetch; the tests that replace window.fetch to see what is asked make no request
            if SELFTEST_FETCH.match(code, m.start()):
                continue
            if SOURCE_FETCH.match(code, m.start()) and name == SOURCE_READER:
                reads += 1
                if reads > SOURCE_READS_ALLOWED:
                    add(m.start(), "network")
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


OUTSIDE_ELEMENT_FOR = {
    "tab": re.compile(r"^[^)]*?[\"'`](?:script|iframe|img|embed|object|video|audio)[\"'`]"),
    "presenter": PRESENTER_OUTSIDE_ELEMENT,
}


def _string_spans(code: str, bare: str) -> list[tuple[int, int]]:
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
    seen: dict[str, set[str]] = {"tab": set(), "presenter": set(), "selftest": set()}
    for path in sorted((web / "js").glob(TAB_GLOB)):
        seen["tab"].add(path.name)
        found += scan_text(path.name, path.read_text(encoding="utf-8"), "tab")
    folder = web / PRESENTER_DIR
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if path.name not in PRESENTER_FILES:
                found.append(Finding(path.name, 1, "unscanned-file"))      # something else in the presenter's folder: not read, so not allowed (a library would go here)
            elif path.suffix == ".js":
                seen["presenter"].add(path.name)
                found += scan_text(path.name, path.read_text(encoding="utf-8"), "presenter")
            else:
                seen["presenter"].add(path.name)
                found += scan_page(path.name, path.read_text(encoding="utf-8"))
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


# The drivers (tools/selftest_stimulus.py, tools/selftest_stimulus_core.py) have the page run small pieces of JavaScript from strings. They read no pixel (with the one counted line of
# DRIVER_PIXEL_EXCEPTION) and name the browser's storage only to clear the keys of the program in their throw-away browser and to read the ones the page might have written.
DRIVER_PIXELS = re.compile(rf"\b(?:{PIXELS})\b")
DRIVER_STORAGE = re.compile(r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase)\b")
DRIVER_STORAGE_OK = re.compile(r"gazewake\.|Object\.keys\(localStorage\)|^\s*CLEAR_PREFS\s*=")


def scan_driver(name: str, text: str) -> list[Finding]:
    """Lines that are Python comments are not looked at."""
    found: list[Finding] = []
    exception = DRIVER_PIXEL_EXCEPTION.get(name)
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        if DRIVER_PIXELS.search(line) and not (exception and exception.search(line) and len(DRIVER_PIXELS.findall(line)) == 1):
            found.append(Finding(name, number, "pixel-readback"))
        if DRIVER_STORAGE.search(line) and not DRIVER_STORAGE_OK.search(line) and not any(rx.search(line) for rx in DRIVER_STORAGE_EXCEPTION.get(name, ())):
            found.append(Finding(name, number, "storage"))
    return sorted(set(found), key=lambda f: (f.file, f.line, f.rule))


# ---------------------------------------------------------------------------------------------------------------------------------
# the numbers and names that the page repeats from the server
# ---------------------------------------------------------------------------------------------------------------------------------
def js_number(text: str, name: str) -> int:
    m = re.search(rf"export const {name} = (\d[\d_]*);", text)
    assert m, f"{name} is not defined as a plain number"
    return int(m.group(1).replace("_", ""))


def js_list(text: str, name: str) -> list[str]:
    m = re.search(rf"export const {name} = \[([^\]]*)\];", text)
    assert m, f"{name} is not defined as a list"
    return json.loads("[" + m.group(1) + "]")


def js_string(text: str, name: str) -> str:
    m = re.search(rf"export const {name} = (\"(?:[^\"\\\n]|\\.)*\");", text)
    assert m, f"{name} is not defined as a plain string"
    return json.loads(m.group(1))


# ---------------------------------------------------------------------------------------------------------------------------------
# the tests
# ---------------------------------------------------------------------------------------------------------------------------------
class RealTree(unittest.TestCase):
    def test_the_files_of_the_stimulus_feature_keep_the_promises(self):
        found, seen = scan_tree(WEB)
        self.assertEqual(found, [])
        for scope, names in MUST_SCAN.items():
            self.assertTrue(names <= seen[scope], f"the guard did not find {sorted(names - seen[scope])} ({scope})")

    def test_the_presenters_folder_holds_exactly_its_own_three_files(self):
        """No library in the presenter's folder: it would be served and run, and the guard would not have read it."""
        self.assertEqual({p.name for p in (WEB / PRESENTER_DIR).iterdir()}, PRESENTER_FILES)
        for sub in WEB.iterdir():
            if sub.is_dir() and sub.name not in {"css", "js", "selftest", "vendor", PRESENTER_DIR}:
                self.fail(f"gazewake/web has a folder the guard does not know: {sub.name}")
        self.assertEqual({p.name for p in (WEB / "vendor").iterdir()}, {"leaflet"}, "the only third-party code of the program is the map library; no experiment library is vendored")

    def test_the_guard_reads_real_files_with_real_content(self):
        """A guard that scans empty files passes everything: the files it must read are not tiny, and the style sheets exist."""
        for rel, least in (("js/stimulus.js", 40_000), ("stimulus/stimulus_core.js", 25_000), ("stimulus/present.js", 25_000), ("stimulus/present.html", 3_000),
                           ("selftest/stimulus_cases.js", 40_000), ("selftest/stimulus_core.js", 10_000), ("selftest/stimulus.js", 2_000), ("selftest/stimulus.html", 500),
                           ("selftest/stimulus_core.html", 300), ("css/stimulus.css", 2_000), ("css/stimulus_present.css", 1_000)):
            with self.subTest(rel):
                self.assertGreater(len((WEB / rel).read_text(encoding="utf-8")), least)

    def test_the_drivers_hold_no_picture_word_and_name_the_browsers_storage_only_where_it_clears_or_reads_the_keys_of_the_program(self):
        for name in DRIVERS:
            with self.subTest(name):
                self.assertTrue((TOOLS / name).is_file(), "the guard did not find a driver (a file was renamed?): change DRIVERS")
                self.assertEqual(scan_driver(name, (TOOLS / name).read_text(encoding="utf-8")), [])

    def test_the_one_driver_line_with_a_picture_word_is_the_one_that_is_listed(self):
        """selftest_stimulus_core.py makes a test PNG from a canvas it drew itself. That is ONE line; a second one (or a changed one) is a finding, not a pass."""
        for name, rx in DRIVER_PIXEL_EXCEPTION.items():
            text = (TOOLS / name).read_text(encoding="utf-8")
            lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#") and DRIVER_PIXELS.search(ln)]
            self.assertEqual(len(lines), DRIVER_PIXEL_EXCEPTIONS_ALLOWED[name], f"{name}: the lines that name a picture word are {lines}")
            self.assertTrue(all(rx.search(ln) for ln in lines), f"{name}: a line that names a picture word is not the listed one: {lines}")

    def test_the_driver_lines_that_name_the_storage_as_words_to_look_for_are_the_listed_ones(self):
        for name, rxs in DRIVER_STORAGE_EXCEPTION.items():
            text = (TOOLS / name).read_text(encoding="utf-8")
            lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#") and DRIVER_STORAGE.search(ln) and not DRIVER_STORAGE_OK.search(ln)]
            self.assertEqual(len(lines), DRIVER_STORAGE_EXCEPTIONS_ALLOWED[name], f"{name}: the lines that name the storage are {lines}")
            self.assertTrue(all(any(rx.search(ln) for rx in rxs) for ln in lines), f"{name}: a line that names the storage is not a listed one: {lines}")

    def test_the_tokenizer_reads_every_real_file_to_its_end(self):
        for folder, globs in ((WEB / "js", (TAB_GLOB,)), (WEB / PRESENTER_DIR, ("*.js",)), (WEB / "selftest", SELFTEST_GLOBS)):
            for glob in globs:
                self.assertTrue(list(folder.glob(glob)), f"no file for {glob}")
                for path in sorted(folder.glob(glob)):
                    with self.subTest(path.name):
                        code, bare = tokenize(path.read_text(encoding="utf-8"))
                        self.assertEqual(code.count("\n"), bare.count("\n"))
                        self.assertEqual(len(code), len(bare))

    def test_the_source_reads_of_the_cases_are_the_one_that_is_listed(self):
        code = tokenize((WEB / "selftest" / SOURCE_READER).read_text(encoding="utf-8"))[0]
        self.assertEqual(len(SOURCE_FETCH.findall(code)), SOURCE_READS_ALLOWED,
                         "the cases read the program's source more (or less) often than the list says: look at the new line, then change SOURCE_READS_ALLOWED")
        every = [m for m in FETCH_CALL.finditer(code) if not SELFTEST_FETCH.match(code, m.start())]
        self.assertEqual(len(every), SOURCE_READS_ALLOWED, "the cases call fetch for something else than the style sheet")

    def test_the_tab_keeps_nothing_in_the_browser_and_the_presenter_hands_its_blobs_back(self):
        tab = tokenize((WEB / "js" / "stimulus.js").read_text(encoding="utf-8"))[1]
        self.assertEqual((len(PREFS.findall(tab)), len(OBJECT_URL.findall(tab))), (0, 0), "the tab keeps nothing in the browser and makes no Blob address")
        presenter = tokenize((WEB / PRESENTER_DIR / "present.js").read_text(encoding="utf-8"))[1]
        self.assertEqual(len(OBJECT_URL.findall(presenter)), len(REVOKE_URL.findall(presenter)))
        self.assertGreaterEqual(len(OBJECT_URL.findall(presenter)), 2, "the presenter makes a Blob address for a chosen file and one for the saved copy of the log")
        self.assertEqual(len(PREFS.findall(presenter)), 0)
        self.assertEqual(len(NEW_IMAGE.findall(presenter)), 1, "the presenter makes exactly one image object (for a picture of a file the person chose)")

    def test_the_imports_of_the_files_are_the_listed_modules(self):
        def specs_of(path):
            code, bare = tokenize(path.read_text(encoding="utf-8"))
            return sorted(m.group(2) for m in IMPORT_SPECIFIER.finditer(code) if bare.startswith("import", m.start()) and m.group(2) is not None)
        self.assertEqual(specs_of(WEB / "js" / "stimulus.js"), ["../stimulus/stimulus_core.js", "./api.js", "./keys.js"])
        self.assertEqual(specs_of(WEB / PRESENTER_DIR / "stimulus_core.js"), [], "the scheduler imports nothing: it is handed everything it needs")
        self.assertEqual(specs_of(WEB / PRESENTER_DIR / "present.js"), ["../js/api.js", "./stimulus_core.js"])

    def test_the_scheduler_names_no_global_of_the_page(self):
        """stimulus_core.js is pure: the page hands it the frame source, the clocks and the functions that show, hide and log. (tools/selftest_stimulus_core.py checks the same by name.)"""
        bare = tokenize((WEB / PRESENTER_DIR / "stimulus_core.js").read_text(encoding="utf-8"))[1]
        for word in ("window", "document", "performance", "requestAnimationFrame", "setTimeout", "setInterval", "fetch", "localStorage", "navigator", "location"):
            with self.subTest(word):
                self.assertIsNone(re.search(rf"(?<![A-Za-z0-9_$.]){word}(?![A-Za-z0-9_$])", bare), f"stimulus_core.js names {word}")


class PageAndServerAgree(unittest.TestCase):
    """The numbers, kinds, names, sentences and addresses that the page repeats are those of the server (a drift on one side is found here, not by a person)."""

    def program(self, name="stimulus.js"):
        return (WEB / "js" / name).read_text(encoding="utf-8")

    def presenter(self, name="stimulus_core.js"):
        return (WEB / PRESENTER_DIR / name).read_text(encoding="utf-8")

    def test_the_tab_and_the_server_use_the_same_basis_rule_prefix_and_limit(self):
        from gazewake import features, server, stimulus
        tab = self.program()
        self.assertEqual(js_list(tab, "BASES"), list(stimulus.BASES))
        self.assertEqual(js_list(tab, "RULES"), list(stimulus.ANCHOR_RULES))
        self.assertEqual(js_string(tab, "LANE_PREFIX"), stimulus.ID_PREFIX)
        self.assertEqual(js_number(tab, "MAX_RUN_FILE_BYTES"), server.MAX_BODY)
        self.assertEqual(js_string(tab, "FEATURE"), "stimulus")
        self.assertIn("stimulus", features.OPTIONAL_FEATURES)

    def test_the_sentences_that_the_tab_and_the_server_both_say_are_the_same_words(self):
        from gazewake import stimulus
        tab = self.program()
        self.assertIn(json.dumps(stimulus.WALL_CLOCK_CONFIRMATION), tab, "the tab's sentence beside the tick box is not the server's confirmation text")
        self.assertIn("callbacks logged, gaps flagged", tab)
        self.assertIn("callbacks logged, gaps flagged", self.presenter("present.js") + (WEB / PRESENTER_DIR / "present.html").read_text(encoding="utf-8") + self.presenter())
        self.assertEqual(stimulus.BASIS_WALL_TEXT, "PC clock assumed equal to the eye-tracker clock, not measured")

    def test_the_caps_of_the_annotation_row_are_the_servers_numbers_and_sentences(self):
        from gazewake import stimulus
        ann = self.program("annotations.js")
        m = re.search(r"export const IMPORT_LIMITS = Object\.freeze\(\{ perImport: (\d+), total: (\d+) \}\);", ann)
        self.assertIsNotNone(m)
        self.assertEqual((int(m.group(1)), int(m.group(2))), (stimulus.MAX_GENERATED, stimulus.MAX_TOTAL_NOTES))
        too_many = re.search(r"tooMany: \(n\) => `([^`]*)`", ann).group(1)
        full = re.search(r"full: \(n\) => `([^`]*)`", ann).group(1)

        def fill(template: str, n: int) -> str:
            out = template.replace('${Number(n).toLocaleString("en-US")}', f"{n:,}")
            out = out.replace('${IMPORT_LIMITS.perImport.toLocaleString("en-US")}', f"{stimulus.MAX_GENERATED:,}")
            return out.replace('${IMPORT_LIMITS.total.toLocaleString("en-US")}', f"{stimulus.MAX_TOTAL_NOTES:,}")
        for n in (301, 450):
            self.assertEqual(fill(too_many, n), stimulus.cap_problem(n, 0)["error"])
        for existing, new, replaced in ((998, 5, 0), (999, 3, 0), (990, 20, 4)):
            after = existing - replaced + new
            self.assertEqual(fill(full, after), stimulus.cap_problem(new, existing, replaced)["error"])
        self.assertIsNone(stimulus.cap_problem(300, 0))
        self.assertIsNone(stimulus.cap_problem(10, 990))

    def test_the_flags_the_presenter_writes_are_the_flags_the_server_reads(self):
        from gazewake import stimulus
        core = self.presenter()
        m = re.search(r"export const FLAGS = Object\.freeze\(\[(.*?)\]\);", core, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(json.loads("[" + m.group(1) + "]"), list(stimulus.FLAG_CODES))
        text = re.search(r"export const FLAG_TEXT = Object\.freeze\(\{(.*?)\}\);", core, re.S)
        self.assertIsNotNone(text)
        self.assertEqual(re.findall(r"^\s*([a-z0-9_]+): ", text.group(1), re.M), list(stimulus.FLAG_CODES))

    @staticmethod
    def flag_words(core: str) -> dict:
        """{code: words} of the presenter's FLAG_TEXT as written in the source."""
        block = re.search(r"export const FLAG_TEXT = Object\.freeze\(\{(.*?)\}\);", core, re.S).group(1)
        return {k: json.loads(v) for k, v in re.findall(r'^\s*([a-z0-9_]+): ("(?:[^"\\]|\\.)*"),?\s*$', block, re.M)}

    def test_the_flag_words_of_the_presenter_are_the_words_of_the_notes_on_the_timeline_and_claim_nothing_about_the_screen_or_the_person(self):
        """The tab and the presenter name a flag in exactly the words of the note that the server writes on the timeline (stimulus.FLAG_TEXT), and those words say what the
        callbacks did: nothing about what the screen showed or what a person saw (no 'so the person may not have seen it')."""
        from gazewake import stimulus
        core = self.presenter()
        words = self.flag_words(core)
        self.assertEqual(words, stimulus.FLAG_TEXT)
        for code, text in words.items():
            self.assertNotRegex(text, r"(?i)\b(person|participant|saw|seen|viewer|screen|so)\b", code)
        # the check bites: other words in the presenter's table are different from the server's, and a claim about the person is found by the rule
        changed = core.replace('page_hidden: "the page was hidden"', 'page_hidden: "This window was hidden, so the person may not have seen all of it."')
        self.assertNotEqual(self.flag_words(changed), stimulus.FLAG_TEXT)
        self.assertRegex(self.flag_words(changed)["page_hidden"], r"(?i)\b(person|seen|so)\b")

    def test_the_clock_step_limit_of_the_presenter_is_the_servers(self):
        from gazewake import stimulus
        timing = re.search(r"export const TIMING = Object\.freeze\(\{(.*?)\}\);", self.presenter(), re.S).group(1)
        m = re.search(r"\bclockStepMs:\s*([\d.]+)", timing)
        self.assertIsNotNone(m)
        self.assertEqual(float(m.group(1)), stimulus.CLOCK_STEP_MS)
        self.assertEqual(stimulus.CLOCK_STEP_NS, round(stimulus.CLOCK_STEP_MS * 1_000_000))

    def test_the_presenters_limits_are_the_servers_limits(self):
        from gazewake import stimulus
        core = self.presenter()
        limits = re.search(r"export const LIMITS = Object\.freeze\(\{(.*?)\}\);", core, re.S).group(1)
        for key, want in (("maxItems", stimulus.MAX_ITEMS), ("minDurationMs", stimulus.MIN_DURATION_MS), ("maxDurationMs", stimulus.MAX_DURATION_MS), ("maxIntervalMs", stimulus.MAX_INTERVAL_MS),
                          ("maxFixationMs", stimulus.MAX_FIXATION_MS), ("maxSeed", stimulus.MAX_SEED), ("maxIdChars", stimulus.MAX_ID_CHARS), ("maxTitleChars", stimulus.MAX_TITLE_CHARS),
                          ("maxTextChars", stimulus.MAX_TEXT_CHARS), ("maxGroupChars", stimulus.MAX_GROUP_CHARS), ("maxFileNameChars", stimulus.MAX_FILE_NAME_CHARS),
                          ("maxLabelChars", stimulus.MAX_RUN_LABEL_CHARS)):
            m = re.search(rf"\b{key}:\s*([\d_]+)", limits)
            self.assertIsNotNone(m, f"the presenter has no limit called {key}")
            self.assertEqual(int(m.group(1).replace("_", "")), want, key)
        budget = re.search(r"export const BUDGET = Object\.freeze\(\{(.*?)\}\);", core, re.S).group(1)
        self.assertEqual(int(re.search(r"\brefuseBytes:\s*([\d_]+)", budget).group(1).replace("_", "")), stimulus.MAX_LOG_BYTES)
        self.assertEqual(int(re.search(r"\bwarnBytes:\s*([\d_]+)", budget).group(1).replace("_", "")), stimulus.LOG_BUDGET_BYTES)

    def test_the_addresses_of_the_tab_and_the_presenter_are_routes_of_the_server(self):
        from gazewake import api_stimulus, routes  # noqa: F401  (importing api_stimulus registers its routes)
        rid, run = "0123456789abcdef", "0123456789abcdef"
        tab = self.program()
        for kind, path in (("GET", "api/stimulus/runs"), ("POST", "api/stimulus/runs"), ("GET", f"api/stimulus/runs/{run}"), ("GET", f"api/stimulus/runs/{run}/log.csv"),
                           ("GET", f"api/stimulus/runs/{run}/signal.csv"), ("PUT", f"api/stimulus/runs/{run}/parts/0"), ("POST", f"api/stimulus/runs/{run}/finish"),
                           ("GET", f"api/rec/{rid}/stimulus"), ("PUT", f"api/rec/{rid}/stimulus"), ("GET", f"api/rec/{rid}/stimulus/anchor"),
                           ("GET", f"api/rec/{rid}/stimulus/preview")):
            with self.subTest(f"{kind} {path}"):
                self.assertIn(kind, routes.methods_for(path))
        for literal in ('runs: "api/stimulus/runs"', "`api/stimulus/runs/${id}`", "`api/rec/${rid}/stimulus`", "`api/rec/${rid}/stimulus/anchor?flash=${flash}&frame=${frame}`",
                        "`api/rec/${rid}/stimulus/preview?run=${q.run}&basis=${q.basis}&rule=${q.rule}&confirmed=${q.confirmed ? 1 : 0}`", 'presenter: "static/stimulus/present.html"'):
            self.assertIn(literal, tab, f"the tab no longer spells {literal}")
        present = self.presenter("present.js")
        for literal in ("api/stimulus/runs", "/parts/", "/finish", "log.csv", "signal.csv"):
            self.assertIn(literal, present, f"the presenter no longer spells {literal}")
        page = (WEB / PRESENTER_DIR / "present.html").read_text(encoding="utf-8")
        for rel in re.findall(r"(?:src|href)=\"([^\"#]+)\"", page):
            if rel.startswith("data:"):
                continue
            self.assertTrue((WEB / PRESENTER_DIR / rel).resolve().is_file(), f"present.html names {rel}, which is not a file")

    def test_the_names_of_the_downloaded_files_are_the_servers(self):
        """The presenter's links and the tab's links lead to the two CSV routes; the saved copy of the log has a name of its own."""
        api = (ROOT / "gazewake" / "api_stimulus.py").read_text(encoding="utf-8")
        self.assertIn("gazewake_stimulus_", api)
        tab = self.program()
        self.assertIn('kind === "signal" ? "signal.csv" : "log.csv"', tab)

    def test_the_example_study_of_the_tab_is_a_study_the_server_accepts(self):
        from gazewake import stimulus
        m = re.search(r"export const EXAMPLE_STUDY = (\{.*?\n\});", self.program(), re.S)
        self.assertIsNotNone(m)
        example = json.loads(re.sub(r"([{,]\s*)([A-Za-z_]+)\s*:", r'\1"\2":', re.sub(r",(\s*[\]}])", r"\1", m.group(1))))        # (a JavaScript object written like JSON, keys unquoted)
        self.assertEqual(stimulus.validate_study(example)["title"], example["title"])

    def test_the_tab_the_shell_test_and_the_switch_agree(self):
        from gazewake import features
        tabs = (WEB / "js" / "features.js").read_text(encoding="utf-8")
        m = re.search(r'\{ id: "stimulus", label: "Stimulus", module: "\./stimulus\.js", feature: "stimulus" \}', tabs)
        self.assertIsNotNone(m, "the Stimulus tab is not listed as an entry of the optional feature")
        self.assertIn("stimulus", features.OPTIONAL_FEATURE_MODULES)
        shell = (WEB / "selftest" / "shell.js").read_text(encoding="utf-8")
        self.assertIn("metrics,gaze,alignment,aoi,stats,clap,survey,stimulus", shell)
        self.assertIn("survey:survey,stimulus:stimulus", shell)

    def test_the_generated_class_is_in_the_row_and_in_the_style_sheet(self):
        self.assertIn("gw-ann-generated", self.program("annotations.js"))
        self.assertIn(".gw-ann-generated", (WEB / "css" / "stimulus.css").read_text(encoding="utf-8"))


# the planted files: each must be found at its line
PLANTED = [
    # (scope, file name, text, [(line, rule), ...])
    # ---- the picture is never read
    ("tab", "stimulus_p1.js", "g.drawImage(video, 0, 0);\nconst d = g.getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback"), (2, "pixel-readback")]),
    ("presenter", "present.js", "createImageBitmap(video).then(() => 0);\n", [(1, "pixel-readback")]),
    ("presenter", "present.js", "const s = canvas.toDataURL();\ncanvas.toBlob(f);\nvideo.captureStream();\n", [(1, "pixel-readback"), (2, "pixel-readback"), (3, "pixel-readback")]),
    ("selftest", "stimulus_p4.js", "const d = c.getContext('2d').getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback")]),
    ("selftest", "stimulus_p5.js", "const f = new VideoFrame(video);\n", [(1, "pixel-readback")]),
    # ---- nothing is kept in the browser
    ("tab", "stimulus_s1.js", "localStorage.setItem('run', data);\n", [(1, "storage")]),
    ("presenter", "present.js", "sessionStorage.setItem('study', data);\n", [(1, "storage")]),
    ("presenter", "stimulus_core.js", "const db = indexedDB.open('log');\n", [(1, "storage")]),
    ("tab", "stimulus_s4.js", "const c = await caches.open('runs');\n", [(1, "storage")]),
    ("tab", "stimulus_s5.js", "document.cookie = 'a=1';\n", [(1, "storage")]),
    ("presenter", "present.js", "const h = await window.showSaveFilePicker();\n", [(1, "storage")]),
    ("tab", "stimulus_s7.js", "prefs.set('run', id);\n", [(1, "prefs")]),
    ("tab", "stimulus_s8.js", "const r = new FileReader();\n", [(1, "storage")]),
    ("selftest", "stimulus_s9.js", "localStorage.setItem('a', 'b');\n", [(1, "storage")]),
    ("selftest", "stimulus_s10.js", "const k = Object.keys(localStorage);\n", [(1, "storage")]),             # (the files of the self-test may not even look)
    ("selftest", "stimulus_s11.js", "prefs.set('x', 1);\n", [(1, "prefs")]),
    ("tab", "stimulus_s12.js", "const u = URL.createObjectURL(blob);\nsetTimeout(() => URL.revokeObjectURL(u), 1);\n", [(1, "object-url")]),     # (the tab makes no Blob address)
    ("presenter", "present.js", "const u = URL.createObjectURL(new Blob([b]));\n", [(1, "object-url-not-revoked")]),
    ("presenter", "present.js", "setTimeout(() => URL.revokeObjectURL(u), 1);\n", [(1, "object-url-not-revoked")]),
    ("selftest", "stimulus_s13.js", "const u = URL.createObjectURL(blob);\n", [(1, "storage")]),
    # ---- no outside world, no markup from text
    ("tab", "stimulus_t1.js", "const r = await fetch(url);\n", [(1, "network")]),
    ("presenter", "present.js", "const r = await fetch('api/stimulus/runs');\n", [(1, "network")]),
    ("presenter", "present.js", "navigator.sendBeacon('x', data);\n", [(1, "network")]),
    ("tab", "stimulus_t3.js", "new Image().src = '/leak?' + t;\n", [(1, "network")]),
    ("tab", "stimulus_t4.js", "item.innerHTML = `<b>${label}</b>`;\n", [(1, "html-sink")]),
    ("presenter", "present.js", "stage.innerHTML = item.text;\n", [(1, "html-sink")]),
    ("presenter", "present.js", "stage.insertAdjacentHTML('beforeend', item.text);\n", [(1, "html-sink")]),
    ("tab", "stimulus_t6.js", "eval(code);\n", [(1, "eval")]),
    ("presenter", "present.js", "const f = new Function('a', body);\n", [(1, "eval")]),
    ("tab", "stimulus_t7.js", "import { x } from 'https://cdn.example.com/x.js';\n", [(1, "outside-import"), (1, "outside-address")]),
    ("presenter", "present.js", "const m = await import(name);\n", [(1, "outside-import")]),
    ("tab", "stimulus_t9.js", "const s = document.createElement('script');\n", [(1, "outside-element")]),
    ("presenter", "present.js", "const s = document.createElement('script');\n", [(1, "outside-element")]),
    ("presenter", "present.js", "const f = document.createElement('iframe');\n", [(1, "outside-element")]),
    ("presenter", "present.js", "const a = document.createElement('audio');\n", [(1, "outside-element")]),
    ("tab", "stimulus_t16.js", "const s = el(\"script\", \"x\");\n", [(1, "outside-element")]),
    ("tab", "stimulus_t17.js", "host.append(el('img'));\n", [(1, "outside-element")]),
    ("tab", "stimulus_t18.js", "host.append(document.createElement('video'));\n", [(1, "outside-element")]),
    ("tab", "stimulus_u1.js", "el.setAttribute(\"style\", \"color: red\");\n", [(1, "inline-style")]),
    ("presenter", "present.js", "stage.style.cssText = 'color: red';\n", [(1, "inline-style")]),
    ("presenter", "present.js", "const t = '<style>a { }</style>';\n", [(1, "inline-style")]),
    # ---- what the guard does not read cannot be imported
    ("tab", "stimulus_i1.js", "import { x } from './helper.js';\n", [(1, "unscanned-import")]),
    ("tab", "stimulus_i2.js", "import './helper.js';\n", [(1, "unscanned-import")]),
    ("tab", "stimulus_i3.js", "const m = await import('./helper.js');\n", [(1, "unscanned-import")]),
    ("tab", "stimulus_i4.js", "import { y } from './sub/stimulus_y.js';\n", [(1, "unscanned-import")]),
    ("tab", "stimulus_i5.js", "import { z } from '../js/helpers.js';\n", [(1, "unscanned-import")]),
    ("tab", "stimulus_i6.js", "import { s } from './statistics.js';\n", [(1, "unscanned-import")]),
    ("tab", "stimulus_i7.js", "import { s } from '../stimulus/other.js';\n", [(1, "unscanned-import")]),
    ("presenter", "present.js", "import { s } from './helper.js';\n", [(1, "unscanned-import")]),
    ("presenter", "present.js", "import { s } from '../js/annotations.js';\n", [(1, "unscanned-import")]),
    ("presenter", "present.js", "import { s } from '../js/keys.js';\n", [(1, "unscanned-import")]),
    ("tab", "stimulus_i8.js", "const scenes = { async import() { return 1; } };\nconst m = await import(name);\nconst n = await import ();\n", [(2, "outside-import"), (3, "outside-import")]),
    ("selftest", "stimulus_v6.js", "import { h } from './helper.js';\n", [(1, "unscanned-import")]),
    ("selftest", "stimulus_v7.js", "import { h } from './sub/stimulus_h.js';\n", [(1, "unscanned-import")]),
    ("selftest", "stimulus_v10.js", "import { h } from './statistics_cases.js';\n", [(1, "unscanned-import")]),
    ("selftest", "stimulus_v11.js", "import { h } from '../stimulus/helper.js';\n", [(1, "unscanned-import")]),
    # ---- the self-test files
    ("selftest", "stimulus_v8.js", "await fetch('https://example.com/');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "stimulus_v9.js", "await fetch(`${api.base}api/stimulus/runs`);\n", [(1, "network")]),                  # only the result is posted
    ("selftest", "stimulus_w1.js", "host.innerHTML = `<b>${label}</b>`;\n", [(1, "html-sink")]),
    ("selftest", "stimulus_w2.js", "const doc = new DOMParser().parseFromString(label, \"text/html\");\n", [(1, "html-sink")]),
    ("selftest", "stimulus_w3.js", "const t = await (await fetch(new URL(\"../js/other.js\", import.meta.url))).text();\n", [(1, "network")]),
    ("selftest", "stimulus_cases.js", "a = await fetch(new URL(\"../css/stimulus.css\", import.meta.url));\nb = await fetch(new URL(\"../css/stimulus.css\", import.meta.url));\n", [(2, "network")]),
    ("selftest", "stimulus_cases.js", "a = await fetch(new URL(\"../js/stimulus.js\", import.meta.url));\n", [(1, "network")]),
    ("selftest", "stimulus_w4.js", "const ws = new WebSocket('ws://x');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "stimulus_w5.js", "setTimeout('go()', 5);\n", [(1, "eval")]),
    # ---- third-party code, in code (a string or a name), not in a comment
    ("tab", "stimulus_y1.js", "const lib = 'jsPsych';\n", [(1, "third-party")]),
    ("presenter", "present.js", "const t = new PsychoJS.Trial();\n", [(1, "third-party")]),
    ("presenter", "present.js", "const m = 'powered by lab.js';\n", [(1, "third-party")]),
    ("selftest", "stimulus_y4.js", "const x = window.jsPsych;\n", [(1, "third-party")]),
    ("presenter", "stimulus_core.js", "const psychopy = 1;\n", [(1, "third-party")]),
    # ---- no claim about the screen or the clock, in the strings
    ("tab", "stimulus_z1.js", "const t = \"The time is exact.\";\n", [(1, "timing-claim")]),
    ("presenter", "present.js", "const t = `Exactly when light left the screen`;\n", [(1, "timing-claim")]),
    ("presenter", "present.js", "const t = 'a precise stamp';\nconst u = 'an accurate clock';\n", [(1, "timing-claim"), (2, "timing-claim")]),
    ("tab", "stimulus_z4.js", "const t = 'guaranteed on time';\nconst u = 'perfectly timed';\n", [(1, "timing-claim"), (2, "timing-claim")]),
]

CLEAN = [
    # (scope, file name, text): the same words where they are no use
    ("tab", "stimulus_c1.js", "// never getImageData, localStorage.setItem, fetch(url), item.innerHTML = name, jsPsych, an exact time\n/* nor caches.open,\n   nor eval(x); */\nconst x = 1;\n"),
    ("tab", "stimulus_c2.js", "const note = \"no getImageData, no localStorage, no fetch( and no innerHTML in this file\";\nel.textContent = note;\n"),
    ("tab", "stimulus_c3.js", "const re = /localStorage|getImageData|innerHTML/;\nconst n = a / b / c;\nel.textContent = `${re.source} ${n}`;\n"),
    ("tab", "stimulus_c4.js", "import { isStale } from \"./api.js\";\nimport { shortcutKey } from \"./keys.js\";\nimport { FLAG_TEXT } from \"../stimulus/stimulus_core.js\";\nimport * as S from './stimulus_x.js';\n"
     "const u = new URL(\"../css/stimulus.css\", import.meta.url).href;\nconst link = document.createElement(\"link\");\nlink.href = u;\nconst b = document.createElement('button');\nb.textContent = reason;\n"
     "const p = el(\"p\", \"st-p\", text);\nconst a = el(\"a\");\n"),
    ("tab", "stimulus_c5.js", "el.style.display = 'none';\nel.hidden = true;\nconst name = 'style';\nconst reader = 1; const filereader = 2; const cookies = 3;\n"),
    ("tab", "stimulus_c6.js", "const t = \"This log says what callbacks did. It does not say when light left the screen.\";\nconst n = 'no gap above 1.5 refresh intervals';\n"),
    ("presenter", "present.js", "import * as core from \"./stimulus_core.js\";\nimport { getJson, postJson, putJson, url, isStale } from \"../js/api.js\";\n"
     "const img = new Image();\nconst v = document.createElement(\"video\");\nconst href = URL.createObjectURL(file);\nURL.revokeObjectURL(href);\nstage.style.backgroundColor = colour;\n"
     "video.requestVideoFrameCallback(cb);\nnoteVideoFrame(meta);\n"),
    ("presenter", "present.js", "const a = document.createElement(\"a\");\nconst b = document.createElement('img');\nconst d = el(\"div\", \"pr-box\");\nconst n = el('video');\n"),
    ("presenter", "stimulus_core.js", "// jsPsych and PsychoJS are not used. Exactly: a comment is not a use.\nexport const X = 1;\n"),
    ("selftest", "stimulus_x1.js", "const quiet = a ? 'a message about exact words is only a message here' : 0;\n"),                     # (the claim rule is for the strings of the program)
    ("selftest", "stimulus_x2.js", "const html = await (await fetch(api.base)).text();\nawait fetch(`${api.base}api/selftest`, { method: \"POST\" });\n"
     "box.innerHTML = '<b>fixed</b>';\nconst realFetch = window.fetch;\nwindow.fetch = async () => new Response('{}');\nwindow.fetch = realFetch;\nconst open = window.open;\nwindow.open = () => null;\n"),
    ("selftest", "stimulus_x3.js", "import * as api from \"../js/api.js\";\nimport { cases } from \"./stimulus_cases.js\";\nimport * as core from \"../stimulus/stimulus_core.js\";\n"
     "const { mount } = await import(\"../js/stimulus.js\");\n"),
    ("selftest", "stimulus_x5.js", "export const scenes = {\n  async import() {\n    return 1;\n  },\n};\n"),
    ("selftest", "stimulus_x4.js", "import * as api from \"../js/api.js\";\nconst { cases } = await import(\"./stimulus_cases.js\");\n// await fetch('https://example.com/') and getImageData are only said here\n"),
    ("selftest", "stimulus_cases.js", "const css = await (await fetch(new URL(\"../css/stimulus.css\", import.meta.url))).text();\n"
     "const frame = document.createElement('iframe');\nwindow.dispatchEvent(new MessageEvent('message', { data: 1 }));\n"),
]


class Bites(unittest.TestCase):
    """The guard fails on each planted line, in a temporary copy of the layout, and passes the same words where they are comments, strings or allowed forms."""

    def plant(self, files: dict[tuple[str, str], str]) -> tuple[list[Finding], dict]:
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            for folder in ("js", "selftest", "css", PRESENTER_DIR):
                (web / folder).mkdir(parents=True)
            for (scope, name), text in files.items():
                folder = {"tab": "js", "presenter": PRESENTER_DIR, "selftest": "selftest"}[scope]
                (web / folder / name).write_text(text, encoding="utf-8")
            return scan_tree(web)

    def only_the_planted(self, found: list[Finding], name: str) -> list[Finding]:
        return [f for f in found if f.file == name and f.rule != "unscanned-file"]

    def test_every_rule_finds_its_planted_line(self):
        for scope, name, text, want in PLANTED:
            with self.subTest(f"{scope}/{name}: {text.strip().splitlines()[-1][:50]}"):
                found, _ = self.plant({(scope, name): text})
                self.assertEqual(sorted((f.line, f.rule) for f in found), sorted(want))
                self.assertTrue(all(f.file == name for f in found))

    def test_the_same_words_in_comments_strings_and_allowed_forms_pass(self):
        for scope, name, text in CLEAN:
            with self.subTest(f"{scope}/{name}: {text.strip().splitlines()[0][:50]}"):
                found, _ = self.plant({(scope, name): text})
                self.assertEqual(found, [])

    def test_a_claim_word_in_a_string_fails_and_the_same_word_in_a_comment_passes(self):
        for word in ("exact", "Exactly", "precise", "precisely", "accurate", "accuracy", "perfect", "perfectly", "guarantee", "guaranteed"):
            for scope, name in (("tab", "stimulus_v.js"), ("presenter", "present.js")):
                with self.subTest(f"{scope} {word}"):
                    self.assertEqual([f.rule for f in self.plant({(scope, name): f'const t = "{word}";\n'})[0]], ["timing-claim"])
                    self.assertEqual(self.plant({(scope, name): f'// {word}\n/* {word} */\nconst t = 1;\n'})[0], [])
        for word in ("exactness", "inexact", "imprecise", "perfectionist", "guaranteeing", "a frame", "the callbacks logged, gaps flagged"):       # (whole words only)
            with self.subTest("allowed " + word):
                self.assertEqual(self.plant({("tab", "stimulus_v.js"): f'const t = "{word}";\n'})[0], [])

    def test_a_third_party_name_in_a_string_or_a_name_fails_and_the_same_name_in_a_comment_passes(self):
        for name_in_code in ("jsPsych", "jspsych-html-keyboard-response", "PsychoJS", "psychopy", "lab.js", "labjs", "Pavlovia", "OpenSesame", "Qualtrics"):
            with self.subTest(name_in_code):
                self.assertEqual([f.rule for f in self.plant({("presenter", "present.js"): f'const lib = "{name_in_code}";\n'})[0]], ["third-party"])
                self.assertEqual(self.plant({("presenter", "present.js"): f'// {name_in_code}\n/* {name_in_code} */\nconst t = 1;\n'})[0], [])
        self.assertEqual(self.plant({("tab", "stimulus_v.js"): 'const t = "slab.json and a collab.js file";\n'})[0], [])         # (not the name of a library: "lab.js" must stand alone)

    def test_a_file_in_the_presenters_folder_that_the_guard_does_not_read_is_a_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            for folder in ("js", "selftest", "css", PRESENTER_DIR):
                (web / folder).mkdir(parents=True)
            (web / PRESENTER_DIR / "jspsych.js").write_text("export const x = 1;\n", encoding="utf-8")
            (web / PRESENTER_DIR / "present.js").write_text("export const y = 1;\n", encoding="utf-8")
            found, seen = scan_tree(web)
        self.assertEqual(found, [Finding("jspsych.js", 1, "unscanned-file")])
        self.assertEqual(seen["presenter"], {"present.js"})

    def test_the_findings_of_several_files_are_all_reported_with_their_own_file(self):
        found, seen = self.plant({("tab", "stimulus_a.js"): "ok();\nlocalStorage.clear();\n", ("tab", "stimulus_b.js"): "fetch(u);\n", ("selftest", "stimulus.js"): "getImageData(0, 0, 1, 1);\n",
                                  ("tab", "other.js"): "localStorage.clear();\n", ("presenter", "present.js"): "sessionStorage.clear();\n"})
        self.assertEqual(found, [Finding("stimulus_a.js", 2, "storage"), Finding("stimulus_b.js", 1, "network"), Finding("present.js", 1, "storage"), Finding("stimulus.js", 1, "pixel-readback")])
        self.assertEqual(seen["tab"], {"stimulus_a.js", "stimulus_b.js"})                  # (other.js is not a file of the feature)

    def test_the_real_files_with_one_bad_line_added_are_caught_at_that_line(self):
        """Not only small planted files: a copy of the REAL files with one line added at the end must report exactly that line (the guard is not blind to a long file)."""
        for rel, line, rule in (("js/stimulus.js", "localStorage.setItem('runs', JSON.stringify(doc));", "storage"), ("js/stimulus.js", "fetch('/leak', { method: 'POST', body: text });", "network"),
                                ("js/stimulus.js", "host.innerHTML = answer.label;", "html-sink"), ("stimulus/present.js", "const px = canvas.getContext('2d').getImageData(0, 0, 1, 1);", "pixel-readback"),
                                ("stimulus/present.js", "sessionStorage.setItem('study', '1');", "storage"), ("stimulus/present.js", "navigator.sendBeacon('/x', log);", "network"),
                                ("stimulus/stimulus_core.js", "const lib = 'jsPsych';", "third-party"), ("stimulus/present.js", "const claim = 'The stamps are exact.';", "timing-claim"),
                                ("selftest/stimulus_cases.js", "localStorage.setItem('answers', '1');", "storage"), ("selftest/stimulus.js", "navigator.sendBeacon('/x', results);", "network"),
                                ("selftest/stimulus_core.js", "const d = g.getImageData(0, 0, 1, 1);", "pixel-readback")):
            with self.subTest(f"{rel}: {line[:40]}"):
                with tempfile.TemporaryDirectory() as tmp:
                    web = Path(tmp) / "web"
                    for folder in ("js", "selftest", "css", PRESENTER_DIR):
                        (web / folder).mkdir(parents=True)
                    for folder, glob in (("js", "stimulus*"), ("selftest", "stimulus*"), ("css", "stimulus*"), (PRESENTER_DIR, "*")):
                        for path in (WEB / folder).glob(glob):
                            (web / folder / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
                    target = web / rel
                    text = target.read_text(encoding="utf-8")
                    target.write_text(text.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")
                    found, _ = scan_tree(web)
                    self.assertEqual([(f.file, f.line, f.rule) for f in found], [(Path(rel).name, text.rstrip("\n").count("\n") + 2, rule)])

    def test_a_file_the_tokenizer_cannot_finish_is_an_error_not_a_pass(self):
        for text in ("const s = 'unclosed;\nlocalStorage.clear();\n", "const t = `open template\n", "/* open comment\n", "const r = /open;\n"):
            with self.subTest(text[:20]):
                with self.assertRaises(TokenizeError):
                    self.plant({("presenter", "present.js"): text})

    def test_the_driver_scan_finds_planted_words_and_passes_the_allowed_forms(self):
        planted = [
            ("selftest_stimulus.py", "x = 1\nJ = \"c.getContext('2d').getImageData(0, 0, 1, 1)\"\n", [(2, "pixel-readback")]),
            ("selftest_stimulus.py", "J = \"video.captureStream()\"\n", [(1, "pixel-readback")]),
            ("selftest_stimulus.py", "J = \"c.toBlob((b) => res(b))\"\n", [(1, "pixel-readback")]),                            # (the one allowed line is for selftest_stimulus_core.py only)
            ("selftest_stimulus.py", "J = \"c.toBlob((b) => res(new File([b], name, { type: 'image/png' })), 'image/png')\"\n", [(1, "pixel-readback")]),
            ("selftest_stimulus_core.py", "J = \"c.toBlob((b) => res(new File([b], name, { type: 'image/png' })), 'image/png') + g.getImageData(0, 0, 1, 1)\"\n", [(1, "pixel-readback")]),
            ("selftest_stimulus_core.py", "J = \"c.toBlob((b) => res(b), 'image/jpeg')\"\n", [(1, "pixel-readback")]),
            ("selftest_stimulus.py", "J = \"localStorage.setItem('run', 1)\"\n", [(1, "storage")]),
            ("selftest_stimulus.py", "J = \"sessionStorage.getItem('a')\"\n", [(1, "storage")]),
            ("selftest_stimulus.py", "J = \"indexedDB.open('a')\"\n", [(1, "storage")]),
            ("selftest_stimulus.py", "FORBIDDEN_IN_CORE = [\"window\", \"localStorage\"]\n", [(1, "storage")]),                      # (the listed lines are for selftest_stimulus_core.py only)
            ("selftest_stimulus_core.py", "J = \"localStorage.setItem('a', 1)\"\n", [(1, "storage")]),
        ]
        for name, text, want in planted:
            with self.subTest(text.strip().splitlines()[-1][:60]):
                self.assertEqual(sorted((f.line, f.rule) for f in scan_driver(name, text)), sorted(want))
        for name, text in (("selftest_stimulus.py", "# getImageData and localStorage are only mentioned in this comment\nx = 1\n"),
                           ("selftest_stimulus.py", "J = \"localStorage.getItem('gazewake.analysis')\"\n"), ("selftest_stimulus.py", "J = \"Object.keys(localStorage)\"\n"),
                           ("selftest_stimulus.py", "CLEAR_PREFS = \"try { localStorage.removeItem(k); } catch (e) {}\"\n"), ("selftest_stimulus.py", "J = \"window.__incidents\"\n"),
                           ("selftest_stimulus_core.py", "J = \"c.toBlob((b) => res(new File([b], name, { type: 'image/png' })), 'image/png'); });\"\n"),
                           ("selftest_stimulus_core.py", "FORBIDDEN_IN_CORE = [\"window\", \"document\", \"localStorage\", \"sessionStorage\", \"indexedDB\"]\n")):
            with self.subTest("allowed " + text[:30]):
                self.assertEqual(scan_driver(name, text), [])

    def test_a_planted_page_and_style_sheet_are_found(self):
        page = "<!doctype html>\n<!-- <script src=\"https://old.example\"></script> only a comment -->\n<script type=\"module\" src=\"stimulus.js\"></script>\n<script src=\"https://cdn.example.com/lib.js\"></script>\n<img src=\"x.png\">\n<script>alert(1)</script>\n"
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("stimulus.html", page)), sorted([(4, "outside-import"), (4, "outside-address"), (5, "outside-element"), (6, "outside-import")]))
        self.assertEqual(scan_page("stimulus.html", "<link rel=\"stylesheet\" href=\"../css/app.css\">\n<script type=\"module\" src=\"stimulus.js\"></script>\n"), [])
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("present.html", "<div style=\"color: red\" onclick=\"go()\"></div>\n<style>a { }</style>\n")), [(1, "inline-code"), (1, "inline-code"), (2, "inline-code")])
        self.assertEqual([(f.line, f.rule) for f in scan_page("present.html", "<script type=\"module\" src=\"present.js\"></script>\n<!-- jsPsych is not used -->\n<p>Powered by jsPsych</p>\n")], [(3, "third-party")])
        self.assertEqual([(f.line, f.rule) for f in scan_css("stimulus.css", ".a { color: red; }\n@import url(\"https://fonts.example.com/f.css\");\n.b { background: url(x.png); }\n")],
                         [(2, "outside-address"), (2, "outside-address"), (2, "outside-address"), (3, "outside-address")])

    def test_a_drifted_number_on_either_side_is_found(self):
        """The parity tests read the numbers from the files; a drifted copy must show up as a difference."""
        from gazewake import server, stimulus
        text = (WEB / "js" / "stimulus.js").read_text(encoding="utf-8")
        self.assertEqual(js_number(text, "MAX_RUN_FILE_BYTES"), server.MAX_BODY)
        self.assertNotEqual(js_number(text.replace("export const MAX_RUN_FILE_BYTES = 1000000;", "export const MAX_RUN_FILE_BYTES = 2000000;"), "MAX_RUN_FILE_BYTES"), server.MAX_BODY)
        self.assertEqual(js_list(text, "BASES"), list(stimulus.BASES))
        self.assertNotEqual(js_list(text.replace('["wall_clock", "flash_anchors"]', '["wall_clock", "flash_anchor"]'), "BASES"), list(stimulus.BASES))
        self.assertEqual(js_string(text, "LANE_PREFIX"), stimulus.ID_PREFIX)
        self.assertNotEqual(js_string(text.replace('export const LANE_PREFIX = "stim-";', 'export const LANE_PREFIX = "stm-";'), "LANE_PREFIX"), stimulus.ID_PREFIX)
        ann = (WEB / "js" / "annotations.js").read_text(encoding="utf-8")
        drifted = ann.replace("perImport: 300", "perImport: 301")
        self.assertNotEqual(drifted, ann)
        self.assertIn("perImport: 300, total: 1000", ann)


class Tokenizer(unittest.TestCase):
    def test_comments_strings_and_regular_expressions_are_blanked(self):
        code, bare = tokenize("a = 'x // y'; // c\nb = /localStorage/.test(s); /* c\nd */ e = `t ${f('}')} u`;\n")
        self.assertEqual(code.count("\n"), bare.count("\n"))
        self.assertNotIn("localStorage", bare)
        self.assertNotIn("// c", code)


if __name__ == "__main__":
    unittest.main(verbosity=2)
