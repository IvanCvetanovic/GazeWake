"""Source guard for the front end of the Statistics tab (plain Python; it reads the JavaScript as text and runs nothing).

The tab lays out numbers about REAL walks and hands the person files that describe them. Promises follow, and this file keeps them where a person cannot see them:

  * THE PICTURE IS NEVER READ. No getImageData, createImageBitmap, drawImage, toDataURL, toBlob, captureStream, ImageCapture, grabFrame, readPixels or VideoFrame in
    gazewake/web/js/statistics*.js or in the files of the self-test; the Python driver (tools/selftest_stats.py) carries small pieces of JavaScript in strings and gets the
    same rule, line by line.
  * NO STUDY NUMBER IS KEPT IN THE BROWSER. No localStorage, sessionStorage, IndexedDB, Cache API (caches), cookie, no file picker or file reader. The tab keeps ONE thing
    through the program's own `prefs`: the style of the files (comma or semicolon), under the one key STYLE_KEY; every other use of `prefs` is a finding. (The driver reads
    and clears the keys of the program in its throw-away browser; those lines are listed, and nothing else may name the browser's storage.)
  * NO OUTSIDE WORLD. No request of its own (fetch, XMLHttpRequest, sendBeacon, WebSocket, EventSource, new Image): the requests go through api.js. No address on the
    internet, nothing imported that is not a sibling file, and the guard reads only the files its globs name, so the tab may import nothing it does not read: another
    statistics*.js or one of the few program modules in PROGRAM_MAY_IMPORT (a helper under any other name is a finding "unscanned-import").
  * NO MARKUP FROM TEXT. Names of walks, typed labels of marks and the server's sentences reach the page as text (textContent, a value), never as HTML: no innerHTML and
    friends, no eval, no code made from text, no inline style text. The file that is handed to the browser is a Blob whose address is revoked again: every createObjectURL
    has its revokeObjectURL.
  * NO VERDICT WORDS IN THE PAGE. The strings of statistics*.js (comments cut out first) never say "significant", never "prove" or "proof", never name a test of normality, and
    never call an effect "small", "medium" or "large". A word in a comment is not a use; a word in a string is.
  * THE SENTENCES OF THE PAGE ARE THE SERVER'S. SERVER_SENTENCES in statistics.js, and the made-up answers in statistics_cases.js, repeat sentences that gazewake/stats.py
    writes; each must equal the constant of the same name (so that a change on one side cannot go unnoticed).

The files of the SELF-TEST (gazewake/web/selftest/stats.js, statistics_cases.js, stats.html) run in the same page as the program and are only served to the developer, so the
same rules hold there, with exactly the exceptions they need: they may wrap URL.createObjectURL to see what the tab hands to the browser (statistics_cases.js only), build the
viewer's own page from index.html and post their result (the same two fetches as the other self-tests), read the tab's own source files from the same address
(fetch(new URL("../js/x.js", import.meta.url)) and its style sheet, at most twice, in statistics_cases.js only: it is how a case reads the source it judges).

How the scan works: the tokenizer of tests/test_aoi_js_guard.py (comments out; a second copy with the inside of strings, templates and regular expressions blanked, so that a
word in a message is not a use). A file it cannot read to its end is itself a failure. The guard must also bite: a planted file for each rule must be found at its line in a
temporary copy (the real folder is never changed), and files with the same words in comments, strings and allowed forms must pass.
Run:  python -I -B -X utf8 tests/test_stats_js_guard.py"""
import fnmatch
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

PROGRAM_GLOB = "statistics*.js"                     # gazewake/web/js: the tab (and any file it grows into)
SELFTEST_GLOBS = ("stats*.js", "statistics*.js")     # gazewake/web/selftest: the page of the harness and the cases
SELFTEST_PAGES = ("stats.html",)
CSS_GLOB = "statistics*.css"
DRIVERS = ("selftest_stats.py",)
PROGRAM_MAY_IMPORT = {"api.js", "segments.js", "units.js"}       # the program modules the tab may import (each has its own tests); every other import is a finding
MUST_SCAN_PROGRAM = {"statistics.js"}
MUST_SCAN_SELFTEST = {"stats.js", "statistics_cases.js", "stats.html"}
SOURCE_READER = "statistics_cases.js"               # the one self-test file that reads the program's own source (two reads: the style sheet, then the script)
SOURCE_READS_ALLOWED = 2
BLOB_WRAPPER = "statistics_cases.js"                # the one self-test file that may name createObjectURL (it wraps it to see what the tab hands to the browser)

