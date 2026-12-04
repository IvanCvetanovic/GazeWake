"""A recording zip on a network is refused BEFORE anything is asked of the disk, in every way that a zip can reach the desktop app (gazewake_qt/data.py, __main__.py).

Windows contacts the other computer as soon as a program looks at a path such as \\\\host\\share\\walk.zip (to open it, to list it, to ask whether it exists, to look
for a database in its folder or above it) and may send the user's sign-in to it. The text of the path is judged first (gazewake/localpath.py, which never asks the file
system), so the tests here use spies: wrappers around every Python way to the disk (os.stat, os.lstat, os.listdir, os.scandir, os.open, os.path.exists / isfile /
isdir / realpath ..., pathlib, builtins.open, io.open, zipfile.ZipFile, sqlite3.connect) and an audit hook, which RECORD a call that is given the made-up host or any
path below it and refuse it (so that a mistake in the program still contacts nothing). The host name ends in .invalid, which can never be a real computer. A test
fails when a spy was given that path, or a folder above it, whatever the program did with the answer (a program that catches the error would hide the call).

What each class shows:
  TheSpiesAreAbleToSee        the spies do see the calls that the old code made (the walk of find_database, the listing of the zip for the progress bar): without
                              this a silent spy would prove nothing; they also leave other paths alone
  RefusedBeforeTheDisk        data.find_database, data.load, data.load_all, loader.Loader (no Qt window needed)
  LocalPathsAreNotRefused     a local zip still opens, a database above it is still found, and a drive letter (which may be a connected network share) is the user's own choice
  ThroughTheStart             __main__.main in process: --zip, the file dialog, the remembered folder of the dialog and the self test (needs PySide6)

Run (the virtual environment of the desktop app):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_network_zip.py
Everything is made up and lives in temporary folders; the settings file of a start is named with --settings.
"""
from __future__ import annotations

import builtins
import contextlib
import io
import os
import pathlib
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"                      # set outright (not setdefault) before PySide6 is imported: never the real screen

try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import synthetic  # noqa: E402
from gazewake import library, localpath  # noqa: E402
from gazewake_qt import data  # noqa: E402

HOST = "no-such-host.invalid"                                    # a name that can never be a computer (RFC 2606): no real host or address is used anywhere
REQUIRED_FORMS = (r"\\no-such-host.invalid\share\walk.zip", "//no-such-host.invalid/share/walk.zip", r"\\?\UNC\no-such-host.invalid\share\walk.zip")
MORE_FORMS = ("//?/UNC/no-such-host.invalid/share/walk.zip", r"\\.\UNC\no-such-host.invalid\share\walk.zip", r"\??\UNC\no-such-host.invalid\share\walk.zip")
ALL_FORMS = REQUIRED_FORMS + MORE_FORMS
STATE: dict = {}


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_netzip_")
    home = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(Path(STATE["tmp"].name) / "home")})      # nothing of these tests reaches the person's own folder
    home.start()
    unittest.addModuleCleanup(home.stop)
    unittest.addModuleCleanup(STATE["tmp"].cleanup)


def tmp_folder(name: str) -> Path:
    folder = Path(STATE["tmp"].name) / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ------------------------------------------------------------------------------------------------------------------------------ the spies
class SpyHit(OSError):
    """What a spy raises instead of asking the disk (a subclass of OSError, so that the code under test, which catches OSError, goes on as it would after a failure)."""


def texts_of(value):
    """The texts in an argument: a path (text, bytes, path-like) or a tuple of them (a socket address)."""
    if isinstance(value, (tuple, list)):
        for item in value:
            yield from texts_of(item)
    elif isinstance(value, (str, bytes, os.PathLike)):
        try:
            yield os.fsdecode(os.fspath(value))
        except (TypeError, ValueError):
            return


def names_the_host(*values) -> bool:
    """True when an argument is the made-up host, a path on it, or a path derived from it (a folder above it keeps the host in its text; the text of the path is all
    that is looked at, with either slash and any case)."""
    return any(HOST in text.lower() for value in values for text in texts_of(value))


