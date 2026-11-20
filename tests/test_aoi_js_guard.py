"""Source guard for the front end of the areas of interest (plain Python; it reads the JavaScript as text and runs nothing).

The editor of the Areas tab works on the picture of a REAL scene video, with names that people type. Two promises follow, and a third one about the program:

  * PRIVACY. The picture of the video is never read back: no getImageData, createImageBitmap, drawImage, toDataURL, toBlob, captureStream, ImageCapture, grabFrame,
    readPixels or VideoFrame in the files of the program (gazewake/web/js/aoi*.js). The outlines are drawn with path calls only; the gaze points are tested on the
    server. (tests/test_aoi.py has a narrower guard for the first three words, which also covers video.js; this one adds the other ways to the same pixels.)
  * USER TEXT. The name of an area is text a person typed. It may hold "<b>", quotes or a script tag. It must reach the page as text (textContent, a value, an
    attribute set with setAttribute), never as HTML. So the program files use no HTML-parsing sink at all (innerHTML, outerHTML, insertAdjacentHTML, document.write,
    createContextualFragment, DOMParser, srcdoc ...), no eval and no code made from text.
  * NO OUTSIDE WORLD. The files make no request of their own (fetch, XMLHttpRequest, sendBeacon, WebSocket, EventSource, new Image): the requests go through
    api.js, which adds the secret address and says what went wrong in plain words. No file names an address on the internet or imports anything that is not a
    sibling file ("./" or "../"): no third-party code, no CDN.

The files of the SELF-TESTS (gazewake/web/selftest/aoi*.js and video_scene.js) are only served to the developer, but they run in the same page as the program, so
the rules that protect people are kept there too, with exactly the exceptions they need: they may read pixels of the CANVASES of the editor and of the heat map
(getImageData, listed per file with a count, and never on a line that names the video), they may fetch the page of the viewer and post their result, and they may
assign innerHTML only from a fixed text.

How the scan works. A small tokenizer removes comments (and a "//" inside a string or a regular expression is not a comment), and makes a second copy in which the
inside of every string, template text and regular expression is blank, so that a word in a message ("no innerHTML here") is not a use. The rules look at the second
copy; the import and address rules read the first. A file the tokenizer cannot read to its end is itself a failure (so that a quote it lost track of cannot hide code).
The guard must also bite: a planted file for each rule must be found, at its line, in a temporary copy (the real folder is never changed), and files with the same
words in comments, strings and allowed forms must pass. The Python drivers of the self-tests (tools/selftest_aoi.py, selftest_aoi_tab.py, selftest_scene.py, cdp.py) hold
small pieces of JavaScript in strings; they get the same pixel rule, line by line, with a count of the permitted reads of the editor's own canvases.
(Whether a name that holds markup really stays text in the running page is checked by the browser test, tools/selftest_aoi.py, story "names are text".)
Run:  python -I -B -X utf8 tests/test_aoi_js_guard.py"""
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "gazewake" / "web"
TOOLS = ROOT / "tools"

PROGRAM_GLOB = "aoi*.js"                                   # gazewake/web/js/aoi*.js: every file the editor consists of
SELFTEST_GLOBS = ("aoi*.js", "video_scene.js")             # gazewake/web/selftest: the cases and pages of the editor and of its video hook
SELFTEST_PAGES = ("aoi*.html", "video_scene.html", "drawer_tabs.html")
# the files that must be found by the scan (so that a changed folder name or glob cannot make the guard empty)
MUST_SCAN_PROGRAM = {"aoi.js", "aoi_geometry.js", "aoi_model.js", "aoi_overlay.js"}
MUST_SCAN_SELFTEST = {"aoi.js", "aoi_geometry_cases.js", "aoi_overlay_cases.js", "aoi_tab.js", "aoi_tab_cases.js", "aoi_tab_wrapper.js", "video_scene.js"}

# selftest file -> how many getImageData calls it may hold (the canvases of the overlay and of the heat map; never the video)
PIXEL_READERS = {"aoi_overlay_cases.js": 1, "aoi_tab_cases.js": 1}