# ---------------------------------------------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------------------------------------------
STORAGE = (r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase|caches|cookie|showSaveFilePicker|showOpenFilePicker|FileReader|webkitRequestFileSystem)\b"
           r"|\bnavigator\s*\.\s*storage\b")
EVAL = r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]"
SOURCE_FETCH = re.compile(r"fetch\s*\(\s*new\s+URL\s*\(\s*(?:\"\.\./(?:js|css)/|`\.\./(?:js|css)/)")
PREFS = re.compile(r"\bprefs\b")
PREFS_CALL = re.compile(r"\bprefs\s*\.\s*(get|set)\s*\(\s*STYLE_KEY\b")
PREFS_IMPORT = re.compile(r"\bimport\s*\{[^}]*\bprefs\b[^}]*\}\s*from\b")
OBJECT_URL = re.compile(r"\bcreateObjectURL\b")
REVOKE_URL = re.compile(r"\brevokeObjectURL\b")
INLINE_STYLE = re.compile(r"\.\s*setAttribute\s*\(\s*[\"']style[\"']|\bcssText\b|<style\b", re.IGNORECASE)
# The words of a verdict. Applied to the code with the comments cut out and the strings kept: a word in a comment is not a use, a word in a string is.
VERDICT = re.compile(r"significan\w*|(?<![A-Za-z0-9_])prov(?:e|es|ed|ing|en)(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])proofs?(?![A-Za-z0-9_])|normality|shapiro|kolmogorov|"
                     r"(?<![A-Za-z0-9_])(?:small|medium|large)\s+(?:effects?|differences?|sizes?)", re.IGNORECASE)

