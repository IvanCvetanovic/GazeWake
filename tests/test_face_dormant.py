"""Dormancy of the face add-on ("face", planned release 0.13.0): an OPTIONAL feature that is off until the owner switches it on (GAZEWAKE_FEATURES, or features.txt in GazeWake's own folder: ONE
switch for all four optional features). Exit criteria (4) and (7) of the phase, in fresh `python -I` processes: when it is off there is no route, no feature name, no console line, no module of
the add-on imported, no thread, no exit hook, no socket, no folder listing (an audit hook sees every os.scandir, os.listdir and open), no file or folder made, and the page files of its tab
answer 404 in any spelling; when it is on (by the variable, by features.txt in any of its spellings, by both) it registers itself quietly and STILL makes nothing, starts nothing and reads
nothing until a request asks for the status of a recording; the program that would read a recording (gazewake/face_engine.py) is not even imported then. A malformed, unreadable or oversized
switch leaves it off, quietly. The answers of EVERY route that existed before are the same bytes with the add-on on as with it off, apart from the one name in the list `features`, although a
folder called face_camera with a table in it lies next to a recording.

EVERYTHING HERE IS MADE UP. The recordings are written by tests/synthetic.py and the table by tests/face_oracle.py (through tests/face_io_world.py): no real recording, no face, no engine.
HOW THE COMPARISON IS BUILT: it reuses the probe of tests/test_dormant_phase4.py (see tests/test_voice_dormant.py, whose method this follows): a fresh process asks a real server about 100 requests
and writes the answers to a file; the parent compares the files. The only difference between the two worlds is a file `features.txt` that names `face`. THE SESSION REFACTOR (add_tracks and
remove_tracks of gazewake/session.py) is judged by the same comparison against the program as it was before it (a one-off run against `git archive` of the program as it was before that refactor (that commit is not in the history of this repository) with the probe's --root,
described in the report of the phase: it is not a test, because the program as it was then is not in this repository, so nothing here can repeat it).

THE CHECKS CAN FAIL. Every judgement goes through a judge function; the tests assert that they find nothing in the real tree AND that they find the right thing in copies of the package with one
deliberate fault each (a printed line at import, a line on the console, a folder made, a folder listed or a file read at import, a thread, a socket, an exit hook, a leaked name, the runner imported
by importing the module, a module that is imported although the switch is off, a changed answer of a built-in route, an extra route, a page file that is served while the add-on is off). The
text of every fault must occur once in the file it changes (counted before the copy is used: a stale anchor is an error, never a fault that was found).
Run:  python -I -B -X utf8 tests/test_face_dormant.py
"""
import base64
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import face_io_world as FW  # noqa: E402
import test_dormant_phase4 as P4  # noqa: E402  (its probe is what runs in the child; its world builder and tree() are used here)
from gazewake import features  # noqa: E402

PROBE = Path(P4.__file__).resolve()
UTF8_BOM = b"\xef\xbb\xbf"
RID = r"api/rec/(?P<rid>[0-9a-f]{16})"
FACE_PATTERNS = sorted([RID + "/face", RID + "/face/progress", RID + "/face/confirm", RID + "/face/revoke", RID + "/face/start", RID + "/face/cancel", RID + "/face/attach",
                        RID + "/face/forget", RID + r"/export/face\.csv"])
SAMPLE = "api/rec/0123456789abcdef"
# every route of the add-on as an address and what routes.methods_for says for it
FACE_PATHS = {SAMPLE + "/face": ("GET", "HEAD"), SAMPLE + "/face/progress": ("GET", "HEAD"), SAMPLE + "/export/face.csv": ("GET", "HEAD"),
              **{SAMPLE + "/face/" + w: ("POST",) for w in ("confirm", "revoke", "start", "cancel", "attach", "forget")}}
