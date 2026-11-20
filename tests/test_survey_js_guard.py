"""Source guard for the front end of the Survey tab (plain Python; it reads the JavaScript as text and runs nothing).

The tab collects ANSWERS that people gave about a recording, and the import wizard reads spreadsheets of answers. Promises follow, and this file keeps them where a person
cannot see them:

  * THE PICTURE IS NEVER READ. No getImageData, createImageBitmap, drawImage, toDataURL, toBlob, captureStream, ImageCapture, grabFrame, readPixels or VideoFrame in
    gazewake/web/js/survey*.js or in the files of the self-test; the Python driver (tools/selftest_survey.py) carries small pieces of JavaScript in strings and gets the
    same rule, line by line.
  * NO ANSWER IS KEPT IN THE BROWSER. No localStorage, sessionStorage, IndexedDB, Cache API (caches), cookie, no file picker, and no FileReader (the wizard reads a picked file
    with File.arrayBuffer, a strict decoder and nothing else). The tab keeps ONE thing through the program's own `prefs`: the style of the files (comma or semicolon), under
    the one key STYLE_KEY; every other use of `prefs` is a finding. The cases of the self-test may READ the browser's storage (to prove that nothing was written there:
    `Object.keys(localStorage)` and `localStorage.getItem(`) and may touch `prefs` only under the literal key "survey.style"; the driver reads and clears the keys of the program
    in its throw-away browser (those lines are listed, and nothing else may name the browser's storage).
  * NO OUTSIDE WORLD. No request of its own (fetch, XMLHttpRequest, sendBeacon, WebSocket, EventSource, new Image): the requests go through api.js. No address on the
    internet, nothing imported that is not a sibling file, and the guard reads only the files its globs name, so the tab may import nothing it does not read: another
    survey*.js or one of the few program modules in PROGRAM_MAY_IMPORT (a helper under any other name is a finding "unscanned-import").
  * NO MARKUP FROM TEXT. Questions, answers, column titles of an imported file and the server's sentences reach the page as text (textContent, a value), never as HTML: no
    innerHTML and friends, no eval, no code made from text, no inline style text. The file that is handed to the browser is a Blob whose address is revoked again: every
    createObjectURL has its revokeObjectURL.
  * NOTHING IS SCORED OR JUDGED. The strings of survey*.js (comments cut out first) never speak of a score, a sum scale, reverse coding, a validated instrument, a diagnosis or
    an emotion. A word in a comment is not a use; a word in a string is. (The cases hold the list of these words as data and are not held to the rule.)
  * THE PAGE AND THE SERVER AGREE ON THEIR NUMBERS. The limits, kinds, address names and file names that survey.js and survey_import.js repeat are those of gazewake/survey.py,
    survey_import.py, server.py and api_survey.py; a change on one side that the other does not follow is a failure here.

The files of the SELF-TEST (gazewake/web/selftest/survey.js, survey_cases.js, survey.html) run in the same page as the program and are only served to the developer, so the
same rules hold there, with exactly the exceptions they need: they may wrap URL.createObjectURL to see what the tab hands to the browser (survey_cases.js only), build the
viewer's own page from index.html and post their result (the same two fetches as the other self-tests), read the tab's own style sheet from the same address
(fetch(new URL("../css/survey.css", import.meta.url)), once, in survey_cases.js only), import the layout measurement of the shell self-test (./layout.js, which only reads sizes)
and read the browser's storage in the two forms above.

How the scan works: the tokenizer of tests/test_aoi_js_guard.py (comments out; a second copy with the inside of strings, templates and regular expressions blanked, so that a
word in a message is not a use). A file it cannot read to its end is itself a failure. The guard must also bite: a planted file for each rule must be found at its line in a
temporary copy (the real folder is never changed), and files with the same words in comments, strings and allowed forms must pass.
Run:  python -I -B -X utf8 tests/test_survey_js_guard.py"""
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
from test_aoi_js_guard import (ADDRESS, CREATE_ELEMENT, FETCH_CALL, HTML_ASSIGN, HTML_SINKS, IMPORT_SPECIFIER, CONSTANT_TEXT, NETWORK, OUTSIDE_ELEMENT, PARSE_THE_PAGE,  # noqa: E402
                               PIXELS, SELFTEST_FETCH, Finding, TokenizeError, line_of, tokenize)

WEB = ROOT / "gazewake" / "web"
TOOLS = ROOT / "tools"

PROGRAM_GLOB = "survey*.js"                         # gazewake/web/js: the tab (and the import wizard, and any file they grow into)
SELFTEST_GLOBS = ("survey*.js",)                    # gazewake/web/selftest: the page of the harness and the cases
SELFTEST_PAGES = ("survey.html",)
CSS_GLOB = "survey*.css"
DRIVERS = ("selftest_survey.py",)
PROGRAM_MAY_IMPORT = {"api.js", "keys.js"}          # the program modules the tab may import (each has its own tests); every other import is a finding
SELFTEST_MAY_IMPORT_SIBLING = {"layout.js"}         # a file of the self-test folder that is not survey*.js but is pure measurement (it reads sizes; selftest_shell.py judges it)
MUST_SCAN_PROGRAM = {"survey.js", "survey_import.js"}
MUST_SCAN_SELFTEST = {"survey.js", "survey_cases.js", "survey.html"}
SOURCE_READER = "survey_cases.js"                   # the one self-test file that reads the program's own source (one read: the style sheet)
SOURCE_READS_ALLOWED = 1
BLOB_WRAPPER = "survey_cases.js"                    # the one self-test file that may name createObjectURL (it wraps it to see what the tab hands to the browser)
STORAGE_READER = "survey_cases.js"                  # the one self-test file that may READ the browser's storage
STYLE_KEY_LITERAL = "survey.style"

