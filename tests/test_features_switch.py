"""The ONE switch for the optional features (gazewake/features.py: enabled(), GAZEWAKE_FEATURES, features.txt) and the clean test environment
(tools/run_tests.py). Synthetic data only; every file lives in a throw-away folder.
The "off" checks that matter run in a fresh `python -I` process, because routes.Snapshot does not restore routes.FEATURES and a module that was
imported once stays imported.   Run:  python -I -B -X utf8 tests/test_features_switch.py"""
import builtins
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from gazewake import features, localpath  # noqa: E402

BUILT_IN = ("aoi", "clap_sync", "stats", "survey")             # ordinary tabs and routes: not behind the switch
OPTIONAL = {"stimulus", "live", "face", "voice"}
UTF8_BOM = b"\xef\xbb\xbf"


def utf16(text: str, order: str = "le", bom: bool = True) -> bytes:
    mark = {"le": b"\xff\xfe", "be": b"\xfe\xff"}[order] if bom else b""
    return mark + text.encode("utf-16-" + order)


@contextlib.contextmanager
def clean_env(changes=None):
    """os.environ without GazeWake's own variables (the developer's own switch must not matter), then `changes` applied; restored afterwards."""
    with mock.patch.dict(os.environ):
        for key in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA"):
            os.environ.pop(key, None)
        os.environ.update(changes or {})
        yield


@contextlib.contextmanager
def silent():
    """Everything written to stdout and stderr meanwhile; the caller asserts that it is nothing."""
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        yield lambda: out.getvalue() + err.getvalue()


def is_network_text(path: str) -> bool:
    return path.startswith(("\\\\", "//"))


@contextlib.contextmanager
def spy_on_files():
    """Meanwhile: [(kind, path)] for every path handed to open(), os.stat() and os.lstat(), kind being "open" or "stat". A path on a network is recorded and
    then refused with an OSError, so the test never contacts a computer, not even when the code under test is broken."""
    seen = []

    def spy(kind, real):
        def wrapper(path, *args, **kwargs):
            try:
                text = os.fsdecode(os.fspath(path))
            except (TypeError, ValueError):                                         # a file descriptor
                text = ""
            seen.append((kind, text))
            if is_network_text(text):
                raise OSError("the test refuses to contact a network path")
            return real(path, *args, **kwargs)
        return wrapper
    with mock.patch.object(builtins, "open", spy("open", builtins.open)), mock.patch.object(os, "stat", spy("stat", os.stat)), \
            mock.patch.object(os, "lstat", spy("stat", os.lstat)):
        yield seen


def tree(folder: Path) -> list:
    """Every file and folder below `folder` with size and time stamp: a creation, a change or a deletion shows up as a difference."""
    out = []
    for p in sorted(folder.rglob("*")):
        st = p.stat()
        out.append((p.relative_to(folder).as_posix(), st.st_size if p.is_file() else -1, st.st_mtime_ns))
    return out


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_switch_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"