ACTIVE: list = []                                                # the spies that are armed now
AUDITED = ("open", "os.listdir", "os.scandir", "os.chdir", "os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.truncate", "os.utime", "sqlite3.connect",
           "shutil.copyfile", "socket.getaddrinfo", "socket.gethostbyname", "socket.connect")
HOOK = [False]                                                   # an audit hook cannot be removed: it is made once and does nothing while no spy is armed


def audit(event, args):
    if ACTIVE and event in AUDITED and names_the_host(*args):
        ACTIVE[-1].note(f"audit event {event}", args)
        raise SpyHit(f"{event} was asked about the made-up network host")


class DiskSpies:
    """`with DiskSpies() as spies:` ... `spies.hits` is the list of calls that were given the host (or a path below it): empty when the program was silent."""

    def __init__(self):
        self.hits: list = []
        self.calls = 0                                           # every call of a spy, whatever its path (a spy that is never called is a spy that is not installed)
        self._undo: list = []

    def note(self, label, args) -> None:
        self.hits.append(f"{label}: {[t for a in args for t in texts_of(a)][:2]}")

    def check(self, label, args, kwargs) -> None:
        self.calls += 1
        if names_the_host(*args, *kwargs.values()):
            self.note(label, (*args, *kwargs.values()))
            raise SpyHit(f"{label} was asked about the made-up network host")

    def _spy(self, label, real):
        def spy(*args, **kwargs):
            self.check(label, args, kwargs)
            return real(*args, **kwargs)
        return spy

    def _put(self, owner, name, new) -> None:
        self._undo.append((owner, name, getattr(owner, name), name in vars(owner)))           # (a name that the class only inherited is removed again, not left behind)
        setattr(owner, name, new)

    def __enter__(self):
        if not HOOK[0]:
            sys.addaudithook(audit)
            HOOK[0] = True
        spied = [("os", os, ("stat", "lstat", "listdir", "scandir", "open", "readlink", "access")),
                 ("os.path", os.path, ("exists", "lexists", "isfile", "isdir", "islink", "isjunction", "ismount", "getsize", "getmtime", "realpath", "samefile")),
                 ("builtins", builtins, ("open",)), ("io", sys.modules["io"], ("open",)), ("zipfile", zipfile, ("is_zipfile",)), ("sqlite3", sqlite3, ("connect",)),
                 ("pathlib.Path", pathlib.Path, ("stat", "lstat", "exists", "is_file", "is_dir", "is_symlink", "iterdir", "resolve", "open", "read_bytes", "read_text",
                                                  "glob", "rglob", "samefile"))]
        for label, owner, names in spied:
            for name in names:
                if hasattr(owner, name):
                    self._put(owner, name, self._spy(f"{label}.{name}", getattr(owner, name)))
        spies = self

        class SpyZipFile(zipfile.ZipFile):
            def __init__(self, file, *args, **kwargs):
                spies.check("zipfile.ZipFile", (file,), {})
                super().__init__(file, *args, **kwargs)

        self._put(zipfile, "ZipFile", SpyZipFile)
        ACTIVE.append(self)
        return self

    def __exit__(self, *exc):
        ACTIVE.remove(self)
        for owner, name, real, own in reversed(self._undo):
            if own:
                setattr(owner, name, real)
            else:
                delattr(owner, name)
        return False


class Case(unittest.TestCase):
    def assertSilent(self, spies: DiskSpies, what: str = "") -> None:
        self.assertEqual(spies.hits, [], f"{what}: the disk was asked about the network path (or a folder of it)")

    def assertNetworkSentence(self, text: str) -> None:
        """One plain sentence: where the recording is, what to do (copy it to this PC, open that copy)."""
        self.assertIn("on a network", text)
        self.assertIn("copy", text.lower())
        self.assertIn("this PC", text)
        self.assertTrue(text.endswith(".") and "\n" not in text and "Traceback" not in text, text)


