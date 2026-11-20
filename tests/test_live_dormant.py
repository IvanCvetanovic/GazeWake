"""Dormancy of the Live feature (planned release 0.11.0): an OPTIONAL feature that is off until the owner switches it on (GAZEWAKE_FEATURES, or features.txt in GazeWake's own
folder). Exit criterion (6) of the phase, in fresh `python -I` processes: when it is off there is no route, no feature name, no console line, no module imported, no thread, no
socket, no exit hook and no file or folder made; when it is on (by the environment variable, by features.txt in any of its spellings, by both) it registers itself quietly and
STILL makes nothing, starts nothing and reads nothing until the first request (live.json is read on the first request, never at import: an audit hook sees every open()); and the
answers of EVERY route that existed before are the same bytes with the feature on as with it off, apart from the one name in the list `features`.

EVERYTHING HERE IS MADE UP. The exports and the database are written by this test (tests/synthetic.py); no real recording and no real live.json was used or exists in the pilot
data. What is proven is a property of the program, not of any real file.

HOW THE COMPARISON IS BUILT. It reuses the probe of tests/test_dormant_phase4.py: the same test file runs as a small program (`--probe`) in a fresh Python process, starts a real
server over two made-up recordings, asks it a fixed list of about 100 requests (every route that existed before this phase, reads and the writes that change nothing or that the
test itself undoes) and writes the answers to a file; the parent compares the files. The only difference between the two worlds is a file `features.txt` that names `live` (the probe
takes the switch from the home folder; the environment variable is tested separately below, in plain child processes). Recording ids and the secret address are random per run: the
probe writes them as <rid1>, <rid2> and <token>.
WHAT THIS DOES NOT PROVE: the comparison shares every other line of the working tree between the two runs, so an edit of some OTHER shared file (session.py, server.py ...) for the
feature cannot show up here; the person who runs the phase does a one-off run against `git archive HEAD gazewake` (read-only for git) with the probe's `--root`.
THE FRONT-END FILES. With the switch off the static route answers 404 for every file of the feature (the tab's script, its chart script and its style sheet): class StaticFiles starts a
real server in a fresh process, with and without the switch, and asks for each of them (also with the letter case changed and a letter written as %xx). The files of the tab are
searched for in the web folder by name, so that a page file that the table of features.py does not know fails here instead of being served with the switch off.

THE CHECKS CAN FAIL. Every judgement goes through a judge function; the tests assert that they find nothing in the real tree AND that they find the right thing in copies of the package
with one deliberate fault each (a printed line at import, a line on the console, a folder made at import, a thread, a socket, a read of live.json, an exit hook, a changed answer of a
built-in route, a leaked feature name, a module that is imported although the switch is off). A CONTROL pair of runs of the same code shows that nothing but the random ids differs
between two runs, and a control child that makes its first request shows that the audit hook does see the read of live.json.
Run:  python -I -B -X utf8 tests/test_live_dormant.py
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
from gazewake import features  # noqa: E402

PROBE = Path(P4.__file__).resolve()
UTF8_BOM = b"\xef\xbb\xbf"
SID = "20231114-221320"
# every live route as a (method, address) pair that the table must answer when the feature is on, and what routes.methods_for says for the address
LIVE_PATHS = {
    "api/live/status": ("GET", "HEAD"),
    "api/live/reload": ("POST",),
    "api/live/poll": ("POST",),
    "api/live/sources/demo/start": ("POST",),
    "api/live/sources/demo/stop": ("POST",),
    "api/live/record/start": ("POST",),
    "api/live/record/stop": ("POST",),
    "api/live/sessions": ("GET", "HEAD"),
    f"api/live/sessions/{SID}": ("GET", "HEAD"),
    f"api/live/sessions/{SID}/rebuild": ("POST",),
}
LIVE_PATTERNS = sorted([r"api/live/status", r"api/live/reload", r"api/live/poll", r"api/live/record/start", r"api/live/record/stop", r"api/live/sources/(?P<sid>[^/]{1,100})/start",
                        r"api/live/sources/(?P<sid>[^/]{1,100})/stop", r"api/live/sessions", r"api/live/sessions/(?P<xid>[^/]{1,100})", r"api/live/sessions/(?P<xid>[^/]{1,100})/rebuild"])
# the modules that importing the feature brings in (the page can ask for the pure ones only through api_live); the adapters are imported by nothing until an adapter kind is started
MODULES = ["gazewake.api_live", "gazewake.live", "gazewake.live_hub", "gazewake.live_recorder", "gazewake.live_sources"]
# the routes of the second halves of Phase 4 that the probe of tests/test_dormant_phase4.py does not ask when the tree is run as shipped (that test says so itself: its baseline cuts
# them out); they exist with the switch off as well and are not the concern of this feature
UNASKED = sorted([r"api/rec/(?P<rid>[0-9a-f]{16})/aoi/imported", r"api/rec/(?P<rid>[0-9a-f]{16})/clap/match", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/candidates",
                  r"api/rec/(?P<rid>[0-9a-f]{16})/physio/eda", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/ibi"])
LIVE_JSON = {"version": 1, "sources": [{"id": "demo", "kind": "simulated", "label": "Made-up wave", "rate_hz": 10,
                                         "channels": [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 1, "amplitude": 1, "offset": 0}]}]}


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
events = []                                    # what the interpreter itself reports (an audit hook): sockets, files opened for writing, a read of live.json, folders, processes


def hook(name, args):
    if name in ("socket.__new__", "socket.bind", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "subprocess.Popen", "os.mkdir", "os.rename", "os.remove", "os.rmdir",
                "shutil.rmtree", "os.startfile"):
        events.append(name)
    elif name == "open":
        try:
            path = os.fsdecode(args[0])
        except (TypeError, ValueError):
            return
        mode = str(args[1])
        if os.path.basename(path).lower().startswith("live.json"):
            events.append("open live.json " + mode)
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
report = {"enabled": features.enabled("live"), "features": sorted(routes.FEATURES), "methods": {p: list(routes.methods_for(p)) for p in paths},
          "modules": sorted(m for m in sys.modules if m.startswith("gazewake.live") or m == "gazewake.api_live"), "network": network,
          "patterns": sorted(r.regex.pattern for r in routes._ROUTES if "api/live" in r.regex.pattern)}
report["threads_at_import"] = sorted(t.name for t in threading.enumerate() if t.name != "MainThread")
report["events_at_import"] = list(events)
report["atexit_at_import"] = atexit._ncallbacks() - atexit_before
if touch and "gazewake.api_live" in sys.modules:                                  # the first request: what the program does when the page asks for the status
    from gazewake import api_live
    doc = api_live.current().status_doc()
    report["touch"] = {"state": doc["config"]["state"], "sources": [s["id"] for s in doc["sources"]], "threads": sorted(t.name for t in threading.enumerate() if t.name != "MainThread"),
                       "events": events[len(report["events_at_import"]):], "atexit": atexit._ncallbacks() - atexit_before}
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
        if "live" not in report["features"]:
            problems.append("the feature name is not registered")
        elif base_features is not None and (set(report["features"]) - set(base_features) - {"live"}) - set(features.OPTIONAL_FEATURES):
            problems.append(f"the feature names differ by more than 'live' (and another optional feature that was switched on as well): {sorted(set(report['features']) ^ set(base_features))}")
        if report["modules"] != MODULES:
            problems.append(f"the modules that were imported are {report['modules']}, not {MODULES}")
        if report["patterns"] != LIVE_PATTERNS:
            problems.append(f"the routes are {report['patterns']}")
        if {p: tuple(m) for p, m in report["methods"].items()} != LIVE_PATHS:
            problems.append("the methods of the routes are not the expected ones")
    else:
        if report["enabled"]:
            problems.append("the switch says on")
        if "live" in report["features"]:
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
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(root), json.dumps(sorted(LIVE_PATHS)), "touch" if touch else ""], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=180)
    if r.returncode != 0:
        raise AssertionError(f"the child ended with code {r.returncode}: {r.stderr[-600:]}")
    lines = r.stdout.strip().splitlines()
    return json.loads(lines[-1]), r.stderr, chr(10).join(lines[:-1]), tree(base) != before


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_live_dormant_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"


class Children(Scratch):
    def run_child(self, env_changes=None, root=ROOT, touch=False):
        return spawn(self.base, env_changes, root, touch)

    def with_file(self, data, live_json=True):
        self.home.mkdir(exist_ok=True)
        (self.home / "features.txt").write_bytes(data)
        if live_json:
            (self.home / "live.json").write_text(json.dumps(LIVE_JSON), encoding="utf-8")        # a file that must NOT be read at import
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
        self.assertFalse((self.home / "live").exists())

    def test_the_other_optional_features_do_not_switch_it_on(self):
        for label, env, data in (("the variable names the others", {"GAZEWAKE_FEATURES": "stimulus, face, voice"}, None), ("the file names the others", None, b"stimulus\nface\nvoice\n"),
                                 ("a comment", None, b"# live\n"), ("a longer word", None, b"live2 lives alive live_x livestream\n"), ("a built-in name", None, b"aoi\nstats\nsurvey\nclap_sync\n")):
            with self.subTest(label):
                self.assert_off(self.run_child(env if env is not None else self.with_file(data)))

    def test_a_missing_localappdata_and_a_network_folder_are_quiet_and_off(self):
        self.assert_off(self.run_child({"LOCALAPPDATA": ""}))
        for odd in ("\\\\gazewake-test.invalid\\share\\home", "//gazewake-test.invalid/share/home"):
            self.assert_off(self.run_child({"GAZEWAKE_HOME": odd}))

    def test_a_damaged_odd_or_misplaced_file_is_quiet_and_off(self):
        for label, data in {"random bytes": bytes(range(256)), "not UTF-8": b"live\n\x80\x81\n", "UTF-16 cut in the middle": utf16("live")[:-1], "NUL bytes": b"live\x00\x00\x00",
                            "too large": b"live " * 5000, "empty": b"", "a lonely BOM": UTF8_BOM}.items():
            with self.subTest(label):
                self.assert_off(self.run_child(self.with_file(data)))
        (self.home / "features.txt").unlink()
        (self.home / "features.txt").mkdir()                                                          # a folder where the file should be
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))

    # ---- on
    def test_the_environment_variable_switches_it_on_quietly_in_any_spelling(self):
        base = self.off_features()
        for text in ("live", "Live", " LIVE ", "stimulus;live", "face,voice,live", "live # not stimulus\n"):
            with self.subTest(text):
                self.assert_on(self.run_child({"GAZEWAKE_FEATURES": text}), base)
        self.assertFalse((self.home / "live").exists())

    def test_the_same_file_in_every_spelling_switches_it_on_quietly(self):
        base = self.off_features()
        text = "# the owner's switch\r\nLive\r\n  VOICE  # comment\r\n"
        for label, data in {"plain": text.encode(), "utf-8 BOM": UTF8_BOM + text.encode(), "utf-16 LE BOM": utf16(text), "utf-16 BE BOM": utf16(text, "be"),
                            "utf-16 without BOM": utf16(text, "le", False)}.items():
            with self.subTest(label):
                self.assert_on(self.run_child(self.with_file(data)), base)

    def test_the_file_in_the_default_place_under_localappdata_and_both_switches_together(self):
        base = self.off_features()
        local = self.base / "local"
        (local / "GazeWake").mkdir(parents=True)
        (local / "GazeWake" / "features.txt").write_bytes(UTF8_BOM + b"live")
        self.assert_on(self.run_child({"LOCALAPPDATA": str(local)}), base)
        self.assert_on(self.run_child({**self.with_file(b"live"), "GAZEWAKE_FEATURES": "live"}), base)
        self.assert_on(self.run_child({**self.with_file(b"stimulus"), "GAZEWAKE_FEATURES": "live"}), base)       # one of the two places is enough
        self.assert_on(self.run_child({**self.with_file(b"live"), "GAZEWAKE_FEATURES": "stimulus"}), base)
        self.assertFalse((local / "GazeWake" / "live").exists())

    def test_on_with_a_home_folder_that_does_not_exist_makes_no_folder(self):
        never = self.base / "never_made"
        self.assert_on(self.run_child({"GAZEWAKE_HOME": str(never), "GAZEWAKE_FEATURES": "live"}), self.off_features())
        self.assertFalse(never.exists())

    def test_every_on_case_has_a_matching_off_case(self):
        """The on checks above would pass for a reader that never looked at the file; these two differ in the file only."""
        on = self.run_child(self.with_file(b"live"))
        off = self.run_child(self.with_file(b"# live is only a comment here\n"))
        self.assertNotEqual(on[0]["features"], off[0]["features"])
        self.assertEqual(sorted(set(on[0]["features"]) - set(off[0]["features"])), ["live"])
        self.assertEqual(sorted(set(off[0]["features"]) - set(on[0]["features"])), [])

    # ---- on, and not yet asked
    def test_live_json_is_read_on_the_first_request_and_not_before_and_the_first_request_starts_nothing(self):
        env = self.with_file(b"live")
        env["GAZEWAKE_FEATURES"] = "live"
        idle = self.run_child(env)
        self.assertEqual(idle[0]["events_at_import"], [], "live.json was read (or something was made) when the module was imported")
        asked = self.run_child(env, touch=True)
        self.assertEqual(judge_child(asked, on=True), [])
        t = asked[0]["touch"]
        self.assertEqual((t["state"], t["sources"], t["threads"], t["atexit"]), ("ok", ["demo"], [], 0))
        self.assertEqual(len(t["events"]), 1, "the first request reads live.json (once, for reading only) and does nothing else: no socket, no folder, no file")
        self.assertTrue(t["events"][0].startswith("open live.json ") and not any(c in t["events"][0].split()[-1] for c in "wax+"), t["events"])
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["features.txt", "live.json"])

    def test_the_first_request_of_a_pc_without_live_json_or_without_a_home_folder_reads_nothing_and_makes_nothing(self):
        env = {"GAZEWAKE_FEATURES": "live", "GAZEWAKE_HOME": str(self.base / "never_made")}
        asked = self.run_child(env, touch=True)
        self.assertEqual(judge_child(asked, on=True), [])
        self.assertEqual((asked[0]["touch"]["state"], asked[0]["touch"]["sources"], asked[0]["touch"]["threads"]), ("missing", [], []))
        self.assertFalse((self.base / "never_made").exists())
        self.home.mkdir()
        asked = self.run_child({**env, "GAZEWAKE_HOME": str(self.home)}, touch=True)
        self.assertEqual((judge_child(asked, on=True), asked[0]["touch"]["state"], sorted(p.name for p in self.home.iterdir())), ([], "missing", []))

    # ---- a module that cannot be loaded
    def test_a_live_module_that_cannot_be_imported_costs_one_plain_line_and_takes_its_routes_with_it(self):
        root = self.base / "root"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        path = root / "gazewake" / "api_live.py"
        path.write_text(path.read_text(encoding="utf-8") + "\nraise ValueError('details that must not reach the console: C:/some/folder')\n", encoding="utf-8", newline="")
        report, err, out, changed = self.run_child({"GAZEWAKE_FEATURES": "live"}, root=root)
        self.assertEqual(err, "GazeWake: the feature 'api_live' could not be loaded (ValueError); the rest works.\n")
        self.assertEqual((out, changed), ("", False))
        self.assertNotIn("live", report["features"], "a name that stayed behind would keep the tab of a feature whose routes answer 404")
        self.assertEqual(report["patterns"], [])
        self.assertEqual(report["methods"], {p: [] for p in LIVE_PATHS})
        self.assertIn("metrics", report["features"])                                                   # the rest works
        self.assertIn("survey", report["features"])


# =====================================================================================================================
# B. the answers of every route that existed before, with the feature off and on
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
            (self.home / "live.json").write_text(json.dumps(LIVE_JSON), encoding="utf-8")      # ... and a live.json that nothing may touch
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
    """(headers, body, problem) of a session answer with the name `live` taken out of `features`, written the way the server writes JSON (compact, ASCII). The problem
    is not empty when the answer is not in that form."""
    raw = body_of(answer)
    doc = json.loads(raw)
    if json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8") != raw:
        return answer["headers"], raw, "the session answer is not in the server's own JSON form"
    doc["features"] = [f for f in doc["features"] if f != "live"]
    return {k: v for k, v in answer["headers"].items() if k != "content-length"}, json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8"), ""


def quiet(run: Run) -> list[str]:
    problems = []
    for name, got in (("stdout", run.stdout), ("stderr", run.stderr)):
        if got:
            problems.append(f"{run.name}: the server and the requests printed on {name}: {got[:160]!r}")
    if run.code != 0:
        problems.append(f"{run.name}: the probe ended with code {run.code}")
    return problems


def judge_off(run: Run) -> list[str]:
    """What is wrong with a run that has the switch OFF (an empty list: nothing): not a trace of the feature."""
    problems = quiet(run)
    if "live" in run.features:
        problems.append("the feature name is registered although the switch is off")
    odd = sorted(p for p in run.data["routes"] if "api/live" in p)
    if odd:
        problems.append(f"routes of the feature exist although the switch is off: {odd[:3]}")
    if any(k.startswith("home/live") for k in run.created()):
        problems.append("a file or folder of the feature was made")
    if sorted(run.data["uncovered"]) != UNASKED:
        problems.append(f"the routes that the probe never asks are not the five known ones: {run.data['uncovered'][:8]}")
    return problems


def judge_on(base: Run, run: Run) -> list[str]:
    """What is wrong with `run` (switch ON) when it is compared with `base` (switch OFF, the same code)."""
    problems = quiet(run)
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
    if added != ["live"] or lost:
        problems.append(f"the feature names differ by {added} (only ['live'] may be added), missing {lost}")
    base_made, run_made = {k: v for k, v in base.created().items() if k != "home/live.json"}, {k: v for k, v in run.created().items() if k != "home/live.json"}
    if {k for k in run_made if k.startswith("home/live") and k != "home/live.json"}:
        problems.append("the files and folders made or changed differ from the baseline: a file or folder of the feature was made")
    elif run_made != base_made:
        odd = sorted(set(run_made) ^ set(base_made))[:5] or sorted(k for k in run_made if run_made[k] != base_made.get(k))[:5]
        problems.append(f"the files and folders made or changed differ from the baseline: {odd}")
    new = sorted(set(run.data["routes"]) - set(base.data["routes"]))
    if new != LIVE_PATTERNS:
        problems.append(f"the routes that were added are not exactly those of the feature: {new}")
    if set(base.data["routes"]) - set(run.data["routes"]):
        problems.append("a route of the baseline is gone")
    return problems


class Probes(unittest.TestCase):
    """The real tree with the switch off (twice) and on (twice), on the same made-up world."""
    scratch = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw live dormant ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        cls.written = P4.build_world(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)
        cls.off2 = Run("off2", ROOT, cls.template, cls.scratch)
        cls.on = Run("on", ROOT, cls.template, cls.scratch, switch=b"live\n")
        cls.on2 = Run("on2", ROOT, cls.template, cls.scratch, switch=UTF8_BOM + b"# the owner's switch\r\nLive\r\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # ---- the comparison itself must mean something
    def test_the_probe_ran_and_asked_a_lot(self):
        for run in (self.off, self.off2, self.on, self.on2):
            self.assertEqual((run.code, run.stdout, run.stderr), (0, "", ""), run.name)
            self.assertGreater(len(run.answers), 85, run.name)
        statuses = {a["status"] for a in self.off.answers.values()}
        self.assertTrue({200, 400, 404} <= statuses, statuses)                   # answers of every kind are compared: pages, data, files, refusals
        self.assertEqual(self.off.answers["GET rec1 session"]["status"], 200)
        self.assertIn(200, {a["status"] for l, a in self.off.answers.items() if l.startswith("POST stats compare")})
        self.assertIn("GET survey list", self.off.answers)                       # the newest built-in features are in the comparison too

    def test_two_runs_of_the_same_code_give_the_same_answers(self):
        """CONTROL: nothing but the random ids and the secret address differs between two runs of the same code (they are written as <rid1>, <rid2> and <token>); a comparison
        of the switch off with the switch on is worth something only if this holds."""
        for one, two in ((self.off, self.off2), (self.on, self.on2)):
            odd = [label for label in one.answers if one.answers[label] != two.answers.get(label)]
            self.assertEqual(odd, [], f"{one.name} against {two.name}: answers that differ without any change of the code")
            self.assertEqual(one.created(), two.created())
            self.assertEqual(one.features, two.features)

    def test_the_probe_asked_every_route_that_existed_before(self):
        self.assertEqual(sorted(self.off.data["uncovered"]), UNASKED, "a route that exists with the switch off and that this test never asks: add a request to probe_main of test_dormant_phase4.py")
        self.assertEqual(sorted(self.on.data["uncovered"]), sorted(UNASKED + LIVE_PATTERNS), "with the switch on exactly the routes of the feature are not asked by the probe either")

    # ---- off
    def test_with_the_switch_off_there_is_no_trace_of_the_feature(self):
        self.assertEqual(judge_off(self.off), [])
        self.assertEqual(judge_off(self.off2), [])
        for rec in ("rec1", "rec2"):
            self.assertNotIn("live", json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])
        self.assertEqual([k for k in self.off.after if "live" in k.lower()], [])

    # ---- on
    def test_with_the_switch_on_every_existing_answer_is_the_same_bytes_apart_from_the_list_of_features(self):
        self.assertEqual(judge_on(self.off, self.on), [])
        self.assertEqual(judge_on(self.off, self.on2), [])

    def test_the_session_lists_exactly_one_more_name(self):
        self.assertEqual(sorted(set(self.on.features) - set(self.off.features)), ["live"])
        self.assertEqual(set(self.off.features) - set(self.on.features), set())
        for rec in ("rec1", "rec2"):
            shown = json.loads(body_of(self.on.answers[f"GET {rec} session"]))["features"]
            self.assertIn("live", shown)
            self.assertEqual(sorted(set(shown) - {"live"}), json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])

    def test_nothing_was_printed_and_no_file_was_made_that_the_switch_off_does_not_make_too_and_live_json_was_not_touched(self):
        for run in (self.off, self.on, self.on2):
            self.assertEqual((run.stdout, run.stderr), ("", ""), run.name)
        self.assertEqual({k: v for k, v in self.on.created().items() if k != "home/live.json"}, self.off.created())
        self.assertEqual([k for k in self.on.after if k.startswith("home/live") and k != "home/live.json"], [])         # not a folder, not a file: reading and refusing make nothing
        for rel, state in self.on.before.items():                                           # the made-up world itself, and the owner's two files, are only read
            if rel.startswith("world/") or rel in ("home/features.txt", "home/live.json"):
                self.assertEqual(self.on.after.get(rel), state, rel)
        self.assertEqual((self.on.home / "features.txt").read_bytes(), b"live\n")
        self.assertEqual(json.loads((self.on.home / "live.json").read_text(encoding="utf-8")), LIVE_JSON)

    # ---- the judges themselves
    def test_the_judges_find_a_difference_when_there_is_one(self):
        """The same answers with one byte changed, a printed line, a made folder, a leaked name, a missing name: all found (no package copy needed)."""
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
        self.assertTrue(any("printed on stderr" in p for p in judge_on(self.off, clone(self.on, stderr="hello\n"))))
        made = clone(self.on)
        made.after = {**made.after, "home/live": "dir"}
        self.assertTrue(any("made or changed" in p for p in judge_on(self.off, made)))
        other = clone(self.on)
        other.after = {**other.after, "home/other": "dir"}
        self.assertTrue(any("made or changed" in p for p in judge_on(self.off, other)))
        leak = clone(self.on)
        leak.data["features"] = leak.data["features"] + ["survey_x"]
        self.assertTrue(any("feature names differ" in p for p in judge_on(self.off, leak)))
        gone = clone(self.on)
        gone.data["features"] = [f for f in gone.data["features"] if f != "live"]
        self.assertTrue(any("feature names differ" in p for p in judge_on(self.off, gone)))
        session = clone(self.on)
        doc = json.loads(body_of(session.answers["GET rec1 session"]))
        doc["notes"] = ["an added sentence"]
        session.data["answers"]["GET rec1 session"]["body"] = base64.b64encode(json.dumps(doc, separators=(",", ":")).encode("utf-8")).decode("ascii")
        self.assertTrue(any("more than the list of features" in p for p in judge_on(self.off, session)))
        status = clone(self.on)
        status.data["answers"]["GET rec2 stats"]["status"] = 500
        self.assertTrue(any("status differs" in p for p in judge_on(self.off, status)))
        extra_route = clone(self.on)
        extra_route.data["routes"] = extra_route.data["routes"] + ["api/something_else"]
        self.assertTrue(any("routes that were added" in p for p in judge_on(self.off, extra_route)))
        # the off judge
        self.assertEqual(judge_off(clone(self.off)), [])
        self.assertTrue(any("registered" in p for p in judge_off(clone(self.on))))
        self.assertTrue(any("routes of the feature exist" in p for p in judge_off(clone(self.on))))
        self.assertTrue(any("printed on stdout" in p for p in judge_off(clone(self.off, stdout="x\n"))))
        folder = clone(self.off)
        folder.after = {**folder.after, "home/live": "dir"}
        self.assertTrue(any("file or folder of the feature" in p for p in judge_off(folder)))


# =====================================================================================================================
# C. the files of the front end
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


def live_files(web: Path = WEB) -> list[str]:
    """Every file below the web folder whose name, or whose folder's name, holds 'live' (the test pages of web/selftest are served only to a server in self-test mode and are not the
    concern of the switch)."""
    out = []
    for p in sorted(web.rglob("*")):
        rel = p.relative_to(web).as_posix()
        if p.is_file() and "live" in rel.lower() and not rel.startswith("selftest/"):
            out.append(rel)
    return out


class StaticFiles(Scratch):
    """With the switch off the static route does not serve a single file of the feature; with it on, it serves them all. A real server over no recording, in a fresh process."""

    def ask(self, features_value: str | None, names: list[str], root=ROOT) -> dict:
        home = self.base / ("home_" + str(features_value or "off") + "_" + root.name)
        (home / "notes").mkdir(parents=True, exist_ok=True)
        env = clean_environment({"GAZEWAKE_FEATURES": features_value} if features_value else {})
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", STATIC_CHILD, str(root), str(home), json.dumps(names)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, cwd=self.base, env=env, timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout)

    def names(self, extra=()) -> list[str]:
        out = sorted(set(live_files()) | set(features.OPTIONAL_FEATURE_STATIC["live"]) | set(extra))
        out += [n.upper() for n in out] + [n.title() for n in out]                          # NTFS ignores the letter case: the gate must too
        out += ["js%2Flive.js", "css%2Flive.css", "%6Civechart.js", "js/%6Cive.js", "js/livechart.js"]
        return sorted(set(out)) + ["js/analysis.js", "js/annotations.js", "css/app.css"]

    @staticmethod
    def is_live(n: str) -> bool:
        low = n.lower()
        return "live" in low or "%6c" in low

    def judge(self, off: dict, on: dict, names: list[str], root: Path = ROOT) -> list[str]:
        """What is wrong with the answers of the program without and with the switch (an empty list: nothing)."""
        problems = []
        if "live" in off["features"]:
            problems.append("the program without the switch lists the feature")
        if "live" not in on["features"]:
            problems.append("the program with the switch does not list the feature")
        web = root / "gazewake" / "web"
        for n in names:
            if self.is_live(n):
                if off["answers"][n][0] != 404:
                    problems.append(f"without the switch {n} is answered {off['answers'][n][0]}")
                from urllib.parse import unquote
                exists = (web / unquote(n)).is_file()
                want = 200 if exists else 404
                if on["answers"][n][0] != want:
                    problems.append(f"with the switch {n} is answered {on['answers'][n][0]}, not {want}")
            elif off["answers"][n][0] != 200 or on["answers"][n] != off["answers"][n]:
                problems.append(f"{n}, a file of the program that is not the feature's, is answered differently ({off['answers'][n]} and {on['answers'][n]})")
        return problems

    def test_the_table_knows_every_file_of_the_tab_that_exists_and_gates_it_in_any_spelling(self):
        """The folder is searched, so that a new file with 'live' in its name that the table of features.py does not know fails here instead of being served with the switch off."""
        for rel in live_files():
            self.assertTrue(features.static_off(rel, set()), f"{rel} is a page file of the Live tab that features.OPTIONAL_FEATURE_STATIC['live'] does not list")
        for rel in features.OPTIONAL_FEATURE_STATIC["live"]:
            self.assertTrue(features.static_off(rel, set()), rel)
            self.assertTrue(features.static_off(rel.upper(), set()), rel)
            self.assertTrue(features.static_off("/" + rel.replace("/", "\\"), set()), rel)
            self.assertFalse(features.static_off(rel, {"live"}), rel)
            self.assertTrue(features.static_off(rel, {"stimulus"}), "the switch of another feature must not open this one's files")
        for other in ("js/analysis.js", "css/app.css", "index.html", "js/livelier.js", "live.html", "livex/page.html", "selftest/live.js"):
            self.assertFalse(features.static_off(other, set()), other)
        self.assertTrue(features.static_off("js/stimulus.js", set()), "the files of the other optional feature are still gated")
        self.assertIn("live", features.OPTIONAL_FEATURE_MODULES)
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES["live"], "gazewake.api_live")

    def test_without_the_switch_every_file_of_the_feature_is_404_and_with_it_every_file_that_exists_is_there(self):
        names = self.names()
        off, on = self.ask(None, names), self.ask("live", names)
        self.assertEqual(self.judge(off, on, names), [])
        for n in features.OPTIONAL_FEATURE_STATIC["live"]:
            self.assertEqual(off["answers"][n][0], 404, n)

    def planted_root(self, name: str) -> Path:
        """A copy of the package in which every file the table names exists (a made-up one-line file each), whatever the tab's author has written so far."""
        root = self.base / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel in features.OPTIONAL_FEATURE_STATIC["live"]:
            path = root / "gazewake" / "web" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("/* a made-up file of the Live tab */\n", encoding="utf-8", newline="")
        return root

    def copy_with(self, name: str, changes) -> Path:
        root = self.planted_root(name)
        for rel, old, new in changes:
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"the fault for {name} does not fit {rel} any more: {old!r}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return root

    def test_every_file_the_table_names_is_404_without_the_switch_and_served_with_it_when_it_exists(self):
        root = self.planted_root("plain")
        names = self.names()
        off, on = self.ask(None, names, root), self.ask("live", names, root)
        self.assertEqual(self.judge(off, on, names, root), [])
        for rel in features.OPTIONAL_FEATURE_STATIC["live"]:
            self.assertEqual((off["answers"][rel][0], on["answers"][rel][0]), (404, 200), rel)

    def test_the_judgement_finds_a_gate_that_lets_the_files_through(self):
        on_the_file = "if _features.static_off(p.relative_to(web).as_posix(), routes.FEATURES):"
        on_the_name = "if _features.static_off(name, routes.FEATURES):"
        for name, changes in (
                ("never_off", [("features.py", "        if feature in on:\n            continue\n", "        continue\n")]),
                ("no_sheet", [("features.py", ', "css/live.css")', ')')]),
                ("no_script", [("features.py", '"live": ("js/live.js", ', '"live": (')]),
                ("no_gate_in_the_server", [("server.py", on_the_file, "if False:"), ("server.py", on_the_name, "if False:")]),
        ):
            with self.subTest(name):
                root = self.copy_with(name, changes)
                names = self.names()
                off, on = self.ask(None, names, root), self.ask("live", names, root)
                self.assertTrue(self.judge(off, on, names, root), f"the fault {name} was not found")
        for name, changes in (("one_of_the_two_checks_is_enough_for_the_address", [("server.py", on_the_file, "if False:")]),
                              ("one_of_the_two_checks_is_enough_for_the_file", [("server.py", on_the_name, "if False:")])):
            with self.subTest(name):                       # each of the two checks of the server alone stops every spelling that names a file: removing one changes no answer
                root = self.copy_with(name, changes)
                names = self.names()
                self.assertEqual(self.judge(self.ask(None, names, root), self.ask("live", names, root), names, root), [])


