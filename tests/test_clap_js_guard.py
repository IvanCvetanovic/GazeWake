"""Source guard for the front end of the clap search (plain Python; it reads the JavaScript as text and runs nothing).

The Clap tab reads the SOUND TRACK of a REAL recording, which can hold other people's voices. Promises follow, and this file keeps them where a person cannot see them:

  * THE TAB NEVER PLAYS THE SOUND. The browser decodes the frames OFFLINE (an OfflineAudioContext and decodeAudioData: no output device, no permission) and nothing is ever
    connected to a destination, started, played or recorded. So, in gazewake/web/js/clap_sync*.js, no live AudioContext (the name is only allowed behind the word "Offline"),
    no createBufferSource / createMediaElementSource / createOscillator / createMediaStream..., no ".destination", ".connect(", ".start(", ".play(", no new Audio, no
    getUserMedia, MediaRecorder or speech object. (The key S and the player's own sound belong to video.js, which this tab never touches.)
  * THE TAB NEVER STORES THE SOUND, OR ANYTHING. No localStorage, sessionStorage, IndexedDB, Cache API (caches), cookie, no prefs of the program, no Blob, object address, file
    picker or file reader: the decoded samples live in one variable until the loudness summary is made.
  * THE PICTURE IS NEVER READ. No getImageData, createImageBitmap, drawImage, toDataURL, toBlob, captureStream, ImageCapture, grabFrame, readPixels or VideoFrame.
  * NO OUTSIDE WORLD. No request of its own (fetch, XMLHttpRequest, sendBeacon, WebSocket, EventSource, new Image): the requests go through api.js. No address on the internet,
    nothing imported that is not a sibling file, and the guard reads only the files its globs name, so the tab may import nothing it does not read: another clap_sync*.js or
    one of the few program modules in PROGRAM_MAY_IMPORT (a helper under any other name is a finding "unscanned-import"). The sound arithmetic (clap_sync_dsp.js) imports nothing.
  * NO MARKUP FROM TEXT. The server's sentences and the typed time reach the page as text (textContent, a value), never as HTML: no innerHTML and friends, no eval.

The files of the SELF-TEST (gazewake/web/selftest/clap.js, clap_sync_cases.js, clap.html) run in the same page as the program and are only served to the developer, so the same
rules hold there, with exactly the exceptions they need: they may wrap prototypes to COUNT sound objects, media plays and storage writes (a wrapper is not a call), build the
viewer's own page from index.html and post their result (the same two fetches as the other self-tests), read the program's own source files from the same address
(fetch(new URL("../js/x.js", import.meta.url)), at most twice, in clap_sync_cases.js only: it is how a case reads the source it judges), and use the offline decoder.
tools/selftest_clap.py carries small pieces of JavaScript in strings; it gets the picture rule and the sound rules line by line.

How the scan works: the tokenizer of tests/test_aoi_js_guard.py (comments out; a second copy with the inside of strings, templates and regular expressions blanked, so that a word
in a message is not a use). A file it cannot read to its end is itself a failure. The guard must also bite: a planted file for each rule must be found at its line in a
temporary copy (the real folder is never changed), and files with the same words in comments, strings and allowed forms must pass.
Run:  python -I -B -X utf8 tests/test_clap_js_guard.py"""
import fnmatch
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_aoi_js_guard import (ADDRESS, CREATE_ELEMENT, FETCH_CALL, HTML_ASSIGN, HTML_SINKS, IMPORT_SPECIFIER, CONSTANT_TEXT, NETWORK, OUTSIDE_ELEMENT, PARSE_THE_PAGE,  # noqa: E402
                               PIXELS, SELFTEST_FETCH, Finding, TokenizeError, line_of, tokenize)

WEB = ROOT / "gazewake" / "web"
TOOLS = ROOT / "tools"