PROGRAM_RULES = [
    ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b")),
    ("storage", re.compile(STORAGE)),
    ("network", re.compile(rf"\b(?:{NETWORK})\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(rf"(?:\b|\.)(?:{HTML_SINKS})\b")),
    ("eval", re.compile(EVAL)),
]
SELFTEST_RULES = [
    ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b")),
    ("storage", re.compile(STORAGE)),
    ("network", re.compile(r"\b(?:XMLHttpRequest|sendBeacon|WebSocket|EventSource|importScripts)\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(r"\b(?:insertAdjacentHTML|createContextualFragment|srcdoc|setHTMLUnsafe)\b|\bdocument\s*\.\s*write(?:ln)?\b")),
    ("eval", re.compile(EVAL)),
]


def importable(spec: str, scope: str) -> bool:
    """May a file of this scope import `spec` (a relative specifier)? The guard reads only the files that its globs name, so a file that it does not read must not be reachable:
    the tab may import a sibling statistics*.js (read by the guard) and the few program modules listed in PROGRAM_MAY_IMPORT; a self-test file may import a sibling file the
    guard reads, or any module of the program (gazewake/web/js: those have tests of their own)."""
    if scope == "program":
        m = re.fullmatch(r"(?:\./|\.\./js/)([^/]+)", spec)
        return bool(m) and (fnmatch.fnmatchcase(m.group(1), PROGRAM_GLOB) or m.group(1) in PROGRAM_MAY_IMPORT)
    m = re.fullmatch(r"\./([^/]+)", spec)
    if m:
        return any(fnmatch.fnmatchcase(m.group(1), g) for g in SELFTEST_GLOBS)
    return re.fullmatch(r"\.\./js/[^/]+", spec) is not None


def scan_text(name: str, text: str, scope: str) -> list[Finding]:
    """The findings in one file. scope: "program" (gazewake/web/js/statistics*.js) or "selftest"."""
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
        for m in VERDICT.finditer(code):
            add(m.start(), "verdict-word")
    else:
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


# The driver (tools/selftest_stats.py) has the page run small pieces of JavaScript from strings. It reads no pixel. It names the browser's storage only to clear the keys of the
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
# the sentences that the page repeats from the server
# ---------------------------------------------------------------------------------------------------------------------------------
def js_strings(block: str) -> dict[str, str]:
    """{KEY: value} for the lines  KEY: "text",  or  const KEY = "text";  of a block of JavaScript (the strings are JSON-compatible: double quotes, \\" and \\\\ only)."""
    import json
    out = {}
    for m in re.finditer(r"(?:^|\n)\s*(?:const\s+)?([A-Z_]+)\s*[:=]\s*(\"(?:[^\"\\\n]|\\.)*\")\s*[,;]", block):
        out[m.group(1)] = json.loads(m.group(2))
    return out


def server_sentences() -> dict[str, str]:
    text = (WEB / "js" / "statistics.js").read_text(encoding="utf-8")
    start = text.index("export const SERVER_SENTENCES = {")
    end = text.index("\n};", start)
    return js_strings(text[start:end])


# ---------------------------------------------------------------------------------------------------------------------------------
# the tests
# ---------------------------------------------------------------------------------------------------------------------------------
class RealTree(unittest.TestCase):
    def test_the_files_of_the_statistics_tab_keep_the_promises(self):
        found, seen = scan_tree(WEB)
        self.assertEqual(found, [])
        self.assertTrue(MUST_SCAN_PROGRAM <= seen["program"], f"the guard did not find {sorted(MUST_SCAN_PROGRAM - seen['program'])}")
        self.assertTrue(MUST_SCAN_SELFTEST <= seen["selftest"], f"the guard did not find {sorted(MUST_SCAN_SELFTEST - seen['selftest'])}")

    def test_the_guard_reads_real_files_with_real_content(self):
        """A guard that scans empty files passes everything: the files it must read are not tiny, and the style sheet exists."""
        for rel, least in (("js/statistics.js", 40_000), ("selftest/statistics_cases.js", 40_000), ("selftest/stats.js", 2_000), ("selftest/stats.html", 500), ("css/statistics.css", 2_000)):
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

    def test_the_source_reads_of_the_cases_are_the_two_that_are_listed(self):
        code = tokenize((WEB / "selftest" / SOURCE_READER).read_text(encoding="utf-8"))[0]
        self.assertEqual(len(SOURCE_FETCH.findall(code)), SOURCE_READS_ALLOWED,
                         "the cases read the program's source more (or less) often than the list says: look at the new line, then change SOURCE_READS_ALLOWED")

    def test_the_tab_keeps_one_thing_in_the_browser_and_hands_files_over_as_blobs(self):
        bare = tokenize((WEB / "js" / "statistics.js").read_text(encoding="utf-8"))[1]
        self.assertEqual(len(PREFS_CALL.findall(bare)), 2, "the style of the files is read once and written once")
        self.assertEqual((len(OBJECT_URL.findall(bare)), len(REVOKE_URL.findall(bare))), (1, 1))

    def test_the_imports_of_the_tab_are_the_listed_program_modules(self):
        code = tokenize((WEB / "js" / "statistics.js").read_text(encoding="utf-8"))[0]
        specs = sorted(m.group(2) for m in IMPORT_SPECIFIER.finditer(code) if m.group(2) is not None)
        self.assertEqual(specs, ["./api.js", "./segments.js", "./units.js"])

    def test_the_sentences_that_the_page_repeats_are_the_servers(self):
        from gazewake import api_stats, stats
        ours = server_sentences()
        self.assertEqual(sorted(ours), sorted(["INTERVALS_STATUS_SENTENCE", "UNIT_SENTENCE", "VARIANCE_SENTENCE", "MANY_MEASURES_SENTENCE", "INDEPENDENCE_SENTENCE",
                                               "PAIRS_MEANING_SENTENCE", "GROUPS_MEANING_SENTENCE"]))
        for key, value in ours.items():
            with self.subTest(key):
                self.assertEqual(value, getattr(stats, key), f"statistics.js and gazewake/stats.py say {key} differently")
        # the made-up answers of the cases and the driver repeat them again, under the short names of those files
        cases = js_strings((WEB / "selftest" / "statistics_cases.js").read_text(encoding="utf-8")[:20_000])
        short = {"STATUS": stats.INTERVALS_STATUS_SENTENCE, "UNIT": stats.UNIT_SENTENCE, "MANY": stats.MANY_MEASURES_SENTENCE, "INDEPENDENCE": stats.INDEPENDENCE_SENTENCE,
                 "MEANING": stats.GROUPS_MEANING_SENTENCE, "PAIRS_MEANING": stats.PAIRS_MEANING_SENTENCE, "VARIANCE": stats.VARIANCE_SENTENCE, "G_NOTE": stats.G_CORRECTION_NOTE,
                 "SPREAD": api_stats.SPREAD_NOTE}
        for key, value in short.items():
            with self.subTest("cases " + key):
                self.assertIn(key, cases, f"statistics_cases.js no longer defines {key}")
                self.assertEqual(cases[key], value, f"statistics_cases.js says {key} differently from the server")
        driver = (TOOLS / "selftest_stats.py").read_text(encoding="utf-8")
        self.assertIn(f'STATUS_SENTENCE = "{stats.INTERVALS_STATUS_SENTENCE}"', driver)


class PageAndServerAgree(unittest.TestCase):
    """What the page tells a person about the files and the limits is what the server does (triage of the Phase 3 review)."""

    def source(self):
        return (WEB / "js" / "statistics.js").read_text(encoding="utf-8")

    def test_the_help_of_the_table_and_the_codebook_say_the_same_about_covers(self):
        from gazewake import tidy
        phrase = "of the stretch covered by values, as in the Metrics tab"
        src = self.source()
        self.assertIn("Covers is the share " + phrase, src)
        self.assertNotIn("share of the expected values", src)
        definition = next(s[4] for s in tidy.SIGNAL_STATS if s[0] == "coverage")
        self.assertIn(phrase, definition)

    def test_the_limits_of_the_page_are_the_limits_of_the_server(self):
        from gazewake import api_stats_compare, stats
        src = self.source()
        self.assertEqual(int(re.search(r"export const MAX_WALKS = (\d+);", src).group(1)), stats.MAX_WALKS)
        self.assertEqual(int(re.search(r"export const MAX_VARIABLES = (\d+);", src).group(1)), api_stats_compare.MAX_VARIABLES)

    def test_the_page_does_not_promise_what_the_server_refuses(self):
        src = self.source()
        self.assertNotIn("uses the first", src)                                   # the files of all walks above 40 recordings are refused by the server: the walks have to be chosen
        self.assertIn("tooManyNeed", src)
        self.assertNotIn("are left out of the files for all walks", src)         # a recording that cannot be opened stays in the files, with empty numbers and the note not_computed
        self.assertIn("not_computed", src)
        self.assertNotIn("They hold no file names", src)                          # the names of imported signal files are in the files unless the names are left out
        self.assertIn("file names of imported signal files", src)

    def test_the_page_switches_off_every_measure_that_the_server_refuses(self):
        from gazewake import tidy
        src = self.source()
        self.assertIn("const off = !v.poolable;", src)
        self.assertIn("v.poolable).map((v) => v.id)", src)
        self.assertNotIn('choice.stretch === "label" && !v.poolable', src)
        self.assertTrue([v for v in tidy.compare_variables() if not v["poolable"]])   # and there are such measures


PLANTED = [
    # (scope, file name, text, [(line, rule), ...])
    # ---- the picture is never read
    ("program", "statistics_p1.js", "g.drawImage(video, 0, 0);\nconst d = g.getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback"), (2, "pixel-readback")]),
    ("program", "statistics_p2.js", "createImageBitmap(video).then(() => 0);\n", [(1, "pixel-readback")]),
    ("program", "statistics_p3.js", "const s = canvas.toDataURL();\n", [(1, "pixel-readback")]),
    ("selftest", "stats_p4.js", "const d = c.getContext('2d').getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback")]),
    # ---- nothing is kept in the browser
    ("program", "statistics_s1.js", "localStorage.setItem('walks', data);\n", [(1, "storage")]),
    ("program", "statistics_s2.js", "sessionStorage.setItem('walks', data);\n", [(1, "storage")]),
    ("program", "statistics_s3.js", "const db = indexedDB.open('walks');\n", [(1, "storage")]),
    ("program", "statistics_s4.js", "const c = await caches.open('walks');\n", [(1, "storage")]),
    ("program", "statistics_s5.js", "document.cookie = 'a=1';\n", [(1, "storage")]),
    ("program", "statistics_s6.js", "const h = await window.showSaveFilePicker();\n", [(1, "storage")]),
    ("program", "statistics_s7.js", "prefs.set('walks', values);\n", [(1, "prefs")]),
    ("program", "statistics_s8.js", "const last = prefs.get(\"stats.last\", null);\n", [(1, "prefs")]),
    ("program", "statistics_s9.js", "const store = prefs;\nstore.set(STYLE_KEY, 1);\n", [(1, "prefs")]),
    ("program", "statistics_s10.js", "prefs.remove(STYLE_KEY);\n", [(1, "prefs")]),
    ("selftest", "stats_s11.js", "localStorage.setItem('a', 'b');\n", [(1, "storage")]),
    ("selftest", "stats_s12.js", "const u = URL.createObjectURL(blob);\n", [(1, "storage")]),
    ("program", "statistics_s13.js", "const u = URL.createObjectURL(new Blob([b]));\n", [(1, "object-url-not-revoked")]),
    ("program", "statistics_s14.js", "setTimeout(() => URL.revokeObjectURL(u), 1);\n", [(1, "object-url-not-revoked")]),
    # ---- no outside world, no markup from text
    ("program", "statistics_t1.js", "const r = await fetch(url);\n", [(1, "network")]),
    ("program", "statistics_t2.js", "navigator.sendBeacon('x', data);\n", [(1, "network")]),
    ("program", "statistics_t3.js", "new Image().src = '/leak?' + t;\n", [(1, "network")]),
    ("program", "statistics_t4.js", "item.innerHTML = `<b>${name}</b>`;\n", [(1, "html-sink")]),
    ("program", "statistics_t5.js", "item.innerHTML = '';\n", [(1, "html-sink")]),
    ("program", "statistics_t6.js", "eval(code);\n", [(1, "eval")]),
    ("program", "statistics_t7.js", "import { x } from 'https://cdn.example.com/x.js';\n", [(1, "outside-import"), (1, "outside-address")]),
    ("program", "statistics_t8.js", "const m = await import(name);\n", [(1, "outside-import")]),
    ("program", "statistics_t9.js", "const s = document.createElement('script');\n", [(1, "outside-element")]),
    ("program", "statistics_u1.js", "el.setAttribute(\"style\", \"color: red\");\n", [(1, "inline-style")]),
    ("program", "statistics_u2.js", "el.style.cssText = 'color: red';\n", [(1, "inline-style")]),
    ("program", "statistics_u3.js", "const t = '<style>a { }</style>';\n", [(1, "inline-style")]),
    # ---- what the guard does not read cannot be imported
    ("program", "statistics_t10.js", "import { x } from './helper.js';\n", [(1, "unscanned-import")]),
    ("program", "statistics_t11.js", "import './helper.js';\n", [(1, "unscanned-import")]),
    ("program", "statistics_t12.js", "const m = await import('./helper.js');\n", [(1, "unscanned-import")]),
    ("program", "statistics_t13.js", "import { y } from './sub/statistics_y.js';\n", [(1, "unscanned-import")]),
    ("program", "statistics_t14.js", "import { z } from '../js/helpers.js';\n", [(1, "unscanned-import")]),
    ("program", "statistics_t15.js", "import { w } from '../selftest/statistics_cases.js';\n", [(1, "unscanned-import")]),
    ("selftest", "stats_v6.js", "import { h } from './helper.js';\n", [(1, "unscanned-import")]),
    ("selftest", "stats_v7.js", "import { h } from './sub/statistics_h.js';\n", [(1, "unscanned-import")]),
    # ---- the self-test files
    ("selftest", "stats_v8.js", "await fetch('https://example.com/');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "stats_v9.js", "await fetch(`${api.base}api/stats/compare`);\n", [(1, "network")]),                        # only the page of the viewer and the result are fetched
    ("selftest", "stats_w1.js", "host.innerHTML = `<b>${label}</b>`;\n", [(1, "html-sink")]),
    ("selftest", "stats_w2.js", "const doc = new DOMParser().parseFromString(label, \"text/html\");\n", [(1, "html-sink")]),
    ("selftest", "stats_w3.js", "const t = await (await fetch(new URL(\"../js/other.js\", import.meta.url))).text();\n", [(1, "network")]),     # (a source read is only for the cases file)
    ("selftest", "statistics_cases.js", "a = await fetch(new URL(\"../js/a.js\", import.meta.url));\nb = await fetch(new URL(\"../css/b.css\", import.meta.url));\n"
     "c = await fetch(new URL(\"../js/c.js\", import.meta.url));\n", [(3, "network")]),                                                              # a third read where two are listed
    ("selftest", "stats_w4.js", "const ws = new WebSocket('ws://x');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "stats_w5.js", "setTimeout('go()', 5);\n", [(1, "eval")]),
    # ---- no verdict words in the strings of the page
    ("program", "statistics_x1.js", "const t = \"The difference is significant.\";\n", [(1, "verdict-word")]),
    ("program", "statistics_x2.js", "const t = `This ${thing} proves the point`;\n", [(1, "verdict-word")]),
    ("program", "statistics_x3.js", "const t = 'a small effect';\n", [(1, "verdict-word")]),
    ("program", "statistics_x4.js", "const t = 'Test of normality';\nconst u = 'Shapiro-Wilk';\n", [(1, "verdict-word"), (2, "verdict-word")]),
    ("program", "statistics_x5.js", "const t = 'a large difference between the groups';\nconst u = 'Significance';\n", [(1, "verdict-word"), (2, "verdict-word")]),
    ("program", "statistics_x6.js", "const t = 'that is proof of the effect';\n", [(1, "verdict-word")]),
]

CLEAN = [
    # (scope, file name, text): the same words where they are no use
    ("program", "statistics_c1.js", "// never getImageData, localStorage.setItem, fetch(url), item.innerHTML = name, significant, proves, a large effect\n/* nor caches.open,\n   nor eval(x); */\nconst x = 1;\n"),
    ("program", "statistics_c2.js", "const note = \"no getImageData, no localStorage, no fetch( and no innerHTML in this file\";\nel.textContent = note;\n"),
    ("program", "statistics_c3.js", "const re = /localStorage|getImageData|innerHTML/;\nconst n = a / b / c;\nel.textContent = `${re.source} ${n}`;\n"),
    ("program", "statistics_c4.js", "import { prefs } from \"./api.js\";\nimport { el } from \"./segments.js\";\nimport { unitLabel } from \"./units.js\";\nimport * as S from './statistics_x.js';\n"
     "const u = new URL(\"../css/statistics.css\", import.meta.url).href;\nconst link = document.createElement(\"link\");\nlink.href = u;\nconst b = document.createElement('button');\nb.textContent = reason;\n"),
    ("program", "statistics_c5.js", "const style = prefs.get(STYLE_KEY, \"csv\") === \"excel_de\" ? \"excel_de\" : \"csv\";\nprefs.set(STYLE_KEY, v);\n"),
    ("program", "statistics_c6.js", "const url = URL.createObjectURL(new Blob([buffer], { type: item.type }));\nsetTimeout(() => URL.revokeObjectURL(url), 60000);\n"),
    ("program", "statistics_c7.js", "const text = server.reason.trim();\nstatus.textContent = text;\nconst improved = 1; const approved = 2; const probe = 3; const proof_of_work = 0;\nconst smaller = 1, largely = 2;\n"),
    ("program", "statistics_c8.js", "el.style.display = 'none';\nel.hidden = true;\nconst name = 'style';\n"),
    ("selftest", "stats_x1.js", "const quiet = a ? 'a significant word is only a message here' : 0;\n"),                       # (the selftest files hold the lists of forbidden words; the rule is for the page)
    ("selftest", "stats_x2.js", "const html = await (await fetch(api.base)).text();\nawait fetch(`${api.base}api/selftest`, { method: \"POST\" });\nconst doc = new DOMParser().parseFromString(html, \"text/html\");\n"
     "box.innerHTML = '<b>fixed</b>';\nconst realFetch = window.fetch;\nwindow.fetch = async () => new Response('{}');\nwindow.fetch = realFetch;\n"),
    ("selftest", "stats_x3.js", "import * as api from \"../js/api.js\";\nimport { cases } from \"./statistics_cases.js\";\nconst { mount } = await import(\"../js/statistics.js\");\n"),
    ("selftest", "stats_x4.js", "import * as api from \"../js/api.js\";\nconst { cases } = await import(\"./statistics_cases.js\");\n// await fetch('https://example.com/') and getImageData are only said here\n"),
    ("selftest", "statistics_cases.js", "a = await (await fetch(new URL(`../js/${n}`, import.meta.url))).text();\nc = await (await fetch(new URL(\"../css/statistics.css\", import.meta.url))).text();\n"
     "const realCreate = URL.createObjectURL;\nURL.createObjectURL = function (blob) { return realCreate.call(URL, blob); };\n"
     "const banned = [['markup', /innerHTML|DOMParser/], ['storage', /localStorage|sessionStorage|indexedDB/], ['words', /significan|normality/i]];\n"),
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

    def test_a_verdict_word_in_a_string_fails_and_the_same_word_in_a_comment_passes(self):
        for word in ("significant", "Significance", "proves", "proved", "proof", "prove", "normality", "a small effect", "a medium difference", "a large size"):
            with self.subTest(word):
                self.assertEqual([f.rule for f in self.plant({("program", "statistics_v.js"): f'const t = "{word}";\n'})[0]], ["verdict-word"])
                self.assertEqual(self.plant({("program", "statistics_v.js"): f'// {word}\n/* {word} */\nconst t = 1;\n'})[0], [])
        for word in ("improved", "approve", "probe", "proofread", "smaller", "largely", "a large table", "an effective way"):       # (whole words only; "a large table" is not an effect)
            with self.subTest("allowed " + word):
                self.assertEqual(self.plant({("program", "statistics_v.js"): f'const t = "{word}";\n'})[0], [])

    def test_the_findings_of_several_files_are_all_reported_with_their_own_file(self):
        found, seen = self.plant({("program", "statistics_a.js"): "ok();\nlocalStorage.clear();\n", ("program", "statistics_b.js"): "fetch(u);\n", ("selftest", "stats.js"): "getImageData(0, 0, 1, 1);\n",
                                  ("program", "other.js"): "localStorage.clear();\n"})
        self.assertEqual(found, [Finding("statistics_a.js", 2, "storage"), Finding("statistics_b.js", 1, "network"), Finding("stats.js", 1, "pixel-readback")])        # (the tab's files first, then the self-test's)
        self.assertEqual(seen["program"], {"statistics_a.js", "statistics_b.js"})                  # (other.js is not a file of the tab)

    def test_a_file_the_tokenizer_cannot_finish_is_an_error_not_a_pass(self):
        for text in ("const s = 'unclosed;\nlocalStorage.clear();\n", "const t = `open template\n", "/* open comment\n", "const r = /open;\n"):
            with self.subTest(text[:20]):
                with self.assertRaises(TokenizeError):
                    self.plant({("program", "statistics_y.js"): text})

    def test_the_driver_scan_finds_planted_words_and_passes_the_allowed_forms(self):
        planted = [
            ("selftest_stats.py", "x = 1\nJ = \"c.getContext('2d').getImageData(0, 0, 1, 1)\"\n", [(2, "pixel-readback")]),
            ("selftest_stats.py", "J = \"video.captureStream()\"\n", [(1, "pixel-readback")]),
            ("selftest_stats.py", "J = \"localStorage.setItem('walks', 1)\"\n", [(1, "storage")]),
            ("selftest_stats.py", "J = \"sessionStorage.getItem('a')\"\n", [(1, "storage")]),
            ("selftest_stats.py", "J = \"indexedDB.open('a')\"\n", [(1, "storage")]),
        ]
        for name, text, want in planted:
            with self.subTest(text.strip().splitlines()[-1][:50]):
                self.assertEqual(sorted((f.line, f.rule) for f in scan_driver(name, text)), sorted(want))
        for text in ("# getImageData and localStorage are only mentioned in this comment\nx = 1\n", "J = \"localStorage.getItem('gazewake.stats.style')\"\n", "J = \"Object.keys(localStorage)\"\n",
                     "CLEAR_PREFS = \"try { localStorage.removeItem(k); } catch (e) {}\"\n", "J = \"window.__incidents\"\n"):
            with self.subTest("allowed " + text[:30]):
                self.assertEqual(scan_driver("selftest_stats.py", text), [])

    def test_a_planted_page_and_style_sheet_are_found(self):
        page = "<!doctype html>\n<!-- <script src=\"https://old.example\"></script> only a comment -->\n<script type=\"module\" src=\"stats.js\"></script>\n<script src=\"https://cdn.example.com/lib.js\"></script>\n<img src=\"x.png\">\n<script>alert(1)</script>\n"
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("stats.html", page)), sorted([(4, "outside-import"), (4, "outside-address"), (5, "outside-element"), (6, "outside-import")]))
        self.assertEqual(scan_page("stats.html", "<link rel=\"stylesheet\" href=\"../css/app.css\">\n<script type=\"module\" src=\"stats.js\"></script>\n"), [])
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("stats.html", "<div style=\"color: red\" onclick=\"go()\"></div>\n<style>a { }</style>\n")), [(1, "inline-code"), (1, "inline-code"), (2, "inline-code")])
        self.assertEqual([(f.line, f.rule) for f in scan_css("statistics.css", ".a { color: red; }\n@import url(\"https://fonts.example.com/f.css\");\n.b { background: url(x.png); }\n")],
                         [(2, "outside-address"), (2, "outside-address"), (2, "outside-address"), (3, "outside-address")])

    def test_a_changed_sentence_on_either_side_is_found(self):
        """The parity test reads the sentences from the files; a drifted copy must show up as a difference."""
        text = (WEB / "js" / "statistics.js").read_text(encoding="utf-8")
        start = text.index("export const SERVER_SENTENCES = {")
        block = text[start:text.index("\n};", start)]
        ours = js_strings(block)
        self.assertEqual(len(ours), 7)
        drifted = js_strings(block.replace("Every walk counts once", "Every walk counts twice"))
        self.assertNotEqual(drifted["UNIT_SENTENCE"], ours["UNIT_SENTENCE"])
        from gazewake import stats
        self.assertEqual(ours["UNIT_SENTENCE"], stats.UNIT_SENTENCE)
        self.assertNotEqual(drifted["UNIT_SENTENCE"], stats.UNIT_SENTENCE)


class Tokenizer(unittest.TestCase):
    def test_comments_strings_and_regular_expressions_are_blanked(self):
        code, bare = tokenize("a = 'x // y'; // c\nb = /localStorage/.test(s); /* c\nd */ e = `t ${f('}')} u`;\n")
        self.assertEqual(code.count("\n"), bare.count("\n"))
        self.assertNotIn("localStorage", bare)
        self.assertNotIn("// c", code)


if __name__ == "__main__":
    unittest.main(verbosity=2)