class Vocabulary(unittest.TestCase):
    def test_the_switch_knows_exactly_the_four_optional_features_and_no_built_in_one(self):
        self.assertEqual(set(features.OPTIONAL_FEATURES), OPTIONAL)
        for name in BUILT_IN:
            self.assertNotIn(name, features.OPTIONAL_FEATURES)

    @staticmethod
    def problems_of(table):
        """What is wrong with a table of optional feature modules (an empty list: nothing)."""
        problems = []
        for name, modules in table.items():
            if name not in features.OPTIONAL_FEATURES:
                problems.append(f"{name}: not one of the optional features")
            for module in (modules,) if isinstance(modules, str) else modules:
                if not module.startswith("gazewake."):
                    problems.append(f"{module}: not a module of the program")
                if module in features.FEATURE_MODULES:
                    problems.append(f"{module}: also always loaded")
        return problems

    def test_every_module_of_the_table_belongs_to_an_optional_feature_and_is_not_also_always_loaded(self):
        """The table is empty until the first optional feature is built, so this checks nothing yet; the next test shows that the check can fail."""
        self.assertEqual(self.problems_of(features.OPTIONAL_FEATURE_MODULES), [])

    def test_the_table_names_the_four_optional_features_with_their_modules_and_their_page_files(self):
        """The expected list, written out: one module each (the face add-on's program runner is imported only when a program is started, so it is not in the table) and the files of the tabs that are
        404 while the feature is off."""
        self.assertEqual(features.OPTIONAL_FEATURE_MODULES, {"stimulus": "gazewake.api_stimulus", "live": "gazewake.api_live", "face": "gazewake.api_face", "voice": "gazewake.api_voice"})
        self.assertEqual(set(features.OPTIONAL_FEATURE_MODULES), OPTIONAL)
        self.assertEqual(features.OPTIONAL_FEATURE_STATIC["face"], ("js/face.js", "css/face.css"))
        self.assertEqual(features.OPTIONAL_FEATURE_STATIC["voice"], ("js/voice.js", "css/voice.css"))
        self.assertEqual(set(features.OPTIONAL_FEATURE_STATIC), OPTIONAL)
        for name in ("js/face.js", "css/face.css", "JS/Face.JS", "/css/FACE.css"):
            self.assertTrue(features.static_off(name, set()), name)
            self.assertFalse(features.static_off(name, {"face"}), name)
            self.assertTrue(features.static_off(name, {"stimulus", "live", "voice"}), name)

    def test_the_check_of_the_table_accepts_a_good_one_and_finds_each_kind_of_mistake(self):
        self.assertEqual(self.problems_of({"stimulus": "gazewake.api_stimulus", "live": ("gazewake.api_live", "gazewake.live_hub")}), [])
        for bad, word in (({"banana": "gazewake.api_x"}, "not one of the optional"), ({"aoi": "gazewake.api_x"}, "not one of the optional"),
                          ({"voice": "other_package.api_voice"}, "not a module of the program"), ({"voice": ("gazewake.api_voice", "api_voice")}, "not a module of the program"),
                          ({"voice": "gazewake.api_metrics"}, "also always loaded")):
            with self.subTest(bad):
                found = self.problems_of(bad)
                self.assertEqual(len(found), 1, found)
                self.assertIn(word, found[0])


class Parser(unittest.TestCase):
    def test_names_may_be_separated_by_commas_semicolons_spaces_tabs_and_line_breaks(self):
        self.assertEqual(features.parse_switch("stimulus,live face;voice\tface\r\nlive\n\n"), OPTIONAL)
        self.assertEqual(features.parse_switch("stimulus"), {"stimulus"})

    def test_upper_and_lower_case_make_no_difference(self):
        self.assertEqual(features.parse_switch("Stimulus, LIVE\nFaCe VOICE"), OPTIONAL)

    def test_a_comment_runs_from_the_hash_to_the_end_of_the_line(self):
        self.assertEqual(features.parse_switch("# voice\nstimulus # live, face\n#face"), {"stimulus"})
        self.assertEqual(features.parse_switch("stimulus#voice"), {"stimulus"})

    def test_extra_white_space_empty_and_comment_only_texts_switch_nothing_on(self):
        for text in ("", "   \n\t\r\n", "# stimulus live face voice", "#\n#\n"):
            self.assertEqual(features.parse_switch(text), frozenset(), repr(text))
        self.assertEqual(features.parse_switch("  \t live \r\n  "), {"live"})

    def test_unknown_words_and_the_built_in_features_are_ignored_and_a_name_must_be_a_whole_word(self):
        self.assertEqual(features.parse_switch("aoi, clap_sync, stats, survey, banana, metrics"), frozenset())
        self.assertEqual(features.parse_switch("livestream voices xface face-tracking stimulus2 on=live"), frozenset())
        self.assertEqual(features.parse_switch("aoi, stats, live"), {"live"})

    def test_a_byte_order_mark_character_that_survived_decoding_is_ignored(self):
        self.assertEqual(features.parse_switch("\ufeffstimulus\n\ufefflive"), {"stimulus", "live"})