# =====================================================================================================================
# D. the same judgement on copies of the package with ONE deliberate fault each
# =====================================================================================================================
def import_fault(code: str) -> dict:
    """A fault in api_live.py that runs when the module is imported: `code` follows the line that registers the feature."""
    return {"api_live.py": ('\nfeature("live")\n', '\nfeature("live")\n' + code + "\n")}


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
        (home / "live.json").write_text(json.dumps(LIVE_JSON), encoding="utf-8")                 # a file that nothing may read at import
        return spawn(self.base, {"GAZEWAKE_HOME": str(home), **({"GAZEWAKE_FEATURES": "live"} if on else {})}, root, touch)

    def found(self, name: str, changes, word: str, *, on: bool = True):
        problems = judge_child(self.child(self.mutant(name, changes), on=on), on=on)
        self.assertTrue(any(word in p for p in problems), f"the fault {name} was not found by the word {word!r}: {problems}")

    def test_the_real_tree_passes_the_same_judges(self):
        self.assertEqual(judge_child(self.child(ROOT), on=True), [])
        self.assertEqual(judge_child(self.child(ROOT, on=False), on=False), [])

    def test_a_line_printed_when_the_module_loads_is_found(self):
        self.found("print_at_import", import_fault('print("live is here")'), "printed something")

    def test_a_line_on_the_console_when_the_module_loads_is_found(self):
        self.found("stderr_at_import", import_fault('import sys\nprint("x", file=sys.stderr)'), "printed something")

    def test_a_folder_made_when_the_module_loads_is_found(self):
        self.found("folder_at_import", import_fault('__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "live"), exist_ok=True)'),
                   "created or changed")

    def test_a_thread_started_when_the_module_loads_is_found(self):
        self.found("thread_at_import", import_fault('_t = __import__("threading")\n_t.Thread(target=_t.Event().wait, name="gazewake-live-x", daemon=True).start()'), "a thread exists")

    def test_a_socket_made_when_the_module_loads_is_found(self):
        self.found("socket_at_import", import_fault('__import__("socket").socket().close()'), "interpreter reported")

    def test_a_read_of_live_json_when_the_module_loads_is_found(self):
        self.found("read_at_import", import_fault('open(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "live.json"), "rb").close()'), "interpreter reported")

    def test_an_exit_hook_registered_when_the_module_loads_is_found(self):
        self.found("exit_hook_at_import", import_fault('__import__("atexit").register(lambda: None)'), "exit hook")

    def test_a_second_leaked_feature_name_is_found(self):
        root = self.mutant("leaked_name", import_fault('feature("live_extra")'))
        problems = judge_child(self.child(root), on=True, base_features=self.off_features())
        self.assertTrue(any("feature names differ" in p for p in problems), problems)

    def off_features(self):
        return self.child(ROOT, on=False)[0]["features"]

    def test_a_module_that_is_imported_although_the_switch_is_off_is_found(self):
        """The switch is read in features._optional_modules_on(); a copy that imports every optional module whatever the switch says shows the trace of the feature."""
        self.found("always_on", {"features.py": ("        if enabled(feature):\n", "        if True:\n")}, "although the switch is off", on=False)

    def test_a_folder_made_by_the_first_request_is_found(self):
        """The control of the first request: a copy whose service makes a folder when it is made (on the first request) is seen by the touch child."""
        root = self.mutant("folder_at_first_request", {"api_live.py": ("        self.hub.add_listener(self._on_event)\n", "        self.hub.add_listener(self._on_event)\n"
                                                                                                                              "        __import__('os').makedirs(self.home / 'live', exist_ok=True)\n")})
        result = self.child(root, touch=True)
        self.assertTrue(result[3], "the folder made by the first request was not seen")


