"""The release zip (tools/make_release.py): built, unpacked into a folder whose name has a space and an accented letter, and run from there.
Synthetic data only; GAZEWAKE_HOME points to a throw-away folder. Windows only, like the program.
Run:  python -I -B -X utf8 tests/test_release.py
Every "bad" value planted in a copy of the program folder is assembled while the test runs, so that no identifier-like text stands in this file."""
import hashlib
import http.client
import json
import os
import posixpath
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import check_staged  # noqa: E402
import contract_face  # noqa: E402
import contract_live  # noqa: E402
import contract_voice  # noqa: E402
import make_release  # noqa: E402
import synthetic  # noqa: E402
from gazewake import __version__, features  # noqa: E402

MAKE = ROOT / "tools" / "make_release.py"
FOLDER_NAME = "Gaze Wake Ä"                                  # a space and an accented capital letter: the folder a user may well unpack into
THREE_DOCS = {"docs/USER_GUIDE.md", "docs/HAND_OVER.md", "docs/DATA_POLICY.md"}
NEVER_IN_A_RELEASE = ("/tests/", "/tools/", "selftest", "spike", "__pycache__", ".pyc", ".git", "/dist/", "DEMO_CHECKLIST", ".githooks", ".sqlite", ".mp4", ".zip", ".wav", "/voice/",
                      "/face_camera/", "/face_engines/", "/face_tmp/", "fake_face_engine", "face_oracle", "face_io_world", "contract_face", "engine.json")
# Leaflet's own picture files are not shipped on purpose (gazewake/web/vendor/leaflet/README.md: the commit hook refuses binary files and css/map.css switches the rules off).
BY_DESIGN_ABSENT = {"vendor/leaflet/images/layers.png", "vendor/leaflet/images/layers-2x.png", "vendor/leaflet/images/marker-icon.png"}
DEV_ONLY = {("js/main.js", "selftest/e2e.js")}                    # main.js loads it only with ?e2e=1 and a server started in self-test mode

STATE: dict = {}


def run_make(*args, cwd=None):
    return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(MAKE), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, cwd=cwd, timeout=180)


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw_release_", ignore_cleanup_errors=True)
    STATE["tmp"] = tmp
    base = Path(tmp.name)
    out = base / "out"
    r = run_make("--out", str(out))
    STATE["make"] = r
    if r.returncode != 0:
        raise AssertionError("tools/make_release.py failed:\n" + r.stdout + r.stderr)
    STATE["zip"] = out / f"GazeWake-{__version__}.zip"
    unpacked = base / FOLDER_NAME
    with zipfile.ZipFile(STATE["zip"]) as zf:
        zf.extractall(unpacked)
    STATE["unpacked"] = unpacked
    STATE["program"] = unpacked / "GazeWake"
    STATE["listing_before"] = listing(STATE["program"])
    # a synthetic export (and its database) for the runs below
    data = base / "recordings" / "SampleWalks" / "270720" / "P01" / "eyetracker"
    data.mkdir(parents=True)
    info = synthetic.build_export_zip(data / "export one.zip", seconds=20, fps=15, deflate=False)
    db = base / "database" / "build" / "urban_heat.sqlite"
    db.parent.mkdir(parents=True)
    synthetic.build_urban_heat_db(db, export=info)
    STATE.update(data_root=base / "recordings", export=data / "export one.zip", db=db, base=base)


def tearDownModule():
    STATE["tmp"].cleanup()


