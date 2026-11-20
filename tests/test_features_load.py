"""features.load() (gazewake/features.py): a feature module that cannot be imported costs exactly one plain line on the console and never stops the
others; an optional feature that is switched off is not imported at all. This is NEW coverage: no earlier test made an import fail.
In-process cases use made-up modules in a throw-away folder; the case with the program's own modules runs in a fresh `python -I` process, because
importing them registers routes for good (routes.Snapshot does not undo routes.FEATURES).   Run:  python -I -B -X utf8 tests/test_features_load.py"""
import contextlib
import importlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from gazewake import features, routes  # noqa: E402

PKG = "gw_probe_pkg"                                                      # the made-up package; every module of it notes its own name in PKG.LOADED when it loads
MODULES = {
    "__init__": "LOADED = []\n",
    "api_a": f"from {PKG} import LOADED\nLOADED.append(__name__)\n",
    "api_b": f"from {PKG} import LOADED\nLOADED.append(__name__)\n",
    "api_c": f"from {PKG} import LOADED\nLOADED.append(__name__)\n",
    "api_boom": f"from {PKG} import LOADED\nLOADED.append(__name__)\nraise ValueError('details that must not reach the console: C:/some/folder')\n",
    "api_syntax": "def broken(:\n",
    # these two register a feature name and a route first (as api_metrics.py and api_alignment.py do); one of them then fails
    "api_whole": f"from {PKG} import LOADED\nfrom gazewake import routes\nLOADED.append(__name__)\nroutes.feature('gw_probe_whole')\n"
                 "@routes.route('GET', r'api/gw_probe_whole')\ndef whole(req):\n    return None\n",
    "api_half": f"from {PKG} import LOADED\nfrom gazewake import routes\nLOADED.append(__name__)\nroutes.feature('gw_probe_half')\n"
                "@routes.route('GET', r'api/gw_probe_half')\ndef half(req):\n    return None\nraise ValueError('details that must not reach the console')\n",
}


def one_line(module_stem: str, error_type: str) -> str:
    return f"GazeWake: the feature '{module_stem}' could not be loaded ({error_type}); the rest works."


@contextlib.contextmanager
def clean_env(changes=None):
    """os.environ without GazeWake's own variables, then `changes`; the switch is read afresh inside (and the cache of the real one restored after)."""
    with mock.patch.dict(os.environ), mock.patch.object(features, "_switch_cache", None):
        for key in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA"):
            os.environ.pop(key, None)
        os.environ.update(changes or {})
        yield