# The Python drivers of the self-tests (tools/) carry small pieces of JavaScript in strings, which they have the page run through the DevTools protocol. The scan above
# reads .js files, so these strings need their own look: the same pixel rule, with a count per file (the layer of the editor and the canvas of the heat map; never the video).
DRIVERS = ("selftest_aoi.py", "selftest_aoi_tab.py", "selftest_scene.py", "cdp.py")
DRIVER_PIXEL_READERS = {"selftest_aoi.py": 2, "selftest_aoi_tab.py": 1}


class Finding(NamedTuple):
    file: str
    line: int
    rule: str


# ---------------------------------------------------------------------------------------------------------------------------------
# the tokenizer
# ---------------------------------------------------------------------------------------------------------------------------------
class TokenizeError(Exception):
    pass


REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^")
REGEX_AFTER_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "void", "delete", "throw", "new", "yield", "await"}


def tokenize(text: str) -> tuple[str, str]:
    """-> (code, bare). Both lose the comments; line breaks are kept, so line numbers hold. In `bare` the inside of strings, templates and regular expressions is
    blanked (the quotes stay, and so does the code inside ${ ... } of a template)."""
    code: list[str] = []
    bare: list[str] = []
    n = len(text)
    i = 0
    stack: list[int] = []                    # one brace counter for every template expression that is open
    last = ""                                # the last significant character of code (to tell a regular expression from a division)
    last_word = ""

    def put(ch: str, blank: bool = False):
        code.append(ch)
        bare.append(" " if blank and ch != "\n" else ch)

    def skip_string(quote: str, j: int) -> int:
        """j is just after the opening quote; copies up to and including the closing quote. Returns the index after it."""
        while j < n:
            c = text[j]
            if c == "\\" and j + 1 < n:
                put(c, True)
                put(text[j + 1], True)
                j += 2
                continue
            if c == quote:
                put(c)
                return j + 1
            if c == "\n":
                if quote == "`":
                    put(c)
                    j += 1
                    continue
                raise TokenizeError("a string runs over the end of a line")
            if quote == "`" and c == "$" and j + 1 < n and text[j + 1] == "{":
                put("$")
                put("{")
                stack.append(0)
                return j + 2                  # back to code; a "}" at depth 0 returns to the template (see below)
            put(c, True)
            j += 1
        raise TokenizeError("a string is not closed")

    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if two == "//":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if two == "/*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise TokenizeError("a block comment is not closed")
            for ch in text[i:end + 2]:
                if ch == "\n":
                    put("\n")
            i = end + 2
            continue
        if c in "'\"`":
            put(c)
            i = skip_string(c, i + 1)
            last = c
            continue
        if c == "/" and (last in REGEX_AFTER or last == "" or last_word in REGEX_AFTER_WORDS):
            put(c)                            # a regular expression literal
            i += 1
            in_class = False
            while i < n and text[i] != "\n":
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    put(ch, True)
                    put(text[i + 1], True)
                    i += 2
                    continue
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    break
                put(ch, True)
                i += 1
            if i >= n or text[i] != "/":
                raise TokenizeError("a regular expression is not closed")
            put("/")
            i += 1
            while i < n and (text[i].isalpha()):
                put(text[i])
                i += 1
            last = "/"
            last_word = ""
            continue
        if stack:
            if c == "{":
                stack[-1] += 1
            elif c == "}":
                if stack[-1] == 0:
                    stack.pop()
                    put("}")
                    i = skip_string("`", i + 1)          # the rest of the template text
                    last = "`"
                    continue
                stack[-1] -= 1
        put(c)
        if not c.isspace():
            last = c
            if c.isalnum() or c in "_$":
                j = i
                while j > 0 and (text[j - 1].isalnum() or text[j - 1] in "_$"):
                    j -= 1
                last_word = text[j:i + 1]
            else:
                last_word = ""
        i += 1
    if stack:
        raise TokenizeError("a template expression is not closed")
    return "".join(code), "".join(bare)


