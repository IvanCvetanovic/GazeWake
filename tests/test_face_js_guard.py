"""Source guard for the front end of the Face add-on (plain Python; it reads the JavaScript as text and runs nothing).

The tab turns ONE face file that the owner put next to a recording (a table of numbers that another program wrote, or a recording that a program the owner installed reads) into lines of NUMBERS,
after the person at this PC has confirmed a text. Its front end is kept where a person can trust it:

  * NO PICTURE OF A FACE IS SHOWN, PLAYED, DECODED, DRAWN OR READ BACK BY THE PAGE. No video, audio, image or canvas element, no `new Image`, no getContext, no drawImage, no getImageData, no toDataURL,
    toBlob, createImageBitmap, captureStream, no VideoFrame, FaceDetector, MediaRecorder, getUserMedia, no play() call in gazewake/web/js/face*.js, in the files of the self-test
    (gazewake/web/selftest/face*.js, face.html) or in the Python driver. The numbers are shown as numbers: there is no thumbnail, no frame and no chart of the face.
  * NOTHING IS KEPT IN THE BROWSER. No localStorage, sessionStorage, IndexedDB, Cache API, cookie, file picker, FileReader or `prefs` of the program: the confirmation lives with the results in
    the notes folder of the program and the numbers live there and in the file that the person downloads. The files of the self-test may not even look (the driver names the browser's storage in
    ONE pair of lines only, to clear the program's own keys in its throw-away browser). The tab hands the CSV to the browser through ONE blob address that it makes for the click on "Download"
    (exactly like the Voice tab); the cases of the self-test read that file through URL.createObjectURL and nothing else does.
  * NO OUTSIDE WORLD. No request of its own (fetch, XMLHttpRequest, sendBeacon, WebSocket, EventSource, importScripts) in the tab: the requests go through js/api.js, to the program's own routes, and
    every address that the tab spells starts with api/rec/ and ends in the face routes. No address on the internet anywhere, nothing imported that is not a sibling file the guard reads. The files of
    the self-test post their result to api/selftest and make no other request.
  * NO THIRD-PARTY CODE. No chart library, no face engine, no model runtime is named in code (OpenFace, py-feat, HSEmotion, DeepFace, MediaPipe, dlib, OpenCV, ...). A word in a comment is not a use.
  * NO MARKUP FROM TEXT. The server's sentences, a program's words and the person's own words reach the page as text (textContent, a value), never as HTML: no innerHTML and friends, no eval, no
    code made from text, no inline style text.
  * NO CLAIM THAT THE NUMBERS ARE RIGHT. The strings of the tab never say that a number is exact, precise, accurate, perfect, guaranteed, verified or validated. The one phrase that holds the word
    is the label that the feature MUST carry, "not validated on real recordings"; it is cut out before the words are looked for, and "is validated" is still found.
  * THE WORDS OF THE PAGE. A word-boundary lint over every string of the tab (tests/face_oracle.py, with the one sentence "The results are estimates of facial movement, not feelings." as the single
    exemption): no word for a feeling, a state of mind, a character, an identity, a look or the truth. Known-good words (client, families) pass and known-bad ones fail, tested both ways below.
    The word for what GazeWake cannot check never appears in any file of the page, the self-test or the driver (the guard writes it in two pieces, so that it does not appear here either).
  * POLLING STOPS WHEN THE TAB IS NOT ON THE SCREEN. The tab has no setInterval; onHide and destroy both stop the polling; destroy takes the visibility listener away; a page that is hidden stops
    the polling and a page that is shown again starts it only while the tab is the one that is shown.
  * THE PAGE AND THE SERVER AGREE ON THEIR NUMBERS, STATES AND ADDRESSES: the limits, states, file name and routes that the page repeats are those of gazewake/face.py and api_face.py; a change
    on one side that the other does not follow is a failure here.

How the scan works: the tokenizer of tests/test_aoi_js_guard.py (comments out; a second copy with the inside of strings, templates and regular expressions blanked, so that a word in a message
is not a use). A file it cannot read to its end is itself a failure. The guard must also bite: a planted line for EVERY entry of every vocabulary below must be found at its line (the real folder is
never changed), and files with the same words in comments, strings and allowed forms must pass.
Run:  python -I -B -X utf8 tests/test_face_js_guard.py"""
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
import face_oracle  # noqa: E402  (the wording lint and the source guard of the add-on; imports nothing of gazewake until a fake is asked for)

WEB = ROOT / "gazewake" / "web"
TOOLS = ROOT / "tools"

TAB_GLOB = "face*.js"                               # gazewake/web/js: the tab (and any file it grows into)
SELFTEST_GLOBS = ("face*.js",)                      # gazewake/web/selftest: the page of the harness and the cases
SELFTEST_PAGES = ("face.html",)
CSS_GLOB = "face*.css"
DRIVERS = ("selftest_face.py",)
TAB_MAY_IMPORT = {"./api.js", "./keys.js"}          # the program modules the tab may import (each has its own tests); every other import is a finding
MUST_SCAN = {"tab": {"face.js"}, "selftest": {"face.js", "face_cases.js", "face.html"}}
THE_WORD = "con" + "sent"                           # what GazeWake cannot check; written in two pieces so that this file does not hold it either

# ---------------------------------------------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------------------------------------------
STORAGE = (r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase|caches|cookie|showSaveFilePicker|showOpenFilePicker|FileReader|webkitRequestFileSystem)\b"
           r"|\bnavigator\s*\.\s*storage\b")
METHOD_NAMED_IMPORT = re.compile(r"\bimport\s*\(\s*\)\s*\{")          # `async import() { ... }`: a method that is called "import", not a dynamic import
EVAL = r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]"
SELFTEST_POST = re.compile(r"(?:(?:window|globalThis|self)\s*\.\s*)?fetch\s*\(\s*`\$\{api\.base\}api/selftest`\s*,")
PREFS = re.compile(r"\bprefs\b")
OBJECT_URL = re.compile(r"\bcreateObjectURL\b")
BLOB_OF_TEXT = re.compile(r"\bURL\s*\.\s*createObjectURL\s*\(\s*new\s+Blob\s*\(\s*\[\s*buffer\s*\]\s*,\s*\{\s*type\s*:\s*\"text/csv\"\s*\}\s*\)\s*\)")      # the ONE blob address of the tab: the numbers file
INLINE_STYLE = re.compile(r"\.\s*setAttribute\s*\(\s*[\"']style[\"']|\bcssText\b|<style\b", re.IGNORECASE)
ELEMENTS = r"script|iframe|img|embed|object|video|audio|canvas|source|track"
HELPER_ELEMENT = re.compile(rf"(?<![\w$.])el\s*\(\s*[\"'`](?:{ELEMENTS})[\"'`]")      # face.js makes elements through el(tag, ...)
OUTSIDE_ELEMENT = re.compile(rf"^[^)]*?[\"'`](?:{ELEMENTS})[\"'`]")
SET_INTERVAL = re.compile(r"\bsetInterval\b")
# a chart library, a face engine, a model runtime or a ready-made dashboard, named in code (a string or an identifier)
THIRD_PARTY = re.compile(r"chart\.js|chartjs|(?<![A-Za-z0-9_])d3(?:[.\-_/]|(?![A-Za-z0-9_]))|plotly|uplot|dygraph|echarts|highcharts|apexcharts|smoothie|lightweight-charts|vega-lite|bokeh|grafana|jspsych|psychopy|(?<![A-Za-z0-9_])lab\.js"
                         r"|openface|py-?feat|hsemotion|deepface|mediapipe|(?<![A-Za-z0-9_])dlib|opencv|(?<![A-Za-z0-9_])cv2(?![A-Za-z0-9_])|face-api|clmtrackr|jeeliz|tracking\.js|human\.js|insightface|retinaface"
                         r"|tensorflow|onnx|transformers|ml5|brain\.js|torch",
                         re.IGNORECASE)
# a claim that a number is right, in a string. The label "not validated on real recordings" is the one phrase that must hold the word; it is cut out first.
CLAIM = re.compile(r"(?<![A-Za-z0-9_])(?:exact|exactly|precise|precisely|accurate|accurately|accuracy|perfect|perfectly|guarantee|guarantees|guaranteed|verified|validated|certified|calibrated)(?![A-Za-z0-9_])", re.IGNORECASE)
LABEL_EXEMPT = re.compile(r"\bnot\s+validated\s+on\s+real\s+recordings\b", re.IGNORECASE)
# a face is never shown, played, decoded, recorded or drawn by the page (looked for in code: a word in a message is not a use). The words that read a picture back are PIXELS (the guard of the Areas tab).
MEDIA = (r"\bnew\s+Audio\b|\b(?:AudioContext|webkitAudioContext|OfflineAudioContext|decodeAudioData|createMediaElementSource|createMediaStreamSource|MediaRecorder|MediaSource|getUserMedia|"
         r"getDisplayMedia|HTMLVideoElement|HTMLMediaElement|HTMLCanvasElement|HTMLImageElement|OffscreenCanvas|getContext|requestVideoFrameCallback|VideoDecoder|ImageDecoder|FaceDetector|"
         r"WebGLRenderingContext|SpeechRecognition|webkitSpeechRecognition)\b|\.\s*play\s*\(")