class Load(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_load_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name)
        for stem, source in MODULES.items():
            (folder / PKG).mkdir(exist_ok=True)
            (folder / PKG / f"{stem}.py").write_text(source, encoding="utf-8")
        for patch in (mock.patch.object(sys, "path", [str(folder), *sys.path]), mock.patch.dict(sys.modules)):          # both restored afterwards
            patch.start()
            self.addCleanup(patch.stop)
        for name in [m for m in sys.modules if m == PKG or m.startswith(PKG + ".")]:
            del sys.modules[name]
        importlib.invalidate_caches()
        self.pkg = importlib.import_module(PKG)
        self.addCleanup(routes.checkpoint())                                                           # the probe modules register names and routes: put them back

    def load(self, builtin=(), optional=None, env=None):
        """(what load() returned, what it wrote to the console) with the given module lists; the switch is set by `env`."""
        with clean_env(env), mock.patch.object(features, "FEATURE_MODULES", tuple(builtin)), mock.patch.object(features, "OPTIONAL_FEATURE_MODULES", optional or {}), \
                contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as out:
            failed = features.load()
        self.assertEqual(out.getvalue(), "")
        return failed, err.getvalue()

    def test_modules_that_load_cost_no_console_line_and_are_all_imported_in_order(self):
        failed, err = self.load([f"{PKG}.api_a", f"{PKG}.api_b", f"{PKG}.api_c"])
        self.assertEqual((failed, err), ([], ""))
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_a", f"{PKG}.api_b", f"{PKG}.api_c"])

    def test_a_module_that_cannot_be_imported_gives_exactly_one_line_and_the_rest_still_loads(self):
        sys.modules["gazewake.api_x"] = None                           # what a failed or blocked import leaves behind: importing it raises ModuleNotFoundError
        failed, err = self.load([f"{PKG}.api_a", "gazewake.api_x", f"{PKG}.api_b"])
        self.assertEqual(failed, ["gazewake.api_x"])
        self.assertEqual(err, one_line("api_x", "ModuleNotFoundError") + "\n")
        self.assertEqual(err.count("\n"), 1)
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_a", f"{PKG}.api_b"])                   # the one before and the one after both loaded

    def test_a_module_that_fails_while_it_runs_says_the_kind_of_error_and_nothing_else(self):
        failed, err = self.load([f"{PKG}.api_boom", f"{PKG}.api_a", f"{PKG}.api_syntax", f"{PKG}.api_b", f"{PKG}.api_missing", f"{PKG}.api_c"])
        self.assertEqual(failed, [f"{PKG}.api_boom", f"{PKG}.api_syntax", f"{PKG}.api_missing"])
        self.assertEqual(err.splitlines(), [one_line("api_boom", "ValueError"), one_line("api_syntax", "SyntaxError"),
                                            one_line("api_missing", "ModuleNotFoundError")])
        self.assertNotIn("details that must not reach", err)
        self.assertNotIn("some/folder", err)
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_boom", f"{PKG}.api_a", f"{PKG}.api_b", f"{PKG}.api_c"])

    def test_a_module_that_fails_part_way_through_leaves_neither_its_routes_nor_its_feature_name(self):
        """The tab gate trusts routes.FEATURES: a name that stayed behind would keep the tab of a feature whose routes answer 404."""
        before = (sorted(routes.FEATURES), len(routes._ROUTES))
        failed, err = self.load([f"{PKG}.api_whole", f"{PKG}.api_half", f"{PKG}.api_a"])
        self.assertEqual(failed, [f"{PKG}.api_half"])
        self.assertEqual(err, one_line("api_half", "ValueError") + "\n")
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_whole", f"{PKG}.api_half", f"{PKG}.api_a"])      # the broken one did run up to its error
        self.assertNotIn("gw_probe_half", routes.FEATURES)
        self.assertEqual(routes.methods_for("api/gw_probe_half"), ())
        self.assertIn("gw_probe_whole", routes.FEATURES)                                               # what an earlier module registered stays
        self.assertEqual(routes.methods_for("api/gw_probe_whole"), ("GET", "HEAD"))
        self.assertEqual((sorted(routes.FEATURES), len(routes._ROUTES)), (sorted({*before[0], "gw_probe_whole"}), before[1] + 1))

    def test_a_switched_off_optional_feature_is_not_imported_and_costs_nothing_even_if_its_module_is_broken_or_missing(self):
        table = {"stimulus": f"{PKG}.api_boom", "live": (f"{PKG}.api_missing", f"{PKG}.api_syntax"), "voice": f"{PKG}.api_c"}
        self.assertEqual(self.load([f"{PKG}.api_a"], table), ([], ""))
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_a"])
        self.assertNotIn(f"{PKG}.api_boom", sys.modules)
        self.assertEqual(self.load([f"{PKG}.api_a"], table, {"GAZEWAKE_FEATURES": "face, aoi, stats"}), ([], ""))      # other names do not switch these on
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_a"])

    def test_a_switched_on_optional_feature_is_imported_after_the_built_in_ones_in_table_order(self):
        table = {"stimulus": f"{PKG}.api_b", "live": (f"{PKG}.api_c", f"{PKG}.api_a"), "voice": f"{PKG}.api_boom"}
        failed, err = self.load([], table, {"GAZEWAKE_FEATURES": "LIVE stimulus"})
        self.assertEqual((failed, err), ([], ""))
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_b", f"{PKG}.api_c", f"{PKG}.api_a"])
        self.assertNotIn(f"{PKG}.api_boom", sys.modules)                                           # "voice" stayed off

    def test_a_switched_on_optional_feature_that_fails_gives_one_line_and_does_not_stop_the_others(self):
        table = {"stimulus": f"{PKG}.api_boom", "voice": f"{PKG}.api_c"}
        failed, err = self.load([f"{PKG}.api_a"], table, {"GAZEWAKE_FEATURES": "stimulus,voice"})
        self.assertEqual(failed, [f"{PKG}.api_boom"])
        self.assertEqual(err, one_line("api_boom", "ValueError") + "\n")
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_a", f"{PKG}.api_boom", f"{PKG}.api_c"])

    def test_the_switch_can_come_from_the_file_in_the_home_folder_too(self):
        home = Path(self.tmp.name) / "home"
        home.mkdir()
        (home / "features.txt").write_bytes(b"\xff\xfe" + "# on\r\nVoice\r\n".encode("utf-16-le"))
        self.assertEqual(self.load([], {"voice": f"{PKG}.api_c", "face": f"{PKG}.api_b"}, {"GAZEWAKE_HOME": str(home)}), ([], ""))
        self.assertEqual(self.pkg.LOADED, [f"{PKG}.api_c"])


class TheProgramsOwnModules(unittest.TestCase):
    """The real list, in a fresh process: one blocked module costs one line and the other two analysis features are there."""

    CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
sys.modules["gazewake.api_compare"] = None
from gazewake import features, routes
failed = features.load()
print(json.dumps({"failed": failed, "features": sorted(routes.FEATURES)}))
'''

    def test_a_blocked_built_in_module_gives_one_line_and_the_other_features_still_register(self):
        env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA")}
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", self.CHILD, str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        report = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(report["failed"], ["gazewake.api_compare"])
        self.assertEqual(r.stderr.splitlines(), [one_line("api_compare", "ModuleNotFoundError")])
        self.assertEqual(report["features"], ["alignment", "aoi", "clap_sync", "metrics", "motion_match", "physio", "stats", "survey"])

    def test_every_feature_a_tab_names_is_one_the_server_registers_on_a_healthy_tree(self):
        """The tab gate hides a tab whose feature the session does not list, so a misspelt `feature:` in js/features.js would hide a tab and say nothing."""
        named = sorted(set(re.findall(r'\bfeature:\s*"([a-z_]+)"', (ROOT / "gazewake" / "web" / "js" / "features.js").read_text(encoding="utf-8"))))
        self.assertTrue(named, "no tab names a feature: did the pattern or the file change?")
        self.assertIn("face", named, "the Face tab (js/features.js) is gated by the feature name face")
        env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA")}
        child = self.CHILD.replace('sys.modules["gazewake.api_compare"] = None\n', "")
        self.assertNotIn("api_compare", child)
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", child, str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, env=env, timeout=120)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        report = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(report["failed"], [])
        # a tab of an OPTIONAL feature (js/features.js: "stimulus") names a feature that the healthy tree registers only when the switch is on, so here it is checked against the
        # list of optional names instead (a misspelling still fails: it is in neither list)
        optional = [name for name in named if name in features.OPTIONAL_FEATURES]
        self.assertEqual([name for name in named if name not in report["features"] and name not in optional], [], "a tab names a feature that no server module registers")
        self.assertEqual([name for name in optional if name not in features.OPTIONAL_FEATURE_MODULES], [], "a tab of an optional feature names a feature that has no module in OPTIONAL_FEATURE_MODULES")


if __name__ == "__main__":
    unittest.main(verbosity=2)