# ---------------------------------------------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------------------------------------------
PIXELS = r"getImageData|createImageBitmap|drawImage|toDataURL|toBlob|captureStream|ImageCapture|grabFrame|readPixels|VideoFrame"
PIXELS_WITHOUT_READBACK_OF_CANVAS = PIXELS.replace("getImageData|", "")
NETWORK = r"fetch|XMLHttpRequest|sendBeacon|WebSocket|EventSource|importScripts"
HTML_SINKS = r"innerHTML|outerHTML|insertAdjacentHTML|insertAdjacentElement|createContextualFragment|DOMParser|parseFromString|srcdoc|setHTMLUnsafe|document\s*\.\s*write(?:ln)?"
EVAL = r"eval|Function"
RULES_PROGRAM = [
    ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b")),
    ("network", re.compile(rf"\b(?:{NETWORK})\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(rf"(?:\b|\.)(?:{HTML_SINKS})\b")),
    ("eval", re.compile(r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]")),
]
CREATE_ELEMENT = re.compile(r"\bcreateElement(?:NS)?\s*\(")
OUTSIDE_ELEMENT = re.compile(r"^[^)]*?[\"'`](?:script|iframe|img|embed|object|video|audio)[\"'`]")
GET_IMAGE_DATA = re.compile(r"\bgetImageData\b")
IMPORT_SPECIFIER = re.compile(r"\bimport\s*(?:[^;()\"'`]*?\bfrom\s*)?([\"'])([^\"']*)\1|\bimport\s*\(\s*([\"'])([^\"']*)\3|\bimport\s*\(\s*(?![\"'])")
ADDRESS = re.compile(r"(?:https?|wss?|ftp)://", re.IGNORECASE)
SELFTEST_FETCH = re.compile(r"(?:(?:window|globalThis|self)\s*\.\s*)?fetch\s*\(\s*(?:api\.base|`\$\{api\.base\}api/selftest`)")
FETCH_CALL = re.compile(r"(?<![\w$.])(?:(?:window|globalThis|self)\s*\.\s*)?fetch\s*\(")
PARSE_THE_PAGE = re.compile(r"new\s+DOMParser\(\)\s*\.\s*parseFromString\(\s*html\s*,\s*\"text/html\"\s*\)")
HTML_ASSIGN = re.compile(r"\.(?:innerHTML|outerHTML)\s*\+?=(?!=)")
CONSTANT_TEXT = re.compile(r"^\s*(?:\"[^\"\\\n]*\"|'[^'\\\n]*'|`[^`$\\]*`)\s*;?\s*$")


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def scan_text(name: str, text: str, scope: str) -> list[Finding]:
    """The findings in one file. scope: "program" (gazewake/web/js/aoi*.js) or "selftest"."""
    code, bare = tokenize(text)
    found: list[Finding] = []

    def add(pos: int, rule: str):
        found.append(Finding(name, line_of(bare, pos), rule))

    if scope == "program":
        for rule, rx in RULES_PROGRAM:
            for m in rx.finditer(bare):
                add(m.start(), rule)
        for m in CREATE_ELEMENT.finditer(bare):                      # (the tag name is a string, which `bare` has blanked: read it in `code`)
            if OUTSIDE_ELEMENT.match(code[m.end():m.end() + 120]):
                add(m.start(), "outside-element")
    else:
        for m in re.finditer(rf"\b(?:{PIXELS_WITHOUT_READBACK_OF_CANVAS})\b", bare):
            add(m.start(), "pixel-readback")
        allowed = PIXEL_READERS.get(name, 0)
        reads = list(GET_IMAGE_DATA.finditer(bare))
        for k, m in enumerate(reads):
            line_start = bare.rfind("\n", 0, m.start()) + 1
            line_end = bare.find("\n", m.start())
            line_text = code[line_start:line_end if line_end >= 0 else len(code)]
            if k >= allowed:
                add(m.start(), "pixel-readback")
            elif re.search(r"video", line_text, re.IGNORECASE):
                add(m.start(), "pixel-readback-of-the-video")
        for m in re.finditer(r"\b(?:XMLHttpRequest|sendBeacon|WebSocket|EventSource|importScripts)\b|\bnew\s+Image\s*\(", bare):
            add(m.start(), "network")
        for m in FETCH_CALL.finditer(bare):                         # a CALL of fetch; the tests that replace window.fetch to see what is asked make no request
            if not SELFTEST_FETCH.match(code, m.start()):
                add(m.start(), "network")
        for m in re.finditer(r"\b(?:insertAdjacentHTML|createContextualFragment|srcdoc|setHTMLUnsafe)\b|\bdocument\s*\.\s*write(?:ln)?\b", bare):
            add(m.start(), "html-sink")
        page_spans = [m.span() for m in PARSE_THE_PAGE.finditer(code)]          # the pages build the viewer's own index.html into themselves; nothing else is parsed
        for m in re.finditer(r"\b(?:DOMParser|parseFromString)\b", bare):
            if not any(a <= m.start() < b for a, b in page_spans):
                add(m.start(), "html-sink")
        for m in HTML_ASSIGN.finditer(bare):
            end = bare.find(";", m.end())
            rest_end = bare.find("\n", m.end())
            stop = min(x for x in (end, rest_end, len(bare)) if x >= 0)
            if not CONSTANT_TEXT.match(code[m.end():stop]):
                add(m.start(), "html-sink")
        for m in re.finditer(r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]", bare):
            add(m.start(), "eval")
    # outside code and addresses, in both scopes
    for m in IMPORT_SPECIFIER.finditer(code):
        # only an import that is code: the keyword must survive in `bare` at the same place
        if not bare.startswith("import", m.start()):
            continue
        spec = m.group(2) if m.group(2) is not None else m.group(4)
        if spec is None or not (spec.startswith("./") or spec.startswith("../")):
            add(m.start(), "outside-import")
    for m in ADDRESS.finditer(code):
        if bare[m.start():m.end()] == code[m.start():m.end()]:
            continue                                                # (it is in code, not inside a string)
        add(m.start(), "outside-address")
    found.sort(key=lambda f: (f.line, f.rule))
    return sorted(set(found), key=lambda f: (f.file, f.line, f.rule))


def scan_tree(web: Path) -> tuple[list[Finding], dict[str, set[str]]]:
    """-> (the findings, the file names scanned per scope)."""
    found: list[Finding] = []
    seen: dict[str, set[str]] = {"program": set(), "selftest": set()}
    for path in sorted((web / "js").glob(PROGRAM_GLOB)):
        seen["program"].add(path.name)
        found += scan_text(path.name, path.read_text(encoding="utf-8"), "program")
    selftest = set()
    for g in SELFTEST_GLOBS:
        selftest |= set((web / "selftest").glob(g))
    for path in sorted(selftest):
        seen["selftest"].add(path.name)
        found += scan_text(path.name, path.read_text(encoding="utf-8"), "selftest")
    for g in SELFTEST_PAGES:                                         # the pages: no script from an address, no inline script
        for path in sorted((web / "selftest").glob(g)):
            seen["selftest"].add(path.name)
            html = path.read_text(encoding="utf-8")
            html = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m.group()), html, flags=re.S)
            for m in re.finditer(r"<script\b([^>]*)>", html, re.IGNORECASE):
                attrs = m.group(1)
                src = re.search(r"\bsrc\s*=\s*[\"']([^\"']*)[\"']", attrs)
                if not src or not (src.group(1).startswith("./") or not re.match(r"[a-z][a-z0-9+.-]*:|//", src.group(1), re.IGNORECASE)):
                    found.append(Finding(path.name, line_of(html, m.start()), "outside-import"))
            for m in re.finditer(r"(?:src|href)\s*=\s*[\"'](?:https?:)?//", html, re.IGNORECASE):
                found.append(Finding(path.name, line_of(html, m.start()), "outside-address"))
    return found, seen


def scan_driver(name: str, text: str) -> list[Finding]:
    """The findings in one Python driver of the self-tests: the JavaScript in its strings may read pixels of the editor's own canvases (listed per file with a count),
    never of the video, and never copy or encode a picture in any other way. Lines that are Python comments are not looked at."""
    found: list[Finding] = []
    allowed = DRIVER_PIXEL_READERS.get(name, 0)
    reads = 0
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        if re.search(rf"\b(?:{PIXELS_WITHOUT_READBACK_OF_CANVAS})\b", line):
            found.append(Finding(name, number, "pixel-readback"))
        if GET_IMAGE_DATA.search(line):
            reads += len(GET_IMAGE_DATA.findall(line))
            if reads > allowed:
                found.append(Finding(name, number, "pixel-readback"))
            elif re.search(r"video", line, re.IGNORECASE):
                found.append(Finding(name, number, "pixel-readback-of-the-video"))
    return sorted(set(found), key=lambda f: (f.file, f.line, f.rule))


def scan_drivers(tools: Path) -> tuple[list[Finding], set[str]]:
    found: list[Finding] = []
    seen: set[str] = set()
    for name in DRIVERS:
        path = tools / name
        if path.is_file():
            seen.add(name)
            found += scan_driver(name, path.read_text(encoding="utf-8"))
    return found, seen


# ---------------------------------------------------------------------------------------------------------------------------------
# the tests
# ---------------------------------------------------------------------------------------------------------------------------------
class RealTree(unittest.TestCase):
    def test_the_python_drivers_read_pixels_only_from_the_canvases_of_the_editor(self):
        found, seen = scan_drivers(TOOLS)
        self.assertEqual(found, [])
        self.assertEqual(seen, set(DRIVERS), "the guard did not find a driver (a file was renamed?): change DRIVERS")
        for name, count in DRIVER_PIXEL_READERS.items():
            with self.subTest(name):
                self.assertEqual(len(GET_IMAGE_DATA.findall((TOOLS / name).read_text(encoding="utf-8"))), count,
                                 "a driver reads pixels more (or less) often than the list says: look at the new line, then change the list")

    def test_the_files_of_the_editor_are_clean(self):
        found, seen = scan_tree(WEB)
        self.assertEqual(found, [])
        self.assertTrue(MUST_SCAN_PROGRAM <= seen["program"], f"the guard did not find {sorted(MUST_SCAN_PROGRAM - seen['program'])}")
        self.assertTrue(MUST_SCAN_SELFTEST <= seen["selftest"], f"the guard did not find {sorted(MUST_SCAN_SELFTEST - seen['selftest'])}")

    def test_the_tokenizer_reads_every_real_file_to_its_end(self):
        for folder, glob in ((WEB / "js", PROGRAM_GLOB), (WEB / "selftest", "aoi*.js"), (WEB / "selftest", "video_scene.js")):
            for path in sorted(folder.glob(glob)):
                with self.subTest(path.name):
                    code, bare = tokenize(path.read_text(encoding="utf-8"))
                    self.assertEqual(code.count("\n"), bare.count("\n"))
                    self.assertEqual(len(code), len(bare))

    def test_the_pixel_readers_in_the_selftests_are_the_listed_ones(self):
        for name, count in PIXEL_READERS.items():
            with self.subTest(name):
                code, bare = tokenize((WEB / "selftest" / name).read_text(encoding="utf-8"))
                self.assertEqual(len(GET_IMAGE_DATA.findall(bare)), count, "a file reads pixels more (or less) often than the list says: look at the new line, then change the list")
        readers = sorted(p.name for p in (WEB / "selftest").glob("aoi*.js") if GET_IMAGE_DATA.search(tokenize(p.read_text(encoding="utf-8"))[1]))
        self.assertEqual(readers, sorted(PIXEL_READERS))

    def test_the_element_helper_the_tab_builds_everything_with_sets_text_not_html(self):
        text = (WEB / "js" / "segments.js").read_text(encoding="utf-8")
        body = text[text.index("export function el("):]
        body = body[:body.index("\n}\n")]
        self.assertIn("textContent", body)
        self.assertNotRegex(body, r"innerHTML|insertAdjacentHTML|outerHTML")


PLANTED = [
    # (scope, file name, text, [(line, rule), ...])
    ("program", "aoi_p1.js", "const g = c.getContext('2d');\nconst d = g.getImageData(0, 0, 1, 1);\n", [(2, "pixel-readback")]),
    ("program", "aoi_p2.js", "createImageBitmap(video).then(() => 0);\n", [(1, "pixel-readback")]),
    ("program", "aoi_p3.js", "\n\ng.drawImage(video, 0, 0);\n", [(3, "pixel-readback")]),
    ("program", "aoi_p4.js", "const u = canvas.toDataURL();\n", [(1, "pixel-readback")]),
    ("program", "aoi_p5.js", "const s = video.captureStream();\n", [(1, "pixel-readback")]),
    ("program", "aoi_p6.js", "const r = await fetch(url);\n", [(1, "network")]),
    ("program", "aoi_p7.js", "const x = new XMLHttpRequest();\n", [(1, "network")]),
    ("program", "aoi_p8.js", "navigator.sendBeacon('x', data);\n", [(1, "network")]),
    ("program", "aoi_p9.js", "new Image().src = '/leak?' + label;\n", [(1, "network")]),
    ("program", "aoi_q1.js", "item.innerHTML = `<b>${area.label}</b>`;\n", [(1, "html-sink")]),
    ("program", "aoi_q2.js", "item.innerHTML = '<b>' + area.label + '</b>';\n", [(1, "html-sink")]),
    ("program", "aoi_q3.js", "item.innerHTML = '';\n", [(1, "html-sink")]),                              # even an empty text: the files use textContent
    ("program", "aoi_q4.js", "item.insertAdjacentHTML('beforeend', area.label);\n", [(1, "html-sink")]),
    ("program", "aoi_q5.js", "document.write(label);\n", [(1, "html-sink")]),
    ("program", "aoi_q6.js", "const d = new DOMParser().parseFromString(label, 'text/html');\n", [(1, "html-sink")]),
    ("program", "aoi_q7.js", "range.createContextualFragment(label);\n", [(1, "html-sink")]),
    ("program", "aoi_q8.js", "const t = el.outerHTML;\n", [(1, "html-sink")]),
    ("program", "aoi_r1.js", "eval(code);\n", [(1, "eval")]),
    ("program", "aoi_r2.js", "const f = new Function('return 1');\n", [(1, "eval")]),
    ("program", "aoi_r3.js", "setTimeout('go()', 10);\n", [(1, "eval")]),
    ("program", "aoi_r4.js", "const s = document.createElement('script');\n", [(1, "outside-element")]),
    ("program", "aoi_r5.js", "const v = document.createElement(\"video\");\n", [(1, "outside-element")]),
    ("program", "aoi_s1.js", "import { x } from 'https://cdn.example.com/x.js';\n", [(1, "outside-import"), (1, "outside-address")]),
    ("program", "aoi_s2.js", "import * as d3 from 'd3';\n", [(1, "outside-import")]),
    ("program", "aoi_s3.js", "const m = await import(name);\n", [(1, "outside-import")]),
    ("program", "aoi_s4.js", "const m = await import('lodash');\n", [(1, "outside-import")]),
    ("program", "aoi_s5.js", "const url = 'http://example.com/x';\n", [(1, "outside-address")]),
    ("program", "aoi_s6.js", "import 'tracker';\n", [(1, "outside-import")]),
    ("selftest", "aoi_t1.js", "const g = c.getContext('2d');\ng.drawImage(video, 0, 0);\n", [(2, "pixel-readback")]),
    ("selftest", "aoi_t2.js", "createImageBitmap(frame);\n", [(1, "pixel-readback")]),
    ("selftest", "aoi_t3.js", "const d = c.getContext('2d').getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback")]),              # a file that is not on the list of readers
    ("selftest", "aoi_overlay_cases.js", "const a = c.getContext('2d').getImageData(0, 0, 1, 1);\nconst b = c.getContext('2d').getImageData(1, 1, 1, 1);\n", [(2, "pixel-readback")]),   # a second one
    ("selftest", "aoi_tab_cases.js", "const d = video.getContext('2d').getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback-of-the-video")]),
    ("selftest", "aoi_t4.js", "await fetch('https://example.com/');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "aoi_t5.js", "await fetch(`${api.base}api/rec/x/aoi`);\n", [(1, "network")]),                                   # only the page of the viewer and the result are fetched
    ("selftest", "aoi_t6.js", "host.innerHTML = `<b>${label}</b>`;\n", [(1, "html-sink")]),
    ("selftest", "aoi_t7.js", "host.innerHTML = '<b>' + label + '</b>';\n", [(1, "html-sink")]),
    ("selftest", "aoi_t8.js", "host.insertAdjacentHTML('beforeend', label);\n", [(1, "html-sink")]),
    ("selftest", "aoi_u1.js", "const doc = new DOMParser().parseFromString(label, \"text/html\");\n", [(1, "html-sink")]),                   # only the page of the viewer is parsed
    ("selftest", "aoi_u2.js", "window.fetch = (...a) => realFetch(...a);\nawait window.fetch(`${api.base}api/rec/x/aoi`);\n", [(2, "network")]),   # replacing fetch is no request; calling it is one
    ("selftest", "aoi_t9.js", "const ws = new WebSocket('ws://x');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "video_scene.js", "import { x } from 'three';\n", [(1, "outside-import")]),
]

CLEAN = [
    # (scope, file name, text): the same words where they are no use
    ("program", "aoi_c1.js", "// never call getImageData, drawImage or createImageBitmap here\n/* nor fetch(url),\n   nor item.innerHTML = label; */\ng.beginPath();\ng.stroke();\n"),
    ("program", "aoi_c2.js", "const message = \"no innerHTML, no fetch and no drawImage in this file\";\nconst other = 'getImageData is not used';\nel.textContent = message + other;\n"),
    ("program", "aoi_c3.js", "const a = 'x'; // https://example.com in a comment is nothing\nconst re = /\\/\\/ not a comment ' \"/g;\nel.textContent = `${a} and ${re.source}`;\n"),
    ("program", "aoi_c4.js", "import { getJson } from \"./api.js\";\nimport * as G from '../js/aoi_geometry.js';\nconst m = await import(\"./aoi_overlay.js\");\nconst u = new URL(\"../css/aoi.css\", import.meta.url).href;\n"),
    ("program", "aoi_c5.js", "const link = doc.createElement(\"link\");\nlink.href = AOI_STYLE_URL;\nconst b = doc.createElement('button');\nb.setAttribute('aria-label', area.label);\nb.textContent = area.label;\n"),
    ("program", "aoi_c6.js", "const half = a / b / c;\nconst pct = total / 100;\nreturn /abc/.test(x) ? 1 : x / 2;\nlabel.title = `${a}//${b}`;\n"),
    ("selftest", "aoi_overlay_cases.js", "const d = c.getContext(\"2d\").getImageData(x, y, 1, 1).data;\n"),                      # the one reader of this file
    ("selftest", "aoi_c7.js", "const html = await (await fetch(api.base)).text();\nfetch(`${api.base}api/selftest`, { method: \"POST\" });\nbox.innerHTML = '<b>fixed</b>';\nbox.innerHTML = \"\";\nconst n = e.outerHTML.slice(0, 100);\n"),
    ("selftest", "aoi_c9.js", "const html = await (await fetch(api.base)).text();\nconst doc = new DOMParser().parseFromString(html, \"text/html\");\nconst realFetch = window.fetch;\nwindow.fetch = async () => new Response(\"{}\");\nwindow.fetch = realFetch;\n"),
    ("selftest", "aoi_c8.js", "import * as api from \"../js/api.js\";\nconst { cases } = await import(\"./aoi_tab_cases.js\");\n// await fetch('https://example.com/') is only said here\n"),
]


class Bites(unittest.TestCase):
    """The guard fails on each planted line, in a temporary copy of the layout, and passes the same words where they are comments, strings or allowed forms."""

    def plant(self, files: dict[tuple[str, str], str]) -> tuple[list[Finding], dict]:
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            (web / "js").mkdir(parents=True)
            (web / "selftest").mkdir()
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
            with self.subTest(f"{scope}/{name}"):
                found, _ = self.plant({(scope, name): text})
                self.assertEqual(found, [])

    def test_the_findings_of_several_files_are_all_reported_with_their_own_file(self):
        found, seen = self.plant({("program", "aoi_a.js"): "ok();\ng.drawImage(v, 0, 0);\n", ("program", "aoi_b.js"): "fetch(u);\n", ("selftest", "aoi_c.js"): "createImageBitmap(b);\n", ("program", "other.js"): "g.drawImage(v);\n"})
        self.assertEqual(found, [Finding("aoi_a.js", 2, "pixel-readback"), Finding("aoi_b.js", 1, "network"), Finding("aoi_c.js", 1, "pixel-readback")])
        self.assertEqual(seen["program"], {"aoi_a.js", "aoi_b.js"})                  # (other.js is not an aoi file: tracks.js and the like legitimately compose layers)

    def test_a_file_the_tokenizer_cannot_finish_is_an_error_not_a_pass(self):
        for text in ("const s = 'unclosed;\ng.drawImage(v);\n", "const t = `open template\n", "/* open comment\n", "const r = /open;\n", "const x = `a${b`;\n"):
            with self.subTest(text[:20]):
                with self.assertRaises(TokenizeError):
                    tokenize(text)

    def test_the_driver_scan_finds_planted_pixel_reads_and_passes_the_allowed_forms(self):
        reader = "LAYER = \"(() => { const c = document.querySelector('canvas.aoi-layer'); return c.getContext('2d').getImageData(0, 0, 1, 1).data; })()\"\n"
        planted = [
            # (driver name, text, [(line, rule), ...])
            ("selftest_aoi.py", "x = 1\nPIXELS = \"v.getContext('2d').drawImage(video, 0, 0)\"\n", [(2, "pixel-readback")]),
            ("selftest_scene.py", "J = \"createImageBitmap(frame)\"\n", [(1, "pixel-readback")]),
            ("selftest_scene.py", "J = \"c.toDataURL()\"\n", [(1, "pixel-readback")]),
            ("selftest_scene.py", "J = \"video.captureStream()\"\n", [(1, "pixel-readback")]),
            ("cdp.py", "J = \"g.getImageData(0, 0, 1, 1)\"\n", [(1, "pixel-readback")]),                                   # a driver that is not on the list of readers
            ("selftest_aoi.py", reader + reader + reader, [(3, "pixel-readback")]),                                      # a third read where two are listed
            ("selftest_aoi_tab.py", reader + reader, [(2, "pixel-readback")]),                                           # a second read where one is listed
            ("selftest_aoi.py", "J = \"document.querySelector('video').getContext('2d').getImageData(0, 0, 1, 1)\"\n", [(1, "pixel-readback-of-the-video")]),
        ]
        for name, text, want in planted:
            with self.subTest(f"{name}: {text.strip().splitlines()[-1][:60]}"):
                self.assertEqual(sorted((f.line, f.rule) for f in scan_driver(name, text)), sorted(want))
        for name, text in (("selftest_aoi.py", reader + reader), ("selftest_aoi_tab.py", reader), ("selftest_scene.py", "# nobody calls drawImage or getImageData here\nx = 1\n"),
                           ("selftest_aoi.py", "# getImageData is only mentioned in this comment\n" + reader)):
            with self.subTest(f"allowed: {name}"):
                self.assertEqual(scan_driver(name, text), [])
        with tempfile.TemporaryDirectory() as tmp:                                                   # the same through the folder scan (a planted file in a temporary copy)
            (Path(tmp) / "selftest_scene.py").write_text("ok = 1\nJ = \"g.drawImage(v, 0, 0)\"\n", encoding="utf-8")
            found, seen = scan_drivers(Path(tmp))
            self.assertEqual(found, [Finding("selftest_scene.py", 2, "pixel-readback")])
            self.assertEqual(seen, {"selftest_scene.py"})

    def test_a_planted_page_with_a_script_from_an_address_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            (web / "js").mkdir(parents=True)
            (web / "selftest").mkdir()
            (web / "selftest" / "aoi_x.html").write_text("<!doctype html>\n<!-- <script src=\"https://old.example\"></script> only a comment -->\n<script type=\"module\" src=\"aoi.js\"></script>\n"
                                                         "<script src=\"https://cdn.example.com/lib.js\"></script>\n<link rel=\"stylesheet\" href=\"https://fonts.example.com/f.css\">\n", encoding="utf-8")
            found, _ = scan_tree(web)
            self.assertEqual(sorted((f.line, f.rule) for f in found), sorted([(4, "outside-import"), (4, "outside-address"), (5, "outside-address")]))


class Tokenizer(unittest.TestCase):
    def test_comments_and_strings(self):
        code, bare = tokenize("a = 'x // y'; // c\nb = \"/* z */\"; /* c\nd */ e = `t ${f('}')} u`;\n")
        self.assertEqual(code.count("\n"), 3)
        self.assertIn("'x // y'", code)
        self.assertNotIn("// c", code)
        self.assertNotIn("/* c", code)
        self.assertIn("e = `  ${f(' ')}  `;", bare)
        self.assertNotIn("x // y", bare)
        self.assertEqual(bare.count("\n"), code.count("\n"))

    def test_a_division_is_not_a_regular_expression_and_a_regular_expression_is_not_a_string(self):
        code, bare = tokenize("x = a / b; y = c / d; z = /it's \"here\"/.test(s); w = 1;\n")
        self.assertIn("w = 1;", bare)
        self.assertIn("x = a / b", bare)


if __name__ == "__main__":
    unittest.main(verbosity=2)