class Decoding(unittest.TestCase):
    TEXT = "Stimulus\r\n# note\r\nvoice\r\n"

    def test_utf8_with_and_without_a_byte_order_mark_and_utf16_in_both_orders_with_and_without_a_mark_all_read_the_same(self):
        for label, data in {"utf-8": self.TEXT.encode("utf-8"), "utf-8 BOM": UTF8_BOM + self.TEXT.encode("utf-8"), "utf-16 LE BOM": utf16(self.TEXT),
                            "utf-16 BE BOM": utf16(self.TEXT, "be"), "utf-16 LE no BOM": utf16(self.TEXT, "le", False),
                            "utf-16 BE no BOM": utf16(self.TEXT, "be", False)}.items():
            with self.subTest(label):
                self.assertEqual(features.parse_switch(features._decode(data)), {"stimulus", "voice"})

    def test_a_comment_in_other_letters_does_no_harm_when_the_file_says_how_it_is_encoded(self):
        text = "# Это заметка для исследователя, не для программы\r\nStimulus\r\n"
        for label, data in {"utf-8": text.encode("utf-8"), "utf-8 BOM": UTF8_BOM + text.encode("utf-8"), "utf-16 LE BOM": utf16(text), "utf-16 BE BOM": utf16(text, "be")}.items():
            with self.subTest(label):
                self.assertEqual(features.parse_switch(features._decode(data)), {"stimulus"})

    def test_text_that_is_none_of_these_is_refused(self):
        for label, data in {"bytes that are no UTF-8": b"stimulus\n\x80\x81\n", "random bytes": bytes(range(256)), "zero bytes between other text": b"ab\x00cd\x00\x00e",
                            "utf-16 cut in the middle of a letter": utf16("live")[:-1]}.items():
            with self.subTest(label), self.assertRaises(ValueError):
                features._decode(data)