MEDIA_RULE = ("media", re.compile(MEDIA))
API_STRING = re.compile(r"[\"'`](api/[^\"'`]*)")
FACE_ROUTE = re.compile(r"^api/rec/\$\{rid\}/(?:face(?:/(?:progress|confirm|revoke|start|cancel|attach|forget))?|export/face\.csv)$")
PIXEL_RULE = ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b"))
TAB_RULES = [
    PIXEL_RULE,
    MEDIA_RULE,
    ("storage", re.compile(STORAGE)),
    ("network", re.compile(rf"\b(?:{NETWORK})\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(rf"(?:\b|\.)(?:{HTML_SINKS})\b")),
    ("eval", re.compile(EVAL)),
]
SELFTEST_RULES = [
    PIXEL_RULE,
    MEDIA_RULE,
    ("network", re.compile(r"\b(?:XMLHttpRequest|sendBeacon|WebSocket|EventSource|importScripts)\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(r"\b(?:insertAdjacentHTML|createContextualFragment|srcdoc|setHTMLUnsafe)\b|\bdocument\s*\.\s*write(?:ln)?\b")),
    ("eval", re.compile(EVAL)),
]
CASES_MAY_READ_THE_DOWNLOAD = {"face_cases.js"}      # the one self-test file that wraps URL.createObjectURL, to read the bytes of the file that the click on "Download" handed to the browser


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
    """(start, end) of the text between the braces of the LAST `opener {` in `bare` (a method head such as 'onHide() {': the last one is the handle that mount() returns; the first is the stub of a
    tab without the feature, which polls nothing), braces counted in `bare` (strings and regular expressions are blanked there); None when there is none."""
    ms = list(re.finditer(opener, bare))
    if not ms:
        return None
    m = ms[-1]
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
    """The findings in one file. scope: "tab" (gazewake/web/js/face*.js) or "selftest" (gazewake/web/selftest/face*.js)."""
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
        covered = {m.start() + m.group(0).index("createObjectURL") for m in BLOB_OF_TEXT.finditer(code)}
        for i, m in enumerate(OBJECT_URL.finditer(bare)):             # the ONE blob address of the tab is the numbers file (a Blob of the bytes, as text/csv); any other, or a second, is a finding
            if m.start() not in covered or i > 0:
                add(m.start(), "object-url")
        for m in INLINE_STYLE.finditer(code):
            if bare[m.start():m.start() + 4] == code[m.start():m.start() + 4] or m.group(0).lower().startswith("<style"):
                add(m.start(), "inline-style")
        for m in CLAIM.finditer(re.sub(LABEL_EXEMPT, lambda x: " " * len(x.group()), code)):
            if any(a <= m.start() < b for a, b in spans):             # (a word that is code, not text, is no claim)
                add(m.start(), "claim")
        for m in API_STRING.finditer(code):                           # every address the tab spells is a route of the feature
            if not FACE_ROUTE.match(m.group(1)):
                add(m.start(), "foreign-route")
        found += scan_polling(name, code, bare)
    else:
        for m in re.finditer(STORAGE, bare):
            add(m.start(), "storage")
        for m in PREFS.finditer(bare):
            add(m.start(), "prefs")
        if name not in CASES_MAY_READ_THE_DOWNLOAD:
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
    for m in re.finditer(THE_WORD, code, re.IGNORECASE):             # (not even in a message: GazeWake cannot check what it names)
        add(m.start(), "forbidden-word")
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
    for m in re.finditer(r"<(?:audio|video|iframe|embed|object|img|canvas|source|track)\b", html, re.IGNORECASE):
        found.append(Finding(name, line_of(html, m.start()), "outside-element"))
    for m in re.finditer(r"<style\b|\sstyle\s*=|\son[a-z]+\s*=", html, re.IGNORECASE):          # no inline style or handler: the page's policy forbids them
        found.append(Finding(name, line_of(html, m.start()), "inline-code"))
    for m in THIRD_PARTY.finditer(html):
        found.append(Finding(name, line_of(html, m.start()), "third-party"))
    for m in re.finditer(THE_WORD, html, re.IGNORECASE):
        found.append(Finding(name, line_of(html, m.start()), "forbidden-word"))
    return found


def scan_css(name: str, css: str) -> list[Finding]:
    found = []
    for m in re.finditer(r"@import\b|\burl\s*\(|https?://", css, re.IGNORECASE):
        found.append(Finding(name, line_of(css, m.start()), "outside-address"))
    for m in re.finditer(THE_WORD, css, re.IGNORECASE):
        found.append(Finding(name, line_of(css, m.start()), "forbidden-word"))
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


# The driver (tools/selftest_face.py) has the page run small pieces of JavaScript from strings. It reads no pixel, shows no face, and names the browser's storage only to clear the keys of the
# program in its throw-away browser (the one constant CLEAR_PREFS and the one line that puts the keys of the program back, exactly as the drivers of the other tabs do).
DRIVER_PIXELS = re.compile(rf"\b(?:{PIXELS})\b")
DRIVER_MEDIA = re.compile(r"\bnew\s+Audio\b|\b(?:AudioContext|decodeAudioData|createMediaElementSource|MediaRecorder|getUserMedia|getDisplayMedia|HTMLVideoElement|getContext|FaceDetector)\b")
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
        if DRIVER_MEDIA.search(line):
            found.append(Finding(name, number, "media"))
        if DRIVER_STORAGE.search(line) and not DRIVER_STORAGE_OK.search(line):
            found.append(Finding(name, number, "storage"))
        if re.search(THE_WORD, line, re.IGNORECASE) and not re.search(r"THE_WORD\s*=|[\"']con[\"']\s*\+\s*[\"']sent[\"']|\[\s*[\"']con[\"']\s*,\s*[\"']sent", line):
            found.append(Finding(name, number, "forbidden-word"))
    return sorted(set(found), key=lambda f: (f.file, f.line, f.rule))


# ---------------------------------------------------------------------------------------------------------------------------------
# the words of the page: every string of the tab through the lint of the add-on (word boundaries, one exemption)
# ---------------------------------------------------------------------------------------------------------------------------------
# what is not a word of the page although it is a string: the class names of the tab ("fc-subtitle", "fc-hint fc-message"), a class list that ends in a template part, and the one value of aria-live
# that the tab uses ("polite")
TECHNICAL = re.compile(r"^(?:fc-[a-z0-9_-]+(?: fc-[a-z0-9_-]+)*(?: \$\{[a-z]+\})?|polite)$")


def tab_strings(text: str) -> list[str]:
    """Every string, template piece and regular expression of the tab, as plain text (a template is cut at its ${ } parts: the lint is about words, and every word is whole in one piece)."""
    code, bare = tokenize(text)
    out = []
    for a, b in string_spans(code, bare):
        piece = code[a:b].replace('\\"', '"').replace("\\'", "'").replace("\\n", " ").replace("\\\\", "\\").strip()
        if piece and not TECHNICAL.match(piece):
            out.append(piece)
    return out


def sentence_problems(strings: list[str], where: str = "the tab") -> list[str]:
    """The banned words (whole words, tests/contract.py plus the face rules; 'The results are estimates of facial movement, not feelings.' is the one exemption) and the rule of hedging, over `strings`."""
    return face_oracle.wording_problems(strings, where=where) + face_oracle.hedge_problems(strings, where=where)


# ---------------------------------------------------------------------------------------------------------------------------------
# the numbers and names that the page repeats from the server
# ---------------------------------------------------------------------------------------------------------------------------------
def js_number(text: str, name: str) -> int:
    m = re.search(rf"export const {name} = (\d[\d_]*);", text)
    assert m, f"{name} is not defined as a plain number"
    return int(m.group(1).replace("_", ""))


def js_list(text: str, name: str) -> list[str]:
    m = re.search(rf"(?:export )?const {name} = \[([^\]]*)\];", text)
    assert m, f"{name} is not defined as a list"
    return json.loads("[" + m.group(1) + "]")


def js_string(text: str, name: str) -> str:
    m = re.search(rf"(?:export )?const {name} = (\"(?:[^\"\\\n]|\\.)*\");", text)
    assert m, f"{name} is not defined as a plain string"
    return json.loads(m.group(1))


def js_object_strings(text: str, name: str) -> dict[str, str]:
    """{key: text} of `export const NAME = { key: "text", ... };` written on one line or several, values plain strings (a value that is a function is not read)."""
    m = re.search(rf"(?:export )?const {name} = \{{(.*?)\n\}};", text, re.S)
    assert m, f"{name} is not defined as an object"
    return {k: json.loads(v) for k, v in re.findall(r'^\s*([A-Za-z_]+):\s*("(?:[^"\\\n]|\\.)*"),?\s*(?://.*)?$', m.group(1), re.M)}


# ---------------------------------------------------------------------------------------------------------------------------------
# the tests
# ---------------------------------------------------------------------------------------------------------------------------------
class RealTree(unittest.TestCase):
    def test_the_files_of_the_face_feature_keep_the_promises(self):
        found, seen = scan_tree(WEB)
        self.assertEqual(found, [])
        for scope, names in MUST_SCAN.items():
            self.assertTrue(names <= seen[scope], f"the guard did not find {sorted(names - seen[scope])} ({scope})")

    def test_the_guard_reads_real_files_with_real_content(self):
        """A guard that scans empty files passes everything: the files it must read are not tiny, and the style sheet exists."""
        for rel, least in (("js/face.js", 30_000), ("selftest/face_cases.js", 60_000), ("selftest/face.js", 2_000), ("selftest/face.html", 500), ("css/face.css", 2_000)):
            with self.subTest(rel):
                self.assertGreater(len((WEB / rel).read_text(encoding="utf-8")), least)

    def test_the_driver_holds_no_picture_word_no_media_word_and_names_the_browsers_storage_only_where_it_clears_the_keys_of_the_program(self):
        for name in DRIVERS:
            with self.subTest(name):
                self.assertTrue((TOOLS / name).is_file(), "the guard did not find a driver (a file was renamed?): change DRIVERS")
                self.assertEqual(scan_driver(name, (TOOLS / name).read_text(encoding="utf-8")), [])
        text = (TOOLS / "selftest_face.py").read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#") and DRIVER_STORAGE.search(ln)]
        self.assertEqual(len(lines), 2, f"the driver names the storage in {len(lines)} lines (the constant and the one line that puts the keys of the program back): {lines}")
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
        self.assertEqual(specs_of(WEB / "js" / "face.js"), ["./api.js", "./keys.js"])
        self.assertEqual(specs_of(WEB / "selftest" / "face.js"), ["../js/api.js", "./face_cases.js"])
        self.assertEqual(sorted(set(specs_of(WEB / "selftest" / "face_cases.js"))), sorted(["../js/analysis.js", "../js/api.js", "../js/face.js", "../js/features.js", "../js/sidebar.js"]))

    def test_the_tab_keeps_nothing_in_the_browser_and_makes_one_blob_address_for_the_numbers_file(self):
        code, tab = tokenize((WEB / "js" / "face.js").read_text(encoding="utf-8"))
        self.assertEqual(len(PREFS.findall(tab)), 0)
        self.assertEqual(re.findall(STORAGE, tab), [])
        self.assertEqual(len(OBJECT_URL.findall(tab)), 1, "the tab makes exactly one blob address (the numbers file for the click on Download)")
        self.assertEqual(len(BLOB_OF_TEXT.findall(code)), 1)
        self.assertEqual(len(re.findall(r"\brevokeObjectURL\b", tab)), 1, "the blob address is given back")
        for name in ("face.js",):                                    # nothing else of the page makes or reads a blob address (the cases that read the download are the one exception)
            text = tokenize((WEB / "selftest" / name).read_text(encoding="utf-8"))[1]
            self.assertEqual(OBJECT_URL.findall(text), [], name)

    def test_lines_that_leave_the_session_leave_the_page_too_through_the_one_event_of_the_shell(self):
        """Withdraw, Delete and a void take the face lines out of GazeWake's session; the numbers that this page has loaded go with them: the tab asks the shell (main.js 'data:reload') for the tracks
        once, when a status says that lines that were attached are not any more, and never for the route. (The page case and the real story check what the page shows afterwards.)"""
        source = (WEB / "js" / "face.js").read_text(encoding="utf-8")
        self.assertEqual(source.count('"data:reload"'), 1, "one place asks the page's data to load again")
        self.assertEqual(source.count("detail: { tracks: true, route: false }"), 1, "the tracks only, never the route")
        self.assertEqual(len(re.findall(r"\breloadLines\s*\(", source)), 2, "the function and its one call")
        self.assertIn("if (before && before.result && before.result.attached && !(next.result && next.result.attached)) reloadLines();", source, "the call is made when attached lines are not attached any more")
        main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn('bus.addEventListener("data:reload", onReload);', main, "the shell listens to that event")

    def test_the_tab_has_one_timer_that_it_clears_and_no_interval(self):
        code, tab = tokenize((WEB / "js" / "face.js").read_text(encoding="utf-8"))
        self.assertEqual(len(SET_INTERVAL.findall(tab)), 0)
        self.assertEqual(scan_polling("face.js", code, tab), [])
        sets = re.findall(r"(\w+)\s*=\s*timers\s*\.\s*set\s*\(", tab)
        self.assertEqual(len(re.findall(r"\btimers\s*\.\s*set\s*\(", tab)), 2, "two places set a timer, and no more: the polling and the one-shot that gives the reload button back")
        self.assertEqual(sorted(sets), ["reloadTimer", "timer"], "each of them is kept in a variable of its own, so that it can be cleared")
        for name in sets:
            self.assertRegex(tab, rf"timers\s*\.\s*clear\s*\(\s*{name}\s*\)", f"the timer {name} is cleared")
        self.assertIn("if (reloadTimer === null)", tab, "the give-up of the reload button is set once, never twice")
        self.assertIn("if (reloadTimer !== null) { timers.clear(reloadTimer); reloadTimer = null; }", tab, "and it goes away with the tab")
        self.assertIn("const timers = options.timers", tab.replace("  ", " "))

    def test_the_numbers_are_shown_as_numbers_the_page_plays_decodes_and_draws_nothing(self):
        """The tab has no canvas, no video, no image, no audio object, no thumbnail and no chart of the face: the words that would make one are found nowhere in the tab or the self-test (a word in a
        message is not a use)."""
        for folder, globs in ((WEB / "js", (TAB_GLOB,)), (WEB / "selftest", SELFTEST_GLOBS)):
            for glob in globs:
                for path in sorted(folder.glob(glob)):
                    with self.subTest(path.name):
                        bare = tokenize(path.read_text(encoding="utf-8"))[1]
                        self.assertEqual([m.group(0) for m in MEDIA_RULE[1].finditer(bare)], [])
                        self.assertEqual([m.group(0) for m in PIXEL_RULE[1].finditer(bare)], [])
                        for word in ("<svg", "createElementNS", "WebGL", "beginPath", "lineTo", "moveTo", "fillRect", "thumbnail"):
                            self.assertNotIn(word, bare, word)
        html = (WEB / "selftest" / "face.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"<(?:audio|video|canvas|source|track|img)\b", html, re.IGNORECASE), [])
        tab = tokenize((WEB / "js" / "face.js").read_text(encoding="utf-8"))[1]
        self.assertEqual(re.findall(r"\bel\s*\(\s*\"(?:video|img|canvas|audio|source|track)\"", (WEB / "js" / "face.js").read_text(encoding="utf-8")), [])
        self.assertEqual(re.findall(r"\.(?:src|srcObject|poster)\s*=", tab), [], "the tab sets no source of a picture, a video or a sound")

    def test_the_stylesheet_asks_for_nothing_from_outside(self):
        for path in sorted((WEB / "css").glob(CSS_GLOB)):
            with self.subTest(path.name):
                self.assertEqual(scan_css(path.name, path.read_text(encoding="utf-8")), [])
        self.assertTrue(list((WEB / "css").glob(CSS_GLOB)))

    def test_no_other_page_file_of_the_feature_exists_that_the_switch_does_not_gate(self):
        """Any file of gazewake/web with a name that starts a word with 'face' (not the self-test) is on the list that the server answers 404 for while the feature is off
        (features.OPTIONAL_FEATURE_STATIC)."""
        from gazewake import features
        listed = {p for p in features.OPTIONAL_FEATURE_STATIC["face"]}
        real = set()
        for path in WEB.rglob("*"):
            rel = path.relative_to(WEB).as_posix()
            if path.is_file() and re.search(r"(?<![a-z])face", path.name.lower()) and not rel.startswith("selftest/"):
                real.add(rel)
        self.assertEqual(sorted(real - listed), [], "a page file of the feature is not on the list of files that stay hidden while the feature is off")
        self.assertEqual(sorted(listed - real), [], "a file on the list of hidden files does not exist")
        self.assertTrue({"js/face.js", "css/face.css"} <= listed)

    def test_the_word_for_what_gazewake_cannot_check_is_in_no_file_of_the_page_the_selftest_or_the_driver(self):
        files = [WEB / "js" / "face.js", WEB / "css" / "face.css", *sorted((WEB / "selftest").glob("face*")), *(TOOLS / n for n in DRIVERS), Path(__file__).resolve()]
        for path in files:
            with self.subTest(path.name):
                self.assertTrue(path.is_file(), path)
                text = path.read_text(encoding="utf-8")
                self.assertIsNone(re.search(THE_WORD, text, re.IGNORECASE), f"{path.name} holds the word")

    def test_no_face_engine_or_model_is_named_in_an_import_or_a_file_of_the_front_end(self):
        """The repository holds no engine: the names of the usual ones are in no import line of the front end, the self-test or the driver, and no file of the front end is a model or weights."""
        names = re.compile(r"(?:openface|py-?feat|hsemotion|deepface|mediapipe|dlib|cv2|opencv|tensorflow|onnx|torch|insightface|retinaface)", re.IGNORECASE)
        for path in [WEB / "js" / "face.js", *sorted((WEB / "selftest").glob("face*")), *(TOOLS / n for n in DRIVERS)]:
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.match(r"\s*(?:import|from)\b", line):
                    self.assertIsNone(names.search(line), f"{path.name}:{number} imports an engine: {line.strip()}")
        for path in WEB.rglob("*"):
            if path.is_file():
                self.assertNotIn(path.suffix.lower(), {".onnx", ".pt", ".pth", ".tflite", ".pb", ".h5", ".ckpt", ".safetensors", ".task", ".wasm"}, str(path))


class WordsOfThePage(unittest.TestCase):
    """The words of the tab: every string of the tab through the word-boundary lint of the add-on, and the lint itself shown to work both ways."""

    def test_every_string_of_the_tab_passes_the_lint(self):
        strings = tab_strings((WEB / "js" / "face.js").read_text(encoding="utf-8"))
        self.assertGreater(len(strings), 100, "the guard read too few strings of the tab")
        self.assertEqual(sentence_problems(strings), [])

    def test_every_string_of_the_driver_page_of_the_selftest_passes_the_lint_too(self):
        """The page that runs the cases (selftest/face.js) is judged by the same lint as the tab. The cases themselves (face_cases.js) are not scanned for words here: they hold the bad words on purpose,
        to show that their own lint finds them, and the wording of everything the tab showed in them is judged by that file's last case and again by tools/selftest_face.py."""
        strings = tab_strings((WEB / "selftest" / "face.js").read_text(encoding="utf-8"))
        self.assertEqual(sentence_problems(strings), [])

    def test_the_label_of_the_feature_is_in_the_tab_and_the_confirmation_exemption_is_only_the_one_sentence(self):
        tab = (WEB / "js" / "face.js").read_text(encoding="utf-8")
        self.assertIn("not validated on real recordings", tab)
        self.assertEqual(face_oracle.STATIC_CAVEATS, ("The results are estimates of facial movement, not feelings.",))
        # the one exemption does not let the word through anywhere else
        self.assertTrue(sentence_problems(["The results are estimates of facial movement, not feelings. The person's feelings are shown."]))
        self.assertEqual(sentence_problems(["The results are estimates of facial movement, not feelings."]), [])

    def test_known_good_words_pass_and_known_bad_words_fail_in_a_string_of_the_tab(self):
        for text in face_oracle.KNOWN_GOOD:
            with self.subTest(good=text):
                self.assertEqual(sentence_problems([text]), [], text)
        for rule, texts in face_oracle.KNOWN_BAD.items():
            for text in texts:
                with self.subTest(bad=text):
                    self.assertTrue(sentence_problems([text]), f"{text!r} ({rule}) passed the lint")
        for planted in ('const T = { a: "The emotion of the person." };\n', 'const T = { a: "Identification of the person." };\n', 'const T = { a: "The mood of the person." };\n',
                        'const T = { a: "A happy face." };\n', 'const T = { a: "The personality of the speaker." };\n', 'const T = { a: "Face recognition." };\n',
                        'const T = { a: "An attractive face." };\n', 'const T = { a: "Is the person telling the truth." };\n', 'const T = { a: "Stress level." };\n'):
            with self.subTest(planted=planted):
                self.assertTrue(sentence_problems(tab_strings(planted)), planted)
        self.assertEqual(tab_strings('e.className = "fc-subtitle"; x.setAttribute("aria-live", "polite"); y.className = "fc-hint fc-message";\n'), ["aria-live"], "class names and the ARIA value are not sentences")
        self.assertTrue(sentence_problems(tab_strings('const T = { a: "Emotion" };\n')), "a lone label is a word of the page")
        self.assertTrue(sentence_problems(tab_strings('const T = { a: "Polite" };\n')), "only the lower-case ARIA value is exempt")
        for fine in ('const T = { a: "The client sent the file to the loudspeaker." };\n', 'const T = { a: "Families and clients are not words of the lint." };\n'):
            self.assertEqual(sentence_problems(tab_strings(fine)), [], fine)

    def test_the_names_of_the_tracks_carry_the_hedge_and_neither_emotion_nor_identity(self):
        from gazewake import face
        ids = [f"face_au{n:02d}_{kind}_est" for n in face.FACS_LABELS for kind in "rc"] + [face.SHARE_ID]
        self.assertGreater(len(ids), 40)
        self.assertEqual(face_oracle.name_problems(ids), [])
        self.assertTrue(face_oracle.name_problems(["face_happy_est", "face_au12_r", "au12_r_est"]))
        self.assertEqual(sentence_problems([f"{face.FACS_LABELS[n]} (estimated strength)" for n in face.FACS_LABELS]), [])


class PageAndServerAgree(unittest.TestCase):
    """The numbers, states, names, sentences and addresses that the page repeats are those of the server (a drift on one side is found here, not by a person)."""

    def program(self, name="face.js"):
        return (WEB / "js" / name).read_text(encoding="utf-8")

    def test_the_numbers_of_the_tab_are_the_servers_numbers(self):
        from gazewake import api_face, face
        tab = self.program()
        self.assertEqual(js_string(tab, "FEATURE"), "face")
        self.assertEqual(js_number(tab, "POLL_MS"), 1000)
        self.assertEqual((js_number(tab, "REFERENCE_MIN_CHARS"), js_number(tab, "REFERENCE_MAX_CHARS")), (face.REFERENCE_MIN, face.REFERENCE_MAX))
        self.assertEqual(js_string(tab, "CSV_NAME"), api_face.CSV_NAME)
        self.assertEqual(re.search(r"const MARK = /(.*)/;", tab).group(1), "^" + api_face.MARK_RE.pattern + "$")
        self.assertEqual(re.search(r"const ENGINE_ID = /(.*)/;", tab).group(1), "^" + api_face.ENGINE_RE.pattern + "$")
        self.assertGreaterEqual(js_number(tab, "MAX_TRACKS"), face.MAX_COLUMNS + 1, "the tab lists at least every column and the share of usable lines")
        self.assertEqual(face.BIN_MS, 200)

    def test_the_states_and_the_words_for_them_are_the_servers(self):
        from gazewake import face
        tab = self.program()
        self.assertEqual(js_list(tab, "STATES"), list(face.STATES))
        self.assertEqual(js_list(tab, "PROGRESS_STATES"), ["none", "running", "done", "failed", "cancelled"])
        self.assertEqual(js_list(tab, "CAVEAT_IDS"), list(face.CAVEAT_IDS), "the eight points: the ids and their order are the server's")
        self.assertEqual(js_list(tab, "LICENCE_CLASSES"), list(face.LICENCE_CLASSES))
        self.assertEqual(js_list(tab, "KINDS"), ["table", "video"])
        self.assertEqual(js_object_strings(tab, "STATE_FALLBACK"), dict(face.STATE_TEXT), "the tab's own words for a state are the server's")

    def test_the_sentences_that_the_tab_and_the_server_both_say_are_the_same_words(self):
        from gazewake import face
        tab = self.program()
        words = js_object_strings(tab, "TEXT")
        for needle in ("not validated on real recordings", "Alignment tab", "Face camera (estimated)", "declared by whoever set it up"):
            self.assertIn(needle, tab, needle)
        self.assertIn("not validated on real recordings", face.EXPERIMENTAL_TEXT)
        self.assertIn(face.ESTIMATE_SENTENCE, face.CONFIRMATION_TEXT)
        self.assertNotIn(THE_WORD, face.CONFIRMATION_TEXT.lower())
        self.assertIn("other people's faces", face.CONFIRMATION_TEXT)
        self.assertEqual(words["facsFallback"], face.FACS_REVIEW_NOTE, "the tab's own words for the review of the names of the action units are the server's")
        self.assertEqual(face.GROUP, "Face camera (estimated)")
        self.assertIn(face.GROUP, words["linesNote"])
        self.assertIn(face.DECLARED_TEXT, tab)
        self.assertEqual(face.BIN_MS / 1000, 0.2)

    def test_the_addresses_of_the_tab_are_routes_of_the_server(self):
        from gazewake import api_face, routes  # noqa: F401  (importing api_face registers its routes)
        rid = "0123456789abcdef"
        tab = self.program()
        used = (("GET", ""), ("GET", "/progress"), ("POST", "/confirm"), ("POST", "/revoke"), ("POST", "/start"), ("POST", "/cancel"), ("POST", "/attach"), ("POST", "/forget"), ("GET", "export/face.csv"))
        for method, tail in used:
            with self.subTest(f"{method} {tail}"):
                path = f"api/rec/{rid}/{tail}" if tail.startswith("export") else f"api/rec/{rid}/face{tail}"
                self.assertIn(method, routes.methods_for(path))
        for literal in ("status: (rid) => `api/rec/${rid}/face`", "progress: (rid) => `api/rec/${rid}/face/progress`", "confirm: (rid) => `api/rec/${rid}/face/confirm`",
                        "revoke: (rid) => `api/rec/${rid}/face/revoke`", "start: (rid) => `api/rec/${rid}/face/start`", "cancel: (rid) => `api/rec/${rid}/face/cancel`",
                        "attach: (rid) => `api/rec/${rid}/face/attach`", "forget: (rid) => `api/rec/${rid}/face/forget`", "csv: (rid) => `api/rec/${rid}/export/face.csv`"):
            self.assertIn(literal, tab, f"the tab no longer spells {literal}")
        # every GET and POST route of the feature is used by the tab
        have = set()
        for r in routes._ROUTES:
            pattern = r.regex.pattern
            if "/face" not in pattern:
                continue
            for m in r.methods:
                if m != "HEAD":
                    have.add((m, "export/face.csv" if "export/face" in pattern else pattern.split("/face", 1)[1].replace("\\.", ".")))
        self.assertEqual(sorted(have - set(used)), [], "the server has a route that the guard does not know")
        self.assertEqual(sorted(set(used) - have), [], "the tab uses a route that the server does not have")
        api_js = self.program("api.js")
        for noun in ('face: "the face analysis"', '"face.csv": "the file of face estimates"'):
            self.assertIn(noun, api_js, f"api.js has no plain-language noun for {noun} (a failed request would be named badly)")

    def test_a_confirmation_that_the_tab_sends_is_the_one_the_server_reads(self):
        """The body of Confirm holds exactly the fields that the server's reader allows; the page sends no field that the server would refuse (so the reference is the only text it sends)."""
        tab = self.program()
        self.assertIn("const body = { version: d.confirmation.version, mark: markFor(), engine: isVideo() ? choice : null, reference: readReference(reference.value).text, licence_checked: needsLicence() && tickLicence.checked };", tab)
        self.assertIn("api.postJson(PATHS.forget(rid), { confirm: true })", tab)
        from gazewake import api_face
        self.assertEqual(api_face.MARK_RE.pattern, "[0-9a-f]{12}")
        self.assertEqual(api_face.ENGINE_RE.pattern, "[0-9a-f]{8}")
        server = (ROOT / "gazewake" / "api_face.py").read_text(encoding="utf-8")
        self.assertIn('{"version", "mark", "engine", "reference", "licence_checked", "revision"}', server, "the fields the server allows in a confirmation")

    def test_the_tab_the_shell_test_and_the_switch_agree(self):
        from gazewake import features
        tabs = (WEB / "js" / "features.js").read_text(encoding="utf-8")
        self.assertRegex(tabs, r'\{ id: "face", label: "Face", module: "\./face\.js", feature: "face" \}', "the Face tab is not listed as an entry of the optional feature")
        self.assertIn("face", features.OPTIONAL_FEATURES)
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES["face"], "gazewake.api_face")
        for rel in ("js/face.js", "css/face.css"):
            self.assertIn(rel, features.OPTIONAL_FEATURE_STATIC["face"])
            self.assertTrue((WEB / rel).is_file(), rel)

    def test_the_selftest_pages_exist_and_the_page_names_only_files_that_exist(self):
        for rel in ("selftest/face.html", "selftest/face.js", "selftest/face_cases.js"):
            self.assertTrue((WEB / rel).is_file(), rel)
        page = (WEB / "selftest" / "face.html").read_text(encoding="utf-8")
        for rel in re.findall(r"(?:src|href)=\"([^\"#]+)\"", page):
            self.assertTrue((WEB / "selftest" / rel).resolve().is_file(), f"face.html names {rel}, which is not a file")

    def test_the_browser_test_runs_the_driver(self):
        text = (ROOT / "tests" / "test_browser.py").read_text(encoding="utf-8")
        self.assertIn('self.check("selftest_face.py", "--clip", CLIP)', text)
        self.assertTrue((TOOLS / "selftest_face.py").is_file())

    def test_the_layout_test_knows_how_many_tabs_the_drawer_may_hold(self):
        """With every optional feature that has a tab on there are the seven tabs that are always there and four more; the layout targets are built for that many."""
        tabs = (WEB / "js" / "features.js").read_text(encoding="utf-8")
        ids = re.findall(r'\{ id: "([a-z]+)"', tabs)
        optional = re.findall(r'\{ id: "([a-z]+)"[^}]*feature: "(stimulus|live|face|voice)"', tabs)
        always = [i for i in ids if i not in {o[0] for o in optional}]
        self.assertEqual(len(always), 7)
        self.assertEqual([o[0] for o in optional], ["stimulus", "live", "voice", "face"])
        layout = (WEB / "selftest" / "layout.js").read_text(encoding="utf-8")
        built_for = int(re.search(r"drawerTabsMax:\s*(\d+)", layout).group(1))
        self.assertGreaterEqual(built_for, len(always) + len(optional), "the drawer must hold the seven always-on tabs and the four optional ones")
        drawer = (WEB / "selftest" / "drawer_tabs.js").read_text(encoding="utf-8")
        self.assertEqual(re.search(r"export const ALL_TABS = \[(.*?)\]", drawer).group(1).count('"'), 2 * (len(always) + len(optional)), "the drawer of the layout test is built with every tab")
        self.assertIn('"Face"', drawer)

    def test_the_signal_list_leaves_a_restricted_line_unticked(self):
        """The face lines are restricted (personal numbers): the page's default selection (sidebar.js) must never pick one, whatever else the recording has."""
        sidebar = (WEB / "js" / "sidebar.js").read_text(encoding="utf-8")
        self.assertIn("tracks.filter((t) => !t.restricted)", sidebar)
        body = sidebar[sidebar.index("export function defaultVisible"):sidebar.index("export function initialVisible")]
        self.assertNotIn("tracks.", body.replace("tracks.filter((t) => !t.restricted)", ""), "defaultVisible reads the list of tracks only through the filter of the restricted ones")

    SIDEBAR_PROBE = """
globalThis.location = { pathname: '/' };
const memory = new Map();
globalThis.localStorage = { getItem: (k) => (memory.has(k) ? memory.get(k) : null), setItem: (k, v) => { memory.set(k, String(v)); }, removeItem: (k) => { memory.delete(k); } };
const S = await import(%(sidebar)r);
const A = await import(%(api)r);
const tracks = [{ id: 'hr', label: 'Heart rate', group: 'Wristband', restricted: false }, { id: 'face_au12_r_est', label: 'AU12 (estimated strength)', group: 'Face camera (estimated)', restricted: true },
                { id: 'skin', label: 'Skin', group: 'Wristband', restricted: false }];
const out = [S.defaultVisible(tracks)];
for (const stored of [['face_au12_r_est'], ['hr', 'face_au12_r_est'], ['skin', 'hr'], [], ['nothing_of_this_recording']]) { A.prefs.set('tracks', stored); out.push(S.initialVisible(tracks)); }
console.log(JSON.stringify(out));
"""
    SIDEBAR_WANT = [["hr"], ["hr"], ["hr"], ["hr", "skin"], [], ["hr"]]

    def run_sidebar(self, js_dir: Path) -> list:
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed: the signal list was not run")
        script = self.SIDEBAR_PROBE % {"sidebar": (js_dir / "sidebar.js").as_uri(), "api": (js_dir / "api.js").as_uri()}
        r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_a_face_line_that_was_ticked_once_is_not_ticked_when_the_page_opens(self):
        """The ids of the face lines are the same in every recording, and the signal list remembers the ticked ids of this browser: a tick made in one recording must not bring a face line back
        ticked in another (the page never ticks a restricted line itself). Run on the real sidebar.js; a copy without the filter fails the same probe."""
        self.assertEqual(self.run_sidebar(WEB / "js"), self.SIDEBAR_WANT)
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory(prefix="gw face sidebar ") as tmp:
            copy = Path(tmp) / "js"
            shutil.copytree(WEB / "js", copy)
            (copy / "package.json").write_text('{"type": "module"}', encoding="utf-8")
            real = (copy / "sidebar.js").read_text(encoding="utf-8")
            planted = real.replace("tracks.filter((t) => !t.restricted && stored.includes(t.id))", "tracks.filter((t) => stored.includes(t.id))")
            self.assertEqual(real.count("tracks.filter((t) => !t.restricted && stored.includes(t.id))"), 1, "the anchor must occur exactly once (a stale anchor is not a caught mutant)")
            self.assertNotEqual(planted, real)
            (copy / "sidebar.js").write_text(planted, encoding="utf-8")
            self.assertNotEqual(self.run_sidebar(copy), self.SIDEBAR_WANT, "the probe must see the missing filter")

    def test_the_hottest_minute_and_the_warm_up_search_never_read_a_restricted_line(self):
        """The search for an air temperature and for a warm-up flag in the signal list looks at the lines that are not restricted: a face line is nobody's air temperature (and the guard bites)."""
        sidebar = (WEB / "js" / "sidebar.js").read_text(encoding="utf-8")
        part = sidebar[sidebar.index("// ---- hottest minute"):]
        self.assertIn("findTemperature(session.tracks.filter((t) => !t.restricted))", part)
        self.assertIn("session.tracks.filter((t) => !t.restricted).find(", part)
        planted = part.replace("findTemperature(session.tracks.filter((t) => !t.restricted))", "findTemperature(session.tracks)")
        self.assertNotIn("findTemperature(session.tracks.filter((t) => !t.restricted))", planted, "the planted line must differ from the real one")
        self.assertIn("findTemperature(session.tracks)", planted)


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
    # ---- a face is never shown, played, decoded, recorded or drawn
    ("tab", "const v = document.createElement(\"video\");\n", [(1, "outside-element")]),
    ("tab", "host.append(el(\"video\", \"fc-face\"));\n", [(1, "outside-element")]),
    ("tab", "host.append(el(\"img\"));\n", [(1, "outside-element")]),
    ("tab", "host.append(el(\"canvas\", \"fc-wave\"));\n", [(1, "outside-element")]),
    ("tab", "host.append(document.createElement(\"canvas\"));\n", [(1, "outside-element")]),
    ("tab", "const a = new Audio(url);\n", [(1, "media")]),
    ("tab", "video.play();\n", [(1, "media")]),
    ("tab", "const g = canvas.getContext(\"2d\");\n", [(1, "media")]),
    ("tab", "const g = new OffscreenCanvas(1, 1);\n", [(1, "media")]),
    ("tab", "const s = await navigator.mediaDevices.getUserMedia({ video: true });\n", [(1, "media")]),
    ("tab", "const d = new FaceDetector();\n", [(1, "media")]),
    ("tab", "v.requestVideoFrameCallback(f);\n", [(1, "media")]),
    ("selftest", "const a = new Audio('x.wav');\n", [(1, "media")]),
    ("selftest", "const g = c.getContext('2d');\n", [(1, "media")]),
    ("selftest", "const v = new HTMLVideoElement();\n", [(1, "media")]),
    # ---- the picture is never read
    ("tab", "g.drawImage(video, 0, 0);\nconst d = g.getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback"), (2, "pixel-readback")]),
    ("tab", "const s = canvas.toDataURL();\ncanvas.toBlob(f);\n", [(1, "pixel-readback"), (2, "pixel-readback")]),
    ("tab", "const b = await createImageBitmap(frame);\n", [(1, "pixel-readback")]),
    ("tab", "const s = video.captureStream();\n", [(1, "pixel-readback")]),
    ("selftest", "const d = c.getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback")]),
    # ---- nothing is kept in the browser
    ("tab", "localStorage.setItem('reference', 30);\n", [(1, "storage")]),
    ("tab", "sessionStorage.setItem('reference', x);\n", [(1, "storage")]),
    ("tab", "const db = indexedDB.open('face');\n", [(1, "storage")]),
    ("tab", "const c = await caches.open('numbers');\n", [(1, "storage")]),
    ("tab", "document.cookie = 'a=1';\n", [(1, "storage")]),
    ("tab", "const h = await window.showSaveFilePicker();\n", [(1, "storage")]),
    ("tab", "const r = new FileReader();\n", [(1, "storage")]),
    ("tab", "prefs.set('face', id);\n", [(1, "prefs")]),
    ("tab", "const u = URL.createObjectURL(blob);\n", [(1, "object-url")]),
    ("tab", "const u = URL.createObjectURL(new Blob([buffer], { type: \"text/html\" }));\n", [(1, "object-url")]),
    ("tab", "const u = URL.createObjectURL(new Blob([buffer], { type: \"text/csv\" }));\nconst v = URL.createObjectURL(new Blob([buffer], { type: \"text/csv\" }));\n", [(2, "object-url")]),
    ("selftest", "localStorage.setItem('a', 'b');\n", [(1, "storage")]),
    ("selftest", "const k = Object.keys(localStorage);\n", [(1, "storage")]),             # (the files of the self-test may not even look)
    ("selftest", "prefs.set('x', 1);\n", [(1, "prefs")]),
    ("selftest", "const u = URL.createObjectURL(blob);\n", [(1, "storage")]),             # (only face_cases.js may read the download; the planted file has another name)
    # ---- no outside world, no markup from text
    ("tab", "const r = await fetch(url);\n", [(1, "network")]),
    ("tab", "const r = await fetch('api/rec/x/face');\n", [(1, "network"), (1, "foreign-route")]),
    ("tab", "navigator.sendBeacon('x', data);\n", [(1, "network")]),
    ("tab", "const s = new WebSocket('ws://x/y');\n", [(1, "network"), (1, "outside-address")]),
    ("tab", "const s = new EventSource('api/rec/x/face/events');\n", [(1, "network"), (1, "foreign-route")]),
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
    ("tab", "el.setAttribute(\"style\", \"color: red\");\n", [(1, "inline-style")]),
    ("tab", "box.style.cssText = 'color: red';\n", [(1, "inline-style")]),
    ("tab", "const t = '<style>a { }</style>';\n", [(1, "inline-style")]),
    ("tab", "const r = await api.getJson('api/live/status');\n", [(1, "foreign-route")]),
    ("tab", "const r = await api.postJson(`api/rec/${rid}/live`, {});\n", [(1, "foreign-route")]),
    ("tab", "const r = await api.postJson(`api/rec/${rid}/face/upload`, {});\n", [(1, "foreign-route")]),
    ("tab", "const r = await api.getBin(`api/rec/${rid}/export/face.mp4`);\n", [(1, "foreign-route")]),
    ("tab", "const r = await api.getBin(`api/rec/${rid}/face/frame`);\n", [(1, "foreign-route")]),
    # ---- third-party code
    ("tab", "import Chart from 'chart.js';\n", [(1, "outside-import"), (1, "third-party")]),
    ("tab", "const x = d3.scaleLinear();\n", [(1, "third-party")]),
    ("tab", "import * as m from 'mediapipe';\n", [(1, "outside-import"), (1, "third-party")]),
    ("selftest", "import { t } from '../vendor/dygraph.js';\n", [(1, "third-party"), (1, "unscanned-import")]),
    # ---- a claim that a number is right (the one label that holds the word is cut out; "is validated" is not)
    ("tab", "const T = { a: \"Times are exact.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"The values are accurate to a tenth.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"A verified estimate.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"Guaranteed to line up.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"The numbers are validated on real recordings.\" };\n", [(1, "claim")]),
    ("tab", "const T = { a: \"Calibrated.\" };\n", [(1, "claim")]),
    # ---- the word for what GazeWake cannot check
    ("tab", "const T = { a: \"The person gave " + THE_WORD + ".\" };\n", [(1, "forbidden-word")]),
    ("tab", "// the " + THE_WORD + " of the person\n", []),                                  # (a comment is not read by the tokenizer; the files are checked as text by RealTree)
    ("selftest", "const T = 'Please " + THE_WORD + ".';\n", [(1, "forbidden-word")]),
    # ---- what the guard does not read cannot be imported
    ("tab", "import { x } from './helper.js';\n", [(1, "unscanned-import")]),
    ("tab", "import './helper.js';\n", [(1, "unscanned-import")]),
    ("tab", "const m = await import('./helper.js');\n", [(1, "unscanned-import")]),
    ("tab", "import { y } from './sub/face_y.js';\n", [(1, "unscanned-import")]),
    ("tab", "import { z } from '../js/helpers.js';\n", [(1, "unscanned-import")]),
    ("tab", "import { s } from './voice.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from './helper.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from './sub/face_h.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from './voice_cases.js';\n", [(1, "unscanned-import")]),
    ("selftest", "import { h } from '../stimulus/helper.js';\n", [(1, "unscanned-import")]),
    # ---- the self-test files
    ("selftest", "await fetch('https://example.com/');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "await fetch(`${api.base}api/rec/x/face`);\n", [(1, "network")]),                  # only the result is posted
    ("selftest", "await fetch(api.base + 'api/selftest');\n", [(1, "network")]),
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
        polling_rules = ("poll-not-cleared", "visibility-listener-kept", "hidden-page-keeps-polling", "set-interval")
        for scope, text, want in PLANTED:
            with self.subTest(scope=scope, text=text.strip().splitlines()[0][:60]):
                name = "face_planted.js"
                if scope == "tab" and not any(r in polling_rules for _, r in want):
                    body = GOOD_POLLING + text                                     # (a planted line sits next to a tab that polls correctly: only the planted rule is found)
                    shift = GOOD_POLLING.count("\n")
                    want_here = [(line + shift, rule) for line, rule in want]
                else:
                    body, want_here = text, want
                got = [(f.line, f.rule) for f in scan_text(name, body, scope)]
                self.assertEqual(sorted(set(got)), sorted(set(want_here)))

    # ---- every word of every vocabulary of the guard is found when it is planted: one planted line per entry (an entry that was dropped from a list cannot go unseen)
    @staticmethod
    def rules_found(text: str, scope: str = "tab") -> set:
        body = GOOD_POLLING + text if scope == "tab" else text
        return {f.rule for f in scan_text("face_planted.js", body, scope)}

    @staticmethod
    def group_names(pattern: str) -> list:
        """The names inside the first group `(?:a|b|c)` of a pattern, as the guard's own text gives them."""
        start = pattern.index("(?:") + 3
        depth, i = 1, start
        while depth:
            depth += {"(": 1, ")": -1}.get(pattern[i], 0)
            i += 1
        return face_oracle.alternatives(pattern[start:i - 1])

    def test_every_storage_name_is_found(self):
        names = self.group_names(STORAGE.split("|\\bnavigator")[0])
        self.assertEqual(len(names), 10)                                                              # the number of names that the pattern holds: a name added to it needs a line here
        for name in names:
            with self.subTest(name):
                self.assertIn("storage", self.rules_found(f"const x = {name};\n"), name)
                self.assertIn("storage", self.rules_found(f"const x = {name};\n", "selftest"), name)
        self.assertIn("storage", self.rules_found("const e = await navigator.storage.estimate();\n"))

    def test_every_element_the_tab_may_not_make_is_found_in_both_ways_of_making_it(self):
        names = ELEMENTS.split("|")
        self.assertEqual(len(names), 10)
        for name in names:
            with self.subTest(name):
                self.assertIn("outside-element", self.rules_found(f'host.append(el("{name}"));\n'), name)
                self.assertIn("outside-element", self.rules_found(f'host.append(document.createElement("{name}"));\n'), name)

    def test_every_media_name_is_found_in_the_tab_and_in_the_selftest(self):
        names = self.group_names(MEDIA.split("|", 1)[1])
        self.assertEqual(len(names), 23)
        for name in names:
            with self.subTest(name):
                self.assertIn("media", self.rules_found(f"const x = {name};\n"), name)
                self.assertIn("media", self.rules_found(f"const x = {name};\n", "selftest"), name)
        self.assertIn("media", self.rules_found("const a = new Audio();\n"))
        self.assertIn("media", self.rules_found("clip.play();\n"))

    def test_every_picture_readback_name_is_found_in_the_tab_and_in_the_selftest(self):
        names = PIXELS.split("|")
        self.assertEqual(len(names), 10)
        for name in names:
            with self.subTest(name):
                self.assertIn("pixel-readback", self.rules_found(f"const x = {name};\n"), name)
                self.assertIn("pixel-readback", self.rules_found(f"const x = {name};\n", "selftest"), name)

    def test_every_network_name_and_every_html_sink_is_found(self):
        names = NETWORK.split("|")
        self.assertEqual(len(names), 6)
        for name in names:
            with self.subTest(name):
                self.assertIn("network", self.rules_found(f"const x = {name}(url);\n"), name)
        sinks = face_oracle.alternatives(HTML_SINKS)
        self.assertEqual(len(sinks), 10)
        for sink in sinks:
            with self.subTest(sink):
                if sink.startswith("document"):
                    for call in ("document.write(x);\n", "document.writeln(x);\n"):
                        self.assertIn("html-sink", self.rules_found(call), call)
                    continue
                self.assertIn("html-sink", self.rules_found(f"box.{sink} = text;\n"), sink)

    def test_every_word_of_a_claim_is_found_and_the_one_label_is_not(self):
        words = self.group_names(CLAIM.pattern)
        self.assertEqual(len(words), 16)
        for word in words:
            with self.subTest(word):
                self.assertIn("claim", self.rules_found(f'const T = {{ a: "The numbers are {word}." }};\n'), word)
        self.assertNotIn("claim", self.rules_found('const T = { a: "Experimental, not validated on real recordings." };\n'))

    def test_every_third_party_name_is_found(self):
        names = ["chart.js", "chartjs", "d3", "plotly", "uplot", "dygraph", "echarts", "highcharts", "apexcharts", "smoothie", "lightweight-charts", "vega-lite", "bokeh", "grafana", "jspsych",
                 "psychopy", "lab.js", "openface", "py-feat", "hsemotion", "deepface", "mediapipe", "dlib", "opencv", "cv2", "face-api", "clmtrackr", "jeeliz", "tracking.js", "human.js",
                 "insightface", "retinaface", "tensorflow", "onnx", "transformers", "ml5", "brain.js", "torch"]
        self.assertEqual(len(face_oracle.alternatives(THIRD_PARTY.pattern)), len(names))             # one sample for each alternative of the pattern
        for name in names:
            with self.subTest(name):
                self.assertIn("third-party", self.rules_found(f'const lib = "{name}";\n'), name)
                self.assertIn("third-party", self.rules_found(f'const lib = "{name}";\n', "selftest"), name)
        self.assertIn("third-party", self.rules_found('const lib = "pyfeat";\n'))
        self.assertNotIn("third-party", self.rules_found('const lib = "d30";\n'))
        self.assertNotIn("third-party", self.rules_found('const lib = "face_au12_r_est";\n'))

    def test_every_eval_form_is_found(self):
        for text in ("eval(x);\n", "new Function(a);\n", "Function(a);\n", "setTimeout('f()', 1);\n", "setInterval(\"f()\", 1);\n", "setTimeout(`f()`, 1);\n"):
            with self.subTest(text):
                self.assertIn("eval", self.rules_found(text), text)
                self.assertIn("eval", self.rules_found(text, "selftest"), text)

    def test_a_good_polling_tab_is_clean_and_each_part_of_it_matters(self):
        self.assertEqual(scan_text("face.js", GOOD_POLLING, "tab"), [])

    def test_the_same_words_in_comments_strings_and_allowed_forms_pass(self):
        clean = [
            ("tab", GOOD_POLLING + "// no localStorage, no fetch, no new Audio(), no getContext, no drawImage, no setInterval here; openface is not used\n"),
            ("tab", GOOD_POLLING + "/* innerHTML and drawImage and prefs and getImageData are only words in a comment */\n"),
            ("tab", GOOD_POLLING + "const T = { a: \"Experimental, not validated on real recordings. Every number here is an estimate of facial movement.\" };\n"),
            ("tab", GOOD_POLLING + "const T = { a: \"Not Validated On Real Recordings.\" };\n"),
            ("tab", GOOD_POLLING + "const note = \"fetch and localStorage and new Audio() are only words in this message\";\n"),
            ("tab", GOOD_POLLING + "const kind = x.kind === \"video\" ? \"A recording that a program has to read\" : \"table\";\nconst isVideo = () => kind === \"video\";\n"),
            ("tab", GOOD_POLLING + "const lane = `api/rec/${rid}/face/confirm`;\nconst x = `api/rec/${rid}/face`;\n"),
            ("tab", GOOD_POLLING + "const csv = (rid) => `api/rec/${rid}/export/face.csv`;\n"),
            ("tab", GOOD_POLLING + "const w = host.style.width;\nbox.style.width = `${w}px`;\nbox.textContent = label;\n"),
            ("tab", GOOD_POLLING + "import { isStale } from './api.js';\nimport { shortcutKey } from './keys.js';\n"),
            ("tab", GOOD_POLLING + "const re = /fetch|localStorage|getImageData|AudioContext/;\n"),
            ("tab", GOOD_POLLING + "url = URL.createObjectURL(new Blob([buffer], { type: \"text/csv\" }));\nsetTimeout(() => URL.revokeObjectURL(url), 1000);\n"),
            ("tab", GOOD_POLLING + "const progress = el(\"progress\", \"fc-progress\");\nconst a = el(\"a\");\nconst videoKind = 3;\n"),
            ("selftest", "const post = (payload) => fetch(`${api.base}api/selftest`, { method: 'POST', body: JSON.stringify(payload) });\n"),
            ("selftest", "import * as api from '../js/api.js';\nimport { cases } from './face_cases.js';\n"),
            ("selftest", "// localStorage and getImageData and new Audio are words in a comment\nconst s = 'fetch(url) in a message';\n"),
            ("selftest", "box.innerHTML = '';\n"),
            ("selftest", "check(!document.querySelector('canvas, audio, video, img'), 'the tab shows no media');\n"),
        ]
        for scope, text in clean:
            with self.subTest(scope=scope, text=text.strip().splitlines()[-1][:70]):
                self.assertEqual(scan_text("face_ok.js", text, scope), [])
        self.assertEqual(scan_text("face_cases.js", "const made = URL.createObjectURL;\nURL.createObjectURL = function (blob) { got.push(blob); return made.call(URL, blob); };\n", "selftest"), [],
                         "the cases of the self-test read the download through the blob address")
        self.assertEqual(scan_text("face_cases.js", "const x = new RegExp(['\\\\bcon', 'sent\\\\b'].join(''), 'i');\n", "selftest"), [])

    def test_a_page_with_inline_code_or_an_outside_address_is_found(self):
        self.assertEqual([(f.line, f.rule) for f in scan_page("face.html", "<html>\n<script src=\"https://x.example/a.js\"></script>\n</html>")], [(2, "outside-import"), (2, "outside-address")])
        self.assertEqual([(f.line, f.rule) for f in scan_page("face.html", "<script>alert(1)</script>")], [(1, "outside-import")])
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("face.html", "<body onload=\"x()\">\n<img src=\"a.png\">\n</body>")), [(1, "inline-code"), (2, "outside-element")])
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("face.html", "<video src=\"a.mp4\"></video>\n<canvas></canvas>")), [(1, "outside-element"), (2, "outside-element")])
        self.assertEqual([(f.line, f.rule) for f in scan_page("face.html", "<style>a { }</style>")], [(1, "inline-code")])
        self.assertEqual([(f.line, f.rule) for f in scan_page("face.html", "<!-- <script>x</script> -->\n<script type=\"module\" src=\"face.js\"></script>")], [])
        self.assertEqual([(f.line, f.rule) for f in scan_css("face.css", "a { background: url(x.png); }\n@import 'b.css';")], [(1, "outside-address"), (2, "outside-address")])
        self.assertEqual(scan_css("face.css", "a { color: red; }"), [])
        self.assertEqual([(f.line, f.rule) for f in scan_css("face.css", "a { color: red; }\n/* the " + THE_WORD + " */")], [(2, "forbidden-word")])

    def test_the_driver_scan_finds_a_picture_word_a_media_word_and_a_storage_word_but_not_the_listed_lines(self):
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "x = 1\npage.evaluate(\"c.getContext('2d').getImageData(0, 0, 1, 1)\")\n")], [(2, "media"), (2, "pixel-readback")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "x = 1\npage.evaluate(\"c.toDataURL()\")\n")], [(2, "pixel-readback")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "x = 1\npage.evaluate(\"new AudioContext()\")\n")], [(2, "media")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "x = 1\npage.evaluate(\"navigator.mediaDevices.getUserMedia({video: true})\")\n")], [(2, "media")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "a = 1\nb = \"localStorage.getItem('run')\"\n")], [(2, "storage")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "a = 1\nb = 'I " + THE_WORD + "'\n")], [(2, "forbidden-word")])
        self.assertEqual([(f.line, f.rule) for f in scan_driver("d.py", "# a comment about localStorage and getImageData and AudioContext\nok = 1\n")], [])
        self.assertEqual(scan_driver("d.py", "CLEAR_PREFS = \"try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}\"\n"), [])
        self.assertEqual(scan_driver("d.py", "put = ''.join(f\"localStorage.setItem({json.dumps('gazewake.' + k)}, 1);\" for k in prefs)\n"), [])
        self.assertEqual(scan_driver("d.py", "THE_WORD = \"con\" + \"sent\"\n"), [])

    def test_a_copy_of_the_real_files_with_one_planted_line_is_found_and_the_real_folder_is_unchanged(self):
        """The whole chain on a temporary copy: scan_tree finds each planted line in the right file, and the files of the program are not touched."""
        import shutil
        import tempfile
        before = {rel: (WEB / rel).read_bytes() for rel in ("js/face.js", "selftest/face_cases.js", "selftest/face.js", "selftest/face.html", "css/face.css")}
        with tempfile.TemporaryDirectory(prefix="gw face guard ") as d:
            web = Path(d) / "web"
            for sub in ("js", "selftest", "css"):
                (web / sub).mkdir(parents=True)
                for p in (WEB / sub).glob("face*"):
                    shutil.copy(p, web / sub / p.name)
            self.assertEqual(scan_tree(web)[0], [], "the copy of the real files is clean")
            target = web / "js" / "face.js"
            original = target.read_text(encoding="utf-8")
            lines = original.count("\n")
            for planted, rule in (("const d = ctx.getImageData(0, 0, 1, 1);", "pixel-readback"), ("localStorage.setItem('a', 1);", "storage"), ("fetch('api/rec/x/face');", "network"),
                                  ("box.innerHTML = label;", "html-sink"), ("const s = setInterval(poll, 250);", "set-interval"), ("const a = new Audio(url);", "media"),
                                  ("const c = canvas.getContext('2d');", "media"), ("const v = document.createElement('video');", "outside-element"), ("const T = 'the numbers are accurate';", "claim"),
                                  ("const T = 'the " + THE_WORD + " of the person';", "forbidden-word"), ("const u = URL.createObjectURL(blob);", "object-url"),
                                  ("const f = new FaceDetector();", "media"), ("const lib = 'mediapipe';", "third-party")):
                with self.subTest(rule):
                    target.write_text(original + planted + "\n", encoding="utf-8", newline="\n")
                    got = [(f.file, f.line, f.rule) for f in scan_tree(web)[0]]
                    self.assertIn(("face.js", lines + 1, rule), got)
            target.write_text(original.replace("onHide() { shown = false; stopPolling(); }", "onHide() { shown = false; }"), encoding="utf-8", newline="\n")
            self.assertIn("poll-not-cleared", [f.rule for f in scan_tree(web)[0]], "a tab whose onHide no longer stops the polling is found in the real file's own text")
            target.write_text(original, encoding="utf-8", newline="\n")
            cases = web / "selftest" / "face_cases.js"
            text = cases.read_text(encoding="utf-8")
            cases.write_text(text + "const k = Object.keys(localStorage);\nconst a = new Audio();\n", encoding="utf-8", newline="\n")
            got = [(f.file, f.line, f.rule) for f in scan_tree(web)[0]]
            self.assertIn(("face_cases.js", text.count("\n") + 1, "storage"), got)
            self.assertIn(("face_cases.js", text.count("\n") + 2, "media"), got)
            cases.write_text(text, encoding="utf-8", newline="\n")
            helper = web / "js" / "face_extra.js"
            helper.write_text("export const x = 1;\n", encoding="utf-8", newline="\n")
            self.assertIn("face_extra.js", scan_tree(web)[1]["tab"], "a new file of the tab (face*.js) is read by the guard as soon as it exists")
            helper.write_text("const a = new Audio();\n", encoding="utf-8", newline="\n")
            self.assertIn(("face_extra.js", "media"), [(f.file, f.rule) for f in scan_tree(web)[0]], "a new file of the tab is judged by the same rules")
        after = {rel: (WEB / rel).read_bytes() for rel in before}
        self.assertEqual(before, after)

    def test_the_wording_lint_finds_a_banned_word_in_a_copy_of_the_tab(self):
        real = (WEB / "js" / "face.js").read_text(encoding="utf-8")
        self.assertEqual(sentence_problems(tab_strings(real)), [])
        for planted in ('const T = { a: "The emotion of the person." };', 'const T = { a: "Who the person is: identity." };', 'const T = { a: "The mood of the person." };',
                        'const T = { a: "The nervous face." };', 'const T = { a: "A trustworthy face." };', 'const T = { a: "The truth about it." };'):
            with self.subTest(planted):
                self.assertTrue(sentence_problems(tab_strings(real + planted + "\n")), planted)

    def test_a_tokenizer_failure_is_a_failure_not_a_pass(self):
        with self.assertRaises(TokenizeError):
            scan_text("face_bad.js", "const s = `never closed;\n", "tab")


if __name__ == "__main__":
    unittest.main()