# ------------------------------------------------------------------------------------------------------------------------------ the spies see what they must
class TheSpiesAreAbleToSee(Case):
    """If a spy missed a way to the disk, the silent runs below would prove nothing. Every call here is stopped by the spy (nothing reaches a network); the
    functions that the old code used for the walk and for the progress bar are called as it did."""

    def touchers(self, text: str) -> dict:
        folder = os.path.dirname(text) if names_the_host(os.path.dirname(text)) else text
        return {
            "os.stat": lambda: os.stat(text), "os.lstat": lambda: os.lstat(text), "os.listdir": lambda: os.listdir(folder), "os.scandir": lambda: os.scandir(folder),
            "os.open": lambda: os.open(text, os.O_RDONLY), "os.readlink": lambda: os.readlink(text), "os.access": lambda: os.access(text, os.R_OK),
            "os.path.exists": lambda: os.path.exists(text), "os.path.isfile": lambda: os.path.isfile(text), "os.path.isdir": lambda: os.path.isdir(folder),
            "os.path.islink": lambda: os.path.islink(text), "os.path.getsize": lambda: os.path.getsize(text), "os.path.realpath": lambda: os.path.realpath(text),
            "builtins.open": lambda: builtins.open(text, "rb"), "io.open": lambda: io.open(text, "rb"), "zipfile.ZipFile": lambda: zipfile.ZipFile(text),
            "zipfile.is_zipfile": lambda: zipfile.is_zipfile(text), "sqlite3.connect": lambda: sqlite3.connect(text),
            "Path.exists": lambda: Path(text).exists(), "Path.is_file": lambda: Path(text).is_file(), "Path.is_dir": lambda: Path(folder).is_dir(),
            "Path.stat": lambda: Path(text).stat(), "Path.resolve": lambda: Path(text).resolve(), "Path.iterdir": lambda: list(Path(folder).iterdir()),
            "Path.open": lambda: Path(text).open("rb"), "Path.read_bytes": lambda: Path(text).read_bytes(),
            "library.find_db (the walk of find_database)": lambda: library.find_db(folder),
            "data._table_sizes (the listing for the progress bar)": lambda: data._table_sizes(text),
        }

    def test_every_way_to_the_disk_is_seen_for_the_path_and_for_the_folders_above_it(self):
        for form in ALL_FORMS:
            above = os.path.dirname(form)
            for text in (form, above, os.path.dirname(above), os.path.abspath(form)):
                if not names_the_host(text):                                    # (a folder so high that the host is not in its text is not derived from the path any more)
                    continue
                for label, touch in self.touchers(text).items():
                    with self.subTest(form=form, text=text, touch=label):
                        with DiskSpies() as spies, contextlib.suppress(Exception):
                            touch()
                        self.assertTrue(spies.hits, f"{label} was not seen: it could ask the disk about {text!r} without a spy knowing")

    def test_the_old_walk_and_listing_are_seen_on_the_real_helpers(self):
        """The two calls that the old start made before it refused the zip: look for the database in the folders above it, and list the zip's tables."""
        for form in REQUIRED_FORMS:
            with self.subTest(form=form):
                with DiskSpies() as spies:
                    folder = os.path.dirname(os.path.abspath(form))
                    for _ in range(3):
                        with contextlib.suppress(Exception):
                            library.find_db(folder)
                        folder = os.path.dirname(folder)
                    data._table_sizes(form)
                self.assertGreaterEqual(len(spies.hits), 4, spies.hits)

    def test_the_audit_hook_sees_what_the_wrappers_could_miss(self):
        real_open = builtins.open                                                                  # (before the spies: it skips their wrappers, only the audit hook is left)
        with DiskSpies() as spies:
            with contextlib.suppress(OSError):
                real_open(REQUIRED_FORMS[2], "rb")
        self.assertEqual(len(spies.hits), 1, spies.hits)
        self.assertTrue(spies.hits[0].startswith("audit event open"), spies.hits)

    def test_other_paths_are_left_alone_and_go_to_the_real_function(self):
        folder = tmp_folder("alone")
        (folder / "a.txt").write_bytes(b"made up")
        made = synthetic.build_export_zip(folder / "walk.zip", seconds=5, deflate=False)
        self.assertTrue(made)
        with DiskSpies() as spies:
            self.assertTrue(os.path.exists(folder / "a.txt") and os.path.isdir(folder) and os.stat(folder / "a.txt").st_size == 7)
            self.assertEqual(Path(folder / "a.txt").read_bytes(), b"made up")
            self.assertIn("a.txt", os.listdir(folder))
            with zipfile.ZipFile(folder / "walk.zip") as zf:
                self.assertTrue(zf.namelist())
            with contextlib.closing(sqlite3.connect(":memory:")) as memory:
                self.assertEqual(memory.execute("select 1").fetchone(), (1,))
        self.assertSilent(spies, "a local folder")
        self.assertGreater(spies.calls, 5, "the spies were installed and saw the calls")