def listing(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


def child_env(extra=None):
    """The environment of the program under test: GAZEWAKE_FEATURES (the developer's own switch for optional features) is dropped and GAZEWAKE_HOME is a
    throw-away folder, so nothing set on the developer's PC leaks in. A test that wants a feature on says so in `extra`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k not in ("GAZEWAKE_PYTHON", "GAZEWAKE_FEATURES")}
    env["GAZEWAKE_HOME"] = str(STATE["base"] / "home")
    env["GAZEWAKE_NO_PAUSE"] = "1"
    env.update(extra or {})
    return env


def find_python_311():
    """The path of a Python 3.11 (through the py launcher), or None."""
    if sys.version_info[:2] == (3, 11):
        return None                                               # this very run is the 3.11 run
    try:
        r = subprocess.run(["py", "-3.11", "-I", "-c", "import sys; print(sys.executable)"], capture_output=True, text=True, encoding="utf-8", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


@unittest.skipUnless(os.name == "nt", "GazeWake is for Windows 11 only")
class TheZip(unittest.TestCase):
    def names(self):
        with zipfile.ZipFile(STATE["zip"]) as zf:
            return zf.namelist()

    def test_the_file_list_follows_the_rules(self):
        names = self.names()
        self.assertEqual(names, sorted(names), "the names are not sorted")
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(n.startswith("GazeWake/") for n in names))
        inner = [n[len("GazeWake/"):] for n in names]
        for needed in ("Start_GazeWake.bat", "run_gazewake.py", "LICENSE", "README.md", "gazewake/__init__.py", "gazewake/server.py", "gazewake/cli.py",
                       "gazewake/doctor.py", "gazewake/web/index.html", "gazewake/web/compare.html", "gazewake/web/js/main.js", "gazewake/web/css/app.css",
                       "gazewake/web/vendor/leaflet/leaflet.js", "gazewake/web/vendor/leaflet/LICENSE", *THREE_DOCS):
            self.assertIn(needed, inner)
        self.assertEqual({n for n in inner if n.startswith("docs/")}, THREE_DOCS)
        self.assertEqual({n for n in inner if "/" not in n}, {"Start_GazeWake.bat", "run_gazewake.py", "LICENSE", "README.md"})
        self.assertEqual({n.split("/")[0] for n in inner}, {"Start_GazeWake.bat", "run_gazewake.py", "LICENSE", "README.md", "docs", "gazewake"})
        for n in names:
            for bad in NEVER_IN_A_RELEASE:
                self.assertNotIn(bad.lower(), "/" + n.lower(), n)
        self.assertEqual({n for n in inner if n.startswith("gazewake/web/") and n.count("/") == 2 and n.endswith((".html", ".js"))},
                         {"gazewake/web/index.html", "gazewake/web/compare.html"})
        # by rule, not by a frozen list: every program file of the repository is in the zip, except the developer pages
        for p in sorted((ROOT / "gazewake").rglob("*")):
            rel = p.relative_to(ROOT).as_posix()
            if not p.is_file() or "__pycache__" in rel or rel.startswith("gazewake/web/selftest/") or p.stem == "spike":
                continue
            self.assertIn(rel, inner)
            self.assertEqual((STATE["program"] / rel).read_bytes(), p.read_bytes(), rel)
        for rel in ("README.md", "LICENSE", "run_gazewake.py", *THREE_DOCS):
            self.assertEqual((STATE["program"] / rel).read_bytes(), (ROOT / rel).read_bytes(), rel)

    def test_the_bat_file_is_byte_for_byte_the_original_plain_ascii_with_windows_line_ends(self):
        data = (STATE["program"] / "Start_GazeWake.bat").read_bytes()
        self.assertEqual(data, (ROOT / "Start_GazeWake.bat").read_bytes())
        data.decode("ascii")
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))
        self.assertEqual(data.count(b"\r"), data.count(b"\r\n"))
        with zipfile.ZipFile(STATE["zip"]) as zf:
            self.assertEqual(zf.read("GazeWake/Start_GazeWake.bat"), data)

    def test_the_zip_is_sound_and_has_fixed_times_and_the_version_in_its_name(self):
        self.assertEqual(STATE["zip"].name, f"GazeWake-{__version__}.zip")
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        with zipfile.ZipFile(STATE["zip"]) as zf:
            self.assertIsNone(zf.testzip())
            for info in zf.infolist():
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0), info.filename)
                self.assertNotIn("\\", info.filename)
                self.assertFalse(info.filename.startswith("/") or ".." in info.filename.split("/"), info.filename)

    def test_the_program_says_count_size_and_sha_256_and_how_to_hand_it_over_in_plain_words(self):
        out = STATE["make"].stdout
        blob = STATE["zip"].read_bytes()
        n = len(self.names())
        self.assertRegex(out, rf"Files:\s+{n}\b")
        self.assertIn(f"{len(blob)} bytes", out)
        self.assertIn(hashlib.sha256(blob).hexdigest(), out)
        self.assertIn("How to hand it over", out)
        self.assertIn("NO recordings", out)
        self.assertIn("certutil -hashfile", out)
        self.assertIn("Windows protected your PC", out)
        self.assertNotIn("Traceback", out + STATE["make"].stderr)

    def test_building_twice_gives_the_same_bytes(self):
        base = Path(STATE["tmp"].name)
        first = STATE["zip"].read_bytes()
        for i in (1, 2):
            r = run_make("--out", str(base / f"again{i}"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((base / f"again{i}" / STATE["zip"].name).read_bytes(), first)
            self.assertIn(hashlib.sha256(first).hexdigest(), r.stdout)

    def test_building_under_python_3_11_gives_the_same_bytes_too(self):
        py = find_python_311()
        if not py:
            self.skipTest("no second Python (3.11) found, or this run is the 3.11 one")
        out = Path(STATE["tmp"].name) / "py311"
        r = subprocess.run([py, "-I", "-B", "-X", "utf8", str(MAKE), "--out", str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((out / STATE["zip"].name).read_bytes(), STATE["zip"].read_bytes(), "stored (not compressed) files make the zip the same on every Python")

    def test_dist_is_ignored_by_git(self):
        lines = [x.strip() for x in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
        self.assertTrue("dist/" in lines or "/dist/" in lines or "/dist" in lines)

    def test_git_checks_every_file_out_with_the_same_line_ends_on_every_pc_so_that_the_zip_is_the_same_everywhere(self):
        # The zip holds the bytes of the files as they lie on disk. With only "text=auto" a Windows checkout has Windows line ends and a Linux or macOS one has Unix line ends, so two people building
        # from the same commit would get two different zips. .gitattributes therefore pins Unix line ends for every text file; only the .bat file (read by cmd.exe) keeps Windows line ends.
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        names = ["gazewake/cli.py", "README.md", "docs/USER_GUIDE.md", "gazewake/web/js/main.js", "gazewake/web/vendor/leaflet/leaflet.css", "LICENSE", "run_gazewake.py", ".githooks/pre-commit", "Start_GazeWake.bat"]
        try:
            r = subprocess.run(["git", "check-attr", "-z", "eol", "--", *names], cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            self.skipTest("git cannot be run here")
        if r.returncode != 0:
            self.skipTest("git cannot read the attributes here")
        parts = r.stdout.decode("utf-8", "replace").split("\0")                       # path, attribute, value, path, attribute, value ...
        got = {parts[i]: parts[i + 2] for i in range(0, len(parts) - 2, 3)}
        self.assertEqual(got, {n: ("crlf" if n.endswith(".bat") else "lf") for n in names})

    def test_the_unpacked_files_pass_the_data_check_on_their_own(self):
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "check_staged.py"), "--scan", str(STATE["program"])], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("look fine", r.stdout)

    def test_the_presenter_page_and_every_file_it_loads_are_in_the_zip_and_the_stimulus_guide_is_not(self):
        inner = {n[len("GazeWake/"):] for n in self.names()}
        for needed in ("gazewake/web/stimulus/present.html", "gazewake/web/stimulus/present.js", "gazewake/web/stimulus/stimulus_core.js", "gazewake/web/css/stimulus_present.css",
                       "gazewake/web/js/api.js", "gazewake/stimulus.py", "gazewake/stimulus_store.py", "gazewake/api_stimulus.py"):
            self.assertIn(needed, inner)
        web = STATE["program"] / "gazewake" / "web"
        seen, missing = crawl_presenter(web)
        self.assertEqual(missing, [], "the presenter page asks for a file that the unpacked program does not hold")
        self.assertTrue({"stimulus/present.js", "stimulus/stimulus_core.js", "css/stimulus_present.css", "js/api.js"} <= seen, sorted(seen))
        self.assertTrue(any(".." in r for r in re.findall(r'(?:src|href)="([^"]+)"', (web / "stimulus" / "present.html").read_text(encoding="utf-8"))), "the page was meant to use ../ references")
        for target in seen:                                                  # every one of them is a file in the zip, byte for byte what the repository holds
            self.assertIn("gazewake/web/" + target, inner)
            self.assertEqual((web / target).read_bytes(), (ROOT / "gazewake" / "web" / target).read_bytes(), target)
        # the guide of the feature is for the repository only: not in the zip, and no shipped guide points to it
        self.assertNotIn("docs/STIMULUS.md", inner)
        self.assertFalse([n for n in inner if n.lower().startswith("docs/") and "stimulus" in n.lower()])
        for doc in sorted(THREE_DOCS):
            self.assertNotIn("STIMULUS.md", (STATE["program"] / doc).read_text(encoding="utf-8"), doc)

    def test_the_presenter_page_is_found_by_the_references_check_of_the_build(self):
        data = (ROOT / "gazewake" / "web" / "stimulus" / "present.html").read_bytes()
        old_rule = ["gazewake/web/" + m for m in re.findall(r"""(?:href|src)\s*=\s*["']static/([^"'#?]+)["']""", data.decode("utf-8"))]
        self.assertEqual(old_rule, [], "the rule of the build before this feature saw nothing in the page: only static/ addresses")
        self.assertEqual(sorted(make_release.references("gazewake/web/stimulus/present.html", data)), ["gazewake/web/css/stimulus_present.css", "gazewake/web/stimulus/present.js"])

    def test_references_follow_a_page_in_a_sub_folder_and_leave_the_two_app_pages_as_they_were(self):
        html = (b'<link rel="icon" href="data:,"><link rel="stylesheet" href="../css/a.css"><script type="module" src="p.js"></script><script src="./q.js"></script>'
                b'<a href="#">x</a><a href="#top">y</a><img src="https://x.example/i.png"><script src="//x.example/e.js"></script><script src="/abs.js"></script>'
                b'<script src="static/js/old.js"></script><link href="mailto:a@b.c"><a href="plain">x</a><script src="../../outside.js"></script><link href="../css/b.css?v=2">')
        self.assertEqual(sorted(make_release.references("gazewake/web/stimulus/p.html", html)),
                         ["gazewake/outside.js", "gazewake/web/css/a.css", "gazewake/web/css/b.css", "gazewake/web/js/old.js", "gazewake/web/stimulus/p.js", "gazewake/web/stimulus/q.js"])
        for page in ("index.html", "compare.html"):                          # the pages that always worked: the same list as the old rule, nothing added
            data = (ROOT / "gazewake" / "web" / page).read_bytes()
            old_rule = ["gazewake/web/" + m for m in re.findall(r"""(?:href|src)\s*=\s*["']static/([^"'#?]+)["']""", data.decode("utf-8"))]
            self.assertEqual(make_release.references(f"gazewake/web/{page}", data), old_rule, page)

    def test_the_live_modules_and_the_files_of_its_tab_are_in_the_zip_and_the_live_guide_and_every_live_json_are_not(self):
        inner = {n[len("GazeWake/"):] for n in self.names()}
        for needed in ("gazewake/api_live.py", "gazewake/live.py", "gazewake/live_hub.py", "gazewake/live_recorder.py", "gazewake/live_sources.py"):
            self.assertIn(needed, inner)
        web = ROOT / "gazewake" / "web"
        pages = sorted({p.relative_to(ROOT).as_posix() for p in web.rglob("*") if p.is_file() and "live" in p.relative_to(web).as_posix().lower() and not p.relative_to(web).as_posix().startswith("selftest/")}
                       | {f"gazewake/web/{rel}" for rel in features.OPTIONAL_FEATURE_STATIC["live"] if (web / rel).is_file()})
        self.assertTrue([p for p in pages if p.endswith(".js")] and [p for p in pages if p.endswith(".css")], f"the Live tab has a script and a style sheet: {pages}")
        for rel in pages:                                                # every page file of the tab: in the zip, byte for byte, and every file it points to is in the zip too
            self.assertIn(rel, inner)
            self.assertEqual((STATE["program"] / rel).read_bytes(), (ROOT / rel).read_bytes(), rel)
            self.assertTrue(features.static_off(rel[len("gazewake/web/"):], set()), f"{rel} is a page file of the tab that the table of features.py does not gate")
            for ref in make_release.references(rel, (ROOT / rel).read_bytes()):
                self.assertNotIn("selftest", ref, f"{rel} loads a developer page")
                if (ROOT / ref).is_file():
                    self.assertIn(ref, inner, f"{rel} points to {ref}, which the zip lacks")
        # the guide of the feature is for the repository only; the owner's live.json and every session are the owner's own files: nothing of the kind is in the zip
        self.assertNotIn("docs/LIVE_INPUT.md", inner)
        self.assertFalse([n for n in inner if n.lower().startswith("docs/") and "live" in n.lower()])
        for doc in sorted(THREE_DOCS) + ["README.md"]:
            self.assertNotIn("LIVE_INPUT.md", (STATE["program"] / doc).read_text(encoding="utf-8"), doc)
        self.assertEqual([n for n in inner if n.lower().endswith("live.json") or "/sessions/" in n.lower() or n.lower().endswith(".raw.csv")], [])


    def test_the_voice_modules_and_the_files_of_its_tab_are_in_the_zip_and_no_sound_file_and_no_voice_folder_are(self):
        inner = {n[len("GazeWake/"):] for n in self.names()}
        for needed in ("gazewake/api_voice.py", "gazewake/voice.py", "gazewake/voice_job.py", "gazewake/voice_wav.py", "gazewake/voice_engine.py"):
            self.assertIn(needed, inner)
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES["voice"], "gazewake.api_voice")
        web = ROOT / "gazewake" / "web"
        pages = sorted({p.relative_to(ROOT).as_posix() for p in web.rglob("*") if p.is_file() and "voice" in p.relative_to(web).as_posix().lower() and not p.relative_to(web).as_posix().startswith("selftest/")}
                       | {f"gazewake/web/{rel}" for rel in features.OPTIONAL_FEATURE_STATIC["voice"] if (web / rel).is_file()})
        for rel in pages:                                                # every page file of the tab that exists: in the zip, byte for byte, gated while the switch is off, and every file it points to is in the zip too
            self.assertIn(rel, inner)
            self.assertEqual((STATE["program"] / rel).read_bytes(), (ROOT / rel).read_bytes(), rel)
            self.assertTrue(features.static_off(rel[len("gazewake/web/"):], set()), f"{rel} is a page file of the tab that the table of features.py does not gate")
            for ref in make_release.references(rel, (ROOT / rel).read_bytes()):
                self.assertNotIn("selftest", ref, f"{rel} loads a developer page")
                if (ROOT / ref).is_file():
                    self.assertIn(ref, inner, f"{rel} points to {ref}, which the zip lacks")
        # no sound file and no folder called voice: the recording's sound is the owner's, next to a recording; the helpers and the guide of the add-on are for the repository
        self.assertEqual([n for n in inner if n.lower().endswith((".wav", ".m4a", ".mp3", ".flac", ".ogg", ".aac")) or "/voice/" in "/" + n.lower()], [])
        self.assertEqual([n for n in inner if "wav_builder" in n or "voice_oracle" in n or n.startswith("tests/")], [])
        self.assertFalse([n for n in inner if n.lower().startswith("docs/") and "voice" in n.lower()], "the guide of the add-on is for the repository only")


    def test_the_face_modules_and_the_files_of_its_tab_are_in_the_zip_and_no_engine_no_table_and_no_face_folder_are(self):
        inner = {n[len("GazeWake/"):] for n in self.names()}
        for needed in ("gazewake/api_face.py", "gazewake/face.py", "gazewake/face_io.py", "gazewake/face_engine.py"):
            self.assertIn(needed, inner)
            self.assertEqual((STATE["program"] / needed).read_bytes(), (ROOT / needed).read_bytes(), needed)
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES["face"], "gazewake.api_face")
        web = ROOT / "gazewake" / "web"
        pages = sorted({p.relative_to(ROOT).as_posix() for p in web.rglob("*") if p.is_file() and re.search(r"(^|[/_.-])face([/_.-]|$)", p.relative_to(web).as_posix().lower())
                        and not p.relative_to(web).as_posix().startswith("selftest/")} | {f"gazewake/web/{rel}" for rel in features.OPTIONAL_FEATURE_STATIC["face"] if (web / rel).is_file()})
        self.assertEqual(pages, ["gazewake/web/css/face.css", "gazewake/web/js/face.js"], "the Face tab has a script and a style sheet")
        for rel in pages:                                                # every page file of the tab: in the zip, byte for byte, gated while the switch is off, and every file it points to is in the zip too
            self.assertIn(rel, inner)
            self.assertEqual((STATE["program"] / rel).read_bytes(), (ROOT / rel).read_bytes(), rel)
            self.assertTrue(features.static_off(rel[len("gazewake/web/"):], set()), f"{rel} is a page file of the tab that the table of features.py does not gate")
            for ref in make_release.references(rel, (ROOT / rel).read_bytes()):
                self.assertNotIn("selftest", ref, f"{rel} loads a developer page")
                if (ROOT / ref).is_file():
                    self.assertIn(ref, inner, f"{rel} points to {ref}, which the zip lacks")
        # no face program, no model, no face media and no face folder: GazeWake ships none; the fake program, the made-up tables, the self-test pages and the guide of the add-on are for the repository
        low = {n.lower() for n in inner}
        self.assertEqual([n for n in inner if n.lower().endswith((".mp4", ".mov", ".m4v", ".avi", ".mkv", ".csv", ".onnx", ".pt", ".pth", ".pb", ".tflite", ".h5", ".bin", ".dll", ".exe", ".bat", ".cmd", ".ps1", ".lnk"))
                          and n != "Start_GazeWake.bat"], [])
        self.assertEqual([n for n in inner if any(w in "/" + n.lower() for w in ("/face_camera/", "/face_engines/", "/face_tmp/", "engine.json", "fake_face", "face_oracle", "face_io_world", "contract_face"))], [])
        self.assertEqual([n for n in inner if n.startswith("tests/") or n.startswith("tools/") or "selftest" in n.lower()], [])
        self.assertFalse([n for n in low if n.startswith("docs/") and "face" in n], "the guide of the add-on is for the repository only")
        for doc in sorted(THREE_DOCS) + ["README.md"]:
            self.assertNotIn("FACE.md", (STATE["program"] / doc).read_text(encoding="utf-8"), doc)
        # the add-on is dormant in the zip: its modules are there, nothing switches it on
        self.assertFalse([n for n in inner if n.lower().endswith("features.txt")])


class Planted(unittest.TestCase):
    """The build must refuse, and leave no zip, when something that looks like personal data is in a file it would pack."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_planted_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.tree = Path(self.tmp.name) / "tree"
        self.out = Path(self.tmp.name) / "out"
        for name in make_release.FIXED_FILES:
            (self.tree / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, self.tree / name)
        shutil.copytree(ROOT / "gazewake", self.tree / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    def build(self):
        return run_make("--root", str(self.tree), "--out", str(self.out))

    def assert_refused(self, r, *words):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("NOT built", r.stderr)
        for w in words:
            self.assertIn(w, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(list(self.out.glob("*")) if self.out.exists() else [], [], "a zip or a partial file was left behind")

    def test_the_copy_itself_builds(self):
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.out / f"GazeWake-{__version__}.zip").is_file())

    def test_an_identifier_in_a_program_file_stops_the_build(self):
        fake = str(uuid.UUID(int=0x1234567890ABCDEF1234567890ABCDEF))
        (self.tree / "gazewake" / "notes_for_tests.py").write_text(f"# recording {fake}\n", encoding="utf-8")
        self.assert_refused(self.build(), "UUID", "notes_for_tests.py")

    def test_a_personal_folder_path_in_a_guide_stops_the_build(self):
        path = "C:" + "\\" + "Users" + "\\" + "somebody" + "\\" + "Desktop"
        with open(self.tree / "docs" / "HAND_OVER.md", "a", encoding="utf-8") as f:
            f.write(f"\nOpen {path} now.\n")
        self.assert_refused(self.build(), "user-folder path", "HAND_OVER.md")

    def test_a_recording_or_a_gps_file_in_the_package_stops_the_build(self):
        for name in ("clip.mp4", "walk.gpx", "export.zip", "table.sqlite"):
            with self.subTest(name=name):
                p = self.tree / "gazewake" / "web" / name
                p.write_bytes(b"not really")
                self.assert_refused(self.build(), name)
                p.unlink()

    def test_a_file_type_nobody_listed_stops_the_build_with_a_hint(self):
        (self.tree / "gazewake" / "web" / "js" / "main.js.orig").write_text("old copy\n", encoding="utf-8")
        self.assert_refused(self.build(), "main.js.orig", "PACKAGE_SUFFIXES")

    def test_the_developer_pages_are_left_out_and_never_checked(self):
        fake = str(uuid.UUID(int=0x0F1E2D3C4B5A69788796A5B4C3D2E1F0))
        (self.tree / "gazewake" / "web" / "selftest" / "scratch.js").write_text(f"// {fake}\n", encoding="utf-8")
        (self.tree / "gazewake" / "web" / "other_test_page.html").write_text("<!doctype html><title>t</title>\n", encoding="utf-8")
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stderr)
        with zipfile.ZipFile(self.out / f"GazeWake-{__version__}.zip") as zf:
            names = zf.namelist()
        self.assertFalse([n for n in names if "selftest" in n or "other_test_page" in n or "spike" in n])

    def test_a_bat_file_that_is_not_plain_ascii_with_windows_line_ends_stops_the_build(self):
        bat = self.tree / "Start_GazeWake.bat"
        data = bat.read_bytes()
        bat.write_bytes(data.replace(b"\r\n", b"\n"))
        self.assert_refused(self.build(), "Start_GazeWake.bat", "CRLF")
        bat.write_bytes(data + "rem café\r\n".encode("utf-8"))
        self.assert_refused(self.build(), "Start_GazeWake.bat", "ASCII")

    def test_text_files_with_windows_line_ends_are_packed_like_a_clean_checkout_and_pictures_and_bat_files_are_not_touched(self):
        # the repository keeps text files with LF; a CRLF copy (an editor, Python's text mode, a git setting) must give the same zip as a clean checkout
        self.assertEqual(self.build().returncode, 0)
        zip_path = self.out / f"GazeWake-{__version__}.zip"
        clean = zip_path.read_bytes()
        shutil.rmtree(self.out)
        names = ("docs/USER_GUIDE.md", "gazewake/cli.py", "gazewake/web/js/main.js", "gazewake/web/index.html")
        for name in names:
            p = self.tree / name
            data = p.read_bytes()
            self.assertNotIn(b"\r", data, "the copy under test starts with plain line ends")
            p.write_bytes(data.replace(b"\n", b"\r\n"))
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(zip_path.read_bytes(), clean, "a CRLF copy must give the very same zip")
        with zipfile.ZipFile(zip_path) as zf:
            for name in names:
                self.assertNotIn(b"\r", zf.read("GazeWake/" + name), name)
            self.assertEqual(zf.read("GazeWake/Start_GazeWake.bat"), (self.tree / "Start_GazeWake.bat").read_bytes(), "a .bat file keeps its CRLF")
        picture = b"\x89PNG\r\n\x1a\n made-up picture bytes\r\n"                 # not UTF-8 text, and its signature holds a CR LF pair: the bytes must stay the file's own
        self.assertEqual(make_release.unix_line_ends("gazewake/web/x.png", picture), picture)
        self.assertEqual(make_release.unix_line_ends("Start_GazeWake.bat", b"@echo off\r\n"), b"@echo off\r\n")
        self.assertEqual(make_release.unix_line_ends("a.md", "café\r\nline\r\n".encode("utf-8")), "café\nline\n".encode("utf-8"))
        self.assertEqual(make_release.unix_line_ends("a.md", b"old mac\rline"), b"old mac\rline", "only CR LF pairs change")

    def test_a_missing_guide_stops_the_build(self):
        (self.tree / "docs" / "HAND_OVER.md").unlink()
        self.assert_refused(self.build(), "HAND_OVER.md")

    def blocklist_in_use(self, text):
        """The checker module that make_release loads, with its optional private list pointed at a made-up file in the throw-away folder (the owner's own list is never touched)."""
        listed = Path(self.tmp.name) / "list.txt"
        listed.write_bytes(text.encode("utf-8"))
        checker = make_release.load_checker()
        return checker, mock.patch.object(checker, "BLOCKLIST_FILE", listed)

    def test_a_word_of_the_owners_private_list_stops_the_build_and_is_never_repeated(self):
        word = "quokka bureau"                                           # made up
        (self.tree / "gazewake" / "notes_for_tests.py").write_text(f"# the {word} wrote this\n", encoding="utf-8")
        checker, patched = self.blocklist_in_use("# private\n" + word + "\n")
        with patched, mock.patch.object(make_release, "load_checker", lambda: checker):
            with self.assertRaises(make_release.ReleaseError) as cm:
                make_release.build(self.tree, self.out)
        self.assertIn("notes_for_tests.py, line 1", str(cm.exception))
        self.assertIn("entry 2", str(cm.exception))
        self.assertNotIn(word, str(cm.exception))
        self.assertEqual(list(self.out.glob("*")) if self.out.exists() else [], [])

    def test_a_private_list_with_a_bad_line_stops_the_build_without_a_zip(self):
        checker, patched = self.blocklist_in_use("box: 1 2 3\n")
        with patched, mock.patch.object(make_release, "load_checker", lambda: checker):
            with self.assertRaises(make_release.ReleaseError) as cm:
                make_release.build(self.tree, self.out)
        self.assertIn("line 1", str(cm.exception))
        self.assertIn("Nothing was written", str(cm.exception))
        self.assertEqual(list(self.out.glob("*")) if self.out.exists() else [], [])

    def test_a_private_list_that_names_nothing_in_the_tree_changes_nothing_in_the_zip(self):
        plain = self.build()
        self.assertEqual(plain.returncode, 0, plain.stderr)
        first = (self.out / f"GazeWake-{__version__}.zip").read_bytes()
        shutil.rmtree(self.out)
        checker, patched = self.blocklist_in_use("quokka bureau\nbox: 10.0 10.5 20.0 20.5\n")
        with patched, mock.patch.object(make_release, "load_checker", lambda: checker):
            result = make_release.build(self.tree, self.out)
        self.assertEqual(result.path.read_bytes(), first)                 # the list can only refuse a build: the bytes of a zip never depend on it

    def test_a_demo_checklist_lying_in_the_docs_folder_is_never_packed(self):
        """The demo script is an internal document of whoever runs a demo. It is not in the public tree, and a copy that is put next to the guides still stays out of the zip."""
        (self.tree / "docs" / "DEMO_CHECKLIST.md").write_text("# internal demo script\n", encoding="utf-8")
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stderr)
        with zipfile.ZipFile(self.out / f"GazeWake-{__version__}.zip") as zf:
            names = zf.namelist()
        self.assertFalse([n for n in names if "demo" in n.lower()], names)
        self.assertEqual({n for n in names if n.startswith("GazeWake/docs/")}, {"GazeWake/" + d for d in THREE_DOCS})

    def test_a_page_that_points_to_a_file_the_zip_lacks_stops_the_build(self):
        (self.tree / "gazewake" / "web" / "selftest" / "shell.js").write_text("export const x = 1;\n", encoding="utf-8")
        index = self.tree / "gazewake" / "web" / "index.html"
        text = index.read_text(encoding="utf-8")
        index.write_text(text.replace("</body>", '<script type="module" src="static/selftest/shell.js"></script>\n</body>'), encoding="utf-8")
        self.assert_refused(self.build(), "index.html", "selftest/shell.js")

    def test_a_presenter_page_that_points_up_to_a_file_the_zip_lacks_stops_the_build(self):
        """The page is in a sub-folder and says ../: the file exists in the program folder (a developer page) but is not packed, so the zip would be broken."""
        page = self.tree / "gazewake" / "web" / "stimulus" / "present.html"
        text = page.read_text(encoding="utf-8")
        self.assertIn("</body>", text)
        page.write_text(text.replace("</body>", '<script type="module" src="../selftest/stimulus_core.js"></script>\n</body>'), encoding="utf-8")
        self.assertTrue((self.tree / "gazewake" / "web" / "selftest" / "stimulus_core.js").is_file())
        self.assert_refused(self.build(), "stimulus/present.html", "selftest/stimulus_core.js")

    def test_a_presenter_module_that_imports_a_developer_file_stops_the_build(self):
        module = self.tree / "gazewake" / "web" / "stimulus" / "present.js"
        module.write_text(module.read_text(encoding="utf-8") + '\nimport "../selftest/stimulus_core.js";\n', encoding="utf-8")
        self.assert_refused(self.build(), "stimulus/present.js", "selftest/stimulus_core.js")

    def test_a_live_tab_script_that_imports_a_developer_file_stops_the_build(self):
        web = self.tree / "gazewake" / "web"
        (web / "selftest" / "live_planted_dev.js").write_text("export const x = 1;\n", encoding="utf-8")
        (web / "js" / "live_planted.js").write_text('import "../selftest/live_planted_dev.js";\nexport const y = 2;\n', encoding="utf-8")
        self.assert_refused(self.build(), "js/live_planted.js", "selftest/live_planted_dev.js")
        (web / "js" / "live_planted.js").write_text('import "./live_planted_next.js";\n', encoding="utf-8")       # ... and a made-up neighbour that does exist is fine
        (web / "js" / "live_planted_next.js").write_text("export const z = 3;\n", encoding="utf-8")
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_file_in_the_live_folder_of_a_session_cannot_get_into_the_zip(self):
        """A raw record or a session summary is only ever below the home folder; one that was dropped into the package folder is refused (a table of numbers is no type of file that a release may hold)."""
        (self.tree / "gazewake" / "live_session.raw.csv").write_text("seq,arrival_ns\n0,1\n", encoding="utf-8")
        self.assert_refused(self.build(), "live_session.raw.csv")

    def test_a_file_that_only_the_owner_of_a_pc_writes_in_the_program_folder_stops_the_build(self):
        """features.txt switches optional features on, live.json lists the devices of the owner: handed to somebody else they would switch things on or name devices, so the build stops
        (it does not leave them out quietly), in any letter case and in any folder of the package."""
        for where, name in (("", "features.txt"), ("", "live.json"), ("", "LIVE.JSON"), ("web/js/", "Features.TXT"), ("web/", "live.json")):
            with self.subTest(name):
                path = self.tree / "gazewake" / where / name
                path.write_text("live\n" if name.lower().endswith(".txt") else '{"version": 1, "sources": []}\n', encoding="utf-8")
                self.assert_refused(self.build(), name)
                path.unlink()
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_sound_file_or_a_folder_called_voice_in_the_package_stops_the_build_and_says_why(self):
        """A participant's sound belongs next to a recording on the owner's PC: one in the program folder, in any type of sound file, any letter case or a folder called voice, is refused."""
        for where, name in (("web/", "walk" + ".wav"), ("", "WALK" + ".WAV"), ("web/js/", "notes" + ".m4a"), ("", "song" + ".mp3"), ("web/css/", "x" + ".flac")):
            with self.subTest(name):
                path = self.tree / "gazewake" / where / name
                path.write_bytes(b"not really sound")
                self.assert_refused(self.build(), name, "sound file", "never in the program")
                path.unlink()
        for where in ("voice", "web/Voice", "web/js/VOICE"):
            with self.subTest(where):
                folder = self.tree / "gazewake" / where
                folder.mkdir(parents=True)
                (folder / "readme.txt").write_text("a note\n", encoding="utf-8")
                self.assert_refused(self.build(), "folder called voice", "never in the program")
                shutil.rmtree(folder)
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_face_folder_or_an_engine_description_in_the_package_stops_the_build_and_says_why(self):
        """A participant's face recording (a folder called face_camera) and a program that reads one (a folder called face_engines, an engine.json) belong on the owner's PC: one in the program folder, in
        any letter case and any folder of the package, is refused; so is a video or a table (the list of types)."""
        for top, where in (("face_camera", "face_camera"), ("web/Face_Camera", "web/Face_Camera"), ("web/js/FACE_ENGINES", "web/js/FACE_ENGINES"), ("face_tmp", "face_tmp"), ("Face_Engines", "Face_Engines/inner")):
            with self.subTest(where):
                folder = self.tree / "gazewake" / where
                folder.mkdir(parents=True)
                (folder / "readme.txt").write_text("a note\n", encoding="utf-8")
                self.assert_refused(self.build(), "face recording", "never part of the program")
                shutil.rmtree(self.tree / "gazewake" / top)
        for where, name in (("", "engine.json"), ("web/", "ENGINE.JSON"), ("web/js/", "Engine.Json")):
            with self.subTest(name):
                path = self.tree / "gazewake" / where / name
                path.write_text('{"protocol": 1}\n', encoding="utf-8")
                self.assert_refused(self.build(), name, "never part of the program")
                path.unlink()
        for name in ("participant.mp4", "table.csv", "weights.onnx"):
            with self.subTest(name):
                path = self.tree / "gazewake" / "web" / name
                path.write_bytes(b"not really")
                self.assert_refused(self.build(), name)
                path.unlink()
        r = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_missing_version_line_stops_the_build(self):
        init = self.tree / "gazewake" / "__init__.py"
        init.write_text(init.read_text(encoding="utf-8").replace("__version__", "__edition__"), encoding="utf-8")
        self.assert_refused(self.build(), "__version__")