class Reader(Scratch):
    """The reader in this process: GAZEWAKE_HOME names a throw-away folder; the cache is reset for each look."""

    def read(self, data=None, env=None, home=True):
        if data is not None:
            self.home.mkdir(parents=True, exist_ok=True)
            (self.home / "features.txt").write_bytes(data)
        changes = {"GAZEWAKE_HOME": str(self.home)} if home else {}
        changes.update(env or {})
        with clean_env(changes), silent() as said, mock.patch.object(features, "_switch_cache", None):
            names = {n for n in sorted(OPTIONAL | set(BUILT_IN)) if features.enabled(n)}
        self.assertEqual(said(), "")
        return names

    def test_the_file_in_the_home_folder_switches_features_on_in_every_spelling(self):
        text = "# my notes\r\nStimulus   # first\r\nVOICE\r\n"
        for label, data in {"plain": text.encode(), "utf-8 BOM": UTF8_BOM + text.encode(), "utf-16 LE BOM": utf16(text), "utf-16 BE BOM": utf16(text, "be"),
                            "utf-16 without BOM": utf16(text, "le", False), "one line, no end": b"stimulus voice",
                            "comment in other letters, utf-16": utf16("# Это заметка для исследователя\r\nstimulus voice\r\n")}.items():
            with self.subTest(label):
                self.assertEqual(self.read(data), {"stimulus", "voice"})

    def test_the_environment_variable_switches_features_on_alone_and_together_with_the_file(self):
        self.assertEqual(self.read(env={"GAZEWAKE_FEATURES": "Face, live"}), {"face", "live"})
        self.assertEqual(self.read(b"voice", env={"GAZEWAKE_FEATURES": "face"}), {"face", "voice"})
        self.assertEqual(self.read(env={"GAZEWAKE_FEATURES": "face\nvoice # not live"}, home=False), {"face", "voice"})

    def test_a_built_in_feature_is_not_behind_the_switch_whatever_is_written_in_it(self):
        self.assertEqual(self.read(b"aoi\nclap_sync\nstats\nsurvey\nmetrics\n", env={"GAZEWAKE_FEATURES": "aoi,stats"}), frozenset())

    def test_a_missing_empty_odd_or_unreadable_file_means_off(self):
        self.assertEqual(self.read(), frozenset())                                  # no folder at all
        self.home.mkdir()
        self.assertEqual(self.read(), frozenset())                                  # a folder without the file
        for label, data in {"empty": b"", "only a comment": b"# stimulus", "not UTF-8": b"stimulus\n\x80\x81\n", "random bytes": bytes(range(256)),
                            "NUL bytes": b"stimulus\x00\x00", "too large": b"stimulus " * 5000, "a lonely BOM": UTF8_BOM}.items():
            with self.subTest(label):
                self.assertEqual(self.read(data), frozenset())
        features_txt = self.home / "features.txt"
        features_txt.unlink()
        features_txt.mkdir()                                                        # a folder where the file should be
        self.assertEqual(self.read(), frozenset())

    def test_a_missing_home_folder_setting_or_a_network_folder_means_off_and_raises_nothing(self):
        self.assertEqual(self.read(env={"GAZEWAKE_FEATURES": ""}, home=False), frozenset())                       # neither GAZEWAKE_HOME nor LOCALAPPDATA
        for odd in ("\\\\gazewake-test.invalid\\share\\home", "//gazewake-test.invalid/share/home", "C:\\no\\such\\folder\\anywhere"):
            with self.subTest(odd):
                self.assertEqual(self.read(env={"GAZEWAKE_HOME": odd}, home=False), frozenset())

    def test_a_network_home_folder_is_never_asked_about_not_even_to_open_the_file(self):
        """The strong form of "never contacted": every path that open(), os.stat() and os.lstat() are given is recorded, and none may be on a network."""
        self.home.mkdir()
        (self.home / "features.txt").write_bytes(b"live")
        with spy_on_files() as seen:
            self.assertEqual(self.read(), {"live"})
        self.assertIn(("open", str(self.home / "features.txt")), seen, "the spy is blind: it did not see the file being opened")
        for odd in ("\\\\gazewake-test.invalid\\share\\home", "//gazewake-test.invalid/share/home", "\\\\?\\UNC\\gazewake-test.invalid\\share\\home"):
            with self.subTest(odd), spy_on_files() as seen:
                self.assertEqual(self.read(env={"GAZEWAKE_HOME": odd}, home=False), frozenset())
            self.assertEqual([x for x in seen if is_network_text(x[1])], [], "a network path was handed to the file system")
            self.assertEqual([x for x in seen if x[0] == "open" and x[1].endswith("features.txt")], [], "the file was opened")

    def test_a_features_file_that_is_a_link_to_a_network_folder_is_not_opened(self):
        """The folder is a local one and the file in it is readable, so the link check on the file itself (localpath.require_local in features._file_text)
        is the only thing that keeps it unread. It is told "this is a link to a network" for features.txt alone: the check on the folder must not be what answers."""
        self.home.mkdir()
        (self.home / "features.txt").write_bytes(b"live")
        self.assertEqual(self.read(), {"live"})                                     # without the link the same file switches the feature on
        real = localpath.link_points_to_network

        def only_the_switch_file(path, entry=None):
            return Path(path).name == "features.txt" or real(path, entry)
        with mock.patch.object(localpath, "link_points_to_network", side_effect=only_the_switch_file), spy_on_files() as seen:
            self.assertEqual(self.read(), frozenset())
        self.assertEqual([x for x in seen if x[0] == "open" and x[1].endswith("features.txt")], [], "a link to a network folder was followed")

    def test_the_folder_under_localappdata_is_used_when_gazewake_home_is_not_set(self):
        local = self.base / "local"
        (local / "GazeWake").mkdir(parents=True)
        (local / "GazeWake" / "features.txt").write_bytes(b"live")
        self.assertEqual(self.read(env={"LOCALAPPDATA": str(local)}, home=False), {"live"})
        self.assertEqual(self.read(env={"LOCALAPPDATA": str(local), "GAZEWAKE_HOME": str(self.home)}, home=False), frozenset())      # GAZEWAKE_HOME wins

    def test_reading_the_switch_creates_and_changes_nothing(self):
        (self.base / "other").mkdir()
        self.home.mkdir()
        (self.home / "features.txt").write_bytes(b"stimulus")
        before = tree(self.base)
        self.read()
        self.read(env={"GAZEWAKE_HOME": str(self.base / "no_such_folder")}, home=False)
        self.read(env={"GAZEWAKE_FEATURES": "live", "LOCALAPPDATA": str(self.base / "no_local")}, home=False)
        self.assertEqual(tree(self.base), before)
        self.assertFalse((self.base / "no_such_folder").exists())
        self.assertFalse((self.base / "no_local").exists())

    def test_a_failure_anywhere_in_the_reader_means_off_instead_of_an_error(self):
        with clean_env({"GAZEWAKE_FEATURES": "live"}), silent() as said:
            with mock.patch.object(features, "_file_text", side_effect=RuntimeError("boom")):
                self.assertEqual(features._read_switch(), {"live"})                 # the variable still counts
            with mock.patch.object(features, "parse_switch", side_effect=RuntimeError("boom")):
                self.assertEqual(features._read_switch(), frozenset())
            with mock.patch("builtins.open", side_effect=PermissionError("denied")), mock.patch.object(features, "_switch_cache", None):
                self.assertTrue(features.enabled("live"))
                self.assertFalse(features.enabled("voice"))
            with mock.patch.object(features, "_read_switch", side_effect=RuntimeError("boom")), mock.patch.object(features, "_switch_cache", None):
                self.assertFalse(features.enabled("live"))
        self.assertEqual(said(), "")

    def test_the_name_may_be_written_in_any_case_and_anything_that_is_no_name_is_off(self):
        with clean_env({"GAZEWAKE_FEATURES": "stimulus"}), mock.patch.object(features, "_switch_cache", None):
            for yes in ("stimulus", "Stimulus", " STIMULUS "):
                self.assertTrue(features.enabled(yes), yes)
            for no in ("voice", "", "aoi", "stats", "stimulus,live", None, 7, b"stimulus", ["stimulus"], object()):
                self.assertFalse(features.enabled(no), repr(no))

    def test_the_switch_is_read_once_so_a_change_needs_a_restart(self):
        self.home.mkdir()
        (self.home / "features.txt").write_bytes(b"stimulus")
        with clean_env({"GAZEWAKE_HOME": str(self.home)}), mock.patch.object(features, "_switch_cache", None):
            self.assertTrue(features.enabled("stimulus"))
            (self.home / "features.txt").write_bytes(b"voice")
            os.environ["GAZEWAKE_FEATURES"] = "live"
            self.assertTrue(features.enabled("stimulus"))
            self.assertFalse(features.enabled("voice"))
            self.assertFalse(features.enabled("live"))


