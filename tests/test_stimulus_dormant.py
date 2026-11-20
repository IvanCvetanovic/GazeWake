"""Dormancy of the Stimulus feature (planned release 0.10.0): an OPTIONAL feature that is off until the owner switches it on (GAZEWAKE_FEATURES, or features.txt in GazeWake's
own folder). Exit criterion (1) of the phase, in fresh `python -I` processes: when it is off there is no route, no feature name, no console line, no module imported and no
file or folder made; when it is on (by the environment variable, by features.txt in any of its spellings, by both) it registers itself quietly and makes nothing until the first
run is written; and the answers of EVERY route that existed before are the same bytes with the feature on as with it off, apart from the one name in the list `features`.

EVERYTHING HERE IS MADE UP. The exports and the database are written by this test (tests/synthetic.py); no real recording and no real run log was used or exists in the pilot
data. What is proven is a property of the program, not of any real file.

HOW THE COMPARISON IS BUILT. It reuses the probe of tests/test_dormant_phase4.py: the same test file runs as a small program (`--probe`) in a fresh Python process, starts a real
server over two made-up recordings, asks it a fixed list of about 100 requests (every route that existed before this phase, reads and the writes that change nothing or that the
test itself undoes) and writes the answers to a file; the parent compares the files. The only difference between the two worlds is a file `features.txt` that names `stimulus`
(the probe takes the switch from the home folder; the environment variable is tested separately below, in plain child processes). Recording ids and the secret address are random
per run: the probe writes them as <rid1>, <rid2> and <token>.
WHAT THIS DOES NOT PROVE: the comparison shares every other line of the working tree between the two runs, so an edit of some OTHER shared file (session.py, server.py ...) for the
feature cannot show up here; the person who runs the phase does a one-off run against `git archive HEAD gazewake` (read-only for git) with the probe's `--root`.
THE FRONT-END FILES. With the switch off the static route answers 404 for every file of the feature (the presenter page and its scripts, the tab's script and the two style sheets): class
StaticFiles starts a real server in a fresh process, with and without the switch, and asks for each of them (also with the letter case changed).

THE CHECKS CAN FAIL. Every judgement goes through judge_on() or judge_off(); the tests assert that they find nothing in the real tree AND that they find the right thing in copies
of the package with one deliberate fault each (a printed line at import, a line on the console, a folder made at import, a changed answer of a built-in route, a leaked feature
name, a module that is imported although the switch is off). A CONTROL pair of runs of the same code shows that nothing but the random ids differs between two runs.
Run:  python -I -B -X utf8 tests/test_stimulus_dormant.py
"""
import base64
import contextlib
import copy
import hashlib
import io
import json
import os
import re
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
RID = "0123456789abcdef"
# every stimulus route as a (method, address) pair that the table must answer when the feature is on, and what routes.methods_for says for the address
STIMULUS_PATHS = {
    "api/stimulus/runs": ("GET", "HEAD", "POST"),
    f"api/stimulus/runs/{RID}": ("GET", "HEAD"),
    f"api/stimulus/runs/{RID}/parts/0": ("PUT",),
    f"api/stimulus/runs/{RID}/finish": ("POST",),
    f"api/stimulus/runs/{RID}/log.csv": ("GET", "HEAD"),
    f"api/stimulus/runs/{RID}/signal.csv": ("GET", "HEAD"),
    f"api/rec/{RID}/stimulus": ("GET", "HEAD", "PUT"),
    f"api/rec/{RID}/stimulus/preview": ("GET", "HEAD"),
    f"api/rec/{RID}/stimulus/anchor": ("GET", "HEAD"),
}
MODULES = ["gazewake.api_stimulus", "gazewake.stimulus", "gazewake.stimulus_store"]
# the five routes of the second halves of Phase 4 that the probe of tests/test_dormant_phase4.py does not ask when the tree is run as shipped (that test says so itself: its
# baseline cuts them out); they exist with the switch off as well and are not the concern of this feature
UNASKED = sorted([r"api/rec/(?P<rid>[0-9a-f]{16})/aoi/imported", r"api/rec/(?P<rid>[0-9a-f]{16})/clap/match", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/candidates",
                  r"api/rec/(?P<rid>[0-9a-f]{16})/physio/eda", r"api/rec/(?P<rid>[0-9a-f]{16})/physio/ibi"])