def crawl(web: Path):
    """Every file the two app pages need, found the way a browser finds them: (files reached, [(referrer, target) that are not files under `web`])."""
    spec_js = re.compile(r"""["'`](\.{1,2}/[^"'`\s]+?\.(?:js|mjs|css))["'`]""")
    spec_css = re.compile(r"""(?:@import\s+(?:url\()?|url\()\s*["']?([^"')\s]+)""")
    attr = re.compile(r"""(?:src|href)\s*=\s*["']([^"']+)["']""")
    todo, seen, missing = [], set(), []
    for page in ("index.html", "compare.html"):
        text = (web / page).read_text(encoding="utf-8")
        for ref in attr.findall(text):
            if ref.startswith("static/"):
                todo.append((page, ref[len("static/"):]))
    while todo:
        referrer, target = todo.pop()
        if target in seen:
            continue
        seen.add(target)
        if not (web / target).is_file():
            missing.append((referrer, target))
            continue
        text = (web / target).read_text(encoding="utf-8", errors="replace")
        here = posixpath.dirname(target)
        if target.endswith(".css"):
            found = [m for m in spec_css.findall(text) if not re.match(r"(?i)(data:|https?:|//|/|#)", m)]
        elif target.endswith((".js", ".mjs")):
            found = spec_js.findall(text)
        else:
            continue
        for m in found:
            todo.append((target, posixpath.normpath(posixpath.join(here, m))))
    return seen, missing


