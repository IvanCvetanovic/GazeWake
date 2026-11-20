"""Dormancy of the sound-estimate add-on ("voice", planned release 0.12.0): an OPTIONAL feature that is off until the owner switches it on (GAZEWAKE_FEATURES, or features.txt in GazeWake's
own folder: ONE switch for all four optional features). Exit criterion (2) of the phase, in fresh `python -I` processes: when it is off there is no route, no feature name, no console line, no
module of the add-on imported, no thread, no exit hook, no socket, no folder listing (an audit hook sees every os.scandir, os.listdir and open), no file or folder made, and the page files
of its tab answer 404 in any spelling; when it is on (by the variable, by features.txt in any of its spellings, by both) it registers itself quietly and STILL makes nothing, starts nothing
and reads nothing until a request asks for the status of a recording. A malformed, unreadable or oversized switch leaves it off, quietly. The answers of EVERY route that existed before are the
same bytes with the add-on on as with it off, apart from the one name in the list `features`, although a folder called voice with a sound file in it lies next to a recording.

EVERYTHING HERE IS MADE UP. The recordings are written by tests/synthetic.py and the sound file by tests/wav_builder.py. HOW THE COMPARISON IS BUILT: it reuses the probe of
tests/test_dormant_phase4.py (see tests/test_live_dormant.py, whose method this follows): a fresh process asks a real server about 100 requests and writes the answers to a file; the parent
compares the files. The only difference between the two worlds is a file `features.txt` that names `voice`. WHAT THIS DOES NOT PROVE: an edit of some OTHER shared file (session.py, server.py ...)
for the feature cannot show up here; the person who runs the phase does a one-off run against `git archive HEAD gazewake` (read-only for git) with the probe's `--root`.

THE CHECKS CAN FAIL. Every judgement goes through a judge function; the tests assert that they find nothing in the real tree AND that they find the right thing in copies of the package with one
deliberate fault each (a printed line at import, a line on the console, a folder made, a folder listed or a file read at import, a thread, a socket, an exit hook, a leaked name, a module that is
imported although the switch is off, a changed answer of a built-in route, an extra route, a page file that is served while the add-on is off).
Run:  python -I -B -X utf8 tests/test_voice_dormant.py
"""
import base64
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_dormant_phase4 as P4  # noqa: E402  (its probe is what runs in the child; its world builder and tree() are used here)
import voice_world as VW  # noqa: E402
from gazewake import features  # noqa: E402

PROBE = Path(P4.__file__).resolve()
UTF8_BOM = b"\xef\xbb\xbf"
RID = r"api/rec/(?P<rid>[0-9a-f]{16})/voice"
VOICE_PATTERNS = sorted([RID, RID + "/progress", RID + "/confirm", RID + "/revoke", RID + "/analyse", RID + "/cancel", RID + "/forget", RID + "/result", RID + r"/sound_estimates\.csv"])
SAMPLE = "api/rec/0123456789abcdef/voice"
# every route of the add-on as an address and what routes.methods_for says for it
VOICE_PATHS = {SAMPLE: ("GET", "HEAD"), SAMPLE + "/progress": ("GET", "HEAD"), SAMPLE + "/result": ("GET", "HEAD"), SAMPLE + "/sound_estimates.csv": ("GET", "HEAD"),
               SAMPLE + "/confirm": ("POST",), SAMPLE + "/revoke": ("POST",), SAMPLE + "/analyse": ("POST",), SAMPLE + "/cancel": ("POST",), SAMPLE + "/forget": ("POST",)}