# ---------------------------------------------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------------------------------------------
STORAGE = (r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase|caches|cookie|showSaveFilePicker|showOpenFilePicker|FileReader|webkitRequestFileSystem)\b"
           r"|\bnavigator\s*\.\s*storage\b")
STORAGE_READ_OK = re.compile(r"\blocalStorage\s*\.\s*getItem\s*\(|(?<=Object\.keys\()localStorage\b")        # the two ways a case may LOOK at the storage
METHOD_NAMED_IMPORT = re.compile(r"\bimport\s*\(\s*\)\s*\{")          # `async import() { ... }`: a scene of the cases that is called "import", not a dynamic import
EVAL = r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]"
SOURCE_FETCH = re.compile(r"fetch\s*\(\s*new\s+URL\s*\(\s*(?:\"\.\./css/survey\.css\"|'\.\./css/survey\.css')")
PREFS = re.compile(r"\bprefs\b")
PREFS_CALL = re.compile(r"\bprefs\s*\.\s*(get|set)\s*\(\s*STYLE_KEY\b")
PREFS_IMPORT = re.compile(r"\bimport\s*\{[^}]*\bprefs\b[^}]*\}\s*from\b")
PREFS_ANY_CALL = re.compile(r"\bprefs\s*\.\s*(?:get|set|remove)\s*\(")
PREFS_LITERAL_CALL = re.compile(r"\bprefs\s*\.\s*(?:get|set|remove)\s*\(\s*[\"']" + re.escape(STYLE_KEY_LITERAL) + r"[\"']")
OBJECT_URL = re.compile(r"\bcreateObjectURL\b")
REVOKE_URL = re.compile(r"\brevokeObjectURL\b")
INLINE_STYLE = re.compile(r"\.\s*setAttribute\s*\(\s*[\"']style[\"']|\bcssText\b|<style\b", re.IGNORECASE)
HELPER_ELEMENT = re.compile(r"(?<![\w$.])el\s*\(\s*[\"'`](?:script|iframe|img|embed|object|video|audio)[\"'`]")      # survey.js and survey_import.js make elements through el(tag, ...)
# The words of a verdict or a score. Applied to the code with the comments cut out and the strings kept.
SCORING = re.compile(r"(?<![A-Za-z0-9_])scor(?:e|es|ed|ing)(?![A-Za-z0-9_])|sum[ -]scales?|reverse[ -]cod\w*|(?<![A-Za-z0-9_])validated(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])instruments?(?![A-Za-z0-9_])|"
                     r"diagnos\w*|(?<![A-Za-z0-9_])emotion\w*|(?<![A-Za-z0-9_])(?:anxiety|anxious|depress\w*)(?![A-Za-z0-9_])", re.IGNORECASE)