class MutantsOfTheAnswers(unittest.TestCase):
    """The same judgement on the answers of the probe: copies with one fault each."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw live dormant mut ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        P4.build_world(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def mutant(self, name: str, changes: dict[str, tuple[str, str]], *, switch: bytes | None = b"live\n") -> Run:
        """Copies the package, makes the changes ({file: (old text, new text)}; the old text must occur exactly once) and runs the probe on the copy."""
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

    def test_a_route_that_shadows_nothing_but_is_not_the_features_is_found(self):
        run = self.mutant("extra_route", {"api_live.py": ('@route("GET", r"api/live/status")\n', '@route("GET", r"api/not_the_feature")\ndef _x(req):\n    return Response.json({})\n\n\n@route("GET", r"api/live/status")\n')})
        problems = judge_on(self.off, run)
        self.assertTrue(any("routes that were added" in p for p in problems), problems)

    def test_a_folder_made_in_the_home_folder_when_the_module_loads_is_found_in_the_probe_too(self):
        """The probe never asks for a live route, so a folder that the feature makes shows in it only if the module makes it when it is imported."""
        run = self.mutant("folder_at_import", import_fault('__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "live"), exist_ok=True)'))
        problems = judge_on(self.off, run)
        self.assertTrue(any("made or changed" in p for p in problems), problems)

    def test_the_real_tree_passes_the_same_judges(self):
        self.assertEqual(judge_off(self.off), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
