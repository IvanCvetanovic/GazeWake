"""The developer self test (gazewake_qt/selftest.py, `python -m gazewake_qt --selftest`) never deletes or changes a settings file that the person named with
--settings; only its own file in the output folder is made anew. The whole self test runs in tests/test_qt_spike.py; here it is stopped before it starts a
window. Everything is made up and lives in temporary folders.

Run (default Python: the checks without Qt, the others skip):   python -I -B -X utf8 tests/test_qt_selftest.py
Run (the virtual environment of the desktop app, all):          <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_selftest.py
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"                      # set outright (not setdefault) before PySide6 is imported: never the real screen

try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

from gazewake_qt import selftest  # noqa: E402

CONTENT = b"[made]\nup=1\n"
OWN = "selftest-settings.ini"
STATE: dict = {}


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_qt_selftest_settings_")
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(Path(STATE["tmp"].name) / "home")})
    STATE["env"].start()


def tearDownModule():
    STATE["env"].stop()
    STATE["tmp"].cleanup()


class Stop(Exception):
    """Ends a run of the self test where a test has seen enough."""


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=STATE["tmp"].name)
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.out = self.tmp / "out"

    def named(self, name: str = "my settings.ini") -> Path:
        path = self.tmp / name
        path.write_bytes(CONTENT)
        os.utime(path, ns=(1_000_000_000_000_000_000,) * 2)
        return path

    def untouched(self, path: Path) -> None:
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (CONTENT, 1_000_000_000_000_000_000))


class ANamedSettingsFile(Case):
    def refused(self, named) -> str:
        """Run the self test with --settings `named`: it ends with 2 before anything is written. What it said."""
        before = sorted(str(p) for p in self.tmp.rglob("*"))
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
            code = selftest.run(self.tmp / "no such.zip", self.out, settings_path=named)
        self.assertEqual(code, 2)
        self.assertEqual(sorted(str(p) for p in self.tmp.rglob("*")), before, "nothing is written")
        return said.getvalue()

    def test_a_file_that_is_there_is_refused_and_left_as_it_is(self):
        path = self.named()
        for given in (path, str(path)):
            text = self.refused(given)
            for part in ("--settings", "my settings.ini", "is there already", "never deletes or changes", "leave out --settings"):
                self.assertIn(part, text)
        self.untouched(path)

    def test_a_separator_after_the_name_does_not_get_past_the_check(self):
        path = self.named()                                          # the self test writes to the name without it: that file is there
        for ending in ("/", os.sep, os.sep + "."):
            with self.subTest(ending=ending):
                self.assertIn("is there already", self.refused(str(path) + ending))
        self.untouched(path)

    def test_a_folder_of_that_name_is_refused_too(self):
        path = self.tmp / "folder.ini"
        path.mkdir()
        (path / "kept.txt").write_bytes(b"kept")
        self.assertIn("is there already", self.refused(str(path)))
        self.assertEqual((path / "kept.txt").read_bytes(), b"kept")

    def test_the_self_tests_own_file_is_kept_when_it_is_named(self):
        self.out.mkdir()
        path = self.out / OWN
        path.write_bytes(CONTENT)
        os.utime(path, ns=(1_000_000_000_000_000_000,) * 2)
        self.refused(str(path))
        self.untouched(path)


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed here")
class WithQt(Case):
    def start(self, named) -> None:
        """Run the self test as far as the making of the theme, which comes right after its settings file has been seen to."""
        from gazewake_qt import appearance
        with mock.patch.object(appearance, "ThemeManager", side_effect=Stop), self.assertRaises(Stop):
            selftest.run(self.tmp / "no such.zip", self.out, settings_path=named, app=mock.Mock())

    def test_without_settings_its_own_file_is_made_anew(self):
        self.out.mkdir()
        for named in (None, ""):
            with self.subTest(named=named):
                (self.out / OWN).write_bytes(CONTENT)
                self.start(named)
                self.assertFalse((self.out / OWN).exists())

    def test_a_named_file_that_is_not_there_yet_is_accepted_and_nothing_else_is_removed(self):
        self.out.mkdir()
        (self.out / OWN).write_bytes(CONTENT)
        self.start(str(self.tmp / "new.ini"))
        self.assertEqual((self.out / OWN).read_bytes(), CONTENT)

    def test_the_command_line_ends_with_2_and_leaves_the_named_file(self):
        from gazewake_qt import __main__ as cli
        from gazewake_qt import data, player_factory
        path = self.named()
        said = io.StringIO()
        with mock.patch.object(data, "load"), mock.patch.object(player_factory, "resolve_kind"), contextlib.redirect_stderr(said):
            code = cli.main(["--zip", str(self.tmp / "made up.zip"), "--selftest", "--settings", str(path), "--out-dir", str(self.out)])
        self.assertEqual(code, 2)
        self.assertIn("is there already", said.getvalue())
        self.untouched(path)
        self.assertFalse(self.out.exists())

    def test_the_help_says_what_the_self_test_wants(self):
        from gazewake_qt import __main__ as cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("With --selftest it must be a file that is not there yet", text)
        self.assertIn("2 (it did not run)", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