STIMULUS_PATTERNS = sorted([r"api/stimulus/runs", r"api/stimulus/runs", r"api/stimulus/runs/(?P<run>[^/]{1,100})", r"api/stimulus/runs/(?P<run>[^/]{1,100})/parts/(?P<n>[^/]{1,12})",
                            r"api/stimulus/runs/(?P<run>[^/]{1,100})/finish", r"api/stimulus/runs/(?P<run>[^/]{1,100})/log\.csv", r"api/stimulus/runs/(?P<run>[^/]{1,100})/signal\.csv",
                            r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus", r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus", r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus/anchor",
                            r"api/rec/(?P<rid>[0-9a-f]{16})/stimulus/preview"])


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
import builtins, json, os, sys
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
from gazewake import features, routes, server
print(json.dumps({"enabled": features.enabled("stimulus"), "features": sorted(routes.FEATURES), "methods": {p: list(routes.methods_for(p)) for p in paths},
                  "modules": sorted(m for m in sys.modules if "stimulus" in m), "network": network,
                  "patterns": sorted(r.regex.pattern for r in routes._ROUTES if "stimulus" in r.regex.pattern)}))
'''


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_stim_dormant_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"


class Children(Scratch):
    def run_child(self, env_changes=None, root=ROOT):
        """(what the child reported, its stderr, its stdout apart from the report). The child runs in an empty folder; TEMP points into the scratch tree."""
        cwd, temp = self.base / "cwd", self.base / "temp"
        cwd.mkdir(exist_ok=True)
        temp.mkdir(exist_ok=True)
        env = clean_environment({"TEMP": str(temp), "TMP": str(temp), **(env_changes or {})})
        before = tree(self.base)
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(root), json.dumps(sorted(STIMULUS_PATHS))], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=180)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(tree(self.base), before, "the program created or changed something on disk")
        lines = r.stdout.strip().splitlines()
        return json.loads(lines[-1]), r.stderr, "\n".join(lines[:-1])

    def with_file(self, data):
        self.home.mkdir(exist_ok=True)
        (self.home / "features.txt").write_bytes(data)
        return {"GAZEWAKE_HOME": str(self.home)}

    def assert_off(self, result):
        report, err, out = result
        self.assertEqual((err, out), ("", ""))
        self.assertFalse(report["enabled"])
        self.assertNotIn("stimulus", report["features"], "the feature name is registered although the switch is off: the tab would show")
        self.assertEqual(report["modules"], [], "a module of the feature was imported although the switch is off")
        self.assertEqual(report["patterns"], [])
        self.assertEqual(report["methods"], {p: [] for p in STIMULUS_PATHS}, "a route of the feature exists although the switch is off")
        self.assertEqual(report["network"], [], "a path on a network was handed to the file system")

    def assert_on(self, result):
        report, err, out = result
        self.assertEqual((err, out), ("", ""), "switching the feature on printed something")
        self.assertTrue(report["enabled"])
        self.assertIn("stimulus", report["features"])
        self.assertEqual(report["modules"], MODULES)
        self.assertEqual(report["patterns"], STIMULUS_PATTERNS)
        self.assertEqual({p: tuple(m) for p, m in report["methods"].items()}, STIMULUS_PATHS)
        self.assertEqual(report["network"], [])

    # ---- off
    def test_nothing_set_anywhere_is_quiet_and_off_and_makes_nothing(self):
        self.assert_off(self.run_child())
        self.home.mkdir()
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))                            # a folder without a file
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.base / "never_made")}))              # a folder that does not exist: still not made
        self.assertFalse((self.base / "never_made").exists())
        self.assertFalse((self.home / "stimulus").exists())

    def test_the_other_optional_features_do_not_switch_it_on(self):
        for label, env, data in (("the variable names the others", {"GAZEWAKE_FEATURES": "live, face, voice"}, None), ("the file names the others", None, b"live\nface\nvoice\n"),
                                 ("a comment", None, b"# stimulus\n"), ("a longer word", None, b"stimulus2 stimuli stimulus_x\n"), ("a built-in name", None, b"aoi\nstats\nsurvey\nclap_sync\n")):
            with self.subTest(label):
                self.assert_off(self.run_child(env if env is not None else self.with_file(data)))

    def test_a_missing_localappdata_and_a_network_folder_are_quiet_and_off(self):
        self.assert_off(self.run_child({"LOCALAPPDATA": ""}))
        for odd in ("\\\\gazewake-test.invalid\\share\\home", "//gazewake-test.invalid/share/home"):
            self.assert_off(self.run_child({"GAZEWAKE_HOME": odd}))

    def test_a_damaged_odd_or_misplaced_file_is_quiet_and_off(self):
        for label, data in {"random bytes": bytes(range(256)), "not UTF-8": b"stimulus\n\x80\x81\n", "UTF-16 cut in the middle": utf16("stimulus")[:-1], "NUL bytes": b"stimulus\x00\x00\x00",
                            "too large": b"stimulus " * 5000, "empty": b"", "a lonely BOM": UTF8_BOM}.items():
            with self.subTest(label):
                self.assert_off(self.run_child(self.with_file(data)))
        (self.home / "features.txt").unlink()
        (self.home / "features.txt").mkdir()                                                          # a folder where the file should be
        self.assert_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))

    # ---- on
    def test_the_environment_variable_switches_it_on_quietly_in_any_spelling(self):
        for text in ("stimulus", "Stimulus", " STIMULUS ", "live;stimulus", "face,voice,stimulus", "stimulus # not live\n"):
            with self.subTest(text):
                self.assert_on(self.run_child({"GAZEWAKE_FEATURES": text}))
        self.assertFalse((self.home / "stimulus").exists())

    def test_the_same_file_in_every_spelling_switches_it_on_quietly(self):
        text = "# the owner's switch\r\nStimulus\r\n  VOICE  # comment\r\n"
        for label, data in {"plain": text.encode(), "utf-8 BOM": UTF8_BOM + text.encode(), "utf-16 LE BOM": utf16(text), "utf-16 BE BOM": utf16(text, "be"),
                            "utf-16 without BOM": utf16(text, "le", False)}.items():
            with self.subTest(label):
                self.assert_on(self.run_child(self.with_file(data)))

    def test_the_file_in_the_default_place_under_localappdata_and_both_switches_together(self):
        local = self.base / "local"
        (local / "GazeWake").mkdir(parents=True)
        (local / "GazeWake" / "features.txt").write_bytes(UTF8_BOM + b"stimulus")
        self.assert_on(self.run_child({"LOCALAPPDATA": str(local)}))
        self.assert_on(self.run_child({**self.with_file(b"stimulus"), "GAZEWAKE_FEATURES": "stimulus"}))
        self.assert_on(self.run_child({**self.with_file(b"live"), "GAZEWAKE_FEATURES": "stimulus"}))     # one of the two places is enough
        self.assert_on(self.run_child({**self.with_file(b"stimulus"), "GAZEWAKE_FEATURES": "live"}))
        self.assertFalse((local / "GazeWake" / "stimulus").exists())

    def test_on_with_a_home_folder_that_does_not_exist_makes_no_folder(self):
        never = self.base / "never_made"
        self.assert_on(self.run_child({"GAZEWAKE_HOME": str(never), "GAZEWAKE_FEATURES": "stimulus"}))
        self.assertFalse(never.exists())

    def test_every_on_case_has_a_matching_off_case(self):
        """The on checks above would pass for a reader that never looked at the file; these two differ in the file only."""
        on = self.run_child(self.with_file(b"stimulus"))
        off = self.run_child(self.with_file(b"# stimulus is only a comment here\n"))                 # (not `live`: that one has a module now, and the names of the two would differ)
        self.assertNotEqual(on[0]["features"], off[0]["features"])
        self.assertEqual(sorted(set(on[0]["features"]) - set(off[0]["features"])), ["stimulus"])
        self.assertEqual(sorted(set(off[0]["features"]) - set(on[0]["features"])), [])

    # ---- a module that cannot be loaded
    def test_a_stimulus_module_that_cannot_be_imported_costs_one_plain_line_and_takes_its_routes_with_it(self):
        root = self.base / "root"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        path = root / "gazewake" / "api_stimulus.py"
        path.write_text(path.read_text(encoding="utf-8") + "\nraise ValueError('details that must not reach the console: C:/some/folder')\n", encoding="utf-8", newline="")
        report, err, out = self.run_child({"GAZEWAKE_FEATURES": "stimulus"}, root=root)
        self.assertEqual(err, "GazeWake: the feature 'api_stimulus' could not be loaded (ValueError); the rest works.\n")
        self.assertEqual(out, "")
        self.assertNotIn("stimulus", report["features"], "a name that stayed behind would keep the tab of a feature whose routes answer 404")
        self.assertEqual(report["patterns"], [])
        self.assertEqual(report["methods"], {p: [] for p in STIMULUS_PATHS})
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
    """(headers, body, problem) of a session answer with the name `stimulus` taken out of `features`, written the way the server writes JSON (compact, ASCII). The problem
    is not empty when the answer is not in that form."""
    raw = body_of(answer)
    doc = json.loads(raw)
    if json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8") != raw:
        return answer["headers"], raw, "the session answer is not in the server's own JSON form"
    doc["features"] = [f for f in doc["features"] if f != "stimulus"]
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
    if "stimulus" in run.features:
        problems.append("the feature name is registered although the switch is off")
    odd = sorted(p for p in run.data["routes"] if "stimulus" in p)
    if odd:
        problems.append(f"routes of the feature exist although the switch is off: {odd[:3]}")
    if any("stimulus" in k for k in run.created()):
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
    if added != ["stimulus"] or lost:
        problems.append(f"the feature names differ by {added} (only ['stimulus'] may be added), missing {lost}")
    if run.created() != base.created():
        odd = sorted(set(run.created()) ^ set(base.created()))[:5] or sorted(k for k in run.created() if run.created()[k] != base.created().get(k))[:5]
        problems.append(f"the files and folders made or changed differ from the baseline: {odd}")
    new = sorted(set(run.data["routes"]) - set(base.data["routes"]))
    if new != sorted(set(STIMULUS_PATTERNS)):
        problems.append(f"the routes that were added are not exactly those of the feature: {new}")
    if set(base.data["routes"]) - set(run.data["routes"]):
        problems.append("a route of the baseline is gone")
    return problems


class Probes(unittest.TestCase):
    """The real tree with the switch off (twice) and on (twice), on the same made-up world."""
    scratch = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw stim dormant ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        cls.written = P4.build_world(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)
        cls.off2 = Run("off2", ROOT, cls.template, cls.scratch)
        cls.on = Run("on", ROOT, cls.template, cls.scratch, switch=b"stimulus\n")
        cls.on2 = Run("on2", ROOT, cls.template, cls.scratch, switch=UTF8_BOM + b"# the owner's switch\r\nStimulus\r\n")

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
        self.assertIn("GET survey list", self.off.answers)                       # the newest built-in feature is in the comparison too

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
        self.assertEqual(sorted(self.on.data["uncovered"]), sorted(UNASKED + STIMULUS_PATTERNS), "with the switch on exactly the routes of the feature are not asked by the probe either")

    # ---- off
    def test_with_the_switch_off_there_is_no_trace_of_the_feature(self):
        self.assertEqual(judge_off(self.off), [])
        self.assertEqual(judge_off(self.off2), [])
        for rec in ("rec1", "rec2"):
            self.assertNotIn("stimulus", json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])
        self.assertEqual([k for k in self.off.after if "stimulus" in k], [])

    # ---- on
    def test_with_the_switch_on_every_existing_answer_is_the_same_bytes_apart_from_the_list_of_features(self):
        self.assertEqual(judge_on(self.off, self.on), [])
        self.assertEqual(judge_on(self.off, self.on2), [])

    def test_the_session_lists_exactly_one_more_name(self):
        self.assertEqual(sorted(set(self.on.features) - set(self.off.features)), ["stimulus"])
        self.assertEqual(set(self.off.features) - set(self.on.features), set())
        for rec in ("rec1", "rec2"):
            shown = json.loads(body_of(self.on.answers[f"GET {rec} session"]))["features"]
            self.assertIn("stimulus", shown)
            self.assertEqual(sorted(set(shown) - {"stimulus"}), json.loads(body_of(self.off.answers[f"GET {rec} session"]))["features"])

    def test_nothing_was_printed_and_no_file_was_made_that_the_switch_off_does_not_make_too(self):
        for run in (self.off, self.on, self.on2):
            self.assertEqual((run.stdout, run.stderr), ("", ""), run.name)
        self.assertEqual(self.on.created(), self.off.created())
        self.assertEqual([k for k in self.on.after if "stimulus" in k], [])                  # not a folder, not a file: reading and refusing make nothing
        for rel, state in self.on.before.items():                                           # the made-up world itself is only read
            if rel.startswith("world/"):
                self.assertEqual(self.on.after.get(rel), state, rel)
        self.assertTrue((self.on.home / "features.txt").is_file())                           # the owner's file is only read, never written
        self.assertEqual((self.on.home / "features.txt").read_bytes(), b"stimulus\n")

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
        made.after = {**made.after, "home/stimulus": "dir"}
        self.assertTrue(any("made or changed" in p for p in judge_on(self.off, made)))
        leak = clone(self.on)
        leak.data["features"] = leak.data["features"] + ["survey_x"]
        self.assertTrue(any("feature names differ" in p for p in judge_on(self.off, leak)))
        gone = clone(self.on)
        gone.data["features"] = [f for f in gone.data["features"] if f != "stimulus"]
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
        folder.after = {**folder.after, "home/stimulus": "dir"}
        self.assertTrue(any("file or folder of the feature" in p for p in judge_off(folder)))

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


def stimulus_files() -> list[str]:
    """Every file below gazewake/web whose name, or whose folder's name, holds 'stimulus' (the test pages of web/selftest are served only to a server in self-test mode and are not the concern of the switch)."""
    out = []
    for p in sorted(WEB.rglob("*")):
        rel = p.relative_to(WEB).as_posix()
        if p.is_file() and "stimulus" in rel.lower() and not rel.startswith("selftest/"):
            out.append(rel)
    return out


class StaticFiles(Scratch):
    """With the switch off the static route does not serve a single file of the feature; with it on, it serves them all. A real server over no recording, in a fresh process."""

    FILES = ["css/stimulus.css", "css/stimulus_present.css", "js/stimulus.js", "stimulus/present.html", "stimulus/present.js", "stimulus/stimulus_core.js"]

    def ask(self, features_value: str | None, names: list[str], root=ROOT) -> dict:
        home = self.base / ("home_" + str(features_value or "off"))
        (home / "notes").mkdir(parents=True, exist_ok=True)
        env = clean_environment({"GAZEWAKE_FEATURES": features_value} if features_value else {})
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", STATIC_CHILD, str(root), str(home), json.dumps(names)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, cwd=self.base, env=env, timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout)

    def names(self) -> list[str]:
        out = list(stimulus_files())
        out += [n.upper() for n in out] + [n.title() for n in out]                          # NTFS ignores the letter case: the gate must too
        out += ["stimulus/present.html".replace("/", "%2F"), "stimulus%2Fpresent.js", "%73timulus/present.html"]
        return out + ["js/analysis.js", "js/annotations.js", "css/app.css"]

    def judge(self, off: dict, on: dict, names: list[str]) -> list[str]:
        """What is wrong with the answers of the program without and with the switch (an empty list: nothing)."""
        problems = []
        if "stimulus" in off["features"]:
            problems.append("the program without the switch lists the feature")
        if "stimulus" not in on["features"]:
            problems.append("the program with the switch does not list the feature")
        for n in names:
            if "stimulus" in n.lower() or "%73timulus" in n:
                if off["answers"][n][0] != 404:
                    problems.append(f"without the switch {n} is answered {off['answers'][n][0]}")
                if on["answers"][n][0] != 200:
                    problems.append(f"with the switch {n} is answered {on['answers'][n][0]}")
            elif off["answers"][n][0] != 200 or on["answers"][n] != off["answers"][n]:
                problems.append(f"{n}, a file of the program that is not the feature's, is answered differently ({off['answers'][n]} and {on['answers'][n]})")
        return problems

    def test_the_files_of_the_feature_are_the_ones_the_table_names(self):
        """The folder is searched, so that a new file with 'stimulus' in its name that the table of features.py does not know fails here instead of being served with the switch off."""
        self.assertEqual(stimulus_files(), self.FILES)
        for rel in self.FILES:
            self.assertTrue(features.static_off(rel, set()), rel)
            self.assertTrue(features.static_off(rel.upper(), set()), rel)
            self.assertTrue(features.static_off("/" + rel.replace("/", "\\"), set()), rel)
            self.assertFalse(features.static_off(rel, {"stimulus"}), rel)
        for other in ("js/analysis.js", "css/app.css", "index.html", "js/stimulate.js", "stimulus.html", "stimulusx/present.html", "selftest/stimulus.js"):
            self.assertFalse(features.static_off(other, set()), other)

    def test_without_the_switch_every_file_of_the_feature_is_404_and_with_it_every_file_is_there(self):
        names = self.names()
        off, on = self.ask(None, names), self.ask("stimulus", names)
        self.assertEqual(self.judge(off, on, names), [])
        self.assertEqual(off["answers"]["stimulus/present.html"], [404, off["answers"]["stimulus/present.html"][1]])
        self.assertGreater(on["answers"]["stimulus/present.html"][1], 5000)

    def copy_with(self, name: str, changes) -> Path:
        """A copy of the package with the changes ([(file, old text, new text)]; the old text must occur once)."""
        root = self.base / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel, old, new in changes:
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"the fault for {name} does not fit {rel} any more: {old!r}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return root

    def test_the_judgement_finds_a_gate_that_lets_the_files_through(self):
        names = self.names()
        on_the_file = "if _features.static_off(p.relative_to(web).as_posix(), routes.FEATURES):"
        on_the_name = "if _features.static_off(name, routes.FEATURES):"
        for name, changes in (
                ("never_off", [("features.py", "        if feature in on:\n            continue\n", "        continue\n")]),
                ("no_folder", [("features.py", "(n.endswith(\"/\") and low.startswith(n))", "False")]),
                ("no_sheet", [("features.py", ', "css/stimulus.css", "css/stimulus_present.css")}', ')}')]),
                ("no_gate_in_the_server", [("server.py", on_the_file, "if False:"), ("server.py", on_the_name, "if False:")]),
        ):
            with self.subTest(name):
                root = self.copy_with(name, changes)
                off, on = self.ask(None, names, root), self.ask("stimulus", names, root)
                self.assertTrue(self.judge(off, on, names), f"the fault {name} was not found")
        for name, changes in (("one_of_the_two_checks_is_enough_for_the_address", [("server.py", on_the_file, "if False:")]),
                              ("one_of_the_two_checks_is_enough_for_the_file", [("server.py", on_the_name, "if False:")])):
            with self.subTest(name):                       # each of the two checks of the server alone stops every spelling that names a file: removing one changes no answer
                root = self.copy_with(name, changes)
                self.assertEqual(self.judge(self.ask(None, names, root), self.ask("stimulus", names, root), names), [])
class Mutants(unittest.TestCase):
    """The same judgement on copies of the package with ONE deliberate fault each: each must be found, and by the rule it breaks."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw stim dormant mut ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        P4.build_world(cls.template)
        cls.off = Run("off", ROOT, cls.template, cls.scratch)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def mutant(self, name: str, changes: dict[str, tuple[str, str]], *, switch: bytes | None = b"stimulus\n") -> Run:
        """Copies the package, makes the changes ({file: (old text, new text)}; the old text must occur exactly once) and runs the probe on the copy."""
        root = self.scratch / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel, (old, new) in changes.items():
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"the fault for {name} does not fit {rel} any more (the text must occur once): {old!r}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return Run(name, root, self.template, self.scratch, switch=switch)

    def test_a_line_printed_when_the_module_loads_is_found(self):
        run = self.mutant("print_at_import", {"api_stimulus.py": ('feature("stimulus")\n', 'feature("stimulus")\nprint("stimulus is here")\n')})
        self.assertTrue(any("printed on stdout" in p for p in judge_on(self.off, run)), judge_on(self.off, run))

    def test_a_line_on_the_console_when_the_module_loads_is_found(self):
        run = self.mutant("stderr_at_import", {"api_stimulus.py": ('feature("stimulus")\n', 'feature("stimulus")\nimport sys\nprint("x", file=sys.stderr)\n')})
        self.assertTrue(any("printed on stderr" in p for p in judge_on(self.off, run)), judge_on(self.off, run))

    def test_a_folder_made_when_the_module_loads_is_found(self):
        run = self.mutant("folder_at_import", {"api_stimulus.py": ('feature("stimulus")\n', 'feature("stimulus")\n__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "stimulus"), exist_ok=True)\n')})
        problems = judge_on(self.off, run)
        self.assertTrue(any("made or changed" in p for p in problems), problems)

    def test_a_changed_answer_of_a_built_in_route_is_found(self):
        run = self.mutant("changed_answer", {"api_stimulus.py": ('feature("stimulus")\n', 'feature("stimulus")\n__import__("gazewake.routes", fromlist=["MESSAGES"]).MESSAGES[404] = "Not found at all."\n')})
        problems = judge_on(self.off, run)
        self.assertTrue(any(p.startswith("GET no/such/page:") and "differs from the baseline" in p for p in problems), problems)         # (the length of the answer is a header: that is the first thing that differs)

    def test_a_second_leaked_feature_name_is_found(self):
        run = self.mutant("leaked_name", {"api_stimulus.py": ('feature("stimulus")\n', 'feature("stimulus")\nfeature("stimulus_extra")\n')})
        problems = judge_on(self.off, run)
        self.assertTrue(any("feature names differ" in p for p in problems), problems)

    def test_a_route_that_shadows_nothing_but_is_not_the_features_is_found(self):
        run = self.mutant("extra_route", {"api_stimulus.py": ('@route("GET", r"api/stimulus/runs")\n', '@route("GET", r"api/not_the_feature")\ndef _x(req):\n    return Response.json({})\n\n\n@route("GET", r"api/stimulus/runs")\n')})
        problems = judge_on(self.off, run)
        self.assertTrue(any("routes that were added" in p for p in problems), problems)

    def test_a_module_that_is_imported_although_the_switch_is_off_is_found(self):
        """The switch is read in features._optional_modules_on(); a copy that imports every optional module whatever the switch says shows the trace of the feature."""
        run = self.mutant("always_on", {"features.py": ("        if enabled(feature):\n", "        if True:\n")}, switch=None)
        problems = judge_off(run)
        self.assertTrue(any("registered" in p for p in problems) and any("routes of the feature exist" in p for p in problems), problems)

    def test_the_real_tree_passes_the_same_judges(self):
        self.assertEqual(judge_off(self.off), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