class Loading(unittest.TestCase):
    """load() asks the switch only for the modules of optional features. (The import of the modules themselves is tested in tests/test_features_load.py.)"""

    def test_with_no_optional_module_the_switch_is_not_even_read(self):
        with mock.patch.object(features, "FEATURE_MODULES", ()), mock.patch.object(features, "OPTIONAL_FEATURE_MODULES", {}), \
                mock.patch.object(features, "_read_switch", side_effect=AssertionError("the switch was read")), mock.patch.object(features, "_switch_cache", None):
            self.assertEqual(features.load(), [])


class Dormant(Scratch):
    """A fresh `python -I` process that starts like the program (imports gazewake.server, which loads the features): which features are on, which routes
    exist, what was printed, and whether anything was created. Every "off" case has an "on" case run the same way, so a reader that never looked at
    the file cannot pass."""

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
from gazewake import features, routes, server
print(json.dumps({"on": sorted(n for n in features.OPTIONAL_FEATURES if features.enabled(n)),
                  "builtin": sorted(n for n in sys.argv[2:] if features.enabled(n)), "network": network,
                  "routes": sorted(routes.FEATURES), "loaded": sorted(m for m in sys.modules if m.startswith("gazewake"))}))
'''

    def run_child(self, env_changes=None):
        """(what the child reported, its stderr, its stdout apart from the report). The child runs in an empty folder; TEMP points into the scratch tree."""
        cwd, temp = self.base / "cwd", self.base / "temp"
        cwd.mkdir(exist_ok=True)
        temp.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA")}
        env.update(TEMP=str(temp), TMP=str(temp), **(env_changes or {}))
        before = tree(self.base)
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", self.CHILD, str(ROOT), *BUILT_IN], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(tree(self.base), before, "the program created or changed something on disk")
        lines = r.stdout.strip().splitlines()
        return json.loads(lines[-1]), r.stderr, "\n".join(lines[:-1])

    def with_file(self, data):
        self.home.mkdir(exist_ok=True)
        (self.home / "features.txt").write_bytes(data)
        return {"GAZEWAKE_HOME": str(self.home)}

    def assert_quiet_and_off(self, result, extra_on=()):
        report, err, out = result
        self.assertEqual((err, out), ("", ""))
        self.assertEqual(report["on"], sorted(extra_on))
        self.assertEqual(report["builtin"], [])
        self.assertEqual(report["network"], [], "a path on a network was handed to the file system")
        # only a feature that is switched on AND has a module registers itself (a feature that is off, or that has no module yet, has no tab and no routes)
        self.assertEqual(set(report["routes"]) & OPTIONAL, {n for n in extra_on if n in features.OPTIONAL_FEATURE_MODULES})

    def test_nothing_set_anywhere_is_quiet_and_off(self):
        self.assert_quiet_and_off(self.run_child())
        self.home.mkdir()
        self.assert_quiet_and_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))                 # a folder without a file
        self.assert_quiet_and_off(self.run_child({"GAZEWAKE_HOME": str(self.base / "never_made")}))   # a folder that does not exist: still not made
        self.assertFalse((self.base / "never_made").exists())

    def test_a_missing_localappdata_is_quiet_and_off(self):
        self.assert_quiet_and_off(self.run_child())                                              # neither LOCALAPPDATA nor GAZEWAKE_HOME is in the environment
        self.assert_quiet_and_off(self.run_child({"LOCALAPPDATA": ""}))

    def test_a_folder_on_a_network_is_quiet_and_off_and_never_contacted(self):
        """"Never contacted" is checked by the spy in CHILD, which sees every path given to open(), os.stat() and os.lstat() and refuses a network one."""
        for odd in ("\\\\gazewake-test.invalid\\share\\home", "//gazewake-test.invalid/share/home"):
            self.assert_quiet_and_off(self.run_child({"GAZEWAKE_HOME": odd}))

    def test_a_damaged_or_odd_file_is_quiet_and_off(self):
        for label, data in {"random bytes": bytes(range(256)), "not UTF-8": b"stimulus\n\x80\x81\n", "UTF-16 cut in the middle": utf16("stimulus")[:-1],
                            "NUL bytes": b"stimulus\x00\x00\x00", "too large": b"stimulus " * 5000, "empty": b"", "a lonely BOM": UTF8_BOM,
                            "only a comment": b"# stimulus voice\n", "built-in names only": b"aoi\nstats\nclap_sync\nsurvey\n"}.items():
            with self.subTest(label):
                self.assert_quiet_and_off(self.run_child(self.with_file(data)))

    def test_a_folder_where_the_file_should_be_is_quiet_and_off(self):
        (self.home / "features.txt").mkdir(parents=True)
        self.assert_quiet_and_off(self.run_child({"GAZEWAKE_HOME": str(self.home)}))

    def test_the_same_file_in_every_spelling_switches_the_features_on_and_stays_quiet(self):
        text = "# these two\r\nStimulus\r\n  VOICE  # comment\r\n"
        for label, data in {"plain": text.encode(), "utf-8 BOM": UTF8_BOM + text.encode(), "utf-16 LE BOM": utf16(text), "utf-16 BE BOM": utf16(text, "be"),
                            "utf-16 without BOM": utf16(text, "le", False)}.items():
            with self.subTest(label):
                self.assert_quiet_and_off(self.run_child(self.with_file(data)), extra_on=("stimulus", "voice"))

    def test_the_environment_variable_and_the_file_in_localappdata_switch_features_on_and_stay_quiet(self):
        self.assert_quiet_and_off(self.run_child({"GAZEWAKE_FEATURES": "Face, LIVE"}), extra_on=("face", "live"))
        local = self.base / "local"
        (local / "GazeWake").mkdir(parents=True)
        (local / "GazeWake" / "features.txt").write_bytes(UTF8_BOM + b"live")
        self.assert_quiet_and_off(self.run_child({"LOCALAPPDATA": str(local)}), extra_on=("live",))
        both = self.with_file(b"voice")
        self.assert_quiet_and_off(self.run_child({**both, "GAZEWAKE_FEATURES": "face"}), extra_on=("face", "voice"))

    def test_a_switched_on_feature_without_a_module_loads_nothing_extra(self):
        baseline = self.run_child()[0]
        report = self.run_child({"GAZEWAKE_FEATURES": "stimulus,live,face,voice"})[0]
        self.assertTrue(set(baseline["loaded"]) <= set(report["loaded"]))
        if not features.OPTIONAL_FEATURE_MODULES:                                       # nothing to load yet: switching on changes nothing at all
            self.assertEqual((report["loaded"], report["routes"]), (baseline["loaded"], baseline["routes"]))
        without = [n for n in features.OPTIONAL_FEATURES if n not in features.OPTIONAL_FEATURE_MODULES]       # the features that have no module (yet): switching THEM on changes nothing at all
        report = self.run_child({"GAZEWAKE_FEATURES": ",".join(without)})[0]
        self.assertEqual((report["loaded"], report["routes"]), (baseline["loaded"], baseline["routes"]))


class RunTestsIsClean(Scratch):
    """tools/run_tests.py gives every test file a clean environment, whatever the developer has set."""

    CANARY = '''import os, sys