def crawl_presenter(web: Path, page: str = "stimulus/present.html"):
    """Every file the presenter page needs, found the way a browser finds them: relative to the page, "../" followed. (files reached, relative to `web`; [(referrer, target) that are
    not files under `web`, including every reference that climbs out of it]). The page is read with an HTML parser, the modules and style sheets with the same patterns as crawl()."""
    from html.parser import HTMLParser

    class Refs(HTMLParser):
        def __init__(self):
            super().__init__()
            self.found = []

        def handle_starttag(self, tag, attrs):
            for k, v in attrs:
                if k in ("src", "href") and v:
                    self.found.append(v)
    spec_js = re.compile(r"""["'`](\.{1,2}/[^"'`\s]+?\.(?:js|mjs|css))["'`]""")
    spec_css = re.compile(r"""(?:@import\s+(?:url\()?|url\()\s*["']?([^"')\s]+)""")
    parser = Refs()
    parser.feed((web / page).read_text(encoding="utf-8"))
    local = lambda ref: not re.match(r"(?i)([a-z][a-z0-9+.-]*:|//|/|#)", ref)      # noqa: E731 - not a scheme (data:, https:), not absolute, not a fragment
    todo = [(page, posixpath.normpath(posixpath.join(posixpath.dirname(page), r.split("#")[0].split("?")[0]))) for r in parser.found if local(r) and r.split("#")[0]]
    seen, missing = set(), []
    while todo:
        referrer, target = todo.pop()
        if target in seen:
            continue
        seen.add(target)
        inside = not (target.startswith("..") or posixpath.isabs(target)) and (web / target).resolve().is_relative_to(web.resolve())
        if not inside or not (web / target).is_file():
            missing.append((referrer, target))
            continue
        if target.endswith((".html", ".js", ".mjs", ".css")):
            text = (web / target).read_text(encoding="utf-8", errors="replace")
            here = posixpath.dirname(target)
            found = [m for m in spec_css.findall(text) if local(m)] if target.endswith(".css") else spec_js.findall(text)
            for m in found:
                todo.append((target, posixpath.normpath(posixpath.join(here, m))))
    return seen, missing