# ------------------------------------------------------------------------------------------------------------------------------ data.py and the loader
class RefusedBeforeTheDisk(Case):
    def test_find_database_gives_none_and_asks_nothing(self):
        for form in ALL_FORMS:
            for given in (form, Path(form)):
                with self.subTest(form=form, kind=type(given).__name__):
                    with DiskSpies() as spies:
                        found = data.find_database(given)
                    self.assertIsNone(found)
                    self.assertSilent(spies, "find_database")

    def test_load_refuses_with_a_plain_sentence_and_asks_nothing(self):
        for form in ALL_FORMS:
            for given in (form, Path(form)):
                with self.subTest(form=form, kind=type(given).__name__):
                    with DiskSpies() as spies, self.assertRaises(data.LoadError) as caught:
                        data.load(given)
                    self.assertNetworkSentence(str(caught.exception))
                    self.assertSilent(spies, "load")

    def test_load_with_a_progress_bar_asks_nothing_either(self):
        """The loader gives load a `progress` and a `cancelled`: then load lists the tables of the zip for the bar (zipfile.ZipFile) before anything else."""
        for form in ALL_FORMS:
            with self.subTest(form=form):
                reports = []
                with DiskSpies() as spies, self.assertRaises(data.LoadError) as caught:
                    data.load(form, progress=lambda *report: reports.append(report), cancelled=lambda: False)
                self.assertNetworkSentence(str(caught.exception))
                self.assertSilent(spies, "load with progress")
                self.assertEqual(reports, [], "no step was reported: nothing was started")

    def test_load_all_and_the_options_of_the_window_ask_nothing(self):
        for form in REQUIRED_FORMS:
            with self.subTest(form=form):
                with DiskSpies() as spies, self.assertRaises(data.LoadError) as caught:
                    data.load_all(form, progress=lambda *report: None, cancelled=lambda: False, db_path=form + ".sqlite", gpx_path=form + ".gpx", signals=(form + ".csv",),
                                  annotations_dir=str(tmp_folder("marks")), tz="UTC")
                self.assertNetworkSentence(str(caught.exception))
                self.assertSilent(spies, "load_all")

    def test_a_link_to_a_network_is_refused_before_the_tables_are_listed(self):
        """A path that is local by its text but is a link (or junction) that leads to a network: only the link is read, and the zip is not opened for the bar."""
        zip_path = tmp_folder("link") / "walk.zip"
        zip_path.write_bytes(b"")
        with mock.patch.object(localpath, "link_points_to_network", return_value=True) as looked, mock.patch.object(data, "_table_sizes") as listing:
            with self.assertRaises(data.LoadError) as caught:
                data.load(zip_path, progress=lambda *report: None, cancelled=lambda: False)
        looked.assert_called_once()
        listing.assert_not_called()
        self.assertNetworkSentence(str(caught.exception))                                   # the same kind of sentence as for a network text: one plain sentence, no second line
        self.assertEqual(str(caught.exception), data.NETWORK_LINK_SENTENCE)
        self.assertIn("link", str(caught.exception))

    def test_a_relative_name_in_a_working_folder_on_a_network_is_refused_too(self):
        """`--zip walk.zip` while the program runs in a folder on a network: the text of the name is local, the full path is not. os.path.abspath answers as it
        would there (made-up host; the real working folder is not changed and nothing is asked of the disk for it)."""
        def in_network_folder(path):
            return path if os.path.isabs(path) else "\\\\" + HOST + "\\share\\" + path
        with mock.patch.object(os.path, "abspath", side_effect=in_network_folder) as asked:
            self.assertEqual(os.path.abspath("walk.zip"), r"\\no-such-host.invalid\share\walk.zip")
            with DiskSpies() as spies:
                self.assertIsNone(data.find_database("walk.zip"))
                self.assertIsNone(data.find_database(Path("deeper") / "walk.zip"))
                for watching in ({}, {"progress": lambda *report: None, "cancelled": lambda: False}):
                    with self.subTest(watching=sorted(watching)):
                        with self.assertRaises(data.LoadError) as caught:
                            data.load("walk.zip", **watching)
                        self.assertNetworkSentence(str(caught.exception))
        asked.assert_called()
        self.assertSilent(spies, "a relative zip name while the working folder is on a network")

    def test_a_cancel_that_was_asked_for_does_not_hide_the_refusal(self):
        with DiskSpies() as spies, self.assertRaises(data.LoadError):
            data.load(REQUIRED_FORMS[0], cancelled=lambda: True)
        self.assertSilent(spies, "load, cancelled")

    @unittest.skipUnless(HAVE_QT, "PySide6 is needed")
    def test_the_loader_of_the_window_says_the_sentence_and_asks_nothing(self):
        from gazewake_qt import loader
        for form in REQUIRED_FORMS:
            with self.subTest(form=form):
                with DiskSpies() as spies:
                    worker = loader.Loader(form)
                    worker.start()
                    self.assertTrue(worker.wait(30.0), "the worker ends")
                self.assertIsNone(worker.result)
                self.assertNetworkSentence(worker.error or "")
                self.assertSilent(spies, "Loader")
                with DiskSpies() as spies, self.assertRaises(data.LoadError):
                    loader.load_blocking(form)
                self.assertSilent(spies, "load_blocking")

    def test_the_help_of_study_does_not_say_that_the_folder_is_only_read(self):
        from gazewake_qt import __main__ as cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("--study FOLDER", text)
        self.assertNotIn("it is only read", text)
        self.assertIn("_gazewake", text, "the help says where the study window writes its own files")