PROGRAM_RULES = [
    ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b")),
    ("storage", re.compile(STORAGE)),
    ("network", re.compile(rf"\b(?:{NETWORK})\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(rf"(?:\b|\.)(?:{HTML_SINKS})\b")),
    ("eval", re.compile(EVAL)),
]
SELFTEST_RULES = [
    ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b")),
    ("network", re.compile(r"\b(?:XMLHttpRequest|sendBeacon|WebSocket|EventSource|importScripts)\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(r"\b(?:insertAdjacentHTML|createContextualFragment|srcdoc|setHTMLUnsafe)\b|\bdocument\s*\.\s*write(?:ln)?\b")),
    ("eval", re.compile(EVAL)),
]


def importable(spec: str, scope: str) -> bool:
    """May a file of this scope import `spec` (a relative specifier)? The guard reads only the files that its globs name, so a file that it does not read must not be reachable:
    the tab may import a sibling survey*.js (read by the guard) and the few program modules listed in PROGRAM_MAY_IMPORT; a self-test file may import a sibling file the
    guard reads (or the pure measurement module of SELFTEST_MAY_IMPORT_SIBLING), or any module of the program (gazewake/web/js: those have tests of their own)."""
    if scope == "program":
        m = re.fullmatch(r"(?:\./|\.\./js/)([^/]+)", spec)
        return bool(m) and (fnmatch.fnmatchcase(m.group(1), PROGRAM_GLOB) or m.group(1) in PROGRAM_MAY_IMPORT)
    m = re.fullmatch(r"\./([^/]+)", spec)
    if m:
        return any(fnmatch.fnmatchcase(m.group(1), g) for g in SELFTEST_GLOBS) or m.group(1) in SELFTEST_MAY_IMPORT_SIBLING
    return re.fullmatch(r"\.\./js/[^/]+", spec) is not None


def scan_text(name: str, text: str, scope: str) -> list[Finding]:
    """The findings in one file. scope: "program" (gazewake/web/js/survey*.js) or "selftest"."""
    code, bare = tokenize(text)
    found: list[Finding] = []

    def add(pos: int, rule: str):
        found.append(Finding(name, line_of(bare, pos), rule))

    for rule, rx in (PROGRAM_RULES if scope == "program" else SELFTEST_RULES):
        for m in rx.finditer(bare):
            add(m.start(), rule)
    if scope == "program":
        for m in CREATE_ELEMENT.finditer(bare):                      # (the tag name is a string, which `bare` has blanked: read it in `code`)
            if OUTSIDE_ELEMENT.match(code[m.end():m.end() + 120]):
                add(m.start(), "outside-element")
        for m in HELPER_ELEMENT.finditer(code):
            if bare[m.start():m.start() + 3] == code[m.start():m.start() + 3]:
                add(m.start(), "outside-element")
        # the one thing kept in the browser is the style of the files: prefs.get(STYLE_KEY ...) and prefs.set(STYLE_KEY ...), nothing else
        imports = [m.span() for m in PREFS_IMPORT.finditer(bare)]
        allowed = {m.start() for m in PREFS_CALL.finditer(bare)}
        for m in PREFS.finditer(bare):
            if m.start() in allowed or any(a <= m.start() < b for a, b in imports):
                continue
            add(m.start(), "prefs")
        # a file handed to the browser is a Blob whose address is revoked again
        creates, revokes = list(OBJECT_URL.finditer(bare)), list(REVOKE_URL.finditer(bare))
        if len(creates) != len(revokes):
            add((creates or revokes)[0].start(), "object-url-not-revoked")
        for m in INLINE_STYLE.finditer(code):                        # (inline style text is forbidden by the page's policy; set styles with the style sheet)
            if bare[m.start():m.start() + 4] == code[m.start():m.start() + 4] or m.group(0).lower().startswith("<style"):       # (the start of the match is code, not text inside a string)
                add(m.start(), "inline-style")
        for m in SCORING.finditer(code):
            add(m.start(), "scoring-word")
    else:
        for m in re.finditer(STORAGE, bare):
            if name == STORAGE_READER and STORAGE_READ_OK.match(bare, m.start()):
                continue
            add(m.start(), "storage")
        # the cases may touch `prefs` only under the one key of the tab
        for m in PREFS_ANY_CALL.finditer(bare):
            if not PREFS_LITERAL_CALL.match(code, m.start()):
                add(m.start(), "prefs")
        for m in OBJECT_URL.finditer(bare):
            if name != BLOB_WRAPPER:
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
        page_spans = [m.span() for m in PARSE_THE_PAGE.finditer(code)]          # the harness builds the viewer's own index.html into itself; nothing else is parsed
        for m in re.finditer(r"\b(?:DOMParser|parseFromString)\b", bare):
            if not any(a <= m.start() < b for a, b in page_spans):
                add(m.start(), "html-sink")
        for m in HTML_ASSIGN.finditer(bare):
            end = bare.find(";", m.end())
            rest_end = bare.find("\n", m.end())
            stop = min(x for x in (end, rest_end, len(bare)) if x >= 0)
            if not CONSTANT_TEXT.match(code[m.end():stop]):
                add(m.start(), "html-sink")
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
    return found


def scan_css(name: str, css: str) -> list[Finding]:
    found = []
    for m in re.finditer(r"@import\b|\burl\s*\(|https?://", css, re.IGNORECASE):
        found.append(Finding(name, line_of(css, m.start()), "outside-address"))
    return found


def scan_tree(web: Path) -> tuple[list[Finding], dict[str, set[str]]]:
    """-> (the findings, the file names scanned per scope)."""
    found: list[Finding] = []
    seen: dict[str, set[str]] = {"program": set(), "selftest": set()}
    for path in sorted((web / "js").glob(PROGRAM_GLOB)):
        seen["program"].add(path.name)
        found += scan_text(path.name, path.read_text(encoding="utf-8"), "program")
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


# The driver (tools/selftest_survey.py) has the page run small pieces of JavaScript from strings. It reads no pixel. It names the browser's storage only to clear the keys of the
# program in its throw-away browser and to read the ones the tab might have written: those lines are recognised by what they touch.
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


def js_list(text: str, name: str) -> list[str]:
    m = re.search(rf"export const {name} = \[([^\]]*)\];", text)
    assert m, f"{name} is not defined as a list"
    return json.loads("[" + m.group(1) + "]")


def js_object_keys(text: str, name: str) -> list[str]:
    m = re.search(rf"export const {name} = \{{(.*?)\n\}};", text, re.S)
    assert m, f"{name} is not defined as an object"
    return re.findall(r"^\s{2}([a-z_]+): ", m.group(1), re.M)


# ---------------------------------------------------------------------------------------------------------------------------------
# the tests
# ---------------------------------------------------------------------------------------------------------------------------------
class RealTree(unittest.TestCase):
    def test_the_files_of_the_survey_tab_keep_the_promises(self):
        found, seen = scan_tree(WEB)
        self.assertEqual(found, [])
        self.assertTrue(MUST_SCAN_PROGRAM <= seen["program"], f"the guard did not find {sorted(MUST_SCAN_PROGRAM - seen['program'])}")
        self.assertTrue(MUST_SCAN_SELFTEST <= seen["selftest"], f"the guard did not find {sorted(MUST_SCAN_SELFTEST - seen['selftest'])}")

    def test_the_guard_reads_real_files_with_real_content(self):
        """A guard that scans empty files passes everything: the files it must read are not tiny, and the style sheet exists."""
        for rel, least in (("js/survey.js", 40_000), ("js/survey_import.js", 20_000), ("selftest/survey_cases.js", 40_000), ("selftest/survey.js", 2_000),
                           ("selftest/survey.html", 500), ("css/survey.css", 2_000)):
            with self.subTest(rel):
                self.assertGreater(len((WEB / rel).read_text(encoding="utf-8")), least)

    def test_the_driver_holds_no_picture_word_and_names_the_browsers_storage_only_where_it_clears_or_reads_the_keys_of_the_program(self):
        for name in DRIVERS:
            with self.subTest(name):
                self.assertTrue((TOOLS / name).is_file(), "the guard did not find a driver (a file was renamed?): change DRIVERS")
                self.assertEqual(scan_driver(name, (TOOLS / name).read_text(encoding="utf-8")), [])

    def test_the_tokenizer_reads_every_real_file_to_its_end(self):
        for folder, globs in ((WEB / "js", (PROGRAM_GLOB,)), (WEB / "selftest", SELFTEST_GLOBS)):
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

    def test_the_tab_keeps_one_thing_in_the_browser_and_hands_files_over_as_blobs(self):
        bare = tokenize((WEB / "js" / "survey.js").read_text(encoding="utf-8"))[1]
        self.assertEqual(len(PREFS_CALL.findall(bare)), 2, "the style of the files is read once and written once")
        self.assertEqual((len(OBJECT_URL.findall(bare)), len(REVOKE_URL.findall(bare))), (1, 1))
        wizard = tokenize((WEB / "js" / "survey_import.js").read_text(encoding="utf-8"))[1]
        self.assertEqual(len(PREFS.findall(wizard)), 0, "the import wizard keeps nothing in the browser")
        self.assertEqual(len(OBJECT_URL.findall(wizard)), 0)

    def test_the_cases_read_the_storage_of_the_browser_only_to_look(self):
        """The two allowed forms are the only mentions of the storage in the cases, and there are some (the cases prove that nothing was written)."""
        bare = tokenize((WEB / "selftest" / STORAGE_READER).read_text(encoding="utf-8"))[1]
        mentions = list(re.finditer(STORAGE, bare))
        self.assertGreaterEqual(len(mentions), 4)
        for m in mentions:
            self.assertTrue(STORAGE_READ_OK.match(bare, m.start()), f"line {line_of(bare, m.start())}: the storage is named in another form")

    def test_the_imports_of_the_tab_are_the_listed_program_modules(self):
        def specs_of(name):
            code, bare = tokenize((WEB / "js" / name).read_text(encoding="utf-8"))
            return sorted(m.group(2) for m in IMPORT_SPECIFIER.finditer(code) if bare.startswith("import", m.start()) and m.group(2) is not None)
        self.assertEqual(specs_of("survey.js"), ["./api.js", "./keys.js", "./survey_import.js"])
        self.assertEqual(specs_of("survey_import.js"), [], "the import wizard imports nothing (the tab hands it everything it needs)")


class PageAndServerAgree(unittest.TestCase):
    """The numbers, kinds, names and addresses that the page repeats are those of the server (a drift on one side is found here, not by a person)."""

    def program(self, name="survey.js"):
        return (WEB / "js" / name).read_text(encoding="utf-8")

    def test_the_limits_of_the_wizard_are_the_limits_of_the_server(self):
        from gazewake import server, survey_import
        wizard = self.program("survey_import.js")
        self.assertEqual(js_number(wizard, "MAX_BODY_BYTES"), server.MAX_BODY)
        self.assertEqual(js_number(wizard, "MAX_OFFSET_MIN"), survey_import.MAX_OFFSET_MIN)
        self.assertEqual(js_number(wizard, "MAX_LISTED_ROWS"), survey_import.MAX_LISTED_ROWS)
        self.assertEqual(js_list(wizard, "TIME_FORMATS"), list(survey_import.TIME_FORMATS))
        self.assertEqual(js_list(wizard, "DECIMALS"), list(survey_import.DECIMALS))

    def test_the_reasons_the_wizard_can_name_are_those_the_import_skips_rows_for(self):
        from gazewake import survey_import
        keys = js_object_keys(self.program("survey_import.js"), "KNOWN_REASONS")
        self.assertEqual(sorted(keys), sorted(survey_import.SKIP_TEXT))

    def test_the_kinds_and_the_limits_of_a_question_are_the_servers(self):
        from gazewake import survey
        tab = self.program()
        self.assertEqual(js_list(tab, "TYPES"), list(survey.TYPES))
        self.assertEqual(js_number(tab, "DEFAULT_TEXT_CHARS"), survey.DEFAULT_TEXT_CHARS)
        self.assertEqual(js_number(tab, "MAX_TEXT_CHARS"), survey.MAX_TEXT_ANSWER_CHARS)
        m = re.search(r"export const ID_RE = /\^(.+)\$/;", tab)
        self.assertIsNotNone(m)
        self.assertEqual("^" + m.group(1) + "$", "^" + survey.ID_RE.pattern + "$", "the page and the server disagree about what an id looks like")
        for good in ("a", "air_now", "q1", "a" * 40):
            self.assertTrue(re.fullmatch(m.group(1), good) and survey.check_id(good) is None, good)
        for bad in ("", "A", "1a", "a" * 41, "a-b", "a b", "ä"):
            self.assertFalse(re.fullmatch(m.group(1), bad) and survey.check_id(bad) is None, repr(bad))

    def test_the_addresses_of_the_tab_are_routes_of_the_server(self):
        from gazewake import api_survey, routes  # noqa: F401  (importing api_survey registers its routes)
        tab = self.program()
        for kind, path in (("GET", "api/survey/list"), ("POST", "api/survey/check"), ("PUT", "api/survey/walk_comfort"), ("GET", "api/rec/0123456789abcdef/survey"),
                           ("PUT", "api/rec/0123456789abcdef/survey"), ("GET", "api/rec/0123456789abcdef/survey/answers.csv"),
                           ("GET", "api/rec/0123456789abcdef/survey/table_with_survey.csv"), ("POST", "api/rec/0123456789abcdef/survey/import/preview"),
                           ("POST", "api/rec/0123456789abcdef/survey/import/commit")):
            with self.subTest(f"{kind} {path}"):
                self.assertIn(kind, routes.methods_for(path))
        for literal in ('list: "api/survey/list"', 'check: "api/survey/check"', "`api/survey/${sid}`", "`api/rec/${rid}/survey`", '"table_with_survey.csv" : "answers.csv"',
                        "`api/rec/${rid}/survey/import/preview`", "`api/rec/${rid}/survey/import/commit`"):
            self.assertIn(literal, tab, f"the page no longer spells {literal}")

    def test_the_names_of_the_downloaded_files_are_the_servers(self):
        """The page names the saved file itself (a.download); it must be the name the server gives (Content-Disposition)."""
        api = (ROOT / "gazewake" / "api_survey.py").read_text(encoding="utf-8")
        tab = self.program()
        self.assertIn('f"gazewake_survey_{sid}_answers.csv"', api)
        self.assertIn("f\"gazewake_{'_'.join(sids)}_table_with_survey.csv\"", api)
        self.assertIn("`gazewake_survey_${sid}_answers`", tab)
        self.assertIn("`gazewake_${sid}_table_with_survey`", tab)

    def test_the_style_key_is_the_one_the_cases_and_the_guard_know(self):
        self.assertIn(f'export const STYLE_KEY = "{STYLE_KEY_LITERAL}";', self.program())


PLANTED = [
    # (scope, file name, text, [(line, rule), ...])
    # ---- the picture is never read
    ("program", "survey_p1.js", "g.drawImage(video, 0, 0);\nconst d = g.getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback"), (2, "pixel-readback")]),
    ("program", "survey_p2.js", "createImageBitmap(video).then(() => 0);\n", [(1, "pixel-readback")]),
    ("program", "survey_p3.js", "const s = canvas.toDataURL();\n", [(1, "pixel-readback")]),
    ("selftest", "survey_p4.js", "const d = c.getContext('2d').getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback")]),
    # ---- no answer is kept in the browser
    ("program", "survey_s1.js", "localStorage.setItem('answers', data);\n", [(1, "storage")]),
    ("program", "survey_s2.js", "sessionStorage.setItem('answers', data);\n", [(1, "storage")]),
    ("program", "survey_s3.js", "const db = indexedDB.open('answers');\n", [(1, "storage")]),
    ("program", "survey_s4.js", "const c = await caches.open('answers');\n", [(1, "storage")]),
    ("program", "survey_s5.js", "document.cookie = 'a=1';\n", [(1, "storage")]),
    ("program", "survey_s6.js", "const h = await window.showSaveFilePicker();\n", [(1, "storage")]),
    ("program", "survey_s7.js", "prefs.set('answers', values);\n", [(1, "prefs")]),
    ("program", "survey_s8.js", "const last = prefs.get(\"survey.last\", null);\n", [(1, "prefs")]),
    ("program", "survey_s9.js", "const store = prefs;\nstore.set(STYLE_KEY, 1);\n", [(1, "prefs")]),
    ("program", "survey_s10.js", "prefs.remove(STYLE_KEY);\n", [(1, "prefs")]),
    ("program", "survey_s11.js", "const r = new FileReader();\n", [(1, "storage")]),
    ("selftest", "survey_s12.js", "localStorage.setItem('a', 'b');\n", [(1, "storage")]),
    ("selftest", "survey_cases.js", "localStorage.setItem('a', 'b');\nconst x = localStorage.getItem('a');\nconst k = Object.keys(localStorage);\nlocalStorage.removeItem('a');\nlocalStorage.clear();\n",
     [(1, "storage"), (4, "storage"), (5, "storage")]),                      # (the two forms of looking are allowed in the cases file; writing, removing and clearing are not)
    ("selftest", "survey_s13.js", "const k = Object.keys(localStorage);\n", [(1, "storage")]),                    # (a file other than the cases may not even look)
    ("selftest", "survey_s14.js", "const u = URL.createObjectURL(blob);\n", [(1, "storage")]),
    ("selftest", "survey_cases.js", "prefs.set(\"survey.other\", 1);\nrealApi.prefs.remove(\"survey.style\");\nprefs.get(key, 1);\n", [(1, "prefs"), (3, "prefs")]),
    ("program", "survey_s15.js", "const u = URL.createObjectURL(new Blob([b]));\n", [(1, "object-url-not-revoked")]),
    ("program", "survey_s16.js", "setTimeout(() => URL.revokeObjectURL(u), 1);\n", [(1, "object-url-not-revoked")]),
    # ---- no outside world, no markup from text
    ("program", "survey_t1.js", "const r = await fetch(url);\n", [(1, "network")]),
    ("program", "survey_t2.js", "navigator.sendBeacon('x', data);\n", [(1, "network")]),
    ("program", "survey_t3.js", "new Image().src = '/leak?' + t;\n", [(1, "network")]),
    ("program", "survey_t4.js", "item.innerHTML = `<b>${answer}</b>`;\n", [(1, "html-sink")]),
    ("program", "survey_t5.js", "item.innerHTML = '';\n", [(1, "html-sink")]),
    ("program", "survey_t6.js", "eval(code);\n", [(1, "eval")]),
    ("program", "survey_t7.js", "import { x } from 'https://cdn.example.com/x.js';\n", [(1, "outside-import"), (1, "outside-address")]),
    ("program", "survey_t8.js", "const m = await import(name);\n", [(1, "outside-import")]),
    ("program", "survey_t9.js", "const s = document.createElement('script');\n", [(1, "outside-element")]),
    ("program", "survey_t16.js", "const s = el(\"script\", \"x\");\n", [(1, "outside-element")]),
    ("program", "survey_t17.js", "host.append(el('img'));\n", [(1, "outside-element")]),
    ("program", "survey_u1.js", "el.setAttribute(\"style\", \"color: red\");\n", [(1, "inline-style")]),
    ("program", "survey_u2.js", "el.style.cssText = 'color: red';\n", [(1, "inline-style")]),
    ("program", "survey_u3.js", "const t = '<style>a { }</style>';\n", [(1, "inline-style")]),
    # ---- what the guard does not read cannot be imported
    ("program", "survey_t19.js", "const scenes = { async import() { return 1; } };\nconst m = await import(name);\nconst n = await import ();\n", [(2, "outside-import"), (3, "outside-import")]),
    ("program", "survey_t10.js", "import { x } from './helper.js';\n", [(1, "unscanned-import")]),
    ("program", "survey_t11.js", "import './helper.js';\n", [(1, "unscanned-import")]),
    ("program", "survey_t12.js", "const m = await import('./helper.js');\n", [(1, "unscanned-import")]),
    ("program", "survey_t13.js", "import { y } from './sub/survey_y.js';\n", [(1, "unscanned-import")]),
    ("program", "survey_t14.js", "import { z } from '../js/helpers.js';\n", [(1, "unscanned-import")]),
    ("program", "survey_t15.js", "import { w } from '../selftest/survey_cases.js';\n", [(1, "unscanned-import")]),
    ("program", "survey_t18.js", "import { s } from './statistics.js';\n", [(1, "unscanned-import")]),
    ("selftest", "survey_v6.js", "import { h } from './helper.js';\n", [(1, "unscanned-import")]),
    ("selftest", "survey_v7.js", "import { h } from './sub/survey_h.js';\n", [(1, "unscanned-import")]),
    ("selftest", "survey_v10.js", "import { h } from './statistics_cases.js';\n", [(1, "unscanned-import")]),
    # ---- the self-test files
    ("selftest", "survey_v8.js", "await fetch('https://example.com/');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "survey_v9.js", "await fetch(`${api.base}api/survey/list`);\n", [(1, "network")]),                         # only the page of the viewer and the result are fetched
    ("selftest", "survey_w1.js", "host.innerHTML = `<b>${label}</b>`;\n", [(1, "html-sink")]),
    ("selftest", "survey_w2.js", "const doc = new DOMParser().parseFromString(label, \"text/html\");\n", [(1, "html-sink")]),
    ("selftest", "survey_w3.js", "const t = await (await fetch(new URL(\"../js/other.js\", import.meta.url))).text();\n", [(1, "network")]),     # (a source read is only for the cases file, and only the style sheet)
    ("selftest", "survey_cases.js", "a = await fetch(new URL(\"../css/survey.css\", import.meta.url));\nb = await fetch(new URL(\"../css/survey.css\", import.meta.url));\n", [(2, "network")]),   # a second read where one is listed
    ("selftest", "survey_cases.js", "a = await fetch(new URL(\"../js/survey.js\", import.meta.url));\n", [(1, "network")]),                   # the style sheet is the only thing the cases may read
    ("selftest", "survey_w4.js", "const ws = new WebSocket('ws://x');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "survey_w5.js", "setTimeout('go()', 5);\n", [(1, "eval")]),
    # ---- nothing is scored or judged, in the strings of the page
    ("program", "survey_x1.js", "const t = \"Your score is 4.\";\n", [(1, "scoring-word")]),
    ("program", "survey_x2.js", "const t = `The sum scale is ${n}`;\n", [(1, "scoring-word")]),
    ("program", "survey_x3.js", "const t = 'reverse coding of the items';\n", [(1, "scoring-word")]),
    ("program", "survey_x4.js", "const t = 'a validated instrument';\nconst u = 'Scoring';\n", [(1, "scoring-word"), (2, "scoring-word")]),
    ("program", "survey_x5.js", "const t = 'a sign of anxiety';\nconst u = 'Emotional state';\n", [(1, "scoring-word"), (2, "scoring-word")]),
]

CLEAN = [
    # (scope, file name, text): the same words where they are no use
    ("program", "survey_c1.js", "// never getImageData, localStorage.setItem, fetch(url), item.innerHTML = name, a score, a sum scale\n/* nor caches.open,\n   nor eval(x); */\nconst x = 1;\n"),
    ("program", "survey_c2.js", "const note = \"no getImageData, no localStorage, no fetch( and no innerHTML in this file\";\nel.textContent = note;\n"),
    ("program", "survey_c3.js", "const re = /localStorage|getImageData|innerHTML/;\nconst n = a / b / c;\nel.textContent = `${re.source} ${n}`;\n"),
    ("program", "survey_c4.js", "import { prefs } from \"./api.js\";\nimport { shortcutKey } from \"./keys.js\";\nimport * as S from './survey_x.js';\n"
     "const u = new URL(\"../css/survey.css\", import.meta.url).href;\nconst link = document.createElement(\"link\");\nlink.href = u;\nconst b = document.createElement('button');\nb.textContent = reason;\n"
     "const p = el(\"p\", \"sv-p\", text);\nconst a = el(\"a\");\n"),
    ("program", "survey_c5.js", "const style = prefs.get(STYLE_KEY, \"csv\") === \"excel_de\" ? \"excel_de\" : \"csv\";\nprefs.set(STYLE_KEY, v);\n"),
    ("program", "survey_c6.js", "const url = URL.createObjectURL(new Blob([buffer], { type: item.type }));\nsetTimeout(() => URL.revokeObjectURL(url), 60000);\n"),
    ("program", "survey_c7.js", "const text = server.reason.trim();\nstatus.textContent = text;\nconst scoreboard = 1; const underscore = 2; const instrumental = 3; const emotive = 0;\nconst restore = 1;\n"),
    ("program", "survey_c8.js", "el.style.display = 'none';\nel.hidden = true;\nconst name = 'style';\n"),
    ("selftest", "survey_x1.js", "const quiet = a ? 'a score word is only a message here' : 0;\n"),                                  # (the cases hold the list of forbidden words; the scoring rule is for the page)
    ("selftest", "survey_x2.js", "const html = await (await fetch(api.base)).text();\nawait fetch(`${api.base}api/selftest`, { method: \"POST\" });\nconst doc = new DOMParser().parseFromString(html, \"text/html\");\n"
     "box.innerHTML = '<b>fixed</b>';\nconst realFetch = window.fetch;\nwindow.fetch = async () => new Response('{}');\nwindow.fetch = realFetch;\n"),
    ("selftest", "survey_x3.js", "import * as api from \"../js/api.js\";\nimport { cases } from \"./survey_cases.js\";\nconst { mount } = await import(\"../js/survey.js\");\nconst { measureLayout } = await import(\"./layout.js\");\n"),
    ("selftest", "survey_x5.js", "export const scenes = {\n  async import() {\n    return 1;\n  },\n};\n"),
    ("selftest", "survey_x4.js", "import * as api from \"../js/api.js\";\nconst { cases } = await import(\"./survey_cases.js\");\n// await fetch('https://example.com/') and getImageData are only said here\n"),
    ("selftest", "survey_cases.js", "const css = await (await fetch(new URL(\"../css/survey.css\", import.meta.url))).text();\n"
     "const realCreate = URL.createObjectURL;\nURL.createObjectURL = function (blob) { return realCreate.call(URL, blob); };\n"
     "const before = JSON.stringify(Object.fromEntries(Object.keys(localStorage).map((k) => [k, localStorage.getItem(k)])));\n"
     "realApi.prefs.remove(\"survey.style\");\nrealApi.prefs.get(\"survey.style\", null);\nconst banned = [['markup', /innerHTML|DOMParser/], ['storage', /localStorage|sessionStorage|indexedDB/]];\n"),
]


class Bites(unittest.TestCase):
    """The guard fails on each planted line, in a temporary copy of the layout, and passes the same words where they are comments, strings or allowed forms."""

    def plant(self, files: dict[tuple[str, str], str]) -> tuple[list[Finding], dict]:
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            (web / "js").mkdir(parents=True)
            (web / "selftest").mkdir()
            (web / "css").mkdir()
            for (scope, name), text in files.items():
                (web / ("js" if scope == "program" else "selftest") / name).write_text(text, encoding="utf-8")
            return scan_tree(web)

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

    def test_a_scoring_word_in_a_string_fails_and_the_same_word_in_a_comment_passes(self):
        for word in ("score", "Scores", "scored", "scoring", "sum scale", "sum-scale", "reverse coding", "reverse-coded", "validated", "instrument", "diagnosis", "emotion", "emotional", "anxiety", "depressed"):
            with self.subTest(word):
                self.assertEqual([f.rule for f in self.plant({("program", "survey_v.js"): f'const t = "{word}";\n'})[0]], ["scoring-word"])
                self.assertEqual(self.plant({("program", "survey_v.js"): f'// {word}\n/* {word} */\nconst t = 1;\n'})[0], [])
        for word in ("scoreboard", "underscore", "instrumental", "restored", "unvalidated", "validate", "an answer", "the total of the minutes", "chosen"):       # (whole words only)
            with self.subTest("allowed " + word):
                self.assertEqual(self.plant({("program", "survey_v.js"): f'const t = "{word}";\n'})[0], [])

    def test_the_findings_of_several_files_are_all_reported_with_their_own_file(self):
        found, seen = self.plant({("program", "survey_a.js"): "ok();\nlocalStorage.clear();\n", ("program", "survey_b.js"): "fetch(u);\n", ("selftest", "survey.js"): "getImageData(0, 0, 1, 1);\n",
                                  ("program", "other.js"): "localStorage.clear();\n"})
        self.assertEqual(found, [Finding("survey_a.js", 2, "storage"), Finding("survey_b.js", 1, "network"), Finding("survey.js", 1, "pixel-readback")])        # (the tab's files first, then the self-test's)
        self.assertEqual(seen["program"], {"survey_a.js", "survey_b.js"})                  # (other.js is not a file of the tab)

    def test_the_real_files_with_one_bad_line_added_are_caught_at_that_line(self):
        """Not only small planted files: a copy of the REAL files of the tab with one line added at the end must report exactly that line (the guard is not blind to a long file)."""
        for rel, line, rule in (("js/survey.js", "localStorage.setItem('answers', JSON.stringify(doc));", "storage"), ("js/survey_import.js", "fetch('/leak', { method: 'POST', body: text });", "network"),
                                ("js/survey.js", "host.innerHTML = answer.v;", "html-sink"), ("js/survey_import.js", "const px = canvas.getContext('2d').getImageData(0, 0, 1, 1);", "pixel-readback"),
                                ("selftest/survey_cases.js", "localStorage.setItem('answers', '1');", "storage"), ("selftest/survey.js", "navigator.sendBeacon('/x', results);", "network"),
                                ("js/survey.js", "const label = 'Your score is ' + total;", "scoring-word")):
            with self.subTest(f"{rel}: {line[:40]}"):
                with tempfile.TemporaryDirectory() as tmp:
                    web = Path(tmp) / "web"
                    for folder in ("js", "selftest", "css"):
                        (web / folder).mkdir(parents=True)
                        for path in (WEB / folder).glob("survey*"):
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
                    self.plant({("program", "survey_y.js"): text})

    def test_the_driver_scan_finds_planted_words_and_passes_the_allowed_forms(self):
        planted = [
            ("selftest_survey.py", "x = 1\nJ = \"c.getContext('2d').getImageData(0, 0, 1, 1)\"\n", [(2, "pixel-readback")]),
            ("selftest_survey.py", "J = \"video.captureStream()\"\n", [(1, "pixel-readback")]),
            ("selftest_survey.py", "J = \"localStorage.setItem('answers', 1)\"\n", [(1, "storage")]),
            ("selftest_survey.py", "J = \"sessionStorage.getItem('a')\"\n", [(1, "storage")]),
            ("selftest_survey.py", "J = \"indexedDB.open('a')\"\n", [(1, "storage")]),
        ]
        for name, text, want in planted:
            with self.subTest(text.strip().splitlines()[-1][:50]):
                self.assertEqual(sorted((f.line, f.rule) for f in scan_driver(name, text)), sorted(want))
        for text in ("# getImageData and localStorage are only mentioned in this comment\nx = 1\n", "J = \"localStorage.getItem('gazewake.survey.style')\"\n", "J = \"Object.keys(localStorage)\"\n",
                     "CLEAR_PREFS = \"try { localStorage.removeItem(k); } catch (e) {}\"\n", "J = \"window.__incidents\"\n"):
            with self.subTest("allowed " + text[:30]):
                self.assertEqual(scan_driver("selftest_survey.py", text), [])

    def test_a_planted_page_and_style_sheet_are_found(self):
        page = "<!doctype html>\n<!-- <script src=\"https://old.example\"></script> only a comment -->\n<script type=\"module\" src=\"survey.js\"></script>\n<script src=\"https://cdn.example.com/lib.js\"></script>\n<img src=\"x.png\">\n<script>alert(1)</script>\n"
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("survey.html", page)), sorted([(4, "outside-import"), (4, "outside-address"), (5, "outside-element"), (6, "outside-import")]))
        self.assertEqual(scan_page("survey.html", "<link rel=\"stylesheet\" href=\"../css/app.css\">\n<script type=\"module\" src=\"survey.js\"></script>\n"), [])
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("survey.html", "<div style=\"color: red\" onclick=\"go()\"></div>\n<style>a { }</style>\n")), [(1, "inline-code"), (1, "inline-code"), (2, "inline-code")])
        self.assertEqual([(f.line, f.rule) for f in scan_css("survey.css", ".a { color: red; }\n@import url(\"https://fonts.example.com/f.css\");\n.b { background: url(x.png); }\n")],
                         [(2, "outside-address"), (2, "outside-address"), (2, "outside-address"), (3, "outside-address")])

    def test_a_drifted_number_on_either_side_is_found(self):
        """The parity tests read the numbers from the files; a drifted copy must show up as a difference."""
        from gazewake import server, survey_import
        text = self.real("survey_import.js")
        self.assertEqual(js_number(text, "MAX_BODY_BYTES"), server.MAX_BODY)
        drifted = text.replace("export const MAX_BODY_BYTES = 1000000;", "export const MAX_BODY_BYTES = 2000000;")
        self.assertNotEqual(js_number(drifted, "MAX_BODY_BYTES"), server.MAX_BODY)
        self.assertEqual(js_number(text, "MAX_OFFSET_MIN"), survey_import.MAX_OFFSET_MIN)
        self.assertNotEqual(js_number(text.replace("MAX_OFFSET_MIN = 1440;", "MAX_OFFSET_MIN = 1500;"), "MAX_OFFSET_MIN"), survey_import.MAX_OFFSET_MIN)
        keys = js_object_keys(text, "KNOWN_REASONS")
        self.assertEqual(sorted(keys), sorted(survey_import.SKIP_TEXT))
        self.assertNotEqual(sorted(js_object_keys(text.replace("  no_answers:", "  no_answer:"), "KNOWN_REASONS")), sorted(survey_import.SKIP_TEXT))

    def real(self, name):
        return (WEB / "js" / name).read_text(encoding="utf-8")


class Tokenizer(unittest.TestCase):
    def test_comments_strings_and_regular_expressions_are_blanked(self):
        code, bare = tokenize("a = 'x // y'; // c\nb = /localStorage/.test(s); /* c\nd */ e = `t ${f('}')} u`;\n")
        self.assertEqual(code.count("\n"), bare.count("\n"))
        self.assertNotIn("localStorage", bare)
        self.assertNotIn("// c", code)


if __name__ == "__main__":
    unittest.main(verbosity=2)