# the modules that importing the add-on brings in (the page can ask for the pure ones only through api_voice)
MODULES = ["gazewake.api_voice", "gazewake.voice", "gazewake.voice_engine", "gazewake.voice_job", "gazewake.voice_wav"]
# the routes of the second halves of Phase 4 that the probe does not ask when the tree is run as shipped (they exist with the switch off as well)
UNASKED = sorted([r"api/rec/(?P<rid>[0-9a-f]{16})/aoi/imported", r"api/rec/(?P<rid>[0-9a-f]{16})/clap/match", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/candidates",
                  r"api/rec/(?P<rid>[0-9a-f]{16})/physio/eda", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/ibi"])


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


# =====================================================================================================================
# A. fresh processes that start like the program: which names, which routes, which modules, what was printed, what was made
# =====================================================================================================================
CHILD = r'''
import atexit, builtins, json, os, sys, threading
events = []                                    # what the interpreter itself reports (an audit hook): sockets, files opened for writing, folders listed, a sound file or a folder called voice touched, processes
OWN_FILES = ("api_voice.py", "voice.py", "voice_engine.py", "voice_job.py", "voice_wav.py")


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
        if where.rsplit("/", 1)[-1] == "voice":                                   # (the import system lists many folders: only the one called voice is the add-on's concern)
            events.append("list voice")
    elif name == "open":
        try:
            path = os.fsdecode(args[0])
        except (TypeError, ValueError):
            return
        mode = str(args[1])
        low = path.lower().replace("\\", "/")
        if low.endswith(".wav") or "/voice/" in low or low.endswith("/voice"):
            events.append("open voice " + mode)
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
report = {"enabled": features.enabled("voice"), "features": sorted(routes.FEATURES), "methods": {p: list(routes.methods_for(p)) for p in paths},
          "modules": sorted(m for m in sys.modules if m.startswith("gazewake.voice") or m == "gazewake.api_voice"), "network": network,
          "patterns": sorted(r.regex.pattern for r in routes._ROUTES if "/voice" in r.regex.pattern)}
report["threads_at_import"] = sorted(t.name for t in threading.enumerate() if t.name != "MainThread")
report["events_at_import"] = list(events)
report["atexit_at_import"] = atexit._ncallbacks() - atexit_before
if touch and "gazewake.api_voice" in sys.modules:                                 # the first request: the service is made (the gate and the jobs), nothing else
    from gazewake import api_voice
    svc = api_voice.current()
    report["touch"] = {"threads": sorted(t.name for t in threading.enumerate() if t.name != "MainThread"), "events": events[len(report["events_at_import"]):],
                       "atexit": atexit._ncallbacks() - atexit_before, "confirmations": svc.gate.counts()}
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
        if "voice" not in report["features"]:
            problems.append("the feature name is not registered")
        elif base_features is not None and (set(report["features"]) - set(base_features) - {"voice"}) - set(features.OPTIONAL_FEATURES):
            problems.append(f"the feature names differ by more than 'voice' (and another optional feature that was switched on as well): {sorted(set(report['features']) ^ set(base_features))}")
        if set(MODULES) - set(report["modules"]):
            problems.append(f"the modules that were imported are {report['modules']}, not {MODULES}")
        if report["patterns"] != VOICE_PATTERNS:
            problems.append(f"the routes are {report['patterns']}")
        if {p: tuple(m) for p, m in report["methods"].items()} != VOICE_PATHS:
            problems.append("the methods of the routes are not the expected ones")
    else:
        if report["enabled"]:
            problems.append("the switch says on")
        if "voice" in report["features"]:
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
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(root), json.dumps(sorted(VOICE_PATHS)), "touch" if touch else ""], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=180)
    if r.returncode != 0:
        raise AssertionError(f"the child ended with code {r.returncode}: {r.stderr[-600:]}")
    lines = r.stdout.strip().splitlines()
    return json.loads(lines[-1]), r.stderr, chr(10).join(lines[:-1]), tree(base) != before


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_voice_dormant_", ignore_cleanup_errors=True)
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
        for label, env, data in (("the variable names the others", {"GAZEWAKE_FEATURES": "stimulus, face, live"}, None), ("the file names the others", None, b"stimulus\nface\nlive\n"),
                                 ("a comment", None, b"# voice\n"), ("longer and shorter words", None, b"voices voice2 xvoice voice_x voice-x voic voiceprint\n"),
                                 ("a built-in name", None, b"aoi\nstats\nsurvey\nclap_sync\n"), ("a value after a sign", {"GAZEWAKE_FEATURES": "voice=1 voice:on"}, None)):
            with self.subTest(label):
                self.assert_off(self.run_child(env if env is not None else self.with_file(data)))

    def test_a_missing_localappdata_and_a_network_folder_are_quiet_and_off(self):
        self.assert_off(self.run_child({"LOCALAPPDATA": ""}))
        for odd in ("\\\\gazewake-test.invalid\\share\\home", "//gazewake-test.invalid/share/home"):
            self.assert_off(self.run_child({"GAZEWAKE_HOME": odd}))

    def test_a_damaged_odd_or_misplaced_file_is_quiet_and_off(self):
        for label, data in {"random bytes": bytes(range(256)), "not UTF-8": b"voice\n\x80\x81\n", "UTF-16 cut in the middle": utf16("voice")[:-1], "NUL bytes": b"voice\x00\x00\x00",
                            "too large": b"voice " * 5000, "empty": b"", "a lonely BOM": UTF8_BOM, "ANSI with an accented letter": "# Notiz \xe4\nvoice\n".encode("latin-1")}.items():
            with self.subTest(label):
                self.assert_off(self.run_child(self.with_file(data)))
        (self.home / "features.txt").unlink()
        (self.home / "features.txt").mkdir()                                                          # a folder where the file should be
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))

    # ---- on
    def test_the_environment_variable_switches_it_on_quietly_in_any_spelling(self):
        base = self.off_features()
        for text in ("voice", "Voice", " VOICE ", "stimulus;voice", "face,voice,live", "voice # not stimulus\n", "VOICE\tlive"):
            with self.subTest(text):
                self.assert_on(self.run_child({"GAZEWAKE_FEATURES": text}), base)

    def test_the_same_file_in_every_spelling_switches_it_on_quietly(self):
        base = self.off_features()
        text = "# the owner's switch\r\nVoice\r\n  STIMULUS  # comment\r\n"
        for label, data in {"plain": text.encode(), "utf-8 BOM": UTF8_BOM + text.encode(), "utf-16 LE BOM": utf16(text), "utf-16 BE BOM": utf16(text, "be"),
                            "utf-16 without BOM": utf16(text, "le", False)}.items():
            with self.subTest(label):
                self.assert_on(self.run_child(self.with_file(data)), base)

    def test_the_file_in_the_default_place_under_localappdata_and_both_switches_together(self):
        base = self.off_features()
        local = self.base / "local"
        (local / "GazeWake").mkdir(parents=True)
        (local / "GazeWake" / "features.txt").write_bytes(UTF8_BOM + b"voice")
        self.assert_on(self.run_child({"LOCALAPPDATA": str(local)}), base)
        self.assert_on(self.run_child({**self.with_file(b"voice"), "GAZEWAKE_FEATURES": "voice"}), base)
        self.assert_on(self.run_child({**self.with_file(b"stimulus"), "GAZEWAKE_FEATURES": "voice"}), base)       # one of the two places is enough
        self.assert_on(self.run_child({**self.with_file(b"voice"), "GAZEWAKE_FEATURES": "stimulus"}), base)
        self.assertEqual(sorted(p.name for p in (local / "GazeWake").iterdir()), ["features.txt"])

    def test_on_with_a_home_folder_that_does_not_exist_makes_no_folder(self):
        never = self.base / "never_made"
        self.assert_on(self.run_child({"GAZEWAKE_HOME": str(never), "GAZEWAKE_FEATURES": "voice"}), self.off_features())
        self.assert_on(self.run_child({"GAZEWAKE_HOME": str(never), "GAZEWAKE_FEATURES": "voice"}, touch=True))
        self.assertFalse(never.exists())

    def test_every_on_case_has_a_matching_off_case(self):
        """The on checks above would pass for a reader that never looked at the file; these two differ in the file only."""
        on = self.run_child(self.with_file(b"voice"))
        off = self.run_child(self.with_file(b"# voice is only a comment here\n"))
        self.assertEqual(sorted(set(on[0]["features"]) - set(off[0]["features"])), ["voice"])
        self.assertEqual(sorted(set(off[0]["features"]) - set(on[0]["features"])), [])
        self.assertEqual([m for m in on[0]["modules"] if m not in off[0]["modules"]], on[0]["modules"])

    # ---- on, and not yet asked
    def test_the_first_request_makes_the_service_and_nothing_else(self):
        env = self.with_file(b"voice")
        asked = self.run_child({**env, "GAZEWAKE_FEATURES": "voice"}, touch=True)
        self.assertEqual(judge_child(asked, on=True), [])
        t = asked[0]["touch"]
        self.assertEqual((t["threads"], t["events"], t["atexit"]), ([], [], 0), "the gate and the jobs are made on the first request: no thread, no file, no folder, no exit hook")
        self.assertEqual(t["confirmations"], {"confirm": 0, "authorize": 0, "start": 0, "end": 0, "revoke": 0, "refused": 0})
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["features.txt"])

    # ---- a module that cannot be loaded
    def test_a_voice_module_that_cannot_be_imported_costs_one_plain_line_and_takes_its_routes_with_it(self):
        root = self.base / "root"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        path = root / "gazewake" / "api_voice.py"
        path.write_text(path.read_text(encoding="utf-8") + "\nraise ValueError('details that must not reach the console: C:/some/folder')\n", encoding="utf-8", newline="")
        report, err, out, changed = self.run_child({"GAZEWAKE_FEATURES": "voice"}, root=root)
        self.assertEqual(err, "GazeWake: the feature 'api_voice' could not be loaded (ValueError); the rest works.\n")
        self.assertEqual((out, changed), ("", False))
        self.assertNotIn("voice", report["features"], "a name that stayed behind would keep the tab of a feature whose routes answer 404")
        self.assertEqual(report["patterns"], [])
        self.assertEqual(report["methods"], {p: [] for p in VOICE_PATHS})
        self.assertIn("metrics", report["features"])                                                   # the rest works


# =====================================================================================================================
# B. a server with a folder called voice and a sound file next to a recording: what is listed and read, and when
# =====================================================================================================================
SERVER_CHILD = r'''
import http.client, json, os, sys, threading
events = []


def hook(name, args):
    if name in ("os.listdir", "os.scandir"):
        try:
            where = os.fsdecode(args[0]).lower().replace("\\", "/").rstrip("/")
        except (TypeError, ValueError, IndexError):
            return
        if where.rsplit("/", 1)[-1] == "voice":
            events.append("list voice")
    elif name == "open":
        try:
            path = os.fsdecode(args[0])
        except (TypeError, ValueError):
            return
        low = path.lower().replace("\\", "/")
        if low.endswith(".wav") or "/voice/" in low or low.endswith("/voice"):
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
asked = {rel: call("GET", f"api/rec/{rid}/voice{rel}")[0] for rel in ("", "/progress", "/result", "/sound_estimates.csv")}
asked["POST analyse"] = call("POST", f"api/rec/{rid}/voice/analyse", "{}")[0]
asked["POST cancel"] = call("POST", f"api/rec/{rid}/voice/cancel", "{}")[0]
print(json.dumps({"ordinary": ordinary, "events_ordinary": after_ordinary, "asked": asked, "events_asked": events[before + len(after_ordinary):], "features": sorted(routes.FEATURES),
                  "threads": sorted(t.name for t in threading.enumerate() if "voice" in t.name)}))
srv.shutdown()
srv.server_close()
'''


class Listing(Scratch):
    """With the add-on off the folder called voice is never listed and its file never opened, not even for the requests that name it (they are 404); with it on, only a request for
    the status of a recording lists the folder (once, and nothing else) and opens the file (for reading only)."""

    def ask(self, feature: str | None, root=ROOT) -> dict:
        world = VW.World(self.base, "listing" + (feature or "off") + root.name)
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

    def test_off_nothing_of_the_voice_folder_is_listed_or_opened_and_the_routes_are_404(self):
        off = self.ask(None)
        self.assertTrue(all(status == 200 for status in off["ordinary"].values()), off["ordinary"])
        self.assertNotIn("voice", off["features"])
        self.assertEqual(off["events_ordinary"], [])
        self.assertEqual(off["asked"], {"": 404, "/progress": 404, "/result": 404, "/sound_estimates.csv": 404, "POST analyse": 404, "POST cancel": 404})
        self.assertEqual(off["events_asked"], [], "a request for a route that does not exist listed or opened something")
        self.assertEqual(off["threads"], [])
        self.assertEqual(sorted(p.name for p in off["world"].voice.iterdir()), [VW.CANARY_STEM + ".wav"])

    def test_on_only_a_request_for_the_status_lists_the_folder_and_opens_the_file_for_reading(self):
        on = self.ask("voice")
        self.assertTrue(all(status == 200 for status in on["ordinary"].values()), on["ordinary"])
        self.assertIn("voice", on["features"])
        self.assertEqual(on["events_ordinary"], [], "an ordinary request listed or opened something of the add-on")
        self.assertEqual((on["asked"][""], on["asked"]["/progress"], on["asked"]["POST cancel"]), (200, 200, 200))
        self.assertEqual((on["asked"]["/result"], on["asked"]["/sound_estimates.csv"]), (409, 409))
        self.assertEqual(on["asked"]["POST analyse"], 412, "not confirmed")
        listed = [e for e in on["events_asked"] if e.startswith("list")]
        opened = [e for e in on["events_asked"] if e.startswith("open")]
        self.assertEqual((len(listed), len(opened)), (5, 5), "the five requests that look at the file each list the folder once and open the file once: " + str(on["events_asked"]))
        self.assertTrue(all(e == "list voice" for e in listed), on["events_asked"])
        self.assertTrue(all(e.split()[1] == VW.CANARY_STEM.lower() + ".wav" and e.split()[2] in ("r", "rb") for e in opened), "the file is opened for reading only: " + str(opened))
        self.assertEqual(on["threads"], [], "no job was started")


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
    """(headers, body, problem) of a session answer with the name `voice` taken out of `features`, written the way the server writes JSON (compact, ASCII)."""
    raw = body_of(answer)
    doc = json.loads(raw)
    if json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8") != raw:
        return answer["headers"], raw, "the session answer is not in the server's own JSON form"
    doc["features"] = [f for f in doc["features"] if f != "voice"]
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
    """The made-up world (the recordings and the folder called voice with its sound file) is only read."""
    return [f"{k} was changed or removed" for k, v in run.before.items() if k.startswith("world/") and run.after.get(k) != v]


def judge_off(run: Run) -> list[str]:
    """What is wrong with a run that has the switch OFF (an empty list: nothing): not a trace of the feature."""
    problems = quiet(run) + untouched(run)
    if "voice" in run.features:
        problems.append("the feature name is registered although the switch is off")
    odd = sorted(p for p in run.data["routes"] if "/voice" in p)
    if odd:
        problems.append(f"routes of the feature exist although the switch is off: {odd[:3]}")
    if any("voice" in k.lower() and not k.startswith("world/") for k in run.created()):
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
    if added != ["voice"] or lost:
        problems.append(f"the feature names differ by {added} (only ['voice'] may be added), missing {lost}")
    if run.created() != base.created():
        odd = sorted(set(run.created()) ^ set(base.created()))[:5] or sorted(k for k in run.created() if run.created()[k] != base.created().get(k))[:5]
        problems.append(f"the files and folders made or changed differ from the baseline: {odd}")
    new = sorted(set(run.data["routes"]) - set(base.data["routes"]))
    if new != VOICE_PATTERNS:
        problems.append(f"the routes that were added are not exactly those of the feature: {new}")
    if set(base.data["routes"]) - set(run.data["routes"]):
        problems.append("a route of the baseline is gone")
    return problems


def build_template(folder: Path) -> dict:
    """The probe's made-up world, with a folder called voice and a sound file next to the first recording's zip file."""
    written = P4.build_world(folder)
    voice_folder = written["first"] / "voice"
    voice_folder.mkdir()
    (voice_folder / (VW.CANARY_STEM + ".wav")).write_bytes(VW.tone_wav(6.0))
    return written


class Probes(unittest.TestCase):
    """The real tree with the switch off (twice) and on, on the same made-up world."""
    scratch = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw voice dormant ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        build_template(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)
        cls.off2 = Run("off2", ROOT, cls.template, cls.scratch)
        cls.on = Run("on", ROOT, cls.template, cls.scratch, switch=b"voice\n")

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
        self.assertIsNotNone(next(self.template.rglob("*.wav"), None), "the made-up world has a sound file next to a recording")

    def test_two_runs_of_the_same_code_give_the_same_answers(self):
        """CONTROL: nothing but the random ids and the secret address differs between two runs of the same code; a comparison of the switch off with the switch on is worth something only if this holds."""
        odd = [label for label in self.off.answers if self.off.answers[label] != self.off2.answers.get(label)]
        self.assertEqual(odd, [], "answers that differ without any change of the code")
        self.assertEqual(self.off.created(), self.off2.created())
        self.assertEqual(self.off.features, self.off2.features)

    def test_the_probe_asked_every_route_that_existed_before(self):
        self.assertEqual(sorted(self.off.data["uncovered"]), UNASKED)
        self.assertEqual(sorted(self.on.data["uncovered"]), sorted(UNASKED + VOICE_PATTERNS), "with the switch on exactly the routes of the feature are not asked by the probe either")

    def test_with_the_switch_off_there_is_no_trace_of_the_feature(self):
        self.assertEqual(judge_off(self.off), [])
        self.assertEqual(judge_off(self.off2), [])
        for rec in ("rec1", "rec2"):
            self.assertNotIn("voice", json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])

    def test_with_the_switch_on_every_existing_answer_is_the_same_bytes_apart_from_the_list_of_features(self):
        self.assertEqual(judge_on(self.off, self.on), [])

    def test_the_session_lists_exactly_one_more_name(self):
        self.assertEqual(sorted(set(self.on.features) - set(self.off.features)), ["voice"])
        self.assertEqual(set(self.off.features) - set(self.on.features), set())
        for rec in ("rec1", "rec2"):
            shown = json.loads(body_of(self.on.answers[f"GET {rec} session"]))["features"]
            self.assertIn("voice", shown)
            self.assertEqual(sorted(set(shown) - {"voice"}), json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])

    def test_the_owners_file_and_the_sound_file_are_only_read(self):
        self.assertEqual((self.on.home / "features.txt").read_bytes(), b"voice\n")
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
        made.after = {**made.after, "home/voice": "dir"}
        self.assertTrue(any("made or changed" in p for p in judge_on(self.off, made)))
        touched = clone(self.on)
        key = next(k for k in touched.after if k.endswith(".wav"))
        touched.after = {**touched.after, key: "changed"}
        self.assertTrue(any("was changed" in p for p in judge_on(self.off, touched)))
        leak = clone(self.on)
        leak.data["features"] = leak.data["features"] + ["survey_x"]
        self.assertTrue(any("feature names differ" in p for p in judge_on(self.off, leak)))
        gone = clone(self.on)
        gone.data["features"] = [f for f in gone.data["features"] if f != "voice"]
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
        folder = clone(self.off)
        folder.after = {**folder.after, "home/voice": "dir"}
        self.assertTrue(any("file or folder of the feature" in p for p in judge_off(folder)))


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


def voice_files(web: Path = WEB) -> list[str]:
    """Every file below the web folder whose name, or whose folder's name, holds 'voice' (the test pages of web/selftest are served only to a server in self-test mode)."""
    out = []
    for p in sorted(web.rglob("*")):
        rel = p.relative_to(web).as_posix()
        if p.is_file() and "voice" in rel.lower() and not rel.startswith("selftest/"):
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
        out = sorted(set(voice_files()) | set(features.OPTIONAL_FEATURE_STATIC["voice"]))
        out += [n.upper() for n in out] + [n.title() for n in out]                          # NTFS ignores the letter case: the gate must too
        out += ["js%2Fvoice.js", "css%2Fvoice.css", "%76oice.js", "js/%76oice.js", "js/voicechart.js", "css/Voice.CSS"]
        return sorted(set(out)) + ["js/analysis.js", "js/annotations.js", "css/app.css"]

    @staticmethod
    def is_voice(n: str) -> bool:
        low = n.lower()
        return "voice" in low or "%76" in low

    def judge(self, off: dict, on: dict, names: list[str], root: Path = ROOT) -> list[str]:
        problems = []
        if "voice" in off["features"]:
            problems.append("the program without the switch lists the feature")
        if "voice" not in on["features"]:
            problems.append("the program with the switch does not list the feature")
        web = root / "gazewake" / "web"
        from urllib.parse import unquote
        for n in names:
            if self.is_voice(n):
                if off["answers"][n][0] != 404:
                    problems.append(f"without the switch {n} is answered {off['answers'][n][0]}")
                want = 200 if (web / unquote(n)).is_file() else 404
                if on["answers"][n][0] != want:
                    problems.append(f"with the switch {n} is answered {on['answers'][n][0]}, not {want}")
            elif off["answers"][n][0] != 200 or on["answers"][n] != off["answers"][n]:
                problems.append(f"{n}, a file of the program that is not the feature's, is answered differently ({off['answers'][n]} and {on['answers'][n]})")
        return problems

    def test_the_table_knows_every_file_of_the_tab_that_exists_and_gates_it_in_any_spelling(self):
        """The folder is searched, so that a new file with 'voice' in its name that the table of features.py does not know fails here instead of being served with the switch off."""
        for rel in voice_files():
            self.assertTrue(features.static_off(rel, set()), f"{rel} is a page file of the Voice tab that features.OPTIONAL_FEATURE_STATIC['voice'] does not list")
        self.assertEqual(features.OPTIONAL_FEATURE_STATIC["voice"], ("js/voice.js", "css/voice.css"))
        for rel in features.OPTIONAL_FEATURE_STATIC["voice"]:
            self.assertTrue(features.static_off(rel, set()), rel)
            self.assertTrue(features.static_off(rel.upper(), set()), rel)
            self.assertTrue(features.static_off("/" + rel.replace("/", "\\"), set()), rel)
            self.assertFalse(features.static_off(rel, {"voice"}), rel)
            self.assertTrue(features.static_off(rel, {"stimulus", "live"}), "the switch of another feature must not open this one's files")
        for other in ("js/analysis.js", "css/app.css", "index.html", "js/voices.js", "voice.html", "voicex/page.html", "selftest/voice.js"):
            self.assertFalse(features.static_off(other, set()), other)
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES["voice"], "gazewake.api_voice")
        self.assertTrue(features.static_off("js/live.js", set()) and features.static_off("js/stimulus.js", set()), "the files of the other optional features are still gated")

    def planted_root(self, name: str) -> Path:
        """A copy of the package in which every file the table names exists (a made-up one-line file each), whatever the tab's author has written so far."""
        root = self.base / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel in features.OPTIONAL_FEATURE_STATIC["voice"]:
            path = root / "gazewake" / "web" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("/* a made-up file of the Voice tab */\n", encoding="utf-8", newline="")
        return root

    def copy_with(self, name: str, changes) -> Path:
        root = self.planted_root(name)
        for rel, old, new in changes:
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"the fault for {name} does not fit {rel} any more: {old!r}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return root

    def test_without_the_switch_every_file_of_the_tab_is_404_and_with_it_every_file_that_exists_is_there(self):
        names = self.names()
        off, on = self.ask(None, names), self.ask("voice", names)
        self.assertEqual(self.judge(off, on, names), [])
        for n in features.OPTIONAL_FEATURE_STATIC["voice"]:
            self.assertEqual(off["answers"][n][0], 404, n)

    def test_every_file_the_table_names_is_404_without_the_switch_and_served_with_it_when_it_exists(self):
        root = self.planted_root("plain")
        names = self.names()
        off, on = self.ask(None, names, root), self.ask("voice", names, root)
        self.assertEqual(self.judge(off, on, names, root), [])
        for rel in features.OPTIONAL_FEATURE_STATIC["voice"]:
            self.assertEqual((off["answers"][rel][0], on["answers"][rel][0]), (404, 200), rel)

    def test_the_judgement_finds_a_gate_that_lets_the_files_through(self):
        on_the_file = "if _features.static_off(p.relative_to(web).as_posix(), routes.FEATURES):"
        on_the_name = "if _features.static_off(name, routes.FEATURES):"
        for name, changes in (
                ("never_off", [("features.py", "        if feature in on:\n            continue\n", "        continue\n")]),
                ("no_sheet", [("features.py", '"voice": ("js/voice.js", "css/voice.css")', '"voice": ("js/voice.js",)')]),
                ("no_script", [("features.py", '"voice": ("js/voice.js", "css/voice.css")', '"voice": ("css/voice.css",)')]),
                ("no_gate_in_the_server", [("server.py", on_the_file, "if False:"), ("server.py", on_the_name, "if False:")]),
        ):
            with self.subTest(name):
                root = self.copy_with(name, changes)
                names = self.names()
                off, on = self.ask(None, names, root), self.ask("voice", names, root)
                self.assertTrue(self.judge(off, on, names, root), f"the fault {name} was not found")


# =====================================================================================================================
# E. the same judgement on copies of the package with ONE deliberate fault each
# =====================================================================================================================
def import_fault(code: str) -> dict:
    """A fault in api_voice.py that runs when the module is imported: `code` follows the line that registers the feature."""
    return {"api_voice.py": ('\nfeature("voice")\n', '\nfeature("voice")\n' + code + "\n")}


class Mutants(Scratch):
    """Each fault must be found, and by the rule it breaks."""

    def mutant(self, name: str, changes: dict[str, tuple[str, str]]) -> Path:
        root = self.base / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel, (old, new) in changes.items():
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"the fault for {name} does not fit {rel} any more (the text must occur once): {old!r}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return root

    def child(self, root: Path, *, on: bool = True, touch: bool = False):
        home = self.base / "home_m"
        home.mkdir(exist_ok=True)
        return spawn(self.base, {"GAZEWAKE_HOME": str(home), **({"GAZEWAKE_FEATURES": "voice"} if on else {})}, root, touch)

    def found(self, name: str, changes, word: str, *, on: bool = True, touch: bool = False):
        problems = judge_child(self.child(self.mutant(name, changes), on=on, touch=touch), on=on)
        self.assertTrue(any(word in p for p in problems), f"the fault {name} was not found by the word {word!r}: {problems}")

    def test_the_real_tree_passes_the_same_judges(self):
        self.assertEqual(judge_child(self.child(ROOT), on=True), [])
        self.assertEqual(judge_child(self.child(ROOT, on=False), on=False), [])

    def test_a_line_printed_when_the_module_loads_is_found(self):
        self.found("print_at_import", import_fault('print("voice is here")'), "printed something")

    def test_a_line_on_the_console_when_the_module_loads_is_found(self):
        self.found("stderr_at_import", import_fault('import sys\nprint("x", file=sys.stderr)'), "printed something")

    def test_a_folder_made_when_the_module_loads_is_found(self):
        self.found("folder_at_import", import_fault('__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "voice"), exist_ok=True)'), "created or changed")

    def test_a_thread_started_when_the_module_loads_is_found(self):
        self.found("thread_at_import", import_fault('_t = __import__("threading")\n_t.Thread(target=_t.Event().wait, name="gazewake-voice-x", daemon=True).start()'), "a thread exists")

    def test_a_thread_that_ends_at_once_is_found_too(self):
        self.found("short_thread_at_import", import_fault('__import__("threading").Thread(target=lambda: None, daemon=True).start()'), "interpreter reported")

    def test_a_listing_of_any_folder_when_the_module_loads_is_found_whatever_it_is_called(self):
        self.found("listing_cwd_at_import", import_fault('__import__("os").listdir(__import__("os").getcwd())'), "interpreter reported")
        self.found("scandir_at_import", import_fault('__import__("os").scandir(__import__("os").getcwd()).close()'), "interpreter reported")

    def test_a_service_that_lists_a_folder_or_starts_a_short_thread_on_the_first_request_is_found(self):
        root = self.mutant("listing_at_first_request", {"api_voice.py": ("        self.gate = voice.Gate(settings.gate_hook)\n", "        self.gate = voice.Gate(settings.gate_hook)\n"
                                                                       "        __import__('os').listdir(__import__('os').getcwd())\n")})
        self.assertIn("folder listed by the add-on", self.child(root, touch=True)[0]["touch"]["events"])
        root = self.mutant("short_thread_at_first_request", {"api_voice.py": ("        self.gate = voice.Gate(settings.gate_hook)\n", "        self.gate = voice.Gate(settings.gate_hook)\n"
                                                                            "        __import__('threading').Thread(target=lambda: None, daemon=True).start()\n")})
        self.assertIn("thread started by the add-on", self.child(root, touch=True)[0]["touch"]["events"])

    def test_a_socket_made_when_the_module_loads_is_found(self):
        self.found("socket_at_import", import_fault('__import__("socket").socket().close()'), "interpreter reported")

    def test_a_folder_listed_when_the_module_loads_is_found(self):
        self.found("listing_at_import", import_fault(r'try:' + chr(10) + r'    __import__("os").listdir(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "voice"))' + chr(10) + r'except OSError:' + chr(10) + r'    pass'), "interpreter reported")

    def test_a_file_opened_when_the_module_loads_is_found(self):
        root = self.mutant("open_wav_at_import", import_fault('import os as _o\ntry:\n    open(_o.path.join(_o.environ["GAZEWAKE_HOME"], "x.wav"), "rb").close()\nexcept OSError:\n    pass'))
        report = self.child(root)[0]
        self.assertTrue(any(e.startswith("open voice") for e in report["events_at_import"]), report["events_at_import"])

    def test_an_exit_hook_registered_when_the_module_loads_is_found(self):
        self.found("exit_hook_at_import", import_fault('__import__("atexit").register(lambda: None)'), "exit hook")

    def test_a_service_that_starts_a_thread_on_the_first_request_is_found(self):
        root = self.mutant("thread_at_first_request", {"api_voice.py": ("        self.gate = voice.Gate(settings.gate_hook)\n", "        self.gate = voice.Gate(settings.gate_hook)\n"
                                                                       "        __import__('threading').Thread(target=__import__('threading').Event().wait, name='gazewake-voice-x', daemon=True).start()\n")})
        report = self.child(root, touch=True)[0]
        self.assertEqual(report["touch"]["threads"], ["gazewake-voice-x"])

    def test_a_second_leaked_feature_name_is_found(self):
        root = self.mutant("leaked_name", import_fault('feature("voice_extra")'))
        problems = judge_child(self.child(root), on=True, base_features=self.off_features())
        self.assertTrue(any("feature names differ" in p for p in problems), problems)

    def off_features(self):
        return self.child(ROOT, on=False)[0]["features"]

    def test_a_module_that_is_imported_although_the_switch_is_off_is_found(self):
        self.found("always_on", {"features.py": ("        if enabled(feature):\n", "        if True:\n")}, "although the switch is off", on=False)

    def test_a_route_that_exists_although_the_switch_is_off_is_found(self):
        self.found("route_when_off", {"features.py": ("        if enabled(feature):\n", "        if feature == 'voice' or enabled(feature):\n")}, "although the switch is off", on=False)


class MutantsOfTheAnswers(unittest.TestCase):
    """The same judgement on the answers of the probe: copies with one fault each."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw voice dormant mut ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        build_template(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def mutant(self, name: str, changes: dict[str, tuple[str, str]], *, switch: bytes | None = b"voice\n") -> Run:
        root = self.scratch / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel, (old, new) in changes.items():
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"the fault for {name} does not fit {rel} any more (the text must occur once): {old!r}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return Run(name, root, self.template, self.scratch, switch=switch)

    def test_a_changed_answer_of_a_built_in_route_is_found(self):
        run = self.mutant("changed_answer", import_fault('__import__("gazewake.routes", fromlist=["MESSAGES"]).MESSAGES[404] = "Not found at all."'))
        problems = judge_on(self.off, run)
        self.assertTrue(any(p.startswith("GET no/such/page:") and "differs from the baseline" in p for p in problems), problems)

    def test_a_route_that_is_not_the_features_is_found(self):
        run = self.mutant("extra_route", {"api_voice.py": ('@route("GET", BASE)\n', '@route("GET", r"api/not_the_feature")\ndef _x(req):\n    return Response.json({})\n\n\n@route("GET", BASE)\n')})
        problems = judge_on(self.off, run)
        self.assertTrue(any("routes that were added" in p for p in problems), problems)

    def test_a_folder_made_in_the_home_folder_when_the_module_loads_is_found_in_the_probe_too(self):
        run = self.mutant("folder_at_import", import_fault('__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "voice"), exist_ok=True)'))
        problems = judge_on(self.off, run)
        self.assertTrue(any("made or changed" in p for p in problems), problems)

    def test_a_sound_file_that_is_touched_is_found(self):
        run = self.mutant("touches_the_file", import_fault('import glob as _g, os as _o\nfor _p in _g.glob(_o.path.join(_o.environ["GAZEWAKE_HOME"], "..", "world", "SampleWalks", "*", "*", "eyetracker", "voice", "*.wav")):\n    with open(_p, "ab") as _f:\n        _f.write(b"x")'))
        problems = judge_on(self.off, run)
        self.assertTrue(any("was changed" in p for p in problems), problems)

    def test_the_real_tree_passes_the_same_judges(self):
        self.assertEqual(judge_off(self.off), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