class Server:
    """The real server, started from the unpacked folder (run_gazewake.py --no-browser --port 0) on one export; stopped by stop() / the test's clean-up."""

    def __init__(self, case: unittest.TestCase, export, db, extra_env=None):
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(STATE["program"] / "run_gazewake.py"), "--no-browser", "--zip", str(export), "--port", "0"]
        if db:
            cmd += ["--db", str(db)]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=STATE["base"], env=child_env(extra_env), text=True,
                                     encoding="utf-8", errors="replace")
        self.lines: queue.Queue = queue.Queue()
        self.shown: list[str] = []
        self.reader = threading.Thread(target=lambda: [self.lines.put(line) for line in self.proc.stdout], daemon=True)
        self.reader.start()
        case.addCleanup(self.stop)
        self.port = self.base = None
        deadline = time.time() + 90
        while time.time() < deadline and self.port is None:
            try:
                line = self.lines.get(timeout=1)
            except queue.Empty:
                case.assertIsNone(self.proc.poll(), "the server stopped early:\n" + "".join(self.shown))
                continue
            self.shown.append(line)
            m = re.search(r"GazeWake is running at http://127\.0\.0\.1:(\d+)(/t/[A-Za-z0-9_-]+/)", line)
            if m:
                self.port, self.base = int(m.group(1)), m.group(2)
        case.assertIsNotNone(self.port, "the server did not report its address:\n" + "".join(self.shown))

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}{self.base}"

    def stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(30)
        self.reader.join(10)
        if not self.proc.stdout.closed:
            self.proc.stdout.close()

    def get(self, path, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.request("GET", self.base + path, headers=headers)
            r = c.getresponse()
            return r.status, r.getheader("Content-Type") or "", r.read()
        finally:
            c.close()

    def send(self, method, path, obj):
        """A write with the right Origin and content type: (status, content type, body)."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.request(method, self.base + path, body=json.dumps(obj), headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"})
            r = c.getresponse()
            return r.status, r.getheader("Content-Type") or "", r.read()
        finally:
            c.close()


@unittest.skipUnless(os.name == "nt", "GazeWake is for Windows 11 only")
class RunFromTheUnpackedFolder(unittest.TestCase):
    def run_py(self, python, *args, extra_env=None):
        return subprocess.run([python, "-I", "-B", "-X", "utf8", str(STATE["program"] / "run_gazewake.py"), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, cwd=STATE["base"], env=child_env(extra_env), timeout=180)

    def run_bat(self, *args, extra_env=None):
        bat = STATE["program"] / "Start_GazeWake.bat"
        command = "& '%s' %s; exit $LASTEXITCODE" % (str(bat).replace("'", "''"), " ".join(args))
        return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, cwd=STATE["base"], env=child_env(extra_env), timeout=180)

    def assert_folder_untouched(self):
        self.assertEqual(listing(STATE["program"]), STATE["listing_before"], "running the program wrote something into its own folder")

    def test_version_and_doctor_work_from_a_folder_with_a_space_and_an_accent(self):
        self.assertIn("Ä", str(STATE["program"]))
        self.assertIn(" ", str(STATE["program"]))
        pythons = [sys.executable]
        other = find_python_311()
        if other:
            pythons.append(other)
        for python in pythons:
            with self.subTest(python=python):
                r = self.run_py(python, "--version")
                self.assertEqual((r.returncode, r.stdout.strip()), (0, f"GazeWake {__version__}"), r.stderr)
                r = self.run_py(python, "--doctor", "--data-root", str(STATE["data_root"]))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn(f"GazeWake {__version__} - check of this PC", r.stdout)
                self.assertIn("1 recording found", r.stdout)
                self.assertNotIn("Traceback", r.stdout + r.stderr)
                self.assertNotIn("SampleWalks", r.stdout)                  # the report names no folders
        self.assert_folder_untouched()

    def test_the_bat_file_starts_the_program_from_powershell(self):
        r = self.run_bat("--version", extra_env={"GAZEWAKE_PYTHON": sys.executable})      # the Python that runs this test (so a 3.11 run really uses 3.11)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"GazeWake {__version__}", r.stdout)
        r = self.run_bat("--version")                                                      # as a double-click does it: py launcher, then python on the PATH
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"GazeWake {__version__}", r.stdout)
        r = self.run_bat("--doctor", "--data-root", "'%s'" % str(STATE["data_root"]).replace("'", "''"), extra_env={"GAZEWAKE_PYTHON": sys.executable})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("check of this PC", r.stdout)
        self.assert_folder_untouched()

    def test_the_pages_point_only_to_files_that_are_in_the_zip(self):
        web, repo_web = STATE["program"] / "gazewake" / "web", ROOT / "gazewake" / "web"
        seen, missing = crawl(web)
        baseline_seen, baseline_missing = crawl(repo_web)
        reached = {t for t in seen if (web / t).is_file()}
        self.assertGreater(len(reached), 25)
        for needed in ("js/main.js", "js/compare.js", "js/map.js", "js/analysis.js", "vendor/leaflet/leaflet.js", "vendor/leaflet/leaflet.css", "css/app.css", "css/compare.css"):
            self.assertIn(needed, reached)
        # the same files as in the repository, apart from the developer self-test pages
        self.assertEqual(reached, {t for t in baseline_seen if (repo_web / t).is_file() and not t.startswith("selftest/")})
        # a file that exists in the repository but not in the zip would be a packing fault: only the developer-only import may be one
        faults = {(a, b) for a, b in missing if (repo_web / b).is_file()}
        self.assertLessEqual(faults, DEV_ONLY, "the pages ask for files the zip does not hold")
        # what is missing in the repository too is an older, known fact (Leaflet's pictures are left out on purpose)
        self.assertEqual({b for a, b in missing if not (repo_web / b).is_file()}, {b for _, b in baseline_missing})
        self.assertLessEqual({b for _, b in baseline_missing}, BY_DESIGN_ABSENT)

    def test_the_real_server_runs_from_the_unpacked_folder_on_a_synthetic_export(self):
        server = Server(self, STATE["export"], STATE["db"])
        port, get, shown = server.port, server.get, server.shown
        status, ctype, body = get("")
        self.assertEqual(status, 200)
        self.assertTrue(ctype.startswith("text/html"), ctype)
        html = body.decode("utf-8")
        self.assertIn("static/js/main.js", html)
        status, _, body = get("api/library")
        library = json.loads(body)
        self.assertEqual((status, len(library)), (200, 1))
        rid = library[0]["rid"]
        status, ctype, body = get(f"api/rec/{rid}/session")
        self.assertEqual(status, 200, body[:200])
        self.assertTrue(ctype.startswith("application/json"), ctype)
        session = json.loads(body)
        self.assertGreater(session["duration_ms"], 15000)
        self.assertGreater(len(session["tracks"]), 3)                      # eye-tracker lines plus the database signals
        self.assertIn("metrics", session["features"])                      # the analysis features were found in the unpacked package
        self.assertIn("aoi", session["features"])                          # the areas of interest are a built-in feature: their modules are in the package too
        self.assertIn("clap_sync", session["features"])                    # so is the clap search (gazewake/clap_sync.py, api_clap_sync.py, audio_track.py)
        self.assertIn("motion_match", session["features"])                 # and, dormant until an imported movement file exists, its second half (motion_match.py, api_motion_match.py)
        self.assertIn("stats", session["features"])                        # and the Statistics tab (gazewake/stats.py, tidy.py, api_stats.py, api_stats_compare.py)
        self.assertIn("physio", session["features"])                       # and, dormant until a signals file has a suitable column, skin conductance and beat intervals (physio.py)
        self.assertIn("survey", session["features"])                       # and the Survey tab (survey.py, survey_import.py, survey_store.py, api_survey.py)
        # The first optional module exists (stimulus): this child has no switch, so no optional feature may be on. A developer's own GAZEWAKE_FEATURES would show up
        # here (TheChildEnvironment below checks that child_env() drops it); the test of the stimulus feature switches it on on purpose.
        self.assertEqual(set(session["features"]) & set(features.OPTIONAL_FEATURES), set(), "an optional feature is on although this run never switched one on")
        status, ctype, body = get("compare")
        self.assertEqual(status, 200)
        self.assertIn("static/js/compare.js", body.decode("utf-8"))
        status, ctype, body = get(f"video/{rid}.mp4", Range="bytes=0-99")
        self.assertEqual((status, len(body)), (206, 100))
        # every file the pages need is served; the developer pages are not part of the program
        seen, _ = crawl(STATE["program"] / "gazewake" / "web")
        for target in sorted(seen):
            if not (STATE["program"] / "gazewake" / "web" / target).is_file():
                continue
            status, ctype, body = get("static/" + target)
            if features.static_off(target, set()):                       # a file of an optional feature that this run never switched on (the viewer links the style sheet of the stimulus notes lazily)
                self.assertEqual(status, 404, target)
                continue
            self.assertEqual(status, 200, target)
            self.assertRegex(ctype, r"^(text/(html|javascript|css)|application/json)", target)
        for gone in ("static/selftest/e2e.js", "static/selftest/shell.html", "static/spike.js", "spike.html", "static/index.html"):
            self.assertEqual(get(gone)[0], 404, gone)
        self.assertEqual(get("api/library")[0], 200)
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        c.request("GET", "/t/not-the-token/api/library")
        self.assertEqual(c.getresponse().status, 404)
        c.close()
        server.stop()
        self.assert_folder_untouched()
        self.assertNotIn("Traceback", "".join(shown))


@unittest.skipUnless(os.name == "nt", "GazeWake is for Windows 11 only")
class TheStimulusFeatureInTheUnpackedProgram(unittest.TestCase):
    """The feature that is off until it is switched on, in the program as a user gets it: no route and no folder without the switch; with it the presenter page and every file
    it loads are served, and a run can be started, saved and read back."""

    def test_off_without_the_switch_and_on_with_it(self):
        home = STATE["base"] / "home" / "stimulus"
        self.assertFalse(home.exists())
        off = Server(self, STATE["export"], STATE["db"])
        rid = json.loads(off.get("api/library")[2])[0]["rid"]
        self.assertNotIn("stimulus", json.loads(off.get(f"api/rec/{rid}/session")[2])["features"])
        for path in ("api/stimulus/runs", f"api/rec/{rid}/stimulus", f"api/rec/{rid}/stimulus/preview", f"api/stimulus/runs/{'0' * 16}/log.csv"):
            self.assertEqual(off.get(path)[0], 404, path)
        self.assertEqual(off.send("POST", "api/stimulus/runs", {})[0], 404)
        self.assertEqual(off.send("PUT", f"api/stimulus/runs/{'0' * 16}/parts/0", {})[0], 404)
        for name in ("stimulus/present.html", "stimulus/present.js", "stimulus/stimulus_core.js", "js/stimulus.js", "css/stimulus.css", "css/stimulus_present.css",
                     "STIMULUS/Present.html", "Js/Stimulus.js"):      # no page, no script and no style sheet of the feature while it is switched off (the letter case does not matter on NTFS)
            self.assertEqual(off.get("static/" + name)[0], 404, name)
        self.assertEqual(off.get("static/js/analysis.js")[0], 200)
        off.stop()
        self.assertFalse(home.exists(), "the program made the folder of the runs without the switch")
        self.assertNotIn("Traceback", "".join(off.shown))

        on = Server(self, STATE["export"], STATE["db"], extra_env={"GAZEWAKE_FEATURES": "stimulus"})
        rid = json.loads(on.get("api/library")[2])[0]["rid"]                  # (a recording's id is made again at every start)
        self.assertIn("stimulus", json.loads(on.get(f"api/rec/{rid}/session")[2])["features"])
        status, ctype, body = on.get("api/stimulus/runs")
        self.assertEqual((status, ctype.split(";")[0], json.loads(body)["runs"]), (200, "application/json", []))
        self.assertFalse(home.exists(), "listing made the folder")
        web = STATE["program"] / "gazewake" / "web"
        seen, missing = crawl_presenter(web)
        self.assertEqual(missing, [])
        for target in sorted(seen):
            status, ctype, body = on.get("static/" + target)
            self.assertEqual(status, 200, target)
            self.assertRegex(ctype, r"^(text/(html|javascript|css)|application/json)", target)
            self.assertEqual(body, (web / target).read_bytes(), target)
        from test_stimulus_store import events, header, parts_of
        status, _, body = on.send("POST", "api/stimulus/runs", {**header(label="P01"), "budget_estimate_bytes": 1})
        self.assertEqual(status, 200, body)
        run_id = json.loads(body)["run_id"]
        for p in parts_of():
            self.assertEqual(on.send("PUT", f"api/stimulus/runs/{run_id}/parts/{p['n']}", p)[0], 200)
        status, _, body = on.send("POST", f"api/stimulus/runs/{run_id}/finish", {"summary": {}, "parts": 3, "events": len(events())})
        self.assertEqual((status, json.loads(body)["status"]), (200, "complete"))
        listing = json.loads(on.get("api/stimulus/runs")[2])
        self.assertEqual([(e["run_id"], e["label"], e["n_shown"]) for e in listing["runs"]], [(run_id, "P01", 4)])
        status, ctype, body = on.get(f"api/stimulus/runs/{run_id}/log.csv")
        self.assertEqual((status, ctype), (200, "text/csv; charset=utf-8"))
        self.assertTrue(body.startswith(b"\xef\xbb\xbfposition,step,id,kind"))
        on.stop()
        self.assertEqual(sorted(p.name for p in home.iterdir()), [f"run_{run_id}.json"])
        self.assertEqual(listing_of(STATE["program"]), STATE["listing_before"], "running the program wrote something into its own folder")
        self.assertNotIn("Traceback", "".join(on.shown))


@unittest.skipUnless(os.name == "nt", "GazeWake is for Windows 11 only")
class TheLiveFeatureInTheUnpackedProgram(unittest.TestCase):
    """The feature that is off until it is switched on, in the program as a user gets it: no route, no page file and no folder without the switch; with it (and a live.json that the test
    wrote, as the owner would) the tab's files are served, a made-up source runs in its own thread, a recording is made, stopped and listed, and nothing is written into the
    program's own folder. Made-up data only; no device, no network."""

    SOURCE = {"id": "demo", "kind": "simulated", "label": "Made-up wave", "rate_hz": 100, "channels": [{"label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 2, "amplitude": 1, "offset": 0}]}
    POSTS = ("api/live/reload", "api/live/poll", "api/live/sources/demo/start", "api/live/sources/demo/stop", "api/live/record/start", "api/live/record/stop",
             "api/live/sessions/20231114-221320/rebuild")

    def home_with_live_json(self, name: str) -> Path:
        home = STATE["base"] / name
        home.mkdir(parents=True)
        (home / "live.json").write_text(json.dumps({"version": 1, "sources": [self.SOURCE]}), encoding="utf-8")
        return home

    def test_off_without_the_switch_and_on_with_it(self):
        home = self.home_with_live_json("live_home_off")
        off = Server(self, STATE["export"], STATE["db"], extra_env={"GAZEWAKE_HOME": str(home)})
        rid = json.loads(off.get("api/library")[2])[0]["rid"]
        self.assertNotIn("live", json.loads(off.get(f"api/rec/{rid}/session")[2])["features"])
        for path in ("api/live/status", "api/live/sessions", "api/live/sessions/20231114-221320"):
            self.assertEqual(off.get(path)[0], 404, path)
        for path in self.POSTS:
            self.assertEqual(off.send("POST", path, {})[0], 404, path)
        for name in ("js/live.js", "css/live.css", "js/livechart.js", "JS/Live.js", "Css/LIVE.css", "js%2Flive.js", "js/%6Cive.js"):      # no script and no style sheet of the tab while it is switched off
            self.assertEqual(off.get("static/" + name)[0], 404, name)
        for rel in features.OPTIONAL_FEATURE_STATIC["live"]:
            self.assertEqual(off.get("static/" + rel)[0], 404, rel)
        self.assertEqual(off.get("static/js/analysis.js")[0], 200)
        off.stop()
        self.assertEqual(sorted(p.name for p in home.iterdir() if p.name != "annotations"), ["live.json"], "the program made something in its folder without the switch")        # (its notes folder is the program's own)
        self.assertNotIn("Traceback", "".join(off.shown))

        on_home = self.home_with_live_json("live_home_on")
        on = Server(self, STATE["export"], STATE["db"], extra_env={"GAZEWAKE_FEATURES": "live", "GAZEWAKE_HOME": str(on_home)})
        rid = json.loads(on.get("api/library")[2])[0]["rid"]
        self.assertIn("live", json.loads(on.get(f"api/rec/{rid}/session")[2])["features"])
        web = STATE["program"] / "gazewake" / "web"
        served = [rel for rel in features.OPTIONAL_FEATURE_STATIC["live"] if (web / rel).is_file()]
        self.assertTrue(served, "the tab has page files")
        for rel in served:
            status, ctype, body = on.get("static/" + rel)
            self.assertEqual(status, 200, rel)
            self.assertRegex(ctype, r"^(text/(javascript|css)|application/javascript)", rel)
            self.assertEqual(body, (web / rel).read_bytes(), rel)
        status, ctype, body = on.get("api/live/status")
        self.assertEqual((status, ctype.split(";")[0]), (200, "application/json"))
        contract_live_ok = contract_live.check_status(json.loads(body), config_state="ok", sources=["demo"])
        self.assertEqual(contract_live_ok, [])
        self.assertEqual(sorted(p.name for p in on_home.iterdir() if p.name != "annotations"), ["live.json"], "asking for the status made something")
        self.assertEqual(on.send("POST", "api/live/sources/demo/start", {})[0], 200)
        deadline, answer = time.monotonic() + 90, None
        while time.monotonic() < deadline:                                # a bounded wait for twenty rows of the made-up source (no pause of a fixed length)
            status, _, body = on.send("POST", "api/live/poll", {"streams": {"demo": {"cursor": 0}}})
            answer = json.loads(body)
            if status == 200 and answer["streams"]["demo"]["n"] >= 20:
                break
            time.sleep(0.02)
        self.assertEqual(contract_live.check_poll(answer, {"demo": 1}), [])
        self.assertGreaterEqual(answer["streams"]["demo"]["n"], 20)
        self.assertEqual((answer["streams"]["demo"]["verification"], answer["streams"]["demo"]["dropped_before"]), ("synthetic", 0))
        status, _, body = on.send("POST", "api/live/record/start", {"label": "P01"})
        self.assertEqual(status, 200, body)
        sid = json.loads(body)["recording"]["id"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            rows = json.loads(on.send("POST", "api/live/poll", {"streams": {"demo": {}}})[2])["recording"]["streams"]["demo"]["rows"]
            if rows >= 10:
                break
            time.sleep(0.02)
        status, _, body = on.send("POST", "api/live/record/stop", {})
        self.assertEqual(status, 200, body)
        self.assertEqual(contract_live.check_session_answer(json.loads(body), record_stop=True), [])
        summary = json.loads(body)["session"]
        self.assertEqual((summary["id"], summary["state"], summary["signals_state"], summary["contains_simulated"]), (sid, "closed", "ready", True))
        listing_ = json.loads(on.get("api/live/sessions")[2])
        self.assertEqual(contract_live.check_sessions(listing_), [])
        self.assertEqual([(s["id"], s["state"]) for s in listing_["sessions"]], [(sid, "closed")])
        self.assertEqual(on.send("POST", "api/live/sources/demo/stop", {})[0], 200)
        self.assertEqual(on.send("POST", "api/live/reload", {})[0], 200)
        on.stop()
        self.assertEqual(sorted(p.name for p in on_home.iterdir() if p.name != "annotations"), ["live", "live.json"])
        self.assertEqual([p.name for p in (on_home / "live").iterdir()], ["sessions"])
        self.assertEqual(listing_of(STATE["program"]), STATE["listing_before"], "running the program wrote something into its own folder")
        self.assertNotIn("Traceback", "".join(on.shown))


def listing_of(folder: Path) -> list[str]:
    return listing(folder)


@unittest.skipUnless(os.name == "nt", "GazeWake is for Windows 11 only")
class TheVoiceFeatureInTheUnpackedProgram(unittest.TestCase):
    """The add-on that is off until it is switched on, in the program as a user gets it: no route, no page file and nothing made without the switch; with it (and a made-up recording that has a
    folder called voice with a made-up sound file next to it, as the owner would put it) the tab's files are served, the gate holds, an analysis runs on its own thread, the numbers come out as a file
    that the importer reads, and nothing is written into the program's own folder or the home folder. Made-up data only."""

    def make_case(self):
        base = STATE["base"] / "voice_case_on" / "eyetracker"
        base.mkdir(parents=True)
        synthetic.build_export_zip(base / "export.zip", seconds=20, fps=15, deflate=False)
        import voice_world
        (base / "voice").mkdir()
        (base / "voice" / "participant.wav").write_bytes(voice_world.tone_wav(10.0))
        return base / "export.zip"

    def test_off_without_the_switch_and_on_with_it(self):
        home = STATE["base"] / "home"
        export = self.make_case()
        before = listing_of(STATE["base"] / "voice_case_on")
        off = Server(self, export, None)
        rid = json.loads(off.get("api/library")[2])[0]["rid"]
        self.assertNotIn("voice", json.loads(off.get(f"api/rec/{rid}/session")[2])["features"])
        for tail in ("", "/progress", "/result", "/sound_estimates.csv"):
            self.assertEqual(off.get(f"api/rec/{rid}/voice{tail}")[0], 404, tail)
        for tail in ("confirm", "revoke", "analyse", "cancel", "forget"):
            self.assertEqual(off.send("POST", f"api/rec/{rid}/voice/{tail}", {})[0], 404, tail)
        for name in ("js/voice.js", "css/voice.css", "JS/Voice.js", "Css/VOICE.css", "js%2Fvoice.js", "js/%76oice.js"):      # no script and no style sheet of the tab while the add-on is switched off
            self.assertEqual(off.get("static/" + name)[0], 404, name)
        for rel in features.OPTIONAL_FEATURE_STATIC["voice"]:
            self.assertEqual(off.get("static/" + rel)[0], 404, rel)
        self.assertEqual(off.get("static/js/analysis.js")[0], 200)
        off.stop()
        self.assertEqual(listing_of(STATE["base"] / "voice_case_on"), before, "the program made or changed something next to the recording without the switch")
        self.assertFalse([p for p in home.rglob("*") if "voice" in p.name.lower()], "the program made something called voice in its folder")
        self.assertNotIn("Traceback", "".join(off.shown))

        on = Server(self, export, None, extra_env={"GAZEWAKE_FEATURES": "voice"})
        rid = json.loads(on.get("api/library")[2])[0]["rid"]
        self.assertIn("voice", json.loads(on.get(f"api/rec/{rid}/session")[2])["features"])
        web = STATE["program"] / "gazewake" / "web"
        for rel in [rel for rel in features.OPTIONAL_FEATURE_STATIC["voice"] if (web / rel).is_file()]:
            status, ctype, body = on.get("static/" + rel)
            self.assertEqual(status, 200, rel)
            self.assertEqual(body, (web / rel).read_bytes(), rel)
        status, ctype, body = on.get(f"api/rec/{rid}/voice")
        self.assertEqual((status, ctype.split(";")[0]), (200, "application/json"))
        doc = json.loads(body)
        self.assertEqual(contract_voice.check_status(doc, state="needs_confirmation"), [])
        status, _, body = on.send("POST", f"api/rec/{rid}/voice/analyse", {})
        self.assertEqual((status, json.loads(body)["code"]), (412, "not_confirmed"), "not confirmed: nothing is analysed")
        status, _, body = on.send("POST", f"api/rec/{rid}/voice/confirm", {"version": doc["confirmation"]["version"], "mark": doc["file"]["mark"]})
        self.assertEqual(status, 200, body)
        status, _, body = on.send("POST", f"api/rec/{rid}/voice/analyse", {})
        self.assertEqual(status, 202, body)
        deadline, state = time.monotonic() + 180, None
        while time.monotonic() < deadline:                                # a bounded wait on a condition (the job runs on its own thread), not a pause of a fixed length
            state = json.loads(on.get(f"api/rec/{rid}/voice")[2])["state"]
            if state != "running":
                break
            time.sleep(0.05)
        self.assertEqual(state, "done")
        status, ctype, body = on.get(f"api/rec/{rid}/voice/sound_estimates.csv?offset_s=1")
        self.assertEqual((status, ctype), (200, "text/csv; charset=utf-8"))
        self.assertEqual(contract_voice.check_csv_response({"content-type": ctype, "content-disposition": 'attachment; filename="sound_estimates.csv"'}, body, name="sound_estimates.csv"), [])
        self.assertEqual(body.count(b"\r\n"), 51)
        self.assertEqual(on.send("POST", f"api/rec/{rid}/voice/revoke", {})[0], 200)
        self.assertEqual(on.get(f"api/rec/{rid}/voice/sound_estimates.csv")[0], 409)
        on.stop()
        self.assertEqual(listing_of(STATE["base"] / "voice_case_on"), before, "the program made or changed something next to the recording (the sound file is only read)")
        self.assertEqual(listing_of(STATE["program"]), STATE["listing_before"], "running the program wrote something into its own folder")
        self.assertFalse([p for p in home.rglob("*") if "voice" in p.name.lower()], "the add-on stores nothing: it made something called voice in the home folder")
        self.assertNotIn("Traceback", "".join(on.shown))


@unittest.skipUnless(os.name == "nt", "GazeWake is for Windows 11 only")
class TheFaceFeatureInTheUnpackedProgram(unittest.TestCase):
    """The add-on that is off until it is switched on, in the program as a user gets it: no route, no page file and nothing made without the switch; with it (and a made-up recording that has a
    folder called face_camera with a made-up table of numbers next to it, as the owner would put it) the tab's files are served, the gate holds, a reading runs on its own thread, the numbers come out
    as a file, and nothing is written into the program's own folder, next to the recording, or (after the numbers are forgotten) into the home folder. No engine, no face, made-up data only."""

    def make_case(self):
        base = STATE["base"] / "face_case_on" / "eyetracker"
        base.mkdir(parents=True)
        synthetic.build_export_zip(base / "export.zip", seconds=20, fps=15, deflate=False)
        import face_io_world
        (base / "face_camera").mkdir()
        (base / "face_camera" / "participant.csv").write_bytes(face_io_world.table_text().encode("utf-8"))
        return base / "export.zip"

    def test_off_without_the_switch_and_on_with_it(self):
        home = STATE["base"] / "home"
        export = self.make_case()
        before = listing_of(STATE["base"] / "face_case_on")
        off = Server(self, export, None)
        rid = json.loads(off.get("api/library")[2])[0]["rid"]
        self.assertNotIn("face", json.loads(off.get(f"api/rec/{rid}/session")[2])["features"])
        for tail in ("", "/progress"):
            self.assertEqual(off.get(f"api/rec/{rid}/face{tail}")[0], 404, tail)
        self.assertEqual(off.get(f"api/rec/{rid}/export/face.csv")[0], 404)
        for tail in ("confirm", "revoke", "start", "cancel", "attach", "forget"):
            self.assertEqual(off.send("POST", f"api/rec/{rid}/face/{tail}", {})[0], 404, tail)
        for name in ("js/face.js", "css/face.css", "JS/Face.js", "Css/FACE.css", "js%2Fface.js", "js/%66ace.js"):      # no script and no style sheet of the tab while the add-on is switched off
            self.assertEqual(off.get("static/" + name)[0], 404, name)
        for rel in features.OPTIONAL_FEATURE_STATIC["face"]:
            self.assertEqual(off.get("static/" + rel)[0], 404, rel)
        self.assertEqual(off.get("static/js/analysis.js")[0], 200)
        off.stop()
        self.assertEqual(listing_of(STATE["base"] / "face_case_on"), before, "the program made or changed something next to the recording without the switch")
        self.assertFalse([p for p in home.rglob("*") if "face" in p.name.lower()], "the program made something called face in its folder")
        self.assertNotIn("Traceback", "".join(off.shown))
        self.assertFalse(re.search(r"(?i)\bface\b", "".join(off.shown)), "the program says something about the add-on that is switched off")

        on = Server(self, export, None, extra_env={"GAZEWAKE_FEATURES": "face"})
        rid = json.loads(on.get("api/library")[2])[0]["rid"]
        self.assertIn("face", json.loads(on.get(f"api/rec/{rid}/session")[2])["features"])
        web = STATE["program"] / "gazewake" / "web"
        for rel in [rel for rel in features.OPTIONAL_FEATURE_STATIC["face"] if (web / rel).is_file()]:
            status, ctype, body = on.get("static/" + rel)
            self.assertEqual(status, 200, rel)
            self.assertEqual(body, (web / rel).read_bytes(), rel)
        status, ctype, body = on.get(f"api/rec/{rid}/face")
        self.assertEqual((status, ctype.split(";")[0]), (200, "application/json"))
        doc = json.loads(body)
        self.assertEqual(contract_face.check_status(doc, state="needs_confirmation"), [])
        status, _, body = on.send("POST", f"api/rec/{rid}/face/start", {})
        self.assertEqual((status, json.loads(body)["code"]), (412, "not_confirmed"), "not confirmed: nothing is read")
        status, _, body = on.send("POST", f"api/rec/{rid}/face/confirm", {"version": doc["confirmation"]["version"], "mark": doc["file"]["mark"], "engine": None, "reference": "Form 12", "licence_checked": False})
        self.assertEqual(status, 200, body)
        status, _, body = on.send("POST", f"api/rec/{rid}/face/start", {})
        self.assertEqual(status, 202, body)
        deadline, state = time.monotonic() + 180, None
        while time.monotonic() < deadline:                                # a bounded wait on a condition (the reading runs on its own thread), not a pause of a fixed length
            state = json.loads(on.get(f"api/rec/{rid}/face")[2])["state"]
            if state != "running":
                break
            time.sleep(0.05)
        self.assertEqual(state, "done")
        self.assertEqual(on.send("POST", f"api/rec/{rid}/face/attach", {})[0], 200)
        session = json.loads(on.get(f"api/rec/{rid}/session")[2])
        self.assertEqual([t["id"] for t in session["tracks"] if t["id"].startswith("face_")], ["face_au01_r_est", "face_au12_r_est", "face_au12_c_est", "face_usable_est"])
        status, ctype, body = on.get(f"api/rec/{rid}/export/face.csv")
        self.assertEqual((status, ctype), (200, "text/csv; charset=utf-8"))
        self.assertEqual(contract_face.check_csv_response({"content-type": ctype, "content-disposition": 'attachment; filename="face_estimates.csv"'}, body, rows=13), [])
        for rel in ("export/table.csv", "export/segments.csv", "metrics"):                        # the lines of the face camera are restricted: they reach neither the table nor the numbers
            status, _, body = on.get(f"api/rec/{rid}/{rel}")
            self.assertEqual(status, 200, rel)
            self.assertNotIn(b"face_", body, rel)
        self.assertEqual(on.send("POST", f"api/rec/{rid}/face/revoke", {})[0], 200)
        self.assertEqual(on.get(f"api/rec/{rid}/export/face.csv")[0], 412)
        on.stop()
        self.assertEqual(listing_of(STATE["base"] / "face_case_on"), before, "the program made or changed something next to the recording (the table is only read)")
        self.assertEqual(listing_of(STATE["program"]), STATE["listing_before"], "running the program wrote something into its own folder")
        self.assertFalse([p for p in home.rglob("*") if "face" in p.name.lower()], "the numbers were forgotten: something called face is left in the home folder")
        self.assertNotIn("Traceback", "".join(on.shown))


class TheChildEnvironment(unittest.TestCase):
    """What a developer has set for GazeWake on this PC (the switch for optional features, the settings folder) never reaches the program started here."""

    def test_the_developers_switch_for_optional_features_is_not_passed_on_but_a_test_can_set_one(self):
        with mock.patch.dict(os.environ, {"GAZEWAKE_FEATURES": "stimulus,live,face,voice", "GAZEWAKE_HOME": str(STATE["base"] / "elsewhere")}):
            env = child_env()
            deliberate = child_env({"GAZEWAKE_FEATURES": "voice"})
        self.assertNotIn("GAZEWAKE_FEATURES", env)
        self.assertEqual(env["GAZEWAKE_HOME"], str(STATE["base"] / "home"))
        self.assertEqual(deliberate["GAZEWAKE_FEATURES"], "voice")


CLIP = os.environ.get("GAZEWAKE_TEST_CLIP")
BROWSER = os.environ.get("GAZEWAKE_BROWSER") == "1" and bool(CLIP) and Path(CLIP).is_file()


def browser_problems(page) -> list[str]:
    """Everything the page itself reported as wrong since it was opened: script errors, errors in the console, requests that failed or were refused.
    (The browser's own request for /favicon.ico is left out: the app pages name no icon, so the server answers 404 to the browser's default guess.)"""
    found = []
    for e in page.events:
        p = e.get("params", {})
        if e["method"] == "Runtime.exceptionThrown":
            found.append("script error: " + str(p.get("exceptionDetails", {}).get("text")))
        elif e["method"] == "Runtime.consoleAPICalled" and p.get("type") == "error":
            found.append("console error")
        elif e["method"] == "Log.entryAdded" and p.get("entry", {}).get("level") == "error" and not str(p["entry"].get("url", "")).endswith("/favicon.ico"):
            found.append("log error: " + str(p["entry"].get("text")) + " " + str(p["entry"].get("url", "")))
    failed = page.evaluate("performance.getEntriesByType('resource').filter(e => (e.responseStatus >= 400 || e.responseStatus === 0) && !e.name.endsWith('/favicon.ico')).map(e => e.name.split('/static/').pop())")
    return found + ["request failed: " + str(f) for f in failed]


@unittest.skipUnless(os.name == "nt" and BROWSER, "browser test: run tools/run_tests.py --browser with GAZEWAKE_TEST_CLIP set to a synthetic clip")
class InEdge(unittest.TestCase):
    def test_the_viewer_and_the_comparison_page_load_in_edge_from_the_unpacked_folder(self):
        import cdp
        os.environ["GAZEWAKE_TEST_CLIP"] = CLIP
        synthetic.SCENE_SIZE = (640, 480)                              # the test clip is 640 x 480 (as in tools/e2e.py)
        clip, pts = synthetic.test_clip()
        export = STATE["base"] / "clip export.zip"
        info = synthetic.build_export_zip(export, seconds=round(pts[-1] / 1000 + 1), video_bytes=clip)
        db = STATE["base"] / "clip database.sqlite"
        synthetic.build_urban_heat_db(db, export=info)
        server = Server(self, export, db)
        rid = json.loads(server.get("api/library")[2])[0]["rid"]
        with cdp.Edge() as edge:
            page = edge.new_page()
            page.set_viewport(1470, 805)
            page.navigate(server.url + f"?rid={rid}")
            page.wait_for("document.querySelector('#app') && document.querySelector('#app').dataset.state === 'ready'", 90)
            page.wait_for("document.querySelector('video') && document.querySelector('video').readyState >= 2", 60)
            self.assertGreater(page.evaluate("document.querySelector('video').videoWidth"), 0, "the video from the unpacked folder did not decode")
            page.pump(2)
            self.assertEqual(browser_problems(page), [])
            page.navigate(server.url + f"compare?rid={rid}")
            page.wait_for("document.querySelector('.cmp') !== null && document.querySelector('.cmp').dataset.state === 'ready'", 90)
            page.pump(1)
            self.assertEqual(browser_problems(page), [])
        server.stop()
        self.assertEqual(listing(STATE["program"]), STATE["listing_before"], "running the program wrote something into its own folder")


if __name__ == "__main__":
    unittest.main(verbosity=2)