PROGRAM_GLOB = "clap_sync*.js"                      # gazewake/web/js: the tab and its sound arithmetic
SELFTEST_GLOBS = ("clap*.js",)                      # gazewake/web/selftest: clap.js, clap_sync_cases.js and any other file of the clap search
SELFTEST_PAGES = ("clap.html",)
CSS_GLOB = "clap_sync*.css"
DRIVERS = ("selftest_clap.py",)
PROGRAM_MAY_IMPORT = {"alignment.js"}               # the other modules of the program that the tab may import (the Alignment tab's limit and its way of writing a shift); every other import is a finding
MUST_SCAN_PROGRAM = {"clap_sync.js", "clap_sync_dsp.js"}
MUST_SCAN_SELFTEST = {"clap.js", "clap_sync_cases.js", "clap.html"}
SOURCE_READER = "clap_sync_cases.js"                # the one self-test file that reads the program's own source (two reads: the two scripts, then the style sheet; see below)
SOURCE_READS_ALLOWED = 2

# ---------------------------------------------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------------------------------------------
STORAGE = (r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase|caches|cookie|prefs|Blob|FileReader|showSaveFilePicker|showOpenFilePicker|createObjectURL|webkitRequestFileSystem)\b"
           r"|\bnavigator\s*\.\s*storage\b")
# Sound that is played, routed, recorded or spoken. "AudioContext" only counts when no letter comes before it ("OfflineAudioContext" and "BaseAudioContext" are not it), plus the
# prefixed name of the live one.
SOUND_OUT = (r"(?<![A-Za-z])AudioContext\b|\bwebkitAudioContext\b|\bcreate(?:BufferSource|MediaElementSource|MediaStream\w*|Oscillator|Gain|Analyser|ScriptProcessor|Panner|StereoPanner|Convolver)\b"
             r"|\.\s*destination\b|\.\s*connect\s*\(|\.\s*start\s*\(|\.\s*play\s*\(|\.\s*resume\s*\(|\bnew\s+Audio\s*\(|\bHTMLAudioElement\b|\bAudioWorklet\w*|\bAudioBufferSourceNode\b"
             r"|\bgetUserMedia\b|\bMediaRecorder\b|\bSpeechRecognition\b|\bwebkitSpeechRecognition\b|\bspeechSynthesis\b|\bSpeechSynthesisUtterance\b")
# In the self-test files only the CALLS and constructions are forbidden (wrapping a prototype to count calls names AudioBufferSourceNode and "start" without calling either).
SOUND_OUT_CALLS = (r"\bnew\s+(?:webkit)?AudioContext\b|\bcreate(?:BufferSource|MediaElementSource|MediaStream\w*|Oscillator|Gain|Analyser|ScriptProcessor|Panner|StereoPanner|Convolver)\b"
                   r"|\.\s*destination\b|\.\s*connect\s*\(|\.\s*start\s*\(|\.\s*play\s*\(|\.\s*resume\s*\(|\bnew\s+Audio\s*\(|\bgetUserMedia\b|\bMediaRecorder\b|\bSpeechRecognition\b|\bspeechSynthesis\b|\bcreateObjectURL\b")