from pathlib import Path
problems = []
if "GAZEWAKE_FEATURES" in os.environ:
    problems.append("the developer's switch reached the test")
if "GAZEWAKE_GUARD_TREE" in os.environ:
    problems.append("the folder the standard-library check was pointed at reached the test")
if "GAZEWAKE_SELFTEST_WEB" in os.environ:
    problems.append("the copy of the web folder that the browser self-test was told to serve reached the test")
home = os.environ.get("GAZEWAKE_HOME", "")
if not home or not Path(home).is_dir():
    problems.append("GAZEWAKE_HOME is not a folder")
elif any(Path(home).iterdir()):
    problems.append("GAZEWAKE_HOME is not empty")
else:
    (Path(home) / "left_behind.txt").write_text("x")
with open(os.environ["CANARY_LOG"], "a", encoding="utf-8") as f:
    f.write(home + "\\n")
print("; ".join(problems))
sys.exit(1 if problems else 0)
'''

    def test_the_developers_switch_is_dropped_and_every_file_gets_its_own_empty_throw_away_home(self):
        tests = self.base / "t"
        tests.mkdir()
        for name in ("test_a.py", "test_b.py", "test_c.py"):
            (tests / name).write_text(self.CANARY, encoding="utf-8")
        log = self.base / "canary.log"
        elsewhere = self.base / "developers_own_home"
        elsewhere.mkdir()
        (elsewhere / "features.txt").write_text("stimulus\n", encoding="utf-8")
        env = {**os.environ, "GAZEWAKE_FEATURES": "stimulus,live,face,voice", "GAZEWAKE_HOME": str(elsewhere), "CANARY_LOG": str(log),
               "GAZEWAKE_GUARD_TREE": str(self.base), "GAZEWAKE_SELFTEST_WEB": str(self.base)}
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "run_tests.py"), "--tests-dir", str(tests)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("3 test files: 3 ok, 0 failed", r.stdout)
        homes = log.read_text(encoding="utf-8").split()
        self.assertEqual(len(homes), 3)
        self.assertEqual(len(set(homes)), 3, "two test files shared a home folder")
        for home in homes:
            self.assertNotEqual(Path(home), elsewhere)
            self.assertFalse(Path(home).exists(), "a throw-away home folder was not removed")
        self.assertEqual(sorted(p.name for p in elsewhere.iterdir()), ["features.txt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