# ------------------------------------------------------------------------------------------------------------------------------ what still works
class LocalPathsAreNotRefused(Case):
    def test_a_local_zip_opens_with_and_without_a_progress_bar(self):
        folder = tmp_folder("local")
        made = synthetic.build_export_zip(folder / "walk.zip", seconds=8, deflate=False)
        self.assertTrue(made)
        steps = []
        with DiskSpies() as spies:
            plain = data.load(folder / "walk.zip", imu=False)
            watched = data.load(str(folder / "walk.zip"), imu=False, progress=lambda *report: steps.append(report), cancelled=lambda: False)
        self.assertSilent(spies, "a local zip")
        self.assertGreater(plain.n_frames, 0)
        self.assertEqual((plain.n_frames, plain.label), (watched.n_frames, watched.label))
        self.assertTrue(steps, "the bar was told about the steps")

    def test_the_database_above_a_local_zip_is_still_found(self):
        root = tmp_folder("study")
        (root / "database" / "build").mkdir(parents=True, exist_ok=True)
        db = root / "database" / "build" / "urban_heat.sqlite"
        db.write_bytes(b"")                                                   # find_database only asks whether the file is there
        zip_path = root / "data" / "P01" / "eyetracker" / "export.zip"
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        zip_path.write_bytes(b"")
        self.assertEqual(os.path.normcase(data.find_database(zip_path)), os.path.normcase(str(db)))
        self.assertEqual(os.path.normcase(data.find_database(str(zip_path))), os.path.normcase(str(db)))

    def test_a_drive_letter_is_judged_by_its_text_only_and_is_not_a_network_path(self):
        for text in (r"Z:\walk\walk.zip", "z:/walk/walk.zip", r"\\?\C:\walk\walk.zip", r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\walk\walk.zip", "walk.zip"):  # synthetic-ok: a made-up volume id
            with self.subTest(text=text):
                self.assertFalse(localpath.is_network_path(text))
        for text in ALL_FORMS:
            with self.subTest(text=text):
                self.assertTrue(localpath.is_network_path(text))

    def test_a_mapped_drive_letter_is_passed_on_to_the_reader_and_to_the_search_for_the_database(self):
        """The drive letter may be a share that the user connected on purpose: it is not refused. Nothing asks the real drive here: the reader and the disk are stand-ins."""
        from gazewake.neon import NeonError
        asked = []
        for text in (r"Z:\walk\walk.zip", r"\\?\C:\walk\walk.zip"):
            with self.subTest(text=text):
                reader = mock.Mock()
                reader.open.side_effect = NeonError("stand-in: the reader was reached")
                with mock.patch.object(data, "Session", reader), mock.patch("os.lstat", side_effect=FileNotFoundError), self.assertRaises(data.LoadError) as caught:
                    data.load(text, imu=False)
                self.assertEqual(str(caught.exception), "stand-in: the reader was reached", "not refused as a network path")
                asked.clear()
                with mock.patch.object(pathlib.Path, "is_file", autospec=True, side_effect=lambda path: asked.append(str(path)) or False):
                    self.assertIsNone(data.find_database(text))
                self.assertTrue(asked and all(os.path.normcase(a).startswith(os.path.normcase(text[:3])) for a in asked), asked)


# ------------------------------------------------------------------------------------------------------------------------------ main()
def qt_app():
    from gazewake_qt import appearance
    appearance.prepare_offscreen(screen=appearance.SELFTEST_SCREEN)
    return appearance.make_app()


@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class ThroughTheStart(Case):
    """`python -m gazewake_qt` in process (`__main__.main`), the settings in a file of the test. A refusal is the window that says why (it stays open until the person
    closes it) and the exit code 2; the sentence is the one of the window, of stderr and of the loader."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        self.app.setQuitOnLastWindowClosed(True)
        self.addCleanup(self.app.setStyleSheet, "")
        folder = tempfile.TemporaryDirectory(dir=STATE["tmp"].name)
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    def tearDown(self):
        from gazewake_qt import theme
        theme.set_current(theme.LIGHT)

    @contextlib.contextmanager
    def remembered(self):
        """The calls of UiMemory.remember_folder (the real function still runs)."""
        from gazewake_qt.ui_memory import UiMemory
        real, calls = UiMemory.remember_folder, []

        def spy(memory, name, chosen, is_folder=False):
            calls.append((name, str(chosen)))
            return real(memory, name, chosen, is_folder)
        with mock.patch.object(UiMemory, "remember_folder", spy):
            yield calls

    def start(self, argv, ask=None):
        """main(argv) with the spies armed, the window closed once it has said why. -> (exit code, what stderr got, what the window said, spies, remember_folder calls, the dialog)"""
        from PySide6.QtCore import QTimer
        from gazewake_qt import __main__ as cli
        seen: dict = {}

        def hook(launcher):
            seen["launcher"] = launcher

            def failed(message):
                seen["message"], seen["stage"] = message, launcher.load_window.stage.text()
                QTimer.singleShot(0, launcher.load_window.close)                 # the person reads it, then closes the window
            launcher.failed.connect(failed)
            seen["guard"] = QTimer()                                              # only so that a mistake ends in a failed test and not in a window that waits for ever
            seen["guard"].setSingleShot(True)
            seen["guard"].timeout.connect(launcher.load_window.close)
            seen["guard"].start(60_000)
        err = io.StringIO()
        dialog = mock.patch.object(cli, "ask_for_zip", return_value=ask) if ask is not None else contextlib.nullcontext()
        with DiskSpies() as spies, self.remembered() as calls, dialog as asked, contextlib.redirect_stderr(err):
            code = cli.main([*argv, "--settings", str(self.tmp / "start.ini"), "--player", "auto", "--theme", "light"], on_started=hook)
        if "guard" in seen:
            seen["guard"].stop()
        launcher = seen.get("launcher")
        if launcher is not None:
            self.assertTrue(launcher.load_window.loader.wait(30.0), "the worker ends")
        return code, err.getvalue(), seen, spies, calls, asked

    def test_zip_on_a_network_ends_with_2_and_the_sentence_and_asks_nothing(self):
        for form in ALL_FORMS:
            with self.subTest(form=form):
                code, said, seen, spies, calls, _ = self.start(["--zip", form])
                self.assertSilent(spies, "main --zip")
                self.assertEqual(code, 2)
                self.assertNetworkSentence(seen.get("message", ""))
                self.assertEqual(seen["stage"], seen["message"], "the window says what is wrong")
                self.assertIn("This file cannot be used: " + seen["message"], said)
                self.assertEqual(calls, [], "no folder is remembered for it")

    def test_a_zip_that_the_file_dialog_gives_on_a_network_is_refused_and_its_folder_is_not_remembered(self):
        for form in REQUIRED_FORMS:
            with self.subTest(form=form):
                code, said, seen, spies, calls, asked = self.start([], ask=form)
                self.assertEqual(calls, [], "remember_folder was not called for a network path")
                self.assertSilent(spies, "main, file dialog")
                asked.assert_called_once_with()
                self.assertEqual(code, 2)
                self.assertNetworkSentence(seen.get("message", ""))
                self.assertIn("This file cannot be used: " + seen["message"], said)

    def test_a_local_zip_from_the_file_dialog_is_still_remembered_and_still_goes_to_the_reader(self):
        bad = self.tmp / "not-a-recording.zip"
        bad.write_bytes(b"this is not a zip file")
        code, said, seen, spies, calls, _ = self.start([], ask=str(bad))
        self.assertSilent(spies, "main, local file")
        self.assertEqual(calls, [("recording", str(bad))], "the folder of a local file is kept for the next start")
        self.assertEqual(code, 2)
        self.assertTrue(seen.get("message"), "the window said why")
        self.assertNotIn("on a network", seen["message"])

    def test_a_remembered_network_folder_is_neither_offered_nor_asked_for(self):
        from gazewake_qt.ui_memory import UiMemory
        UiMemory.for_path(self.tmp / "start.ini").put("folders/recording", r"\\no-such-host.invalid\share")        # (put: remember_folder itself would refuse it)
        code, _said, _seen, spies, calls, asked = self.start([], ask="")
        self.assertSilent(spies, "the remembered folder")
        asked.assert_called_once_with()
        self.assertEqual((code, calls), (0, []))

    def test_a_remembered_local_folder_is_still_offered(self):
        from gazewake_qt.ui_memory import UiMemory
        UiMemory.for_path(self.tmp / "start.ini").put("folders/recording", str(self.tmp))
        code, _said, _seen, spies, _calls, asked = self.start([], ask="")
        self.assertSilent(spies, "a local remembered folder")
        asked.assert_called_once_with(str(self.tmp))
        self.assertEqual(code, 0)

    def test_the_self_test_refuses_with_2_and_the_sentence_and_asks_nothing(self):
        from gazewake_qt import __main__ as cli
        for form in REQUIRED_FORMS:
            with self.subTest(form=form):
                ini, out, err = self.tmp / "selftest.ini", self.tmp / "out", io.StringIO()
                with DiskSpies() as spies, mock.patch.dict(os.environ), contextlib.redirect_stderr(err):         # (the self test makes the platform headless: put the environment back)
                    code = cli.main(["--zip", form, "--selftest", "--settings", str(ini), "--out-dir", str(out), "--player", "auto"])
                self.assertSilent(spies, "main --selftest")
                self.assertEqual(code, 2)
                said = err.getvalue()
                self.assertTrue(said.startswith("This file cannot be used: "), said)
                self.assertNetworkSentence(said[len("This file cannot be used: "):].rstrip("\n"))
                self.assertFalse(ini.exists() or out.exists(), "nothing was written")


if __name__ == "__main__":
    unittest.main(verbosity=2)