# the modules that importing the add-on brings in; the program that reads a recording (face_engine: subprocess, ctypes) is imported only when one is started
MODULES = ["gazewake.api_face", "gazewake.face", "gazewake.face_io"]
RUNNER = "gazewake.face_engine"
FOLDERS = ("face_camera", "face_engines", "face_tmp")
# the routes of the second halves of Phase 4 that the probe does not ask when the tree is run as shipped (they exist with the switch off as well)
UNASKED = sorted([r"api/rec/(?P<rid>[0-9a-f]{16})/aoi/imported", r"api/rec/(?P<rid>[0-9a-f]{16})/clap/match", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/candidates",
                  r"api/rec/(?P<rid>[0-9a-f]{16})/physio/eda", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/ibi"])
NOTHING_YET = {"confirm": 0, "verdict": 0, "authorize": 0, "start": 0, "verify": 0, "end": 0, "revoke": 0, "void": 0, "refused": 0}


def utf16(text: str, order: str = "le", bom: bool = True) -> bytes:
    mark = {"le": b"\xff\xfe", "be": b"\xfe\xff"}[order] if bom else b""
    return mark + text.encode("utf-16-" + order)


def clean_environment(extra=None) -> dict:
    """The environment of a child: nothing of GazeWake's own that the developer set (the switch, the home folder, the debug and test hooks)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_") and k not in ("LOCALAPPDATA",)}
    env.update(extra or {})
    return env


def tree(folder: Path) -> list:
    """Every file and folder below `folder` with size and time stamp: a creation, a change or a deletion shows up as a difference."""
    out = []
    for p in sorted(folder.rglob("*")):
        st = p.stat()
        out.append((p.relative_to(folder).as_posix(), st.st_size if p.is_file() else -1, st.st_mtime_ns))
    return out


def count_once(text: str, needle: str, label: str) -> None:
    """A fault is cut into a copy only where its text occurs exactly once: a stale anchor must fail the test, not count as a fault that was found."""
    assert text.count(needle) == 1, f"the fault for {label} does not fit any more (the text must occur once, found {text.count(needle)}): {needle[:80]!r}"


# =====================================================================================================================
# A. fresh processes that start like the program: which names, which routes, which modules, what was printed, what was made
# =====================================================================================================================
CHILD = r'''
import atexit, builtins, json, os, sys, threading
events = []                                    # what the interpreter itself reports (an audit hook): sockets, files opened for writing, folders listed, a face file or a folder of the add-on touched, processes
OWN_FILES = ("api_face.py", "face.py", "face_io.py", "face_engine.py")
FOLDERS = ("face_camera", "face_engines", "face_tmp")


def from_own_code():
    """True when the nearest frame of the add-on's code is found before any frame of the import system (the import system lists the folders of packages by itself: that is not the add-on)."""
    f = sys._getframe(2)
    while f is not None:
        name = f.f_code.co_filename
        if os.path.basename(name) in OWN_FILES:
            return True
        if name.startswith("<frozen importlib"):
            return False
        f = f.f_back
    return False


real_thread_start = threading.Thread.start


def counting_start(self, *args, **kwargs):
    if from_own_code():
        events.append("thread started by the add-on")
    return real_thread_start(self, *args, **kwargs)


threading.Thread.start = counting_start         # (3.11 reports no audit event when a thread starts, 3.14 does: this is the same on both)


def of_the_add_on(low):
    return any(("/" + name + "/") in low + "/" for name in FOLDERS)


def hook(name, args):
    if name in ("socket.__new__", "socket.bind", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "subprocess.Popen", "os.mkdir", "os.rename", "os.remove", "os.rmdir",
                "shutil.rmtree", "os.startfile"):
        events.append(name)
    elif name in ("os.listdir", "os.scandir"):
        if from_own_code():
            events.append("folder listed by the add-on")
        try:
            where = os.fsdecode(args[0]).lower().replace("\\", "/").rstrip("/")
        except (TypeError, ValueError, IndexError):
            return
        if where.rsplit("/", 1)[-1] in FOLDERS:                                   # (the import system lists many folders: only the add-on's own are its concern)
            events.append("list face")
    elif name == "open":
        try:
            path = os.fsdecode(args[0])
        except (TypeError, ValueError):
            return
        mode = str(args[1])
        low = path.lower().replace("\\", "/")
        if of_the_add_on(low):
            events.append("open face " + mode)
        elif any(c in mode for c in "wax+") and not path.endswith(".pyc"):
            events.append("open for writing")


sys.addaudithook(hook)
network = []                                   # every path on a network that open(), os.stat() or os.lstat() were given (they are refused, never tried)


def spy(real):
    def wrapper(path, *args, **kwargs):
        try:
            text = os.fsdecode(os.fspath(path))
        except (TypeError, ValueError):
            text = ""
        if text.startswith(("\\\\", "//")):
            network.append(text)
            raise OSError("the test refuses to contact a network path")
        return real(path, *args, **kwargs)
    return wrapper


builtins.open, os.stat, os.lstat = spy(builtins.open), spy(os.stat), spy(os.lstat)
sys.path.insert(0, sys.argv[1])
paths = json.loads(sys.argv[2])
touch = sys.argv[3] == "touch"
atexit_before = atexit._ncallbacks()
from gazewake import features, routes, server


def ours():
    return sorted(m for m in sys.modules if m.startswith("gazewake.face") or m == "gazewake.api_face")


report = {"enabled": features.enabled("face"), "features": sorted(routes.FEATURES), "methods": {p: list(routes.methods_for(p)) for p in paths},
          "modules": ours(), "network": network, "patterns": sorted(r.regex.pattern for r in routes._ROUTES if "/face" in r.regex.pattern)}
report["threads_at_import"] = sorted(t.name for t in threading.enumerate() if t.name != "MainThread")
report["events_at_import"] = list(events)
report["atexit_at_import"] = atexit._ncallbacks() - atexit_before
if touch and "gazewake.api_face" in sys.modules:                                 # the first request: the service is made (the gate, the index of the scene videos, the place for a job), nothing else
    from gazewake import api_face
    svc = api_face.current()
    report["touch"] = {"threads": sorted(t.name for t in threading.enumerate() if t.name != "MainThread"), "events": events[len(report["events_at_import"]):],
                       "atexit": atexit._ncallbacks() - atexit_before, "confirmations": svc.gate.counts(), "modules": ours(), "job": svc.jobs.current() is None}
print(json.dumps(report))
'''


def judge_child(result, *, on: bool, base_features=None) -> list[str]:
    """What is wrong with a child's report (an empty list: nothing). `result` = (report, stderr, stdout, changed-something-on-disk)."""
    report, err, out, changed = result
    problems = []
    if err or out:
        problems.append(f"the program printed something: {(err + out)[:120]!r}")
    if changed:
        problems.append("the program created or changed something on disk")
    if report["network"]:
        problems.append("a path on a network was handed to the file system")
    if report["threads_at_import"]:
        problems.append(f"a thread exists after the import: {report['threads_at_import']}")
    if report["events_at_import"]:
        problems.append(f"the interpreter reported at import: {report['events_at_import']}")
    if report["atexit_at_import"]:
        problems.append("an exit hook was registered at import")
    if on:
        if not report["enabled"]:
            problems.append("the switch says off")
        if "face" not in report["features"]:
            problems.append("the feature name is not registered")
        elif base_features is not None and (set(report["features"]) - set(base_features) - {"face"}) - set(features.OPTIONAL_FEATURES):
            problems.append(f"the feature names differ by more than 'face' (and another optional feature that was switched on as well): {sorted(set(report['features']) ^ set(base_features))}")
        if set(MODULES) - set(report["modules"]):
            problems.append(f"the modules that were imported are {report['modules']}, not {MODULES}")
        if RUNNER in report["modules"]:
            problems.append("the program that reads a recording (face_engine: subprocess, ctypes) was imported with the module, long before a program is started")
        if report["patterns"] != FACE_PATTERNS:
            problems.append(f"the routes are {report['patterns']}")
        if {p: tuple(m) for p, m in report["methods"].items()} != FACE_PATHS:
            problems.append("the methods of the routes are not the expected ones")
    else:
        if report["enabled"]:
            problems.append("the switch says on")
        if "face" in report["features"]:
            problems.append("the feature name is registered although the switch is off: the tab would show")
        if report["modules"]:
            problems.append(f"a module of the feature was imported although the switch is off: {report['modules']}")
        if report["patterns"] or any(report["methods"].values()):
            problems.append("a route of the feature exists although the switch is off")
    return problems


def spawn(base: Path, env_changes=None, root=ROOT, touch=False):
    """Runs CHILD in a fresh `python -I` process in an empty folder below `base` (TEMP points into the scratch tree). Returns (what the child reported, its stderr, its stdout apart from the
    report, whether it changed anything on disk below `base`)."""
    cwd, temp = base / "cwd", base / "temp"
    cwd.mkdir(exist_ok=True)
    temp.mkdir(exist_ok=True)
    env = clean_environment({"TEMP": str(temp), "TMP": str(temp), **(env_changes or {})})
    before = tree(base)
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(root), json.dumps(sorted(FACE_PATHS)), "touch" if touch else ""], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=180)
    if r.returncode != 0:
        raise AssertionError(f"the child ended with code {r.returncode}: {r.stderr[-600:]}")
    lines = r.stdout.strip().splitlines()
    return json.loads(lines[-1]), r.stderr, chr(10).join(lines[:-1]), tree(base) != before


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_face_dormant_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"


class Children(Scratch):
    def run_child(self, env_changes=None, root=ROOT, touch=False):
        return spawn(self.base, env_changes, root, touch)

    def with_file(self, data):
        self.home.mkdir(exist_ok=True)
        (self.home / "features.txt").write_bytes(data)
        return {"GAZEWAKE_HOME": str(self.home)}

    def assert_off(self, result):
        self.assertEqual(judge_child(result, on=False), [])

    def assert_on(self, result, base=None):
        self.assertEqual(judge_child(result, on=True, base_features=base), [])

    def off_features(self):
        return self.run_child()[0]["features"]

    # ---- off
    def test_nothing_set_anywhere_is_quiet_and_off_and_makes_nothing(self):
        self.assert_off(self.run_child())
        self.home.mkdir()
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))                            # a folder without a file
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.base / "never_made")}))              # a folder that does not exist: still not made
        self.assertFalse((self.base / "never_made").exists())
        self.assertEqual(list(self.home.iterdir()), [])

    def test_the_other_optional_features_and_look_alike_words_do_not_switch_it_on(self):
        for label, env, data in (("the variable names the others", {"GAZEWAKE_FEATURES": "stimulus, voice, live"}, None), ("the file names the others", None, b"stimulus\nvoice\nlive\n"),
                                 ("a comment", None, b"# face\n"), ("longer and shorter words", None, b"faces face2 xface face_x face-x fac face-tracking facecam\n"),
                                 ("a built-in name", None, b"aoi\nstats\nsurvey\nclap_sync\n"), ("a value after a sign", {"GAZEWAKE_FEATURES": "face=1 face:on"}, None),
                                 ("the folder's name", {"GAZEWAKE_FEATURES": "face_camera face_engines"}, None)):
            with self.subTest(label):
                self.assert_off(self.run_child(env if env is not None else self.with_file(data)))

    def test_a_missing_localappdata_and_a_network_folder_are_quiet_and_off(self):
        self.assert_off(self.run_child({"LOCALAPPDATA": ""}))
        for odd in ("\\\\gazewake-test.invalid\\share\\home", "//gazewake-test.invalid/share/home"):
            self.assert_off(self.run_child({"GAZEWAKE_HOME": odd}))

    def test_a_damaged_odd_or_misplaced_file_is_quiet_and_off(self):
        for label, data in {"random bytes": bytes(range(256)), "not UTF-8": b"face\n\x80\x81\n", "UTF-16 cut in the middle": utf16("face")[:-1], "NUL bytes": b"face\x00\x00\x00",
                            "too large": b"face " * 5000, "empty": b"", "a lonely BOM": UTF8_BOM, "ANSI with an accented letter": "# Notiz \xe4\nface\n".encode("latin-1")}.items():
            with self.subTest(label):
                self.assert_off(self.run_child(self.with_file(data)))
        (self.home / "features.txt").unlink()
        (self.home / "features.txt").mkdir()                                                          # a folder where the file should be
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))

    # ---- on
    def test_the_environment_variable_switches_it_on_quietly_in_any_spelling(self):
        base = self.off_features()
        for text in ("face", "Face", " FACE ", "stimulus;face", "voice,face,live", "face # not stimulus\n", "FACE\tlive"):
            with self.subTest(text):
                self.assert_on(self.run_child({"GAZEWAKE_FEATURES": text}), base)

    def test_the_same_file_in_every_spelling_switches_it_on_quietly(self):
        base = self.off_features()
        text = "# the owner's switch\r\nFace\r\n  STIMULUS  # comment\r\n"
        for label, data in {"plain": text.encode(), "utf-8 BOM": UTF8_BOM + text.encode(), "utf-16 LE BOM": utf16(text), "utf-16 BE BOM": utf16(text, "be"),
                            "utf-16 without BOM": utf16(text, "le", False)}.items():
            with self.subTest(label):
                self.assert_on(self.run_child(self.with_file(data)), base)

    def test_the_file_in_the_default_place_under_localappdata_and_both_switches_together(self):
        base = self.off_features()
        local = self.base / "local"
        (local / "GazeWake").mkdir(parents=True)
        (local / "GazeWake" / "features.txt").write_bytes(UTF8_BOM + b"face")
        self.assert_on(self.run_child({"LOCALAPPDATA": str(local)}), base)
        self.assert_on(self.run_child({**self.with_file(b"face"), "GAZEWAKE_FEATURES": "face"}), base)
        self.assert_on(self.run_child({**self.with_file(b"stimulus"), "GAZEWAKE_FEATURES": "face"}), base)       # one of the two places is enough
        self.assert_on(self.run_child({**self.with_file(b"face"), "GAZEWAKE_FEATURES": "stimulus"}), base)
        self.assertEqual(sorted(p.name for p in (local / "GazeWake").iterdir()), ["features.txt"])

    def test_on_with_a_home_folder_that_does_not_exist_makes_no_folder(self):
        never = self.base / "never_made"
        self.assert_on(self.run_child({"GAZEWAKE_HOME": str(never), "GAZEWAKE_FEATURES": "face"}), self.off_features())
        self.assert_on(self.run_child({"GAZEWAKE_HOME": str(never), "GAZEWAKE_FEATURES": "face"}, touch=True))
        self.assertFalse(never.exists())

    def test_every_on_case_has_a_matching_off_case(self):
        """The on checks above would pass for a reader that never looked at the file; these two differ in the file only."""
        on = self.run_child(self.with_file(b"face"))
        off = self.run_child(self.with_file(b"# face is only a comment here\n"))
        self.assertEqual(sorted(set(on[0]["features"]) - set(off[0]["features"])), ["face"])
        self.assertEqual(sorted(set(off[0]["features"]) - set(on[0]["features"])), [])
        self.assertEqual([m for m in on[0]["modules"] if m not in off[0]["modules"]], on[0]["modules"])

    # ---- on, and not yet asked
    def test_the_first_request_makes_the_service_and_nothing_else(self):
        env = self.with_file(b"face")
        asked = self.run_child({**env, "GAZEWAKE_FEATURES": "face"}, touch=True)
        self.assertEqual(judge_child(asked, on=True), [])
        t = asked[0]["touch"]
        self.assertEqual((t["threads"], t["events"], t["atexit"]), ([], [], 0), "the gate and the place for a job are made on the first request: no thread, no file, no folder, no exit hook")
        self.assertEqual(t["confirmations"], NOTHING_YET)
        self.assertEqual((t["job"], RUNNER in t["modules"]), (True, False), "no job exists and the runner is not imported before a program is started")
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["features.txt"])

    # ---- a module that cannot be loaded
    def test_a_face_module_that_cannot_be_imported_costs_one_plain_line_and_takes_its_routes_with_it(self):
        root = self.base / "root"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        path = root / "gazewake" / "api_face.py"
        path.write_text(path.read_text(encoding="utf-8") + "\nraise ValueError('details that must not reach the console: C:/some/folder')\n", encoding="utf-8", newline="")
        report, err, out, changed = self.run_child({"GAZEWAKE_FEATURES": "face"}, root=root)
        self.assertEqual(err, "GazeWake: the feature 'api_face' could not be loaded (ValueError); the rest works.\n")
        self.assertEqual((out, changed), ("", False))
        self.assertNotIn("face", report["features"], "a name that stayed behind would keep the tab of a feature whose routes answer 404")
        self.assertEqual(report["patterns"], [])
        self.assertEqual(report["methods"], {p: [] for p in FACE_PATHS})
        self.assertIn("metrics", report["features"])                                                   # the rest works


# =====================================================================================================================
# B. a server with a folder called face_camera and a table next to a recording: what is listed and read, and when
# =====================================================================================================================
SERVER_CHILD = r'''
import http.client, json, os, sys, threading
events = []
FOLDERS = ("face_camera", "face_engines", "face_tmp")


def hook(name, args):
    if name in ("os.listdir", "os.scandir"):
        try:
            where = os.fsdecode(args[0]).lower().replace("\\", "/").rstrip("/")
        except (TypeError, ValueError, IndexError):
            return
        if where.rsplit("/", 1)[-1] in FOLDERS:
            events.append("list " + where.rsplit("/", 1)[-1])
    elif name == "open":
        try:
            path = os.fsdecode(args[0])
        except (TypeError, ValueError):
            return
        low = path.lower().replace("\\", "/")
        if "/face_camera/" in low or low.endswith("/face_camera") or "/face_engines" in low:
            events.append("open " + os.path.basename(low) + " " + str(args[1]))


sys.addaudithook(hook)
sys.path.insert(0, sys.argv[1])
os.environ["GAZEWAKE_HOME"] = sys.argv[3]
from gazewake import library, routes, server
entries = [library.make_entry(sys.argv[2], label="Recording 1")]                  # (no scan: a scan walks into every folder, also this one)
srv = server.GazeWakeServer(entries, annotations_dir=os.path.join(sys.argv[3], "notes"))
srv.start_in_thread()
port, token, rid = srv.server_address[1], srv.token, entries[0].rid


def call(method, rel, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    headers = {"Host": f"127.0.0.1:{port}"}
    if body is not None:
        headers.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
    c.request(method, f"/t/{token}/{rel}", body=body, headers=headers)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, len(data)


before = len(events)
ordinary = {rel: call("GET", f"api/rec/{rid}/{rel}")[0] for rel in ("session", "world", "tracks", "lanes", "route", "meta", "annotations", "metrics", "alignment", "aoi", "stats", "export/table.csv")}
ordinary["library"] = call("GET", "api/library")[0]
after_ordinary = list(events[before:])
asked, seen = {}, {}
for label, method, rel, body in (("status", "GET", f"api/rec/{rid}/face", None), ("progress", "GET", f"api/rec/{rid}/face/progress", None),
                                 ("csv", "GET", f"api/rec/{rid}/export/face.csv", None), ("start", "POST", f"api/rec/{rid}/face/start", "{}"),
                                 ("cancel", "POST", f"api/rec/{rid}/face/cancel", "{}"), ("attach", "POST", f"api/rec/{rid}/face/attach", "{}"),
                                 ("revoke", "POST", f"api/rec/{rid}/face/revoke", "{}"), ("forget", "POST", f"api/rec/{rid}/face/forget", "{}")):
    mark = len(events)
    asked[label] = call(method, rel, body)[0]
    seen[label] = list(events[mark:])
print(json.dumps({"ordinary": ordinary, "events_ordinary": after_ordinary, "asked": asked, "events": seen, "features": sorted(routes.FEATURES),
                  "threads": sorted(t.name for t in threading.enumerate() if "face" in t.name), "modules": sorted(m for m in sys.modules if m.startswith("gazewake.face"))}))
srv.shutdown()
srv.server_close()
'''


class Listing(Scratch):
    """With the add-on off the folder called face_camera is never listed and its file never opened, not even for the requests that name it (they are 404); with it on, only the requests that look
    at the folder list it (once each) and open the file (for reading only), and the runner is still not imported."""

    def ask(self, feature: str | None, root=ROOT) -> dict:
        world = FW.World(self.base, "listing" + (feature or "off") + root.name)
        home = self.base / ("home_" + (feature or "off") + root.name)
        home.mkdir(exist_ok=True)
        env = clean_environment({"GAZEWAKE_FEATURES": feature} if feature else {})
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", SERVER_CHILD, str(root), str(world.rec / "export.zip"), str(home)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, cwd=self.base, env=env, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertEqual(done.stderr, "")
        out = json.loads(done.stdout.strip().splitlines()[-1])
        out["world"] = world
        return out

    def test_off_nothing_of_the_face_folder_is_listed_or_opened_and_the_routes_are_404(self):
        off = self.ask(None)
        self.assertTrue(all(status == 200 for status in off["ordinary"].values()), off["ordinary"])
        self.assertNotIn("face", off["features"])
        self.assertEqual(off["events_ordinary"], [])
        self.assertEqual(off["asked"], {"status": 404, "progress": 404, "csv": 404, "start": 404, "cancel": 404, "attach": 404, "revoke": 404, "forget": 404})
        self.assertEqual({k: v for k, v in off["events"].items() if v}, {}, "a request for a route that does not exist listed or opened something")
        self.assertEqual((off["threads"], off["modules"]), ([], []))
        self.assertEqual(sorted(p.name for p in off["world"].face.iterdir()), [FW.CANARY_STEM + ".csv"])

    def test_on_only_the_requests_that_look_at_the_folder_list_it_and_open_the_file_for_reading(self):
        on = self.ask("face")
        self.assertTrue(all(status == 200 for status in on["ordinary"].values()), on["ordinary"])
        self.assertIn("face", on["features"])
        self.assertEqual(on["events_ordinary"], [], "an ordinary request listed or opened something of the add-on")
        self.assertEqual(on["asked"], {"status": 200, "progress": 200, "csv": 412, "start": 412, "cancel": 200, "attach": 412, "revoke": 200, "forget": 200}, "csv, start and attach: not confirmed")
        name = FW.CANARY_STEM.lower() + ".csv"
        for label in ("status", "csv", "start", "attach", "cancel", "revoke", "forget"):                 # (cancel, revoke and forget answer with the status of the folder as well)
            events = on["events"][label]
            self.assertEqual(events.count("list face_camera"), 1, f"{label}: the folder is listed once: {events}")
            opened = [e for e in events if e.startswith("open ")]
            self.assertEqual(len(opened), 1, f"{label}: the face file is opened once: {events}")
            self.assertIn(opened[0], (f"open {name} r", f"open {name} rb"), f"{label}: the face file is opened for reading only: {events}")
            self.assertEqual(sorted(set(events) - {"list face_camera", opened[0]}), ["list face_engines"] if "list face_engines" in events else [], f"{label}: {events}")
        self.assertEqual(on["events"]["progress"], [], f"the progress reads no file and lists no folder: {on['events']['progress']}")
        self.assertEqual(on["threads"], [], "no job was started")
        self.assertNotIn(RUNNER, on["modules"], "a request that starts no program imported the runner")
        self.assertEqual(sorted(p.name for p in on["world"].face.iterdir()), [FW.CANARY_STEM + ".csv"], "the folder of the owner was changed")


# =====================================================================================================================
# C. the answers of every route that existed before, with the add-on off and on
# =====================================================================================================================
class Run:
    """One probe run: its answers, what it printed, the folders it left behind."""

    def __init__(self, name, root, template: Path, scratch: Path, *, switch: bytes | None = None):
        self.name = name
        self.world, self.home = scratch / name / "world", scratch / name / "home"
        shutil.copytree(template, self.world)
        (self.home / "notes").mkdir(parents=True)
        if switch is not None:
            (self.home / "features.txt").write_bytes(switch)                          # the owner's file: made BEFORE the run, so it is not among the files the run made
        self.before = P4.tree(("world", self.world), ("home", self.home))
        out = scratch / name / "answers.json"
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(PROBE), "--probe", str(root), str(self.world), str(self.home), str(out), "", "0"]
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, cwd=str(scratch), env=clean_environment())
        self.stdout, self.stderr, self.code = done.stdout, done.stderr, done.returncode
        self.data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"answers": {}, "features": [], "routes": [], "uncovered": []}
        self.after = P4.tree(("world", self.world), ("home", self.home))

    @property
    def answers(self) -> dict:
        return self.data["answers"]

    @property
    def features(self) -> list:
        return self.data["features"]

    def created(self) -> dict:
        return {k: v for k, v in self.after.items() if self.before.get(k) != v}


def body_of(answer: dict) -> bytes:
    return base64.b64decode(answer["body"])


def is_session(label: str) -> bool:
    return label.endswith(" session")


def without_the_name(answer: dict) -> tuple[dict, bytes, str]:
    """(headers, body, problem) of a session answer with the name `face` taken out of `features`, written the way the server writes JSON (compact, ASCII)."""
    raw = body_of(answer)
    doc = json.loads(raw)
    if json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8") != raw:
        return answer["headers"], raw, "the session answer is not in the server's own JSON form"
    doc["features"] = [f for f in doc["features"] if f != "face"]
    return {k: v for k, v in answer["headers"].items() if k != "content-length"}, json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8"), ""


def quiet(run: Run) -> list[str]:
    problems = []
    for name, got in (("stdout", run.stdout), ("stderr", run.stderr)):
        if got:
            problems.append(f"{run.name}: the server and the requests printed on {name}: {got[:160]!r}")
    if run.code != 0:
        problems.append(f"{run.name}: the probe ended with code {run.code}")
    return problems


def untouched(run: Run) -> list[str]:
    """The made-up world (the recordings and the folder called face_camera with its table) is only read."""
    return [f"{k} was changed or removed" for k, v in run.before.items() if k.startswith("world/") and run.after.get(k) != v]


def judge_off(run: Run) -> list[str]:
    """What is wrong with a run that has the switch OFF (an empty list: nothing): not a trace of the feature."""
    problems = quiet(run) + untouched(run)
    if "face" in run.features:
        problems.append("the feature name is registered although the switch is off")
    odd = sorted(p for p in run.data["routes"] if "/face" in p)
    if odd:
        problems.append(f"routes of the feature exist although the switch is off: {odd[:3]}")
    if any(any(name in k.lower() for name in FOLDERS) and not k.startswith("world/") for k in run.created()) or any("face_" in k.lower() and not k.startswith("world/") for k in run.created()):
        problems.append("a file or folder of the feature was made")
    if sorted(run.data["uncovered"]) != UNASKED:
        problems.append(f"the routes that the probe never asks are not the five known ones: {run.data['uncovered'][:8]}")
    return problems


def judge_on(base: Run, run: Run) -> list[str]:
    """What is wrong with `run` (switch ON) when it is compared with `base` (switch OFF, the same code)."""
    problems = quiet(run) + untouched(run)
    for label, want in base.answers.items():
        have = run.answers.get(label)
        if have is None:
            problems.append(f"{label}: no answer in {run.name}")
            continue
        if is_session(label):
            headers, body, why = without_the_name(have)
            if why:
                problems.append(f"{label}: {why}")
            want_headers = {k: v for k, v in want["headers"].items() if k != "content-length"}
            if (have["status"], headers, body) != (want["status"], want_headers, body_of(want)):
                problems.append(f"{label}: differs from the baseline in more than the list of features")
        elif have != want:
            same = "status" if have["status"] != want["status"] else "headers" if have["headers"] != want["headers"] else "body"
            problems.append(f"{label}: the {same} differs from the baseline")
    for label in run.answers:
        if label not in base.answers:
            problems.append(f"{label}: asked of {run.name} but not of the baseline")
    added, lost = sorted(set(run.features) - set(base.features)), sorted(set(base.features) - set(run.features))
    if added != ["face"] or lost:
        problems.append(f"the feature names differ by {added} (only ['face'] may be added), missing {lost}")
    if run.created() != base.created():
        odd = sorted(set(run.created()) ^ set(base.created()))[:5] or sorted(k for k in run.created() if run.created()[k] != base.created().get(k))[:5]
        problems.append(f"the files and folders made or changed differ from the baseline: {odd}")
    new = sorted(set(run.data["routes"]) - set(base.data["routes"]))
    if new != FACE_PATTERNS:
        problems.append(f"the routes that were added are not exactly those of the feature: {new}")
    if set(base.data["routes"]) - set(run.data["routes"]):
        problems.append("a route of the baseline is gone")
    return problems


def build_template(folder: Path) -> dict:
    """The probe's made-up world, with a folder called face_camera and a table next to the first recording's zip file."""
    written = P4.build_world(folder)
    face_folder = written["first"] / "face_camera"
    face_folder.mkdir()
    (face_folder / (FW.CANARY_STEM + ".csv")).write_bytes(FW.table_text().encode("utf-8"))
    return written


class Probes(unittest.TestCase):
    """The real tree with the switch off (twice) and on, on the same made-up world."""
    scratch = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw face dormant ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        build_template(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)
        cls.off2 = Run("off2", ROOT, cls.template, cls.scratch)
        cls.on = Run("on", ROOT, cls.template, cls.scratch, switch=b"face\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_probe_ran_and_asked_a_lot(self):
        for run in (self.off, self.off2, self.on):
            self.assertEqual((run.code, run.stdout, run.stderr), (0, "", ""), run.name)
            self.assertGreater(len(run.answers), 85, run.name)
        statuses = {a["status"] for a in self.off.answers.values()}
        self.assertTrue({200, 400, 404} <= statuses, statuses)
        self.assertEqual(self.off.answers["GET rec1 session"]["status"], 200)
        self.assertIsNotNone(next(self.template.rglob("face_camera/*.csv"), None), "the made-up world has a table in a folder called face_camera next to a recording")

    def test_two_runs_of_the_same_code_give_the_same_answers(self):
        """CONTROL: nothing but the random ids and the secret address differs between two runs of the same code; a comparison of the switch off with the switch on is worth something only if this holds."""
        odd = [label for label in self.off.answers if self.off.answers[label] != self.off2.answers.get(label)]
        self.assertEqual(odd, [], "answers that differ without any change of the code")
        self.assertEqual(self.off.created(), self.off2.created())
        self.assertEqual(self.off.features, self.off2.features)

    def test_the_probe_asked_every_route_that_existed_before(self):
        self.assertEqual(sorted(self.off.data["uncovered"]), UNASKED)
        self.assertEqual(sorted(self.on.data["uncovered"]), sorted(UNASKED + FACE_PATTERNS), "with the switch on exactly the routes of the feature are not asked by the probe either")

    def test_with_the_switch_off_there_is_no_trace_of_the_feature(self):
        self.assertEqual(judge_off(self.off), [])
        self.assertEqual(judge_off(self.off2), [])
        for rec in ("rec1", "rec2"):
            self.assertNotIn("face", json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])

    def test_with_the_switch_on_every_existing_answer_is_the_same_bytes_apart_from_the_list_of_features(self):
        self.assertEqual(judge_on(self.off, self.on), [])

    def test_the_session_lists_exactly_one_more_name(self):
        self.assertEqual(sorted(set(self.on.features) - set(self.off.features)), ["face"])
        self.assertEqual(set(self.off.features) - set(self.on.features), set())
        for rec in ("rec1", "rec2"):
            shown = json.loads(body_of(self.on.answers[f"GET {rec} session"]))["features"]
            self.assertIn("face", shown)
            self.assertEqual(sorted(set(shown) - {"face"}), json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])

    def test_the_owners_file_and_the_face_file_are_only_read(self):
        self.assertEqual((self.on.home / "features.txt").read_bytes(), b"face\n")
        self.assertEqual({k: v for k, v in self.on.created().items()}, self.off.created())
        for rel, state in self.on.before.items():
            if rel.startswith("world/"):
                self.assertEqual(self.on.after.get(rel), state, rel)

    def test_the_judges_find_a_difference_when_there_is_one(self):
        def clone(run, **change):
            twin = copy.copy(run)
            twin.data = copy.deepcopy(run.data)
            twin.__dict__.update(change)
            return twin
        self.assertEqual(judge_on(self.off, clone(self.on)), [])
        one = clone(self.on)
        one.data["answers"]["GET rec1 aoi"]["body"] = base64.b64encode(body_of(one.answers["GET rec1 aoi"]) + b" ").decode("ascii")
        self.assertTrue(any("GET rec1 aoi" in p and "body" in p for p in judge_on(self.off, one)))
        self.assertTrue(any("printed on stdout" in p for p in judge_on(self.off, clone(self.on, stdout="hello\n"))))
        made = clone(self.on)
        made.after = {**made.after, "home/face_camera": "dir"}
        self.assertTrue(any("made or changed" in p for p in judge_on(self.off, made)))
        touched = clone(self.on)
        key = next(k for k in touched.after if k.endswith(".csv") and k.startswith("world/"))
        touched.after = {**touched.after, key: "changed"}
        self.assertTrue(any("was changed" in p for p in judge_on(self.off, touched)))
        leak = clone(self.on)
        leak.data["features"] = leak.data["features"] + ["survey_x"]
        self.assertTrue(any("feature names differ" in p for p in judge_on(self.off, leak)))
        gone = clone(self.on)
        gone.data["features"] = [f for f in gone.data["features"] if f != "face"]
        self.assertTrue(any("feature names differ" in p for p in judge_on(self.off, gone)))
        extra_route = clone(self.on)
        extra_route.data["routes"] = extra_route.data["routes"] + ["api/something_else"]
        self.assertTrue(any("routes that were added" in p for p in judge_on(self.off, extra_route)))
        session = clone(self.on)
        doc = json.loads(body_of(session.answers["GET rec1 session"]))
        doc["notes"] = ["an added sentence"]
        session.data["answers"]["GET rec1 session"]["body"] = base64.b64encode(json.dumps(doc, separators=(",", ":")).encode("utf-8")).decode("ascii")
        self.assertTrue(any("more than the list of features" in p for p in judge_on(self.off, session)))
        self.assertTrue(any("registered" in p for p in judge_off(clone(self.on))))
        self.assertTrue(any("routes of the feature exist" in p for p in judge_off(clone(self.on))))
        for name in ("face_camera", "face_engines", "face_tmp", "face_0123456789abcdef.json"):
            folder = clone(self.off)
            folder.after = {**folder.after, f"home/notes/{name}": "dir"}
            self.assertTrue(any("file or folder of the feature" in p for p in judge_off(folder)), name)


# =====================================================================================================================
# D. the files of the front end
# =====================================================================================================================
STATIC_CHILD = r'''
import http.client, json, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GAZEWAKE_HOME"] = sys.argv[2]
for key in ("GAZEWAKE_DEBUG", "GAZEWAKE_SELFTEST_WEB", "GAZEWAKE_GUARD_TREE"):
    os.environ.pop(key, None)
from gazewake import routes, server
srv = server.GazeWakeServer([], annotations_dir=os.path.join(sys.argv[2], "notes"))
srv.start_in_thread()
port, token = srv.server_address[1], srv.token
answers = {}
for rel in json.loads(sys.argv[3]):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("GET", f"/t/{token}/static/" + rel, headers={"Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    answers[rel] = [r.status, len(r.read())]
    c.close()
print(json.dumps({"answers": answers, "features": sorted(routes.FEATURES)}))
srv.shutdown()
srv.server_close()
'''
WEB = ROOT / "gazewake" / "web"
FACE_NAME = re.compile(r"(^|[/_.-])face([/_.-]|$)")                    # a whole word: surface.js and interface.css are not the tab's


def face_files(web: Path = WEB) -> list[str]:
    """Every file below the web folder whose name, or whose folder's name, holds the word 'face' (the test pages of web/selftest are served only to a server in self-test mode)."""
    out = []
    for p in sorted(web.rglob("*")):
        rel = p.relative_to(web).as_posix()
        if p.is_file() and FACE_NAME.search(rel.lower()) and not rel.startswith("selftest/"):
            out.append(rel)
    return out


class StaticFiles(Scratch):
    """With the switch off the static route does not serve a single file of the tab; with it on, it serves them all."""

    def ask(self, features_value: str | None, names: list[str], root=ROOT) -> dict:
        home = self.base / ("home_" + str(features_value or "off") + "_" + root.name)
        (home / "notes").mkdir(parents=True, exist_ok=True)
        env = clean_environment({"GAZEWAKE_FEATURES": features_value} if features_value else {})
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", STATIC_CHILD, str(root), str(home), json.dumps(names)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, cwd=self.base, env=env, timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout)

    def names(self) -> list[str]:
        out = sorted(set(face_files()) | set(features.OPTIONAL_FEATURE_STATIC["face"]))
        out += [n.upper() for n in out] + [n.title() for n in out]                          # NTFS ignores the letter case: the gate must too
        out += ["js%2Fface.js", "css%2Fface.css", "%66ace.js", "js/%66ace.js", "js/facechart.js", "css/Face.CSS", "js/./face.js", "js//face.js", "css/face.css."]
        return sorted(set(out)) + ["js/analysis.js", "js/annotations.js", "css/app.css"]

    @staticmethod
    def is_face(n: str) -> bool:
        low = unquote(n).lower()
        return "face" in low or "%66" in n.lower()

    def judge(self, off: dict, on: dict, names: list[str], root: Path = ROOT) -> list[str]:
        problems = []
        if "face" in off["features"]:
            problems.append("the program without the switch lists the feature")
        if "face" not in on["features"]:
            problems.append("the program with the switch does not list the feature")
        web = root / "gazewake" / "web"
        for n in names:
            if self.is_face(n):
                if off["answers"][n][0] != 404:
                    problems.append(f"without the switch {n} is answered {off['answers'][n][0]}")
                want = 200 if (web / unquote(n)).is_file() else 404
                odd = "./" in n or "//" in n or n.endswith(".")                                   # (the server answers 404 for such a spelling with the switch on as well: a file is never found by it)
                if on["answers"][n][0] != want and not (odd and on["answers"][n][0] == 404):
                    problems.append(f"with the switch {n} is answered {on['answers'][n][0]}, not {want}")
            elif off["answers"][n][0] != 200 or on["answers"][n] != off["answers"][n]:
                problems.append(f"{n}, a file of the program that is not the feature's, is answered differently ({off['answers'][n]} and {on['answers'][n]})")
        return problems

    def test_the_table_knows_every_file_of_the_tab_that_exists_and_gates_it_in_any_spelling(self):
        """The folder is searched, so that a new file with the word face in its name that the table of features.py does not know fails here instead of being served with the switch off."""
        self.assertEqual(face_files(), ["css/face.css", "js/face.js"])
        for rel in face_files():
            self.assertTrue(features.static_off(rel, set()), f"{rel} is a page file of the Face tab that features.OPTIONAL_FEATURE_STATIC['face'] does not list")
        self.assertEqual(features.OPTIONAL_FEATURE_STATIC["face"], ("js/face.js", "css/face.css"))
        for rel in features.OPTIONAL_FEATURE_STATIC["face"]:
            self.assertTrue(features.static_off(rel, set()), rel)
            self.assertTrue(features.static_off(rel.upper(), set()), rel)
            self.assertTrue(features.static_off("/" + rel.replace("/", "\\"), set()), rel)
            self.assertFalse(features.static_off(rel, {"face"}), rel)
            self.assertTrue(features.static_off(rel, {"stimulus", "live", "voice"}), "the switch of another feature must not open this one's files")
        for other in ("js/analysis.js", "css/app.css", "index.html", "js/faces.js", "face.html", "facex/page.html", "selftest/face.js", "js/surface.js", "js/interface.js", "js/face.js.map"):
            self.assertFalse(features.static_off(other, set()), other)
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES["face"], "gazewake.api_face")
        self.assertTrue(features.static_off("js/live.js", set()) and features.static_off("js/stimulus.js", set()) and features.static_off("js/voice.js", set()),
                        "the files of the other optional features are still gated")

    def planted_root(self, name: str) -> Path:
        """A copy of the package in which every file the table names exists (a made-up one-line file each), whatever the tab's author has written so far."""
        root = self.base / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel in features.OPTIONAL_FEATURE_STATIC["face"]:
            path = root / "gazewake" / "web" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("/* a made-up file of the Face tab */\n", encoding="utf-8", newline="")
        return root

    def copy_with(self, name: str, changes) -> Path:
        root = self.planted_root(name)
        for rel, old, new in changes:
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            count_once(text, old, name)
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return root

    def test_without_the_switch_every_file_of_the_tab_is_404_and_with_it_every_file_that_exists_is_there(self):
        names = self.names()
        off, on = self.ask(None, names), self.ask("face", names)
        self.assertEqual(self.judge(off, on, names), [])
        for n in features.OPTIONAL_FEATURE_STATIC["face"]:
            self.assertEqual((off["answers"][n][0], on["answers"][n][0]), (404, 200), n)

    def test_every_file_the_table_names_is_404_without_the_switch_and_served_with_it_when_it_exists(self):
        root = self.planted_root("plain")
        names = self.names()
        off, on = self.ask(None, names, root), self.ask("face", names, root)
        self.assertEqual(self.judge(off, on, names, root), [])
        for rel in features.OPTIONAL_FEATURE_STATIC["face"]:
            self.assertEqual((off["answers"][rel][0], on["answers"][rel][0]), (404, 200), rel)

    def test_the_judgement_finds_a_gate_that_lets_the_files_through(self):
        on_the_file = "if _features.static_off(p.relative_to(web).as_posix(), routes.FEATURES):"
        on_the_name = "if _features.static_off(name, routes.FEATURES):"
        for name, changes in (
                ("never_off", [("features.py", "        if feature in on:\n            continue\n", "        continue\n")]),
                ("no_sheet", [("features.py", '"face": ("js/face.js", "css/face.css")', '"face": ("js/face.js",)')]),
                ("no_script", [("features.py", '"face": ("js/face.js", "css/face.css")', '"face": ("css/face.css",)')]),
                ("no_gate_in_the_server", [("server.py", on_the_file, "if False:"), ("server.py", on_the_name, "if False:")]),
        ):
            with self.subTest(name):
                root = self.copy_with(name, changes)
                names = self.names()
                off, on = self.ask(None, names, root), self.ask("face", names, root)
                self.assertTrue(self.judge(off, on, names, root), f"the fault {name} was not found")


# =====================================================================================================================
# E. the same judgement on copies of the package with ONE deliberate fault each
# =====================================================================================================================
def import_fault(code: str) -> dict:
    """A fault in api_face.py that runs when the module is imported: `code` follows the line that registers the feature."""
    return {"api_face.py": ('\nfeature("face")\n', '\nfeature("face")\n' + code + "\n")}


SERVICE = "        self.gate = face.Gate(settings.gate_hook)\n"


class Mutants(Scratch):
    """Each fault must be found, and by the rule it breaks."""

    def mutant(self, name: str, changes: dict[str, tuple[str, str]]) -> Path:
        root = self.base / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel, (old, new) in changes.items():
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            count_once(text, old, f"{name} in {rel}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return root

    def child(self, root: Path, *, on: bool = True, touch: bool = False):
        home = self.base / "home_m"
        home.mkdir(exist_ok=True)
        return spawn(self.base, {"GAZEWAKE_HOME": str(home), **({"GAZEWAKE_FEATURES": "face"} if on else {})}, root, touch)

    def found(self, name: str, changes, word: str, *, on: bool = True, touch: bool = False):
        problems = judge_child(self.child(self.mutant(name, changes), on=on, touch=touch), on=on)
        self.assertTrue(any(word in p for p in problems), f"the fault {name} was not found by the word {word!r}: {problems}")

    def test_the_real_tree_passes_the_same_judges(self):
        self.assertEqual(judge_child(self.child(ROOT), on=True), [])
        self.assertEqual(judge_child(self.child(ROOT, on=False), on=False), [])

    def test_a_stale_anchor_is_an_error_and_not_a_fault_that_was_found(self):
        with self.assertRaises(AssertionError) as caught:
            self.mutant("stale", {"api_face.py": ("this text is nowhere in the module", "x")})
        self.assertIn("does not fit any more", str(caught.exception))

    def test_a_line_printed_when_the_module_loads_is_found(self):
        self.found("print_at_import", import_fault('print("face is here")'), "printed something")

    def test_a_line_on_the_console_when_the_module_loads_is_found(self):
        self.found("stderr_at_import", import_fault('import sys\nprint("x", file=sys.stderr)'), "printed something")

    def test_a_folder_made_when_the_module_loads_is_found(self):
        self.found("folder_at_import", import_fault('__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "face_engines"), exist_ok=True)'), "created or changed")

    def test_a_thread_started_when_the_module_loads_is_found(self):
        self.found("thread_at_import", import_fault('_t = __import__("threading")\n_t.Thread(target=_t.Event().wait, name="gazewake-face-x", daemon=True).start()'), "a thread exists")

    def test_a_thread_that_ends_at_once_is_found_too(self):
        self.found("short_thread_at_import", import_fault('__import__("threading").Thread(target=lambda: None, daemon=True).start()'), "interpreter reported")

    def test_a_listing_of_any_folder_when_the_module_loads_is_found_whatever_it_is_called(self):
        self.found("listing_cwd_at_import", import_fault('__import__("os").listdir(__import__("os").getcwd())'), "interpreter reported")
        self.found("scandir_at_import", import_fault('__import__("os").scandir(__import__("os").getcwd()).close()'), "interpreter reported")

    def test_a_service_that_lists_a_folder_or_starts_a_short_thread_on_the_first_request_is_found(self):
        root = self.mutant("listing_at_first_request", {"api_face.py": (SERVICE, SERVICE + "        __import__('os').listdir(__import__('os').getcwd())\n")})
        self.assertIn("folder listed by the add-on", self.child(root, touch=True)[0]["touch"]["events"])
        root = self.mutant("short_thread_at_first_request", {"api_face.py": (SERVICE, SERVICE + "        __import__('threading').Thread(target=lambda: None, daemon=True).start()\n")})
        self.assertIn("thread started by the add-on", self.child(root, touch=True)[0]["touch"]["events"])

    def test_a_socket_made_when_the_module_loads_is_found(self):
        self.found("socket_at_import", import_fault('__import__("socket").socket().close()'), "interpreter reported")

    def test_a_process_started_when_the_module_loads_is_found(self):
        self.found("process_at_import", import_fault('__import__("subprocess").run(["cmd", "/c", "exit"], check=False)'), "interpreter reported")

    def test_a_folder_listed_when_the_module_loads_is_found(self):
        self.found("listing_at_import", import_fault('try:\n    __import__("os").listdir(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "face_engines"))\nexcept OSError:\n    pass'), "interpreter reported")

    def test_a_file_opened_when_the_module_loads_is_found(self):
        root = self.mutant("open_face_file_at_import", import_fault('import os as _o\ntry:\n    open(_o.path.join(_o.environ["GAZEWAKE_HOME"], "face_camera", "x.csv"), "rb").close()\nexcept OSError:\n    pass'))
        report = self.child(root)[0]
        self.assertTrue(any(e.startswith("open face") for e in report["events_at_import"]), report["events_at_import"])

    def test_an_exit_hook_registered_when_the_module_loads_is_found(self):
        self.found("exit_hook_at_import", import_fault('__import__("atexit").register(lambda: None)'), "exit hook")

    def test_the_runner_imported_by_importing_the_module_is_found(self):
        self.found("runner_at_import", import_fault("from . import face_engine"), "face_engine")

    def test_a_service_that_starts_a_thread_on_the_first_request_is_found(self):
        root = self.mutant("thread_at_first_request", {"api_face.py": (SERVICE, SERVICE + "        __import__('threading').Thread(target=__import__('threading').Event().wait, name='gazewake-face-x', daemon=True).start()\n")})
        report = self.child(root, touch=True)[0]
        self.assertEqual(report["touch"]["threads"], ["gazewake-face-x"])

    def test_a_service_that_imports_the_runner_on_the_first_request_is_found(self):
        root = self.mutant("runner_at_first_request", {"api_face.py": (SERVICE, SERVICE + "        from . import face_engine\n")})
        report = self.child(root, touch=True)[0]
        self.assertIn(RUNNER, report["touch"]["modules"])

    def test_a_second_leaked_feature_name_is_found(self):
        root = self.mutant("leaked_name", import_fault('feature("face_extra")'))
        problems = judge_child(self.child(root), on=True, base_features=self.off_features())
        self.assertTrue(any("feature names differ" in p for p in problems), problems)

    def off_features(self):
        return self.child(ROOT, on=False)[0]["features"]

    def test_a_module_that_is_imported_although_the_switch_is_off_is_found(self):
        self.found("always_on", {"features.py": ("        if enabled(feature):\n", "        if True:\n")}, "although the switch is off", on=False)

    def test_a_route_that_exists_although_the_switch_is_off_is_found(self):
        self.found("route_when_off", {"features.py": ("        if enabled(feature):\n", "        if feature == 'face' or enabled(feature):\n")}, "although the switch is off", on=False)


class MutantsOfTheAnswers(unittest.TestCase):
    """The same judgement on the answers of the probe: copies with one fault each."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw face dormant mut ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        build_template(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def mutant(self, name: str, changes: dict[str, tuple[str, str]], *, switch: bytes | None = b"face\n") -> Run:
        root = self.scratch / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel, (old, new) in changes.items():
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            count_once(text, old, f"{name} in {rel}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return Run(name, root, self.template, self.scratch, switch=switch)

    def test_a_changed_answer_of_a_built_in_route_is_found(self):
        run = self.mutant("changed_answer", import_fault('__import__("gazewake.routes", fromlist=["MESSAGES"]).MESSAGES[404] = "Not found at all."'))
        problems = judge_on(self.off, run)
        self.assertTrue(any(p.startswith("GET no/such/page:") and "differs from the baseline" in p for p in problems), problems)

    def test_a_route_that_is_not_the_features_is_found(self):
        run = self.mutant("extra_route", {"api_face.py": ('@route("GET", BASE)\n', '@route("GET", r"api/not_the_feature")\ndef _x(req):\n    return Response.json({})\n\n\n@route("GET", BASE)\n')})
        problems = judge_on(self.off, run)
        self.assertTrue(any("routes that were added" in p for p in problems), problems)

    def test_a_folder_made_in_the_home_folder_when_the_module_loads_is_found_in_the_probe_too(self):
        run = self.mutant("folder_at_import", import_fault('__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "face_engines"), exist_ok=True)'))
        problems = judge_on(self.off, run)
        self.assertTrue(any("made or changed" in p for p in problems), problems)

    def test_a_face_file_that_is_touched_is_found(self):
        run = self.mutant("touches_the_file", import_fault('import glob as _g, os as _o\nfor _p in _g.glob(_o.path.join(_o.environ["GAZEWAKE_HOME"], "..", "world", "SampleWalks", "*", "*", "eyetracker", "face_camera", "*.csv")):\n    with open(_p, "ab") as _f:\n        _f.write(b"x")'))
        problems = judge_on(self.off, run)
        self.assertTrue(any("was changed" in p for p in problems), problems)

    def test_the_real_tree_passes_the_same_judges(self):
        self.assertEqual(judge_off(self.off), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