SELFTEST_STORAGE = r"\b(?:localStorage|sessionStorage|indexedDB|openDatabase|caches|cookie|createObjectURL|showSaveFilePicker|FileReader)\b"
SOURCE_FETCH = re.compile(r"fetch\s*\(\s*new\s+URL\s*\(\s*(?:\"\.\./(?:js|css)/|`\.\./(?:js|css)/)")
EVAL = r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\b(?:setTimeout|setInterval)\s*\(\s*[\"'`]"

PROGRAM_RULES = [
    ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b")),
    ("storage", re.compile(STORAGE)),
    ("sound-out", re.compile(SOUND_OUT)),
    ("network", re.compile(rf"\b(?:{NETWORK})\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(rf"(?:\b|\.)(?:{HTML_SINKS})\b")),
    ("eval", re.compile(EVAL)),
]
SELFTEST_RULES = [
    ("pixel-readback", re.compile(rf"\b(?:{PIXELS})\b")),
    ("storage", re.compile(SELFTEST_STORAGE)),
    ("sound-out", re.compile(SOUND_OUT_CALLS)),
    ("network", re.compile(r"\b(?:XMLHttpRequest|sendBeacon|WebSocket|EventSource|importScripts)\b|\bnew\s+Image\s*\(")),
    ("html-sink", re.compile(r"\b(?:insertAdjacentHTML|createContextualFragment|srcdoc|setHTMLUnsafe)\b|\bdocument\s*\.\s*write(?:ln)?\b")),
    ("eval", re.compile(EVAL)),
]


def importable(spec: str, scope: str) -> bool:
    """May a file of this scope import `spec` (a relative specifier)? The guard reads only the files that its globs name, so a file that it does not read must not be reachable:
    the tab (and the sound arithmetic) may import a sibling clap_sync*.js (read by the guard) and the few program modules listed in PROGRAM_MAY_IMPORT; a self-test file may import
    a sibling clap*.js, or any module of the program (gazewake/web/js: those have tests of their own)."""
    if scope == "program":
        m = re.fullmatch(r"(?:\./|\.\./js/)([^/]+)", spec)
        return bool(m) and (fnmatch.fnmatchcase(m.group(1), PROGRAM_GLOB) or m.group(1) in PROGRAM_MAY_IMPORT)
    m = re.fullmatch(r"\./([^/]+)", spec)
    if m:
        return any(fnmatch.fnmatchcase(m.group(1), g) for g in SELFTEST_GLOBS)
    return re.fullmatch(r"\.\./js/[^/]+", spec) is not None


def scan_text(name: str, text: str, scope: str) -> list[Finding]:
    """The findings in one file. scope: "program" (gazewake/web/js/clap_sync*.js) or "selftest"."""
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
    else:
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
    if scope == "program":
        for m in re.finditer(r"\bimport\b", bare):                  # the sound arithmetic imports nothing at all
            if name == "clap_sync_dsp.js":
                add(m.start(), "imports-something")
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
    found.sort(key=lambda f: (f.line, f.rule))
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
    for g in SELFTEST_GLOBS:
        for path in sorted((web / "selftest").glob(g)):
            seen["selftest"].add(path.name)
            found += scan_text(path.name, path.read_text(encoding="utf-8"), "selftest")
    for g in SELFTEST_PAGES:
        for path in sorted((web / "selftest").glob(g)):
            seen["selftest"].add(path.name)
            found += scan_page(path.name, path.read_text(encoding="utf-8"))
    for path in sorted((web / "css").glob(CSS_GLOB)):
        found += scan_css(path.name, path.read_text(encoding="utf-8"))
    return found, seen


DRIVER_WORDS = [("pixel-readback", re.compile(rf"\b(?:{PIXELS}|getImageData)\b")), ("sound-out", re.compile(SOUND_OUT_CALLS)),
                ("storage", re.compile(SELFTEST_STORAGE))]


def scan_driver(name: str, text: str) -> list[Finding]:
    """The JavaScript that tools/selftest_clap.py has the page run is in its strings: the picture rule, the sound rules and the storage rule, line by line. Lines that are Python
    comments are not looked at. (The driver itself starts no sound, reads no pixel and writes no browser storage; it reads the page's COUNTERS, which are not these words.)"""
    found: list[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for rule, rx in DRIVER_WORDS:
            if rx.search(line):
                found.append(Finding(name, number, rule))
    return sorted(set(found), key=lambda f: (f.file, f.line, f.rule))


# ---------------------------------------------------------------------------------------------------------------------------------
# the tests
# ---------------------------------------------------------------------------------------------------------------------------------
class RealTree(unittest.TestCase):
    def test_the_files_of_the_clap_search_keep_the_promises(self):
        found, seen = scan_tree(WEB)
        self.assertEqual(found, [])
        self.assertTrue(MUST_SCAN_PROGRAM <= seen["program"], f"the guard did not find {sorted(MUST_SCAN_PROGRAM - seen['program'])}")
        self.assertTrue(MUST_SCAN_SELFTEST <= seen["selftest"], f"the guard did not find {sorted(MUST_SCAN_SELFTEST - seen['selftest'])}")

    def test_the_driver_holds_no_picture_sound_or_storage_word_in_its_javascript(self):
        for name in DRIVERS:
            with self.subTest(name):
                self.assertTrue((TOOLS / name).is_file(), "the guard did not find a driver (a file was renamed?): change DRIVERS")
                self.assertEqual(scan_driver(name, (TOOLS / name).read_text(encoding="utf-8")), [])

    def test_the_tokenizer_reads_every_real_file_to_its_end(self):
        for folder, glob in ((WEB / "js", PROGRAM_GLOB), (WEB / "selftest", "clap*.js")):
            self.assertTrue(list(folder.glob(glob)), f"no file for {glob}")
            for path in sorted(folder.glob(glob)):
                with self.subTest(path.name):
                    code, bare = tokenize(path.read_text(encoding="utf-8"))
                    self.assertEqual(code.count("\n"), bare.count("\n"))
                    self.assertEqual(len(code), len(bare))

    def test_the_decoder_of_the_tab_is_the_offline_one_and_the_sound_arithmetic_imports_nothing(self):
        tab = tokenize((WEB / "js" / "clap_sync.js").read_text(encoding="utf-8"))[1]
        self.assertRegex(tab, r"\bOfflineAudioContext\b")
        self.assertRegex(tab, r"\bdecodeAudioData\b")
        self.assertIsNone(re.search(r"\.\s*start\s*\(|\.\s*connect\s*\(|\.\s*destination\b", tab))
        dsp = tokenize((WEB / "js" / "clap_sync_dsp.js").read_text(encoding="utf-8"))[1]
        self.assertIsNone(re.search(r"\bimport\b", dsp))

    def test_the_source_reads_of_the_cases_are_the_two_that_are_listed(self):
        code = tokenize((WEB / "selftest" / SOURCE_READER).read_text(encoding="utf-8"))[0]
        self.assertEqual(len(SOURCE_FETCH.findall(code)), SOURCE_READS_ALLOWED,
                         "the cases read the program's source more (or less) often than the list says: look at the new line, then change SOURCE_READS_ALLOWED")

    def test_the_counters_of_the_page_wrap_prototypes_without_calling_them(self):
        """clap.js names the sound objects it COUNTS; the words are in strings and in assignments, never calls (the real scan above passes); the counters are there."""
        code = tokenize((WEB / "selftest" / "clap.js").read_text(encoding="utf-8"))[0]
        for word in ("liveContexts", "offlineContexts", "decodes", "sourceStarts", "mediaPlays", "storageKeys"):
            self.assertIn(word, code)


PLANTED = [
    # (scope, file name, text, [(line, rule), ...])
    # ---- the tab never plays the sound
    ("program", "clap_sync_p1.js", "const ctx = new AudioContext();\n", [(1, "sound-out")]),
    ("program", "clap_sync_p2.js", "const ctx = new webkitAudioContext();\n", [(1, "sound-out")]),
    ("program", "clap_sync_p3.js", "const s = ctx.createBufferSource();\ns.buffer = b;\n", [(1, "sound-out")]),
    ("program", "clap_sync_p4.js", "\nsource.connect(ctx.destination);\n", [(2, "sound-out")]),
    ("program", "clap_sync_p5.js", "source.start(0);\n", [(1, "sound-out")]),
    ("program", "clap_sync_p6.js", "video.play();\n", [(1, "sound-out")]),
    ("program", "clap_sync_p7.js", "const a = new Audio(url);\n", [(1, "sound-out")]),
    ("program", "clap_sync_p8.js", "const m = ctx.createMediaElementSource(video);\n", [(1, "sound-out")]),
    ("program", "clap_sync_p9.js", "const o = ctx.createOscillator();\n", [(1, "sound-out")]),
    ("program", "clap_sync_q1.js", "const s = await navigator.mediaDevices.getUserMedia({ audio: true });\n", [(1, "sound-out")]),
    ("program", "clap_sync_q2.js", "const r = new MediaRecorder(stream);\n", [(1, "sound-out")]),
    ("program", "clap_sync_q3.js", "speechSynthesis.speak(new SpeechSynthesisUtterance(text));\n", [(1, "sound-out")]),
    ("program", "clap_sync_q4.js", "await ctx.resume();\n", [(1, "sound-out")]),
    ("program", "clap_sync_q5.js", "const node = new AudioBufferSourceNode(ctx);\n", [(1, "sound-out")]),
    # ---- the tab stores nothing
    ("program", "clap_sync_r1.js", "localStorage.setItem('clap', data);\n", [(1, "storage")]),
    ("program", "clap_sync_r2.js", "sessionStorage.setItem('clap', data);\n", [(1, "storage")]),
    ("program", "clap_sync_r3.js", "const db = indexedDB.open('sound');\n", [(1, "storage")]),
    ("program", "clap_sync_r4.js", "const c = await caches.open('sound');\n", [(1, "storage")]),
    ("program", "clap_sync_r5.js", "document.cookie = 'a=1';\n", [(1, "storage")]),
    ("program", "clap_sync_r6.js", "prefs.set('clap', 1);\n", [(1, "storage")]),
    ("program", "clap_sync_r7.js", "const b = new Blob([bytes]);\nconst u = URL.createObjectURL(b);\n", [(1, "storage"), (2, "storage")]),
    ("program", "clap_sync_r8.js", "const h = await window.showSaveFilePicker();\n", [(1, "storage")]),
    # ---- the picture is never read
    ("program", "clap_sync_s1.js", "g.drawImage(video, 0, 0);\nconst d = g.getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback"), (2, "pixel-readback")]),
    ("program", "clap_sync_s2.js", "createImageBitmap(video).then(() => 0);\n", [(1, "pixel-readback")]),
    ("program", "clap_sync_s3.js", "const s = video.captureStream();\n", [(1, "pixel-readback")]),
    # ---- no outside world, no markup from text
    ("program", "clap_sync_t1.js", "const r = await fetch(url);\n", [(1, "network")]),
    ("program", "clap_sync_t2.js", "navigator.sendBeacon('x', data);\n", [(1, "network")]),
    ("program", "clap_sync_t3.js", "new Image().src = '/leak?' + t;\n", [(1, "network")]),
    ("program", "clap_sync_t4.js", "item.innerHTML = `<b>${reason}</b>`;\n", [(1, "html-sink")]),
    ("program", "clap_sync_t5.js", "item.innerHTML = '';\n", [(1, "html-sink")]),
    ("program", "clap_sync_t6.js", "eval(code);\n", [(1, "eval")]),
    ("program", "clap_sync_t7.js", "import { x } from 'https://cdn.example.com/x.js';\n", [(1, "outside-import"), (1, "outside-address")]),
    ("program", "clap_sync_t8.js", "const m = await import(name);\n", [(1, "outside-import")]),
    ("program", "clap_sync_t9.js", "const s = document.createElement('script');\n", [(1, "outside-element")]),
    ("program", "clap_sync_dsp.js", "import { SPEC } from './clap_sync_x.js';\n", [(1, "imports-something")]),
    # ---- what the guard does not read cannot be imported
    ("program", "clap_sync_t10.js", "import { x } from './clap_helper.js';\n", [(1, "unscanned-import")]),
    ("program", "clap_sync_t11.js", "import './clap_helper.js';\n", [(1, "unscanned-import")]),
    ("program", "clap_sync_t12.js", "const m = await import('./clap_helper.js');\n", [(1, "unscanned-import")]),
    ("program", "clap_sync_t13.js", "import { y } from './sub/clap_sync_y.js';\n", [(1, "unscanned-import")]),
    ("program", "clap_sync_t14.js", "import { z } from '../js/helpers.js';\n", [(1, "unscanned-import")]),
    ("program", "clap_sync_t15.js", "import { w } from '../selftest/clap_sync_cases.js';\n", [(1, "unscanned-import")]),
    ("selftest", "clap_v6.js", "import { h } from './helper.js';\n", [(1, "unscanned-import")]),
    ("selftest", "clap_v7.js", "import { h } from './sub/clap_h.js';\n", [(1, "unscanned-import")]),
    # ---- the self-test files
    ("selftest", "clap_u1.js", "const ctx = new AudioContext();\n", [(1, "sound-out")]),
    ("selftest", "clap_u2.js", "const s = ctx.createBufferSource();\n", [(1, "sound-out")]),
    ("selftest", "clap_u3.js", "node.connect(ctx.destination);\n", [(1, "sound-out")]),
    ("selftest", "clap_u4.js", "src.start();\n", [(1, "sound-out")]),
    ("selftest", "clap_u5.js", "await video.play();\n", [(1, "sound-out")]),
    ("selftest", "clap_u6.js", "localStorage.setItem('a', 'b');\n", [(1, "storage")]),
    ("selftest", "clap_u7.js", "const d = c.getContext('2d').getImageData(0, 0, 1, 1);\n", [(1, "pixel-readback")]),
    ("selftest", "clap_u8.js", "await fetch('https://example.com/');\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "clap_u9.js", "await fetch(`${api.base}api/rec/x/clap/setup`);\n", [(1, "network")]),            # only the page of the viewer and the result are fetched
    ("selftest", "clap_v1.js", "host.innerHTML = `<b>${label}</b>`;\n", [(1, "html-sink")]),
    ("selftest", "clap_v2.js", "const doc = new DOMParser().parseFromString(label, \"text/html\");\n", [(1, "html-sink")]),
    ("selftest", "clap_v3.js", "const t = await (await fetch(new URL(\"../js/other.js\", import.meta.url))).text();\n", [(1, "network")]),     # (a source read is only for the cases file)
    ("selftest", "clap_sync_cases.js", "a = await fetch(new URL(\"../js/a.js\", import.meta.url));\nb = await fetch(new URL(\"../js/b.js\", import.meta.url));\n"
     "c = await fetch(new URL(\"../css/c.css\", import.meta.url));\n", [(3, "network")]),                                                           # a third read where two are listed
    ("selftest", "clap_v4.js", "await fetch(new URL(\"https://example.com/x.js\", import.meta.url));\n", [(1, "network"), (1, "outside-address")]),
    ("selftest", "clap_v5.js", "const ws = new WebSocket('ws://x');\n", [(1, "network"), (1, "outside-address")]),
]

CLEAN = [
    # (scope, file name, text): the same words where they are no use, and the offline decoder
    ("program", "clap_sync_c1.js", "// never new AudioContext(), createBufferSource, source.connect(ctx.destination), source.start(), video.play()\n/* nor localStorage.setItem, caches.open,\n   nor fetch(url), nor item.innerHTML = label; */\nconst x = 1;\n"),
    ("program", "clap_sync_c2.js", "const note = \"no AudioContext, no localStorage, no getImageData and no innerHTML in this file; call .start() and .play() never\";\nel.textContent = note;\n"),
    ("program", "clap_sync_c3.js", "const re = /localStorage|new AudioContext|\\.destination/;\nconst n = a / b / c;\nel.textContent = `${re.source} ${n}`;\n"),
    ("program", "clap_sync_c4.js", "const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;\nconst context = new Offline(1, 1, rate);\nconst buffer = await context.decodeAudioData(bytes);\n"
     "const channel = buffer.getChannelData(0);\n"),
    ("program", "clap_sync_c5.js", "import { MAX_SHIFT } from \"./alignment.js\";\nimport * as D from '../js/clap_sync_dsp.js';\nconst u = new URL(\"../css/clap_sync.css\", import.meta.url).href;\n"
     "const link = document.createElement(\"link\");\nlink.href = u;\nconst b = document.createElement('button');\nb.textContent = reason;\n"),
    ("program", "clap_sync_c8.js", "import { a } from \"./clap_sync_dsp.js\";\nimport { b } from './clap_sync_other.js';\nimport { MAX_SHIFT } from \"../js/alignment.js\";\nconst m = await import(\"./clap_sync_dsp.js\");\n"),
    ("selftest", "clap_w5.js", "import * as api from \"../js/api.js\";\nimport { cases } from \"./clap_sync_cases.js\";\nconst { mount } = await import(\"../js/clap_sync.js\");\n"),
    ("program", "clap_sync_c6.js", "const base = ctx.baseLatency;\nconst timer = setTimeout(() => 0, 5);\nconst started = startButton;\nconst restart = start_over;\nel.append(startButton);\n"),
    ("program", "clap_sync_c7.js", "const text = server.reason.trim();\nstatus.textContent = text;\nawait navigator.clipboard.writeText(number);\n"),
    ("selftest", "clap_w1.js", "const watch = { sourceStarts: 0 };\nconst real = AudioBufferSourceNode.prototype.start;\nAudioBufferSourceNode.prototype.start = function (...a) { watch.sourceStarts += 1; return real.apply(this, a); };\n"
     "HTMLMediaElement.prototype.play = function (...a) { return realPlay.apply(this, a); };\nStorage.prototype.setItem = function (k, v) { return realSet.call(this, k, v); };\n"),
    ("selftest", "clap_w2.js", "window[name] = new Proxy(Real, { construct(target, args, newTarget) { return Reflect.construct(target, args, newTarget); } });\nconst Offline = window.OfflineAudioContext;\n"
     "const ctx = new Offline(1, 1, 22050);\nconst b = await ctx.decodeAudioData(bytes);\nwrap('AudioContext');\n"),
    ("selftest", "clap_w3.js", "const html = await (await fetch(api.base)).text();\nawait fetch(`${api.base}api/selftest`, { method: \"POST\" });\nconst doc = new DOMParser().parseFromString(html, \"text/html\");\n"
     "box.innerHTML = '<b>fixed</b>';\nconst realFetch = window.fetch;\nwindow.fetch = async () => new Response('{}');\nwindow.fetch = realFetch;\n"),
    ("selftest", "clap_sync_cases.js", "a = await (await fetch(new URL(`../js/${n}`, import.meta.url))).text();\nc = await (await fetch(new URL(\"../css/clap_sync.css\", import.meta.url))).text();\n"
     "const banned = [['sound', /new\\s+(?:Audio|AudioContext)\\b|createBufferSource|\\.destination\\b|\\.play\\(/], ['storage', /localStorage|sessionStorage|indexedDB/]];\n"),
    ("selftest", "clap_w4.js", "import * as api from \"../js/api.js\";\nconst { cases } = await import(\"./clap_sync_cases.js\");\n// await fetch('https://example.com/') and new AudioContext() are only said here\n"),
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

    def test_the_offline_decoder_passes_and_the_live_one_does_not(self):
        """The name AudioContext is a use only when no letter comes before it: OfflineAudioContext (and webkitOfflineAudioContext) pass, AudioContext and webkitAudioContext do not."""
        ok = "const A = window.OfflineAudioContext || window.webkitOfflineAudioContext;\nconst c = new A(1, 1, 22050);\nawait c.decodeAudioData(bytes);\n"
        self.assertEqual(self.plant({("program", "clap_sync_x1.js"): ok})[0], [])
        for bad in ("const c = new AudioContext();\n", "const c = new webkitAudioContext();\n", "const A = window.AudioContext;\n", "const A = window.webkitAudioContext;\n",
                    "const A = window.AudioContext || window.OfflineAudioContext;\n"):
            with self.subTest(bad.strip()):
                found = self.plant({("program", "clap_sync_x2.js"): bad})[0]
                self.assertEqual([f.rule for f in found], ["sound-out"])

    def test_the_findings_of_several_files_are_all_reported_with_their_own_file(self):
        found, seen = self.plant({("program", "clap_sync_a.js"): "ok();\nsource.start();\n", ("program", "clap_sync_b.js"): "fetch(u);\n", ("selftest", "clap.js"): "localStorage.clear();\n",
                                  ("program", "other.js"): "source.start();\n"})
        self.assertEqual(found, [Finding("clap_sync_a.js", 2, "sound-out"), Finding("clap_sync_b.js", 1, "network"), Finding("clap.js", 1, "storage")])        # (the tab's files first, then the self-test's)
        self.assertEqual(seen["program"], {"clap_sync_a.js", "clap_sync_b.js"})                  # (other.js is not a clap file)

    def test_a_file_the_tokenizer_cannot_finish_is_an_error_not_a_pass(self):
        for text in ("const s = 'unclosed;\nsource.start();\n", "const t = `open template\n", "/* open comment\n", "const r = /open;\n"):
            with self.subTest(text[:20]):
                with self.assertRaises(TokenizeError):
                    self.plant({("program", "clap_sync_y.js"): text})

    def test_the_driver_scan_finds_planted_words_and_passes_the_allowed_forms(self):
        planted = [
            ("selftest_clap.py", "x = 1\nJ = \"new AudioContext()\"\n", [(2, "sound-out")]),
            ("selftest_clap.py", "J = \"src.connect(ctx.destination)\"\n", [(1, "sound-out")]),
            ("selftest_clap.py", "J = \"c.getContext('2d').getImageData(0, 0, 1, 1)\"\n", [(1, "pixel-readback")]),
            ("selftest_clap.py", "J = \"localStorage.getItem('a')\"\n", [(1, "storage")]),
            ("selftest_clap.py", "J = \"video.captureStream()\"\n", [(1, "pixel-readback")]),
        ]
        for name, text, want in planted:
            with self.subTest(text.strip().splitlines()[-1][:50]):
                self.assertEqual(sorted((f.line, f.rule) for f in scan_driver(name, text)), sorted(want))
        for text in ("# new AudioContext() and getImageData are only mentioned in this comment\nx = 1\n", "J = \"window.__audioWatch.liveContexts\"\nK = \"OfflineAudioContext\"\n"):
            with self.subTest("allowed"):
                self.assertEqual(scan_driver("selftest_clap.py", text), [])

    def test_a_planted_page_and_style_sheet_are_found(self):
        page = "<!doctype html>\n<!-- <script src=\"https://old.example\"></script> only a comment -->\n<script type=\"module\" src=\"clap.js\"></script>\n<script src=\"https://cdn.example.com/lib.js\"></script>\n<audio src=\"x.aac\"></audio>\n<script>alert(1)</script>\n"
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("clap.html", page)), sorted([(4, "outside-import"), (4, "outside-address"), (5, "outside-element"), (6, "outside-import")]))
        self.assertEqual(scan_page("clap.html", "<link rel=\"stylesheet\" href=\"../css/app.css\">\n<script type=\"module\" src=\"clap.js\"></script>\n"), [])
        self.assertEqual(sorted((f.line, f.rule) for f in scan_page("clap.html", "<div style=\"color: red\" onclick=\"go()\"></div>\n<style>a { }</style>\n")), [(1, "inline-code"), (1, "inline-code"), (2, "inline-code")])
        self.assertEqual([(f.line, f.rule) for f in scan_css("clap_sync.css", ".a { color: red; }\n@import url(\"https://fonts.example.com/f.css\");\n.b { background: url(x.png); }\n")],
                         [(2, "outside-address"), (2, "outside-address"), (2, "outside-address"), (3, "outside-address")])


class Tokenizer(unittest.TestCase):
    def test_comments_strings_and_regular_expressions_are_blanked(self):
        code, bare = tokenize("a = 'x // y'; // c\nb = /new AudioContext/.test(s); /* c\nd */ e = `t ${f('}')} u`;\n")
        self.assertEqual(code.count("\n"), bare.count("\n"))
        self.assertNotIn("AudioContext", bare)
        self.assertNotIn("// c", code)


if __name__ == "__main__":
    unittest.main(verbosity=2)
